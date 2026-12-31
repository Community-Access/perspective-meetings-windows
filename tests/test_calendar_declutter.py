"""Calendar declutter (fix.md Part 10): layout, details, keys, focus and announcements."""

import sys
import time
from datetime import date, datetime, timedelta

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
wx = pytest.importorskip("wx")

from perspective_meetings import calendar_ui, features, icloud_agenda  # noqa: E402
from perspective_meetings.calendar_event_editor import EventEditorDialog  # noqa: E402
from perspective_meetings.calendar_sources import AgendaItem  # noqa: E402
from perspective_meetings.calendar_store import CalendarStore  # noqa: E402

SECRETS = ("http", "www.", "pwd", "?", "998877", "4321", "Xy7secret", "123456#", "authuser")


@pytest.fixture
def app():
    return wx.GetApp() or wx.App(False)


@pytest.fixture(autouse=True)
def spoken(monkeypatch):
    """Record announcements; tests never speak aloud."""
    messages = []
    monkeypatch.setattr(calendar_ui, "announce",
                        lambda text, *_args, **_kwargs: messages.append(text))
    return messages


@pytest.fixture
def store(tmp_path):
    instance = CalendarStore(tmp_path / "meetings.sqlite3")
    yield instance
    instance.close()


def pump(app, seconds=0.05):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.Yield()
        time.sleep(0.01)
    app.Yield()


def wait_for(app, condition, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition():
        app.Yield()
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def make_panel(app, store, tmp_path):
    """An embedded calendar panel in a shown frame, like the Events view."""
    frame = wx.Frame(None, size=(1100, 900))
    panel = calendar_ui.CalendarPanel(frame, store, data_dir=tmp_path,
                                      meeting_database=tmp_path / "meetings.sqlite3")
    sizer = wx.BoxSizer(wx.VERTICAL)
    sizer.Add(panel, 1, wx.EXPAND)
    frame.SetSizer(sizer)
    frame.Show()
    frame.Raise()
    pump(app)
    return panel


@pytest.fixture
def shown_panel(app, store, tmp_path):
    panel = make_panel(app, store, tmp_path)
    yield panel
    wx.GetTopLevelParent(panel).Destroy()
    app.ProcessPendingEvents()


def detail_lines(panel):
    return [panel.details.GetItemText(row) for row in range(panel.details.GetItemCount())]


def key_down(window, key, modifiers=wx.MOD_NONE):
    event = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
    event.SetKeyCode(key)
    event.SetControlDown(bool(modifiers & wx.MOD_CONTROL))
    event.SetEventObject(window)
    window.GetEventHandler().ProcessEvent(event)


def activate(list_control, row):
    event = wx.ListEvent(wx.wxEVT_LIST_ITEM_ACTIVATED, list_control.GetId())
    event.SetIndex(row)
    event.SetEventObject(list_control)
    list_control.GetEventHandler().ProcessEvent(event)


def editor_spy(monkeypatch, fill=None):
    """Patch EventEditorDialog.ShowModal; ``fill`` may edit and save, or cancel."""
    opened = []

    def show(dialog):
        opened.append({"title": dialog.GetTitle(), "focus": wx.Window.FindFocus(),
                       "dialog": dialog})
        if fill is None:
            return wx.ID_CANCEL
        result = fill(dialog)
        if result is not None:
            return result
        dialog.on_save(None)
        return dialog.GetReturnCode()

    monkeypatch.setattr(EventEditorDialog, "ShowModal", show)
    return opened


# ---------------------------------------------------------------- layout


def _stop_name(window):
    if isinstance(window, wx.Button):
        return window.GetLabel().replace("&", "")
    previous = window.GetPrevSibling()
    while previous is not None and not previous.IsShown():
        previous = previous.GetPrevSibling()
    if isinstance(previous, wx.StaticText):
        return previous.GetLabel().replace("&", "")
    return ""


def test_tab_walk_has_at_most_twelve_named_on_screen_stops(app, shown_panel, store):
    panel = shown_panel
    store.add_event("Standup", date.today().isoformat(), "09:00", "10:00")
    panel.refresh_agenda()
    panel.agenda_date.SetFocus()
    pump(app)
    stops = []
    for _ in range(30):
        focused = wx.Window.FindFocus()
        assert focused is not None and focused.IsShownOnScreen()
        if stops and focused is stops[0]:
            break
        stops.append(focused)
        focused.Navigate()
        pump(app, 0)
    names = [_stop_name(stop) for stop in stops]
    assert all(names), names
    assert names[:7] == ["Agenda date (" + panel.date_format.label + "):", "Previous", "Next",
                         "Today", "Calendar view:", "Calendar source:", "Events:"]
    assert names[7:12] == ["New event...", "Open details", "Edit event...", "Delete event",
                           "Event actions"]
    # The read-only status (also read by F6) is the one extra, last stop.
    assert stops[-1] is panel.status
    assert len([stop for stop in stops if stop is not panel.status]) <= 12
    for gone in ("go_to_date_button", "jump_choice", "sort_choice", "sort_direction",
                 "columns_button", "refresh_button", "search_button", "recurring_button",
                 "backup_button", "restore_button", "join_button", "save_button",
                 "title_input", "google_settings_button", "outlook_sync_button"):
        assert not hasattr(panel, gone), gone
    assert not panel.source_status.IsShown()
    assert not panel.icloud_calendar_choice.IsShown()
    assert not panel.details.IsShown()


def test_disclosure_paragraph_moved_to_help(app, shown_panel):
    texts = [child.GetLabel() for child in shown_panel.GetChildren()
             if isinstance(child, wx.StaticText) and child.IsShown()]
    assert not any("backups include" in text for text in texts)


def test_source_problem_box_shows_only_on_error(app, shown_panel):
    panel = shown_panel
    panel.source_choice.SetStringSelection("iCloud")
    panel._source_states["iCloud"] = "connected"
    panel._show_source_status()
    assert not panel.source_status.IsShown()
    panel._source_states["iCloud"] = "sign-in required; choose Refresh calendars to sign in"
    panel._show_source_status()
    assert panel.source_status.IsShown() and panel.source_status_label.IsShown()
    assert "iCloud: sign-in required" in panel.source_status.GetValue()
    panel.source_choice.SetStringSelection("Local")
    panel._show_source_status()
    assert not panel.source_status.IsShown()


# ----------------------------------------------------- arrowing and keys


def test_arrowing_the_agenda_only_selects_and_hides_stale_details(app, shown_panel, store,
                                                                   monkeypatch, spoken):
    panel = shown_panel
    for hour in (9, 10, 11):
        store.add_event(f"Event {hour}", date.today().isoformat(), f"{hour:02}:00",
                        f"{hour:02}:30", meeting_link="https://example.invalid/?pwd=1")
    panel.refresh_agenda()
    monkeypatch.setattr(EventEditorDialog, "ShowModal",
                        lambda _self: pytest.fail("arrowing must not edit"))
    monkeypatch.setattr(calendar_ui.os, "startfile", lambda *_: pytest.fail("no join"))
    monkeypatch.setattr(wx, "MessageBox", lambda *_a, **_k: pytest.fail("no prompts"))
    monkeypatch.setattr(store, "delete_event", lambda *_: pytest.fail("no delete"))
    panel.agenda.SetFocus()
    for row in (0, 1, 2, 1, 0):
        panel.agenda.SetSelection(row)
        for key in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_HOME, wx.WXK_END):
            key_down(panel.agenda, key)
        pump(app, 0)
        assert not panel.details.IsShown()
        assert wx.Window.FindFocus() is panel.agenda
    assert not spoken
    # Enter shows details for the selected event; arrowing to another event hides them.
    activate(panel.agenda, 0)
    pump(app, 0)
    assert panel.details.IsShown()
    assert detail_lines(panel)[0] == "Title: Event 9"
    assert wx.Window.FindFocus() is panel.details
    panel.agenda.SetFocus()
    panel.agenda.SetSelection(1)
    pump(app, 0)
    assert not panel.details.IsShown() and not panel.details_label.IsShown()
    assert wx.Window.FindFocus() is panel.agenda


