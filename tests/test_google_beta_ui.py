import sys
import threading

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx dialog")
wx = pytest.importorskip("wx")

from perspective_meetings import google_beta_ui as beta
from perspective_meetings.google_auth import GoogleAuthError
from perspective_meetings.google_calendar import (
    GoogleCalendarError,
    GoogleWriteUncertain,
)


@pytest.fixture
def app():
    return wx.GetApp() or wx.App(False)


class Service:
    def __init__(self):
        self.calls = []

    def connect(self, cancel):
        self.calls.append(("connect", threading.get_ident()))
        return object(), (
            {"id": "read", "summary": "Reader", "accessRole": "reader"},
            {"id": "write", "summary": "Test calendar", "accessRole": "writer"},
        )

    def events(self, auth, calendar_id, start, end, cancel):
        self.calls.append(("events", threading.get_ident(), calendar_id, start, end))
        return ({"id": "event", "etag": '"version"', "summary": "Test",
                 "start": {"dateTime": "2026-03-01T10:00:00-07:00", "timeZone": "America/Phoenix"},
                 "end": {"dateTime": "2026-03-01T11:00:00-07:00"},
                 "attendees": [{"email": "test@example.invalid"}]},)

    def write(self, auth, calendar_id, operation, event, changes, cancel):
        self.calls.append((operation, threading.get_ident(), calendar_id, event, changes))

def finish(dialog):
    dialog._future.result(timeout=5)
    dialog._on_timer(None)


def test_beta_browse_write_confirmations_and_no_session_end_control(app, monkeypatch):
    prompts = []
    answer = [wx.NO]

    def message(text, *args):
        prompts.append(text)
        return answer[0]

    monkeypatch.setattr(wx, "MessageBox", message)
    monkeypatch.setattr(beta, "_confirm_write",
                        lambda parent, text, action: prompts.append(text) or answer[0] == wx.YES)
    service = Service()
    dialog = beta.GoogleBetaDialog(None, ".", service=service)
    try:
        dialog.on_connect(None)
        finish(dialog)
        assert service.calls[0][1] != threading.get_ident()
        dialog.calendar_choice.SetSelection(1)
        dialog.on_calendar(None)
        dialog.start.SetValue("2026-03-01")
        dialog.end.SetValue("2026-03-02")
        dialog.on_load(None)
        finish(dialog)
        assert service.calls[1][1] != threading.get_ident()
        dialog.agenda.SetSelection(0)
        dialog.on_select(None)
        dialog.title.SetValue("Changed")
        answer[0] = wx.NO
        dialog.on_edit(None)
        assert len(service.calls) == 2
        assert "guests" in prompts[-1] and "none" in prompts[-1]
        answer[0] = wx.YES
        dialog.on_edit(None)
        finish(dialog)
        assert service.calls[-1][0] == "edit"
        assert service.calls[-1][1] != threading.get_ident()
        assert service.calls[-1][2] == "write"
        assert service.calls[-1][4] == {"summary": "Changed"}
        dialog.on_load(None)
        finish(dialog)
        dialog.agenda.SetSelection(0)
        dialog.on_select(None)
        dialog.on_delete(None)
        finish(dialog)
        assert service.calls[-1][0] == "delete"
        dialog.title.SetValue("New synthetic event")
        dialog.event_start.SetValue("2026-03-01")
        dialog.event_end.SetValue("2026-03-02")
        dialog.on_create(None)
        finish(dialog)
        assert service.calls[-1][0] == "create"
        assert service.calls[-1][4]["start"] == {"date": "2026-03-01"}
        assert dialog.auth is not None
        assert not hasattr(dialog, "disconnect_button")
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_opening_automatically_connects_and_loads_the_default_calendar(app):
    service = Service()
    dialog = beta.GoogleBetaDialog(None, ".", service=service)
    try:
        assert not hasattr(dialog, "connect_button")
        assert not hasattr(dialog, "disconnect_button")
        dialog.Show()
        wx.YieldIfNeeded()
        assert service.calls[0][0] == "connect"
        assert dialog.cancel_button.IsEnabled()
        finish(dialog)
        assert dialog._action == "load"
        finish(dialog)
        assert [call[0] for call in service.calls] == ["connect", "events"]
        assert service.calls[1][2] == "write"
        assert len(dialog.events) == 1
        assert "Loaded 1 events" in dialog.status.GetLabel()
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_automatic_connection_keeps_saved_account_error_guidance(app):
    class Failed(Service):
        def connect(self, _cancel):
            raise GoogleAuthError("private account details")

    dialog = beta.GoogleBetaDialog(None, ".", service=Failed())
    try:
        dialog.Show()
        wx.YieldIfNeeded()
        with pytest.raises(GoogleAuthError):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        assert "Preferences Accounts" in dialog.status.GetLabel()
        assert "private" not in dialog.status.GetLabel()
        assert not hasattr(dialog, "connect_button")
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_service_passes_no_notification_policy_and_versions(monkeypatch):
    calls = []

    class Client:
        def __init__(self, auth, calendar, **kwargs):
            calls.append(("init", calendar, kwargs))

        def create_event(self, changes, **kwargs):
            calls.append(("create", changes, kwargs))

        def update_event(self, event_id, etag, changes, **kwargs):
            calls.append(("edit", event_id, etag, changes, kwargs))

        def delete_event(self, event_id, etag, **kwargs):
            calls.append(("delete", event_id, etag, kwargs))

    monkeypatch.setattr(beta, "GoogleCalendar", Client)
    service = beta.GoogleBetaService(".")
    event = {"id": "id", "etag": '"v"'}
    for action in ("create", "edit", "delete"):
        service.write(object(), "calendar", action, event, {"summary": "Synthetic"}, threading.Event())
        assert calls[-1][-1]["send_updates"] == "none"
        assert calls[-1][-1]["confirmed"] is True
        assert calls[-1][-1]["notifications_confirmed"] is True
    assert calls[-1][-1]["delete_confirmed"] is True
    assert calls[-1][1:3] == ("id", '"v"')


