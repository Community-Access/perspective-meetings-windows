from datetime import date, datetime, timedelta, timezone
import threading
import time
from types import SimpleNamespace

import pytest

from perspective_meetings import icloud_agenda
from perspective_meetings.calendar_sources import adjacent_item, local_item
from perspective_meetings.icloud_calendar import ICloudConflict, ICloudError


@pytest.fixture(autouse=True)
def spoken(monkeypatch):
    """Record calendar announcements instead of speaking them aloud."""
    from perspective_meetings import calendar_ui

    messages = []
    monkeypatch.setattr(calendar_ui, "announce",
                        lambda text, *_args, **_kwargs: messages.append(text))
    return messages


def event(uid, recurrence=""):
    data = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
            f"UID:{uid}\r\nSUMMARY:Title\r\n"
            "DTSTART:20261212T100000Z\r\nDTEND:20261212T110000Z\r\n"
            f"{recurrence}END:VEVENT\r\nEND:VCALENDAR\r\n")
    return SimpleNamespace(url=f"https://caldav.icloud.com/{uid}.ics", data=data)


def test_missing_or_unsaved_password_never_connects(monkeypatch, tmp_path):
    class Store:
        def __init__(self, _path):
            pass

        def load(self):
            return {"email": "user@example.com", "password": ""}

    monkeypatch.setattr(icloud_agenda, "ICloudAccountStore", Store)
    monkeypatch.setattr(icloud_agenda.cloud, "connect", lambda *_: pytest.fail("connected"))
    with pytest.raises(ICloudError, match="password is required"):
        icloud_agenda.browse(tmp_path)


