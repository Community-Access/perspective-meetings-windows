"""End-to-end folder-sync regression scenarios across several simulated devices.

Each "device" is a separate on-disk SQLite library joined through the real
setup path (preview -> connect) to one shared folder, then reconciled with
``folder_sync_service.sync_once`` exactly as the background worker does.
"""

import shutil
from uuid import uuid4

import pytest

from perspective_meetings import folder_sync_group_conflicts as review
from perspective_meetings import folder_sync_journal as journal
from perspective_meetings import folder_sync_service as service
from perspective_meetings import folder_sync_setup as setup
from perspective_meetings import folder_sync_storage as storage
from perspective_meetings.library import Library

LINK = "https://example.org/"


class Device:
    def __init__(self, root, name, shared):
        self.dir = root / name
        self.dir.mkdir()
        self.db = self.dir / "library.db"
        self.config = self.dir / "sync.json"
        self.shared = shared
        self.lib = Library(self.db)

    # ----------------------------------------------------------- lifecycle
    def join(self):
        self.lib.close()
        expected = setup.inspect(self.db, self.shared)
        setup.connect(self.db, self.config, self.shared, expected)
        self.lib = Library(self.db)

    def restart(self):
        self.lib.close()
        self.lib = Library(self.db)

    def sync(self):
        return service.sync_once(self.lib, self.shared)

    def close(self):
        self.lib.close()

    # ------------------------------------------------------------- queries
    def folder_paths(self):
        """Return {'A/B/C': id} for every folder, so hierarchy is compared by name path."""
        folders = {f["id"]: f for f in self.lib.list_folders()}

        def path(identifier):
            parts = []
            while identifier is not None:
                parts.append(folders[identifier]["name"])
                identifier = folders[identifier]["parent_id"]
            return "/".join(reversed(parts))

        return {path(identifier): identifier for identifier in folders}

    def tree(self):
        """Comparable view: {meeting name: (folder path or None, url, deleted)}."""
        paths = {v: k for k, v in self.folder_paths().items()}
        return {
            (m["id"], m["name"]): (paths.get(m["folder_id"]), m["url"], m["deleted"])
            for m in self.lib.list_meetings(include_deleted=True)
        }

    def folder(self, path):
        return self.folder_paths()[path]

    def records(self):
        """Exact native state by shared ID; tolerates same-name sibling folders."""
        return self.lib.list_folders(), self.lib.list_meetings(include_deleted=True)

    def review_groups(self):
        """Shared folder review groups; device-local S11 notices never converge."""
        return [group for group in review.read_groups(self.db)
                if group.repair and not group.notice]

    def notices(self):
        return [group for group in review.read_groups(self.db) if group.notice]

    def resolve(self, group, choose):
        """Resolve a review group; ``choose(record)`` returns the option label prefix."""
        selections = {}
        for record in group.records:
            prefix = choose(record)
            selections[(record.kind, record.identifier)] = next(
                index for index, option in enumerate(record.options)
                if option.label.startswith(prefix)
            )
        return review.resolve_group(self.db, group, selections)


