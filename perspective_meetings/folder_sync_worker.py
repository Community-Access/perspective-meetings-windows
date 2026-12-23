"""Serialized background reconciliation for the Windows meeting library."""

import logging
import sqlite3
import threading
import time
from pathlib import Path

from .folder_sync_service import sync_once
from .library import Library

_LOG = logging.getLogger(__name__)


class FolderSyncWorker:
    """Run folder scans on a dedicated thread with an independent database connection.

    The callback receives ``(result, error)`` on the worker thread. Callers must
    dispatch UI updates to the UI thread and discard callbacks after closing.
    """

    def __init__(self, database_path, folder, interval_minutes, on_result):
        if not callable(on_result):
            raise TypeError("A meeting sync result callback is required.")
        if str(database_path) == ":memory:":
            raise ValueError("Meeting sync requires a persistent library database.")
        self._database_path = Path(database_path)
        self._folder = Path(folder)
        self._interval = self._validate_interval(interval_minutes)
        self._on_result = on_result
        self._condition = threading.Condition()
        self._paused = False
        self._stopping = False
        self._requested = True
        self._last_check = time.monotonic()
        self._thread = threading.Thread(
            target=self._run, name="meeting-folder-sync", daemon=True
        )

    @staticmethod
    def _validate_interval(minutes):
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 1440:
            raise ValueError("Meeting sync interval must be from 1 to 1440 minutes.")
        return minutes * 60

    def start(self):
        self._thread.start()

    def request(self):
        """Request one pass, coalescing requests during an active pass."""
        with self._condition:
            if self._stopping:
                raise RuntimeError("Meeting sync worker is stopping.")
            if self._paused:
                return False
            self._requested = True
            self._condition.notify()
            return True

    def pause(self):
        """Prevent future passes; a pass already in progress may finish."""
        with self._condition:
            self._paused = True
            self._requested = False
            self._condition.notify()

    def resume(self):
        with self._condition:
            if self._stopping:
                raise RuntimeError("Meeting sync worker is stopping.")
            self._paused = False
            self._requested = True
            self._condition.notify()

    def set_interval(self, minutes):
        interval = self._validate_interval(minutes)
        with self._condition:
            self._interval = interval
            self._condition.notify()

    def close(self, timeout=None):
        """Stop after an active pass; return whether the thread has stopped."""
        with self._condition:
            self._stopping = True
            self._requested = False
            self._condition.notify()
        if self._thread.ident is not None:
            self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self):
        while True:
            with self._condition:
                while True:
                    if self._stopping:
                        return
                    if self._paused:
                        self._condition.wait()
                        continue
                    remaining = self._last_check + self._interval - time.monotonic()
                    if self._requested or remaining <= 0:
                        self._requested = False
                        break
                    self._condition.wait(remaining)
            result = None
            error = None
            try:
                library = Library(self._database_path)
                try:
                    result = sync_once(library, self._folder)
                finally:
                    library.close()
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
                error = exc
            except Exception as exc:  # noqa: BLE001 - keep the worker alive; report the pass as failed
                _LOG.error("Meeting sync pass failed unexpectedly (%s).", type(exc).__name__)
                error = RuntimeError("Meeting sync could not complete this check.")
            with self._condition:
                self._last_check = time.monotonic()
                stopping = self._stopping
            if not stopping:
                try:
                    self._on_result(result, error)
                except (RuntimeError, ValueError) as exc:
                    _LOG.error("Meeting sync result handler failed (%s).", type(exc).__name__)
