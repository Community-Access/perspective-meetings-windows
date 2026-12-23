"""Review grouped meeting sync conflicts as indivisible resolutions.

Nothing here ever shows a meeting link: versions are described by name,
folder and state, and links only as "same" or "different (hidden)".
"""

from dataclasses import dataclass, field

from . import folder_sync_journal as journal
from .library import Library

_GONE = ("deleted", "purged")
_STATE_WORDS = {
    "active": "active", "trashed": "in Trash", "deleted": "deleted",
    "purged": "permanently deleted",
}
NO_RECOMMENDATION = "No recommendation: both versions are complete."


@dataclass(frozen=True)
class GroupOption:
    label: str
    value: dict = field(repr=False)
    # Who holds this version, in words: "this PC", "other device", "shown now".
    device: str = field(default="", compare=False)
    # The head operation the version comes from ("" for a value only this PC shows).
    source: str = field(default="", compare=False, repr=False)
    # An emptied name or link, or a folder that no longer exists.
    loses_data: bool = field(default=False, compare=False)


@dataclass(frozen=True)
class GroupRecord:
    kind: str
    identifier: str
    heads: tuple[str, ...]
    options: tuple[GroupOption, ...]
    label: str = ""
    # Read-only "Differences" lines, changed fields first; never a link.
    differences: tuple[str, ...] = field(default=(), compare=False)
    # Folder review reason: deleted-parent, deleted-folder, cycle, duplicate-name, notice.
    reason: str = field(default="", compare=False)
    meetings: int = field(default=0, compare=False)
    created_here: bool = field(default=False, compare=False)


@dataclass(frozen=True)
class ConflictGroup:
    """A causal conflict, or (``repair``) a received folder change needing review.

    Repair groups cover changes this device could not store exactly as shared:
    a folder deleted on one device while another added to it, concurrent moves
    forming a cycle, or same-name sibling folders. Their records stay visible in
    a deterministic place; resolving publishes an ordinary edit. A ``notice``
    group is a device-local note that another device later undid a choice made
    on this PC (S11); it never counts toward convergence.

    ``recommendation`` holds ``((kind, id), option index)`` pairs. It is only
    preselected in the review; nothing is applied until the person confirms.
    """

    records: tuple[GroupRecord, ...]
    blocked_reason: str = ""
    description: str = ""
    repair: bool = False
    recommendation: tuple = field(default=(), compare=False)
    recommendation_reason: str = field(default="", compare=False)
    notice: bool = field(default=False, compare=False)
    title: str = field(default="", compare=False)


def _quoted(text):
    return f"'{text}'"


def recommend(group):
    """Return ``(selections, reason)`` by fixed rules; ``selections`` is empty for none.

    Deterministic and clock-free, so every device reaches the same answer from
    the same versions: an edit beats a delete or Trash; a complete version beats
    one that lost data; a deleted folder that still holds items is restored and
    its items put back; folders in a cycle both stay at the top level; of
    same-name folders the one with more meetings keeps the name (a tie goes to
    the folder with the lowest folder ID, so no rule depends on the device).
    Otherwise there is no recommendation.
    """
    if group.notice:
        reason = ("Recommended: keep it as it is now. Applying your choice again changes "
                  "it on every device.")
        return {(record.kind, record.identifier): 0 for record in group.records}, reason
    if group.repair:
        return _recommend_repair(group)
    return _recommend_conflict(group)


def _recommend_conflict(group):
    losing = set()
    edit_beats_delete = False
    for record in group.records:
        active = [option for option in record.options if _keeps(option.value)]
        gone = [option for option in record.options if not _keeps(option.value)]
        if active and gone:
            edit_beats_delete = True
            losing.update(option.source for option in gone if option.source)
    lost_data = False
    selections = {}
    for record in group.records:
        candidates = list(range(len(record.options)))
        if edit_beats_delete:
            kept = [i for i in candidates if _keeps(record.options[i].value)
                    and record.options[i].source not in losing]
            if not kept:
                kept = [i for i in candidates if _keeps(record.options[i].value)]
            candidates = kept or candidates
        complete = [i for i in candidates if not record.options[i].loses_data]
        if complete and len(complete) < len(candidates):
            lost_data = True
            candidates = complete
        distinct = []
        for index in candidates:
            if all(record.options[index].value != record.options[other].value
                   for other in distinct):
                distinct.append(index)
        if len(distinct) != 1:
            return {}, NO_RECOMMENDATION
        selections[(record.kind, record.identifier)] = distinct[0]
    if edit_beats_delete:
        reason = ("Recommended: keep the edited version. An edit is kept over a delete "
                  "or a move to Trash.")
    elif lost_data:
        reason = ("Recommended: keep the complete version. The other version lost a name, "
                  "a link or its folder.")
    else:
        reason = "Recommended: the versions match."
    return selections, reason