def test_enter_f2_and_delete_flow(app, shown_panel, store, monkeypatch, spoken):
    panel = shown_panel
    store.add_event("Planning", date.today().isoformat(), "09:00", "10:00", 15,
                    meeting_link="https://zoom.us/j/1?pwd=secret")
    panel.refresh_agenda()
    opened = editor_spy(monkeypatch)
    panel.agenda.SetFocus()
    panel.agenda.SetSelection(0)
    # Enter on the agenda shows details and moves focus to the first line.
    activate(panel.agenda, 0)
    pump(app, 0)
    assert panel.details_label.GetLabel() == "&Details for Planning:"
    assert wx.Window.FindFocus() is panel.details
    assert panel.details.GetFirstSelected() == 0
    lines = detail_lines(panel)
    assert lines[:2] == ["Title: Planning",
                         f"When: {panel.date_format.format(date.today())}, 09:00 to 10:00"]
    assert "Meeting link: Zoom meeting. Press Enter to join or copy the link." in lines
    assert "Reminder: 15 minutes before" in lines
    # Enter on a details line edits that field.
    when_row = 1
    activate(panel.details, when_row)
    assert opened[-1]["title"] == "Edit event: Planning"
    assert opened[-1]["focus"] is opened[-1]["dialog"].date_input
    # Cancel returns focus where it was and says nothing.
    pump(app, 0)
    assert wx.Window.FindFocus() is panel.details
    assert not spoken
    # Enter on the meeting link line offers Join meeting / Copy link instead.
    link_row = next(i for i, line in enumerate(lines) if line.startswith("Meeting link"))
    menus = []
    monkeypatch.setattr(panel.details, "PopupMenu", lambda menu, _position: menus.append(
        [item.GetItemLabelText() for item in menu.GetMenuItems()]))
    activate(panel.details, link_row)
    assert menus == [["Join meeting", "Copy link"]]
    assert len(opened) == 1
    # F2 on the details list and on the agenda opens the editor.
    panel.details.Select(0)
    key_down(panel.details, wx.WXK_F2)
    assert opened[-1]["focus"] is opened[-1]["dialog"].title_input
    key_down(panel.agenda, wx.WXK_F2)
    assert len(opened) == 3
    # Delete in a text field edits text; only the agenda deletes events.
    monkeypatch.setattr(wx, "MessageBox", lambda *_a, **_k: pytest.fail("no delete prompt"))
    key_down(panel.agenda_date, wx.WXK_DELETE)
    key_down(panel.details, wx.WXK_DELETE)
    asked = []
    monkeypatch.setattr(wx, "MessageBox", lambda *_a, **_k: asked.append(True) or wx.NO)
    key_down(panel.agenda, wx.WXK_DELETE)
    assert asked == [True]
    assert len(store.list_events(date.today().isoformat())) == 1


