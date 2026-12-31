import sqlite3
import threading
import time
from concurrent.futures import Future
from datetime import date, datetime, timedelta, timezone

import pytest

from perspective_meetings import features
from perspective_meetings.calendar_store import (
    CalendarStore,
    calendar_database_path,
    validate_event,
)


@pytest.fixture
def google_developer_mode(monkeypatch):
    monkeypatch.setattr(features, "SHOW_GOOGLE_INTEGRATIONS", True)


@pytest.fixture(autouse=True)
def spoken(monkeypatch):
    """Record calendar announcements instead of speaking them aloud."""
    from perspective_meetings import calendar_ui

    messages = []
    monkeypatch.setattr(calendar_ui, "announce",
                        lambda text, *_args, **_kwargs: messages.append(text))
    return messages


def actions(panel):
    """Event actions menu rows as {label: (enabled, visible)}."""
    return {label.split("\t")[0]: (bool(enabled), bool(visible))
            for _group, label, _handler, enabled, visible in panel._event_actions()}


def editor_saves(monkeypatch, fill):
    """Make EventEditorDialog.ShowModal run ``fill(dialog)`` and then Save.

    ``fill`` may return a dialog result to skip saving (for example wx.ID_CANCEL).
    """
    from perspective_meetings.calendar_event_editor import EventEditorDialog

    opened = []

    def show(dialog):
        opened.append(dialog)
        result = fill(dialog)
        if result is not None:
            return result
        dialog.on_save(None)
        return dialog.GetReturnCode()

    monkeypatch.setattr(EventEditorDialog, "ShowModal", show)
    return opened


