from concurrent.futures import Future
from datetime import datetime, timezone
from types import SimpleNamespace

from perspective_meetings.reminder_icloud import ICloudReminderPoller


class AccountStore:
    def __init__(self, account):
        self.account = account

    def load(self):
        return self.account


class Executor:
    def __init__(self):
        self.calls = []
        self.futures = []

    def submit(self, fn, *args, **kwargs):
        self.calls.append((fn, args, kwargs))
        future = Future()
        self.futures.append(future)
        return future

    def shutdown(self, **kwargs):
        self.closed = kwargs


def test_disabled_and_missing_password_never_fetch():
    executor = Executor()
    accounts = AccountStore({"email": "user@example.com", "password": ""})
    poller = ICloudReminderPoller(".", account_store=accounts, executor=executor)
    now = datetime.now(timezone.utc)
    assert poller.poll(False, now, 15) == ([], False, "")
    assert "password" in poller.poll(True, now, 15)[2]
    assert executor.calls == []
    poller.close()


def test_background_feed_discards_stale_account_and_reports_partial():
    executor = Executor()
    accounts = AccountStore({"email": "one@example.com", "password": "one"})
    poller = ICloudReminderPoller(".", account_store=accounts, executor=executor, clock=lambda: 0)
    now = datetime.now(timezone.utc)
    try:
        poller.poll(True, now, 15)
        accounts.account = {"email": "two@example.com", "password": "two"}
        executor.futures[0].set_result(SimpleNamespace(status="complete", events=[], message=""))
        assert poller.poll(True, now, 15) == ([], False, "")
        assert len(executor.calls) == 2
        executor.futures[1].set_result(
            SimpleNamespace(status="partial", events=[], message="Some events were omitted.")
        )
        assert poller.poll(True, now, 15) == ([], False, "Some events were omitted.")
        assert len(executor.calls) == 2
        assert poller.poll(False, now, 15) == ([], False, "")
    finally:
        poller.close()


def test_disabling_discards_in_flight_result_even_if_reenabled():
    executor = Executor()
    accounts = AccountStore({"email": "user@example.com", "password": "password"})
    poller = ICloudReminderPoller(".", account_store=accounts, executor=executor, clock=lambda: 0)
    now = datetime.now(timezone.utc)
    try:
        poller.poll(True, now, 15)
        poller.poll(False, now, 15)
        executor.futures[0].set_result(
            SimpleNamespace(status="partial", events=[], message="Obsolete result")
        )
        assert poller.poll(True, now, 15) == ([], False, "")
        assert len(executor.calls) == 2
    finally:
        poller.close()


def test_failed_fetch_reports_error_and_retries_after_interval():
    executor = Executor()
    accounts = AccountStore({"email": "user@example.com", "password": "password"})
    seconds = [0]
    poller = ICloudReminderPoller(
        ".", account_store=accounts, executor=executor, clock=lambda: seconds[0]
    )
    now = datetime.now(timezone.utc)
    try:
        poller.poll(True, now, 15)
        executor.futures[0].set_exception(OSError("private network detail"))
        events, complete, problem = poller.poll(True, now, 15)
        assert events == [] and not complete
        assert "failed" in problem and "private network detail" not in problem
        seconds[0] = 60
        poller.poll(True, now, 15)
        assert len(executor.calls) == 2
    finally:
        poller.close()