def test_editor_focus_and_enter_and_ctrl_s_save(app, store):
    editor = EventEditorDialog(None, store, calendar_ui.for_window(None),
                               initial_date=date(2027, 1, 4), focus="start_input")
    try:
        editor.Show()
        pump(app, 0)
        assert wx.Window.FindFocus() is editor.start_input
        # Enter activates the default Save button; Ctrl+S is an accelerator for Save.
        assert editor.GetDefaultItem() is editor.save_button
        assert editor.GetEscapeId() == wx.ID_CANCEL
        assert editor.FindWindow(wx.ID_CANCEL).GetLabel() == "Cancel"
        editor.title_input.SetValue("Saved with Enter")
        editor.start_input.SetValue("09:00")
        editor.end_input.SetValue("10:00")
        editor.save_button.GetEventHandler().ProcessEvent(
            wx.CommandEvent(wx.wxEVT_BUTTON, wx.ID_SAVE))
        assert editor.GetReturnCode() == wx.ID_OK
        assert store.list_events("2027-01-04")[0]["title"] == "Saved with Enter"
    finally:
        editor.Destroy()


# ------------------------------------------------- focus and announcements


def test_focus_and_announcements_after_save_cancel_and_delete(app, shown_panel, store,
                                                              monkeypatch, spoken):
    panel = shown_panel
    today = date.today()
    store.add_event("Alpha", today.isoformat(), "08:00", "09:00")
    store.add_event("Charlie", today.isoformat(), "12:00", "13:00")
    panel.refresh_agenda()

    def create(editor):
        editor.title_input.SetValue("Bravo https://zoom.us/j/1?pwd=zzz")
        editor.start_input.SetValue("10:00")
        editor.end_input.SetValue("11:00")

    editor_spy(monkeypatch, create)
    panel.new_button.SetFocus()
    panel.on_new(None)
    pump(app, 0)
    assert wx.Window.FindFocus() is panel.agenda
    assert panel.events[panel.agenda.GetSelection()]["title"].startswith("Bravo")
    assert spoken[-1] == (f"Event saved: Bravo [link], {panel.date_format.format(today)} 10:00.")
    # Edit: same row, "Event updated."
    selected_id = panel.events[panel.agenda.GetSelection()]["id"]

    def rename(editor):
        editor.title_input.SetValue("Bravo two")

    editor_spy(monkeypatch, rename)
    panel.on_edit(None)
    pump(app, 0)
    assert panel.events[panel.agenda.GetSelection()]["id"] == selected_id
    assert wx.Window.FindFocus() is panel.agenda
    assert spoken[-1] == "Event updated."
    # Cancel: back where you were, nothing spoken.
    count = len(spoken)
    editor_spy(monkeypatch)
    panel.new_button.SetFocus()
    pump(app, 0)
    panel.on_new(None)
    pump(app, 0)
    assert wx.Window.FindFocus() is panel.new_button
    assert len(spoken) == count
    # Delete: focus the next row; announce the count.
    panel.agenda.SetSelection(1)
    monkeypatch.setattr(wx, "MessageBox", lambda *_a, **_k: wx.YES)
    panel.on_delete(None)
    pump(app, 0)
    assert [event["title"] for event in panel.events] == ["Alpha", "Charlie"]
    assert panel.agenda.GetSelection() == 1
    assert wx.Window.FindFocus() is panel.agenda
    assert spoken[-1] == "Event deleted. 2 events in view."
    panel.on_delete(None)
    panel.on_delete(None)
    assert spoken[-1] == "Event deleted. 0 events in view."


def test_prefill_flow_saves_and_refreshes_open_events_view(app, store, tmp_path, monkeypatch,
                                                            spoken):
    frame = wx.Frame(None)
    panel = calendar_ui.CalendarPanel(frame, CalendarStore(tmp_path / "meetings.sqlite3"))
    frame.view_panels = {"events": panel}
    refreshed = []
    monkeypatch.setattr(panel, "refresh_agenda", lambda *a, **k: refreshed.append(True))
    monkeypatch.setattr(calendar_ui.os, "startfile", lambda *_: pytest.fail("never opens"))

    def fill(editor):
        assert editor.title_input.GetValue() == "Weekly sync"
        assert wx.Window.FindFocus() in (None, editor.date_input)
        editor.start_input.SetValue("09:00")
        editor.end_input.SetValue("09:30")

    editor_spy(monkeypatch, fill)
    try:
        result = calendar_ui.open_calendar(
            frame, tmp_path / "meetings.sqlite3", quick=True,
            meeting={"name": "Weekly sync", "url": "https://example.invalid/?pwd=private"})
        assert result == wx.ID_OK
        assert refreshed == [True]
        assert spoken[-1].startswith("Event saved: Weekly sync, ")
        assert store.list_events(date.today().isoformat())[0]["meeting_link"].endswith("private")
    finally:
        panel.store.close()
        frame.Destroy()


# --------------------------------------------------------------- shortcuts


def test_existing_shortcuts_still_work_and_ctrl_n_stays_global(app, shown_panel, store,
                                                               monkeypatch):
    panel = shown_panel
    expected = {
        "go_to_date": (wx.ACCEL_CTRL, ord("G")),
        "previous": (wx.ACCEL_ALT, wx.WXK_LEFT),
        "next": (wx.ACCEL_ALT, wx.WXK_RIGHT),
        "previous_event": (wx.ACCEL_ALT | wx.ACCEL_SHIFT, wx.WXK_LEFT),
        "next_event": (wx.ACCEL_ALT | wx.ACCEL_SHIFT, wx.WXK_RIGHT),
        "find": (wx.ACCEL_CTRL, ord("F")),
    }
    assert {name: value[:2] for name, value in panel._shortcuts.items()} == expected
    assert all(key != ord("N") for _flags, key, _id in panel._shortcuts.values())

    def run(name):
        event = wx.CommandEvent(wx.wxEVT_MENU, panel._shortcuts[name][2])
        event.SetEventObject(panel)
        panel.GetEventHandler().ProcessEvent(event)

    start = panel.view_date
    run("next")
    assert panel.view_date == start + timedelta(days=1)
    run("previous")
    assert panel.view_date == start
    run("go_to_date")
    pump(app, 0)
    assert wx.Window.FindFocus() is panel.agenda_date
    searches = []
    monkeypatch.setattr("perspective_meetings.calendar_search_ui.open_search",
                        lambda *args: searches.append(args) or None)
    run("find")
    assert len(searches) == 1
    store.add_event("Tomorrow", (start + timedelta(days=1)).isoformat(), "09:00", "10:00")
    run("next_event")
    assert panel.view_date == start + timedelta(days=1)
    assert panel.events[panel.agenda.GetSelection()]["title"] == "Tomorrow"


