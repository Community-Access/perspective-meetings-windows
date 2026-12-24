import sys
from concurrent.futures import Future
from datetime import datetime
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
wx = pytest.importorskip("wx")
pytest.importorskip("caldav")

from perspective_meetings import context_help
from perspective_meetings.icloud_ui import ICloudDialog
from perspective_meetings.timezone_picker import filter_timezones


def test_timezone_filter_prioritizes_us_and_filters_typed_text():
    zones = [
        "UTC", "America/Denver", "America/Chicago", "America/Los_Angeles",
        "America/New_York", "America/Phoenix", "Europe/London",
    ]
    untyped = filter_timezones("", zones)
    assert list(untyped[:4]) == [
        "America/New_York", "America/Chicago", "America/Denver",
        "America/Los_Angeles",
    ]
    assert filter_timezones("den", zones) == ("America/Denver",)
    assert filter_timezones("america", zones) == (
        "America/New_York", "America/Chicago", "America/Denver",
        "America/Los_Angeles", "America/Phoenix",
    )


def test_typed_recipients_are_validated_and_merge_with_contacts():
    class Text:
        def __init__(self, value=""):
            self.value = value

        def GetValue(self):
            return self.value

        def SetValue(self, value):
            self.value = value

        def Clear(self):
            self.value = ""

        def SetFocus(self):
            pass

    displayed = []
    dialog = SimpleNamespace(
        participants=[("Alex", "alex@example.test")],
        recipient_email=Text(" Sam@example.test "),
        status=Text(), participants_list=SimpleNamespace(Set=displayed.append),
        _enable=lambda: None,
    )
    dialog._add_recipients = lambda recipients: ICloudDialog._add_recipients(dialog, recipients)
    ICloudDialog.on_add_recipient(dialog, None)
    assert dialog.participants == [
        ("Alex", "alex@example.test"), ("Sam@example.test", "Sam@example.test")]
    assert dialog.recipient_email.value == ""
    assert "No invitations" in dialog.status.value
    assert dialog._add_recipients([("Sam", "sam@example.test")])
    assert len(dialog.participants) == 2
    dialog.recipient_email.value = "not-an-address"
    ICloudDialog.on_add_recipient(dialog, None)
    assert len(dialog.participants) == 2
    assert "valid email" in dialog.status.value
    assert dialog.recipient_email.value == "not-an-address"
    assert displayed[-1] == [
        "Alex <alex@example.test>", "Sam@example.test <Sam@example.test>"]


def test_icloud_dialog_starts_disconnected_and_explains_credentials():
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        assert dialog.connect_button.IsEnabled()
        assert not dialog.refresh_button.IsEnabled()
        assert dialog.add_button.IsEnabled()
        assert not dialog.save_button.IsEnabled()
        assert not dialog.delete_button.IsEnabled()
        assert dialog.inputs["password"].HasFlag(wx.TE_PASSWORD)
        assert "app-specific" in context_help.context_help_for(
            dialog, dialog.inputs["password"]
        )
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


@pytest.mark.parametrize("verified", [False, True])
def test_only_verified_icloud_session_is_retained_when_enabled(monkeypatch, verified):
    app = wx.GetApp() or wx.App(False)
    closed = []
    owner = SimpleNamespace(
        preferences=SimpleNamespace(icloud_draft_after_meeting=True),
        icloud_calendar_session=None,
        close_icloud_session=lambda: None,
    )
    dialog = ICloudDialog(None, session_owner=owner)
    dialog.client = SimpleNamespace(close=lambda: closed.append(True))
    dialog._connection_verified = verified
    monkeypatch.setattr(dialog, "EndModal", lambda _result: None)
    try:
        dialog.on_close(None)
        if verified:
            assert owner.icloud_calendar_session is not None
            assert not closed
            owner.icloud_calendar_session.close()
        else:
            assert owner.icloud_calendar_session is None
        assert closed == [True]
    finally:
        dialog.Destroy()
        del app


