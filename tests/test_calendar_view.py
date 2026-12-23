import json
from datetime import date, datetime, timedelta

import pytest

from perspective_meetings.calendar_sources import AgendaItem, local_item
from perspective_meetings.calendar_view import (
    COLUMNS,
    defaults,
    read_preferences,
    sort_agenda,
    validate,
    write_preferences,
)


def items():
    return [
        local_item({"id": "l", "title": "Zulu", "date": "2026-04-03",
                    "start": "09:00", "end": "10:00"}),
        AgendaItem("iCloud", "c", "Alpha", date(2026, 3, 4), date(2026, 3, 5), {}),
        AgendaItem("iCloud", "d", "Beta", datetime(2026, 4, 3, 8),
                   datetime(2026, 4, 3, 11), {}),
    ]


@pytest.fixture(autouse=True)
def spoken(monkeypatch):
    """Record calendar announcements instead of speaking them aloud."""
    from perspective_meetings import calendar_ui

    messages = []
    monkeypatch.setattr(calendar_ui, "announce",
                        lambda text, *_args, **_kwargs: messages.append(text))
    return messages


def test_quick_local_event_opens_only_the_editor_and_saves(tmp_path, monkeypatch, spoken):
    import wx

    from perspective_meetings import calendar_ui
    from perspective_meetings.calendar_event_editor import EventEditorDialog

    app = wx.GetApp() or wx.App(False)
    day = date.today()
    opened = []

    def fill(dialog):
        opened.append(dialog.GetTitle())
        assert dialog.title_input.GetValue() == "Planning"
        assert dialog.link_input.GetValue() == "https://example.test/room?pwd=secret"
        assert dialog.date_input.GetValue() == dialog.date_format.format(day)
        dialog.start_input.SetValue("09:00")
        dialog.end_input.SetValue("10:00")
        dialog.on_save(None)
        return dialog.GetReturnCode()

    monkeypatch.setattr(EventEditorDialog, "ShowModal", fill)
    monkeypatch.setattr(calendar_ui, "CalendarDialog",
                        lambda *_a, **_k: pytest.fail("Quick create must not open the calendar"))
    try:
        result = calendar_ui.open_calendar(
            None, tmp_path / "calendar.sqlite3",
            meeting={"name": "Planning", "url": "https://example.test/room?pwd=secret"},
            quick=True)
        assert result == wx.ID_OK
        assert opened == ["New event"]
        from perspective_meetings.calendar_store import CalendarStore

        store = CalendarStore(tmp_path / "calendar.sqlite3")
        try:
            events = store.list_events(day.isoformat())
        finally:
            store.close()
        assert len(events) == 1
        assert events[0]["title"] == "Planning"
        assert events[0]["meeting_link"] == "https://example.test/room?pwd=secret"
        assert spoken[-1].startswith("Event saved: Planning, ")
        assert spoken[-1].endswith(" 09:00.")
        assert "example.test" not in spoken[-1] and "secret" not in spoken[-1]
    finally:
        del app


@pytest.mark.parametrize("column", list(COLUMNS))
def test_sort_every_column_both_directions(column):
    rows = items()
    ascending = sort_agenda(rows, column)
    descending = sort_agenda(rows, column, True)
    assert {item.event_id for item in ascending} == {"l", "c", "d"}
    assert {item.event_id for item in descending} == {"l", "c", "d"}
    # Equal values preserve the same deterministic chronological tie order.
    if column == "source":
        assert [item.event_id for item in ascending] == ["c", "d", "l"]
        assert [item.event_id for item in descending] == ["l", "c", "d"]
    if column == "start":
        assert [item.event_id for item in ascending] == ["c", "d", "l"]
        assert [item.event_id for item in descending] == ["l", "d", "c"]
    if column == "title":
        assert [item.event_id for item in ascending] == ["c", "d", "l"]
        assert [item.event_id for item in descending] == ["l", "d", "c"]


def test_preferences_roundtrip_and_reject_invalid(tmp_path):
    prefs = {"order": ["title", "source", "start", "end", "recurrence"],
             "visible": ["title", "start"], "sort": "title", "descending": True}
    assert write_preferences(tmp_path, prefs)
    assert read_preferences(tmp_path)[0] == prefs
    data = json.loads((tmp_path / "calendar-view.json").read_text())
    assert data == prefs
    data["visible"] = ["title", "title"]
    (tmp_path / "calendar-view.json").write_text(json.dumps(data))
    restored, message = read_preferences(tmp_path)
    assert restored == defaults()
    assert "Could not read" in message
    with pytest.raises(ValueError):
        validate(data)
    assert not write_preferences(None, prefs)