def test_main_window_f5_and_f6_reach_the_events_view(app, tmp_path, monkeypatch):
    from perspective_meetings.app import MainFrame
    from perspective_meetings.library import Library

    window = MainFrame(Library(":memory:"))
    window.database_path = tmp_path / "meetings.sqlite3"
    shown = []
    monkeypatch.setattr(wx, "MessageBox", lambda text, *_a, **_k: shown.append(text) or wx.OK)
    try:
        window.Show()
        assert window.switch_view("events")
        panel = window.view_panels["events"]
        window.refresh_current_view()  # F5
        assert panel.status.GetValue().startswith("Local: available")
        window.read_status()  # F6
        assert shown[-1] == panel.status.GetValue()
    finally:
        window.Destroy()
        app.ProcessPendingEvents()


# ---------------------------------------------------------- private details


def test_redaction_removes_links_passcodes_passwords_and_pins():
    text = ("Join https://zoom.us/j/123?pwd=abc or www.example.com/x. Passcode: 998877. "
            "Meeting password is Xy7secret; PIN 4321. Dial +15550100,,123456# now. "
            "<p>Pin the agenda</p> &amp; notes")
    result = calendar_ui._redact(text)
    for secret in SECRETS:
        assert secret not in result, secret
    assert "Join [link] or [link]" in result
    assert "Passcode: [hidden]" in result
    assert "Meeting password is [hidden]" in result
    assert "PIN [hidden]" in result
    assert "+15550100,,[hidden]" in result
    assert "Pin the agenda" in result and "& notes" in result
    assert calendar_ui._meeting_link_name("https://us02web.zoom.us/j/1?pwd=x") == "Zoom meeting"
    assert calendar_ui._meeting_link_name("https://teams.microsoft.com/l/x") == \
        "Microsoft Teams meeting"
    assert calendar_ui._meeting_link_name("https://example.invalid/?pwd=x") == "Online meeting"


def _remote_panel(panel, source, raw, *, title="Remote planning"):
    start = datetime.combine(date.today(), datetime.min.time()).replace(hour=9)
    item = AgendaItem(source, "remote-id", title, start, start + timedelta(hours=1), raw)
    panel._remote_items[source] = [item]
    panel._source_states[source] = "connected"
    return item


@pytest.mark.parametrize("source", ["Google", "Outlook"])
def test_remote_details_show_notes_attendees_and_zone_without_secrets(
        app, store, tmp_path, monkeypatch, source):
    monkeypatch.setattr(features, "SHOW_GOOGLE_INTEGRATIONS", True)
    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    monkeypatch.setattr(calendar_ui._CalendarContent, "_load_remote",
                        staticmethod(lambda *_args: pytest.fail("no remote loads")))
    panel = make_panel(app, store, tmp_path)
    request_cleanup = wx.GetTopLevelParent(panel)
    notes = ("Agenda first. Join https://zoom.us/j/1?pwd=abc Passcode: 998877 PIN: 4321 "
             "or dial +15550100,,123456#")
    if source == "Google":
        raw = {"description": notes, "location": "Room 1 www.example.com/room?authuser=2",
               "hangoutLink": "https://meet.google.com/abc-defg-hij?authuser=0",
               "start": {"dateTime": "2026-12-01T09:00:00-05:00", "timeZone": "America/New_York"},
               "attendees": [{"email": f"person{index}@example.org",
                              **({"displayName": "Ada Lovelace"} if index == 0 else {})}
                             for index in range(60)],
               "reminders": {"useDefault": True}}
    else:
        raw = {"bodyPreview": notes, "location": {"displayName": "Room 1"},
               "originalStartTimeZone": "Tokyo Standard Time",
               "isOnlineMeeting": True, "isCancelled": False,
               "onlineMeeting": {"joinUrl": "https://teams.microsoft.com/l/meetup?Xy7secret=1"},
               "attendees": [{"emailAddress": {"name": "Ada Lovelace",
                                               "address": "ada@example.org"}}]}
    _remote_panel(panel, source, raw)
    panel.source_choice.SetStringSelection(source)
    panel._render_agenda()
    panel.agenda.SetSelection(0)
    panel.on_details(None)
    lines = detail_lines(panel)
    text = "\n".join(lines)
    for secret in SECRETS:
        assert secret not in text, (secret, lines)
    assert not any(line.startswith("Event ID") for line in lines)
    assert any(line.startswith("Notes: Agenda first. Join [link] Passcode: [hidden]")
               for line in lines)
    assert any(line.startswith("Location: Room 1") for line in lines)
    zone_line = next(line for line in lines if line.startswith("Time zone: "))
    assert "(this computer)" in zone_line
    # Windows list items show about 260 characters, so long values continue on more lines.
    assert all(len(line) <= calendar_ui.DETAIL_LINE_LIMIT for line in lines)
    attendee_lines = [line for line in lines if line.startswith("Attendees (")]
    attendees = " ".join(line.split(": ", 1)[1] for line in attendee_lines)
    assert "Ada Lovelace" in attendees
    if source == "Google":
        assert attendee_lines[0].startswith("Attendees (60): ")
        assert attendee_lines[1].startswith("Attendees (60), continued: ")
        assert attendees.endswith(", and 10 more")
        assert attendees.count("@example.org") == 49
        assert "Meeting link: Google Meet meeting. Press Enter to join or copy the link." in lines
        assert "Reminder: Calendar default" in lines
    else:
        assert "organiser's time zone: Tokyo Standard Time" in zone_line
        assert ("Meeting link: Microsoft Teams meeting. Press Enter to join or copy the link."
                in lines)
    expected_calendar = {"Google": "Google — calendar", "Outlook": "Outlook — primary calendar"}
    assert lines[-1] == f"Calendar: {expected_calendar[source]}"
    request_cleanup.Destroy()