def _keeps(value):
    """Whether a version keeps the record; Trash counts as removal for this rule."""
    return value.get("state") == "active"


def _recommend_repair(group):
    selections = {}
    reasons = []
    same_name = {}
    for record in group.records:
        key = (record.kind, record.identifier)
        if record.reason == "cycle":
            selections[key] = 0
            text = ("Recommended: keep the folders at the top level, so neither device's "
                    "move is lost.")
        elif record.reason in ("deleted-parent", "deleted-folder") and len(record.options) > 1:
            selections[key] = 1
            text = "Recommended: restore the deleted folder and put its items back."
        elif record.reason == "duplicate-name":
            value = record.options[0].value
            same_name.setdefault(
                (value.get("parentID"), value.get("name", "").casefold()), []
            ).append(record)
            continue
        else:
            return {}, "No recommendation: choose a version for each record."
        if text not in reasons:
            reasons.append(text)
    for records in same_name.values():
        most = max(record.meetings for record in records)
        tied = [record for record in records if record.meetings == most]
        name = records[0].options[0].value.get("name", "")
        if len(tied) == 1:
            winner = tied[0]
            text = (f"Recommended: the {_quoted(name)} folder with more meetings keeps the "
                    "name; the other is renamed.")
        else:
            # Device-independent: canonical folder IDs are lowercase UUIDs, so every
            # platform picks the same folder by plain text order.
            winner = min(tied, key=lambda record: record.identifier.lower())
            text = (f"Recommended: the {_quoted(name)} folders have the same number of "
                    "meetings, so one keeps the name by a fixed rule every device "
                    "applies; the other is renamed.")
        for record in records:
            if len(record.options) < 2:
                return {}, "No recommendation: choose a version for each record."
            selections[(record.kind, record.identifier)] = 0 if record is winner else 1
        reasons.append(text)
    return selections, " ".join(reasons)


def _location(folder_id, folder_name):
    return "top level" if folder_id is None else folder_name(folder_id)


def _differences(kind, options, folder_name):
    """One line per field, changed fields first; a link shows only same/different."""
    ref = "folderID" if kind == "meeting" else "parentID"
    fields = [("Name", "name"), ("Folder", ref)]
    if kind == "meeting":
        fields.append(("Link", "link"))
    fields.append(("State", "state"))
    changed, same = [], []
    for title, name in fields:
        shown = []
        for option in options:
            value = option.value
            if name == "state":
                shown.append(_STATE_WORDS.get(value.get("state"), "unknown"))
            elif name not in value:
                shown.append(None)
            elif name == ref:
                shown.append("Trash" if value.get("state") == "trashed"
                             else _location(value[name], folder_name))
            else:
                shown.append(value[name])
        if name == "link":
            if len(set(shown)) == 1:
                same.append("Link: same (hidden)" if shown[0] is not None else "Link: none")
            else:
                changed.append("Link: different (hidden)")
            continue
        if len(set(shown)) == 1:
            same.append(f"{title}: same ({shown[0] if shown[0] is not None else 'none'})")
            continue
        changed.append(f"{title}: " + ", ".join(
            f"{option.device} {_words(name, ref, text)}" for option, text in zip(options, shown)
        ))
    return tuple(changed + same)


def _words(name, ref, text):
    if text is None:
        return "none"
    if name == "name" or (name == ref and text not in ("top level", "Trash")):
        return _quoted(text)
    return text


def _summary(value, options, kind, folder_name):
    """Short version text for the Version choice, without the link."""
    state = value.get("state")
    if state in _GONE:
        return _STATE_WORDS[state]
    parts = [_quoted(value.get("name", ""))]
    ref = "folderID" if kind == "meeting" else "parentID"
    if len({str(option.value.get(ref)) for option in options}) > 1 and state == "active":
        location = _location(value.get(ref), folder_name)
        parts.append("at the top level" if location == "top level"
                     else f"in {_quoted(location)}")
    if state == "trashed":
        parts.append("in Trash")
    return " ".join(parts) if len(parts) < 2 else parts[0] + ", " + ", ".join(parts[1:])


