from contextlib import closing
from copy import deepcopy

import pytest

from perspective_meetings.cloud_library import CloudLibrary, local_archive, validated
from perspective_meetings.library import Library
from perspective_meetings.transfer import import_archive, preview_import

WORK = "10000000-0000-4000-8000-000000000001"
CHILD = "20000000-0000-4000-8000-000000000002"
ROOM = "30000000-0000-4000-8000-000000000003"
DELETED = "40000000-0000-4000-8000-000000000004"
URL = "https://example.org/room?pwd=a%2Bb&lang=en"
EMPTY = {"revision": "0", "folders": [], "meetings": [], "trash": []}
BASE = {
    "revision": "5",
    "folders": [{"id": CHILD, "name": "Design", "parentID": WORK},
                {"id": WORK, "name": "Work"}],
    "meetings": [{"id": ROOM, "name": "Weekly", "link": URL, "folderID": WORK}],
    "trash": [{"id": DELETED, "name": "Former", "link": "facetime:hello@example.org"}],
}


@pytest.fixture
def library(tmp_path):
    with closing(CloudLibrary(tmp_path, "first", BASE)) as result:
        yield result


def test_replacement_is_atomic_and_does_not_queue_downloads(library):
    assert library.cursor == "5"
    assert library.list_meetings()[0]["url"] == URL
    assert len(library.list_meetings(True)) == 2
    for bad in (dict(BASE, revision=6), dict(BASE, trash=BASE["meetings"]),
                dict(BASE, folders=[]), dict(BASE, meetings=None),
                dict(BASE, meetings=[dict(BASE["meetings"][0], link="file:///local")])):
        with pytest.raises(ValueError):
            library.download(bad)
        assert library.cursor == "5"
        assert len(library.list_meetings(True)) == 2
    assert library.download(EMPTY)
    assert not library.list_folders() and not library.list_meetings(True)
    assert library.cursor == "0" and library.next_operation() is None


def test_deleting_folder_moves_both_kinds_of_children_and_preserves_links(library):
    library.delete_folder(WORK)
    op = library.next_operation()
    assert op["baseRevision"] == "5"
    assert op["changes"] == {
        "deletedFolderIDs": [WORK],
        "folders": [{"id": CHILD, "name": "Design", "parentID": None}],
        "meetings": [{"id": ROOM, "name": "Weekly", "link": URL, "folderID": None}],
        "trash": [],
    }
    library.acknowledge(op, "6")
    assert library.cursor == "6" and not library.pending


def test_reopen_keeps_outbox_and_cursor_partitioned_by_account(tmp_path):
    with closing(CloudLibrary(tmp_path, "first", BASE)) as library:
        library.delete_meeting(ROOM)
        op = library.next_operation()
        assert op["changes"]["trash"][0]["folderID"] is None
        library.restore_meeting(ROOM)
        assert not library.download(EMPTY)
    with closing(CloudLibrary(tmp_path, "second", EMPTY)) as other:
        assert other.device == op["deviceID"]
        assert other.pending == 0 and not other.list_meetings(True)
    with closing(CloudLibrary(tmp_path, "first", EMPTY)) as reopened:
        assert reopened.pending == 2 and reopened.next_operation() == op
        with pytest.raises(ValueError):
            reopened.acknowledge(op, "7")
        assert reopened.next_operation() == op
        reopened.acknowledge(op, "6")
        restore = reopened.next_operation()
        assert restore["operationID"] != op["operationID"]
        assert restore["baseRevision"] == "6"
        assert restore["changes"]["meetings"][0]["folderID"] is None
        reopened.acknowledge(restore, "7")
        assert reopened.cursor == "7" and reopened.pending == 0


@pytest.mark.parametrize("name, link", [("a" * 513, URL), ("😀" * 257, URL),
                                        ("Test", "https://example.org/a b"),
                                        ("Test", "https://user:pass@example.org/path")])
def test_invalid_cloud_edit_rolls_back_native_row_and_queue(library, name, link):
    with pytest.raises(ValueError):
        library.add_meeting(name, link)
    assert not library.pending and len(library.list_meetings()) == 1


def test_preview_deduplicates_trash_and_maps_equivalent_folders_without_writing(library):
    with closing(Library(":memory:")) as local:
        work = local.add_folder("WORK")
        local.add_meeting("Local", URL, work)
        local.add_meeting("Trash here", URL)
        local.delete_meeting(next(m["id"] for m in local.list_meetings() if not m["folder_id"]))
        archive = local_archive(local)
        assert len(archive["meetings"]) == 1
        archive["meetings"].append(dict(BASE["trash"][0], folderID=None))
        assert preview_import(library, archive) == {
            "meetings_skipped": 1, "meetings_added": 1, "folders_added": 0,
        }
        assert not library.pending
        import_archive(library, archive)
        assert library.pending == 1
        assert library.next_operation()["changes"]["meetings"][0]["folderID"] == WORK
        assert len(local.list_meetings(True)) == 2


@pytest.mark.parametrize("keep", [True, False])
def test_review_retains_unrelated_edits_and_uses_a_fresh_id_only_after_choice(library, keep):
    library.edit_meeting(ROOM, "My draft", URL, WORK)
    op = library.next_operation()
    remote = deepcopy(BASE)
    remote["revision"] = "6"
    remote["meetings"][0]["name"] = "Online"
    remote["folders"][0]["name"] = "Remote folder"
    remote = validated(remote)
    assert len(library.review(remote)) == 1
    assert library.next_operation() == op
    library.resolve(remote, keep_edits=keep)
    assert "Remote folder" in {r["name"] for r in library.list_folders()}
    assert library.list_meetings()[0]["name"] == ("My draft" if keep else "Online")
    assert library.pending == int(keep)
    if keep:
        new = library.next_operation()
        assert new["baseRevision"] == "6" and new["operationID"] != op["operationID"]
        assert new["changes"]["folders"] == []


def test_review_cannot_create_dangling_references(library):
    library.add_meeting("New", URL, WORK)
    op = library.next_operation()
    with pytest.raises(ValueError):
        library.resolve(EMPTY, keep_edits=True)
    assert library.next_operation() == op
    assert library.cursor == "5"
