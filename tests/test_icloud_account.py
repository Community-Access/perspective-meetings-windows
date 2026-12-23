import os
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

from perspective_meetings.icloud_account import ICloudAccountError, ICloudAccountStore

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")


def test_account_is_protected_and_password_can_be_forgotten(tmp_path):
    store = ICloudAccountStore(tmp_path)
    assert store.load() is None
    store.save(" user@example.test ", "test-app-password")
    assert store.load() == {"email": "user@example.test", "password": "test-app-password"}
    assert b"test-app-password" not in store.path.read_bytes()
    store.save("user@example.test")
    assert store.load() == {"email": "user@example.test", "password": ""}
    store.clear()
    assert store.load() is None


def test_invalid_saved_account_is_not_replaced(tmp_path):
    store = ICloudAccountStore(tmp_path)
    store.cache.save({"email": "user@example.test"})
    before = store.path.read_bytes()
    with pytest.raises(ICloudAccountError, match="invalid"):
        store.load()
    assert store.path.read_bytes() == before


def test_default_calendar_is_protected_and_validated(tmp_path):
    store = ICloudAccountStore(tmp_path)
    url = "https://caldav.icloud.com/calendar/"
    store.save("person@example.test", "secret", url)
    assert store.load()["default_calendar"] == url
    assert url.encode() not in store.path.read_bytes()
    with pytest.raises(ICloudAccountError, match="calendar"):
        store.save("person@example.test", "secret", "https://example.test/calendar")
    assert store.load()["default_calendar"] == url


def test_saved_calendars_and_timezone_validate_before_replacing_account(tmp_path):
    store = ICloudAccountStore(tmp_path)
    url = "https://caldav.icloud.com/calendar/"
    store.save("person@example.test", "secret", url, [[url, "Work"]], "America/Denver")
    saved = store.load()
    assert saved["calendars"] == [[url, "Work"]]
    assert saved["default_timezone"] == "America/Denver"
    with pytest.raises(ICloudAccountError, match="calendar list"):
        store.save("person@example.test", "secret", url, [["https://example.test/", "Invalid"]])
    with pytest.raises(ICloudAccountError, match="time zone"):
        store.save("person@example.test", "secret", url, [[url, "Work"]], "Invalid/Zone")
    assert store.load() == saved


def test_account_settings_discovers_and_saves_default_calendar(tmp_path, monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings import icloud_calendar
    from perspective_meetings.icloud_account_ui import ICloudAccountDialog

    app = wx.GetApp() or wx.App(False)
    store = ICloudAccountStore(tmp_path)
    store.save("person@example.test", "app-password")
    dialog = ICloudAccountDialog(None, tmp_path)
    url = "https://caldav.icloud.com/calendar/"
    closed = []
    client = SimpleNamespace(close=lambda: closed.append(True))
    monkeypatch.setattr(icloud_calendar, "connect",
                        lambda *_args: (client, None, [SimpleNamespace(name="Work", url=url)]))
    def submit(operation):
        future = Future()
        future.set_result(operation())
        return future
    monkeypatch.setattr(dialog.executor, "submit", submit)
    monkeypatch.setattr(dialog, "EndModal", lambda _code: None)
    try:
        dialog.on_find_calendars(None)
        dialog._finish_calendars(None)
        assert closed == [True]
        assert dialog.calendar_choice.GetItems() == ["No default; choose each time", "Work"]
        dialog.calendar_choice.SetSelection(1)
        assert dialog.timezone.GetItems()[0] == "America/New_York"
        assert "America/Denver" in dialog.timezone.GetItems()
        dialog.timezone.SetValue("Den")
        event = wx.CommandEvent(wx.wxEVT_TEXT, dialog.timezone.GetId())
        event.SetEventObject(dialog.timezone)
        dialog.timezone.GetEventHandler().ProcessEvent(event)
        assert dialog.timezone.GetValue() == "Den"
        assert "America/Denver" in dialog.timezone.GetItems()
        dialog.timezone.SetValue("America/Denver")
        dialog.on_save(None)
        assert store.load()["default_calendar"] == url
        assert store.load()["default_timezone"] == "America/Denver"
        assert store.load()["calendars"] == [[url, "Work"]]
        dialog.email.SetValue("other@example.test")
        dialog.remember.SetValue(False)
        dialog.on_save(None)
        assert "default_calendar" not in store.load()
    finally:
        dialog.Destroy()
        del app


def test_refreshed_calendar_cache_preserves_saved_defaults(tmp_path):
    wx = pytest.importorskip("wx")
    from perspective_meetings.icloud_ui import ICloudDialog

    app = wx.GetApp() or wx.App(False)
    parent = wx.Frame(None)
    parent.database_path = tmp_path / "meetings.sqlite3"
    store = ICloudAccountStore(tmp_path)
    url = "https://caldav.icloud.com/calendar/"
    store.save("person@example.test", "secret", url, default_timezone="America/Denver")
    dialog = ICloudDialog(parent, account=store.load())
    try:
        dialog.calendars = [SimpleNamespace(name="Work", url=url)]
        dialog._remember_calendars()
        saved = store.load()
        assert saved["calendars"] == [[url, "Work"]]
        assert saved["default_calendar"] == url
        assert saved["default_timezone"] == "America/Denver"
        assert saved["password"] == "secret"
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        parent.Destroy()
        del app


def test_account_settings_remembers_password_only_when_checked(tmp_path, monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings.icloud_account_ui import ICloudAccountDialog

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudAccountDialog(None, tmp_path)
    try:
        finished = []
        monkeypatch.setattr(dialog, "EndModal", finished.append)
        dialog.email.SetValue("person@example.test")
        dialog.password.SetValue("app-password")
        dialog.on_save(None)
        assert dialog.store.load() == {"email": "person@example.test", "password": "",
                                       "default_timezone": "UTC"}
        dialog.password.SetValue("app-password")
        dialog.remember.SetValue(True)
        dialog.on_save(None)
        assert dialog.store.load()["password"] == "app-password"
        assert finished == [wx.ID_OK, wx.ID_OK]
    finally:
        dialog.Destroy()
        del app


def test_unreadable_portable_account_can_be_removed_after_confirmation(tmp_path, monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings.icloud_account_ui import ICloudAccountDialog

    app = wx.GetApp() or wx.App(False)
    path = tmp_path / "icloud-account.dpapi"
    path.write_bytes(b"not readable on this computer")
    dialog = ICloudAccountDialog(None, tmp_path)
    try:
        assert not dialog.save.IsEnabled()
        assert path.exists()
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: wx.YES)
        dialog.on_forget(None)
        assert not path.exists()
        assert dialog.save.IsEnabled()
        assert "removed" in dialog.error.GetValue()
    finally:
        dialog.Destroy()
        del app


def test_saved_password_is_retained_only_for_the_same_account(tmp_path, monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings.icloud_account_ui import ICloudAccountDialog

    app = wx.GetApp() or wx.App(False)
    store = ICloudAccountStore(tmp_path)
    store.save("person@example.test", "existing-app-password")
    dialog = ICloudAccountDialog(None, tmp_path)
    try:
        finished, messages = [], []
        monkeypatch.setattr(dialog, "EndModal", finished.append)
        monkeypatch.setattr(wx, "MessageBox", lambda message, *_args: messages.append(message))
        dialog.on_save(None)
        assert store.load()["password"] == "existing-app-password"
        dialog.email.SetValue("different@example.test")
        dialog.on_save(None)
        assert messages and "password" in messages[0].lower()
        assert store.load()["email"] == "person@example.test"
        assert finished == [wx.ID_OK]
    finally:
        dialog.Destroy()
        del app