def test_icloud_details_load_in_background_without_moving_focus(app, shown_panel, monkeypatch,
                                                                spoken):
    panel = shown_panel
    raw = {"calendar_url": "https://caldav.icloud.com/c/", "event_url": "https://caldav.icloud.com/e",
           "calendar_name": "Home"}
    _remote_panel(panel, "iCloud", raw, title="Dentist")
    other = AgendaItem("iCloud", "other", "Other", panel._remote_items["iCloud"][0].start,
                       panel._remote_items["iCloud"][0].end,
                       {**raw, "event_url": "https://caldav.icloud.com/o"})
    panel._remote_items["iCloud"].append(other)
    panel.source_choice.SetStringSelection("iCloud")
    panel._render_agenda()
    release = []
    calls = []

    def details(data_dir, raw_event, session):
        calls.append(raw_event["event_url"])
        wait_until = time.monotonic() + 5
        while not release and time.monotonic() < wait_until:
            time.sleep(0.01)
        if raw_event["event_url"].endswith("/o"):
            raise icloud_agenda.cloud.ICloudError("private https://secret.example/ data")
        return {"location": "Clinic", "description": "Bring card. Code: 1. pwd=Xy7secret",
                "url": "", "zone": "Europe/London", "organizer": "Dr Who",
                "attendees": [("Ada", "ada@example.org"), ("", "grace@example.org")],
                "attendee_count": 2, "repeat": "", "reminder": "15 minutes before"}

    monkeypatch.setattr(icloud_agenda, "details", details)
    panel.agenda.SetSelection(0)
    panel.on_details(None)
    pump(app, 0)
    assert detail_lines(panel)[-1] == "Loading more details from iCloud…"
    assert wx.Window.FindFocus() is panel.details
    panel.details.Select(2)
    release.append(True)
    wait_for(app, lambda: "Loading" not in detail_lines(panel)[-1])
    lines = detail_lines(panel)
    assert "Location: Clinic" in lines
    assert "Attendees (2): Ada, grace@example.org" in lines
    assert "Reminder: 15 minutes before" in lines
    assert lines[-1] == "Calendar: iCloud — Home"
    assert not any("Xy7secret" in line for line in lines)
    assert wx.Window.FindFocus() is panel.details  # focus never moves
    assert panel.details.GetFirstSelected() == 2   # nor does the line
    assert spoken[-1] == "More details loaded."
    # A cached event does not fetch again.
    panel.on_details(None)
    assert len(calls) == 1
    # Failure: generic line, nothing private, nothing spoken.
    count = len(spoken)
    panel.agenda.SetSelection(1)
    panel.on_details(None)
    wait_for(app, lambda: "Loading" not in detail_lines(panel)[-1])
    lines = detail_lines(panel)
    assert lines[-1] == "More details could not be loaded from iCloud."
    assert not any("secret" in line for line in lines)
    # Only a generic failure is spoken.
    assert spoken[count:] == ["More details could not be loaded."]


def test_icloud_details_for_a_closed_event_are_not_announced(app, shown_panel, monkeypatch,
                                                             spoken):
    panel = shown_panel
    raw = {"calendar_url": "https://caldav.icloud.com/c/", "event_url": "https://caldav.icloud.com/e",
           "calendar_name": "Home"}
    _remote_panel(panel, "iCloud", raw)
    panel.source_choice.SetStringSelection("iCloud")
    panel._render_agenda()
    release = []

    def details(*_args):
        while not release:
            time.sleep(0.01)
        return {"location": "Clinic", "attendees": [], "attendee_count": 0}

    monkeypatch.setattr(icloud_agenda, "details", details)
    panel.agenda.SetSelection(0)
    panel.on_details(None)
    panel.agenda.SetFocus()
    panel.agenda.SetSelection(wx.NOT_FOUND)
    panel.agenda.Select(0, False)
    pump(app, 0)
    assert not panel.details.IsShown()
    release.append(True)
    wait_for(app, lambda: "remote-id" in panel._icloud_details)
    pump(app, 0.1)
    assert "More details loaded." not in spoken
    assert not panel.details.IsShown()


def test_icloud_event_details_parse_attendees_location_and_zone():
    data = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:x\r\nSUMMARY:Title\r\n"
            "DTSTART;TZID=Europe/London:20261212T100000\r\n"
            "DTEND;TZID=Europe/London:20261212T110000\r\n"
            "LOCATION:Room 4\r\nDESCRIPTION:Notes here\r\nURL:https://zoom.us/j/1?pwd=x\r\n"
            "ORGANIZER;CN=Grace Hopper:mailto:grace@example.org\r\n"
            "ATTENDEE;CN=Ada Lovelace:mailto:ada@example.org\r\n"
            "ATTENDEE:mailto:bob%40example.org\r\n"
            "RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=4\r\n"
            "BEGIN:VALARM\r\nACTION:DISPLAY\r\nDESCRIPTION:Reminder\r\nTRIGGER:-PT15M\r\n"
            "END:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    details = icloud_agenda.event_details(data)
    assert details["location"] == "Room 4"
    assert details["description"] == "Notes here"
    assert details["zone"] == "Europe/London"
    assert details["organizer"] == "Grace Hopper"
    assert details["attendees"] == [("Ada Lovelace", "ada@example.org"), ("", "bob@example.org")]
    assert details["attendee_count"] == 2
    assert details["repeat"] == "Weekly, every 2, 4 occurrences"
    assert details["reminder"] == "15 minutes before"
    entries, partial = icloud_agenda.attendee_entries(None)
    assert entries == [] and not partial