def test_service_exposes_bounded_number_of_series_masters(monkeypatch):
    occurrence = {"id": "instance", "recurringEventId": "series"}
    master = {
        "id": "series", "etag": '"v1"', "start": {"date": "2026-03-01"},
        "end": {"date": "2026-03-02"}, "recurrence": ["RRULE:FREQ=DAILY;COUNT=4"],
    }

    class Client:
        def __init__(self, *_args, **_kwargs):
            pass

        def occurrences(self, *_args):
            return (occurrence,)

        def get_event(self, event_id):
            assert event_id == "series"
            return master

    monkeypatch.setattr(beta, "GoogleCalendar", Client)
    service = beta.GoogleBetaService(".")
    assert service.events(object(), "calendar", "start", "end", threading.Event()) == (
        occurrence, master,
    )
    assert service.omitted_series == 0


def test_beta_uses_shared_calendar_write_grant(monkeypatch, tmp_path):
    seen = []
    auth = object()

    class Account:
        def __init__(self, path):
            assert path == tmp_path

        def restore(self, kind):
            seen.append(kind)
            return auth

    class Calendar:
        def __init__(self, actual, calendar_id, **kwargs):
            assert actual is auth and calendar_id == "primary"
            assert kwargs["two_way_enabled"]

        def list_calendars(self):
            return ()

    monkeypatch.setattr(beta, "SharedGoogleAccount", Account)
    monkeypatch.setattr(beta, "GoogleCalendar", Calendar)
    assert beta.GoogleBetaService(tmp_path).connect(threading.Event()) == (auth, ())
    assert seen == ["calendar_write"]


def test_f6_reads_current_status(app, monkeypatch):
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda text, *_args: messages.append(text))
    dialog = beta.GoogleBetaDialog(None, ".", service=Service())
    try:
        dialog.status.SetLabel("Connected. Choose a calendar and show events.")
        event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        event.SetKeyCode(wx.WXK_F6)
        dialog.GetEventHandler().ProcessEvent(event)
        assert messages == ["Connected. Choose a calendar and show events."]
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


@pytest.mark.parametrize(("start", "end"), [
    ("2026-01-01", "2026-01-01"),
    ("2026-01-01", "2026-01-02T00:00:00Z"),
    ("2026-01-01T10:00:00", "2026-01-01T11:00:00"),
    ("2026-01-01 10:00:00+00:00", "2026-01-01T11:00:00Z"),
])
def test_invalid_event_dates_are_rejected(start, end):
    with pytest.raises(ValueError):
        beta._changes("test", start, end)