@pytest.fixture
def world(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    devices = []

    def make(name):
        device = Device(tmp_path, name, shared)
        devices.append(device)
        return device

    yield make
    for device in devices:
        device.close()


def converge(*devices, rounds=3):
    """Sync every device repeatedly, as periodic checks would."""
    for _ in range(rounds):
        for device in devices:
            device.sync()


def assert_same(*devices):
    first = devices[0]
    for other in devices[1:]:
        assert other.folder_paths() == first.folder_paths()
        assert other.tree() == first.tree()


def assert_idle(*devices):
    for device in devices:
        outcome = device.sync()
        assert outcome["applied"] == 0, outcome
        assert outcome["published"] == 0, outcome
        assert outcome["queued"] == 0, outcome
        assert outcome["pending"] == 0, outcome
        assert outcome["conflicts"] == 0, outcome
        assert outcome["blocked"] == 0, outcome
        assert outcome["missing_dependencies"] == 0, outcome


def assert_same_records(*devices):
    first = devices[0].records()
    for other in devices[1:]:
        assert other.records() == first


# --------------------------------------------------------------- setup / join


def test_join_merges_two_existing_libraries_without_duplicates(world):
    a, b = world("a"), world("b")
    work = a.lib.add_folder("Work")
    a.lib.add_meeting("Standup", LINK + "a", work)
    home = b.lib.add_folder("Home")
    b.lib.add_meeting("Book club", LINK + "b", home)
    b.lib.add_meeting("Top level", LINK + "c")
    a.join()
    a.sync()
    b.join()
    converge(a, b)
    assert set(a.folder_paths()) == {"Work", "Home"}
    assert_same(a, b)
    assert len(a.lib.list_meetings()) == 3
    assert_idle(a, b)


def test_two_meetings_with_same_name_stay_distinct(world):
    a, b = world("a"), world("b")
    a.lib.add_meeting("Standup", LINK + "a")
    b.lib.add_meeting("Standup", LINK + "a")
    a.join()
    a.sync()
    b.join()
    converge(a, b)
    assert [m["name"] for m in a.lib.list_meetings()] == ["Standup", "Standup"]
    assert_same(a, b)


def test_restart_does_not_republish_or_duplicate(world):
    a, b = world("a"), world("b")
    a.lib.add_meeting("Standup", LINK, a.lib.add_folder("Work"))
    a.join()
    b.join()
    converge(a, b)
    a.restart()
    b.restart()
    assert_idle(a, b)
    assert_same(a, b)


# ------------------------------------------------- same folder / other folder


def test_new_meeting_in_shared_folder_appears_in_same_folder(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    work = a.lib.add_folder("Work")
    converge(a, b)
    b.lib.add_meeting("Retro", LINK + "retro", b.folder("Work"))
    converge(a, b)
    meeting = next(m for m in a.lib.list_meetings() if m["name"] == "Retro")
    assert meeting["folder_id"] == work
    assert_same(a, b)
    assert_idle(a, b)


def test_move_meeting_to_other_folder_and_back_to_top_level(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    work = a.lib.add_folder("Work")
    home = a.lib.add_folder("Home")
    meeting = a.lib.add_meeting("Call", LINK, work)
    converge(a, b)
    b.lib.edit_meeting(meeting, "Call", LINK, home)
    converge(a, b)
    assert a.lib.list_meetings()[0]["folder_id"] == home
    a.lib.edit_meeting(meeting, "Call renamed", LINK + "new", None)
    converge(a, b)
    record = b.lib.list_meetings()[0]
    assert (record["name"], record["url"], record["folder_id"]) == ("Call renamed", LINK + "new", None)
    assert_same(a, b)
    assert_idle(a, b)


def test_folder_rename_propagates(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    work = a.lib.add_folder("Work")
    a.lib.add_meeting("Call", LINK, work)
    converge(a, b)
    b.lib.edit_folder(work, "Office")
    converge(a, b)
    assert set(a.folder_paths()) == {"Office"}
    assert a.lib.list_meetings()[0]["folder_id"] == work
    assert_same(a, b)


# -------------------------------------------------------------- nested folders


def test_nested_hierarchy_created_on_one_device_rebuilds_on_the_other(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    work = a.lib.add_folder("Work")
    projects = a.lib.add_folder("Projects", work)
    alpha = a.lib.add_folder("Alpha", projects)
    deep = alpha
    for depth in range(8):
        deep = a.lib.add_folder(f"Level {depth}", deep)
    a.lib.add_meeting("Alpha sync", LINK + "alpha", alpha)
    a.lib.add_meeting("Deep", LINK + "deep", deep)
    converge(a, b)
    assert "Work/Projects/Alpha/Level 0/Level 1/Level 2/Level 3/Level 4/Level 5/Level 6/Level 7" \
        in b.folder_paths()
    assert_same(a, b)
    assert_idle(a, b)


def test_nested_folder_created_inside_folder_from_other_device(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    a.lib.add_folder("Work")
    converge(a, b)
    child = b.lib.add_folder("Clients", b.folder("Work"))
    b.lib.add_meeting("Acme", LINK + "acme", child)
    converge(a, b)
    assert "Work/Clients" in a.folder_paths()
    assert_same(a, b)


def test_move_nested_folder_to_new_parent(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    work = a.lib.add_folder("Work")
    personal = a.lib.add_folder("Personal")
    projects = a.lib.add_folder("Projects", work)
    a.lib.add_folder("Alpha", projects)
    converge(a, b)
    b.lib.edit_folder(projects, "Projects", personal)
    converge(a, b)
    assert set(a.folder_paths()) == {"Work", "Personal", "Personal/Projects",
                                     "Personal/Projects/Alpha"}
    assert_same(a, b)


def test_deleting_middle_folder_promotes_children_on_both_devices(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    work = a.lib.add_folder("Work")
    projects = a.lib.add_folder("Projects", work)
    a.lib.add_folder("Alpha", projects)
    a.lib.add_meeting("In projects", LINK, projects)
    converge(a, b)
    b.lib.delete_folder(projects)
    converge(a, b)
    assert set(a.folder_paths()) == {"Work", "Work/Alpha"}
    assert a.lib.list_meetings()[0]["folder_id"] == work
    assert_same(a, b)
    assert_idle(a, b)


# ------------------------------------------------------------ trash / restore


def test_trash_and_restore_propagate(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    meeting = a.lib.add_meeting("Call", LINK, a.lib.add_folder("Work"))
    converge(a, b)
    b.lib.delete_meeting(meeting)
    converge(a, b)
    assert a.lib.list_meetings() == []
    assert a.lib.list_meetings(include_deleted=True)[0]["deleted"] is True
    a.lib.restore_meeting(meeting)
    converge(a, b)
    restored = b.lib.list_meetings()[0]
    assert restored["folder_id"] is None  # restore goes to top level
    assert_same(a, b)


# ---------------------------------------------------------- three devices


def test_three_devices_converge(world):
    a, b, c = world("a"), world("b"), world("c")
    for device in (a, b, c):
        device.join()
    a.lib.add_folder("Work")
    converge(a, b, c)
    b.lib.add_folder("Team", b.folder("Work"))
    converge(a, b, c)
    c.lib.add_meeting("Planning", LINK + "plan", c.folder("Work/Team"))
    converge(a, b, c)
    assert_same(a, b, c)
    assert_idle(a, b, c)


# ------------------------------------------------- delivery order / providers


def test_child_arriving_before_parent_waits_then_applies(world, tmp_path):
    a = world("a")
    a.join()
    root = a.lib.add_folder("Work")
    a.sync()
    child = a.lib.add_folder("Projects", root)
    a.lib.add_meeting("Kickoff", LINK, child)
    a.sync()
    # Device B's provider has delivered only the newest operations so far.
    late = tmp_path / "late"
    shutil.copytree(a.shared, late)
    operations = sorted((late / storage.DIRECTORY / "operations").glob("*.json"),
                        key=lambda path: path.stat().st_mtime)
    held = operations[0]
    held_bytes = held.read_bytes()
    held.unlink()
    b = Device(tmp_path, "b", late)
    try:
        b.join()
        outcome = b.sync()
        assert outcome["applied"] == 0 or "Work" not in b.folder_paths()
        assert b.lib.list_meetings() == []
        held.write_bytes(held_bytes)
        converge(b)
        assert set(b.folder_paths()) == {"Work", "Work/Projects"}
        assert b.lib.list_meetings()[0]["folder_id"] == b.folder("Work/Projects")
    finally:
        b.close()


def test_repeated_sync_is_idempotent(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    a.lib.add_meeting("Call", LINK, a.lib.add_folder("Work"))
    converge(a, b, rounds=5)
    files = sorted(p.name for p in (a.shared / storage.DIRECTORY / "operations").iterdir())
    assert_idle(a, b)
    assert sorted(p.name for p in (a.shared / storage.DIRECTORY / "operations").iterdir()) == files


# ------------------------------------------- same folder name on two devices


def test_same_folder_name_created_on_two_devices_before_joining(world):
    """Both devices already have a top-level "Work" folder with different IDs.

    The spec forbids silent merging by name, but neither copy may be lost and
    the user must be able to see the problem: both folders are kept, both
    devices show the same tree and report one folder change to review.
    """
    a, b = world("a"), world("b")
    a.lib.add_meeting("From A", LINK + "a", a.lib.add_folder("Work"))
    b.lib.add_meeting("From B", LINK + "b", b.lib.add_folder("Work"))
    a.join()
    a.sync()
    b.join()
    converge(a, b)
    names = sorted(m["name"] for m in b.lib.list_meetings())
    outcome = b.sync()
    assert names == ["From A", "From B"], (
        f"device B is missing meetings: {names}; sync reported {outcome}")
    assert [f["name"] for f in b.lib.list_folders()] == ["Work", "Work"]
    assert_same_records(a, b)
    assert outcome["blocked"] == 1 and outcome["pending"] == 0, outcome
    assert a.sync()["blocked"] == 1

    # A same-name folder can still not be added locally beside them.
    with pytest.raises(ValueError, match="already exists"):
        a.lib.add_folder("Work")

    group, = b.review_groups()
    assert {record.kind for record in group.records} == {"folder"}
    keep = group.records[0].identifier
    b.resolve(group, lambda record: "Keep the name" if record.identifier == keep else "Rename")
    converge(a, b)
    assert sorted(f["name"] for f in a.lib.list_folders()) == ["Work", "Work (3)"]
    assert_same_records(a, b)
    assert_same(a, b)
    assert_idle(a, b)


def test_local_folder_edits_respect_names_of_synced_same_name_siblings(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    first = a.lib.add_folder("Clients")
    second = b.lib.add_folder("Clients")
    converge(a, b)
    # An unchanged save of either copy works; neither can take a taken name.
    for identifier in (first, second):
        a.lib.edit_folder(identifier, "Clients")
    plain = min(first, second)
    other = max(first, second)
    a.lib.edit_folder(plain, "Archive")
    with pytest.raises(ValueError, match="already exists"):
        a.lib.add_folder("clients")
    with pytest.raises(ValueError, match="already exists"):
        a.lib.edit_folder(plain, "Clients")
    a.lib.edit_folder(other, "Clients")
    converge(a, b)
    assert sorted(f["name"] for f in b.lib.list_folders()) == ["Archive", "Clients"]
    assert_same_records(a, b)
    assert_idle(a, b)


def test_same_folder_name_created_concurrently_after_joining(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    a.lib.add_meeting("From A", LINK + "a", a.lib.add_folder("Clients"))
    b.lib.add_meeting("From B", LINK + "b", b.lib.add_folder("Clients"))
    converge(a, b)
    outcome_a, outcome_b = a.sync(), b.sync()
    names_a = sorted(m["name"] for m in a.lib.list_meetings())
    names_b = sorted(m["name"] for m in b.lib.list_meetings())
    assert names_a == names_b == ["From A", "From B"], (
        f"A={names_a} {outcome_a}; B={names_b} {outcome_b}")
    assert_same_records(a, b)
    assert outcome_a["blocked"] == outcome_b["blocked"] == 1


# ---------------------------------------------- concurrent structural edits


def test_meeting_added_to_folder_deleted_on_other_device_is_not_lost(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    work = a.lib.add_folder("Work")
    converge(a, b)
    a.lib.delete_folder(work)
    b.lib.add_meeting("Added offline", LINK, b.folder("Work"))
    converge(a, b)
    # Device B must never lose its own meeting.
    assert [m["name"] for m in b.lib.list_meetings()] == ["Added offline"]
    # Either both devices show the meeting, or both report a conflict to resolve.
    outcome_a, outcome_b = a.sync(), b.sync()
    shown = "Added offline" in [m["name"] for m in a.lib.list_meetings()]
    assert (shown and a.folder_paths() == b.folder_paths()) or (
        outcome_a["conflicts"] and outcome_b["conflicts"]), (outcome_a, outcome_b)
    # Shown at the deleted folder's parent (top level) on both, and reviewable.
    assert_same_records(a, b)
    assert a.lib.list_meetings()[0]["folder_id"] is None
    assert outcome_a["blocked"] == outcome_b["blocked"] == 1
    assert outcome_a["pending"] == outcome_b["pending"] == 0

    group, = a.review_groups()
    assert {record.kind for record in group.records} == {"folder", "meeting"}
    a.resolve(group, lambda record: "Restore" if record.kind == "folder" else "Put back")
    converge(a, b)
    assert set(b.folder_paths()) == {"Work"}
    assert b.lib.list_meetings()[0]["folder_id"] == work
    assert_same_records(a, b)
    assert_idle(a, b)


def test_meeting_in_deleted_folder_can_stay_at_top_level(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    work = a.lib.add_folder("Work")
    converge(a, b)
    a.lib.delete_folder(work)
    b.lib.add_meeting("Added offline", LINK, b.folder("Work"))
    converge(a, b)
    group, = b.review_groups()
    b.resolve(group, lambda record: "Keep")
    converge(a, b)
    assert a.folder_paths() == b.folder_paths() == {}
    assert a.lib.list_meetings()[0]["folder_id"] is None
    assert_same_records(a, b)
    assert_idle(a, b)


def test_editing_a_repaired_meeting_publishes_its_shown_location(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    work = a.lib.add_folder("Work")
    converge(a, b)
    a.lib.delete_folder(work)
    meeting = b.lib.add_meeting("Added offline", LINK, b.folder("Work"))
    converge(a, b)
    # Unrelated saves do not publish the repaired location.
    a.lib.add_meeting("Unrelated", LINK + "other")
    assert len(journal.pending(a.lib._db)) == 1
    a.lib.edit_meeting(meeting, "Renamed", LINK, None)
    converge(a, b)
    assert {m["name"]: m["folder_id"] for m in b.lib.list_meetings()} == {
        "Renamed": None, "Unrelated": None}
    assert_same_records(a, b)
    assert_idle(a, b)


def test_concurrent_moves_into_each_other_do_not_create_cycle(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    x = a.lib.add_folder("X")
    y = a.lib.add_folder("Y")
    a.lib.add_meeting("In X", LINK + "x", x)
    converge(a, b)
    a.lib.edit_folder(x, "X", y)
    b.lib.edit_folder(y, "Y", x)
    converge(a, b)
    for device in (a, b):
        assert len(device.folder_paths()) == 2  # no cycle stored
    outcome_a, outcome_b = a.sync(), b.sync()
    assert a.folder_paths() == b.folder_paths() or (
        outcome_a["conflicts"] and outcome_b["conflicts"]), (outcome_a, outcome_b)
    # Neither move wins silently: both folders are shown at the top level.
    assert set(a.folder_paths()) == {"X", "Y"}
    assert_same_records(a, b)
    assert outcome_a["blocked"] == outcome_b["blocked"] == 1

    group, = b.review_groups()
    b.resolve(group, lambda record: "Move into" if record.identifier == y else "Keep")
    converge(a, b)
    assert set(a.folder_paths()) == {"X", "X/Y"}
    assert a.lib.list_meetings()[0]["folder_id"] == x
    assert_same_records(a, b)
    assert_idle(a, b)


def test_invalid_review_choice_is_rejected_without_changes(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    x = a.lib.add_folder("X")
    y = a.lib.add_folder("Y")
    converge(a, b)
    a.lib.edit_folder(x, "X", y)
    b.lib.edit_folder(y, "Y", x)
    converge(a, b)
    group, = a.review_groups()
    before = a.records()
    with pytest.raises(ValueError, match="folder problem"):
        a.resolve(group, lambda record: "Move into")
    assert a.records() == before
    assert journal.pending(a.lib._db) == ()
    assert a.review_groups() == [group]


def test_rejected_deleted_parent_choice_changes_nothing(world):
    """Putting the meeting back while keeping its folder deleted is rejected."""
    a, b = world("a"), world("b")
    a.join()
    b.join()
    work = a.lib.add_folder("Work")
    converge(a, b)
    a.lib.delete_folder(work)
    b.lib.add_meeting("Added offline", LINK, b.folder("Work"))
    converge(a, b)
    group, = a.review_groups()
    before = a.records()
    with pytest.raises(ValueError, match="folder problem"):
        a.resolve(group, lambda record: "Keep deleted" if record.kind == "folder" else "Put back")
    assert a.records() == before
    assert journal.pending(a.lib._db) == ()
    assert a.review_groups() == [group]
    files = sorted(p.name for p in (a.shared / storage.DIRECTORY / "operations").iterdir())
    converge(a, b)
    assert sorted(p.name for p in (a.shared / storage.DIRECTORY / "operations").iterdir()) == files


def test_rejected_same_name_choice_changes_nothing(world):
    """Keeping the name on both same-name folders is rejected."""
    a, b = world("a"), world("b")
    a.lib.add_meeting("From A", LINK + "a", a.lib.add_folder("Work"))
    b.lib.add_meeting("From B", LINK + "b", b.lib.add_folder("Work"))
    a.join()
    a.sync()
    b.join()
    converge(a, b)
    group, = b.review_groups()
    before = b.records()
    with pytest.raises(ValueError, match="folder problem"):
        b.resolve(group, lambda record: "Keep the name")
    assert b.records() == before
    assert journal.pending(b.lib._db) == ()
    assert b.review_groups() == [group]
    files = sorted(p.name for p in (a.shared / storage.DIRECTORY / "operations").iterdir())
    converge(a, b)
    assert sorted(p.name for p in (a.shared / storage.DIRECTORY / "operations").iterdir()) == files


def conflict_groups(device):
    return [group for group in review.read_groups(device.db) if not group.repair]


def review_case(world, case):
    """Two joined devices that both show the same folder review group."""
    a, b = world("a"), world("b")
    ids = {}
    if case == "same-name":
        a.lib.add_meeting("From A", LINK + "a", a.lib.add_folder("Work"))
        b.lib.add_meeting("From B", LINK + "b", b.lib.add_folder("Work"))
        a.join()
        a.sync()
        b.join()
    else:
        a.join()
        b.join()
    if case == "deleted-parent":
        work = a.lib.add_folder("Work")
        converge(a, b)
        a.lib.delete_folder(work)
        b.lib.add_meeting("Added offline", LINK, b.folder("Work"))
    elif case == "cycle":
        ids["x"] = a.lib.add_folder("X")
        ids["y"] = a.lib.add_folder("Y")
        a.lib.add_meeting("In X", LINK + "x", ids["x"])
        converge(a, b)
        a.lib.edit_folder(ids["x"], "X", ids["y"])
        b.lib.edit_folder(ids["y"], "Y", ids["x"])
    converge(a, b)
    group_a, = a.review_groups()
    group_b, = b.review_groups()
    assert group_a == group_b
    if case == "same-name":
        ids["first"], ids["second"] = sorted(r.identifier for r in group_a.records)
    return a, b, group_a, group_b, ids


def everything(device):
    """Every meeting (including Trash), so a test can prove nothing was lost."""
    return sorted(m["id"] for m in device.lib.list_meetings(include_deleted=True))


def finish_reviews(a, b):
    """Resolve remaining conflicts on A (keeping its version), then any folder review."""
    for group in conflict_groups(a):
        selections = {
            (record.kind, record.identifier): next(
                index for index, option in enumerate(record.options)
                if option.device == "this PC")
            for record in group.records
        }
        review.resolve_group(a.db, group, selections)
    converge(a, b)
    for group in a.review_groups():
        a.resolve(group, lambda record: record.options[0].label)
        converge(a, b)


# Choices that overlap: both devices publish a value for the same record.
OVERLAPPING = {
    "deleted-parent": (
        lambda ids: lambda r: "Restore" if r.kind == "folder" else "Put back",
        lambda ids: lambda r: "Restore" if r.kind == "folder" else "Keep",
    ),
    "cycle": (
        lambda ids: lambda r: "Keep",
        lambda ids: lambda r: "Move into" if r.identifier == ids["y"] else "Keep",
    ),
}


@pytest.mark.parametrize("case", sorted(OVERLAPPING))
def test_simultaneous_review_becomes_ordinary_conflict_then_converges(world, case):
    """PRD checklist 22: both devices resolve the same review group differently."""
    a, b, group_a, group_b, ids = review_case(world, case)
    records = everything(a)
    choose_a, choose_b = (make(ids) for make in OVERLAPPING[case])

    # Both resolve while offline (no sync in between).
    a.resolve(group_a, choose_a)
    b.resolve(group_b, choose_b)
    converge(a, b)

    # An ordinary concurrent-heads conflict, the same on both; nothing lost.
    outcome_a, outcome_b = a.sync(), b.sync()
    assert outcome_a["conflicts"] == outcome_b["conflicts"] == 1, (outcome_a, outcome_b)
    assert outcome_a["conflicts"] == len(conflict_groups(a))
    assert outcome_b["conflicts"] == len(conflict_groups(b))
    assert outcome_a["conflicting_records"] >= 1
    assert outcome_a["blocked"] == outcome_b["blocked"] == 0
    assert outcome_a["missing_dependencies"] == outcome_b["missing_dependencies"] == 0
    assert [[(r.kind, r.identifier, r.heads) for r in g.records] for g in conflict_groups(a)] \
        == [[(r.kind, r.identifier, r.heads) for r in g.records] for g in conflict_groups(b)]
    assert everything(a) == everything(b) == records

    # Resolving it converges both devices.
    finish_reviews(a, b)
    assert conflict_groups(a) == conflict_groups(b) == []
    assert a.review_groups() == b.review_groups() == []
    assert everything(a) == records
    assert_same_records(a, b)
    assert_same(a, b)
    assert_idle(a, b)


# Choices that touch different records: they combine without a conflict.
DISJOINT = {
    "deleted-parent": (
        lambda ids: lambda r: "Restore" if r.kind == "folder" else "Put back",
        lambda ids: lambda r: "Keep",
    ),
    "cycle": (
        lambda ids: lambda r: "Move into" if r.identifier == ids["y"] else "Keep",
        lambda ids: lambda r: "Move into" if r.identifier == ids["x"] else "Keep",
    ),
    "same-name": (
        lambda ids: lambda r: "Keep the name" if r.identifier == ids["first"] else "Rename",
        lambda ids: lambda r: "Keep the name" if r.identifier == ids["second"] else "Rename",
    ),
}


@pytest.mark.parametrize("case", sorted(DISJOINT))
def test_simultaneous_review_of_different_records_combines_and_converges(world, case):
    """Scenario 22 when the two choices publish different records: no conflict."""
    a, b, group_a, group_b, ids = review_case(world, case)
    records = everything(a)
    choose_a, choose_b = (make(ids) for make in DISJOINT[case])
    a.resolve(group_a, choose_a)
    b.resolve(group_b, choose_b)
    converge(a, b)
    finish_reviews(a, b)
    assert conflict_groups(a) == conflict_groups(b) == []
    assert a.review_groups() == b.review_groups() == []
    assert everything(a) == records
    assert_same_records(a, b)
    assert_same(a, b)
    assert_idle(a, b)


def test_status_counts_conflict_groups_like_review(world):
    """Main-window "conflicts" equals the groups Review conflicts lists (S10)."""
    a, b = world("a"), world("b")
    a.join()
    b.join()
    work = a.lib.add_folder("Work")
    sub = a.lib.add_folder("Sub", work)
    meetings = [a.lib.add_meeting(name, LINK, sub) for name in ("One", "Two")]
    converge(a, b)
    # Deleting "Sub" promotes both meetings in one operation, so the three
    # records form one review group.
    a.lib.delete_folder(sub)
    converge(a, b)
    for device, suffix in ((a, "A"), (b, "B")):
        for meeting in meetings:
            device.lib.edit_meeting(meeting, f"{meeting[:4]} {suffix}", LINK, work)
    converge(a, b)
    for device in (a, b):
        outcome = device.sync()
        groups = conflict_groups(device)
        assert outcome["conflicts"] == len(groups) == 1, outcome
        assert outcome["conflicting_records"] == 2, outcome
        assert len(groups[0].records) == 3


def test_mac_and_windows_metadata_files_do_not_stop_sync(world):
    """S7: Finder and Explorer files in the shared folder are ignored, never removed."""
    a, b = world("a"), world("b")
    a.join()
    b.join()
    a.lib.add_meeting("Call", LINK, a.lib.add_folder("Work"))
    converge(a, b)
    base = a.shared / storage.DIRECTORY
    placed = []
    for part in (base, base / "collections", base / "operations"):
        for name in (".DS_Store", "desktop.ini", "Thumbs.db", ".localized", "._Work.json"):
            (part / name).write_bytes(b"metadata")
            placed.append(part / name)
    b.lib.add_meeting("After Mac opened it", LINK + "mac", b.folder("Work"))
    converge(a, b)
    assert_same(a, b)
    assert_idle(a, b)
    assert all(path.read_bytes() == b"metadata" for path in placed)
    # A provider conflict copy still stops the scan, and nothing is deleted.
    original = next(base.glob("operations/*-*-*-*-*.json"))
    copy = original.with_name(original.stem + " (1).json")
    copy.write_bytes(original.read_bytes())
    with pytest.raises(ValueError):
        a.sync()
    assert copy.exists() and original.exists()


def test_large_library_round_trip(world):
    a, b = world("a"), world("b")
    folders = [None]
    for index in range(40):
        parent = folders[index // 4] if index else None
        folders.append(a.lib.add_folder(f"Folder {index}", parent))
    for index in range(600):
        a.lib.add_meeting(f"Meeting {index}", f"{LINK}{index}", folders[index % len(folders)])
    a.join()
    a.sync()
    b.join()
    converge(a, b, rounds=2)
    assert len(b.lib.list_meetings()) == 600
    assert_same(a, b)
    assert_idle(a, b)


def test_collection_marker_is_never_duplicated_by_second_join(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    markers = list((a.shared / storage.DIRECTORY / "collections").glob("*.json"))
    assert len(markers) == 1
    assert journal.configured(b.lib._db)


def test_unrelated_collection_id_is_rejected(world, tmp_path):
    a = world("a")
    a.join()
    other = tmp_path / "other"
    other.mkdir()
    storage.create_collection(other, str(uuid4()))
    a.shared = other
    with pytest.raises(ValueError):
        a.sync()


# ---------------------------------------------------------------- recommendations
def recommended(group):
    """``{record label prefix -> chosen option}`` for the preselected recommendation."""
    chosen = dict(group.recommendation)
    return {
        record.identifier: record.options[chosen[(record.kind, record.identifier)]]
        for record in group.records
    } if chosen else {}


def test_recommendation_deleted_folder_with_items_restores_and_puts_back(world):
    a, b, group_a, group_b, _ids = review_case(world, "deleted-parent")
    for group in (group_a, group_b):
        picks = recommended(group)
        assert {option.label.split(" ")[0] for option in picks.values()} == {"Restore", "Put"}
        assert "restore the deleted folder" in group.recommendation_reason
    # Preselected only: nothing changed until someone resolves.
    assert a.sync()["blocked"] == b.sync()["blocked"] == 1
    a.resolve(group_a, lambda record: "Restore" if record.kind == "folder" else "Put back")
    converge(a, b)
    assert_idle(a, b)
    assert b.lib.list_meetings()[0]["folder_id"] == b.folder("Work")


def test_recommendation_cycle_keeps_both_folders_at_top_level(world):
    _a, _b, group_a, group_b, _ids = review_case(world, "cycle")
    for group in (group_a, group_b):
        picks = recommended(group)
        assert picks and all(option.label.startswith("Keep") for option in picks.values())
        assert "top level" in group.recommendation_reason


def test_recommendation_same_name_more_meetings_keeps_name(world):
    a, b = world("a"), world("b")
    work_a = a.lib.add_folder("Work")
    a.lib.add_meeting("One", LINK + "1", work_a)
    a.lib.add_meeting("Two", LINK + "2", work_a)
    work_b = b.lib.add_folder("Work")
    b.lib.add_meeting("Three", LINK + "3", work_b)
    a.join()
    a.sync()
    b.join()
    converge(a, b)
    for device in (a, b):
        group, = device.review_groups()
        picks = recommended(group)
        assert picks[work_a].label.startswith("Keep the name")
        assert picks[work_b].label.startswith("Rename")
        assert "more meetings" in group.recommendation_reason


def test_recommendation_same_name_tie_goes_to_lowest_folder_id_on_every_device(world):
    a, b = world("a"), world("b")
    work_a = a.lib.add_folder("Work")
    work_b = b.lib.add_folder("Work")
    a.join()
    a.sync()
    b.join()
    converge(a, b)
    low, high = sorted((work_a, work_b), key=lambda folder: str(folder).lower())
    for device in (a, b):
        group, = device.review_groups()
        picks = recommended(group)
        assert picks[low].label.startswith("Keep the name")
        assert picks[high].label.startswith("Rename")
        assert "same number of meetings" in group.recommendation_reason
        assert "this PC" not in group.recommendation_reason


def test_recommendation_edit_beats_trash_and_none_for_two_edits(world):
    a, b = world("a"), world("b")
    a.join()
    b.join()
    trashed = a.lib.add_meeting("Standup", LINK + "s")
    edited = a.lib.add_meeting("Budget review", LINK + "b?pwd=SECRET")
    converge(a, b)
    a.lib.delete_meeting(trashed)
    b.lib.edit_meeting(trashed, "Daily standup", LINK + "s")
    a.lib.edit_meeting(edited, "Budget review", LINK + "b?pwd=NEW")
    b.lib.edit_meeting(edited, "Budget meeting", LINK + "b?pwd=SECRET")
    converge(a, b)
    by_title = {group.title: group for group in conflict_groups(a)}
    trash = by_title["Meeting 'Standup': edited on one device, moved to Trash on another"]
    (pick,) = recommended(trash).values()
    assert pick.value["name"] == "Daily standup" and pick.device == "other device"
    assert "An edit is kept over a delete" in trash.recommendation_reason
    both = by_title["Meeting 'Budget review': edited on both devices"]
    assert both.recommendation == ()
    assert both.recommendation_reason == review.NO_RECOMMENDATION
    record, = both.records
    assert record.differences == (
        "Name: this PC 'Budget review', other device 'Budget meeting'",
        "Link: different (hidden)",
        "Folder: same (top level)",
        "State: same (active)",
    )
    for group in (trash, both):
        text = repr([(group.title, group.recommendation_reason,
                      [(r.label, r.differences, [o.label for o in r.options])
                       for r in group.records])])
        assert "SECRET" not in text and "example.org" not in text and "{" not in text
    # A preselected recommendation is never applied by reading it.
    assert len(conflict_groups(a)) == 2


# ---------------------------------------------------------------- S11 notices
def _resolved_put_back(world):
    """A puts a meeting back in its restored folder; B then has it at the top level."""
    a, b, group_a, _group_b, _ids = review_case(world, "deleted-parent")
    a.resolve(group_a, lambda record: "Restore" if record.kind == "folder" else "Put back")
    converge(a, b)
    meeting = b.lib.list_meetings()[0]
    assert meeting["folder_id"] == b.folder("Work")
    return a, b, meeting


def test_choice_undone_by_another_device_becomes_local_notice(world):
    a, b, meeting = _resolved_put_back(world)
    b.lib.edit_meeting(meeting["id"], meeting["name"], meeting["url"], None)
    b.sync()
    outcome = a.sync()
    assert outcome["notices"] == 1
    # Device-local: it never blocks convergence and the other device has none.
    assert outcome["blocked"] == outcome["conflicts"] == 0
    assert b.sync()["notices"] == 0 and b.notices() == []
    notice, = a.notices()
    assert notice.repair and notice.notice
    assert notice.description == (
        "On this PC you chose to put 'Added offline' back in 'Work'. "
        "Another device then kept it at the top level."
    )
    record, = notice.records
    assert [option.label for option in record.options] == [
        "Keep as it is now", "Apply my choice again: move it into 'Work'",
    ]
    assert dict(notice.recommendation) == {(record.kind, record.identifier): 0}
    assert "SECRET" not in repr(notice) and "example.org" not in repr(notice)
    # Keep as it is now: dismissed, nothing published.
    review.resolve_group(a.db, notice, {(record.kind, record.identifier): 0})
    outcome = a.sync()
    assert outcome["notices"] == 0 and outcome["published"] == 0
    assert a.notices() == []
    converge(a, b)
    assert_idle(a, b)
    assert a.lib.list_meetings()[0]["folder_id"] is None


def test_notice_apply_my_choice_again_publishes_ordinary_edit(world):
    a, b, meeting = _resolved_put_back(world)
    b.lib.edit_meeting(meeting["id"], meeting["name"], meeting["url"], None)
    converge(a, b)
    notice, = a.notices()
    record, = notice.records
    review.resolve_group(a.db, notice, {(record.kind, record.identifier): 1})
    assert a.sync()["published"] == 1
    converge(a, b)
    assert_idle(a, b)
    assert a.notices() == b.notices() == []
    for device in (a, b):
        assert device.lib.list_meetings()[0]["folder_id"] == device.folder("Work")


def test_edit_on_this_pc_or_matching_change_clears_the_remembered_choice(world):
    a, b, meeting = _resolved_put_back(world)
    # Edited on this PC: the choice is forgotten, so B's later move is no notice.
    a.lib.edit_meeting(meeting["id"], "Renamed here", meeting["url"], a.folder("Work"))
    converge(a, b)
    b.lib.edit_meeting(meeting["id"], "Renamed here", meeting["url"], None)
    converge(a, b)
    assert a.notices() == [] and a.sync()["notices"] == 0
