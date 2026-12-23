"""Local meeting library. Backup files contain private, unencrypted links."""

import json
import logging
import os
import sqlite3
import unicodedata
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from . import folder_sync_journal

_APPLICATION_ID = 0x504D4C42
_SCHEMA_VERSION = 1
_HOST_SCHEMES = {"http", "https", "zoommtg", "zoomus", "msteams", "webex", "wbx"}
_DESTINATION_SCHEMES = {"facetime", "facetime-audio"}
_LOG = logging.getLogger(__name__)


def _key(value):
    value = unicodedata.normalize("NFD", value.casefold())
    return " ".join("".join(c for c in value if not unicodedata.combining(c)).split())


def _cycle_members(parents):
    """Return the folders that lie on a parent cycle in ``{id: parent id}``."""
    state = {}
    members = set()
    for start in sorted(parents):
        path = []
        node = start
        while node is not None and node in parents and node not in state:
            state[node] = "visiting"
            path.append(node)
            node = parents[node]
        if node is not None and state.get(node) == "visiting":
            members.update(path[path.index(node):])
        for item in path:
            state[item] = "done"
    return members


def _review_description(reasons):
    """Plain, announce-friendly text for one folder review group (no links)."""
    parts = []
    if "cycle" in reasons:
        parts.append(
            "Folders were moved into each other on different devices. They are shown at "
            "the top level until you choose where each belongs."
        )
    if "deleted-parent" in reasons:
        parts.append(
            "A folder was deleted on one device while another device added or moved "
            "items into it. Those items are shown in the nearest remaining folder until "
            "you choose to keep them there or restore the folder."
        )
    if "duplicate-name" in reasons:
        parts.append(
            "Folders in the same place have the same name. Both are kept with their "
            "meetings. Rename all but one of them, or move one to another folder."
        )
    return " ".join(parts)


def validate_url(url):
    """Return whether a link has an allowed scheme and required destination."""
    if not isinstance(url, str):
        return False
    text = url.strip()
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        return False
    try:
        parts = urlsplit(text)
        scheme = parts.scheme.lower()
        # Accessing these properties also detects malformed hosts and ports.
        host, _port = parts.hostname, parts.port
        if host and any(c.isspace() for c in host):
            return False
        if scheme in _HOST_SCHEMES:
            return bool(host)
        if scheme in _DESTINATION_SCHEMES:
            return bool(host or parts.path)
    except ValueError:
        return False
    return False