def test_recurring_and_special_events_are_not_editable():
    event = {"id": "id", "etag": '"v"', "start": {"date": "2026-01-01"},
             "end": {"date": "2026-01-02"}}
    assert beta._editable(event)
    assert beta._editable(dict(event, recurrence=["RRULE:FREQ=DAILY;COUNT=10"]))
    assert not beta._editable(dict(event, recurringEventId="series"))
    assert not beta._editable(dict(event, eventType="focusTime"))
    assert not beta._editable(dict(event, etag=""))
    assert not beta._editable(dict(event, summary="x" * 1001))
    assert not beta._editable(dict(event, start={"date": None}))


def test_unchanged_fields_preserve_original_timezone_and_title_whitespace():
    original = {"summary": " Test ", "start": {
        "dateTime": "2026-03-01T10:00:00-07:00", "timeZone": "America/Phoenix"},
        "end": {"dateTime": "2026-03-01T11:00:00-07:00"}}
    assert beta._changes(" Test ", "2026-03-01T10:00:00-07:00",
                         "2026-03-01T11:00:00-07:00", original) == {}


def test_native_field_changes_are_complete_and_leave_unedited_fields_alone():
    original = {
        "location": "Room 1", "colorId": "1", "visibility": "default",
        "transparency": "opaque", "guestsCanInviteOthers": True,
        "guestsCanModify": False, "guestsCanSeeOtherGuests": True,
        "anyoneCanAddSelf": False,
        "attendees": [{"email": "guest@example.invalid", "responseStatus": "accepted"}],
        "reminders": {"useDefault": True},
        "attachments": [{"fileUrl": "https://drive.google.com/file/d/test", "title": "Agenda"}],
        "conferenceData": {"entryPoints": [{"entryPointType": "video"}]},
    }
    unchanged = {
        "location": "Room 1", "colorId": "1", "visibility": "default",
        "transparency": "opaque", "guestsCanInviteOthers": True,
        "guestsCanModify": False, "guestsCanSeeOtherGuests": True,
        "anyoneCanAddSelf": False, "attendees": "guest@example.invalid",
        "reminders": {"useDefault": True, "overrides": ""},
    }
    assert beta._event_option_changes(original, unchanged) == {}

    changed = dict(unchanged, location="Room 2", colorId="default",
                   visibility="private", transparency="transparent",
                   guestsCanModify=True, attendees="guest@example.invalid\nnew@example.invalid",
                   reminders={"useDefault": False, "overrides": "popup:10,email:30"})
    assert beta._event_option_changes(original, changed) == {
        "location": "Room 2", "colorId": None, "visibility": "private",
        "transparency": "transparent", "guestsCanModify": True,
        "attendees": ["guest@example.invalid", "new@example.invalid"],
        "reminders": {
            "useDefault": False,
            "overrides": [{"method": "popup", "minutes": 10},
                          {"method": "email", "minutes": 30}],
        },
    }