# ------------------------------------------------- accessibility review fixes

FIXTURES = __import__("pathlib").Path(__file__).parent / "fixtures"
ZOOM_SECRETS = ("81234567890", "812 3456 7890", "111111", "SECRETPWD", "TOKEN123",
                "SIGNATURE123", "MASTER123", "zoomcrc")


def char_hook(window, key):
    event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    event.SetKeyCode(key)
    event.SetEventObject(window)
    window.GetEventHandler().ProcessEvent(event)


def test_escape_in_details_hides_them_and_returns_to_the_same_row(app, store, tmp_path):
    today = date.today().isoformat()
    for hour in (9, 10, 11):
        store.add_event(f"Event {hour}", today, f"{hour:02}:00", f"{hour:02}:30")
    dialog = calendar_ui.CalendarDialog(None, store, data_dir=tmp_path)
    try:
        dialog.Show()
        pump(app)
        dialog.agenda.SetFocus()
        dialog.agenda.SetSelection(1)
        activate(dialog.agenda, 1)
        pump(app, 0)
        assert wx.Window.FindFocus() is dialog.details
        dialog.details.Select(2)
        char_hook(dialog.details, wx.WXK_ESCAPE)
        pump(app, 0)
        assert not dialog.details.IsShown() and not dialog.details_label.IsShown()
        assert wx.Window.FindFocus() is dialog.agenda
        assert dialog.agenda.GetSelection() == 1
        assert dialog.IsShown()  # Esc on details never closes the Calendar dialog
        # The KEY_DOWN path (if the hook is bypassed) does the same.
        activate(dialog.agenda, 1)
        pump(app, 0)
        key_down(dialog.details, wx.WXK_ESCAPE)
        pump(app, 0)
        assert not dialog.details.IsShown() and dialog.IsShown()
        assert wx.Window.FindFocus() is dialog.agenda
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


@pytest.mark.parametrize("source", ["Google", "Outlook"])
def test_enter_on_a_line_without_edit_target_explains_and_f2_still_edits(
        app, store, tmp_path, monkeypatch, spoken, source):
    monkeypatch.setattr(features, "SHOW_GOOGLE_INTEGRATIONS", True)
    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    monkeypatch.setattr(calendar_ui._CalendarContent, "_load_remote",
                        staticmethod(lambda *_args: pytest.fail("no remote loads")))
    panel = make_panel(app, store, tmp_path)
    try:
        notes = "Agenda first."
        raw = ({"description": notes, "attendees": [{"email": "a@example.org"}]}
               if source == "Google" else
               {"bodyPreview": notes, "isCancelled": False,
                "attendees": [{"emailAddress": {"name": "Ada", "address": "a@example.org"}}]})
        _remote_panel(panel, source, raw)
        panel.source_choice.SetStringSelection(source)
        panel._render_agenda()
        panel.agenda.SetSelection(0)
        panel.on_details(None)
        edits = []
        monkeypatch.setattr(panel, "on_edit", lambda _e, focus=None: edits.append(focus))
        lines = detail_lines(panel)
        for prefix in ("Notes:", "Attendees", "Calendar:"):
            row = next(i for i, line in enumerate(lines) if line.startswith(prefix))
            activate(panel.details, row)
            assert spoken[-1] == "This line can't be edited. F2 edits the event."
        assert edits == []
        # F2 is unchanged: it edits the event from any line.
        calendar_row = len(lines) - 1
        panel.details.Select(calendar_row)
        key_down(panel.details, wx.WXK_F2)
        assert edits == [None]
        # Title still edits (remote edits use their own dialog).
        activate(panel.details, 0)
        assert edits == [None, "title_input"]
    finally:
        wx.GetTopLevelParent(panel).Destroy()
        app.ProcessPendingEvents()


def test_redaction_hides_zoom_ids_sip_dial_strings_and_bare_links():
    text = (FIXTURES / "zoom_recurring_outlook_forward.txt").read_text(encoding="utf-8")
    result = calendar_ui._redact(text, limit=10000)
    for secret in ZOOM_SECRETS:
        assert secret not in result, secret
    assert "Meeting ID: [hidden]" in result
    assert "Passcode: [hidden]" in result
    assert "+13125550100,,[hidden]" in result  # the phone number alone stays visible
    assert "Topic: BITS Chat Discussion" in result
    teams = ("Join: teams.microsoft.com/l/meetup-join/19%3ameeting_x/0?context=1 "
             "or zoom.us/j/81234567890 Meeting ID: 123 456 789 012 Passcode: abc123 "
             "Phone conference ID: 987 654 321# SIP 99887766554@sip.example.com. "
             "Costs 3.50/hour; email ada@example.org")
    result = calendar_ui._redact(teams)
    for secret in ("teams.microsoft.com", "meetup-join", "zoom.us", "81234567890",
                   "123 456 789 012", "abc123", "987 654 321", "99887766554", "sip.example"):
        assert secret not in result, (secret, result)
    assert result.startswith("Join: [link] or [link] Meeting ID: [hidden] Passcode: [hidden]")
    assert "3.50/hour" in result and "ada@example.org" in result


