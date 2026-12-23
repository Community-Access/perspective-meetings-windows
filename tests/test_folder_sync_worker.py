import threading
from uuid import uuid4

import pytest

from perspective_meetings import folder_sync_journal as journal
from perspective_meetings import folder_sync_storage as storage
from perspective_meetings import folder_sync_worker as worker_module
from perspective_meetings.folder_sync_worker import FolderSyncWorker
from perspective_meetings.library import Library


def test_worker_uses_separate_connection_and_reports_missing_folder(tmp_path):
    database = tmp_path / "meetings.sqlite"
    folder = tmp_path / "shared"
    folder.mkdir()
    collection = str(uuid4())
    storage.create_collection(folder, collection)
    library = Library(database)
    with library._write():
        journal.initialize(library._db, collection, str(uuid4()))
    library.add_meeting("Example", "https://example.org")
    received = []
    ready = threading.Event()

    def on_result(result, error):
        received.append((result, error))
        ready.set()

    worker = FolderSyncWorker(database, folder, 5, on_result)
    try:
        worker.start()
        assert ready.wait(10)
        assert received[-1][1] is None
        assert received[-1][0]["published"] == 1
        ready.clear()
        folder.rename(tmp_path / "unavailable")
        assert worker.request()
        assert ready.wait(10)
        assert received[-1][0] is None
        assert isinstance(received[-1][1], ValueError)
        assert library.list_meetings()[0]["name"] == "Example"
    finally:
        assert worker.close(10)
        library.close()


def test_requests_coalesce_and_pause_does_not_discard_library_work(tmp_path, monkeypatch):
    database = tmp_path / "meetings.sqlite"
    library = Library(database)
    library.close()
    entered, release, completed = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def sync(_library, _folder):
        calls.append(True)
        if len(calls) == 1:
            entered.set()
            assert release.wait(10)
        return {"published": 0}

    def report(_result, _error):
        if len(calls) == 2:
            completed.set()

    monkeypatch.setattr(worker_module, "sync_once", sync)
    worker = FolderSyncWorker(database, tmp_path, 5, report)
    try:
        worker.start()
        assert entered.wait(10)
        assert worker.request()
        assert worker.request()
        release.set()
        assert completed.wait(10)
        worker.pause()
        assert not worker.request()
        assert len(calls) == 2
        worker.resume()
    finally:
        release.set()
        assert worker.close(10)


def test_paused_worker_waits_until_resumed(tmp_path, monkeypatch):
    database = tmp_path / "meetings.sqlite"
    Library(database).close()
    ran = threading.Event()
    monkeypatch.setattr(
        worker_module, "sync_once", lambda *_args: ran.set() or {"published": 0}
    )
    worker = FolderSyncWorker(database, tmp_path, 5, lambda *_args: None)
    worker.pause()
    try:
        worker.start()
        assert not ran.wait(0.25)
        worker.resume()
        assert ran.wait(10)
    finally:
        assert worker.close(10)


@pytest.mark.parametrize("value", [0, 1441, True, 1.5, "5"])
def test_interval_is_validated(value, tmp_path):
    with pytest.raises(ValueError, match="interval"):
        FolderSyncWorker(tmp_path / "db", tmp_path, value, lambda *_args: None)


def test_unexpected_error_is_reported_and_the_worker_keeps_running(tmp_path, monkeypatch):
    # A malformed operation raising, say, KeyError used to end the sync thread
    # silently: no status change, and no further checks until a restart.
    database = tmp_path / "meetings.sqlite"
    Library(database).close()
    calls = []

    def sync(_library, _folder):
        calls.append(True)
        if len(calls) == 1:
            raise KeyError("private detail")
        return {"published": 0}

    monkeypatch.setattr(worker_module, "sync_once", sync)
    received, ready = [], threading.Event()

    def on_result(result, error):
        received.append((result, error))
        ready.set()

    worker = FolderSyncWorker(database, tmp_path, 5, on_result)
    try:
        worker.start()
        assert ready.wait(10)
        result, error = received[-1]
        assert result is None and isinstance(error, RuntimeError)
        assert "private detail" not in str(error)
        ready.clear()
        assert worker.request()
        assert ready.wait(10)
        assert received[-1] == ({"published": 0}, None)
    finally:
        assert worker.close(10)