def test_reusable_snapshot_editor_returns_only_changed_fields():
    snapshot = {
        "id": "series", "etag": '"v1"', "summary": "Original",
        "start": {"dateTime": "2026-03-01T10:00:00-07:00", "timeZone": "America/Phoenix"},
        "end": {"dateTime": "2026-03-01T11:00:00-07:00", "timeZone": "America/Phoenix"},
        "recurrence": ["RRULE:FREQ=WEEKLY;COUNT=10;BYDAY=WE,MO"],
        "attendees": [{"email": "guest@example.invalid", "responseStatus": "accepted"}],
        "attachments": [{"fileUrl": "https://drive.google.com/private"}],
        "conferenceData": {"entryPoints": [{"uri": "https://meet.invalid"}]},
    }
    changes = beta.event_changes_from_snapshot(snapshot, {
        "title": "Changed", "start": "2026-03-01T10:00:00-07:00",
        "end": "2026-03-01T11:00:00-07:00",
        "recurrence": {
            "frequency": "weekly", "interval": 1, "count": 10,
            "weekdays": ["WE", "MO"],
        },
    })
    assert changes == {"summary": "Changed"}
    untitled = dict(snapshot, summary=None, recurrence=[])
    assert beta.event_changes_from_snapshot(untitled, {
        "title": "", "start": "2026-03-01T10:00:00-07:00",
        "end": "2026-03-01T11:00:00-07:00", "location": "Room 2",
    }) == {"location": "Room 2"}
    complex_series = dict(snapshot, recurrence=[
        "RRULE:FREQ=WEEKLY;COUNT=10", "EXDATE:20260302T100000Z",
    ])
    with pytest.raises(ValueError, match="preserved unchanged"):
        beta.event_changes_from_snapshot(complex_series, {
            "title": "Original", "start": "2026-03-01T10:00:00-07:00",
            "end": "2026-03-01T11:00:00-07:00", "recurrence": "none",
        })
    assert beta.event_changes_from_snapshot(complex_series, {
        "title": "Changed", "start": "2026-03-01T10:00:00-07:00",
        "end": "2026-03-01T11:00:00-07:00",
    }) == {"summary": "Changed"}
    with pytest.raises(ValueError):
        beta.event_changes_from_snapshot(snapshot, {
            "title": "Changed", "start": "2026-03-01T10:00:00-07:00",
            "end": "2026-03-01T11:00:00-07:00",
            "recurrence": {
                "frequency": "weekly", "interval": 1, "count": 999, "weekdays": [],
            },
        })


def test_recurring_series_editor_builds_explicit_bounded_patch(app, monkeypatch):
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    prompts = []
    monkeypatch.setattr(beta, "_confirm_write",
                        lambda _parent, text, _action: prompts.append(text) or True)

    class SeriesService(Service):
        def events(self, *args):
            return ({
                "id": "series", "etag": '"version"', "summary": "Test series",
                "start": {"date": "2026-03-01"}, "end": {"date": "2026-03-02"},
                "recurrence": ["RRULE:FREQ=WEEKLY;COUNT=10;BYDAY=MO"],
            },)

    service = SeriesService()
    dialog = beta.GoogleBetaDialog(None, ".", service=service)
    try:
        dialog.on_connect(None)
        finish(dialog)
        dialog.calendar_choice.SetSelection(1)
        dialog.on_calendar(None)
        dialog.on_load(None)
        finish(dialog)
        dialog.agenda.SetSelection(0)
        dialog.on_select(None)
        assert dialog.repeat_choice.GetSelection() == 2
        dialog.repeat_count.SetValue("12")
        dialog.on_edit(None)
        finish(dialog)
        assert service.calls[-1][0] == "edit"
        assert service.calls[-1][4] == {
            "recurrence": ["RRULE:FREQ=WEEKLY;BYDAY=MO;COUNT=12"],
        }
        assert "entire recurring series" in prompts[-1]
        assert "12 occurrences" in prompts[-1]
        assert not dialog.delete_button.IsEnabled()
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_native_field_editor_submits_selected_values_with_explicit_confirmation(app, monkeypatch):
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    prompts = []
    monkeypatch.setattr(beta, "_confirm_write",
                        lambda _parent, text, _action: prompts.append(text) or True)

    class EventService(Service):
        def events(self, *args):
            event = super().events(*args)[0]
            event["attendees"] = [{"email": "guest@example.invalid",
                                   "responseStatus": "accepted"}]
            event["reminders"] = {"useDefault": True}
            event["location"] = "Room 1"
            return (event,)

    service = EventService()
    dialog = beta.GoogleBetaDialog(None, ".", service=service)
    try:
        dialog.on_connect(None)
        finish(dialog)
        dialog.calendar_choice.SetSelection(1)
        dialog.on_calendar(None)
        dialog.on_load(None)
        finish(dialog)
        dialog.agenda.SetSelection(0)
        dialog.on_select(None)
        dialog.location.SetValue("Room 2")
        assert dialog.color_choice.SetStringSelection("Tomato")
        dialog.visibility_choice.SetSelection(1)
        dialog.transparency_choice.SetSelection(1)
        dialog.guest_permissions["guestsCanModify"].SetValue(True)
        dialog.attendees.SetValue("guest@example.invalid\nnew@example.invalid")
        dialog.reminders_default.SetValue(False)
        dialog.reminders.SetValue("popup:10")
        dialog.on_edit(None)
        finish(dialog)
        changes = service.calls[-1][4]
        assert changes == {
            "location": "Room 2", "colorId": "11", "visibility": "public",
            "transparency": "transparent", "guestsCanModify": True,
            "attendees": ["guest@example.invalid", "new@example.invalid"],
            "reminders": {
                "useDefault": False, "overrides": [{"method": "popup", "minutes": 10}],
            },
        }
        assert "new@example.invalid" in prompts[-1]
        assert "notification" in prompts[-1].lower()
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_guest_and_reminder_editors_reject_data_loss_and_invalid_values():
    with pytest.raises(ValueError, match="omitted"):
        beta._event_option_changes(
            {"attendeesOmitted": True, "attendees": [{"email": "guest@example.invalid"}]},
            {"attendees": "guest@example.invalid"},
        )
    with pytest.raises(ValueError, match="unique"):
        beta._event_option_changes(None, {"attendees": "guest@example.invalid\nGUEST@example.invalid"})
    with pytest.raises(ValueError, match="five"):
        beta._reminder_overrides("popup:1,email:2,popup:3,email:4,popup:5,email:6")