def test_browse_reports_unsupported_recurrence_and_closes(monkeypatch):
    client = SimpleNamespace(closed=False)
    client.close = lambda: setattr(client, "closed", True)
    calendar = SimpleNamespace(url="https://caldav.icloud.com/cal/", name="Work")
    monkeypatch.setattr(icloud_agenda, "_connect", lambda _: (client, None, [calendar]))
    monkeypatch.setattr(icloud_agenda.cloud, "list_events", lambda _: [
        event("normal"), event("repeating", "RRULE:FREQ=MONTHLY\r\n"),
    ])
    items, status, calendars = icloud_agenda.browse(None)
    assert len(items) == 1
    assert calendars == [("https://caldav.icloud.com/cal/", "Work")]
    assert items[0].raw["calendar_name"] == "Work"
    assert items[0].start == datetime(2026, 12, 12, 10, tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
    assert "1 unsupported recurring events omitted" in status
    assert client.closed


def test_browse_includes_empty_calendars(monkeypatch):
    client = SimpleNamespace(close=lambda: None)
    calendars = [SimpleNamespace(url=f"https://caldav.icloud.com/{key}/", name="Work")
                 for key in ("first", "empty")]
    monkeypatch.setattr(icloud_agenda, "_connect", lambda _: (client, None, calendars))
    monkeypatch.setattr(icloud_agenda.cloud, "list_events", lambda _: [])
    items, status, choices = icloud_agenda.browse(None)
    assert not items
    assert status == "connected"
    assert choices == [(str(calendar.url), "Work") for calendar in calendars]


def test_calendar_selector_filters_cached_icloud_events_and_keeps_local(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import calendar_ui
    from perspective_meetings.calendar_sources import AgendaItem
    from perspective_meetings.calendar_store import CalendarStore

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    today = date.today()
    store.add_event("Local", today.isoformat(), "08:00", "09:00")
    dialog = calendar_ui.CalendarDialog(None, store)
    try:
        urls = ["https://caldav.icloud.com/first/", "https://caldav.icloud.com/empty/",
                "https://caldav.icloud.com/second/"]
        moment = datetime.combine(today, datetime.min.time()).replace(hour=10)
        dialog._remote_items["iCloud"] = [
            AgendaItem("iCloud", "first", "First", moment, moment + timedelta(hours=1),
                       {"calendar_url": urls[0], "calendar_name": "Work"}),
            AgendaItem("iCloud", "second", "Second", moment, moment + timedelta(hours=1),
                       {"calendar_url": urls[2], "calendar_name": "Work"}),
        ]
        dialog._source_states["iCloud"] = "connected"
        dialog.source_choice.SetStringSelection("Combined")
        dialog._set_icloud_calendars([(urls[0], "Work"), (urls[1], "Empty"), (urls[2], "Work")])
        dialog._show_source_status()
        # Shown only for iCloud sources (not merely disabled), with its label.
        assert dialog.icloud_calendar_choice.IsShown() and dialog.icloud_calendar_label.IsShown()
        assert dialog.icloud_calendar_choice.GetItems() == [
            "All iCloud calendars", "Empty", "Work (1)", "Work (2)"]
        monkeypatch.setattr(dialog, "refresh_agenda", lambda *_args, **_kwargs: pytest.fail("reloaded"))
        dialog.icloud_calendar_choice.SetStringSelection("Work (2)")
        dialog.on_icloud_calendar_choice(None)
        assert {event["id"] for event in dialog.events} == {
            "second", next(event["id"] for event in dialog._local_events)}
        seen = []
        monkeypatch.setattr(calendar_ui, "adjacent_item",
                            lambda items, *_args: seen.extend(items))
        dialog._navigate_event(today, 1)
        assert {item.event_id for item in seen if item.source == "iCloud"} == {"second"}
        assert not dialog._set_icloud_calendars([(urls[2], "Work"), (urls[0], "Work")])
        assert dialog._icloud_calendar_filter == urls[2]
        assert dialog._set_icloud_calendars([(urls[0], "Work")])
        assert dialog._icloud_calendar_filter is None
        dialog.source_choice.SetStringSelection("Local")
        dialog._show_source_status()
        assert not dialog.icloud_calendar_choice.IsShown()
        assert not dialog.icloud_calendar_label.IsShown()
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_change_rechecks_version_before_mutation_and_closes(monkeypatch):
    clients = []
    calendar = SimpleNamespace(url="https://caldav.icloud.com/cal/")
    remote = event("one")

    def connect(_):
        client = SimpleNamespace(closed=False)
        client.close = lambda: setattr(client, "closed", True)
        clients.append(client)
        return client, None, [calendar]

    monkeypatch.setattr(icloud_agenda, "_connect", connect)
    monkeypatch.setattr(icloud_agenda.cloud, "list_events", lambda _: [remote])
    monkeypatch.setattr(icloud_agenda.cloud, "load_event", lambda _, **_kwargs: {"version": '"new"'})
    monkeypatch.setattr(icloud_agenda.cloud, "delete_event", lambda *_: pytest.fail("deleted"))
    raw = {"calendar_url": str(calendar.url), "event_url": str(remote.url)}
    with pytest.raises(ICloudConflict):
        icloud_agenda.change(None, raw, {"version": '"old"'}, delete=True)
    assert clients[0].closed


def test_delete_uses_original_calendar_and_conditional_version(monkeypatch):
    client = SimpleNamespace(closed=False)
    client.close = lambda: setattr(client, "closed", True)
    calendars = [SimpleNamespace(url=f"https://caldav.icloud.com/{name}/")
                 for name in ("other", "original")]
    remote = event("one")
    called = []
    monkeypatch.setattr(icloud_agenda, "_connect", lambda _: (client, None, calendars))
    monkeypatch.setattr(icloud_agenda.cloud, "list_events",
                        lambda cal: [remote] if cal is calendars[1] else [])
    monkeypatch.setattr(icloud_agenda.cloud, "load_event", lambda _, **_kwargs: {"version": '"v1"'})
    monkeypatch.setattr(icloud_agenda.cloud, "delete_event",
                        lambda obj, version: called.append((obj, version)))
    raw = {"calendar_url": str(calendars[1].url), "event_url": str(remote.url)}
    icloud_agenda.change(None, raw, {"version": '"v1"'}, delete=True)
    assert called == [(remote, '"v1"')]
    assert client.closed


def test_edit_all_day_fields_preserves_schedule_and_checks_version(monkeypatch):
    client = SimpleNamespace(close=lambda: None)
    calendar = SimpleNamespace(url="https://caldav.icloud.com/cal/")
    remote = event("one")
    current = {"version": '"v1"', "title": "Original", "start": "2026-12-12",
               "end": "2026-12-14", "zone": "", "repeat": "None",
               "interval": "1", "count": "1", "all_day": True}
    calls = []
    monkeypatch.setattr(icloud_agenda, "_connect", lambda _: (client, None, [calendar]))
    monkeypatch.setattr(icloud_agenda.cloud, "list_events", lambda _: [remote])
    monkeypatch.setattr(icloud_agenda.cloud, "load_event",
                        lambda _, **kwargs: current if kwargs == {"allow_all_day": True} else None)
    monkeypatch.setattr(icloud_agenda.cloud, "update_event",
                        lambda *args, **kwargs: calls.append((args, kwargs)))
    raw = {"calendar_url": str(calendar.url), "event_url": str(remote.url)}
    icloud_agenda.change(None, raw, current, fields={"location": "Room 2"})
    assert calls[0][0][:2] == (remote, '"v1"')
    assert "DTEND;VALUE=DATE:20261214" in calls[0][0][2]
    assert calls[0][1] == {"fields": {"location": "Room 2"}, "schedule_changed": False,
                           "title_changed": False, "recurrence_changed": False}
    schedule = {key: current[key] for key in ("start", "end", "zone", "repeat", "interval", "count")}
    schedule["end"] = "2026-12-15"
    icloud_agenda.change(None, raw, current, schedule=schedule)
    assert "DTEND;VALUE=DATE:20261215" in calls[1][0][2]
    assert calls[1][1]["schedule_changed"] is True
    assert calls[1][1]["recurrence_changed"] is False


def test_icloud_agenda_editor_previews_changed_fields(monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import ICloudAgendaEditDialog

    app = wx.App.Get() or wx.App(False)
    snapshot = {"title": "Original", "location": "Room 1", "description": "Notes",
                "meeting_url": "https://example.com/meeting", "start": "2026-12-12",
                "end": "2026-12-14", "zone": "", "repeat": "None", "interval": "1",
                "count": "1", "all_day": True}
    dialog = ICloudAgendaEditDialog(None, snapshot)
    completed = []
    try:
        monkeypatch.setattr(dialog, "EndModal", completed.append)
        dialog.inputs["location"].SetValue("Room 2")
        dialog.inputs["description"].SetValue("")
        dialog.change_schedule.SetValue(True)
        dialog.on_change_schedule(None)
        dialog.inputs["end"].SetValue(dialog.date_format.format(date(2026, 12, 14)))
        dialog.on_preview(None)
        assert completed == [wx.ID_OK]
        assert dialog.changes == {"location": "Room 2", "description": ""}
        assert dialog.schedule["end"] == "2026-12-15"
    finally:
        dialog.Destroy()
        del app


def test_adjacent_event_uses_selection_and_day_anchor():
    first = local_item({"id": "1", "title": "a", "date": "2026-01-02",
                        "start": "09:00", "end": "10:00"})
    second = local_item({"id": "2", "title": "b", "date": "2026-01-02",
                         "start": "10:00", "end": "11:00"})
    assert adjacent_item([second, first], first, date(2026, 1, 2), 1) == second
    assert adjacent_item([second, first], None, date(2026, 1, 2), 1) == first
    assert adjacent_item([second, first], None, date(2026, 1, 3), -1) == second
    assert adjacent_item([second, first], second, date(2026, 1, 2), 1) is None


def test_calendar_dialog_source_and_event_navigation(tmp_path):
    import wx

    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    today = date.today()
    store.add_event("First", today.isoformat(), "09:00", "10:00")
    store.add_event("Next", (today + timedelta(days=1)).isoformat(), "09:00", "10:00")
    dialog = CalendarDialog(None, store, initial_source="Local")
    try:
        assert dialog.source_choice.GetStringSelection() == "Local"
        assert dialog.source_choice.IsShown()
        dialog.agenda.SetSelection(0)
        dialog.on_next_event(None)
        assert dialog.view_date == today + timedelta(days=1)
        assert dialog.agenda.GetSelection() == 0
        assert dialog.events[0]["title"] == "Next"
        with pytest.raises(ValueError):
            CalendarDialog(None, store, initial_source="invalid")
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_combined_dialog_loads_icloud_off_ui_thread_and_navigates(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_sources import AgendaItem
    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    today = date.today()
    store.add_event("Local", today.isoformat(), "09:00", "10:00")
    tomorrow = today + timedelta(days=1)
    remote = AgendaItem("iCloud", "id", "Cloud",
                        datetime.combine(tomorrow, datetime.min.time()).replace(hour=10),
                        datetime.combine(tomorrow, datetime.min.time()).replace(hour=11),
                        {"calendar_name": "Work"})
    calls = []

    def load(*_args):
        calls.append(threading.current_thread() is threading.main_thread())
        return [remote], "connected", [("https://caldav.icloud.com/work/", "Work")]

    monkeypatch.setattr(CalendarDialog, "_load_remote", staticmethod(load))
    dialog = CalendarDialog(None, store, data_dir=tmp_path, initial_source="Combined")
    try:
        deadline = time.monotonic() + 5

        def wait():
            while dialog._source_states["iCloud"] == "loading":
                app.Yield()
                assert time.monotonic() < deadline
                time.sleep(0.01)

        wait()
        assert calls and not any(calls)
        dialog.agenda.SetSelection(0)
        dialog.on_next_event(None)
        wait()
        assert dialog.view_date == tomorrow
        assert dialog.agenda.GetSelection() == 0
        assert dialog.events[0]["_agenda_item"].title == "Cloud"
    finally:
        dialog.Destroy()
        store.close()


def test_icloud_change_requires_confirmation_and_targets_original(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_sources import AgendaItem
    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    raw = {"calendar_name": "Original", "calendar_url": "original", "event_url": "event"}
    item = AgendaItem("iCloud", "event", "Old", date.today(),
                      date.today() + timedelta(days=1), raw)
    snapshot = {"title": "Old", "start": "2026-01-01 09:00", "end": "2026-01-01 10:00",
                "zone": "UTC", "repeat": "None", "count": "1", "version": '"v1"'}
    submissions, changes = [], []
    monkeypatch.setattr(dialog, "_submit_remote",
                        lambda source, operation, done: submissions.append((source, operation)))
    monkeypatch.setattr(icloud_agenda, "change",
                        lambda *args, **kwargs: changes.append((args, kwargs)))
    try:
        dialog._icloud_session = ("user@example.com", "session-secret")
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
        dialog._confirm_icloud(item, snapshot, delete=True)
        assert not submissions
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
        dialog._confirm_icloud(item, snapshot, delete=True)
        assert submissions[0][0] == "iCloud"
        submissions[0][1]()
        assert changes == [((tmp_path, raw, snapshot),
                            {"title": None, "delete": True,
                             "session": ("user@example.com", "session-secret")})]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_icloud_agenda_edit_confirms_and_submits_details_and_schedule(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import calendar_ui
    from perspective_meetings.calendar_sources import AgendaItem
    from perspective_meetings.calendar_store import CalendarStore

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    dialog = calendar_ui.CalendarDialog(None, store, data_dir=tmp_path)
    raw = {"calendar_name": "Work", "calendar_url": "original", "event_url": "event"}
    item = AgendaItem("iCloud", "event", "Old", date.today(),
                      date.today() + timedelta(days=1), raw)
    snapshot = {"title": "Old", "start": "2026-01-01", "end": "2026-01-02", "zone": "",
                "repeat": "None", "interval": "1", "count": "1", "all_day": True,
                "version": '"v1"'}
    schedule = {"start": "2026-01-01", "end": "2026-01-03", "zone": "",
                "repeat": "None", "interval": "1", "count": "1"}
    calls, previews = [], []

    class Editor:
        def __init__(self, _parent, _snapshot):
            self.changes = {"location": "Room 2"}
            self.schedule = schedule

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            return wx.ID_OK

    monkeypatch.setattr(calendar_ui, "ICloudAgendaEditDialog", Editor)
    monkeypatch.setattr(wx, "MessageBox", lambda text, *_args: previews.append(text) or wx.YES)
    monkeypatch.setattr(dialog, "_submit_remote", lambda _source, operation, _done: operation())
    monkeypatch.setattr(icloud_agenda, "change", lambda *args, **kwargs: calls.append((args, kwargs)))
    try:
        dialog._confirm_icloud(item, snapshot, delete=False)
        assert calls[0][0] == (tmp_path, raw, snapshot)
        assert calls[0][1]["fields"] == {"location": "Room 2"}
        assert calls[0][1]["schedule"] == schedule
        assert "2026-01-02" in previews[0] and "Room 2" in previews[0]
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_open_calendar_initial_source_and_legacy_default(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_ui import CalendarDialog, open_calendar

    app = wx.App.Get() or wx.App(False)
    monkeypatch.setattr(CalendarDialog, "_load_remote", staticmethod(lambda *_: ([], "connected", [])))
    monkeypatch.setattr(CalendarDialog, "ShowModal",
                        lambda self: self.source_choice.GetStringSelection())
    monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: wx.OK)
    try:
        assert open_calendar(None, tmp_path / "calendar.sqlite3") == "Local"
        assert open_calendar(None, tmp_path / "calendar.sqlite3", initial_source="Combined") == "Combined"
        assert open_calendar(None, tmp_path / "calendar.sqlite3", initial_source="bad") == wx.ID_CANCEL
    finally:
        del app


def test_session_password_is_used_only_for_matching_saved_account(monkeypatch, tmp_path):
    class Store:
        def __init__(self, _path):
            pass

        def load(self):
            return {"email": "user@example.com", "password": ""}

    calls = []
    monkeypatch.setattr(icloud_agenda, "ICloudAccountStore", Store)
    monkeypatch.setattr(icloud_agenda.cloud, "connect",
                        lambda email, password: calls.append((email, password)))
    icloud_agenda._connect(tmp_path, ("USER@example.com", "session-secret"))
    assert calls == [("user@example.com", "session-secret")]
    with pytest.raises(icloud_agenda.ICloudPasswordRequired):
        icloud_agenda._connect(tmp_path, ("other@example.com", "session-secret"))
    assert len(calls) == 1
    assert not list(tmp_path.iterdir())


def test_session_password_prompt_runs_on_ui_and_retries_in_worker(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    calls, prompts = [], []

    def load(_source, _path, _start, _end, session=None):
        calls.append((threading.current_thread() is threading.main_thread(), session))
        if session is None:
            raise icloud_agenda.ICloudPasswordRequired("user@example.com")
        return [], "connected", []

    def prompt(dialog, email):
        prompts.append((threading.current_thread() is threading.main_thread(), email))
        dialog._icloud_session = (email, "session-secret")
        return True

    monkeypatch.setattr(CalendarDialog, "_load_remote", staticmethod(load))
    monkeypatch.setattr(CalendarDialog, "_prompt_icloud_password", prompt)
    dialog = CalendarDialog(None, store, data_dir=tmp_path, initial_source="iCloud")
    try:
        deadline = time.monotonic() + 5
        while dialog._source_states["iCloud"] == "loading":
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert not prompts
        assert "Refresh" in dialog._source_states["iCloud"]
        dialog.on_refresh(None)
        while dialog._source_states["iCloud"] != "connected":
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert prompts == [(True, "user@example.com")]
        assert calls == [(False, None), (False, None),
                         (False, ("user@example.com", "session-secret"))]
        assert not (tmp_path / "icloud-account.dpapi").exists()
    finally:
        dialog.Destroy()
        assert dialog._icloud_session is None
        store.close()


def test_delete_passes_session_to_short_lived_client(monkeypatch):
    client = SimpleNamespace(closed=False)
    client.close = lambda: setattr(client, "closed", True)
    calendar = SimpleNamespace(url="https://caldav.icloud.com/cal/")
    remote = event("one")
    calls = []

    def connect(data_dir, session):
        calls.append((data_dir, session))
        return client, None, [calendar]

    monkeypatch.setattr(icloud_agenda, "_connect", connect)
    monkeypatch.setattr(icloud_agenda.cloud, "list_events", lambda _: [remote])
    monkeypatch.setattr(icloud_agenda.cloud, "load_event", lambda _, **_kwargs: {"version": '"v1"'})
    monkeypatch.setattr(icloud_agenda.cloud, "delete_event",
                        lambda obj, version: calls.append((obj, version)))
    raw = {"calendar_url": str(calendar.url), "event_url": str(remote.url)}
    session = ("user@example.com", "session-secret")
    icloud_agenda.change("app-data", raw, {"version": '"v1"'}, delete=True, session=session)
    assert calls == [("app-data", session), (remote, '"v1"')]
    assert client.closed


def test_password_dialog_cancel_and_nonpersistent_entry(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    outcomes = [wx.ID_CANCEL, wx.ID_OK]
    cleared, messages = [], []

    class PasswordDialog:
        def __init__(self, _parent, message, _caption):
            messages.append(message)
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            pass
        def ShowModal(self):
            return outcomes.pop(0)
        def GetValue(self):
            return "temporary-secret"
        def SetValue(self, value):
            cleared.append(value)
        def GetChildren(self):
            return []
        def FindWindow(self, _id):
            return None
        def Bind(self, *_args, **_kwargs):
            pass

    monkeypatch.setattr(wx, "PasswordEntryDialog", PasswordDialog)
    try:
        assert not dialog._prompt_icloud_password("user@example.com")
        assert dialog._icloud_session is None
        assert dialog._prompt_icloud_password("user@example.com")
        assert dialog._icloud_session == ("user@example.com", "temporary-secret")
        assert cleared == [""]
        assert "not saved" in messages[-1]
        assert not (tmp_path / "icloud-account.dpapi").exists()
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_source_and_view_choices_do_not_prompt_or_steal_focus(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    prompts = []

    def needs_password(*_args):
        raise icloud_agenda.ICloudPasswordRequired("user@example.com")

    monkeypatch.setattr(CalendarDialog, "_load_remote", staticmethod(needs_password))
    monkeypatch.setattr(CalendarDialog, "_prompt_icloud_password",
                        lambda *_args, **_kwargs: prompts.append(True))
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    dialog.Show()
    try:
        dialog.source_choice.SetStringSelection("iCloud")
        dialog.source_choice.SetFocus()
        app.Yield()
        dialog.on_source_choice(None)
        deadline = time.monotonic() + 5
        while dialog._source_states["iCloud"] == "loading":
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert not prompts
        assert wx.Window.FindFocus() == dialog.source_choice
        dialog.view_choice.SetStringSelection("Week")
        dialog.view_choice.SetFocus()
        app.Yield()
        dialog.on_view_choice(None)
        while dialog._source_states["iCloud"] == "loading":
            app.Yield()
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert not prompts
        assert wx.Window.FindFocus() == dialog.view_choice
        assert "Refresh" in dialog.source_status.GetLabel()
        assert dialog.source_status.IsShown()  # A selected source has a problem.
    finally:
        dialog.Destroy()
        store.close()
