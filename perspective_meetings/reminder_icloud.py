"""Background iCloud reminder snapshots; no network work runs on the GUI thread."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from .icloud_account import ICloudAccountError, ICloudAccountStore
from .icloud_reminder_feed import fetch_icloud_reminder_events
from .reminder_events import icloud_reminder_event


class ICloudReminderPoller:
    def __init__(self, data_dir, *, account_store=None, executor=None, clock=time.monotonic):
        self.account_store = account_store or ICloudAccountStore(data_dir)
        self.executor = executor or ThreadPoolExecutor(max_workers=1, thread_name_prefix="reminders")
        self.clock = clock
        self.future = None
        self.future_token = None
        self.future_window = None
        self.token = None
        self.generation = 0
        self.next_poll = 0
        self.events = []
        self.complete = False
        self.window = None
        self.problem = ""

    def _reset(self, token):
        self.generation += 1
        self.token = token
        self.events = []
        self.complete = False
        self.window = None
        self.problem = ""
        self.next_poll = 0

    def poll(self, enabled, now, max_lead):
        if not enabled:
            if self.token is not None:
                self._reset(None)
            return self.events, False, ""
        try:
            account = self.account_store.load()
        except (ICloudAccountError, OSError) as exc:
            self._reset(None)
            self.problem = str(exc)
            return self.events, False, self.problem
        if not account or not account["password"]:
            self._reset(None)
            self.problem = ("iCloud reminders need a saved iCloud account and an optionally "
                            "remembered app-specific password in Preferences.")
            return self.events, False, self.problem
        token = (account["email"], account["password"], max_lead)
        if token != self.token:
            self._reset(token)
        if self.future is not None and self.future.done():
            future, future_token, window = self.future, self.future_token, self.future_window
            self.future = self.future_token = self.future_window = None
            try:
                result = future.result()
            except (OSError, ValueError, RuntimeError):
                result = None
            if (token, self.generation) == future_token:
                if result is None:
                    self.events, self.complete = [], False
                    self.window = None
                    self.problem = "iCloud reminder refresh failed. Check your connection."
                elif result.status in ("complete", "partial"):
                    self.events = [icloud_reminder_event(event) for event in result.events]
                    self.complete = result.status == "complete"
                    self.window = window
                    self.problem = "" if self.complete else result.message
                else:
                    self.events, self.complete = [], False
                    self.window = None
                    self.problem = result.message
                self.next_poll = self.clock() + 60
        if self.future is None and self.clock() >= self.next_poll:
            self.future_token = (token, self.generation)
            self.future_window = (now - timedelta(days=1),
                                  now + timedelta(minutes=max_lead, days=1))
            self.future = self.executor.submit(
                fetch_icloud_reminder_events, account["email"], account["password"],
                *self.future_window, enabled=True,
            )
        return self.events, self.complete, self.problem

    def close(self):
        self._reset(None)
        self.future_token = self.future_window = None
        self.executor.shutdown(wait=False, cancel_futures=True)