def test_sign_in_cancellation_does_not_block_gui_or_accept_result(app, monkeypatch):
    started, release = threading.Event(), threading.Event()

    class Slow(Service):
        def connect(self, cancel):
            started.set()
            release.wait(5)
            assert cancel.is_set()
            return object(), ()

    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = beta.GoogleBetaDialog(None, ".", service=Slow())
    try:
        dialog.Show()
        wx.YieldIfNeeded()
        assert started.wait(5)
        assert dialog.cancel_button.IsEnabled()
        assert not dialog.close_button.IsEnabled()
        dialog.on_cancel(None)
        release.set()
        finish(dialog)
        assert dialog.auth is None
        assert "cancelled" in dialog.status.GetLabel()
    finally:
        release.set()
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_uncertain_create_warns_and_requires_inspection(app, monkeypatch):
    prompts = []
    monkeypatch.setattr(wx, "MessageBox", lambda text, *args: prompts.append(text) or wx.YES)
    monkeypatch.setattr(beta, "_confirm_write", lambda *args: True)

    class Uncertain(Service):
        def write(self, *args):
            error = GoogleWriteUncertain("unknown")
            error.event_id = "synthetic123"
            raise error

    dialog = beta.GoogleBetaDialog(None, ".", service=Uncertain())
    try:
        dialog.on_connect(None)
        finish(dialog)
        dialog.calendar_choice.SetSelection(1)
        dialog.on_calendar(None)
        dialog.title.SetValue("New")
        dialog.event_start.SetValue("2026-03-01")
        dialog.event_end.SetValue("2026-03-02")
        dialog.on_create(None)
        with pytest.raises(GoogleWriteUncertain):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        assert "Do not retry" in prompts[-1]
        assert "synthetic123" in prompts[-1]
        assert "unknown" in dialog.status.GetLabel()
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_create_and_edit_description_with_full_confirmation(app, monkeypatch):
    prompts = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    monkeypatch.setattr(beta, "_confirm_write",
                        lambda parent, text, action: prompts.append(text) or True)
    service = Service()
    dialog = beta.GoogleBetaDialog(None, ".", service=service)
    try:
        dialog.on_connect(None)
        finish(dialog)
        dialog.calendar_choice.SetSelection(1)
        dialog.on_calendar(None)
        dialog.title.SetValue("Meeting")
        dialog.event_start.SetValue("2026-03-01T10:00:00-07:00")
        dialog.event_end.SetValue("2026-03-01T11:00:00-07:00")
        description = "Join test meeting\nhttps://meet.example.invalid/synthetic"
        dialog.description.SetValue(description)
        dialog.on_create(None)
        assert description in prompts[-1]
        finish(dialog)
        assert service.calls[-1][4]["description"] == description
        dialog.start.SetValue("2026-03-01")
        dialog.end.SetValue("2026-03-02")
        dialog.on_load(None)
        finish(dialog)
        dialog.agenda.SetSelection(0)
        dialog.on_select(None)
        dialog.description.SetValue(description)
        dialog.on_edit(None)
        assert description in prompts[-1]
        finish(dialog)
        assert service.calls[-1][4] == {"description": description}
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


