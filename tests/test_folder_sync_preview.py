from uuid import uuid4

import pytest

from perspective_meetings import folder_sync_journal as journal
from perspective_meetings import folder_sync_preview as preview
from perspective_meetings import folder_sync_storage as storage
from perspective_meetings.library import Library


def test_preview_is_read_only_and_requires_new_review_when_data_changes(tmp_path):
    library = Library(":memory:")
    try:
        library.add_meeting("Example", "https://example.org/private")
        before = preview.preview(library, tmp_path)
        assert before.local_meetings == 1
        assert before.collection_id is None
        assert not (tmp_path / storage.DIRECTORY).exists()
        assert "private" not in repr(before)
        with pytest.raises(RuntimeError, match="within a library transaction"):
            preview.require_unchanged(before, library, tmp_path)
        with library._write(sync=False):
            preview.require_unchanged(before, library, tmp_path)
        library.add_folder("New")
        with pytest.raises(ValueError, match="review the preview again"), library._write(sync=False):
            preview.require_unchanged(before, library, tmp_path)
    finally:
        library.close()


def test_preview_counts_matching_and_duplicate_records(tmp_path):
    collection = str(uuid4())
    storage.create_collection(tmp_path, collection)
    local = Library(":memory:")
    remote = Library(":memory:")
    try:
        with remote._write():
            journal.initialize(remote._db, collection, str(uuid4()))
        remote.add_meeting("Same name", "https://example.org")
        for identifier, payload in journal.pending(remote._db):
            storage.publish(tmp_path, collection, identifier, payload)
        local.add_meeting("Same name", "https://example.org/different")
        result = preview.preview(local, tmp_path)
        assert result.local_meetings == result.shared_meetings == 1
        assert result.matching_records == 0
        assert result.possible_duplicates == 1
        assert result.conflicting_records == 0
    finally:
        local.close()
        remote.close()


def test_preview_suggests_same_name_folders_without_matching_ids(tmp_path):
    collection = str(uuid4())
    storage.create_collection(tmp_path, collection)
    local, remote = Library(":memory:"), Library(":memory:")
    try:
        with remote._write():
            journal.initialize(remote._db, collection, str(uuid4()))
        remote.add_folder("Work")
        for identifier, payload in journal.pending(remote._db):
            storage.publish(tmp_path, collection, identifier, payload)
        local.add_folder("work")
        result = preview.preview(local, tmp_path)
        assert result.possible_duplicates == 1
        assert result.matching_records == 0
    finally:
        local.close()
        remote.close()


def test_preview_reports_incomplete_visible_history(tmp_path):
    collection = str(uuid4())
    storage.create_collection(tmp_path, collection)
    local = Library(":memory:")
    remote = Library(":memory:")
    try:
        with remote._write():
            journal.initialize(remote._db, collection, str(uuid4()))
        meeting = remote.add_meeting("Original", "https://example.org")
        remote.edit_meeting(meeting, "Revised", "https://example.org")
        identifier, payload = journal.pending(remote._db)[-1]
        storage.publish(tmp_path, collection, identifier, payload)
        result = preview.preview(local, tmp_path)
        assert result.incomplete_operations == 1
        assert result.shared_meetings == 0
    finally:
        local.close()
        remote.close()


def test_preview_distinguishes_matching_ids_from_conflicting_values(tmp_path):
    collection = str(uuid4())
    storage.create_collection(tmp_path, collection)
    local = Library(":memory:")
    remote = Library(":memory:")
    try:
        with remote._write():
            journal.initialize(remote._db, collection, str(uuid4()))
        meeting = remote.add_meeting("Original", "https://example.org")
        with local._write():
            local._db.execute(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,NULL,0)",
                (meeting, "Original", "https://example.org"),
            )
        identifier, payload = journal.pending(remote._db)[0]
        storage.publish(tmp_path, collection, identifier, payload)
        result = preview.preview(local, tmp_path)
        assert result.matching_records == 1
        assert result.conflicting_records == 0
        remote.edit_meeting(meeting, "Revised", "https://example.org")
        identifier, payload = journal.pending(remote._db)[-1]
        storage.publish(tmp_path, collection, identifier, payload)
        with pytest.raises(ValueError, match="review the preview again"), local._write(sync=False):
            preview.require_unchanged(result, local, tmp_path)
        result = preview.preview(local, tmp_path)
        assert result.matching_records == 0
        assert result.conflicting_records == 1
    finally:
        local.close()
        remote.close()