def test_zoom_notes_in_details_show_no_ids_or_secrets(app, store, tmp_path, monkeypatch):
    monkeypatch.setattr(features, "SHOW_GOOGLE_INTEGRATIONS", True)
    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    monkeypatch.setattr(calendar_ui._CalendarContent, "_load_remote",
                        staticmethod(lambda *_args: pytest.fail("no remote loads")))
    panel = make_panel(app, store, tmp_path)
    try:
        notes = (FIXTURES / "zoom_recurring_outlook_forward.txt").read_text(encoding="utf-8")
        _remote_panel(panel, "Outlook", {"bodyPreview": notes, "isCancelled": False})
        panel.source_choice.SetStringSelection("Outlook")
        panel._render_agenda()
        panel.agenda.SetSelection(0)
        panel.on_details(None)
        text = "\n".join(detail_lines(panel))
        for secret in ZOOM_SECRETS:
            assert secret not in text, secret
    finally:
        wx.GetTopLevelParent(panel).Destroy()
        app.ProcessPendingEvents()


def _walk_menu(menu, path=()):
    """Yield (path, labels-with-ampersands) for a menu and each submenu."""
    labels = []
    for item in menu.GetMenuItems():
        if item.IsSeparator():
            continue
        labels.append(item.GetItemLabel().split("\t")[0])
        if item.GetSubMenu() is not None:
            yield from _walk_menu(item.GetSubMenu(), path + (item.GetItemLabelText(),))
    yield path, labels


def _access_key(label):
    index = label.replace("&&", "").find("&")
    return label.replace("&&", "")[index + 1].casefold() if index >= 0 else None


def test_actions_menu_keeps_event_items_top_level_and_unique_access_keys(
        app, shown_panel, store, monkeypatch):
    panel = shown_panel
    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    store.add_event("Linked", date.today().isoformat(), "09:00", "10:00",
                    meeting_link="https://example.com/meeting")
    panel.refresh_agenda()
    panel.agenda.SetSelection(0)
    menu = panel._build_actions_menu()
    try:
        top = [item.GetItemLabelText().split("\t")[0] for item in menu.GetMenuItems()
               if not item.IsSeparator()]
        assert top[:7] == ["Open details", "Edit event...", "Delete event...", "Join meeting",
                           "New event...", "New local event...", "New iCloud event..."]
        assert "New Outlook event from meeting..." in top
        assert "New DAV event..." in top
        if panel._google_enabled:
            assert "New Google event..." in top
        assert top[-3:] == ["Go", "View", "Accounts and data"]
        submenus = {item.GetItemLabelText(): item.GetSubMenu() for item in menu.GetMenuItems()
                    if item.GetSubMenu() is not None}
        go = [item.GetItemLabelText() for item in submenus["Go"].GetMenuItems()]
        assert "Today" in go and "Jump by" in go and "Find events..." in go
        assert any(item.GetItemLabelText().startswith("Refresh calendars")
                   for item in submenus["Accounts and data"].GetMenuItems())
        for path, labels in _walk_menu(menu):
            keys = [_access_key(label) for label in labels]
            assert all(keys), (path, labels)
            assert len(set(keys)) == len(keys), (path, labels)
    finally:
        menu.Destroy()
    # Details-line items share the top level and its access keys, without a duplicate Join.
    activate(panel.agenda, 0)
    link_row = next(i for i, line in enumerate(detail_lines(panel))
                    if line.startswith("Meeting link"))
    menu = panel._build_actions_menu([("Join meeting", lambda _e: None, True),
                                      ("Copy link", lambda _e: None, True),
                                      ("Copy line\tCtrl+C", lambda _e: None, True)])
    try:
        top = [item.GetItemLabelText().split("\t")[0] for item in menu.GetMenuItems()
               if not item.IsSeparator()]
        assert top.count("Join meeting") == 1
        for path, labels in _walk_menu(menu):
            keys = [_access_key(label) for label in labels]
            assert all(keys) and len(set(keys)) == len(keys), (path, labels)
    finally:
        menu.Destroy()
    assert link_row >= 0


def test_right_click_on_empty_space_opens_nothing(app, shown_panel, store, monkeypatch):
    panel = shown_panel
    monkeypatch.setattr(panel.agenda, "PopupMenu",
                        lambda *_a: pytest.fail("no menu for empty space"))
    monkeypatch.setattr(panel.agenda, "HitTest", lambda _position: (-1, 0))
    event = wx.ContextMenuEvent(wx.wxEVT_CONTEXT_MENU,
                                pos=panel.agenda.ClientToScreen(wx.Point(5, 200)))
    panel.on_actions_menu(event, panel.agenda)


def test_empty_agenda_speaks_a_hint_when_focused(app, shown_panel, spoken):
    panel = shown_panel
    panel.new_button.SetFocus()
    pump(app, 0)
    assert not panel.events
    panel.agenda.SetFocus()
    pump(app, 0)
    assert spoken[-1] == "No events in view. Alt+N creates one."


def test_save_from_a_details_line_returns_to_that_line(app, shown_panel, store, monkeypatch,
                                                       spoken):
    panel = shown_panel
    store.add_event("Planning", date.today().isoformat(), "09:00", "10:00", 15)
    panel.refresh_agenda()
    panel.agenda.SetSelection(0)
    activate(panel.agenda, 0)
    pump(app, 0)
    reminder_row = next(i for i, line in enumerate(detail_lines(panel))
                        if line.startswith("Reminder"))
    panel.details.Select(reminder_row)
    editor_spy(monkeypatch, lambda editor: editor.reminder_minutes.SetValue("20"))
    activate(panel.details, reminder_row)
    pump(app, 0)
    assert wx.Window.FindFocus() is panel.details
    assert panel.details.GetFirstSelected() == reminder_row
    assert detail_lines(panel)[reminder_row] == "Reminder: 20 minutes before"
    assert spoken[-1] == "Event updated."