@pytest.mark.parametrize("description", [
    "Original\r\ntext  ",
    '<a href="https://meet.example.invalid/test">Join</a>',
    "x" * 10001,
    "unrepresentable\x00content",
])
def test_unchanged_descriptions_are_never_in_patch(app, monkeypatch, description):
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    monkeypatch.setattr(beta, "_confirm_write", lambda *args: True)

    class Descriptions(Service):
        def events(self, *args):
            event = super().events(*args)[0]
            event["description"] = description
            return (event,)

    service = Descriptions()
    dialog = beta.GoogleBetaDialog(None, ".", service=service)
    try:
        dialog.on_connect(None)
        finish(dialog)
        dialog.calendar_choice.SetSelection(1)
        dialog.on_calendar(None)
        dialog.on_load(None)
        finish(dialog)
        dialog.agenda.SetSelection(0)
        dialog.on_select(None)
        assert dialog.description.IsEnabled() == beta._plain_description(description)
        if not beta._plain_description(description):
            assert "preserved exactly" in dialog.description_notice.GetLabel()
        dialog.title.SetValue("Updated")
        dialog.on_edit(None)
        finish(dialog)
        assert service.calls[-1][4] == {"summary": "Updated"}
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_time_zone_preserved_when_timed_event_is_changed():
    original = {"summary": "Test",
                "start": {"dateTime": "2026-03-01T10:00:00-07:00", "timeZone": "America/Phoenix"},
                "end": {"dateTime": "2026-03-01T11:00:00-07:00", "timeZone": "America/Phoenix"}}
    changes = beta._changes("Test", "2026-03-02T10:00:00-07:00",
                            "2026-03-02T11:00:00-07:00", original)
    assert changes["start"]["timeZone"] == "America/Phoenix"
    assert changes["end"]["timeZone"] == "America/Phoenix"
    with pytest.raises(ValueError, match="time zone"):
        beta._changes("Test", "2026-03-02T10:00:00-06:00",
                      "2026-03-02T11:00:00-06:00", original)
    with pytest.raises(ValueError, match="all-day"):
        beta._changes("Test", "2026-03-02", "2026-03-03", original)


@pytest.mark.parametrize("exception", [
    GoogleAuthError("private response"), GoogleCalendarError("private response"),
    OSError("private response"), ValueError("private response"),
])
def test_expected_errors_do_not_expose_provider_details(app, monkeypatch, exception):
    class Failed(Service):
        def connect(self, *args):
            raise exception

    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = beta.GoogleBetaDialog(None, ".", service=Failed())
    try:
        dialog.on_connect(None)
        with pytest.raises(type(exception)):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        assert any(word in dialog.status.GetLabel() for word in ("failed", "unavailable"))
        assert "private" not in dialog.status.GetLabel()
        assert not hasattr(dialog, "connect_button")
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_keyboard_navigation_scrolls_focused_controls_into_view(app):
    dialog = beta.GoogleBetaDialog(None, ".", service=Service())
    try:
        dialog.SetSize(dialog.FromDIP((600, 450)))
        dialog.auth = object()
        dialog.calendars = ({"id": "test", "accessRole": "writer"},)
        dialog.calendar_choice.Append("Test")
        dialog.calendar_choice.SetSelection(0)
        dialog.events = ({"id": "event", "etag": '"v"', "summary": "Test",
                          "start": {"date": "2026-03-01"}, "end": {"date": "2026-03-02"}},)
        dialog.agenda.Append("Test")
        dialog.agenda.SetSelection(0)
        dialog.on_select(None)
        dialog._auto_connect_started = True
        dialog.Show()
        wx.YieldIfNeeded()
        dialog.calendar_choice.SetFocus()
        wx.YieldIfNeeded()
        seen = set()
        for _ in range(40):
            focused = wx.Window.FindFocus()
            assert focused is not None
            seen.add(focused)
            if focused in (dialog.description, dialog.new_button, dialog.edit_button, dialog.close_button):
                position = focused.GetPosition()
                assert 0 <= position.y
                assert position.y + focused.GetSize().height <= dialog.panel.GetClientSize().height
            focused.Navigate()
            wx.YieldIfNeeded()
        assert {dialog.description, dialog.new_button, dialog.edit_button, dialog.close_button} <= seen
        dialog.close_button.SetFocus()
        wx.YieldIfNeeded()
        seen_reverse = set()
        for _ in range(40):
            focused = wx.Window.FindFocus()
            seen_reverse.add(focused)
            if focused in (dialog.description, dialog.new_button, dialog.edit_button):
                position = focused.GetPosition()
                assert 0 <= position.y
                assert position.y + focused.GetSize().height <= dialog.panel.GetClientSize().height
            focused.Navigate(wx.NavigationKeyEvent.IsBackward)
            wx.YieldIfNeeded()
        assert {dialog.description, dialog.new_button, dialog.edit_button} <= seen_reverse
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_write_confirmation_has_complete_summary_and_safe_enter_default(app, monkeypatch):
    description = "Join https://meet.example.invalid/test\n" + "Additional details\n" * 100
    dialog = beta.GoogleWriteConfirmation(None, description, "edit")
    try:
        assert dialog.GetDefaultItem().GetId() == wx.ID_NO
        dialog.Show()
        wx.YieldIfNeeded()
        assert dialog.summary.GetValue().replace("\r\n", "\n") == description
        assert dialog.FindWindow(wx.ID_YES) is not None
        dialog.summary.SetFocus()
        wx.YieldIfNeeded()
        results = []
        monkeypatch.setattr(dialog, "EndModal", results.append)
        enter = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        enter.SetKeyCode(wx.WXK_RETURN)
        dialog.GetEventHandler().ProcessEvent(enter)
        assert results == [wx.ID_NO]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