@pytest.mark.usefixtures("google_developer_mode")
def test_combined_calendar_filter_and_stale_results(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_sources import google_item
    from perspective_meetings.calendar_ui import CalendarDialog

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Local", date.today().isoformat(), "12:00", "13:00")
    dialog = CalendarDialog(None, store)
    try:
        dialog.source_choice.SetStringSelection("All")
        day = date.today().isoformat()
        item = google_item({"id": "g", "summary": "Google", "start": {"date": day},
                            "end": {"date": date.fromordinal(date.today().toordinal() + 1).isoformat()}})
        result = Future()
        result.set_result(([item], "connected"))
        dialog._remote_loaded("Google", dialog._generation - 1, result)
        assert dialog.agenda.GetCount() == 1
        dialog._remote_loaded("Google", dialog._generation, result)
        assert dialog.agenda.GetCount() == 2
        assert dialog.agenda.GetString(0).startswith("Google")
        dialog.source_choice.SetStringSelection("Local")
        dialog.on_source_choice(None)
        assert dialog.agenda.GetCount() == 1
        assert dialog.events[0]["title"] == "Local"
        dialog.source_choice.SetStringSelection("Google")
        dialog.on_source_choice(None)
        dialog._remote_loaded("Google", dialog._generation, result)
        assert dialog.events[0]["_agenda_item"].event_id == "g"
        failure = Future()
        failure.set_exception(RuntimeError("private link"))
        dialog._remote_loaded("Google", dialog._generation, failure)
        assert dialog.agenda.GetCount() == 0
        assert "unavailable" in dialog.source_status.GetLabel()
        assert "private link" not in dialog.source_status.GetLabel()
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_google_remote_edit_requires_confirmations_and_sends_only_title(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    calls = []

    class Client:
        calendar_name = "Work"

        def update_event(self, *args, **kwargs):
            calls.append((args, kwargs))

    class Entry:
        def __init__(self, *args, **kwargs):
            self.changes = {"title": "Updated"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

    snapshot = {"id": "g", "etag": '"version"', "summary": "Original",
                "start": {"date": "2026-02-01"}, "end": {"date": "2026-02-02"}}
    try:
        monkeypatch.setattr("perspective_meetings.calendar_ui.RemoteEditDialog", Entry)
        monkeypatch.setattr(dialog, "_google_is_available", lambda: True)
        answers = iter([wx.YES, wx.NO])
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: next(answers))
        monkeypatch.setattr(dialog, "_submit_remote", lambda source, operation, done: operation())
        dialog._confirm_remote("Google", (Client(), snapshot), delete=False)
        assert calls == [(("g", '"version"', {"summary": "Updated"}), {
            "calendar_confirmed": True, "notifications_confirmed": True, "send_updates": "none"
        })]
        calls.clear()
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog._confirm_remote("Google", (Client(), snapshot), delete=False)
        assert not calls
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_google_reschedule_preserves_zone_and_rejects_bad_offsets():
    from perspective_meetings.calendar_ui import _google_time_changes

    snapshot = {
        "start": {"dateTime": "2026-03-07T09:00:00-05:00", "timeZone": "America/New_York"},
        "end": {"dateTime": "2026-03-07T10:00:00-05:00", "timeZone": "America/New_York"},
    }
    changes = _google_time_changes(snapshot, "2026-03-08T09:00:00-04:00",
                                   "2026-03-08T10:00:00-04:00")
    assert changes["start"]["timeZone"] == "America/New_York"
    assert changes["start"]["dateTime"] == "2026-03-08T09:00:00-04:00"
    with pytest.raises(ValueError):
        _google_time_changes(snapshot, "2026-03-08T09:00:00-05:00",
                             "2026-03-08T10:00:00-05:00")
    with pytest.raises(ValueError):
        _google_time_changes(snapshot, "2026-03-08T02:30:00-05:00",
                             "2026-03-08T03:30:00-04:00")
    with pytest.raises(ValueError):
        _google_time_changes(snapshot, "2026-03-08T10:00:00-04:00",
                             "2026-03-08T09:00:00-04:00")
    all_day = {"start": {"date": "2026-02-01"}, "end": {"date": "2026-02-02"}}
    assert _google_time_changes(all_day, "2026-02-03", "2026-02-04") == {
        "start": {"date": "2026-02-03"}, "end": {"date": "2026-02-04"}
    }
    with pytest.raises(ValueError):
        _google_time_changes(all_day, "2026-02-03", "2026-02-03")


def test_google_remote_edit_sends_confirmed_dates_without_touching_other_fields(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    calls = []

    class Client:
        calendar_name = "Work"

        def update_event(self, *args, **kwargs):
            calls.append((args, kwargs))

    class Entry:
        def __init__(self, *args):
            self.changes = {"start": {"date": "2026-02-03"}, "end": {"date": "2026-02-04"}}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

    snapshot = {"id": "g", "etag": '"version"', "summary": "Original",
                "start": {"date": "2026-02-01"}, "end": {"date": "2026-02-02"}}
    try:
        monkeypatch.setattr("perspective_meetings.calendar_ui.RemoteEditDialog", Entry)
        monkeypatch.setattr(dialog, "_google_is_available", lambda: True)
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        monkeypatch.setattr(dialog, "_submit_remote", lambda source, operation, done: operation())
        dialog._confirm_remote("Google", (Client(), snapshot), delete=False)
        assert calls == [(("g", '"version"', {
            "start": {"date": "2026-02-03"}, "end": {"date": "2026-02-04"}
        }), {"calendar_confirmed": True, "notifications_confirmed": True, "send_updates": "all"})]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_dav_edit_uses_same_reviewed_client_and_closes_after_mutation(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import dav_calendar
    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings import dav_event_editor

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    client = type("Client", (), {"closed": 0, "close": lambda self: setattr(
        self, "closed", self.closed + 1)})()
    snapshot = type("Snapshot", (), {"details": {
        "title": "Original", "start": "2027-01-10 10:00", "end": "2027-01-10 11:00",
        "zone": "UTC", "all_day": False, "location": "", "description": "",
        "meeting_url": "", "repeat": "None",
    }})()
    account = {"display_name": "Work", "username": "person"}
    calendar = type("Calendar", (), {"name": "Team"})()
    submitted = []
    calls = []

    class Editor:
        def __init__(self, *_args, **_kwargs):
            self.changes = {"title": "Updated"}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def ShowModal(self):
            return wx.ID_OK

    try:
        monkeypatch.setattr(dav_event_editor, "DAVEventEditorDialog", Editor)
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: wx.YES)
        monkeypatch.setattr(
            dav_calendar, "update_event",
            lambda used_client, used_snapshot, changes:
            calls.append((used_client, used_snapshot, changes)),
        )
        monkeypatch.setattr(
            dialog, "_submit_remote",
            lambda source, operation, done: submitted.append((source, operation, done)),
        )
        dialog._confirm_dav(None, (client, account, calendar, snapshot), delete=False)
        assert client.closed == 0
        source, operation, _done = submitted[0]
        assert source == "DAV"
        operation()
        assert calls == [(client, snapshot, {"title": "Updated"})]
        assert client.closed == 1
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_dav_create_uses_discovered_calendar_and_does_not_fallback_from_stale_default(
        tmp_path, monkeypatch):
    import wx

    from perspective_meetings import dav_calendar, dav_event_editor
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    closed = []
    client = type("Client", (), {
        "dav_policy": type("Policy", (), {"validate": staticmethod(lambda url: url)})(),
        "close": lambda self: closed.append(True),
    })()
    account = {"id": "account", "display_name": "Work", "username": "person"}
    calendars = [
        type("Calendar", (), {
            "url": "https://dav.example.test/one/", "name": "First",
        })(),
        type("Calendar", (), {
            "url": "https://dav.example.test/two/", "name": "Second",
        })(),
    ]
    submitted = []
    calls = []

    class Choice:
        # bind_context_help gives the stock dialog's list and buttons F1 help.
        def GetChildren(self):
            return []

        def FindWindow(self, _id):
            return None

        def Bind(self, *_args, **_kwargs):
            pass

        def __init__(self, _parent, _message, _title, choices):
            self.choices = choices

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def ShowModal(self):
            return wx.ID_OK

        def GetSelection(self):
            return 1

    class Editor:
        values = {
            "title": "New event", "start": "2027-01-10 10:00",
            "end": "2027-01-10 11:00", "zone": "UTC", "all_day": False,
            "location": "", "description": "", "meeting_url": "",
        }

        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def ShowModal(self):
            return wx.ID_OK

    try:
        monkeypatch.setattr(wx, "SingleChoiceDialog", Choice)
        monkeypatch.setattr(dav_event_editor, "DAVEventEditorDialog", Editor)
        answers = iter([wx.OK, wx.YES])
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: next(answers))
        monkeypatch.setattr(
            dialog, "_submit_remote",
            lambda source, operation, done: submitted.append((source, operation, done)),
        )
        monkeypatch.setattr(
            dav_calendar, "create_event",
            lambda used_client, url, values:
            calls.append((used_client, url, values)) or "https://dav.example.test/two/new.ics",
        )
        stale_default = {"account_id": "account", "url": "https://dav.example.test/stale/"}
        dialog._choose_dav_destination(account, stale_default, (client, account, calendars))
        assert len(submitted) == 1
        source, operation, _done = submitted[0]
        assert source == "DAV"
        operation()
        assert calls == [(client, calendars[1].url, Editor.values)]
        assert closed == [True]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_dav_delete_requires_confirmation_and_uses_reviewed_snapshot(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import dav_calendar
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    client = type("Client", (), {"closed": 0, "close": lambda self: setattr(
        self, "closed", self.closed + 1)})()
    snapshot = type("Snapshot", (), {"details": {
        "title": "Original", "start": "2027-01-10 10:00", "end": "2027-01-10 11:00",
        "zone": "UTC", "all_day": False, "repeat": "None",
    }})()
    account = {"display_name": "Work", "username": "person"}
    calendar = type("Calendar", (), {"name": "Team"})()
    submitted = []
    calls = []

    try:
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: wx.YES)
        monkeypatch.setattr(
            dav_calendar, "delete_event",
            lambda used_client, used_snapshot:
            calls.append((used_client, used_snapshot)),
        )
        monkeypatch.setattr(
            dialog, "_submit_remote",
            lambda source, operation, done: submitted.append((source, operation, done)),
        )
        dialog._confirm_dav(None, (client, account, calendar, snapshot), delete=True)
        source, operation, _done = submitted[0]
        assert source == "DAV"
        operation()
        assert calls == [(client, snapshot)]
        assert client.closed == 1
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_cancelled_dav_edit_closes_review_client_without_mutation(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings import dav_event_editor

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    client = type("Client", (), {"closed": 0, "close": lambda self: setattr(
        self, "closed", self.closed + 1)})()
    snapshot = type("Snapshot", (), {"details": {
        "title": "Original", "start": "2027-01-10 10:00", "end": "2027-01-10 11:00",
        "zone": "UTC", "all_day": False, "location": "", "description": "",
        "meeting_url": "", "repeat": "None",
    }})()
    account = {"display_name": "Work", "username": "person"}
    calendar = type("Calendar", (), {"name": "Team"})()
    submitted = []

    class Editor:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def ShowModal(self):
            return wx.ID_CANCEL

    try:
        monkeypatch.setattr(dav_event_editor, "DAVEventEditorDialog", Editor)
        monkeypatch.setattr(
            dialog, "_submit_remote",
            lambda *args: submitted.append(args),
        )
        dialog._confirm_dav(None, (client, account, calendar, snapshot), delete=False)
        assert submitted == []
        assert client.closed == 1
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_outlook_remote_edit_sends_confirmed_utc_time_changes(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.outlook import EventSnapshot

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    calls = []
    start = datetime(2026, 2, 2, 9, tzinfo=timezone.utc)
    end = datetime(2026, 2, 2, 10, tzinfo=timezone.utc)

    class Client:
        account = {"username": "test@example.invalid"}

        def update_event(self, *args, **kwargs):
            calls.append((args, kwargs))

    class Entry:
        def __init__(self, *args):
            self.changes = {"start": start, "end": end}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

    snapshot = EventSnapshot("id", '"v"', "account", "Planning", "2026-02-01T10:00:00",
                             "2026-02-01T11:00:00", "UTC", "UTC", 0, False)
    try:
        monkeypatch.setattr("perspective_meetings.calendar_ui.RemoteEditDialog", Entry)
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        monkeypatch.setattr(dialog, "_submit_remote", lambda source, operation, done: operation())
        dialog._confirm_remote("Outlook", (Client(), snapshot), delete=False)
        assert calls == [((snapshot,), {
            "subject": None, "start": start, "end": end,
            "confirmed_preview": True, "confirmed_invitations": True,
        })]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_remote_edit_dialog_validates_and_exposes_context_help(monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import RemoteEditDialog
    from perspective_meetings.context_help import context_help_for
    from perspective_meetings.outlook import EventSnapshot

    app = wx.App.Get() or wx.App(False)
    snapshot = EventSnapshot("id", '"v"', "account", "Planning", "2026-02-01T10:00:00.0000000",
                             "2026-02-01T11:00:00.0000000", "UTC", "UTC", 0, False)
    dialog = RemoteEditDialog(None, "Outlook", "Planning", snapshot)
    completed = []
    try:
        monkeypatch.setattr(dialog, "EndModal", completed.append)
        dialog.change_time.SetValue(True)
        dialog.on_change_time(None)
        assert dialog.start_input.IsEnabled()
        assert "UTC" in context_help_for(dialog, dialog.start_input)
        dialog.start_input.SetValue("2026-02-02T09:00:00Z")
        dialog.end_input.SetValue("2026-02-02T10:00:00Z")
        dialog.on_preview(None)
        assert completed == [wx.ID_OK]
        assert dialog.changes == {
            "start": datetime(2026, 2, 2, 9, tzinfo=timezone.utc),
            "end": datetime(2026, 2, 2, 10, tzinfo=timezone.utc),
        }
    finally:
        dialog.Destroy()
        del app


def test_remote_edit_dialog_blocks_unsupported_outlook_timezone():
    import wx

    from perspective_meetings.calendar_ui import RemoteEditDialog
    from perspective_meetings.outlook import EventSnapshot

    app = wx.App.Get() or wx.App(False)
    snapshot = EventSnapshot("id", '"v"', "account", "Planning", "2026-02-01T10:00:00",
                             "2026-02-01T11:00:00", "Pacific Standard Time",
                             "Pacific Standard Time", 0, False)
    dialog = RemoteEditDialog(None, "Outlook", "Planning", snapshot)
    try:
        assert not dialog.change_time.IsEnabled()
        assert not dialog.start_input.IsEnabled()
    finally:
        dialog.Destroy()
        del app


def test_remote_load_uses_only_saved_accounts_without_interactive_sign_in(tmp_path, monkeypatch):
    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.outlook import OutlookClient

    calls = []

    def restore(_self):
        calls.append("silent")
        return None

    monkeypatch.setattr(OutlookClient, "restore", restore)
    monkeypatch.setattr(OutlookClient, "connect",
                        lambda *_: pytest.fail("Interactive sign-in must not be automatic"))
    start = datetime(2026, 2, 1, tzinfo=timezone.utc)
    assert CalendarDialog._load_remote("Outlook", tmp_path, start, start + timedelta(days=1)) == (
        [], "not connected"
    )
    assert CalendarDialog._load_remote("Google", tmp_path, start, start + timedelta(days=1)) == (
        [], "not connected"
    )
    assert calls == ["silent"]


@pytest.mark.usefixtures("google_developer_mode")
def test_combined_calendar_refreshes_off_ui_thread_when_opened_and_navigated(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_ui import CalendarDialog

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    calls = []

    def load(source, _path, start, end):
        calls.append((source, start, end, threading.current_thread() is threading.main_thread()))
        return ([], "connected", []) if source == "iCloud" else ([], "connected")

    monkeypatch.setattr(CalendarDialog, "_load_remote", staticmethod(load))
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        dialog.source_choice.SetStringSelection("All")
        dialog.on_source_choice(None)
        deadline = time.monotonic() + 30
        while any(state == "loading" for state in dialog._source_states.values()):
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert {call[0] for call in calls} == {"Google", "Outlook", "iCloud"}
        assert not any(call[3] for call in calls)
        dialog._navigate(dialog.view_date + timedelta(days=1))
        deadline = time.monotonic() + 30
        while any(state == "loading" for state in dialog._source_states.values()):
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert len(calls) == 6
        for source in ("Google", "Outlook", "iCloud"):
            dates = [call[1].date() for call in calls if call[0] == source]
            assert dates[0] != dates[1]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_release_hides_google_even_with_existing_opt_in(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.settings import Preferences, save_preferences

    monkeypatch.setattr(features, "SHOW_GOOGLE_INTEGRATIONS", False)
    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    save_preferences(tmp_path / "preferences.json", Preferences(beta_features_enabled=True))
    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    calls = []
    monkeypatch.setattr(CalendarDialog, "_load_remote",
                        staticmethod(lambda source, *_: calls.append(source)))
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        assert "Google" not in dialog.source_choice.GetItems()
        assert "All" in dialog.source_choice.GetItems()
        rows = actions(dialog)
        assert not rows["Google connection..."][1]
        assert not rows["Review Google write..."][1]
        assert not rows["Google sync and copy..."][1]
        assert "Google" not in dialog.source_status.GetValue()
        dialog.on_google_review(None)
        dialog.refresh_agenda()
        assert "Google" not in calls
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_local_source_does_not_refresh_remote_or_expose_unfinished_controls(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Local", date.today().isoformat(), "09:00", "10:00")
    saved_account = tmp_path / "google-agenda-account.dat"
    saved_account.write_bytes(b"existing account data")
    calls = []
    monkeypatch.setattr(CalendarDialog, "_load_remote",
                        staticmethod(lambda *args: calls.append(args)))
    dialog = CalendarDialog(None, store, data_dir=tmp_path, meeting_database=tmp_path / "meetings.sqlite3")
    try:
        dialog.refresh_agenda()
        assert not calls
        assert [event["title"] for event in dialog.events] == ["Local"]
        assert dialog.source_choice.IsShown()
        assert dialog.source_choice.GetStringSelection() == "Local"
        rows = actions(dialog)
        for label in ("Google connection...", "Review Google write...",
                      "Google sync and copy...", "Outlook event sync..."):
            assert not rows[label][1], label
        assert saved_account.read_bytes() == b"existing account data"
    finally:
        dialog.Destroy()
        store.close()
        del app


@pytest.mark.usefixtures("google_developer_mode")
def test_beta_exposes_google_without_outlook_and_all_combines_sources(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_sources import AgendaItem
    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.settings import Preferences, save_preferences

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", False)
    save_preferences(tmp_path / "preferences.json", Preferences(beta_features_enabled=True))
    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    today = date.today()
    store.add_event("Local", today.isoformat(), "09:00", "10:00")
    calls = []

    def load(source, _path, start, end):
        calls.append((source, threading.current_thread() is threading.main_thread()))
        item = AgendaItem(source, source, source, today, today + timedelta(days=1), {})
        return ([item], "connected", []) if source == "iCloud" else ([item], "connected")

    monkeypatch.setattr(CalendarDialog, "_load_remote", staticmethod(load))
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        rows = actions(dialog)
        assert rows["Google connection..."][1] and rows["Review Google write..."][1]
        assert not rows["Outlook event sync..."][1]
        assert dialog.source_choice.GetItems() == [
            "Local", "iCloud", "Combined", "All", "Google", "DAV",
        ]
        assert not calls
        dialog.source_choice.SetStringSelection("All")
        dialog.on_source_choice(None)
        deadline = time.monotonic() + 30
        while any(state == "loading" for state in dialog._source_states.values()):
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert {name for name, _ in calls} == {"Google", "iCloud"}
        assert not any(on_main_thread for _, on_main_thread in calls)
        sources = {event.get("_agenda_item").source if event.get("_agenda_item") else "Local"
                   for event in dialog.events}
        assert sources == {"Local", "Google", "iCloud"}
        assert "Outlook" not in dialog.source_status.GetValue()
    finally:
        dialog.Destroy()
        store.close()
        del app


@pytest.mark.usefixtures("google_developer_mode")
def test_beta_disabled_after_start_hides_google(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.settings import Preferences

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", False)
    app = wx.App.Get() or wx.App(False)
    frame = wx.Frame(None)
    frame.preferences = Preferences(beta_features_enabled=True)
    frame.beta_enabled_at_start = False
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(frame, store, data_dir=tmp_path)
    try:
        assert "Google" not in dialog.source_choice.GetItems()
        rows = actions(dialog)
        assert not rows["Google connection..."][1]
        assert not rows["Review Google write..."][1]
        dialog.on_google_settings(None)
        assert "restart" in dialog.status.GetValue().lower()
    finally:
        dialog.Destroy()
        frame.Destroy()
        store.close()
        del app


@pytest.mark.parametrize("panel", [False, True])
@pytest.mark.parametrize("show_remote", [False, True])
@pytest.mark.usefixtures("google_developer_mode")
def test_disabling_beta_gates_open_calendar_and_keeps_other_sources(
        tmp_path, monkeypatch, panel, show_remote):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_sources import AgendaItem
    from perspective_meetings.calendar_ui import CalendarDialog, CalendarPanel
    from perspective_meetings.settings import Preferences

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", show_remote)
    app = wx.App.Get() or wx.App(False)
    frame = wx.Frame(None)
    frame.preferences = Preferences(beta_features_enabled=True)
    frame.beta_enabled_at_start = True
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Local", date.today().isoformat(), "09:00", "10:00")
    calls = []
    cls = CalendarPanel if panel else CalendarDialog
    dialog = cls(frame, store, data_dir=tmp_path, meeting_database=tmp_path / "meetings.sqlite3")
    try:
        day = date.today()
        item = AgendaItem("Google", "g", "Google", day, day + timedelta(days=1), {})
        dialog._remote_items["Google"] = [item]
        dialog.source_choice.SetStringSelection("All")
        dialog._render_agenda()
        frame.preferences = Preferences(beta_features_enabled=False)
        dialog._on_google_idle(type("Idle", (), {"Skip": lambda self: None})())
        rows = actions(dialog)
        assert not rows["Google connection..."][0]
        assert rows["Review Google write..."][0]
        assert "disabled" in dialog.source_status.GetValue().lower()
        assert all(not e.get("_agenda_item") for e in dialog.events)

        def load(source, *args):
            calls.append(source)
            return ([], "connected", []) if source == "iCloud" else ([], "connected")

        monkeypatch.setattr(dialog, "_load_remote", load)
        dialog.refresh_agenda()
        dialog.on_google_settings(None)
        dialog.on_google_title_sync(None)
        dialog._prepare_remote(item, delete=False)
        dialog._prepare_remote(item, delete=True)
        dialog._confirm_remote("Google", None, delete=True)
        dialog._submit_remote("Google", lambda: calls.append("write"), lambda _: None)
        frame.preferences = Preferences(beta_features_enabled=True)
        dialog.on_google_settings(None)
        assert "restart" in dialog.status.GetValue().lower()
        deadline = time.monotonic() + 30
        while any(state == "loading" for state in dialog._source_states.values()):
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert "iCloud" in calls and "Google" not in calls and "write" not in calls
        result = Future()
        result.set_result(([item], "connected"))
        dialog._remote_loaded("Google", dialog._generation, result)
        assert not dialog._remote_items["Google"]
        assert [event["title"] for event in dialog.events] == ["Local"]
    finally:
        dialog.Destroy()
        frame.Destroy()
        store.close()
        del app


@pytest.mark.usefixtures("google_developer_mode")
def test_existing_remote_feature_flag_works_without_beta(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.settings import Preferences

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    app = wx.App.Get() or wx.App(False)
    frame = wx.Frame(None)
    frame.preferences = Preferences(beta_features_enabled=False)
    frame.beta_enabled_at_start = False
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(frame, store, data_dir=tmp_path)
    try:
        assert dialog._google_is_available()
        assert "Google" in dialog.source_choice.GetStrings()
    finally:
        dialog.Destroy()
        frame.Destroy()
        store.close()
        del app


@pytest.mark.usefixtures("google_developer_mode")
def test_disabling_beta_does_not_interrupt_inflight_write(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.settings import Preferences

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", False)
    app = wx.App.Get() or wx.App(False)
    frame = wx.Frame(None)
    frame.preferences = Preferences(beta_features_enabled=True)
    frame.beta_enabled_at_start = True
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(frame, store, data_dir=tmp_path)
    started, release = threading.Event(), threading.Event()
    completed = []

    def write():
        started.set()
        assert release.wait(5)
        return "finished"

    try:
        dialog._submit_remote("Google", write, completed.append)
        assert started.wait(5)
        frame.preferences = Preferences(beta_features_enabled=False)
        dialog._on_google_idle(type("Idle", (), {"Skip": lambda self: None})())
        assert dialog._remote_busy
        release.set()
        deadline = time.monotonic() + 30
        while dialog._remote_busy:
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert completed == ["finished"]
        assert "disabled" in dialog.source_status.GetValue().lower()
    finally:
        release.set()
        dialog.Destroy()
        frame.Destroy()
        store.close()
        del app


@pytest.mark.usefixtures("google_developer_mode")
def test_disabling_beta_during_write_confirmation_prevents_write(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.settings import Preferences

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", False)
    app = wx.App.Get() or wx.App(False)
    frame = wx.Frame(None)
    frame.preferences = Preferences(beta_features_enabled=True)
    frame.beta_enabled_at_start = True
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(frame, store, data_dir=tmp_path)
    calls = []

    class Client:
        calendar_name = "Calendar"

        def delete_event(self, *args, **kwargs):
            calls.append("delete")

    def confirm(*args, **kwargs):
        frame.preferences = Preferences(beta_features_enabled=False)
        return wx.YES

    monkeypatch.setattr(wx, "MessageBox", confirm)
    snapshot = {"id": "g", "etag": '"v"', "summary": "Event",
                "start": {"date": "2026-02-01"}, "end": {"date": "2026-02-02"}}
    try:
        dialog._confirm_remote("Google", (Client(), snapshot), delete=True)
        assert not calls and not dialog._remote_busy
        assert "disabled" in dialog.status.GetValue().lower()
    finally:
        dialog.Destroy()
        frame.Destroy()
        store.close()
        del app


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.usefixtures("google_developer_mode")
def test_beta_pending_review_offline_and_cancellation(tmp_path, monkeypatch, version):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.google_auth import WindowsTokenCache
    from perspective_meetings.settings import Preferences, save_preferences

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", False)
    save_preferences(tmp_path / "preferences.json", Preferences(beta_features_enabled=True))
    cache = WindowsTokenCache(tmp_path / "google-agenda-account.dat")
    record = {
        "format_version": version, "subject": "subject", "binding": "binding",
        "calendar_id": "calendar", "calendar_name": "Calendar", "write_access": True,
        "pending_write": {"operation": "update", "event_id": "event", "etag": '"v"'},
    }
    if version == 1:
        record.update(client_id="client", client_secret="secret", refresh_token="token")
    else:
        record["grant_generation"] = "removed-grant"
    cache.save(record)
    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    answers = iter([wx.CANCEL, wx.YES])
    monkeypatch.setattr(wx, "MessageBox", lambda *args: next(answers))
    dialog = CalendarDialog(None, store, data_dir=tmp_path)

    def wait(wx_app):
        deadline = time.monotonic() + 30
        while dialog._remote_busy:
            wx_app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)

    try:
        assert actions(dialog)["Review Google write..."][1]
        save_preferences(tmp_path / "preferences.json", Preferences(beta_features_enabled=False))
        dialog._on_google_idle(type("Idle", (), {"Skip": lambda self: None})())
        assert actions(dialog)["Review Google write..."][0]
        dialog.on_google_review(None)
        wait(app)
        assert cache.load()["pending_write"] == record["pending_write"]
        dialog.on_google_review(None)
        wait(app)
        assert "pending_write" not in cache.load()
        assert "No change was retried" in dialog.status.GetValue()
        assert not (tmp_path / "google-shared-account.dat").exists()
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_agenda_details_and_join_require_a_selected_event(tmp_path):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Meeting", date.today().isoformat(), "09:00", "10:00")
    store.add_event("Linked", date.today().isoformat(), "11:00", "12:00",
                    meeting_link="https://example.invalid/meet")
    dialog = CalendarDialog(None, store)
    try:
        # Buttons stay enabled so the Tab order never changes; the menu reflects state.
        assert dialog.details_button.IsEnabled()
        rows = actions(dialog)
        assert not rows["Open details"][0] and not rows["Join meeting"][0]
        dialog.on_details(None)
        assert "Select an event" in dialog.status.GetValue()
        assert not dialog.details.IsShown()
        dialog.agenda.SetSelection(0)
        rows = actions(dialog)
        assert rows["Open details"][0] and not rows["Join meeting"][0]
        dialog.agenda.SetSelection(1)
        assert actions(dialog)["Join meeting"][0]
        dialog.view_date += timedelta(days=1)
        dialog.refresh_agenda()
        rows = actions(dialog)
        assert not rows["Open details"][0] and not rows["Join meeting"][0]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_outlook_remote_delete_requires_separate_cancellation_confirmation(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog
    from perspective_meetings.outlook import EventSnapshot

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    calls = []

    class Client:
        account = {"username": "test@example.invalid"}

        def delete_event(self, *args, **kwargs):
            calls.append((args, kwargs))

    snapshot = EventSnapshot("id", '"v"', "account", "Planning", "2026-02-01T10:00:00",
                             "2026-02-01T11:00:00", "UTC", "UTC", 1, False)
    try:
        monkeypatch.setattr(dialog, "_submit_remote", lambda source, operation, done: operation())
        answers = iter([wx.YES, wx.NO])
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: next(answers))
        dialog._confirm_remote("Outlook", (Client(), snapshot), delete=True)
        assert not calls
        answers = iter([wx.YES, wx.YES])
        dialog._confirm_remote("Outlook", (Client(), snapshot), delete=True)
        assert calls == [((snapshot,), {
            "confirmed_preview": True, "confirmed_cancellation": True,
        })]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_store_is_separate_and_persists_events(tmp_path):
    meeting_database = tmp_path / "meetings.sqlite3"
    meeting_database.write_bytes(b"meeting database remains unchanged")
    store = CalendarStore(meeting_database)
    try:
        assert store.path == tmp_path / "meetings.calendar.sqlite3"
        event_id = store.add_event("  Planning  ", "2026-12-12", "09:00", "10:30")
    finally:
        store.close()
    assert meeting_database.read_bytes() == b"meeting database remains unchanged"

    reopened = CalendarStore(meeting_database)
    try:
        assert reopened.list_events("2026-12-12") == [
            {
                "id": event_id,
                "title": "Planning",
                "date": "2026-12-12",
                "start": "09:00",
                "end": "10:30",
                "overnight": False,
                "series_id": None,
                "occurrence_index": None,
                "recurrence_frequency": None,
                "recurrence_interval": None,
                "occurrence_count": None,
                "meeting_link": "",
            }
        ]
    finally:
        reopened.close()


def test_agenda_is_chronological_and_event_crud_is_persistent(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        late = store.add_event("Later", "2026-12-12", "14:00", "15:00")
        early = store.add_event("Earlier", "2026-12-12", "09:00", "09:30")
        same_time = store.add_event("Also early", "2026-12-12", "09:00", "10:00")
        assert [event["id"] for event in store.list_events("2026-12-12")] == [
            early,
            same_time,
            late,
        ]

        store.edit_event(early, "Updated", "2026-12-13", "08:00", "09:00")
        assert [event["title"] for event in store.list_events("2026-12-12")] == [
            "Also early",
            "Later",
        ]
        assert store.list_events("2026-12-13")[0]["title"] == "Updated"
        store.delete_event(same_time)
        assert [event["id"] for event in store.list_events("2026-12-12")] == [late]
        with pytest.raises(ValueError, match="no longer exists"):
            store.delete_event(same_time)
        assert store.list_events("2026-12-12") == [
            {
                "id": late,
                "title": "Later",
                "date": "2026-12-12",
                "start": "14:00",
                "end": "15:00",
                "overnight": False,
                "series_id": None,
                "occurrence_index": None,
                "recurrence_frequency": None,
                "recurrence_interval": None,
                "occurrence_count": None,
                "meeting_link": "",
            }
        ]
    finally:
        store.close()


@pytest.mark.parametrize(
    "values",
    [
        (" ", "2026-12-12", "09:00", "10:00"),
        ("Event", "2026-2-12", "09:00", "10:00"),
        ("Event", "2026-02-30", "09:00", "10:00"),
        ("Event", "2026-12-12", "9:00", "10:00"),
        ("Event", "2026-12-12", "24:00", "25:00"),
        ("Event", "2026-12-12", "10:00", "10:00"),
        ("Event", "2026-12-12", "11:00", "10:00"),
    ],
)
def test_invalid_event_values_are_rejected(values):
    with pytest.raises(ValueError):
        validate_event(*values)


def test_unknown_schema_is_rejected_without_changing_existing_data(tmp_path):
    meeting_database = tmp_path / "meetings.sqlite3"
    calendar_path = calendar_database_path(meeting_database)
    with sqlite3.connect(calendar_path) as db:
        db.execute("CREATE TABLE important_data (value TEXT)")
        db.execute("INSERT INTO important_data VALUES ('preserve me')")
        db.execute("PRAGMA user_version = 73")

    with pytest.raises(ValueError, match="unsupported schema"):
        CalendarStore(meeting_database)

    with sqlite3.connect(calendar_path) as db:
        assert db.execute("SELECT value FROM important_data").fetchone() == ("preserve me",)
        assert db.execute("PRAGMA user_version").fetchone() == (73,)
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE name = 'events'"
        ).fetchone() is None


def test_event_changes_rollback_when_target_does_not_exist(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        event_id = store.add_event("Keep me", "2026-12-12", "09:00", "10:00")
        with pytest.raises(ValueError, match="no longer exists"):
            store.edit_event("missing", "Changed", "2026-12-13", "09:00", "10:00")
        assert store.list_events("2026-12-12")[0]["id"] == event_id
        assert store.list_events("2026-12-13") == []
    finally:
        store.close()


def test_native_calendar_dialog_shows_agenda_and_saves_local_event(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)

    def fill(editor):
        assert editor.GetTitle() == "New event"
        editor.title_input.SetValue("Local planning")
        editor.date_input.SetValue(dialog.view_date.isoformat())
        editor.start_input.SetValue("09:00")
        editor.end_input.SetValue("10:00")

    opened = editor_saves(monkeypatch, fill)
    try:
        assert dialog.agenda.GetCount() == 0
        dialog.on_new(None)
        assert len(opened) == 1
        assert [event["title"] for event in store.list_events(dialog.view_date.isoformat())] == [
            "Local planning"
        ]
        assert dialog.agenda.GetCount() == 1
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_escape_on_changed_event_dialog_asks_before_discarding(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_event_editor import EventEditorDialog
    from perspective_meetings.calendar_ui import for_window

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    editor = EventEditorDialog(None, store, for_window(None), initial_date=date(2027, 1, 4))
    prompts = []
    answers = [wx.NO, wx.YES]

    def message(text, *args, **_kwargs):
        prompts.append((text, args[1] if len(args) > 1 else None))
        return answers.pop(0)

    monkeypatch.setattr(wx, "MessageBox", message)
    try:
        # Unchanged: Escape closes without asking.
        editor.on_cancel(None)
        assert editor.GetReturnCode() == wx.ID_CANCEL and not prompts
        editor.SetReturnCode(0)
        editor.Show()
        app.Yield()
        editor.start_input.SetFocus()
        app.Yield()
        editor.title_input.SetValue("Draft")
        editor.start_input.SetFocus()
        app.Yield()
        editor.on_cancel(None)
        assert prompts[0][0] == "Discard changes to this event?"
        assert prompts[0][1] & wx.NO_DEFAULT
        assert editor.GetReturnCode() == 0
        assert editor.title_input.GetValue() == "Draft"
        assert wx.Window.FindFocus() is editor.start_input  # back to the last field
        editor.on_cancel(None)
        assert editor.GetReturnCode() == wx.ID_CANCEL
        assert store.list_events_range("0001-01-01") == []
    finally:
        editor.Destroy()
        store.close()
        del app


def test_refresh_error_after_save_does_not_duplicate_event(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)

    def fill(editor):
        editor.title_input.SetValue("Saved once")
        editor.start_input.SetValue("09:00")
        editor.end_input.SetValue("10:00")

    opened = editor_saves(monkeypatch, fill)
    try:
        original = store.list_events
        monkeypatch.setattr(store, "list_events", lambda _: (_ for _ in ()).throw(sqlite3.OperationalError()))
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.OK)
        dialog.on_new(None)
        monkeypatch.setattr(store, "list_events", original)
        assert len(opened) == 1 and opened[0].saved_id is not None
        assert len(store.list_events(dialog.view_date.isoformat())) == 1
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_range_is_chronological(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        store.add_event("Second", "2026-12-13", "08:00", "09:00")
        store.add_event("First", "2026-12-12", "10:00", "11:00")
        store.add_event("Outside", "2026-12-14", "08:00", "09:00")
        assert [e["title"] for e in store.list_events_range("2026-12-12", "2026-12-13")] == [
            "First", "Second"
        ]
        assert len(store.list_events_range("2026-12-13")) == 2
    finally:
        store.close()


def test_calendar_backup_and_restore_preserve_library_and_reject_overwrite(tmp_path):
    path = tmp_path / "meetings.sqlite3"
    path.write_bytes(b"meeting library")
    backup = tmp_path / "calendar-backup.sqlite3"
    store = CalendarStore(path)
    try:
        event = store.add_event("Original", "2026-12-12", "09:00", "10:00", 15)
        store.backup_to(backup)
        with pytest.raises(FileExistsError):
            store.backup_to(backup)
        store.edit_event(event, "Changed", "2026-12-12", "09:00", "10:00", None)
        store.validate_backup(backup)
        store.restore_from(backup)
        assert store.list_events("2026-12-12")[0]["title"] == "Original"
        assert store.list_reminders(event)[0]["lead_minutes"] == 15
        assert path.read_bytes() == b"meeting library"
    finally:
        store.close()


def test_invalid_backup_does_not_replace_calendar(tmp_path):
    path = tmp_path / "meetings.sqlite3"
    invalid = tmp_path / "invalid.sqlite3"
    with sqlite3.connect(invalid) as db:
        db.execute("CREATE TABLE unrelated (value TEXT)")
    store = CalendarStore(path)
    try:
        store.add_event("Keep", "2026-12-12", "09:00", "10:00")
        with pytest.raises(ValueError):
            store.restore_from(invalid)
        assert store.list_events("2026-12-12")[0]["title"] == "Keep"
        with pytest.raises(ValueError):
            store.restore_from(store.path)
    finally:
        store.close()


def test_calendar_view_navigation_and_reminder_form(tmp_path, monkeypatch):
    from datetime import date

    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Monday", "2026-12-07", "09:00", "10:00")
    store.add_event("Saturday", "2026-12-12", "09:00", "10:00")
    dialog = CalendarDialog(None, store)

    def fill(editor):
        editor.title_input.SetValue("Draft")
        editor.date_input.SetValue("2026-12-12")
        editor.start_input.SetValue("11:00")
        editor.end_input.SetValue("12:00")
        editor.reminder_enabled.SetValue(True)
        editor.on_reminder_toggle(None)
        assert editor.reminder_minutes.IsEnabled()
        editor.reminder_minutes.SetValue("20")

    editor_saves(monkeypatch, fill)
    try:
        dialog._navigate(date(2026, 12, 12))
        dialog.view_choice.SetStringSelection("Week")
        dialog.on_view_choice(None)
        assert [e["title"] for e in dialog.events] == ["Monday", "Saturday"]
        dialog.view_choice.SetStringSelection("Agenda")
        dialog.on_view_choice(None)
        assert [e["title"] for e in dialog.events] == ["Saturday"]
        dialog.view_choice.SetStringSelection("Month")
        dialog.on_view_choice(None)
        dialog.on_new(None)
        event = next(e for e in store.list_events("2026-12-12") if e["title"] == "Draft")
        assert store.list_reminders(event["id"])[0]["lead_minutes"] == 20
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_jump_units_and_date_entry(tmp_path):
    from datetime import date

    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)
    try:
        dialog._navigate(date(2024, 2, 29))
        dialog.jump_unit = "Year"
        dialog.on_next(None)
        assert dialog.view_date == date(2025, 2, 28)
        dialog.jump_unit = "Month"
        dialog.on_previous(None)
        assert dialog.view_date == date(2025, 1, 28)
        dialog.jump_unit = "Week"
        dialog.on_next(None)
        assert dialog.view_date == date(2025, 2, 4)
        dialog.jump_unit = "Day"
        dialog.on_previous(None)
        assert dialog.view_date == date(2025, 2, 3)
        dialog.on_focus_date(None)
        assert "press Enter" in dialog.status.GetValue()
        # Enter in the agenda date field applies it; there is no Show date button.
        assert not hasattr(dialog, "go_to_date_button")
        dialog.agenda_date.SetValue("2026-03-15")
        dialog.on_go_to_date(None)
        assert dialog.view_date == date(2026, 3, 15)
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_details_are_read_only_and_never_show_the_link(tmp_path):
    import wx

    from perspective_meetings import calendar_ui

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Meeting", "2026-12-12", "09:00", "10:00",
                    meeting_link="https://example.invalid/meet?passcode=test")
    dialog = calendar_ui.CalendarDialog(None, store)
    try:
        dialog._navigate(date(2026, 12, 12))
        dialog.agenda.SetSelection(0)
        dialog.on_details(None)
        assert dialog.details.IsShown()
        lines = [dialog.details.GetItemText(row) for row in range(dialog.details.GetItemCount())]
        assert "Title: Meeting" in lines
        assert any(line.startswith("Meeting link: Online meeting") for line in lines)
        assert not any("example.invalid" in line or "passcode" in line for line in lines)
        assert not any(line.startswith("Event ID") for line in lines)
        assert store.list_events("2026-12-12")[0]["title"] == "Meeting"
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_event_details_dialog_exposes_read_only_copyable_text():
    import wx

    from perspective_meetings.calendar_ui import EventDetailsDialog
    from perspective_meetings.context_help import context_help_for

    app = wx.App.Get() or wx.App(False)
    dialog = EventDetailsDialog(None, "Title: Example")
    try:
        assert dialog.details.GetValue() == "Title: Example"
        assert not dialog.details.IsEditable()
        assert "private" in context_help_for(dialog, dialog.details)
    finally:
        dialog.Destroy()
        del app


def test_version_one_calendar_is_migrated_without_losing_events(tmp_path):
    from perspective_meetings import calendar_store

    path = tmp_path / "meetings.sqlite3"
    calendar_path = calendar_database_path(path)
    with sqlite3.connect(calendar_path) as db:
        db.execute("""CREATE TABLE events (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, event_date TEXT NOT NULL,
            start_time TEXT NOT NULL, end_time TEXT NOT NULL)""")
        db.execute("INSERT INTO events VALUES ('a', 'Old', '2026-12-12', '09:00', '10:00')")
        db.execute(f"PRAGMA application_id = {calendar_store._APPLICATION_ID}")
        db.execute("PRAGMA user_version = 1")
    store = CalendarStore(path)
    try:
        assert store.list_events("2026-12-12")[0]["title"] == "Old"
        assert store.list_reminders() == []
        assert store._db.execute("PRAGMA user_version").fetchone()[0] == 4
    finally:
        store.close()


def test_v2_migration_preserves_event_identity_reminders_and_foreign_key(tmp_path):
    from perspective_meetings import calendar_store

    path = calendar_database_path(tmp_path / "meetings.sqlite3")
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE events (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, event_date TEXT NOT NULL,
            start_time TEXT NOT NULL, end_time TEXT NOT NULL,
            CHECK (start_time < end_time))""")
        db.execute("CREATE INDEX events_by_date_time ON events(event_date, start_time, end_time, title)")
        db.execute("""CREATE TABLE reminders (
            id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
            lead_minutes INTEGER NOT NULL CHECK (lead_minutes >= 0),
            state TEXT NOT NULL DEFAULT 'pending'
                CHECK (state IN ('pending', 'dismissed', 'expired')),
            snooze_until REAL, time_zone TEXT NOT NULL DEFAULT 'system-local')""")
        db.execute("CREATE INDEX reminders_by_event ON reminders(event_id)")
        db.execute("INSERT INTO events VALUES ('event-1', 'Keep', '2026-12-12', '09:00', '10:00')")
        db.execute("INSERT INTO reminders VALUES ('reminder-1', 'event-1', 15, 'dismissed', NULL, 'system-local')")
        db.execute(f"PRAGMA application_id = {calendar_store._APPLICATION_ID}")
        db.execute("PRAGMA user_version = 2")
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        event = store.list_events("2026-12-12")[0]
        assert event["id"] == "event-1" and event["overnight"] is False
        assert store.list_reminders()[0]["id"] == "reminder-1"
        assert store.list_reminders()[0]["state"] == "dismissed"
        assert store._db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert store._db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert event["meeting_link"] == ""
        store.backup_to(tmp_path / "migrated-backup.sqlite3")
        store.validate_backup(tmp_path / "migrated-backup.sqlite3")
    finally:
        store.close()


def test_overnight_event_uses_explicit_next_day_end_and_round_trips_backup(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    backup = tmp_path / "calendar.sqlite3"
    try:
        event = store.add_event(
            "Night shift", "2026-12-12", "23:00", "01:00", 30, overnight=True
        )
        assert store.list_events("2026-12-12")[0]["overnight"] is True
        store.backup_to(backup)
        store.delete_event(event)
        store.restore_from(backup)
        assert store.list_events("2026-12-12")[0]["overnight"] is True
        with pytest.raises(ValueError, match="earlier"):
            store.add_event("Ambiguous", "2026-12-12", "09:00", "10:00", overnight=True)
    finally:
        store.close()


def test_finite_recurrence_occurrences_support_explicit_series_or_single_edits(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        first = store.add_event(
            "Practice", "2026-12-01", "09:00", "10:00", 15,
            recurrence_frequency="weekly", recurrence_interval=2, occurrence_count=3,
        )
        occurrences = store.list_events_range("2026-12-01", "2027-01-31")
        assert [event["date"] for event in occurrences] == [
            "2026-12-01", "2026-12-15", "2026-12-29"
        ]
        assert [event["occurrence_index"] for event in occurrences] == [1, 2, 3]
        assert len(store.list_reminders()) == 3
        backup = tmp_path / "recurrence-backup.sqlite3"
        store.backup_to(backup)
        store.validate_backup(backup)

        second = occurrences[1]
        store.edit_event(second["id"], "One exception", "2026-12-16", "10:00", "11:00",
                         overnight=False)
        assert store.list_events("2026-12-16")[0]["title"] == "One exception"
        store.edit_series(first, "Practice moved", "2026-12-02", "20:00", "21:00")
        shifted = store.list_events_range("2026-12-02", "2027-01-02")
        assert [event["date"] for event in shifted] == [
            "2026-12-02", "2026-12-17", "2026-12-30"
        ]
        assert all(event["title"] == "Practice moved" for event in shifted)
        assert all(event["start"] == "20:00" for event in shifted)

        store.delete_event(shifted[1]["id"])
        assert len(store.list_events_range("2026-12-02", "2027-01-02")) == 2
        store.delete_series(first)
        assert store.list_events_range("2026-12-02", "2027-01-02") == []
        assert store.list_reminders() == []
    finally:
        store.close()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"recurrence_frequency": "monthly", "occurrence_count": 2},
        {"recurrence_frequency": "daily", "recurrence_interval": 31, "occurrence_count": 2},
        {"recurrence_frequency": "weekly", "occurrence_count": 367},
        {"occurrence_count": True},
        {"recurrence_interval": True},
    ],
)
def test_recurrence_limits_reject_without_partial_events(tmp_path, kwargs):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    try:
        with pytest.raises(ValueError):
            store.add_event("Too much", "2026-12-12", "09:00", "10:00", **kwargs)
        assert store.list_events_range("2026-12-12") == []
    finally:
        store.close()


def test_calendar_ui_creates_weekly_overnight_recurrence(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store)

    def fill(editor):
        editor.title_input.SetValue("Overnight practice")
        editor.date_input.SetValue("2026-12-12")
        editor.start_input.SetValue("23:00")
        editor.end_input.SetValue("01:00")
        editor.overnight_input.SetValue(True)
        editor.recurrence_choice.SetSelection(2)
        editor.on_recurrence_choice(None)
        assert editor.recurrence_interval.IsEnabled() and editor.recurrence_count.IsEnabled()
        editor.recurrence_interval.SetValue("1")
        editor.recurrence_count.SetValue("3")

    editor_saves(monkeypatch, fill)
    try:
        dialog.on_new(None)
        events = store.list_events_range("2026-12-12", "2027-01-02")
        assert [event["date"] for event in events] == [
            "2026-12-12", "2026-12-19", "2026-12-26"
        ]
        assert all(event["overnight"] for event in events)
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_ui_requires_explicit_scope_for_recurrence_edits_and_deletes(
    tmp_path, monkeypatch
):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    start = date.today()
    store.add_event(
        "Series", start.isoformat(), "09:00", "10:00",
        recurrence_frequency="daily", occurrence_count=2,
    )
    original_ids = {
        event["id"] for event in store.list_events_range(start.isoformat())
    }
    dialog = CalendarDialog(None, store)

    def fill(editor):
        assert editor.GetTitle() == "Edit event: Series"
        assert not editor.recurrence_choice.IsShown()
        assert "series" in editor.note.GetLabel()
        editor.title_input.SetValue("Z exception")

    editor_saves(monkeypatch, fill)
    try:
        dialog._navigate(start)
        dialog.agenda.SetSelection(0)
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog.on_edit(None)
        events = store.list_events_range(start.isoformat())
        assert len(events) == 2
        assert sum(event["title"] == "Z exception" for event in events) == 1
        dialog._navigate(start)
        exception_id = next(event["id"] for event in dialog.events if event["title"] == "Z exception")
        dialog.agenda.SetSelection(next(
            index for index, event in enumerate(dialog.events) if event["id"] == exception_id
        ))
        dialog.on_delete(None)
        remaining = store.list_events_range(start.isoformat())
        assert len(remaining) == 1
        assert remaining[0]["series_id"] is not None
        assert remaining[0]["id"] in original_ids - {exception_id}
        assert remaining[0]["title"] == "Series"
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_event_link_persists_edits_and_is_optional(tmp_path):
    path = tmp_path / "meetings.sqlite3"
    link = "https://example.invalid/meeting?pwd=full%2Bpasscode&name=Deb#join"
    store = CalendarStore(path)
    event = store.add_event("Deb's meeting", "2026-12-12", "09:00", "10:00",
                            meeting_link=link)
    store.close()
    store = CalendarStore(path)
    try:
        assert store.get_event(event)["meeting_link"] == link
        store.edit_event(event, "Renamed", "2026-12-12", "09:00", "10:00")
        assert store.get_event(event)["meeting_link"] == link
        replacement = "https://example.invalid/other?token=keep&pwd=unchanged"
        store.edit_event(event, "Renamed", "2026-12-12", "09:00", "10:00",
                         meeting_link=replacement)
        assert store.get_event(event)["meeting_link"] == replacement
        with pytest.raises(ValueError, match="unsupported"):
            store.edit_event(event, "Do not save", "2026-12-12", "09:00", "10:00",
                             meeting_link="javascript:alert('secret')")
        assert store.get_event(event)["title"] == "Renamed"
        assert store.get_event(event)["meeting_link"] == replacement
        store.edit_event(event, "No link", "2026-12-12", "09:00", "10:00",
                         meeting_link="")
        assert store.get_event(event)["meeting_link"] == ""
    finally:
        store.close()


def test_recurring_overnight_links_edit_and_backup_without_loss(tmp_path):
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    link = "https://example.invalid/night?pwd=keep%2Fthis&room=1"
    backup = tmp_path / "private-calendar.sqlite3"
    try:
        first = store.add_event(
            "Night meeting", "2026-12-12", "23:00", "01:00", 15,
            overnight=True, recurrence_frequency="daily", occurrence_count=3,
            meeting_link=link,
        )
        events = store.list_events_range("2026-12-12")
        assert all(event["meeting_link"] == link for event in events)
        second = events[1]["id"]
        store.edit_event(second, "Night exception", "2026-12-13", "23:00", "01:00",
                         overnight=True, meeting_link="")
        assert store.get_event(first)["meeting_link"] == link
        store.edit_series(first, "Night renamed", "2026-12-12", "23:00", "01:00",
                          overnight=True)
        assert store.get_event(second)["meeting_link"] == ""
        store.backup_to(backup)
        store.edit_series(first, "Night renamed", "2026-12-12", "23:00", "01:00",
                          overnight=True, meeting_link="https://example.invalid/new?pwd=2")
        assert all(event["meeting_link"].endswith("pwd=2")
                   for event in store.list_events_range("2026-12-12"))
        store.restore_from(backup)
        assert store.get_event(first)["meeting_link"] == link
        assert store.get_event(second)["meeting_link"] == ""
        assert len(store.list_reminders()) == 3
    finally:
        store.close()


def test_v3_calendar_and_backup_migrate_links_without_altering_source_backup(tmp_path):
    from perspective_meetings import calendar_store

    database = tmp_path / "meetings.sqlite3"
    calendar_path = calendar_database_path(database)
    old = CalendarStore.__new__(CalendarStore)
    old._db = sqlite3.connect(calendar_path)
    old._create_v3_schema()
    old._db.execute(
        """INSERT INTO events(id, title, event_date, start_time, end_time, overnight)
           VALUES ('night', 'Old night', '2026-12-12', '23:00', '01:00', 1)"""
    )
    old._db.execute(
        "INSERT INTO reminders(id, event_id, lead_minutes, state) "
        "VALUES ('keep-reminder', 'night', 15, 'dismissed')"
    )
    old._db.execute(f"PRAGMA application_id = {calendar_store._APPLICATION_ID}")
    old._db.execute("PRAGMA user_version = 3")
    old._db.commit()
    old_backup = tmp_path / "v3-backup.sqlite3"
    with sqlite3.connect(old_backup) as destination:
        old._db.backup(destination)
    old.close()
    original_backup = old_backup.read_bytes()
    store = CalendarStore(database)
    try:
        assert store.get_event("night")["meeting_link"] == ""
        assert store.get_event("night")["overnight"] is True
        assert store.list_reminders()[0]["state"] == "dismissed"
        store.edit_event("night", "Changed", "2026-12-12", "23:00", "01:00",
                         overnight=True, meeting_link="https://example.invalid/?pwd=private")
        store.restore_from(old_backup)
        assert store.get_event("night")["title"] == "Old night"
        assert store.get_event("night")["meeting_link"] == ""
        assert old_backup.read_bytes() == original_backup
    finally:
        store.close()


def test_calendar_link_prefill_is_unsaved_until_save_and_link_can_be_cleared(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import calendar_ui
    from perspective_meetings.calendar_event_editor import EventEditorDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    meeting = {"name": "Deb's meeting", "url": "https://example.invalid/?pwd=complete&room=2"}
    editor = EventEditorDialog(None, store, calendar_ui.for_window(None), meeting=meeting,
                               initial_date=date.today())
    try:
        assert editor.GetTitle() == "New event"
        assert editor.title_input.GetValue() == meeting["name"]
        assert editor.link_input.GetValue() == meeting["url"]
        assert "Nothing is uploaded or opened" in " ".join(editor.note.GetLabel().split())
        assert store.list_events_range("0001-01-01") == []
        editor.start_input.SetValue("09:00")
        editor.end_input.SetValue("10:00")
        editor.reminder_enabled.SetValue(True)
        editor.on_save(None)
        assert editor.GetReturnCode() == wx.ID_OK
        event = store.list_events(date.today().isoformat())[0]
        assert editor.saved_id == event["id"]
        assert event["meeting_link"] == meeting["url"]
        assert len(store.list_reminders(event["id"])) == 1
    finally:
        editor.Destroy()
    dialog = calendar_ui.CalendarDialog(None, store)

    def fill(edit):
        assert edit.link_input.GetValue() == meeting["url"]
        edit.link_input.SetValue("")

    editor_saves(monkeypatch, fill)
    try:
        dialog.agenda.SetSelection(0)
        dialog.on_edit(None)
        assert store.get_event(event["id"])["meeting_link"] == ""
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_join_is_explicit_and_revalidates_current_saved_link(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import calendar_ui

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    opened = []
    monkeypatch.setattr(calendar_ui.os, "startfile", opened.append)
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda message, *args, **kwargs: messages.append(message) or wx.OK)
    link = "https://example.invalid/?pwd=do-not-log"
    store.add_event("Join test", date.today().isoformat(), "09:00", "10:00", meeting_link=link)
    dialog = calendar_ui.CalendarDialog(None, store)
    try:
        dialog.agenda.SetSelection(0)
        dialog.on_details(None)
        assert opened == []
        current = dialog.events[0]
        replacement = "https://example.invalid/new?pwd=keep-query"
        store.edit_event(current["id"], current["title"], current["date"],
                         current["start"], current["end"], meeting_link=replacement)
        dialog.on_join(None)
        assert opened == [replacement]
        assert "keep-query" not in dialog.status.GetValue()

        def fail_open(_link):
            raise OSError(f"Cannot open {replacement}")

        monkeypatch.setattr(calendar_ui.os, "startfile", fail_open)
        dialog.on_join(None)
        assert "keep-query" not in messages[-1]
        assert "registered application" in messages[-1]
        store._db.execute("UPDATE events SET meeting_link = ? WHERE id = ?",
                          ("file:///private-secret", current["id"]))
        store._db.commit()
        dialog.on_join(None)
        assert len(opened) == 1
        assert "unsupported" in messages[-1]
        assert "private-secret" not in messages[-1]
        store.edit_event(current["id"], current["title"], current["date"],
                         current["start"], current["end"], meeting_link="")
        dialog.on_join(None)
        assert "no meeting link" in messages[-1]
        assert len(opened) == 1
        store.delete_event(current["id"])
        dialog.on_join(None)
        assert "no longer exists" in messages[-1]
        assert len(opened) == 1
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_calendar_backup_discloses_private_links_before_writing(tmp_path, monkeypatch):
        import wx

        from perspective_meetings.calendar_ui import CalendarDialog

        app = wx.App.Get() or wx.App(False)
        store = CalendarStore(tmp_path / "meetings.sqlite3")
        dialog = CalendarDialog(None, store)
        messages = []
        monkeypatch.setattr(
            wx, "MessageBox",
            lambda message, *args, **kwargs: messages.append(message) or wx.NO,
        )
        monkeypatch.setattr(
            wx, "FileDialog", lambda *args, **kwargs: pytest.fail("A declined backup must not write"),
        )
        try:
            dialog.on_backup(None)
            assert "complete private meeting links and passcodes" in messages[0]
            assert "not encrypted" in messages[0]
        finally:
            dialog.Destroy()
            store.close()
            del app


def test_open_calendar_prefill_api_never_saves_or_opens(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import calendar_ui
    from perspective_meetings.calendar_event_editor import EventEditorDialog

    app = wx.App.Get() or wx.App(False)
    meeting = {"name": "Prefilled", "url": "https://example.invalid/?pwd=keep"}
    monkeypatch.setattr(
        calendar_ui.os, "startfile",
        lambda _: pytest.fail("Prefilling must not open a link"),
    )
    monkeypatch.setattr(calendar_ui, "CalendarDialog",
                        lambda *_a, **_k: pytest.fail("Prefill opens only the event editor"))

    def inspect_draft(dialog):
        assert dialog.title_input.GetValue() == meeting["name"]
        assert dialog.link_input.GetValue() == meeting["url"]
        assert dialog.editing_id is None
        assert dialog.store.list_events_range("0001-01-01") == []
        return wx.ID_CANCEL

    monkeypatch.setattr(EventEditorDialog, "ShowModal", inspect_draft)
    assert calendar_ui.open_calendar(None, tmp_path / "meetings.sqlite3", meeting) == wx.ID_CANCEL
    assert calendar_ui.open_calendar(None, tmp_path / "meetings.sqlite3", meeting,
                                     quick=True) == wx.ID_CANCEL
    del app


def _access_keys(window, kinds):
    keys = []
    for child in window.GetChildren():
        if isinstance(child, kinds) and child.IsShown():
            label = child.GetLabel().replace("&&", "")
            if "&" in label:
                keys.append((label[label.index("&") + 1].casefold(), label))
    return keys


@pytest.mark.parametrize("remote", [False, True])
@pytest.mark.usefixtures("google_developer_mode")
def test_calendar_panel_and_editor_access_keys_are_unique_and_avoid_menu_titles(
        tmp_path, monkeypatch, remote):
    import wx

    from perspective_meetings.calendar_event_editor import EventEditorDialog
    from perspective_meetings.calendar_ui import CalendarDialog, CalendarPanel

    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", remote)
    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    store.add_event("Event & more", date.today().isoformat(), "09:00", "10:00")
    store.add_event("Series", date.today().isoformat(), "11:00", "12:00",
                    recurrence_frequency="daily", occurrence_count=2)
    frame = wx.Frame(None)
    panel = CalendarPanel(frame, store, data_dir=tmp_path,
                          meeting_database=tmp_path / "meetings.sqlite3")
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    menu_titles = set("fevmcth")  # File Edit View Meeting Calendar Tools Help
    kinds = (wx.StaticText, wx.Button, wx.CheckBox)
    try:
        # Panel, including the conditional iCloud calendar and details controls.
        panel._show_controls((panel.icloud_calendar_label, panel.icloud_calendar_choice,
                              panel.source_status_label, panel.source_status), True)
        panel.agenda.SetSelection(0)
        panel.on_details(None)
        keys = _access_keys(panel, kinds)
        letters = [key for key, _label in keys]
        assert len(letters) == len(set(letters)), keys
        assert not set(letters) & menu_titles, keys
        assert set(letters) == set("gpxywrusdnoila"), keys
        assert panel.details_label.GetLabel() == "&Details for Event && more:"
        close_keys = _access_keys(dialog, kinds)
        assert dialog.close_button.GetLabel() == "Close"
        assert len({key for key, _ in close_keys}) == len(close_keys)
        # The event editor is a separate window, checked on its own (new and series edit).
        for event in (None, store.list_events(date.today().isoformat())[1]):
            editor = EventEditorDialog(frame, store, panel.date_format, event=event)
            try:
                keys = _access_keys(editor, kinds)
                letters = [key for key, _label in keys]
                assert len(letters) == len(set(letters)), keys
                expected = set("ilda" "nx" "bus")
                if event is None:
                    expected |= set("rko")
                assert set(letters) == expected, keys
                assert editor.cancel_button.GetLabel() == "Cancel"
            finally:
                editor.Destroy()
    finally:
        dialog.Destroy()
        frame.Destroy()
        store.close()
        del app
