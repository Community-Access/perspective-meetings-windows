from dataclasses import replace

import pytest

from perspective_meetings import folder_sync_runtime as runtime
from perspective_meetings import folder_sync_setup as setup
from perspective_meetings.folder_sync_config import save_config
from perspective_meetings.library import Library


class FakeWorker:
    def __init__(self, _database, folder, interval, _callback):
        self.folder = folder
        self.interval = interval
        self.paused = False
        self.requests = 0
        self.stop_ready = True

    def start(self):
        pass

    def close(self, timeout):
        assert timeout == 0
        return self.stop_ready

    def request(self):
        self.requests += 1
        return not self.paused

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def set_interval(self, value):
        self.interval = value


def test_runtime_requests_after_committed_saves_and_respects_pause(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "FolderSyncWorker", FakeWorker)
    shared = tmp_path / "shared"
    shared.mkdir()
    database, config_path = tmp_path / "library.db", tmp_path / "sync.json"
    library = Library(database)
    config = setup.connect(database, config_path, shared, setup.inspect(database, shared))
    controller = runtime.FolderSyncRuntime(library, database, config_path, lambda *_: None)
    controller.reload()
    worker = controller._worker
    library.add_meeting("Example", "https://example.org")
    assert worker.requests == 1
    save_config(config_path, replace(config, paused=True, interval_minutes=11))
    controller.reload()
    library.add_meeting("Another", "https://example.org/another")
    assert worker.requests == 1
    assert worker.paused and worker.interval == 11
    with pytest.raises(ValueError, match="Resume"):
        controller.request()
    save_config(config_path, replace(config, paused=False))
    controller.reload()
    controller.request()
    assert worker.requests == 2
    controller.close()
    library.close()


def test_runtime_does_not_start_second_worker_while_previous_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "FolderSyncWorker", FakeWorker)
    shared = tmp_path / "shared"
    shared.mkdir()
    database, config_path = tmp_path / "library.db", tmp_path / "sync.json"
    library = Library(database)
    config = setup.connect(database, config_path, shared, setup.inspect(database, shared))
    controller = runtime.FolderSyncRuntime(library, database, config_path, lambda *_: None)
    controller.reload()
    worker = controller._worker
    worker.stop_ready = False
    save_config(config_path, replace(config, connected=False))
    with pytest.raises(RuntimeError, match="still stopping"):
        controller.reload()
    assert controller._worker is worker
    save_config(config_path, config)
    worker.stop_ready = True
    controller.reload()
    assert controller._worker is not worker
    save_config(config_path, replace(config, connected=False))
    controller.reload()
    assert controller._worker is None
    with pytest.raises(ValueError, match="Configure"):
        controller.request()
    library.close()