def test_preferences_reject_hidden_sort_and_unknown_keys():
    prefs = defaults()
    prefs["visible"].remove("start")
    with pytest.raises(ValueError):
        validate(prefs)
    prefs = defaults()
    prefs["password"] = "not accepted"
    with pytest.raises(ValueError):
        validate(prefs)


def test_column_dialog_reorders_checked_and_hidden_columns(tmp_path):
    import wx

    from perspective_meetings.calendar_ui import CalendarColumnsDialog, CalendarDialog
    from perspective_meetings.calendar_store import CalendarStore

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    parent = CalendarDialog(None, store, data_dir=tmp_path)
    dialog = CalendarColumnsDialog(parent, defaults())
    try:
        dialog.columns.Check(1, False)
        dialog.columns.SetSelection(1)
        dialog._move(1)
        assert dialog.keys[:3] == ["source", "end", "start"]
        assert "start" not in dialog.selected_columns()
        assert dialog.columns.GetSelection() == 2
    finally:
        dialog.Destroy()
        parent.Destroy()
        store.close()
        del app


def test_gui_columns_sort_selection_persistence_and_reopen(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    today = date.today().isoformat()
    store.add_event("Zulu", today, "09:00", "10:00")
    store.add_event("Alpha", today, "10:00", "11:00")
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        assert dialog.agenda.GetColumnCount() == len(COLUMNS)
        dialog.agenda.SetSelection(0)
        selected_id = dialog.events[0]["id"]
        dialog._sort_by("title", False)
        assert [event["title"] for event in dialog.events] == ["Alpha", "Zulu"]
        assert dialog.events[dialog.agenda.GetSelection()]["id"] == selected_id
        dialog._sort_by("title", True)
        assert [event["title"] for event in dialog.events] == ["Zulu", "Alpha"]
        assert dialog.events[dialog.agenda.GetSelection()]["id"] == selected_id

        class ChooseColumns:
            keys = ["title", "source", "start", "end", "recurrence"]
            def __init__(self, _parent, _preferences):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                pass
            def ShowModal(self):
                return wx.ID_OK
            def selected_columns(self):
                return ["source", "start"]

        monkeypatch.setattr("perspective_meetings.calendar_ui.CalendarColumnsDialog", ChooseColumns)
        dialog.on_columns(None)
        assert dialog.view_preferences["visible"] == ["source", "start"]
        assert dialog.view_preferences["sort"] == "source"
        assert not dialog.view_preferences["descending"]
        assert dialog.agenda.GetColumnCount() == 2
        assert dialog.events[dialog.agenda.GetSelection()]["id"] == selected_id
    finally:
        dialog.Destroy()
    reopened = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        assert reopened.view_preferences["order"] == ["title", "source", "start", "end", "recurrence"]
        assert reopened.view_preferences["visible"] == ["source", "start"]
        assert reopened.view_preferences["sort"] == "source"
        assert reopened.agenda.GetColumnCount() == 2
    finally:
        reopened.Destroy()
        store.close()
        del app


def test_event_navigation_remains_chronological_when_sorted_by_title(tmp_path):
    import wx

    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    today = date.today()
    store.add_event("Zulu", today.isoformat(), "09:00", "10:00")
    store.add_event("Alpha", today.isoformat(), "10:00", "11:00")
    store.add_event("Tomorrow", (today + timedelta(days=1)).isoformat(), "09:00", "10:00")
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        dialog._sort_by("title", False)
        assert [event["title"] for event in dialog.events] == ["Alpha", "Zulu"]
        dialog.agenda.SetSelection(0)
        dialog.on_next_event(None)
        assert dialog.view_date == today + timedelta(days=1)
        assert dialog.events[dialog.agenda.GetSelection()]["title"] == "Tomorrow"
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_search_result_navigates_to_local_event(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_search import SearchHit
    from perspective_meetings.calendar_sources import local_item
    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    day = date.today() + timedelta(days=3)
    store.add_event("Search target", day.isoformat(), "09:00", "10:00")
    item = local_item(store.list_events_range(day.isoformat(), day.isoformat())[0])
    hit = SearchHit(item, frozenset({"title"}), frozenset())
    monkeypatch.setattr("perspective_meetings.calendar_search_ui.open_search",
                        lambda *_args: hit)
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        assert dialog.view_date != day
        dialog.on_search_events(None)
        assert dialog.view_date == day
        assert dialog.events[dialog.agenda.GetSelection()]["id"] == item.event_id
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_recurring_icloud_search_result_is_read_only(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_search import SearchHit
    from perspective_meetings.calendar_sources import AgendaItem
    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    item = AgendaItem("iCloud", "occurrence", "Recurring target", date.today(),
                      date.today() + timedelta(days=1), {"read_only": True})
    hit = SearchHit(item, frozenset({"title"}), frozenset())
    monkeypatch.setattr("perspective_meetings.calendar_search_ui.open_search",
                        lambda *_args: hit)
    monkeypatch.setattr("perspective_meetings.icloud_agenda.details",
                        lambda *_args: pytest.fail("read-only occurrences are not fetched"))
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        dialog.on_search_events(None)
        lines = [dialog.details.GetItemText(row) for row in range(dialog.details.GetItemCount())]
        assert "Title: Recurring target" in lines
        assert "Repeats: Yes, read-only occurrence" in lines
        assert "Matched: title" in lines
        assert any("read-only" in line for line in lines)
        assert dialog.details.IsShown()
        assert dialog.source_choice.GetStringSelection() == "Local"
        assert dialog._pending_selection is None
        # Enter on a line cannot edit an event that is not in the agenda.
        dialog._activate_detail(0)
        assert "read-only" in dialog.status.GetValue()
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_explicit_refresh_reports_sources_without_moving_focus(tmp_path, monkeypatch, spoken):
    import wx

    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    moved = []
    monkeypatch.setattr(dialog.source_status, "SetFocus", lambda: moved.append(True))
    try:
        dialog.on_refresh(None)
        assert dialog.status.GetValue().startswith("Local: available")
        assert spoken[-1] == dialog.status.GetValue()
        assert not moved
        assert not dialog.source_status.IsShown()  # Shown only when a source has a problem.
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_embedded_calendar_leave_and_shutdown_without_window():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from perspective_meetings.calendar_ui import CalendarPanel

    status = Mock()
    executor = Mock()
    store = Mock()
    panel = SimpleNamespace(
        _closed=False, _remote_busy=True, status=status,
        _icloud_session=("account", "password"), _generation=4,
        _executors={"iCloud": executor}, store=store, _is_dialog=False,
    )
    assert not CalendarPanel.can_leave(panel)
    assert "Wait" in status.SetLabel.call_args.args[0]
    panel._remote_busy = False
    # Events are edited in a modal dialog, so there is never a draft to discard here.
    assert CalendarPanel.can_leave(panel)
    panel._close_session = lambda: CalendarPanel._close_session(panel)
    CalendarPanel.shutdown(panel)
    CalendarPanel.shutdown(panel)
    assert panel._closed and panel._icloud_session is None and panel._generation == 5
    executor.shutdown.assert_called_once_with(wait=False, cancel_futures=True)
    store.close.assert_not_called()
    assert CalendarPanel.can_leave(panel)
    future = Mock()
    CalendarPanel._remote_loaded(panel, "iCloud", 4, future)
    future.result.assert_not_called()


def test_calendar_types_and_modal_store_ownership_without_window(monkeypatch):
    from pathlib import Path

    import wx

    from perspective_meetings import calendar_ui

    assert issubclass(calendar_ui.CalendarPanel, wx.Panel)
    assert issubclass(calendar_ui.CalendarDialog, wx.Dialog)
    with pytest.raises(ValueError):
        calendar_ui.CalendarPanel(None, object(), initial_source="invalid")

    calls = []

    class Store:
        def __init__(self, path):
            calls.append(("open", path))

        def close(self):
            calls.append(("close",))

    class Dialog:
        def __init__(self, parent, store, **kwargs):
            calls.append(("dialog", parent, store, kwargs))

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            calls.append(("destroy",))

        def ShowModal(self):
            return wx.ID_CANCEL

    monkeypatch.setattr(calendar_ui, "CalendarStore", Store)
    monkeypatch.setattr(calendar_ui, "CalendarDialog", Dialog)
    path = Path("calendar.sqlite3")
    assert calendar_ui.open_calendar(None, path, initial_source="Combined") == wx.ID_CANCEL
    assert calls[0] == ("open", path)
    assert calls[1][3]["initial_source"] == "Combined"
    assert calls[1][3]["data_dir"] == Path(".")
    assert calls[1][3]["meeting_database"] == path
    assert calls[-2:] == [("destroy",), ("close",)]


def test_event_context_capabilities_respect_source_and_known_state():
    from types import SimpleNamespace

    from perspective_meetings.calendar_ui import _event_context_capabilities

    def capabilities(event, *, busy=False, data_dir="configured"):
        return _event_context_capabilities(event, data_dir=data_dir, busy=busy)

    local = {"id": "local", "meeting_link": "https://example.com/meeting"}
    assert capabilities(local) == (True, True)
    assert capabilities(local, busy=True) == (False, True)
    assert capabilities({"id": "other", "meeting_link": ""}) == (True, False)

    def remote(source, raw):
        return {"id": "remote", "_agenda_item": SimpleNamespace(source=source, raw=raw)}

    google = {"hangoutLink": "https://example.com/meeting"}
    assert capabilities(remote("Google", google)) == (True, True)
    assert capabilities(remote("Google", {**google, "recurringEventId": "series"})) == (False, True)
    assert capabilities(remote("Google", {**google, "status": "cancelled"})) == (False, True)
    assert capabilities(remote("Google", google), data_dir=None) == (False, True)
    conference = {"conferenceData": {"entryPoints": [
        {"entryPointType": "phone", "uri": "tel:+1-555-0100"},
        {"entryPointType": "video", "uri": "https://meet.google.com/abc-defg-hij"}]}}
    assert capabilities(remote("Google", conference)) == (True, True)
    assert capabilities(remote("iCloud", {})) == (True, False)
    assert capabilities(remote("iCloud", {"read_only": True})) == (False, False)
    outlook = {"isOnlineMeeting": True, "isCancelled": False,
               "onlineMeeting": {"joinUrl": "https://example.com/meeting"}}
    assert capabilities(remote("Outlook", outlook)) == (True, True)
    assert capabilities(remote("Outlook", {**outlook, "isAllDay": True})) == (False, True)
    assert capabilities(remote("Outlook", {**outlook, "isOrganizer": False})) == (False, True)
    assert capabilities(remote("Outlook", {**outlook, "isCancelled": True})) == (False, False)
    assert capabilities(remote("Unknown", google)) == (False, False)


def _menu_rows(menu):
    """Snapshot a menu (popup menus are destroyed after they close)."""
    from types import SimpleNamespace

    rows = {}
    for item in menu.GetMenuItems():
        if item.IsSeparator():
            continue
        submenu = item.GetSubMenu()
        rows.setdefault(item.GetItemLabelText(), SimpleNamespace(
            enabled=item.IsEnabled(), id=item.GetId(),
            submenu=None if submenu is None else [
                (entry.GetItemLabelText(), entry.IsChecked()) for entry in submenu.GetMenuItems()]))
        if submenu is not None:
            # Go, View and Accounts and data are submenus; list their items too.
            for label, row in _menu_rows(submenu).items():
                rows.setdefault(label, row)
    return rows


def _built(dialog):
    menu = dialog._build_actions_menu()
    try:
        return _menu_rows(menu)
    finally:
        menu.Destroy()


def test_event_actions_menu_is_shared_grouped_and_tracks_state(tmp_path, monkeypatch):
    import wx

    from perspective_meetings import features
    from perspective_meetings.calendar_sources import AgendaItem
    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    monkeypatch.setattr(features, "SHOW_GOOGLE_INTEGRATIONS", True)
    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    app = wx.App.Get() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    today = date.today()
    store.add_event("Linked", today.isoformat(), "09:00", "10:00",
                    meeting_link="https://example.com/meeting")
    store.add_event("Plain", today.isoformat(), "11:00", "12:00")
    monkeypatch.setattr(CalendarDialog, "_load_remote",
                        staticmethod(lambda *_args: pytest.fail("no remote loads")))
    dialog = CalendarDialog(None, store, data_dir=tmp_path,
                            meeting_database=tmp_path / "calendar.sqlite3")
    popups = []
    monkeypatch.setattr(dialog.agenda, "PopupMenu",
                        lambda menu, position: popups.append(
                            ("agenda", _menu_rows(menu), (position.x, position.y))))
    monkeypatch.setattr(dialog.actions_button, "PopupMenu",
                        lambda menu, position: popups.append(("button", _menu_rows(menu), None)))
    monkeypatch.setattr(dialog.details, "PopupMenu",
                        lambda menu, position: popups.append(("details", _menu_rows(menu), None)))
    calls = []
    try:
        # Groups appear in the spec's order, separated once each.
        groups = []
        for group, _label, _handler, _enabled, visible in dialog._event_actions():
            if visible and (not groups or groups[-1] != group):
                groups.append(group)
        assert groups == ["Event", "Go", "View", "Accounts and data"]
        # Shift+F10 / Applications key: no selection yet.
        dialog.on_actions_menu(wx.ContextMenuEvent(wx.wxEVT_CONTEXT_MENU, pos=wx.DefaultPosition),
                               dialog.agenda)
        where, rows, position = popups[-1]
        assert where == "agenda" and position == (0, 0)
        for label in ("Open details", "Edit event...", "Delete event...", "Join meeting"):
            assert not rows[label].enabled, label
        assert rows["New event..."].enabled
        for label in ("Jump by", "Calendar view", "Calendar source", "Sort by", "Sort order"):
            assert rows[label].submenu is not None, label
        assert "Show date" not in rows and "Save event" not in rows
        # The button opens the same menu.
        dialog.agenda.SetSelection(0)
        dialog.on_actions_menu(None, dialog.actions_button)
        where, rows, _ = popups[-1]
        assert where == "button"
        for label in ("Open details", "Edit event...", "Delete event...", "Join meeting"):
            assert rows[label].enabled, label
        assert rows["Google connection..."].enabled
        assert rows["Outlook event sync..."].enabled
        dialog.agenda.SetSelection(1)
        assert not _built(dialog)["Join meeting"].enabled
        # Busy remote work disables changes and account actions, not reading.
        dialog._remote_busy = True
        rows = _built(dialog)
        for label in ("Edit event...", "Delete event...", "Google connection...",
                      "Review Google write...", "Outlook event sync...",
                      "Restore local calendar..."):
            assert not rows[label].enabled, label
        assert rows["Open details"].enabled
        dialog._remote_busy = False
        # Read-only remote rows: open details yes, edit or delete no.
        dialog._remote_items["Google"] = [AgendaItem(
            "Google", "g", "Series", today, today + timedelta(days=1),
            {"recurringEventId": "s"})]
        dialog.source_choice.SetStringSelection("Google")
        dialog._render_agenda()
        dialog.agenda.SetSelection(0)
        rows = _built(dialog)
        assert rows["Open details"].enabled
        assert not rows["Edit event..."].enabled
        # Radio submenus apply immediately and reflect the current values.
        dialog.source_choice.SetStringSelection("Local")
        dialog.on_source_choice(None)
        submenu = _built(dialog)["Jump by"].submenu
        assert [label for label, _checked in submenu] == [
            "Current view", "Day", "Week", "Month", "Year", "Event"]
        assert submenu[0][1] and not any(checked for _label, checked in submenu[1:])
        labels, checked, select = dialog._choice_submenu("jump")
        select(labels.index("Week"))
        assert dialog.jump_unit == "Week" and "week" in dialog.status.GetValue()
        _labels, _checked, select = dialog._choice_submenu("order")
        select(1)
        assert dialog.view_preferences["descending"]
        labels, _checked, select = dialog._choice_submenu("view")
        select(labels.index("Agenda"))
        assert dialog.view_mode == "Agenda"
        # Each row is wired to its handler. (Processing a menu event on a detached
        # popup menu corrupts the heap on MSW, so call the table's handler instead.)
        monkeypatch.setattr(dialog, "on_backup", lambda _event: calls.append("backup"))
        handler = next(handler for _group, label, handler, _enabled, _visible
                       in dialog._event_actions() if label == "Back up local calendar...")
        handler(None)
        assert calls == ["backup"]
        # Details lines add line items, including Join and Copy for the link line.
        dialog.agenda.SetSelection(next(index for index, event in enumerate(dialog.events)
                                        if event.get("title") == "Linked"))
        dialog.on_details(None)
        link_row = next(row for row in range(dialog.details.GetItemCount())
                        if dialog.details.GetItemText(row).startswith("Meeting link"))
        dialog.details.Select(link_row)
        dialog.on_actions_menu(None, dialog.details)
        where, rows, _ = popups[-1]
        assert where == "details"
        assert {"Join meeting", "Copy link", "Copy line", "Open details"} <= set(rows)
    finally:
        dialog.Destroy()
        store.close()
        del app