def test_prefilled_draft_reuses_verified_session(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from perspective_meetings import icloud_account, icloud_ui
    from perspective_meetings.settings import Preferences

    app = wx.GetApp() or wx.App(False)
    owner = wx.Frame(None)
    owner.preferences = Preferences(icloud_draft_after_meeting=True)
    closed = []
    client = SimpleNamespace(close=lambda: closed.append(True))
    owner.icloud_calendar_session = icloud_ui.ICloudCalendarSession(
        client, None, [], ThreadPoolExecutor(max_workers=1)
    )

    def close_session():
        if owner.icloud_calendar_session:
            owner.icloud_calendar_session.close()
            owner.icloud_calendar_session = None

    owner.close_icloud_session = close_session
    monkeypatch.setattr(icloud_account, "account_for_window", lambda _parent: None)
    seen = []

    def show(dialog):
        seen.append((dialog.client, dialog._connection_verified,
                     dialog.inputs["title"].GetValue(), dialog.inputs["meeting_url"].GetValue()))
        monkeypatch.setattr(dialog, "EndModal", lambda _result: None)
        dialog.on_close(None)
        return wx.ID_CANCEL

    monkeypatch.setattr(ICloudDialog, "ShowModal", show)
    try:
        icloud_ui.open_icloud(owner, meeting={"name": "Meeting", "url": "https://example.org"})
        assert seen == [(client, True, "Meeting", "https://example.org")]
        assert owner.icloud_calendar_session is not None
        assert not closed
    finally:
        close_session()
        owner.Destroy()
        del app
    assert closed == [True]


def test_create_action_stays_outside_scroll_area_and_requires_calendar(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        assert dialog.add_button.GetParent() == dialog
        assert dialog.save_button.GetParent() == dialog
        assert dialog.close_button.GetParent() == dialog
        focused = []
        dialog.calendars = [object()]
        dialog._enable()
        monkeypatch.setattr(dialog.calendar_choice, "SetFocus", lambda: focused.append("calendar"))
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: wx.OK)
        dialog.on_add(None)
        assert "Select an iCloud calendar" in dialog.status.GetValue()
        assert focused == ["calendar"]
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_timezone_dropdown_supports_selection_and_loaded_event_values():
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        zone = dialog.inputs["zone"]
        assert isinstance(zone, wx.ComboBox)
        assert zone.GetValue() == "UTC"
        assert "America/Denver" in zone.GetItems()
        assert zone.GetItems()[0] == "America/New_York"
        zone.SetValue("Den")
        event = wx.CommandEvent(wx.wxEVT_TEXT, zone.GetId())
        event.SetEventObject(zone)
        zone.GetEventHandler().ProcessEvent(event)
        assert zone.GetValue() == "Den"
        assert "America/Denver" in zone.GetItems()
        assert all("den" in item.casefold() for item in zone.GetItems())
        zone.SetStringSelection("America/Denver")
        assert zone.GetValue() == "America/Denver"
        zone.SetValue("Europe/London")
        assert zone.GetValue() == "Europe/London"
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_loaded_details_can_be_edited_and_confirmed_without_replacing_schedule(monkeypatch):
    from perspective_meetings import icloud_calendar

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        details = {"title": "Meeting", "start": "2027-01-04 09:00",
                   "end": "2027-01-04 10:00", "zone": "UTC", "repeat": "None",
                   "interval": "1", "count": "1", "version": '"v1"',
                   "location": "Room 1", "description": "Notes",
                   "meeting_url": "https://example.test/old"}
        dialog._loaded(object(), details)
        assert dialog.inputs["description"].GetValue() == "Notes"
        dialog.inputs["location"].SetValue("Room 2")
        dialog.inputs["description"].SetValue("Updated notes")
        dialog.inputs["meeting_url"].SetValue("https://example.test/new")
        messages, updates = [], []
        monkeypatch.setattr(wx, "MessageBox",
                            lambda text, *_args, **_kw: messages.append(text) or wx.YES)
        monkeypatch.setattr(dialog, "_start", lambda function, _callback: function())
        monkeypatch.setattr(icloud_calendar, "update_event",
                            lambda *args, **kwargs: updates.append((args, kwargs)))
        dialog.on_save(None)
        assert "Room 2" in messages[0] and "Updated notes" in messages[0]
        assert updates[0][1] == {
            "fields": {"location": "Room 2", "description": "Updated notes",
                       "meeting_url": "https://example.test/new"},
            "schedule_changed": False, "title_changed": False, "recurrence_changed": False}
        dialog.inputs["meeting_url"].SetValue("invalid")
        dialog.on_save(None)
        assert len(updates) == 1
        assert "valid meeting link" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_all_day_edit_uses_inclusive_dates_and_preserves_unchanged_recurrence(monkeypatch):
    from perspective_meetings import icloud_calendar

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kw: pytest.fail("unexpected modal"))
        details = {"title": "Holiday", "start": "2027-03-13", "end": "2027-03-15",
                   "zone": "", "repeat": "Weekly", "interval": "1", "count": "3",
                   "all_day": True, "version": '"v1"', "location": "", "description": "",
                   "meeting_url": ""}
        dialog._loaded(object(), details)
        dialog._enable()
        assert dialog.all_day.GetValue()
        assert not dialog.all_day.IsEnabled()
        assert not dialog.inputs["start_time"].IsEnabled()
        assert not dialog.inputs["end_time"].IsEnabled()
        assert not dialog.inputs["zone"].IsEnabled()
        assert not dialog.duration.IsEnabled()
        assert dialog._event_times() == ("2027-03-13", "2027-03-15")
        assert dialog.inputs["end_date"].GetValue() == dialog.date_format.format(datetime(2027, 3, 14))
        calls = []
        monkeypatch.setattr(dialog, "_confirm", lambda *_args, **_kw: True)
        monkeypatch.setattr(dialog, "_start", lambda function, _callback: function())
        monkeypatch.setattr(icloud_calendar, "update_event",
                            lambda *args, **kwargs: calls.append((args, kwargs)))
        dialog.on_save(None)
        assert calls[0][1]["schedule_changed"] is False
        dialog.inputs["end_date"].SetValue(dialog.date_format.format(datetime(2027, 3, 15)))
        dialog.on_save(None)
        item = pytest.importorskip("icalendar").Calendar.from_ical(calls[1][0][2]).walk("VEVENT")[0]
        assert item.decoded("dtend").isoformat() == "2027-03-16"
        assert calls[1][1]["schedule_changed"] is True
        assert calls[1][1]["recurrence_changed"] is False
        assert calls[1][1]["title_changed"] is False
        dialog.inputs["end_date"].SetValue(dialog.date_format.format(datetime(2027, 3, 12)))
        dialog.on_save(None)
        assert len(calls) == 2
        assert "last day" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_all_day_create_and_confirmation_include_last_day(monkeypatch):
    from perspective_meetings import icloud_calendar

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        dialog.calendar = object()
        dialog.inputs["title"].SetValue("Holiday")
        dialog.all_day.SetValue(True)
        dialog.on_all_day(None)
        day = dialog.date_format.format(datetime(2027, 3, 13))
        dialog.inputs["start_date"].SetValue(day)
        dialog.inputs["end_date"].SetValue(day)
        assert dialog._event_times() == ("2027-03-13", "2027-03-14")
        messages, calls = [], []
        monkeypatch.setattr(wx, "MessageBox",
                            lambda text, *_args, **_kw: messages.append(text) or wx.NO)
        assert not dialog._confirm("Save changes to")
        assert "All day (end date is inclusive)" in messages[0]
        monkeypatch.setattr(dialog, "_confirm", lambda *_args, **_kw: True)
        monkeypatch.setattr(dialog, "_start", lambda function, _callback: function())
        monkeypatch.setattr(icloud_calendar, "create_meeting_event",
                            lambda *args, **kwargs: calls.append((args, kwargs)))
        dialog.on_add(None)
        assert calls[0][0][2][1:3] == ("2027-03-13", "2027-03-14")
        assert calls[0][1]["all_day"] is True
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_all_day_conflict_with_changed_type_cannot_overwrite_server(monkeypatch):
    from perspective_meetings import icloud_calendar

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        common = {"title": "Holiday", "repeat": "None", "interval": "1", "count": "1",
                  "location": "", "description": "", "meeting_url": ""}
        dialog._loaded(object(), {**common, "start": "2027-03-13", "end": "2027-03-14",
                                  "zone": "", "all_day": True, "version": '"v1"'})
        current = {**common, "start": "2027-03-13 09:00", "end": "2027-03-13 10:00",
                   "zone": "UTC", "all_day": False, "version": '"v2"'}
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kw: wx.YES)
        monkeypatch.setattr(dialog, "_start", lambda *_args: pytest.fail("unexpected save"))
        dialog._show_conflict(icloud_calendar.ICloudConflict("Changed", current))
        dialog.on_save(None)
        assert "Reload" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_native_choices_and_monthly_recurrence_are_editable_and_confirmed(monkeypatch):
    from perspective_meetings import icloud_calendar

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        details = {"title": "Meeting", "start": "2027-01-31 09:00",
                   "end": "2027-01-31 10:00", "zone": "UTC", "repeat": "Monthly",
                   "interval": "1", "count": "3", "version": '"v1"',
                   "location": "", "description": "", "meeting_url": "",
                   "availability": "OPAQUE", "privacy": "X-CUSTOM",
                   "event_status": "", "priority": "0"}
        dialog._loaded(object(), details)
        dialog._enable()
        assert dialog.repeat.GetStringSelection() == "Monthly"
        assert dialog.event_choices["privacy"].GetStringSelection().startswith("Other")
        assert not dialog.event_choices["privacy"].IsEnabled()
        dialog.event_choices["availability"].SetStringSelection("Free")
        dialog.event_choices["event_status"].SetStringSelection("Tentative")
        dialog.event_choices["priority"].SetStringSelection("1 (highest)")
        dialog.event_choices["reminder"].SetStringSelection("15 minutes before")
        dialog.inputs["categories"].SetValue("Work\nFriends and family")
        confirmations, calls = [], []
        monkeypatch.setattr(wx, "MessageBox",
                            lambda text, *_args, **_kw: confirmations.append(text) or wx.YES)
        monkeypatch.setattr(dialog, "_start", lambda function, _callback: function())
        monkeypatch.setattr(icloud_calendar, "update_event",
                            lambda *args, **kwargs: calls.append((args, kwargs)))
        dialog.on_save(None)
        assert ("Free" in confirmations[0] and "Tentative" in confirmations[0]
                and "15 minutes before" in confirmations[0] and "Friends and family" in confirmations[0])
        assert "X-CUSTOM" not in confirmations[0]
        assert calls[0][1]["fields"] == {"availability": "TRANSPARENT",
                                          "event_status": "TENTATIVE", "priority": "1",
                                          "reminder": "15", "categories": "Work\nFriends and family"}
        assert calls[0][1]["recurrence_changed"] is False
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_custom_recurrence_locks_schedule_but_allows_metadata_save(monkeypatch):
    from perspective_meetings import icloud_calendar

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        details = {"title": "Meeting", "start": "2027-01-04 09:00",
                   "end": "2027-01-04 10:00", "zone": "UTC",
                   "repeat": "Custom (preserved)", "interval": "1", "count": "1",
                   "recurrence_locked": True, "version": '"v1"',
                   "location": "Old", "description": "", "meeting_url": ""}
        dialog._loaded(object(), details)
        dialog._enable()
        assert not dialog.repeat.IsEnabled()
        assert not dialog.inputs["start_date"].IsEnabled()
        assert not dialog.inputs["end_time"].IsEnabled()
        assert dialog.inputs["location"].IsEnabled()
        dialog.inputs["location"].SetValue("New")
        confirmations, calls = [], []
        monkeypatch.setattr(wx, "MessageBox",
                            lambda text, *_args, **_kw: confirmations.append(text) or wx.YES)
        monkeypatch.setattr(dialog, "_start", lambda function, _callback: function())
        monkeypatch.setattr(icloud_calendar, "update_event",
                            lambda *args, **kwargs: calls.append((args, kwargs)))
        dialog.on_save(None)
        assert "Custom (preserved)" in confirmations[0]
        assert calls[0][1]["fields"] == {"location": "New"}
        assert calls[0][1]["schedule_changed"] is False
        assert calls[0][1]["recurrence_changed"] is False
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_unsupported_choice_is_not_silently_dropped_from_new_event(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        dialog.calendar = object()
        dialog.event_choices["privacy"].SetStringSelection(
            "Other (preserved; edit in Apple Calendar)")
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kw: pytest.fail("unexpected modal"))
        monkeypatch.setattr(dialog, "_start", lambda *_args: pytest.fail("unexpected create"))
        dialog.on_add(None)
        assert "unsupported option" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_event_times_are_separate_and_required_before_creation(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        controls = [dialog.inputs[key] for key in
                    ("title", "start_date", "start_time", "end_date", "end_time")]
        children = list(dialog.panel.GetChildren())
        assert [children.index(control) for control in controls] == sorted(
            children.index(control) for control in controls)
        assert children.index(dialog.inputs["end_time"]) < children.index(dialog.browse_pane)
        dialog.calendar = object()
        dialog.inputs["title"].SetValue("Meeting")
        monkeypatch.setattr(dialog.status, "SetFocus", lambda: None)
        dialog.on_add(None)
        assert "start date" in dialog.status.GetValue()
        dialog.inputs["start_date"].SetValue(dialog.date_format.format(datetime(2027, 1, 4)))
        dialog.on_add(None)
        assert "start time" in dialog.status.GetValue()
        dialog.inputs["start_time"].SetValue("09:00")
        dialog.inputs["end_date"].Clear()
        dialog.on_add(None)
        assert "end date" in dialog.status.GetValue()
        dialog.inputs["end_date"].SetValue(dialog.date_format.format(datetime(2027, 1, 4)))
        dialog.on_add(None)
        assert "end time" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_event_times_reject_reversed_dates_and_same_day_times_but_allow_overnight():
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        for key, value in (("start_date", "2027-01-04"), ("start_time", "22:00"),
                           ("end_date", "2027-01-03"), ("end_time", "23:00")):
            dialog.inputs[key].SetValue(value)
        with pytest.raises(ValueError, match="end date"):
            dialog._event_times()
        dialog.inputs["end_date"].SetValue("2027-01-04")
        dialog.inputs["end_time"].SetValue("22:00")
        with pytest.raises(ValueError, match="end time"):
            dialog._event_times()
        dialog.inputs["end_time"].SetValue("01:00")
        with pytest.raises(ValueError, match="end time"):
            dialog._event_times()
        dialog.inputs["end_date"].SetValue("2027-01-05")
        assert dialog._event_times() == ("2027-01-04 22:00", "2027-01-05 01:00")
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


@pytest.mark.parametrize(("selection", "expected"), [
    (0, "Create this event on iCloud?"),
    (1, "Create this event series on iCloud?"),
])
def test_creation_confirmation_distinguishes_single_event_and_series(monkeypatch, selection, expected):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        dialog.repeat.SetSelection(selection)
        dialog.inputs["count"].SetValue("3")
        messages = []
        monkeypatch.setattr(wx, "MessageBox", lambda text, *_args: messages.append(text) or wx.YES)
        assert dialog._confirm("Create", new_event=True)
        assert expected in messages[0]
        if selection == 0:
            assert "every" not in messages[0]
            assert "occurrences" not in messages[0]
        else:
            assert "every 1 day, for 3 occurrences" in messages[0]
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_invitation_confirmation_never_uses_saved_skip(monkeypatch):
    from perspective_meetings import confirmations

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        dialog.invite_check.SetValue(True)
        monkeypatch.setattr(confirmations, "confirm",
                            lambda *_args: pytest.fail("Invitation confirmation was skipped"))
        messages = []
        monkeypatch.setattr(wx, "MessageBox", lambda text, *_args: messages.append(text) or wx.NO)
        assert not dialog._confirm("Create", new_event=True)
        assert "iCloud may send invitations" in messages[0]
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_quick_create_and_recurrence_tab_order(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        children = list(dialog.panel.GetChildren())
        assert children.index(dialog.calendar_pane) < children.index(dialog.inputs["title"])
        assert not dialog.calendar_pane.IsExpanded()
        assert not dialog.recipients_pane.IsExpanded()
        assert not dialog.browse_pane.IsExpanded()
        assert not dialog.inputs["interval"].IsEnabled()
        assert not dialog.inputs["count"].IsEnabled()
        dialog.repeat.SetSelection(1)
        dialog.on_repeat(None)
        assert dialog.inputs["interval"].IsEnabled()
        assert dialog.inputs["count"].GetValue() == "2"
        dialog.repeat.SetSelection(0)
        dialog.on_repeat(None)
        assert not dialog.inputs["count"].IsEnabled()
        assert dialog.GetAcceleratorTable().IsOk()

        calls = []
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: calls.append(args[0]))
        monkeypatch.setattr(dialog.status, "SetFocus", lambda: None)
        event = wx.CommandEvent(wx.wxEVT_MENU, dialog.create_event_id)
        dialog.GetEventHandler().ProcessEvent(event)
        assert calls == ["Select an iCloud calendar before creating an event."]
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


@pytest.mark.parametrize("pane_name,field_name", [
    ("calendar_pane", "calendar_choice"),
    ("recipients_pane", "recipient_email"),
    ("browse_pane", "event_list"),
])
def test_escape_collapses_focused_accordion_and_returns_focus(monkeypatch, pane_name, field_name):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        pane = getattr(dialog, pane_name)
        pane.Expand()
        focus = getattr(dialog, field_name)
        if field_name == "recipient_email":
            focus.SetValue("draft@example.test")
        monkeypatch.setattr(wx.Window, "FindFocus", lambda: focus)
        calls = []
        header = next(child for child in pane.GetChildren()
                      if child != pane.GetPane() and child.AcceptsFocusFromKeyboard())
        monkeypatch.setattr(header, "SetFocusFromKbd", lambda: calls.append("focus"))
        event = SimpleNamespace(GetKeyCode=lambda: wx.WXK_ESCAPE,
                                Skip=lambda: calls.append("skip"))
        dialog.on_accordion_key(event)
        assert not pane.IsExpanded()
        assert calls == ["focus"]
        if field_name == "recipient_email":
            assert focus.GetValue() == "draft@example.test"
        dialog.on_accordion_key(event)
        assert calls == ["focus", "skip"]
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_start_date_autofills_end_date_without_overwriting_custom_end():
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        dialog.inputs["start_date"].SetValue("2027-01-04")
        assert dialog.inputs["end_date"].GetValue() == "2027-01-04"
        dialog.inputs["start_date"].SetValue("2027-01-05")
        assert dialog.inputs["end_date"].GetValue() == "2027-01-05"
        dialog.inputs["end_date"].SetValue("2027-01-07")
        dialog.inputs["start_date"].SetValue("2027-01-06")
        assert dialog.inputs["end_date"].GetValue() == "2027-01-07"
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_duration_updates_end_across_midnight_and_after_manual_edit():
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        dialog.inputs["start_date"].SetValue("2027-01-04")
        dialog.inputs["start_time"].SetValue("23:45")
        dialog.duration.SetSelection(2)
        dialog.on_duration(None)
        assert dialog.inputs["end_date"].GetValue() == dialog.date_format.format(datetime(2027, 1, 5))
        assert dialog.inputs["end_time"].GetValue() == "00:15"
        dialog.inputs["end_time"].SetValue("01:00")
        dialog.inputs["start_time"].SetValue("23:00")
        assert dialog.inputs["end_time"].GetValue() == "23:30"
        dialog.duration.SetSelection(0)
        dialog.inputs["end_time"].SetValue("23:50")
        dialog.inputs["start_time"].SetValue("23:10")
        assert dialog.inputs["end_time"].GetValue() == "23:50"
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_default_calendar_is_selected_and_missing_default_needs_choice():
    app = wx.GetApp() or wx.App(False)
    url = "https://caldav.icloud.com/preferred/"
    dialog = ICloudDialog(None, account={"email": "a@example.test", "password": "saved",
                                       "default_calendar": url})
    try:
        first = SimpleNamespace(name="First", url="https://caldav.icloud.com/first/")
        preferred = SimpleNamespace(name="Preferred", url=url)
        dialog._connected((object(), object(), [first, preferred]))
        assert dialog.calendar is preferred
        assert not dialog.calendar_pane.IsExpanded()
        assert "Preferred" in dialog.calendar_pane.GetLabel()
        dialog._connected((object(), object(), [first]))
        assert dialog.calendar is None
        assert not dialog.calendar_pane.IsExpanded()
        assert dialog._focus_after == dialog.inputs["title"]
        assert "unavailable" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_multiple_calendars_start_collapsed_without_selecting_one():
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        calendars = [SimpleNamespace(name="First"), SimpleNamespace(name="Second")]
        dialog._connected((object(), object(), calendars))
        assert dialog.calendar is None
        assert not dialog.calendar_pane.IsExpanded()
        assert dialog._focus_after == dialog.inputs["title"]
        assert "choose or refresh" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_calendar_discovery_only_runs_on_explicit_refresh(monkeypatch):
    from perspective_meetings import icloud_account, icloud_calendar

    app = wx.GetApp() or wx.App(False)
    parent = wx.Frame(None)
    url = "https://caldav.icloud.com/calendar/"
    account = {"email": "person@example.test", "password": "app-password",
               "default_calendar": url}
    calls = []
    initial = SimpleNamespace(name="Saved", url=url)
    found = SimpleNamespace(name="Work", url=url)
    principal = SimpleNamespace(calendars=lambda: calls.append("list") or [found])
    client = SimpleNamespace(calendar=lambda **_kwargs: initial,
                             principal=lambda: calls.append("principal") or principal)
    monkeypatch.setattr(icloud_account, "account_for_window", lambda _parent: account)
    monkeypatch.setattr(icloud_calendar, "create_client", lambda *_args: client)
    dialog = ICloudDialog(parent, account=account)
    try:
        dialog.start_saved_connection()
        assert calls == []
        assert dialog.calendar is initial
        monkeypatch.setattr(dialog, "_remember_calendars", lambda: calls.append("remember"))
        monkeypatch.setattr(dialog, "_start", lambda work, callback, **_kwargs: callback(work()))
        dialog.on_refresh_calendars(None)
        assert calls == ["principal", "list", "remember"]
        assert dialog.calendar is found
        assert dialog.calendar_pane.IsExpanded()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        parent.Destroy()
        del app


def test_changed_saved_account_does_not_use_old_calendar(monkeypatch):
    from perspective_meetings import icloud_account, icloud_calendar

    app = wx.GetApp() or wx.App(False)
    parent = wx.Frame(None)
    account = {"email": "first@example.test", "password": "password",
               "default_calendar": "https://caldav.icloud.com/first/"}
    monkeypatch.setattr(icloud_account, "account_for_window", lambda _parent: {
        "email": "second@example.test", "password": "password"})
    monkeypatch.setattr(icloud_calendar, "create_client", lambda *_args: pytest.fail("wrong account"))
    dialog = ICloudDialog(parent, account=account)
    try:
        dialog.start_saved_connection()
        assert "account changed" in dialog.status.GetValue()
        assert dialog.client is None
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        parent.Destroy()
        del app


def test_invalid_event_order_blocks_create_and_save(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        dialog.calendar = object()
        dialog.loaded_event = object()
        for key, value in (("start_date", "2027-01-04"), ("start_time", "10:00"),
                           ("end_date", "2027-01-04"), ("end_time", "09:00")):
            dialog.inputs[key].SetValue(value)
        monkeypatch.setattr(dialog.status, "SetFocus", lambda: None)
        monkeypatch.setattr(dialog, "_confirm", lambda *_args, **_kwargs: pytest.fail("confirmed"))
        monkeypatch.setattr(dialog, "_start", lambda *_args: pytest.fail("saved"))
        dialog.on_add(None)
        assert "end time" in dialog.status.GetValue()
        dialog.on_save(None)
        assert "end time" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_saved_account_connects_and_can_retry_without_showing_credentials(monkeypatch):
    from perspective_meetings import icloud_account, icloud_calendar

    app = wx.GetApp() or wx.App(False)
    parent = wx.Frame(None)
    url = "https://caldav.icloud.com/calendar/"
    account = {"email": "person@example.test", "password": "app-password",
               "default_calendar": url, "calendars": [[url, "Work"]],
               "default_timezone": "America/Denver"}
    monkeypatch.setattr(icloud_account, "account_for_window", lambda _parent: account)
    dialog = ICloudDialog(parent, meeting={"name": "Planning", "url": "https://example.test"},
                          account=account)
    try:
        assert not dialog.inputs["email"].IsShown()
        assert not dialog.inputs["password"].IsShown()
        assert not dialog.connect_button.IsShown()
        assert dialog.inputs["password"].GetValue() == ""
        assert dialog.inputs["title"].GetValue() == "Planning"
        assert dialog.inputs["zone"].GetValue() == "America/Denver"

        focus = [None]
        monkeypatch.setattr(wx.Window, "FindFocus", lambda: focus[0])
        monkeypatch.setattr(dialog.status, "SetFocus", lambda: focus.__setitem__(0, dialog.status))
        monkeypatch.setattr(dialog.calendar_choice, "SetFocus",
                            lambda: focus.__setitem__(0, dialog.calendar_choice))
        monkeypatch.setattr(dialog.inputs["title"], "SetFocus",
                            lambda: focus.__setitem__(0, dialog.inputs["title"]))
        requests = []
        calendar = SimpleNamespace(name="Work", url=url)
        client = SimpleNamespace(calendar=lambda **kwargs: calendar)
        def create(email, password):
            requests.append((email, password))
            if len(requests) == 1:
                raise icloud_calendar.ICloudError("Client unavailable")
            return client
        monkeypatch.setattr(icloud_calendar, "create_client", create)
        monkeypatch.setattr(icloud_calendar, "connect", lambda *_args: pytest.fail("network discovery"))
        dialog.start_saved_connection()
        assert requests == [(account["email"], account["password"])]
        assert dialog.connect_button.IsShown()
        assert "Client unavailable" in dialog.status.GetValue()
        assert focus[0] == dialog.status

        dialog.on_connect(None)
        assert len(requests) == 2
        assert not dialog.connect_button.IsShown()
        assert dialog.calendar_choice.IsEnabled()
        assert dialog.calendar is calendar
        assert focus[0] == dialog.inputs["title"]
    finally:
        dialog.timer.Stop()
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        parent.Destroy()
        del app


def test_open_icloud_starts_only_saved_accounts_automatically(monkeypatch):
    from perspective_meetings import icloud_account, icloud_ui

    calls = []

    class Dialog:
        def __init__(self, _parent, meeting=None, account=None, calendar_url=None,
                     session_owner=None):
            self.saved_account = bool(account and account["password"])

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def start_saved_connection(self):
            calls.append("connect")

        def ShowModal(self):
            calls.append("show")

    account = {"email": "person@example.test", "password": "app-password"}
    monkeypatch.setattr(icloud_account, "account_for_window", lambda _parent: account)
    monkeypatch.setattr(icloud_ui, "ICloudDialog", Dialog)
    monkeypatch.setattr(wx, "CallAfter", lambda callback: calls.append(callback))
    icloud_ui.open_icloud(None)
    assert callable(calls[0])
    assert calls[1] == "show"
    calls[0]()
    assert calls[-1] == "connect"
    calls.clear()
    account["password"] = ""
    icloud_ui.open_icloud(None)
    assert calls == ["show"]


def test_calendar_change_clears_event_without_starting_refresh(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        refreshed = []
        monkeypatch.setattr(dialog, "on_refresh", lambda _event: refreshed.append(dialog.calendar))
        dialog.calendars = [object(), object()]
        dialog.calendar_choice.Set(["First", "Second"])
        dialog.calendar_choice.SetSelection(0)
        dialog.on_calendar(None)
        dialog.loaded_event = object()
        dialog.loaded_version = '"version"'
        dialog.loaded_details = {"title": "Original"}
        dialog.calendar_choice.SetSelection(1)
        dialog.on_calendar(None)
        assert dialog.calendar is dialog.calendars[1]
        assert dialog.loaded_event is None
        assert not dialog.delete_button.IsEnabled()
        assert not refreshed
        assert "Refresh events" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


@pytest.mark.parametrize("listed", [True, False])
def test_created_calendar_is_selected_by_url_without_losing_draft(listed):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        existing = SimpleNamespace(name="Same name", url="https://example.test/old/")
        created = SimpleNamespace(name="Same name", url="https://example.test/new/")
        listed_created = SimpleNamespace(name="Same name", url="https://example.test/new")
        calendars = [existing, listed_created] if listed else [existing]
        dialog.inputs["title"].SetValue("Draft")
        dialog._created_calendar((created, calendars))
        assert dialog.calendar_choice.GetSelection() == 1
        assert dialog.calendar is (listed_created if listed else created)
        assert dialog.inputs["title"].GetValue() == "Draft"
        assert "created and selected" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_calendar_creation_cancellation_does_not_create(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        class CancelDialog:
            def __init__(self, *_args, **_kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                pass

            def ShowModal(self):
                return wx.ID_CANCEL

            def GetChildren(self):
                return []

            def FindWindow(self, _id):
                return None

            def Bind(self, *_args, **_kwargs):
                pass

        calls = []
        monkeypatch.setattr(wx, "TextEntryDialog", CancelDialog)
        monkeypatch.setattr(dialog, "_start", lambda *_args: calls.append("started"))
        dialog.on_create_calendar(None)
        assert calls == []
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_calendar_creation_refreshes_and_selects_created_calendar(monkeypatch):
    from perspective_meetings import icloud_calendar

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        class NameDialog:
            def __init__(self, *_args, **_kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                pass

            def ShowModal(self):
                return wx.ID_OK

            def GetChildren(self):
                return []

            def FindWindow(self, _id):
                return None

            def Bind(self, *_args, **_kwargs):
                pass

            def GetValue(self):
                return "New calendar"

        created = SimpleNamespace(name="New calendar", url="https://caldav.icloud.com/new/")
        dialog.principal = SimpleNamespace(calendars=lambda: [created])
        monkeypatch.setattr(wx, "TextEntryDialog", NameDialog)
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: wx.YES)
        monkeypatch.setattr(icloud_calendar, "create_calendar",
                            lambda _principal, name: created if name == "New calendar" else None)
        monkeypatch.setattr(dialog, "_start", lambda operation, callback: callback(operation()))
        dialog.on_create_calendar(None)
        assert dialog.calendar is created
        assert dialog.calendar_choice.GetStringSelection() == "New calendar"
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_uncertain_operation_requires_event_to_be_reloaded():
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        dialog.loaded_event = object()
        dialog.loaded_version = '"version"'
        dialog.loaded_details = {"title": "Original"}
        dialog.future = Future()
        dialog.future.set_exception(OSError("connection lost"))
        dialog._finish(None)
        assert dialog.loaded_event is None
        assert not dialog.save_button.IsEnabled()
        assert "outcome is uncertain" in dialog.status.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_async_operation_preserves_navigable_focus_and_focuses_results(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        dialog.calendar = object()
        focus = [dialog.refresh_button]
        monkeypatch.setattr(wx.Window, "FindFocus", lambda: focus[0])
        monkeypatch.setattr(dialog.status, "SetFocus", lambda: focus.__setitem__(0, dialog.status))
        monkeypatch.setattr(dialog.event_list, "SetFocus",
                            lambda: focus.__setitem__(0, dialog.event_list))
        future = Future()
        monkeypatch.setattr(dialog.executor, "submit", lambda _function: future)
        dialog._start(lambda: None, dialog._refreshed)
        assert focus[0] == dialog.status
        assert dialog.status.IsEnabled()
        assert dialog.close_button.IsEnabled()
        assert not dialog.refresh_button.IsEnabled()
        future.set_result(([object()], ["Event"]))
        dialog._finish(None)
        assert focus[0] == dialog.event_list
        assert dialog.event_list.IsEnabled()
        assert "Loaded 1" in dialog.status.GetValue()
    finally:
        dialog.timer.Stop()
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_async_failure_keeps_status_focused_for_reading(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        focus = [dialog.connect_button]
        monkeypatch.setattr(wx.Window, "FindFocus", lambda: focus[0])
        monkeypatch.setattr(dialog.status, "SetFocus", lambda: focus.__setitem__(0, dialog.status))
        future = Future()
        monkeypatch.setattr(dialog.executor, "submit", lambda _function: future)
        dialog._start(lambda: None, lambda _result: None)
        future.set_exception(OSError("connection lost"))
        dialog._finish(None)
        assert focus[0] == dialog.status
        assert "outcome is uncertain" in dialog.status.GetValue()
        assert dialog.connect_button.IsEnabled()
    finally:
        dialog.timer.Stop()
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_invitations_need_two_confirmations_and_preserve_draft(monkeypatch):
    from perspective_meetings import icloud_calendar

    app = wx.GetApp() or wx.App(False)
    dialog = ICloudDialog(None)
    try:
        day = dialog.date_format.format(datetime(2027, 1, 4))
        for key, value in (("title", "Meeting"), ("start_date", day),
                           ("start_time", "09:00"), ("end_date", day), ("end_time", "10:00"),
                           ("zone", "America/Denver"),
                           ("meeting_url", "https://example.test/room")):
            dialog.inputs[key].SetValue(value)
        dialog.participants = [("Alex", "alex@example.test")]
        dialog.invite_check.SetValue(True)
        dialog.calendar = object()
        dialog.principal = object()
        started = []
        monkeypatch.setattr(dialog, "_start", lambda function, callback: started.append(function))
        answers = iter([wx.YES, wx.NO])
        monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: next(answers))
        dialog.on_add(None)
        assert not started
        assert dialog.participants == [("Alex", "alex@example.test")]
        answers = iter([wx.YES, wx.YES])
        calls = []
        monkeypatch.setattr(icloud_calendar, "create_meeting_event",
                            lambda *args, **kwargs: calls.append((args, kwargs)))
        dialog.on_add(None)
        started[0]()
        assert calls[0][0][3] == (("Alex", "alex@example.test"),)
        assert calls[0][0][4] == "https://example.test/room"
        assert calls[0][0][2][3] == "America/Denver"
        assert calls[0][1] == {"send_invitations": True, "confirmed_invitations": True,
                               "location": "", "description": ""}
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
        del app


def test_invitation_repeat_maps_only_to_plain_form_rules():
    from datetime import date

    from perspective_meetings.icloud_ui import draft_repeat_fields
    from perspective_meetings.invitation import Repeat

    start = datetime(2027, 1, 5, 10)  # Tuesday the 5th
    assert draft_repeat_fields(Repeat("daily", 1, count=365), start) == ("Daily", 1, 365)
    assert draft_repeat_fields(Repeat("daily", 2, until=date(2027, 1, 13)), start) == (
        "Daily", 2, 5)
    assert draft_repeat_fields(Repeat("weekly", 2, (1,), count=5), start) == ("Weekly", 2, 5)
    assert draft_repeat_fields(Repeat("monthly", 1, month_day=5, count=12), start) == (
        "Monthly", 1, 12)
    # Several weekdays, or values outside the form's limits, are not filled in.
    assert draft_repeat_fields(Repeat("weekly", 1, (1, 3), count=10), start) is None
    assert draft_repeat_fields(Repeat("weekly", 1, (0, 1, 2, 3, 4), count=10), start) is None
    assert draft_repeat_fields(Repeat("daily", 31, count=3), start) is None
    assert draft_repeat_fields(Repeat("daily", 1, count=367), start) is None