def _capital(text):
    return text[:1].upper() + text[1:]


def _repair_devices(reason, count):
    if reason == "notice":
        names = ["now", "your choice"]
    elif reason in ("cycle", "deleted-parent"):
        names = ["shown now", "other device"]
    elif reason == "deleted-folder":
        names = ["shown now", "restored"]
    elif reason == "duplicate-name":
        names = ["shown now", "renamed"]
    else:
        names = ["shown now", "other choice"]
    return (names + [f"choice {index}" for index in range(3, count + 1)])[:count]


def _record_name(record):
    for option in record.options:
        if option.value.get("name"):
            return option.value["name"]
    return "unnamed"


def _title(group):
    if group.notice:
        record = group.records[0]
        noun = "Meeting" if record.kind == "meeting" else "Folder"
        return f"{noun} {_quoted(_record_name(record))}: changed on another device after your choice"
    if group.repair:
        reasons = {record.reason for record in group.records}
        if "deleted-folder" in reasons or "deleted-parent" in reasons:
            folder = next((record for record in group.records
                           if record.reason == "deleted-folder"), None)
            if folder is not None:
                return (f"Folder {_quoted(_record_name(folder))}: deleted on one device while "
                        "another added items")
            return "Items in a deleted folder"
        if "cycle" in reasons:
            return "Folders moved into each other"
        record = group.records[0]
        return f"Folder {_quoted(_record_name(record))}: same name as another folder"
    primary = next((record for record in group.records if len(record.heads) > 1),
                   group.records[0] if group.records else None)
    if primary is None:
        return "Conflict"
    noun = "Meeting" if primary.kind == "meeting" else "Folder"
    states = {option.value.get("state") for option in primary.options}
    if "active" in states and states & {"deleted", "purged"}:
        what = "edited on one device, deleted on another"
    elif "active" in states and "trashed" in states:
        what = "edited on one device, moved to Trash on another"
    else:
        what = "edited on both devices"
    return f"{noun} {_quoted(_record_name(primary))}: {what}"


def _with_recommendation(library, local, group):
    selections, reason = recommend(group)
    if selections:
        candidate = dict(local)
        for record in group.records:
            value = record.options[selections[(record.kind, record.identifier)]].value
            key = (record.kind, record.identifier)
            if value.get("state") in _GONE:
                candidate.pop(key, None)
            else:
                candidate[key] = value
        keys = ({(record.kind, record.identifier) for record in group.records}
                if group.repair and not group.notice else ())
        if library._sync_new_problems(local, candidate, keys):
            selections = {}
            reason = ("No recommendation: the suggested versions together would leave a "
                      "folder problem.")
    return ConflictGroup(
        group.records, group.blocked_reason, group.description, group.repair,
        tuple(sorted(selections.items())), reason, group.notice, _title(group),
    )


