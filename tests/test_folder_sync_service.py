import json
from uuid import uuid4

import pytest

from perspective_meetings import folder_sync_journal as journal
from perspective_meetings import folder_sync_service as service
from perspective_meetings import folder_sync_storage as storage
from perspective_meetings.library import Library


def test_two_windows_libraries_reconcile_edits_and_preserve_conflicts(tmp_path):
    collection = str(uuid4())
    storage.create_collection(tmp_path, collection)
    left = Library(":memory:")
    right = Library(":memory:")
    try:
        for library in (left, right):
            with library._write():
                journal.initialize(library._db, collection, str(uuid4()))
        folder = left.add_folder("Work")
        meeting = left.add_meeting("Original", "https://example.org", folder)
        assert service.sync_once(left, tmp_path)["published"] == 2
        assert service.sync_once(right, tmp_path)["applied"] == 2
        right.edit_meeting(meeting, "Right", "https://example.org", folder)
        service.sync_once(right, tmp_path)
        assert service.sync_once(left, tmp_path)["applied"] == 1
        assert left.list_meetings()[0]["name"] == "Right"
        left.edit_meeting(meeting, "Left offline", "https://example.org", folder)
        right.edit_meeting(meeting, "Right offline", "https://example.org", folder)
        service.sync_once(left, tmp_path)
        outcome = service.sync_once(right, tmp_path)
        assert outcome["pending"] == 1
        assert outcome["conflicts"] == 1
        assert outcome["queued"] == 0
        assert right.list_meetings()[0]["name"] == "Right offline"
    finally:
        left.close()
        right.close()


def test_missing_history_stops_publication_without_losing_queued_edit(tmp_path):
    collection = str(uuid4())
    storage.create_collection(tmp_path, collection)
    library = Library(":memory:")
    try:
        with library._write():
            journal.initialize(library._db, collection, str(uuid4()))
        meeting = library.add_meeting("Original", "https://example.org")
        service.sync_once(library, tmp_path)
        old_id = library._db.execute(
            "SELECT operation_id FROM folder_sync_operations WHERE pending=0"
        ).fetchone()[0]
        library.edit_meeting(meeting, "Queued", "https://example.org")
        (tmp_path / storage.DIRECTORY / "operations" / (old_id + ".json")).unlink()
        with pytest.raises(ValueError, match="missing"):
            service.sync_once(library, tmp_path)
        assert library.list_meetings()[0]["name"] == "Queued"
        assert len(journal.pending(library._db)) == 1
    finally:
        library.close()


def test_retry_after_publication_before_acknowledgement(tmp_path, monkeypatch):
    collection = str(uuid4())
    storage.create_collection(tmp_path, collection)
    library = Library(":memory:")
    try:
        with library._write():
            journal.initialize(library._db, collection, str(uuid4()))
        library.add_meeting("Original", "https://example.org")
        original_mark = journal.mark_published

        def fail_mark(*_args):
            raise RuntimeError("interrupted before acknowledgement")

        monkeypatch.setattr(journal, "mark_published", fail_mark)
        with pytest.raises(RuntimeError, match="interrupted"):
            service.sync_once(library, tmp_path)
        assert len(journal.pending(library._db)) == 1
        assert len(storage.inspect(tmp_path)[1]) == 1
        monkeypatch.setattr(journal, "mark_published", original_mark)
        assert service.sync_once(library, tmp_path)["published"] == 1
        assert journal.pending(library._db) == ()
        assert len(storage.inspect(tmp_path)[1]) == 1
    finally:
        library.close()


def test_changed_previously_observed_operation_blocks_outbox(tmp_path):
    collection = str(uuid4())
    storage.create_collection(tmp_path, collection)
    library = Library(":memory:")
    try:
        with library._write():
            journal.initialize(library._db, collection, str(uuid4()))
        meeting = library.add_meeting("Original", "https://example.org")
        service.sync_once(library, tmp_path)
        old_id = library._db.execute(
            "SELECT operation_id FROM folder_sync_operations WHERE pending=0"
        ).fetchone()[0]
        library.edit_meeting(meeting, "Queued", "https://example.org")
        path = tmp_path / storage.DIRECTORY / "operations" / (old_id + ".json")
        changed = json.loads(path.read_text(encoding="utf-8"))
        changed["changes"][0]["value"]["name"] = "Changed externally"
        path.write_text(json.dumps(changed), encoding="utf-8")
        with pytest.raises(ValueError, match="has changed"):
            service.sync_once(library, tmp_path)
        assert library.list_meetings()[0]["name"] == "Queued"
        assert len(journal.pending(library._db)) == 1
    finally:
        library.close()
