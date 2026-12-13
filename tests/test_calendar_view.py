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


def test_quick_local_event_dialog_hides_agenda_and_saves(tmp_path, monkeypatch):
    import wx

    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    app = wx.GetApp() or wx.App(False)
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    day = date(2027, 1, 4)
    dialog = CalendarDialog(None, store, meeting={"name": "Planning",
                                                 "url": "https://example.test/room"},
                            quick=True, initial_date=day)
    done = []
    monkeypatch.setattr(dialog, "EndModal", done.append)
    try:
        assert not dialog.agenda.IsShown()
        assert dialog.title_input.IsShown()
        assert dialog.title_input.GetValue() == "Planning"
        assert dialog.link_input.GetValue() == "https://example.test/room"
        assert dialog.date_input.GetValue() == dialog.date_format.format(day)
        dialog.start_input.SetValue("09:00")
        dialog.end_input.SetValue("10:00")
        dialog.on_save(None)
        assert done == [wx.ID_OK]
        events = store.list_events(day.isoformat())
        assert len(events) == 1
        assert events[0]["title"] == "Planning"
        assert events[0]["meeting_link"] == "https://example.test/room"
    finally:
        dialog.Destroy()
        store.close()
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
        dialog.sort_direction.SetSelection(1)
        dialog.on_sort_choice(None)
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
        assert reopened.sort_choice.GetStringSelection() == "Source"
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


def test_search_result_navigates_to_local_event_without_losing_cancelled_draft(tmp_path, monkeypatch):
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
        dialog.title_input.SetValue("Unsaved draft")
        monkeypatch.setattr(dialog, "_confirm_discard", lambda: False)
        dialog.on_search_events(None)
        assert dialog.title_input.GetValue() == "Unsaved draft"
        assert dialog.view_date != day
        monkeypatch.setattr(dialog, "_confirm_discard", lambda: True)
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
    messages = []

    class Details:
        def __init__(self, _parent, text):
            messages.append(text)
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            pass
        def ShowModal(self):
            return wx.ID_CLOSE

    monkeypatch.setattr("perspective_meetings.calendar_ui.EventDetailsDialog", Details)
    dialog = CalendarDialog(None, store, data_dir=tmp_path)
    try:
        dialog.on_search_events(None)
        assert "Recurring target" in messages[0]
        assert "read-only" in messages[0]
        assert dialog.source_choice.GetStringSelection() == "Local"
        assert dialog._pending_selection is None
    finally:
        dialog.Destroy()
        store.close()
        del app


def test_refresh_feedback_only_moves_focus_from_refresh_button(monkeypatch):
    from types import SimpleNamespace

    import wx

    from perspective_meetings.calendar_ui import CalendarDialog

    refresh = object()
    focused = []
    status = SimpleNamespace(SetFocus=lambda: focused.append("status"),
                             SetInsertionPoint=lambda position: focused.append(position))
    dialog = SimpleNamespace(refresh_button=refresh, source_status=status)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: refresh))
    CalendarDialog._focus_refresh_status(dialog)
    assert focused == ["status", 0]
    focused.clear()
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: object()))
    CalendarDialog._focus_refresh_status(dialog)
    assert focused == []


def test_embedded_calendar_leave_and_shutdown_without_window():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from perspective_meetings.calendar_ui import CalendarPanel

    status = Mock()
    confirm = Mock(return_value=False)
    executor = Mock()
    store = Mock()
    panel = SimpleNamespace(
        _closed=False, _remote_busy=True, status=status, _confirm_discard=confirm,
        _icloud_session=("account", "password"), _generation=4,
        _executors={"iCloud": executor}, store=store, _is_dialog=False,
        _form_values=Mock(return_value=("draft",)), form_baseline=("",), _clear_form=Mock(),
    )
    assert not CalendarPanel.can_leave(panel)
    confirm.assert_not_called()
    assert "Wait" in status.SetLabel.call_args.args[0]
    panel._remote_busy = False
    assert not CalendarPanel.can_leave(panel)
    panel._clear_form.assert_not_called()
    confirm.return_value = True
    assert CalendarPanel.can_leave(panel)
    panel._clear_form.assert_called_once_with()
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

    def capabilities(event, *, busy=False, dirty=False, data_dir="configured"):
        return _event_context_capabilities(
            event, data_dir=data_dir, busy=busy, editing_id="local", form_dirty=dirty,
        )

    local = {"id": "local", "meeting_link": "https://example.com/meeting"}
    assert capabilities(local) == (True, True)
    assert capabilities(local, dirty=True) == (True, False)
    assert capabilities(local, busy=True) == (False, True)
    assert capabilities({"id": "other", "meeting_link": ""}) == (True, False)

    def remote(source, raw):
        return {"id": "remote", "_agenda_item": SimpleNamespace(source=source, raw=raw)}

    google = {"hangoutLink": "https://example.com/meeting"}
    assert capabilities(remote("Google", google)) == (True, True)
    assert capabilities(remote("Google", {**google, "recurringEventId": "series"})) == (False, True)
    assert capabilities(remote("Google", {**google, "status": "cancelled"})) == (False, True)
    assert capabilities(remote("Google", google), data_dir=None) == (False, True)
    assert capabilities(remote("iCloud", {})) == (True, False)
    assert capabilities(remote("iCloud", {"read_only": True})) == (False, False)
    outlook = {"isOnlineMeeting": True, "isCancelled": False,
               "onlineMeeting": {"joinUrl": "https://example.com/meeting"}}
    assert capabilities(remote("Outlook", outlook)) == (True, True)
    assert capabilities(remote("Outlook", {**outlook, "isAllDay": True})) == (False, True)
    assert capabilities(remote("Outlook", {**outlook, "isOrganizer": False})) == (False, True)
    assert capabilities(remote("Outlook", {**outlook, "isCancelled": True})) == (False, False)
    assert capabilities(remote("Unknown", google)) == (False, False)