@pytest.mark.parametrize(("focused_id", "expected"), [
    (wx.ID_YES, wx.ID_YES), (wx.ID_NO, wx.ID_NO),
])
def test_write_confirmation_enter_activates_focused_button(app, monkeypatch, focused_id, expected):
    dialog = beta.GoogleWriteConfirmation(None, "Review change", "edit")
    try:
        results = []
        monkeypatch.setattr(dialog, "EndModal", results.append)
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(
            lambda: dialog.FindWindow(focused_id)))
        event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        event.SetKeyCode(wx.WXK_RETURN)
        dialog._on_key(event)
        assert results == [expected]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


@pytest.mark.parametrize("answer", [wx.ID_YES, wx.ID_NO])
def test_write_confirmation_buttons_end_modal(app, monkeypatch, answer):
    dialog = beta.GoogleWriteConfirmation(None, "Review change", "edit")
    try:
        results = []
        monkeypatch.setattr(dialog, "EndModal", results.append)
        button = dialog.FindWindow(answer)
        event = wx.CommandEvent(wx.wxEVT_BUTTON, answer)
        event.SetEventObject(button)
        dialog.GetEventHandler().ProcessEvent(event)
        assert results == [answer]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_write_confirmation_uses_its_own_buttons_when_another_window_has_the_same_ids(
        app, monkeypatch):
    # wx.Window.FindWindowById searches every top-level window, so an older
    # window with its own Yes/No buttons used to receive the default and focus.
    other = wx.Frame(None, title="Other window")
    other_no = wx.Button(other, wx.ID_NO, "No")
    other_yes = wx.Button(other, wx.ID_YES, "Yes")
    dialog = beta.GoogleWriteConfirmation(None, "Review change", "edit")
    try:
        own_no, own_yes = dialog.FindWindow(wx.ID_NO), dialog.FindWindow(wx.ID_YES)
        assert own_no.GetTopLevelParent() is dialog and own_yes.GetTopLevelParent() is dialog
        assert dialog.GetDefaultItem() is own_no
        dialog._set_no_default()
        assert dialog.GetDefaultItem() is own_no and other.GetDefaultItem() is not other_no
        results = []
        monkeypatch.setattr(dialog, "EndModal", results.append)
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: own_yes))
        event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        event.SetKeyCode(wx.WXK_RETURN)
        dialog._on_key(event)
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: other_yes))
        dialog._on_key(event)
        assert results == [wx.ID_YES, wx.ID_NO]
    finally:
        dialog.Destroy()
        other.Destroy()
        app.ProcessPendingEvents()