def read_groups(database_path):
    """Return each causal conflict and its related grouped changes."""
    library = Library(database_path)
    try:
        library._db.execute("BEGIN")
        try:
            collection, device = journal._config(library._db)
            operations = journal._operations(library._db, collection)
            state = journal.revision_view(operations)
            by_id = {operation.operation_id: operation for operation in operations}
            local = journal.library_snapshot(library._db)
            folders = {row[0]: row[1] for row in library._db.execute(
                "SELECT id,name FROM folders")}

            def folder_name(folder_id):
                if folder_id in folders:
                    return folders[folder_id]
                last = library._sync_last_active(folder_id, by_id)
                return f"{last['name']} (deleted)" if last else "a deleted folder"

            pending_keys = {
                (change.kind, change.identifier)
                for operation_id in state.pending
                for change in by_id[operation_id].changes
            }
            conflict_keys = {key for key, heads in state.heads.items() if len(heads) > 1}
            grouped = []
            # The same grouping sync_once counts, so both statuses agree.
            for keys in journal.conflict_groups(operations, state):
                keys = set(keys)
                raw = {}
                for key in sorted(keys):
                    heads = tuple(state.heads.get(key, ()))
                    local_value = local.get(key)
                    if local_value is None:
                        local_value = {
                            "id": key[1],
                            "state": "deleted" if key[0] == "folder" else "purged",
                        }
                    versions = []
                    for head in heads:
                        value = next(
                            change.value for change in by_id[head].changes
                            if (change.kind, change.identifier) == key
                        )
                        versions.append((head, value))
                    raw[key] = (heads, local_value, versions)
                # A folder exists if this PC shows it or any version in the group keeps it.
                alive = set(folders)
                for _heads, _local, versions in raw.values():
                    for _head, value in versions:
                        if value.get("state") == "active" and "parentID" in value:
                            alive.add(value["id"])
                records = []
                for key, (heads, local_value, versions) in raw.items():
                    others = [head for head, value in versions
                              if value != local_value and by_id[head].device_id != device]
                    entries = []
                    for head, value in versions:
                        if value == local_value:
                            who = "this PC"
                        elif by_id[head].device_id == device:
                            who = "this PC, earlier"
                        elif len(others) > 1:
                            who = f"other device {others.index(head) + 1}"
                        else:
                            who = "other device"
                        entries.append((who, head, value))
                    if all(value != local_value for _who, _head, value in entries):
                        entries.append(("this PC", "", local_value))
                    # This PC's version first, then the others in head order.
                    entries.sort(key=lambda entry: entry[0] != "this PC")
                    plain = [GroupOption("", value, who, head) for who, head, value in entries]
                    options = []
                    for who, head, value in entries:
                        reference = value.get("folderID" if key[0] == "meeting" else "parentID")
                        loses = value.get("state") == "active" and (
                            not value.get("name", "").strip()
                            or (key[0] == "meeting" and not value.get("link", "").strip())
                            or (reference is not None and reference not in alive)
                        )
                        label = (f"{_capital(who)}: "
                                 f"{_summary(value, plain, key[0], folder_name)}")
                        options.append(GroupOption(label, value, who, head, loses))
                    noun = "Meeting" if key[0] == "meeting" else "Folder"
                    name = next((option.value["name"] for option in options
                                 if option.value.get("name")), "unnamed")
                    records.append(GroupRecord(
                        key[0], key[1], heads, tuple(options), f"{noun} {_quoted(name)}",
                        _differences(key[0], options, folder_name),
                    ))
                reason = ""
                if keys & pending_keys:
                    reason = "This group is waiting for missing meeting history."
                grouped.append(_with_recommendation(
                    library, local, ConflictGroup(tuple(records), reason)
                ))
            for item in library.sync_review_items():
                keys = {(record["kind"], record["id"]) for record in item["records"]}
                reason = ""
                if keys & conflict_keys:
                    reason = "Resolve the related conflicting versions first."
                records = []
                for record in item["records"]:
                    count = len(record["options"])
                    devices = _repair_devices(record.get("reason", ""), count)
                    options = tuple(
                        GroupOption(label, value, who)
                        for (label, value), who in zip(record["options"], devices)
                    )
                    records.append(GroupRecord(
                        record["kind"], record["id"], record["heads"], options,
                        record["label"], _differences(record["kind"], options, folder_name),
                        record.get("reason", ""), record.get("meetings", 0),
                        record.get("created_here", False),
                    ))
                grouped.append(_with_recommendation(library, local, ConflictGroup(
                    tuple(records), reason, item["description"], True,
                    notice=bool(item.get("notice")),
                )))
            return tuple(grouped)
        finally:
            library._db.rollback()
    finally:
        library.close()


def resolve_group(database_path, group, selections):
    """Commit a reviewed choice for every related record, or commit nothing."""
    if not isinstance(group, ConflictGroup):
        raise TypeError("A reviewed meeting sync conflict group is required.")
    if group.blocked_reason:
        raise ValueError(group.blocked_reason)
    if not isinstance(selections, dict):
        raise TypeError("Choose a version for every related record.")
    keys = {(record.kind, record.identifier) for record in group.records}
    if set(selections) != keys:
        raise ValueError("Choose a version for every related record.")
    changes = []
    expected = {}
    for record in group.records:
        key = (record.kind, record.identifier)
        index = selections[key]
        if type(index) is not int or not 0 <= index < len(record.options):
            raise ValueError("Choose a valid version for every related record.")
        changes.append({
            "kind": record.kind, "id": record.identifier,
            "value": record.options[index].value,
        })
        expected[key] = record.heads
    library = Library(database_path)
    try:
        if group.notice:
            return library.resolve_sync_repairs(changes, expected, notice=True)
        if group.repair:
            return library.resolve_sync_repairs(changes, expected)
        return library.resolve_sync_conflicts(changes, expected)
    finally:
        library.close()
