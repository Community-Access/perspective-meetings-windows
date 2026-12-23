"""Manage the per-device background meeting sync worker."""

from . import folder_sync_journal as journal
from .folder_sync_config import load_config
from .folder_sync_worker import FolderSyncWorker


class FolderSyncRuntime:
    def __init__(self, library, database_path, config_path, on_result):
        self._library = library
        self._database_path = database_path
        self._config_path = config_path
        self._on_result = on_result
        self._worker = None
        self._worker_key = None
        self._stopping = False
        self.generation = 0
        self.config = None

    def reload(self):
        config = load_config(self._config_path)
        if config is not None and config.connected:
            if not journal.configured(self._library._db):
                raise ValueError(
                    "Meeting sync settings exist, but this library has no sync history. "
                    "Review the folder setup before syncing."
                )
            collection, _device = journal._config(self._library._db)
            if config.collection_id != collection:
                raise ValueError(
                    "Meeting sync settings do not match this library. "
                    "Reconnect the original collection."
                )
        key = (config.folder, config.collection_id) if config and config.connected else None
        if self._worker is not None and (self._stopping or key != self._worker_key):
            self._library.set_outbox_change_notifier(None)
            if not self._stopping:
                self.generation += 1
            self._stopping = True
            if not self._worker.close(timeout=0):
                raise RuntimeError(
                    "The previous meeting sync check is still stopping. Try again shortly."
                )
            self._worker = None
            self._worker_key = None
            self._stopping = False
        if key is not None and self._worker is None:
            self.generation += 1
            generation = self.generation
            self._worker = FolderSyncWorker(
                self._database_path, config.folder, config.interval_minutes,
                lambda result, error: self._on_result(result, error, generation),
            )
            self._worker_key = key
            if config.paused:
                self._worker.pause()
            self._worker.start()
        elif self._worker is not None:
            self._worker.set_interval(config.interval_minutes)
            if config.paused:
                self._worker.pause()
            else:
                self._worker.resume()
        self.config = config
        self._library.set_outbox_change_notifier(
            self._worker.request if self._worker is not None and not config.paused else None
        )

    def request(self):
        if self._worker is None or self.config is None or not self.config.connected:
            raise ValueError("Configure meeting folder sync in Preferences first.")
        if self.config.paused:
            raise ValueError("Resume meeting folder sync in Preferences first.")
        if not self._worker.request():
            raise ValueError("Meeting folder sync is paused.")

    def close(self):
        self.generation += 1
        self._library.set_outbox_change_notifier(None)
        if self._worker is not None:
            self._stopping = True
            return self._worker.close(timeout=0)
        return True