def test_saved_event_outside_the_source_says_so(app, shown_panel, monkeypatch, spoken):
    panel = shown_panel
    panel.source_choice.SetStringSelection("iCloud")
    monkeypatch.setattr(panel, "_start_icloud_details", lambda _item: False)

    def create(editor):
        editor.title_input.SetValue("Hidden here")
        editor.start_input.SetValue("10:00")
        editor.end_input.SetValue("11:00")

    editor_spy(monkeypatch, create)
    panel.on_new(None)
    pump(app, 0)
    assert spoken[-1].startswith("Event saved: Hidden here, ")
    assert spoken[-1].endswith(" Not shown in this calendar source.")


def test_editor_title_is_redacted_and_errors_focus_the_field(app, store, monkeypatch):
    from perspective_meetings.context_help import context_help_for

    store.add_event("Sync https://zoom.us/j/1?pwd=abc", "2027-01-04", "09:00", "10:00")
    store.add_event("Series", "2027-01-05", "09:00", "10:00", recurrence_frequency="daily",
                    recurrence_interval=1, occurrence_count=3)
    series = EventEditorDialog(None, store, calendar_ui.for_window(None),
                               event=store.list_events("2027-01-05")[0])
    try:
        assert "part of a series" in context_help_for(series, series.title_input)
    finally:
        series.Destroy()
    errors = []
    monkeypatch.setattr(wx, "MessageBox", lambda text, *_a, **_k: errors.append(text) or wx.OK)
    editor = EventEditorDialog(None, store, calendar_ui.for_window(None),
                               event=store.list_events("2027-01-04")[0])
    try:
        editor.Show()
        pump(app, 0)
        assert editor.GetTitle() == "Edit event: Sync [link]"
        assert "part of a series" not in context_help_for(editor, editor.title_input)
        good = {"title_input": "Sync", "date_input": editor.date_format.format(date(2027, 1, 4)),
                "start_input": "09:00", "end_input": "10:00", "reminder_minutes": "15"}
        for field, value in (("end_input", "08:00"), ("start_input", "9am"),
                             ("date_input", "nonsense"), ("title_input", ""),
                             ("reminder_minutes", "soon")):
            for name, text in good.items():
                getattr(editor, name).SetValue(text)
            editor.reminder_enabled.SetValue(True)
            editor.on_reminder_toggle(None)
            getattr(editor, field).SetValue(value)
            editor.link_input.SetFocus()
            pump(app, 0)
            editor.on_save(None)
            pump(app, 0)
            assert editor.saved_id is None, field
            assert wx.Window.FindFocus() is getattr(editor, field), (field, errors[-1:])
    finally:
        editor.Destroy()


# ------------------------------------------------- invitation repeat prefill


def _invitation_meeting(text_repeat):
    from perspective_meetings import invitation

    start = datetime(2027, 1, 4, 16, 0).astimezone()  # a Monday, local time
    meeting = {"name": "BITS Chat", "url": "https://us06web.zoom.us/j/1?pwd=x",
               "occurrence": invitation.Occurrence(start, None)}
    if text_repeat is not None:
        meeting["repeat"] = text_repeat(invitation)
    return meeting, start


@pytest.mark.parametrize(("make", "expected"), [
    (lambda inv: inv.Repeat("daily", 1, count=365), ("Daily", "1", "365")),
    (lambda inv: inv.Repeat("weekly", 2, weekdays=(0,), count=6), ("Weekly", "2", "6")),
])
def test_invitation_repeat_prefills_daily_and_weekly(app, store, make, expected):
    meeting, start = _invitation_meeting(make)
    editor = EventEditorDialog(None, store, calendar_ui.for_window(None), meeting=meeting)
    try:
        assert editor.date_input.GetValue() == editor.date_format.format(start.date())
        assert editor.start_input.GetValue() == "16:00"
        assert (editor.recurrence_choice.GetStringSelection(),
                editor.recurrence_interval.GetValue(),
                editor.recurrence_count.GetValue()) == expected
        assert editor.recurrence_interval.IsEnabled()
        assert "could not be filled in" not in editor.note.GetLabel()
        assert not editor.is_dirty()
    finally:
        editor.Destroy()


@pytest.mark.parametrize("make", [
    lambda inv: inv.Repeat("monthly", 1, month_day=4, count=12),
    lambda inv: inv.Repeat("weekly", 1, weekdays=(0, 2), count=6),
    lambda inv: inv.Repeat("daily", 1, count=400),
    lambda inv: inv.Repeat("daily", 45, count=3),
])
def test_invitation_repeat_that_cannot_be_filled_is_reported(app, store, make):
    meeting, _start = _invitation_meeting(make)
    editor = EventEditorDialog(None, store, calendar_ui.for_window(None), meeting=meeting)
    try:
        assert editor.recurrence_choice.GetSelection() == 0
        described = meeting["repeat"].describe()
        assert (f"The invitation's repeat ({described}) could not be filled in; set it yourself."
                in editor.note.GetLabel().replace("\n", " "))
    finally:
        editor.Destroy()


def test_open_calendar_passes_the_invitation_repeat_to_the_editor(app, store, tmp_path,
                                                                 monkeypatch, spoken):
    meeting, start = _invitation_meeting(lambda inv: inv.Repeat("daily", 1, count=3))
    seen = []

    def fill(editor):
        seen.append(editor.recurrence_choice.GetStringSelection())
        editor.end_input.SetValue("17:00")

    editor_spy(monkeypatch, fill)
    frame = wx.Frame(None)
    try:
        result = calendar_ui.open_calendar(frame, tmp_path / "meetings.sqlite3", meeting=meeting)
        assert result == wx.ID_OK and seen == ["Daily"]
        dates = [start.date() + timedelta(days=offset) for offset in range(3)]
        assert all(store.list_events(day.isoformat()) for day in dates)
    finally:
        frame.Destroy()