def test_agenda_context_menu_keyboard_mouse_and_capabilities(monkeypatch):
    from types import SimpleNamespace

    import wx

    from perspective_meetings.calendar_ui import CalendarPanel

    class Button:
        def __init__(self, *, shown=True, enabled=True):
            self.shown = shown
            self.enabled = enabled

        def IsShown(self):
            return self.shown

        def IsEnabled(self):
            return self.enabled

    class Menu:
        def __init__(self):
            self.items = {}
            self.submenus = {}
            self.destroyed = False

        def Append(self, _id, label):
            item = SimpleNamespace(enabled=None, handler=None, checked=False)
            item.Enable = lambda enabled: setattr(item, "enabled", enabled)
            item.Check = lambda checked: setattr(item, "checked", checked)
            self.items[label] = item
            return item

        AppendRadioItem = Append

        def AppendSubMenu(self, submenu, label):
            self.submenus[label] = submenu

        def AppendSeparator(self):
            pass

        def Bind(self, _event, handler, item):
            item.handler = handler

        def Destroy(self):
            self.destroyed = True

    class Choice(Button):
        def __init__(self, values):
            super().__init__()
            self.values = values
            self.selection = 0

        def GetCount(self):
            return len(self.values)

        def GetString(self, index):
            return self.values[index]

        def GetSelection(self):
            return self.selection

        def SetSelection(self, index):
            self.selection = index

    class Agenda:
        def __init__(self):
            self.selection = 0
            self.menus = []

        def GetSelection(self):
            return self.selection

        def SetSelection(self, selection):
            self.selection = selection

        def ScreenToClient(self, position):
            return position

        def HitTest(self, _position):
            return 1, 0

        def GetItemRect(self, index):
            assert index == self.selection
            return SimpleNamespace(x=4, y=10, height=20)

        def PopupMenu(self, menu, position):
            self.menus.append((menu, position))

    monkeypatch.setattr(wx, "Menu", Menu)
    agenda = Agenda()
    panel = SimpleNamespace(
        agenda=agenda, events=[{"id": "1", "meeting_link": "https://example.com/meeting"},
                               {"id": "2", "meeting_link": ""}],
        _remote_busy=False, data_dir="configured", editing_id=None,
    )
    button_names = [
        "new", "details", "edit", "delete", "join", "save", "previous", "next", "today",
        "go_to_date", "search", "recurring", "refresh", "columns", "backup", "restore",
        "google_settings", "google_review", "google_sync", "outlook_sync",
    ]
    for name in button_names:
        setattr(panel, name + "_button", Button())
    panel.google_settings_button.shown = False
    panel.outlook_sync_button.enabled = False
    handler_names = [
        "new", "details", "edit", "delete", "join", "save", "previous", "next", "today",
        "go_to_date", "previous_event", "next_event", "search_events", "recurring_events",
        "refresh", "columns", "backup", "restore", "google_settings", "google_review",
        "google_title_sync", "outlook_sync",
    ]
    calls = []
    for name in handler_names:
        setattr(panel, "on_" + name, lambda _event, name=name: calls.append(name))
    for name in ("view_choice", "jump_choice", "source_choice", "sort_choice", "sort_direction"):
        setattr(panel, name, Choice(["First", "Second"]))
    for name in ("view_choice", "source_choice", "sort_choice"):
        setattr(panel, "on_" + name, lambda _event, name=name: calls.append(name))
    panel._select_context_choice = lambda choice, index, handler: (
        CalendarPanel._select_context_choice(panel, choice, index, handler)
    )

    event = SimpleNamespace(GetPosition=lambda: wx.DefaultPosition)
    CalendarPanel.on_agenda_context(panel, event)
    menu, position = agenda.menus[-1]
    assert agenda.selection == 0
    assert (position.x, position.y) == (4, 30)
    assert menu.items["Join selected event"].enabled
    assert not menu.items["Outlook event sync..."].enabled
    assert "Google connection..." not in menu.items
    menu.items["Delete selected"].handler(None)
    assert calls == ["delete"]
    source = menu.submenus["Calendar source"]
    assert source.items["First"].checked
    source.items["Second"].handler(None)
    assert panel.source_choice.GetSelection() == 1
    assert calls == ["delete", "source_choice"]
    assert menu.destroyed

    panel._remote_busy = True
    panel.edit_button.enabled = panel.delete_button.enabled = False
    event.GetPosition = lambda: wx.Point(20, 40)
    CalendarPanel.on_agenda_context(panel, event)
    menu, position = agenda.menus[-1]
    assert agenda.selection == 1
    assert (position.x, position.y) == (20, 40)
    assert not menu.items["Edit selected"].enabled
    assert not menu.items["Delete selected"].enabled
    assert not menu.items["Join selected event"].enabled
    assert not menu.items["Review Google write..."].enabled

    agenda.selection = wx.NOT_FOUND
    CalendarPanel.on_agenda_context(panel, None)
    menu, position = agenda.menus[-1]
    assert not menu.items["Event details..."].enabled
    assert not menu.items["Join selected event"].enabled
    assert menu.items["New event"].enabled
    assert (position.x, position.y) == (0, 0)