def _storage_errors(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except sqlite3.Error as exc:
            raise ValueError("The meeting library could not be accessed or saved.") from exc
    return wrapped


class Library:
    """SQLite-backed library; changes are committed before each method returns."""

    @_storage_errors
    def __init__(self, path):
        self._outbox_change_notifier = None
        self._outbox_notification_failed = False
        self._outbox_change_pending = False
        self._change_tracking = False
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA foreign_keys = ON")
            self._initialize()
            folder_sync_journal.install_change_tracking(self._db)
            self._change_tracking = True
        except Exception:
            self._db.close()
            raise

    def _initialize(self):
        with self._write():
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            app_id = self._db.execute("PRAGMA application_id").fetchone()[0]
            objects = self._db.execute(
                "SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            ).fetchall()
            if version == 0 and app_id == 0 and not objects:
                self._db.execute(
                    """CREATE TABLE folders (
                        id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL,
                        parent_id TEXT REFERENCES folders(id) DEFERRABLE INITIALLY DEFERRED
                    )"""
                )
                self._db.execute(
                    "CREATE UNIQUE INDEX folder_siblings ON folders"
                    "(COALESCE(parent_id, ''), name_key)"
                )
                self._db.execute(
                    """CREATE TABLE meetings (
                        id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL,
                        folder_id TEXT REFERENCES folders(id) DEFERRABLE INITIALLY DEFERRED,
                        deleted INTEGER NOT NULL DEFAULT 0 CHECK (deleted IN (0, 1))
                    )"""
                )
                self._db.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
                self._db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
            elif version != _SCHEMA_VERSION or app_id != _APPLICATION_ID:
                raise ValueError("This library has an unsupported database schema.")
            else:
                # Check that required columns exist before accepting the store.
                self._db.execute("SELECT id, name, name_key, parent_id FROM folders LIMIT 0")
                self._db.execute("SELECT id, name, url, folder_id, deleted FROM meetings LIMIT 0")

    @contextmanager
    def _write(self, *, sync=True, notify_outbox=False):
        queued_before = self._outbox_change_pending
        self._db.execute("BEGIN IMMEDIATE")
        try:
            notify = notify_outbox
            # Triggers record the first prior value of each touched record, so a
            # save diffs only what it changed instead of the whole library.
            tracking = (sync and self._change_tracking
                        and folder_sync_journal.configured(self._db))
            if tracking:
                folder_sync_journal.reset_change_tracking(self._db)
            yield
            if tracking:
                before, after = folder_sync_journal.tracked_changes(self._db)
                notify = folder_sync_journal.queue_library_changes(
                    self._db, before, after
                ) is not None or notify
            notify = notify or self._outbox_change_pending
            self._db.commit()
        except BaseException:
            self._db.rollback()
            self._outbox_change_pending = queued_before
            raise
        self._outbox_change_pending = False
        if notify and self._outbox_change_notifier is not None:
            try:
                self._outbox_change_notifier()
                self._outbox_notification_failed = False
            except Exception as exc:  # noqa: BLE001 - the save is already committed.
                self._outbox_notification_failed = True
                _LOG.error("Meeting sync save notification failed (%s).", type(exc).__name__)

    def set_outbox_change_notifier(self, notifier):
        """Set an optional post-commit callback for newly queued local changes."""
        if notifier is not None and not callable(notifier):
            raise ValueError("The meeting sync notifier must be callable.")
        self._outbox_change_notifier = notifier
        self._outbox_notification_failed = False

    @property
    def outbox_notification_failed(self):
        """Whether the most recent outbox notification failed; the save still committed."""
        return self._outbox_notification_failed

    @staticmethod
    def _name(name, kind):
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Enter a {kind} name.")
        return name.strip()

    def _folder_exists(self, folder_id):
        if folder_id is not None and not self._db.execute(
            "SELECT 1 FROM folders WHERE id = ?", (folder_id,)
        ).fetchone():
            raise ValueError("The selected folder no longer exists.")

    @staticmethod
    def _meeting(row):
        record = dict(row)
        record["deleted"] = bool(record["deleted"])
        return record

    @_storage_errors
    def close(self):
        self._db.close()

    @_storage_errors
    def list_meetings(self, include_deleted=False):
        where = "" if include_deleted else " WHERE deleted = 0"
        rows = self._db.execute(
            "SELECT id, name, url, folder_id, deleted FROM meetings" + where
            + " ORDER BY name COLLATE NOCASE, id"
        )
        return [self._meeting(row) for row in rows]

    @_storage_errors
    def folder_meeting_counts(self):
        return {
            row["folder_id"]: row["count"]
            for row in self._db.execute(
                "SELECT folder_id, COUNT(*) AS count FROM meetings "
                "WHERE deleted = 0 AND folder_id IS NOT NULL GROUP BY folder_id"
            )
        }

    @staticmethod
    def _sync_hierarchy_problems(snapshot):
        """Return ``{record key: reason}`` for shared values a folder tree cannot hold.

        Reasons are ``missing-parent`` (the folder or parent is absent),
        ``cycle`` and ``duplicate-name`` (same-name siblings).
        """
        folders = {identifier: value for (kind, identifier), value in snapshot.items()
                   if kind == "folder" and value["state"] == "active"}
        problems = {}
        siblings = {}
        for identifier, folder in folders.items():
            parent = folder["parentID"]
            if parent is not None and parent not in folders:
                problems[("folder", identifier)] = "missing-parent"
            siblings.setdefault((parent, _key(folder["name"])), []).append(identifier)
        for identifiers in siblings.values():
            if len(identifiers) > 1:
                for identifier in identifiers:
                    problems.setdefault(("folder", identifier), "duplicate-name")
        for identifier in _cycle_members(
            {identifier: folder["parentID"] for identifier, folder in folders.items()}
        ):
            problems[("folder", identifier)] = "cycle"
        for (kind, identifier), value in snapshot.items():
            if (kind == "meeting" and value["state"] == "active"
                    and value["folderID"] is not None and value["folderID"] not in folders):
                problems[(kind, identifier)] = "missing-parent"
        return problems

    def _sync_new_problems(self, before, candidate, keys=()):
        """Return hierarchy problems a resolution would add or leave on its own records."""
        old = self._sync_hierarchy_problems(before)
        new = self._sync_hierarchy_problems(candidate)
        return {key for key in new if key not in old or key in keys}

    def _sync_last_active(self, folder_id, by_id):
        """Return the newest known active value of an absent folder, deterministically."""
        queue = sorted(row[0] for row in self._db.execute(
            "SELECT revision FROM folder_sync_applied WHERE kind='folder' AND record_id=?",
            (folder_id,),
        ))
        seen = set()
        while queue:
            revision = queue.pop(0)
            if revision in seen:
                continue
            seen.add(revision)
            operation = by_id.get(revision)
            change = None if operation is None else next(
                (item for item in operation.changes
                 if item.kind == "folder" and item.identifier == folder_id),
                None,
            )
            if change is None:
                continue
            if change.value["state"] == "active":
                return change.value
            queue.extend(sorted(change.base))
        return None

    def _sync_live_ancestor(self, folder_id, present, by_id):
        """Follow an absent folder's last known parents to the nearest present folder."""
        seen = set()
        while folder_id is not None and folder_id not in present:
            if folder_id in seen:
                return None
            seen.add(folder_id)
            last = self._sync_last_active(folder_id, by_id)
            folder_id = None if last is None else last["parentID"]
        return folder_id

    def _sync_write_native(self, kind, identifier, value):
        """Store one shared value natively; folder name keys are normalized later."""
        if kind == "folder":
            if value["state"] == "active":
                self._db.execute(
                    "INSERT INTO folders(id,name,name_key,parent_id) VALUES(?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET name=excluded.name,"
                    "name_key=excluded.name_key,parent_id=excluded.parent_id",
                    (identifier, value["name"], "sync-pending:" + identifier, value["parentID"]),
                )
            else:
                self._db.execute("DELETE FROM folders WHERE id=?", (identifier,))
        elif value["state"] == "purged":
            self._db.execute("DELETE FROM meetings WHERE id=?", (identifier,))
        else:
            self._db.execute(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name,url=excluded.url,"
                "folder_id=excluded.folder_id,deleted=excluded.deleted",
                (identifier, value["name"], value["link"], value["folderID"],
                 int(value["state"] == "trashed")),
            )

    def _sync_project(self, by_id):
        """Make the native store hold every shared value, repairing what it cannot hold.

        Shared values are never rewritten. A folder or meeting whose shared folder
        was deleted is shown in the nearest remaining ancestor (the folder-delete
        promotion rule), and folders whose concurrent moves form a cycle are shown
        at the top level. Each such record keeps a repair row until a person
        resolves it. Same-name siblings are both kept; only the local uniqueness
        key of all but the lowest ID is made distinct. The result depends only on
        shared history, so every device shows the same tree.
        """
        db = self._db
        folder_sync_journal.ensure_repairs(db)
        folders = {row[0]: row[1] for row in db.execute("SELECT id,parent_id FROM folders")}
        meetings = {row[0]: row[1] for row in db.execute(
            "SELECT id,folder_id FROM meetings WHERE folder_id IS NOT NULL")}
        stored = folder_sync_journal.repairs(db)
        parents = dict(folders)
        meeting_folders = dict(meetings)
        shared_values = {}
        current = folder_sync_journal.native_values(db, stored)
        for key, (_reason, native, shared) in stored.items():
            if key not in current or current[key] != native:
                continue  # Edited or removed since; the repair no longer applies.
            shared_values[key] = shared
            if key[0] == "folder":
                parents[key[1]] = shared["parentID"]
            else:
                meeting_folders[key[1]] = shared["folderID"]

        projected = dict(parents)
        reasons = {}
        for identifier, parent in parents.items():
            if parent is not None and parent not in parents:
                projected[identifier] = self._sync_live_ancestor(parent, parents, by_id)
                reasons[("folder", identifier)] = "deleted-parent"
        for identifier in _cycle_members(projected):
            projected[identifier] = None
            reasons[("folder", identifier)] = "cycle"
        meeting_targets = {}
        for identifier, folder_id in meeting_folders.items():
            if folder_id is not None and folder_id not in parents:
                meeting_targets[identifier] = self._sync_live_ancestor(folder_id, parents, by_id)
                reasons[("meeting", identifier)] = "deleted-parent"
            else:
                meeting_targets[identifier] = folder_id

        unrepaired = [key for key in reasons if key not in shared_values]
        shared_values.update(folder_sync_journal.native_values(db, unrepaired))
        for identifier, parent in projected.items():
            if folders[identifier] != parent:
                db.execute(
                    "UPDATE folders SET parent_id=?, name_key=? WHERE id=?",
                    (parent, "sync-pending:" + identifier, identifier),
                )
        for identifier, folder_id in meeting_targets.items():
            if meetings.get(identifier) != folder_id:
                db.execute("UPDATE meetings SET folder_id=? WHERE id=?", (folder_id, identifier))

        rows = []
        for key, reason in reasons.items():
            shared = shared_values[key]
            native = dict(shared)
            if key[0] == "folder":
                native["parentID"] = projected[key[1]]
            else:
                native["folderID"] = meeting_targets[key[1]]
            rows.append((key[0], key[1], reason, folder_sync_journal.canonical(native),
                         folder_sync_journal.canonical(shared)))
        if stored or rows:
            db.execute("DELETE FROM folder_sync_repairs")
            db.executemany(
                "INSERT INTO folder_sync_repairs(kind,record_id,reason,native,shared) "
                "VALUES(?,?,?,?,?)", rows,
            )
        self._sync_normalize_name_keys()

    def _sync_normalize_name_keys(self):
        """Give each folder its plain name key unless a lower-ID sibling shares it."""
        rows = self._db.execute("SELECT id,name,parent_id,name_key FROM folders").fetchall()
        groups = {}
        for identifier, name, parent, _name_key in rows:
            groups.setdefault((parent, _key(name)), []).append(identifier)
        desired = {}
        for (_parent, name_key), identifiers in groups.items():
            for index, identifier in enumerate(sorted(identifiers)):
                desired[identifier] = name_key if index == 0 else "sync-duplicate:" + identifier
        changed = [(desired[row[0]], row[0]) for row in rows if row[3] != desired[row[0]]]
        if changed:
            self._db.executemany(
                "UPDATE folders SET name_key='sync-pending:'||id WHERE id=?",
                [(identifier,) for _name_key, identifier in changed],
            )
            self._db.executemany("UPDATE folders SET name_key=? WHERE id=?", changed)

    def _sync_resolution_safe(self, change, snapshot, operations):
        key = (change.kind, change.identifier)
        by_id = {operation.operation_id: operation for operation in operations}

        def matches(value, local_value):
            return (
                local_value is None
                if value["state"] in ("deleted", "purged")
                else value == local_value
            )

        reachable = set()
        for revision in change.base:
            stack = [revision]
            branch_seen = set()
            while stack:
                current = stack.pop()
                if current in branch_seen:
                    continue
                branch_seen.add(current)
                operation = by_id.get(current)
                if operation is None:
                    continue
                ancestor_change = next(
                    (item for item in operation.changes
                     if (item.kind, item.identifier) == key),
                    None,
                )
                if ancestor_change is None:
                    continue
                reachable.add(current)
                stack.extend(ancestor_change.base)
        applied = {
            row[0] for row in self._db.execute(
                "SELECT revision FROM folder_sync_applied WHERE kind=? AND record_id=?", key
            )
        }
        local_value = snapshot.get(key)
        if not change.base:
            return local_value is None or matches(change.value, local_value)
        if not applied:
            if local_value is None:
                return True
            return any(
                any((item.kind, item.identifier) == key
                    and matches(item.value, local_value)
                    for item in by_id[revision].changes)
                for revision in change.base
                if revision in by_id
            )
        if not applied <= reachable:
            return False
        return all(
            revision in by_id
            and any(
                (item.kind, item.identifier) == key and matches(item.value, local_value)
                for item in by_id[revision].changes
            )
            for revision in applied
        )

    def _sync_apply_operation(
        self, operation, heads, adopted_ancestors, resolution_ancestors,
        all_operations,
    ):
        """Apply one operation, or return False while it must keep waiting.

        An operation waits for concurrent heads (a conflict), base revisions, or
        a parent folder whose history has not arrived. A parent folder that is
        known and deleted does not make it wait: the shared value is stored and
        ``_sync_project`` shows the record in a repaired location for review.
        """
        keys = [(change.kind, change.identifier) for change in operation.changes]
        before = folder_sync_journal.record_values(self._db, keys)
        adopted = adopted_ancestors.get(operation.operation_id, {})
        superseded = resolution_ancestors.get(operation.operation_id, set())
        is_resolution = any(len(change.base) > 1 for change in operation.changes)
        effective = []
        for change in operation.changes:
            key = (change.kind, change.identifier)
            if len(heads.get(key, ())) > 1:
                return False
            if key in adopted:
                if before.get(key) != adopted[key]:
                    return False
                continue
            if key in superseded:
                continue
            applied = {row[0] for row in self._db.execute(
                "SELECT revision FROM folder_sync_applied WHERE kind=? AND record_id=?", key
            )}
            if is_resolution:
                if not self._sync_resolution_safe(change, before, all_operations):
                    return False
            elif applied != set(change.base):
                return False
            if not applied and key in before and before[key] != change.value:
                return False
            effective.append(change)
        created = {
            change.identifier for change in effective
            if change.kind == "folder" and change.value["state"] == "active"
        }
        for change in effective:
            value = change.value
            if value["state"] != "active":
                continue
            reference = value["parentID"] if change.kind == "folder" else value["folderID"]
            if reference is None or reference in created:
                continue
            if self._db.execute("SELECT 1 FROM folders WHERE id=?", (reference,)).fetchone():
                continue
            if self._db.execute(
                "SELECT 1 FROM folder_sync_applied WHERE kind='folder' AND record_id=? LIMIT 1",
                (reference,),
            ).fetchone():
                continue  # A known, deleted folder: stored and repaired, not hidden.
            return False  # The parent folder's history has not arrived yet.
        ordered = (
            [change for change in effective
             if change.kind == "folder" and change.value["state"] == "active"]
            + [change for change in effective if change.kind == "meeting"]
            + [change for change in effective
               if change.kind == "folder" and change.value["state"] != "active"]
        )
        for change in ordered:
            self._sync_write_native(change.kind, change.identifier, change.value)
        for change in effective:
            self._db.execute(
                "DELETE FROM folder_sync_applied WHERE kind=? AND record_id=?",
                (change.kind, change.identifier),
            )
            self._db.execute(
                "INSERT INTO folder_sync_applied(kind,record_id,revision) VALUES(?,?,?)",
                (change.kind, change.identifier, operation.operation_id),
            )
            self._db.execute(
                "DELETE FROM folder_sync_adopted WHERE kind=? AND record_id=?",
                (change.kind, change.identifier),
            )
            self._db.execute(
                "DELETE FROM folder_sync_repairs WHERE kind=? AND record_id=?",
                (change.kind, change.identifier),
            )
            if is_resolution:
                self._db.execute(
                    "INSERT INTO folder_sync_adopted(kind,record_id,revision) VALUES(?,?,?)",
                    (change.kind, change.identifier, operation.operation_id),
                )
        self._db.execute(
            "INSERT INTO folder_sync_processed(operation_id) VALUES(?)",
            (operation.operation_id,),
        )
        return True

    def _sync_reconcile(self):
        folder_sync_journal.ensure_repairs(self._db)
        collection, _device = folder_sync_journal._config(self._db)
        operations = folder_sync_journal._operations(self._db, collection)
        revision_state = folder_sync_journal.revision_view(operations)
        by_id = {operation.operation_id: operation for operation in operations}
        adopted_ancestors = folder_sync_journal.adopted_ancestor_map(self._db, operations)
        processed = {
            row[0] for row in self._db.execute(
                "SELECT operation_id FROM folder_sync_processed"
            )
        }
        remaining = [
            identifier for identifier in revision_state.ordered
            if identifier not in processed
        ]
        resolutions = [
            by_id[identifier] for identifier in remaining
            if any(len(change.base) > 1 for change in by_id[identifier].changes)
        ]
        snapshot = folder_sync_journal.library_snapshot(self._db) if resolutions else {}
        resolution_ids = {
            operation.operation_id
            for operation in resolutions
            if all(
                self._sync_resolution_safe(change, snapshot, operations)
                for change in operation.changes
            )
        }
        resolution_ancestors = folder_sync_journal.resolution_ancestor_map(
            operations, resolution_ids
        )
        applied_count = 0
        # Each pass retries only what is still waiting, e.g. a child folder
        # ordered before the parent folder it needs.
        while remaining:
            waiting = [
                identifier for identifier in remaining
                if not self._sync_apply_operation(
                    by_id[identifier], revision_state.heads, adopted_ancestors,
                    resolution_ancestors, operations,
                )
            ]
            applied_count += len(remaining) - len(waiting)
            if len(waiting) == len(remaining):
                break
            remaining = waiting
        self._sync_project(by_id)
        self._sync_check_intents(revision_state, by_id)
        unprocessed = self._db.execute(
            "SELECT COUNT(*) FROM folder_sync_operations WHERE operation_id NOT IN "
            "(SELECT operation_id FROM folder_sync_processed)"
        ).fetchone()[0]
        return {"applied": applied_count, "pending": unprocessed}

    @_storage_errors
    def receive_sync_operations(self, payloads):
        """Store and safely apply received operations in a single transaction."""
        with self._write(sync=False):
            folder_sync_journal.receive_many(self._db, payloads)
            return self._sync_reconcile()

    @_storage_errors
    def adopt_sync_initial(self, records=None):
        """Adopt equal local values at unique shared heads, then reconcile history.

        When records are omitted, all currently verifiable equal local/shared
        heads are adopted; differing values and ambiguous heads remain unresolved.
        """
        with self._write(sync=False):
            folder_sync_journal.adopt_initial(self._db, records)
            return self._sync_reconcile()

    def merge_sync_initial(self, records=None):
        """Adopt and reconcile initial shared history in the caller's transaction.

        Setup may call this after its preview recheck and journal initialization.
        """
        if not self._db.in_transaction:
            raise RuntimeError("Initial meeting sync merge requires an active library transaction.")
        queued = folder_sync_journal.merge_initial(self._db, records)
        if queued:
            self._outbox_change_pending = True
        return self._sync_reconcile()

    @_storage_errors
    def resolve_sync_conflicts(self, changes, expected_heads):
        """Explicitly choose complete values for current conflicts in one transaction."""
        with self._write(sync=False, notify_outbox=True):
            before = folder_sync_journal.library_snapshot(self._db)
            candidate = dict(before)
            seen = set()
            for change in changes:
                if not isinstance(change, dict) or set(change) != {"kind", "id", "value"}:
                    raise ValueError("Invalid meeting sync resolution change.")
                key = (change["kind"], folder_sync_journal._uuid(change["id"]))
                if key in seen:
                    raise ValueError("Duplicate meeting sync resolution record.")
                seen.add(key)
                value = change["value"]
                if not isinstance(value, dict) or value.get("id") != key[1]:
                    raise ValueError("Invalid meeting sync resolution value.")
                if value.get("state") in ("deleted", "purged"):
                    candidate.pop(key, None)
                else:
                    candidate[key] = value
            if self._sync_new_problems(before, candidate):
                raise ValueError("The chosen meeting sync resolution has an invalid hierarchy.")
            operation_id = folder_sync_journal.resolve(self._db, changes, expected_heads)
            self._sync_store_chosen(changes)
            self._sync_remember(changes)
            return operation_id

    def _sync_remember(self, changes):
        """Remember this PC's review choice for every record (S11, device-local)."""
        folder_sync_journal.ensure_intents(self._db)
        rows = []
        for change in changes:
            key = (change["kind"], folder_sync_journal._uuid(change["id"]))
            rows.append((*key, folder_sync_journal.canonical(change["value"]),
                         json.dumps(list(self._sync_current_heads(key)))))
        self._db.executemany(
            "INSERT INTO folder_sync_intents(kind,record_id,chosen,baseline_heads) "
            "VALUES(?,?,?,?) ON CONFLICT(kind,record_id) DO UPDATE SET "
            "chosen=excluded.chosen, baseline_heads=excluded.baseline_heads", rows,
        )
        self._db.executemany(
            "DELETE FROM folder_sync_notices WHERE kind=? AND record_id=?",
            [row[:2] for row in rows],
        )

    @staticmethod
    def _sync_choice_differs(chosen, value):
        """Whether location, state or name differ (links are not compared)."""
        if chosen.get("state") != value.get("state"):
            return True
        if chosen.get("state") in ("deleted", "purged"):
            return False
        return any(chosen.get(field) != value.get(field)
                   for field in ("name", "folderID", "parentID"))

    def _sync_check_intents(self, revision_state, by_id):
        """Turn a remembered choice undone by another device into a local notice.

        Only a record with exactly one newer, applied head is considered; a record
        with several heads is a conflict and waits. The intent is then dropped:
        a later edit on this PC or a matching change needs nothing more.
        """
        db = self._db
        if not folder_sync_journal.has_table(db, "folder_sync_intents"):
            return
        _collection, device = folder_sync_journal._config(db)
        for kind, identifier, head in db.execute(
            "SELECT kind,record_id,head FROM folder_sync_notices"
        ).fetchall():
            if self._sync_current_heads((kind, identifier)) != (head,):
                db.execute("DELETE FROM folder_sync_notices WHERE kind=? AND record_id=?",
                           (kind, identifier))
        for kind, identifier, chosen, baseline in db.execute(
            "SELECT kind,record_id,chosen,baseline_heads FROM folder_sync_intents"
        ).fetchall():
            key = (kind, identifier)
            heads = tuple(sorted(revision_state.heads.get(key, ())))
            if len(heads) != 1 or heads == tuple(sorted(json.loads(baseline))):
                continue
            head = heads[0]
            if self._sync_current_heads(key) != heads or head not in by_id:
                continue  # Not applied here yet.
            db.execute("DELETE FROM folder_sync_intents WHERE kind=? AND record_id=?", key)
            operation = by_id[head]
            if operation.device_id == device:
                continue
            value = next((change.value for change in operation.changes
                          if (change.kind, change.identifier) == key), None)
            chosen = json.loads(chosen)
            if value is not None and self._sync_choice_differs(chosen, value):
                db.execute(
                    "INSERT INTO folder_sync_notices(kind,record_id,chosen,current,head) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(kind,record_id) DO UPDATE SET "
                    "chosen=excluded.chosen,current=excluded.current,head=excluded.head",
                    (kind, identifier, folder_sync_journal.canonical(chosen),
                     folder_sync_journal.canonical(value), head),
                )

    def _sync_store_chosen(self, changes):
        """Store explicitly chosen shared values, then re-project the whole tree."""
        values = [
            (change["kind"], folder_sync_journal._uuid(change["id"]), change["value"])
            for change in changes
        ]
        for wanted in (
            lambda kind, value: kind == "folder" and value["state"] == "active",
            lambda kind, _value: kind == "meeting",
            lambda kind, value: kind == "folder" and value["state"] != "active",
        ):
            for kind, identifier, value in values:
                if wanted(kind, value):
                    self._sync_write_native(kind, identifier, value)
        folder_sync_journal.ensure_repairs(self._db)
        self._db.executemany(
            "DELETE FROM folder_sync_repairs WHERE kind=? AND record_id=?",
            [(kind, identifier) for kind, identifier, _value in values],
        )
        collection, _device = folder_sync_journal._config(self._db)
        self._sync_project({
            operation.operation_id: operation
            for operation in folder_sync_journal._operations(self._db, collection)
        })

    def _sync_current_heads(self, key):
        return tuple(sorted(row[0] for row in self._db.execute(
            "SELECT revision FROM folder_sync_applied WHERE kind=? AND record_id=?", key
        )))

    def _sync_review_groups(self):
        """Return review groups (sorted record-key tuples) for repaired or same-name records."""
        stored = folder_sync_journal.repairs(self._db)
        current = folder_sync_journal.native_values(self._db, stored)
        stored = {key: item for key, item in stored.items() if current.get(key) == item[1]}
        parents = {}

        def find(key):
            parents.setdefault(key, key)
            while parents[key] != key:
                parents[key] = parents[parents[key]]
                key = parents[key]
            return key

        def union(first, second):
            parents[find(second)] = find(first)

        for key, (reason, _native, shared) in stored.items():
            find(key)
            reference = shared["parentID"] if key[0] == "folder" else shared["folderID"]
            if reference is None:
                continue
            if reason == "deleted-parent" or (
                reason == "cycle" and stored.get(("folder", reference), ("",))[0] == "cycle"
            ):
                union(key, ("folder", reference))
        siblings = {}
        for identifier, name, parent in self._db.execute(
            "SELECT id,name,parent_id FROM folders"
        ):
            siblings.setdefault((parent, _key(name)), []).append(("folder", identifier))
        for keys in siblings.values():
            if len(keys) > 1:
                for key in keys:
                    union(keys[0], key)
        members = {}
        for key in parents:
            members.setdefault(find(key), []).append(key)
        return sorted(tuple(sorted(keys)) for keys in members.values())

    @_storage_errors
    def sync_review_count(self):
        """Return how many received folder changes need review (not provider waiting)."""
        if not folder_sync_journal.configured(self._db):
            return 0
        return len(self._sync_review_groups())

    @_storage_errors
    def sync_notice_count(self):
        """Return device-local notices about undone review choices (never convergence)."""
        if not folder_sync_journal.has_table(self._db, "folder_sync_notices"):
            return 0
        return self._db.execute("SELECT COUNT(*) FROM folder_sync_notices").fetchone()[0]

    def sync_review_items(self):
        """Describe review groups with choices; call within a read transaction.

        Returns dicts with ``description``, ``reasons`` and ``records``; each record
        has ``kind``, ``id``, ``label``, ``heads`` and ``options`` of ``(label,
        value)``. The first option is always what this device shows now.
        """
        groups = self._sync_review_groups()
        notices = []
        if folder_sync_journal.has_table(self._db, "folder_sync_notices"):
            notices = self._db.execute(
                "SELECT kind,record_id,chosen,current FROM folder_sync_notices "
                "ORDER BY kind,record_id"
            ).fetchall()
        if not groups and not notices:
            return []
        collection, device = folder_sync_journal._config(self._db)
        by_id = {
            operation.operation_id: operation
            for operation in folder_sync_journal._operations(self._db, collection)
        }
        stored = folder_sync_journal.repairs(self._db)
        snapshot = folder_sync_journal.library_snapshot(self._db)
        folders = {row[0]: (row[1], row[2]) for row in self._db.execute(
            "SELECT id,name,parent_id FROM folders")}

        def location(folder_id):
            names, seen = [], set()
            while folder_id in folders and folder_id not in seen:
                seen.add(folder_id)
                names.append(folders[folder_id][0])
                folder_id = folders[folder_id][1]
            return "folder " + " / ".join(reversed(names)) if names else "the top level"

        def folder_name(folder_id):
            if folder_id in folders:
                return folders[folder_id][0]
            last = self._sync_last_active(folder_id, by_id)
            return last["name"] if last else "an unknown folder"

        meeting_counts = {
            row[0]: row[1] for row in self._db.execute(
                "SELECT folder_id, COUNT(*) FROM meetings WHERE deleted=0 "
                "AND folder_id IS NOT NULL GROUP BY folder_id")
        }
        creators = {}
        for operation in by_id.values():
            for change in operation.changes:
                if change.kind == "folder" and not change.base:
                    creators.setdefault(change.identifier, operation.device_id)

        items = []
        for keys in groups:
            reasons = set()
            records = []
            for key in keys:
                kind, identifier = key
                repair = stored.get(key)
                if repair is not None:
                    reason, native, shared = repair
                    reasons.add(reason)
                    noun = "Meeting" if kind == "meeting" else "Folder"
                    label = f'{noun} "{shared["name"]}"'
                    field = "folderID" if kind == "meeting" else "parentID"
                    shown = f"Keep in {location(native[field])} (shown now)"
                    if reason == "cycle":
                        other = f'Move into "{folder_name(shared[field])}" as another device did'
                    else:
                        other = f'Put back in deleted folder "{folder_name(shared[field])}"'
                    options = [(shown, native), (other, shared)]
                    record_reason = reason
                elif kind == "folder" and identifier not in folders:
                    reasons.add("deleted-parent")
                    last = self._sync_last_active(identifier, by_id) or {
                        "name": "Recovered folder", "parentID": None,
                    }
                    parent = self._sync_live_ancestor(last["parentID"], folders, by_id)
                    label = f'Deleted folder "{last["name"]}"'
                    record_reason = "deleted-folder"
                    options = [
                        ("Keep deleted (current)", {"id": identifier, "state": "deleted"}),
                        (f"Restore in {location(parent)}", {
                            "id": identifier, "state": "active",
                            "name": last["name"], "parentID": parent,
                        }),
                    ]
                else:
                    reasons.add("duplicate-name")
                    value = snapshot[key]
                    used = {
                        _key(name) for name, parent in folders.values()
                        if parent == value["parentID"]
                    }
                    number = 2 + keys.index(key)
                    while _key(f'{value["name"]} ({number})') in used:
                        number += 1
                    renamed = dict(value, name=f'{value["name"]} ({number})')
                    label = f'Folder "{value["name"]}" in {location(value["parentID"])}'
                    options = [
                        (f'Keep the name "{value["name"]}" (current)', value),
                        (f'Rename to "{renamed["name"]}"', renamed),
                    ]
                    record_reason = "duplicate-name"
                records.append({
                    "kind": kind, "id": identifier, "label": label,
                    "heads": self._sync_current_heads(key), "options": options,
                    "reason": record_reason,
                    "meetings": meeting_counts.get(identifier, 0) if kind == "folder" else 0,
                    "created_here": kind == "folder" and creators.get(identifier) == device,
                })
            items.append({
                "description": _review_description(reasons),
                "reasons": tuple(sorted(reasons)),
                "records": records,
            })
        for kind, identifier, chosen, current in notices:
            item = self._sync_notice_item(
                kind, identifier, json.loads(chosen), json.loads(current), snapshot,
                folder_name,
            )
            if item is not None:
                items.append(item)
        return items

    def _sync_notice_item(self, kind, identifier, chosen, current, snapshot, folder_name):
        """Describe one S11 notice: keep it as it is now, or apply this PC's choice again."""
        key = (kind, identifier)
        now = snapshot.get(key) or {
            "id": identifier, "state": "deleted" if kind == "folder" else "purged",
        }
        name = chosen.get("name") or now.get("name") or "unnamed"
        noun = "Meeting" if kind == "meeting" else "Folder"
        field = "folderID" if kind == "meeting" else "parentID"

        if chosen.get("state") != now.get("state"):
            mine = {
                "active": f"to keep '{name}'", "trashed": f"to move '{name}' to Trash",
                "deleted": f"to delete folder '{name}'",
                "purged": f"to delete '{name}' permanently",
            }.get(chosen.get("state"), f"a version of '{name}'")
            theirs = {
                "active": "restored it", "trashed": "moved it to Trash",
                "deleted": "deleted it", "purged": "deleted it permanently",
            }.get(now.get("state"), "changed it")
            again = ("restore it" if chosen.get("state") == "active"
                     else "move it to Trash" if chosen.get("state") == "trashed"
                     else "delete it")
        elif chosen.get(field) != now.get(field):
            target = chosen.get(field)
            mine = (f"to keep '{name}' at the top level" if target is None
                    else f"to put '{name}' back in '{folder_name(target)}'")
            theirs = ("kept it at the top level" if now.get(field) is None
                      else f"moved it into '{folder_name(now.get(field))}'")
            again = ("move it to the top level" if target is None
                     else f"move it into '{folder_name(target)}'")
        else:
            mine = f"the name '{chosen.get('name')}'"
            theirs = f"renamed it '{now.get('name')}'"
            again = f"rename to '{chosen.get('name')}'"
        if chosen.get("state") in ("deleted", "purged") or now.get("state") in (
                "deleted", "purged"):
            value = dict(chosen)
        else:
            value = dict(now)
            for item in ("state", "name", field):
                if item in chosen:
                    value[item] = chosen[item]
            if kind == "meeting" and value["state"] == "trashed":
                value["folderID"] = None
        options = [("Keep as it is now", now)]
        candidate = dict(snapshot)
        if value.get("state") in ("deleted", "purged"):
            candidate.pop(key, None)
        else:
            candidate[key] = value
        if value != now and not self._sync_new_problems(snapshot, candidate, {key}):
            options.append((f"Apply my choice again: {again}", value))
        return {
            "description": f"On this PC you chose {mine}. Another device then {theirs}.",
            "reasons": ("notice",),
            "notice": True,
            "records": [{
                "kind": kind, "id": identifier, "label": f"{noun} '{name}'",
                "heads": self._sync_current_heads(key), "options": options,
                "reason": "notice", "meetings": 0, "created_here": False,
            }],
        }

    @_storage_errors
    def resolve_sync_repairs(self, changes, expected_heads, *, notice=False):
        """Publish the reviewed choice for a repair or same-name group as one edit.

        Each chosen value that differs from the current shared value becomes an
        ordinary local change (based on the current head); nothing is merged.
        """
        if not isinstance(expected_heads, dict) or not expected_heads:
            raise TypeError("Expected meeting sync heads are required.")
        with self._write(sync=False, notify_outbox=True):
            folder_sync_journal.ensure_repairs(self._db)
            keys = set()
            for change in changes:
                if not isinstance(change, dict) or set(change) != {"kind", "id", "value"}:
                    raise ValueError("Invalid meeting sync review change.")
                key = (change["kind"], folder_sync_journal._uuid(change["id"]))
                value = change["value"]
                if (key in keys or not isinstance(value, dict) or value.get("id") != key[1]
                        or key[0] not in ("folder", "meeting")):
                    raise ValueError("Invalid meeting sync review change.")
                keys.add(key)
            if keys != set(expected_heads):
                raise ValueError("Choose a version for every related record.")
            for key, heads in expected_heads.items():
                if self._sync_current_heads(key) != tuple(sorted(heads)):
                    raise ValueError(
                        "The meeting sync review item has changed. Reopen review and try again."
                    )
            before = folder_sync_journal.library_snapshot(self._db)
            candidate = dict(before)
            for change in changes:
                key = (change["kind"], change["id"])
                if change["value"]["state"] in ("deleted", "purged"):
                    candidate.pop(key, None)
                else:
                    candidate[key] = change["value"]
            if self._sync_new_problems(before, candidate, keys):
                raise ValueError(
                    "The chosen versions still leave a folder problem. Choose a different "
                    "version for at least one record."
                )
            publish = [
                change for change in changes
                if candidate.get((change["kind"], change["id"]))
                != before.get((change["kind"], change["id"]))
            ]
            operation_id = None
            if publish:
                operation_id = folder_sync_journal.queue(self._db, publish)
            self._sync_store_chosen(publish)
            if notice:
                # Dismissed or applied again: the note is done; nothing is remembered.
                folder_sync_journal.forget_intents(self._db, keys)
            else:
                self._sync_remember(changes)
            return operation_id

    @_storage_errors
    def list_folders(self):
        return [dict(row) for row in self._db.execute(
            "SELECT id, name, parent_id FROM folders ORDER BY name COLLATE NOCASE, id"
        )]

    @_storage_errors
    def add_meeting(self, name, url, folder_id=None):
        name = self._name(name, "meeting")
        if not validate_url(url):
            raise ValueError("Enter a valid meeting link with a supported scheme.")
        meeting_id = str(uuid4())
        with self._write():
            self._folder_exists(folder_id)
            self._db.execute(
                "INSERT INTO meetings (id, name, url, folder_id) VALUES (?, ?, ?, ?)",
                (meeting_id, name, url, folder_id),
            )
        return meeting_id

    @_storage_errors
    def edit_meeting(self, id, name, url, folder_id=None):
        name = self._name(name, "meeting")
        if not validate_url(url):
            raise ValueError("Enter a valid meeting link with a supported scheme.")
        with self._write():
            self._folder_exists(folder_id)
            cursor = self._db.execute(
                "UPDATE meetings SET name = ?, url = ?, folder_id = ? WHERE id = ? AND deleted = 0",
                (name, url, folder_id, id),
            )
            if not cursor.rowcount:
                raise ValueError("The selected meeting no longer exists or is in Trash.")

    @_storage_errors
    def delete_meeting(self, id):
        with self._write():
            cursor = self._db.execute(
                "UPDATE meetings SET deleted = 1 WHERE id = ? AND deleted = 0", (id,)
            )
            if not cursor.rowcount:
                raise ValueError("The meeting is missing or already in Trash.")

    @_storage_errors
    def restore_meeting(self, id):
        with self._write():
            cursor = self._db.execute(
                "UPDATE meetings SET deleted = 0, folder_id = NULL "
                "WHERE id = ? AND deleted = 1", (id,)
            )
            if not cursor.rowcount:
                raise ValueError("The meeting is missing or not in Trash.")

    def _sibling_name_taken(self, parent_id, name_key, exclude_id=None):
        """Compare names, not stored keys: synced same-name siblings have distinct keys."""
        return any(
            _key(row["name"]) == name_key
            for row in self._db.execute(
                "SELECT name FROM folders WHERE parent_id IS ? AND id IS NOT ?",
                (parent_id, exclude_id),
            )
        )

    @_storage_errors
    def add_folder(self, name, parent_id=None):
        name = self._name(name, "folder")
        name_key = _key(name)
        if not name_key:
            raise ValueError("Enter a folder name.")
        folder_id = str(uuid4())
        with self._write():
            self._folder_exists(parent_id)
            if self._sibling_name_taken(parent_id, name_key):
                raise ValueError("A folder with that name already exists here.")
            self._db.execute(
                "INSERT INTO folders (id, name, name_key, parent_id) VALUES (?, ?, ?, ?)",
                (folder_id, name, name_key, parent_id),
            )
        return folder_id

    @_storage_errors
    def edit_folder(self, id, name, parent_id=None):
        name = self._name(name, "folder")
        name_key = _key(name)
        if not name_key:
            raise ValueError("Enter a folder name.")
        with self._write():
            current = self._db.execute(
                "SELECT name, name_key, parent_id FROM folders WHERE id = ?", (id,)
            ).fetchone()
            if current is None:
                raise ValueError("The selected folder no longer exists.")
            self._folder_exists(parent_id)

            seen = set()
            ancestor_id = parent_id
            while ancestor_id is not None:
                if ancestor_id == id:
                    raise ValueError("A folder cannot be moved into itself or a descendant.")
                if ancestor_id in seen:
                    raise ValueError("The selected folder hierarchy contains a cycle.")
                seen.add(ancestor_id)
                ancestor = self._db.execute(
                    "SELECT parent_id FROM folders WHERE id = ?", (ancestor_id,)
                ).fetchone()
                if ancestor is None:
                    raise ValueError("The selected folder hierarchy contains a missing parent.")
                ancestor_id = ancestor["parent_id"]

            unchanged = (current["parent_id"] == parent_id
                         and _key(current["name"]) == name_key)
            if unchanged:
                # Same place and name: a synced same-name sibling keeps its own key.
                name_key = current["name_key"]
            elif self._sibling_name_taken(parent_id, name_key, id):
                raise ValueError("A folder with that name already exists here.")
            self._db.execute(
                "UPDATE folders SET name = ?, name_key = ?, parent_id = ? WHERE id = ?",
                (name, name_key, parent_id, id),
            )

    @_storage_errors
    def delete_folder(self, id):
        with self._write():
            row = self._db.execute(
                "SELECT parent_id FROM folders WHERE id = ?", (id,)
            ).fetchone()
            if row is None:
                raise ValueError("The selected folder no longer exists.")
            parent_id = row["parent_id"]
            children = {_key(child["name"]) for child in self._db.execute(
                "SELECT name FROM folders WHERE parent_id = ?", (id,)
            )}
            if any(self._sibling_name_taken(parent_id, name_key, id) for name_key in children):
                raise ValueError("Cannot delete the folder: a promoted folder name already exists.")
            # Deferred foreign keys allow a child to have the deleted folder's name.
            self._db.execute("DELETE FROM folders WHERE id = ?", (id,))
            self._db.execute("UPDATE folders SET parent_id = ? WHERE parent_id = ?", (parent_id, id))
            self._db.execute("UPDATE meetings SET folder_id = ? WHERE folder_id = ?", (parent_id, id))

    @_storage_errors
    def search(self, query):
        if not isinstance(query, str):
            raise ValueError("Enter a search term.")
        query_key = _key(query)
        folders = {row["id"]: row for row in self.list_folders()}
        matches = []
        for meeting in self.list_meetings():
            names = []
            folder_id = meeting["folder_id"]
            seen = set()
            while folder_id in folders and folder_id not in seen:
                seen.add(folder_id)
                folder = folders[folder_id]
                names.append(folder["name"])
                folder_id = folder["parent_id"]
            path = " ".join(reversed(names))
            if query_key in _key(meeting["name"]) or query_key in _key(path):
                matches.append(meeting)
        return matches

    @_storage_errors
    def backup(self, destination_path):
        """Create a new, unencrypted SQLite backup without overwriting a file."""
        try:
            fd = os.open(destination_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except OSError as exc:
            raise ValueError("Cannot create the backup; choose a new, writable file.") from exc
        try:
            os.close(fd)
            destination = sqlite3.connect(destination_path)
            try:
                self._db.backup(destination)
            finally:
                destination.close()
        except BaseException:
            try:
                os.unlink(destination_path)
            except OSError:
                pass
            raise

    @_storage_errors
    def restore_backup(self, source_path):
        """Restore native records only; retain this library's own sync history."""
        path = Path(source_path).resolve(strict=True)
        current_path = self._db.execute("PRAGMA database_list").fetchone()["file"]
        if current_path and os.path.samefile(path, current_path):
            raise ValueError("Choose a backup file, not the current meeting library.")
        source = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            source.execute("BEGIN")
            if (source.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID
                    or source.execute("PRAGMA user_version").fetchone()[0] != _SCHEMA_VERSION):
                raise ValueError("This is not a supported Perspective meeting-library backup.")
            if source.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("The backup failed its integrity check.")
            if source.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValueError("The backup contains invalid folder references.")
            folder_rows = source.execute(
                "SELECT id,name,name_key,parent_id FROM folders"
            ).fetchall()
            meeting_rows = source.execute(
                "SELECT id,name,url,folder_id,deleted FROM meetings"
            ).fetchall()
        finally:
            if source.in_transaction:
                source.rollback()
            source.close()

        def valid_text(value, *, required=False):
            if not isinstance(value, str) or (required and not value.strip()):
                raise ValueError("The backup contains invalid meeting or folder text.")
            try:
                value.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise ValueError("The backup contains invalid meeting or folder text.") from exc
            return value

        def valid_id(value, *, nullable=False):
            if value is None and nullable:
                return None
            if not isinstance(value, str):
                raise ValueError("The backup contains invalid meeting or folder IDs.")
            try:
                parsed = str(UUID(value))
            except ValueError as exc:
                raise ValueError("The backup contains invalid meeting or folder IDs.") from exc
            if parsed != value:
                raise ValueError("The backup contains invalid meeting or folder IDs.")
            return parsed

        folders = []
        folder_ids = set()
        sibling_keys = set()
        # A synced library may hold same-name sibling folders from two devices;
        # keep both, giving all but the lowest ID a distinct local key.
        for identifier, name, _stored_key, parent_id in sorted(
            folder_rows, key=lambda row: str(row[0])
        ):
            identifier = valid_id(identifier)
            name = valid_text(name, required=True)
            parent_id = valid_id(parent_id, nullable=True)
            name_key = _key(name)
            if not name_key or identifier in folder_ids:
                raise ValueError("The backup contains invalid or duplicate folders.")
            sibling_key = (parent_id, name_key)
            if sibling_key in sibling_keys:
                name_key = "sync-duplicate:" + identifier
            sibling_keys.add(sibling_key)
            folder_ids.add(identifier)
            folders.append((identifier, name, name_key, parent_id))
        if any(parent_id is not None and parent_id not in folder_ids
               for _identifier, _name, _key_value, parent_id in folders):
            raise ValueError("The backup contains invalid folder references.")

        folder_parents = {identifier: parent_id
                          for identifier, _name, _name_key, parent_id in folders}
        for identifier in folder_ids:
            seen = set()
            parent_id = identifier
            while parent_id is not None:
                if parent_id in seen:
                    raise ValueError("The backup contains a cyclic folder hierarchy.")
                seen.add(parent_id)
                parent_id = folder_parents[parent_id]

        meetings = []
        meeting_ids = set()
        for identifier, name, url, folder_id, deleted in meeting_rows:
            identifier = valid_id(identifier)
            name = valid_text(name, required=True)
            url = valid_text(url)
            folder_id = valid_id(folder_id, nullable=True)
            if identifier in meeting_ids or type(deleted) is not int or deleted not in (0, 1):
                raise ValueError("The backup contains invalid or duplicate meetings.")
            if folder_id is not None and folder_id not in folder_ids:
                raise ValueError("The backup contains invalid folder references.")
            meeting_ids.add(identifier)
            meetings.append((identifier, name, url, folder_id, deleted))

        with self._write():
            self._db.execute("DELETE FROM meetings")
            self._db.execute("DELETE FROM folders")
            self._db.executemany(
                "INSERT INTO folders(id,name,name_key,parent_id) VALUES(?,?,?,?)",
                folders,
            )
            self._db.executemany(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,?,?)",
                meetings,
            )

    @_storage_errors
    def _transfer_snapshot(self):
        """Return a consistent snapshot, including empty folders but not Trash."""
        with self._write():
            return self.list_folders(), self.list_meetings()

    @_storage_errors
    def _merge_transfer(self, folders, meetings, *, preview=False):
        """Merge a validated, parent-first archive; Trash uses the deleted flag."""
        with self._write():
            local_folders = self.list_folders()
            local_meetings = self.list_meetings(include_deleted=True)
            try:
                by_id = {str(UUID(row["id"])): row for row in local_folders}
                known = {str(UUID(row["id"])) for row in local_meetings}
            except (ValueError, TypeError, AttributeError):
                raise ValueError("The meeting library contains invalid IDs.") from None
            if len(by_id) != len(local_folders) or len(known) != len(local_meetings):
                raise ValueError("The meeting library contains duplicate IDs.")
            siblings = {(row["parent_id"], _key(row["name"])): row
                        for row in local_folders}
            resolved = {}
            added_folders = 0
            for folder in folders:
                parent = resolved.get(folder["parentID"])
                key = (parent, _key(folder["name"]))
                local = by_id.get(folder["id"]) or siblings.get(key)
                if local is None:
                    if not preview:
                        self._db.execute(
                            "INSERT INTO folders (id, name, name_key, parent_id) VALUES (?, ?, ?, ?)",
                            (folder["id"], folder["name"], key[1], parent),
                        )
                    local = {"id": folder["id"]}
                    by_id[folder["id"]] = local
                    siblings[key] = local
                    added_folders += 1
                resolved[folder["id"]] = local["id"]
            added_meetings = 0
            for meeting in meetings:
                if meeting["id"] in known:
                    continue
                if not preview:
                    self._db.execute(
                        "INSERT INTO meetings (id, name, url, folder_id) VALUES (?, ?, ?, ?)",
                        (meeting["id"], meeting["name"], meeting["link"],
                         resolved.get(meeting["folderID"])),
                    )
                added_meetings += 1
            return {
                "folders_added": added_folders,
                "meetings_added": added_meetings,
                "meetings_skipped": len(meetings) - added_meetings,
            }
