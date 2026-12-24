import json
import sys
from concurrent.futures import Future
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")

wx = pytest.importorskip("wx")

from perspective_meetings.app import (
    WHATS_NEW,
    FolderDialog,
    MainFrame,
    MeetingDialog,
    Palette,
    PreferencesDialog,
)
from perspective_meetings.library import Library
from perspective_meetings.settings import Preferences, load_preferences


@pytest.fixture
def frame():
    app = wx.GetApp() or wx.App(False)
    library = Library(":memory:")
    folder = library.add_folder("Work")
    library.add_meeting("Standup", "https://example.org/room?pwd=sample", folder)
    window = MainFrame(library)
    yield window
    window.Close()
    app.ProcessPendingEvents()


def test_search_location_and_palette_share_commands(frame):
    assert frame.list.GetString(0) == "Standup — Work"
    frame.search.SetValue("work")
    assert frame.list.GetCount() == 1
    frame.search.SetValue("sample")
    assert frame.list.GetCount() == 0
    frame.search.SetValue("")
    with Palette(frame) as palette:
        palette.search.SetValue("ctrl+j")
        assert [command.title for command in palette.filtered] == ["Join Meeting"]
        assert palette.filtered[0] in [command for _, command in frame.menu_items]
    frame.select_location("trash")
    with Palette(frame) as palette:
        palette.search.SetValue("join meeting")
        assert palette.filtered[0].reason() == "Select a meeting first."


def test_meeting_context_menu_includes_scheduling_and_export(monkeypatch):
    class Item:
        def Enable(self, enabled):
            self.enabled = enabled

    class Menu:
        def __init__(self):
            self.items = {}
            self.handlers = {}

        def Append(self, _id, title):
            item = Item()
            self.items[title] = item
            return item

        def Bind(self, _event, handler, item):
            self.handlers[item] = handler

        def Destroy(self):
            pass

    titles = [
        "New Meeting", "Edit Meeting", "Join Meeting", "Export Calendar Event (.ics)",
        "Export Selected Meeting", "Create Local Calendar Event from Selected Meeting",
        "Create iCloud Calendar Event from Selected Meeting", "Unrelated",
    ]
    commands = [
        SimpleNamespace(title=title, reason=lambda title=title: (
            "Select a meeting first." if title == "Join Meeting" else ""))
        for title in titles
    ]
    menus, executed = [], []
    frame = SimpleNamespace(commands=commands, PopupMenu=menus.append, execute=executed.append)
    monkeypatch.setattr(wx, "Menu", Menu)
    MainFrame.context_menu(frame, None)
    menu = menus[0]
    assert set(menu.items) == set(titles) - {"Unrelated"}
    assert not menu.items["Join Meeting"].enabled
    item = menu.items["Create iCloud Calendar Event from Selected Meeting"]
    assert item.enabled
    menu.handlers[item](None)
    assert executed == [commands[-2]]


def test_meeting_mouse_context_selects_clicked_item(monkeypatch):
    class Menu:
        def Append(self, _id, _title):
            return SimpleNamespace(Enable=lambda _enabled: None)

        def Bind(self, *_args):
            pass

        def Destroy(self):
            pass

    calls = []
    selected = SimpleNamespace(ScreenToClient=lambda point: point,
                               HitTest=lambda point: 2,
                               SetSelection=lambda index: calls.append(index))
    frame = SimpleNamespace(
        list=selected, commands=[],
        on_meeting_selected=lambda _event: calls.append("updated"),
        PopupMenu=lambda _menu: calls.append("menu"),
    )
    event = SimpleNamespace(GetPosition=lambda: wx.Point(10, 10))
    monkeypatch.setattr(wx, "Menu", Menu)
    MainFrame.context_menu(frame, event)
    assert calls == [2, "updated", "menu"]


def test_switch_view_keeps_current_view_when_leave_is_refused():
    current = SimpleNamespace(can_leave=lambda: False, Hide=lambda: pytest.fail("hidden"))
    frame = SimpleNamespace(
        current_view="events", view_panels={"events": current, "meetings": object()},
        _contacts_view_account=lambda: pytest.fail("unexpected sign-in"),
    )
    assert not MainFrame.switch_view(frame, "meetings")
    assert frame.current_view == "events"


def test_refresh_targets_current_view():
    calls = []
    contacts = SimpleNamespace(
        book=None,
        on_find_books=lambda _event: calls.append("find books"),
        on_refresh=lambda _event: calls.append("contacts"),
    )
    frame = SimpleNamespace(
        current_view="meetings",
        reload=lambda: calls.append("meetings"),
        folder_sync=SimpleNamespace(reason=lambda: "Not configured"),
        view_panels={
            "events": SimpleNamespace(on_refresh=lambda _event: calls.append("events")),
            "contacts": contacts,
        },
    )
    MainFrame.refresh_current_view(frame)
    frame.current_view = "events"
    MainFrame.refresh_current_view(frame)
    frame.current_view = "contacts"
    MainFrame.refresh_current_view(frame)
    contacts.book = object()
    MainFrame.refresh_current_view(frame)
    assert calls == ["meetings", "events", "find books", "contacts"]


def test_refresh_requests_sync_when_configured():
    calls = []
    frame = SimpleNamespace(
        current_view="meetings",
        reload=lambda: calls.append("refresh"),
        folder_sync=SimpleNamespace(
            reason=lambda: "", sync_now=lambda: calls.append("sync")
        ),
    )
    MainFrame.refresh_current_view(frame)
    assert calls == ["refresh", "sync"]


def test_switch_view_activates_and_focuses_target():
    calls = []
    current = SimpleNamespace(Hide=lambda: calls.append("hide meetings"))
    target = SimpleNamespace(Show=lambda: calls.append("show events"),
                             agenda_date=SimpleNamespace(SetFocus=lambda: calls.append("focus")))
    frame = SimpleNamespace(
        current_view="meetings", view_panels={"meetings": current},
        _create_view=lambda view, account: target,
        view_sizer=SimpleNamespace(Add=lambda *_args: calls.append("add events")),
        Layout=lambda: calls.append("layout"),
        SetTitle=lambda title: calls.append(title),
    )
    assert MainFrame.switch_view(frame, "events")
    assert frame.current_view == "events" and frame.view_panels["events"] is target
    assert calls == ["add events", "hide meetings", "show events", "layout",
                     "Events - Perspective Meetings", "focus"]


def test_checked_view_command_reports_current_state():
    bindings = []
    menu = SimpleNamespace(Append=lambda *_args, **_kwargs: object())
    frame = SimpleNamespace(commands=[], menu_items=[],
                            Bind=lambda event, handler, item: bindings.append(handler),
                            execute=lambda _command: None)
    selected = [True]
    MainFrame.register(frame, menu, "Events View", "Events", lambda: None,
                       checked=lambda: selected[0])
    states = []
    event = SimpleNamespace(Enable=lambda enabled: states.append(("enabled", enabled)),
                            Check=lambda checked: states.append(("checked", checked)))
    bindings[-1](event)
    selected[0] = False
    bindings[-1](event)
    assert states == [("enabled", True), ("checked", True),
                      ("enabled", True), ("checked", False)]


def test_close_refuses_to_discard_unsaved_view():
    events = []
    panel = SimpleNamespace(can_leave=lambda: False, shutdown=lambda: events.append("shutdown"))
    frame = SimpleNamespace(view_panels={"events": panel})
    event = SimpleNamespace(CanVeto=lambda: True, Veto=lambda: events.append("veto"))
    MainFrame.on_close(frame, event)
    assert events == ["veto"]


def test_forced_close_waits_to_release_busy_contacts_client():
    events = []
    future = Future()
    assert future.set_running_or_notify_cancel()
    panel = SimpleNamespace(future=future, shutdown=lambda: events.append("shutdown"))
    frame = SimpleNamespace(
        view_panels={"contacts": panel}, calendar_view_store=None,
        contacts_view_client=SimpleNamespace(close=lambda: events.append("client closed")),
        tray=None, reminder_scheduler=None,
        folder_sync=SimpleNamespace(close=lambda: events.append("sync closed")),
        close_icloud_session=lambda: None,
        library=SimpleNamespace(close=lambda: events.append("library closed")),
    )
    event = SimpleNamespace(CanVeto=lambda: False, Skip=lambda: events.append("skip"))
    MainFrame.on_close(frame, event)
    assert events == ["sync closed", "shutdown", "library closed", "skip"]
    future.set_result(None)
    assert events[-1] == "client closed"


def test_main_window_switches_real_calendar_and_contacts_views(tmp_path, monkeypatch):
    import time

    from perspective_meetings import icloud_account, icloud_calendar, icloud_contacts_ui

    app = wx.GetApp() or wx.App(False)
    closed = []
    client = SimpleNamespace(close=lambda: closed.append(True), session=object())
    created_on = []

    class Backend:
        ContactsError = type("ContactsError", (Exception,), {})
        ContactsConflict = type("ContactsConflict", (ContactsError,), {})

        @staticmethod
        def discover_books(lazy):
            # Like the real backend, use the client; it is created on this worker thread.
            assert lazy.session is client.session
            import threading
            created_on.append(threading.current_thread() is threading.main_thread())
            return []

    panel_type = icloud_contacts_ui.ContactsPanel
    monkeypatch.setattr(icloud_account, "account_for_window",
                        lambda _parent: {"email": "person@example.test", "password": "saved"})
    monkeypatch.setattr(icloud_calendar, "create_client", lambda *_args: client)
    monkeypatch.setattr(icloud_contacts_ui, "ContactsPanel",
                        lambda parent, active: panel_type(parent, active, backend=Backend()))
    frame = MainFrame(Library(":memory:"), tmp_path / "meetings.sqlite3")

    def assert_checked(current):
        for item, command in frame.menu_items:
            if command.title in ("Meetings View", "Events View", "iCloud Contacts View"):
                event = wx.UpdateUIEvent(item.GetId())
                assert frame.GetEventHandler().ProcessEvent(event)
                assert event.GetSetChecked()
                assert event.GetChecked() == (command.title == current)

    try:
        frame.Show()
        assert_checked("Meetings View")
        assert frame.switch_view("events")
        assert frame.current_view == "events" and frame.view_panels["events"].IsShown()
        assert not frame.meetings_panel.IsShown()
        assert_checked("Events View")
        assert frame.switch_view("contacts")
        deadline = time.monotonic() + 5
        while frame.view_panels["contacts"].future is not None and time.monotonic() < deadline:
            app.Yield()
            time.sleep(0.01)
        assert frame.view_panels["contacts"].future is None
        assert frame.current_view == "contacts" and frame.view_panels["contacts"].IsShown()
        assert_checked("iCloud Contacts View")
        assert frame.switch_view("meetings")
        assert frame.meetings_panel.IsShown()
    finally:
        frame.Close()
        app.ProcessPendingEvents()
    assert closed == [True]
    assert created_on == [False]  # the iCloud client is never built on the UI thread


def test_escape_clears_search_without_consuming_other_keys(frame):
    class Key:
        def __init__(self, code, modifiers=wx.MOD_NONE):
            self.code = code
            self.modifiers = modifiers
            self.skipped = False

        def GetKeyCode(self):
            return self.code

        def GetModifiers(self):
            return self.modifiers

        def Skip(self):
            self.skipped = True

    frame.search.SetValue("no matching meeting")
    modified = Key(wx.WXK_ESCAPE, wx.MOD_CONTROL)
    frame.on_search_key(modified)
    assert modified.skipped
    assert frame.search.GetValue() == "no matching meeting"
    escape = Key(wx.WXK_ESCAPE)
    frame.on_search_key(escape)
    assert not escape.skipped
    assert frame.search.GetValue() == ""
    assert frame.list.GetCount() == 1
    empty = Key(wx.WXK_ESCAPE)
    frame.on_search_key(empty)
    assert empty.skipped


def test_meeting_selection_is_remembered_per_location_and_through_filters(frame):
    work = frame.library.list_folders()[0]["id"]
    selected_id = frame.library.add_meeting("Zulu", "https://example.org", work)
    other = frame.library.add_folder("Other")
    other_id = frame.library.add_meeting("Other meeting", "https://example.org", other)
    frame.reload()
    frame.select_location(work)
    frame.list.SetSelection(next(i for i, record in enumerate(frame.records)
                                 if record["id"] == selected_id))
    frame.list.GetEventHandler().ProcessEvent(
        wx.CommandEvent(wx.wxEVT_LISTBOX, frame.list.GetId())
    )
    frame.select_location(other)
    assert frame.selected()["id"] == other_id
    frame.select_location(work)
    assert frame.selected()["id"] == selected_id
    frame.search.SetValue("Standup")
    assert frame.selected()["id"] != selected_id
    frame.search.SetValue("")
    assert frame.selected()["id"] == selected_id
    frame.library.delete_meeting(selected_id)
    frame.refresh()
    assert frame.selected()["name"] == "Standup"
    frame.select_location(other)
    frame.select_location(work)
    assert frame.selected()["name"] == "Standup"


def test_native_menu_items_have_unique_mnemonics_per_menu(frame):
    bar = frame.GetMenuBar()
    for menu_index in range(bar.GetMenuCount()):
        menu = bar.GetMenu(menu_index)
        used = set()
        for item in menu.GetMenuItems():
            if item.IsSeparator():
                continue
            label = item.GetItemLabel().split("\t", 1)[0]
            markers = []
            index = 0
            while index < len(label):
                if label[index] == "&":
                    if index + 1 < len(label) and label[index + 1] == "&":
                        index += 2
                        continue
                    if index + 1 < len(label):
                        markers.append(label[index + 1].casefold())
                        index += 2
                        continue
                index += 1
            assert len(markers) == 1, f"{label!r} should have one mnemonic"
            assert markers[0] not in used, f"{label!r} repeats a menu mnemonic"
            used.add(markers[0])


def test_main_window_control_mnemonics_do_not_conflict_with_menu_bar(frame):
    bar = frame.GetMenuBar()
    labels = [bar.GetMenuLabel(index) for index in range(bar.GetMenuCount())]
    panel = next(child for child in frame.GetChildren() if isinstance(child, wx.Panel))
    labels.extend(child.GetLabel() for child in panel.GetChildren()
                  if isinstance(child, (wx.StaticText, wx.Button)))
    keys = [label[label.index("&") + 1].casefold() for label in labels if "&" in label]
    assert len(keys) == len(set(keys))
    assert bar.GetMenuLabel(0) == "&File"


def test_update_check_and_releases_page_are_distinct_palette_commands(frame):
    update = next(command for command in frame.commands
                  if command.title == "Check for Updates")
    releases = next(command for command in frame.commands
                    if command.title == "Open Project Releases Page")
    assert update is not releases

    with Palette(frame) as palette:
        palette.search.SetValue("updates")
        assert [command for command in palette.filtered if command is update] == [update]
        palette.search.SetValue("releases")
        assert releases in palette.filtered
        assert update not in palette.filtered


def test_support_email_is_the_only_support_command(frame, monkeypatch):
    from perspective_meetings import support_ui

    opened = []
    monkeypatch.setattr(support_ui, "open_support", opened.append)
    support = next(command for command in frame.commands
                   if command.title == "Get Help from Support")
    assert support.shortcut == "Ctrl+Alt+F2"
    assert not any(command.title == "Report a Problem" for command in frame.commands)
    frame.execute(support)
    assert opened == [frame]


def test_whats_new_is_an_offline_help_command_and_appears_in_palette(frame, monkeypatch):
    command = next(command for command in frame.commands if command.title == "What's New")
    with Palette(frame) as palette:
        palette.search.SetValue("what's new")
        assert command in palette.filtered

    shown = []

    def show_modal(dialog):
        body = next(child.GetValue() for child in dialog.GetChildren()
                    if isinstance(child, wx.TextCtrl))
        shown.append((dialog.GetTitle(), body))
        return wx.ID_OK

    monkeypatch.setattr(wx.Dialog, "ShowModal", show_modal)
    frame.execute(command)
    assert shown == [("What's New", WHATS_NEW)]
    assert "Windows meeting-folder sync" in shown[0][1]
    assert "Meeting-folder sync is not a backup" in shown[0][1]


def test_about_credits_partnership_and_links_require_confirmation(frame, monkeypatch):
    dialogs = []
    messages = []
    opened = []
    answers = iter([wx.NO, wx.YES, wx.YES, wx.OK])
    monkeypatch.setattr(wx, "MessageBox", lambda *args: messages.append(args) or next(answers))
    monkeypatch.setattr(wx, "LaunchDefaultBrowser",
                        lambda url: opened.append(url) or len(opened) == 1)

    def show_modal(dialog):
        body = next(child for child in dialog.GetChildren() if isinstance(child, wx.TextCtrl))
        assert not body.IsEditable()
        assert "Perspective Meetings for Windows 2.1.1" in body.GetValue()
        assert "partnership with Techopolis" in body.GetValue()
        assert "Michael Doise" in body.GetValue()
        assert "Taylor Arndt" in body.GetValue()
        assert "Michael Babcock" in body.GetValue()
        assert "Copyright (c) 2026 Community Access and Techopolis" in body.GetValue()
        assert "MIT License" in body.GetValue()
        assert "recurring-ical-events and x-wr-timezone" in body.GetValue()
        assert "GNU LGPL version 3 or later" in body.GetValue()
        assert "QUILL Tasks" in body.GetValue()
        buttons = {child.GetLabel(): child for child in dialog.GetChildren()
                   if isinstance(child, wx.Button)}
        dialogs.append(set(buttons))
        for label in ("Open &Techopolis website...", "Open &Techopolis website...",
                      "Open Perspective &Connect information..."):
            button = buttons[label]
            button.GetEventHandler().ProcessEvent(wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId()))
        return wx.ID_CLOSE

    monkeypatch.setattr(wx.Dialog, "ShowModal", show_modal)
    frame.about()
    assert "Open Apple source &repository..." in dialogs[0]
    assert "Open Perspective &apps..." in dialogs[0]
    assert "Open &QUILL project..." in dialogs[0]
    assert "Open Privacy Polic&y..." in dialogs[0]
    assert "Open Perspective Meetings &homepage..." in dialogs[0]
    assert opened == ["https://techopolis.app/", "https://www.perspectiveconnect.com/"]
    assert messages[-1][1] == "Could not open website"


def test_details_does_not_join_and_join_is_explicit(frame, monkeypatch):
    opened = []
    messages = []
    monkeypatch.setattr("perspective_meetings.app.os.startfile", opened.append)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args))
    frame.details()
    assert opened == []
    assert "Standup" in messages[0][0]
    frame.join()
    assert opened == ["https://example.org/room?pwd=sample"]


def test_meeting_type_updates_from_link_and_appears_in_details(frame, monkeypatch):
    with MeetingDialog(frame) as dialog:
        assert dialog.provider.GetValue() == "Not detected"
        dialog.url.SetValue("https://meet.google.com/abc-defg-hij?authuser=1")
        assert dialog.provider.GetValue() == "Google Meet"
        dialog.url.SetValue("https://example.org/room")
        assert dialog.provider.GetValue() == "Other"
        dialog.url.SetValue("invalid")
        assert dialog.provider.GetValue() == "Not detected"

    record = frame.selected()
    frame.library.edit_meeting(record["id"], record["name"],
                               "https://facetime.apple.com/join#private", record["folder_id"])
    frame.reload()
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args))
    frame.details()
    assert "Meeting type: FaceTime" in messages[0][0]


def test_join_rechecks_that_meeting_is_not_in_trash(frame, monkeypatch):
    opened = []
    messages = []
    monkeypatch.setattr("perspective_meetings.app.os.startfile", opened.append)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args))
    frame.library.delete_meeting(frame.selected()["id"])
    frame.join()
    assert not opened
    assert "deleted" in messages[0][0]


def test_join_uses_current_link_not_stale_selection(frame, monkeypatch):
    opened = []
    monkeypatch.setattr("perspective_meetings.app.os.startfile", opened.append)
    record = frame.selected()
    frame.library.edit_meeting(record["id"], record["name"], "https://example.org/new",
                               record["folder_id"])
    frame.join()
    assert opened == ["https://example.org/new"]


def test_calendar_command_uses_the_local_database_location(frame, monkeypatch):
    calls = []
    monkeypatch.setattr(frame, "switch_view", lambda view: calls.append(view))
    frame.database_path = Path("example.sqlite3")
    command = next(command for command in frame.commands if command.title == "Open Calendar")
    frame.execute(command)
    assert calls == ["events"]


def test_remote_calendar_commands_are_hidden_in_release(frame, monkeypatch):
    from perspective_meetings import features

    frame.database_path = Path("example.sqlite3")
    assert not {"Google Calendar", "Outlook Calendar"} & {command.title for command in frame.commands}
    module = ModuleType("perspective_meetings.google_ui")
    calls = []
    module.open_google = lambda parent, data_dir: calls.append((parent, data_dir))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    with pytest.raises(ValueError, match="unavailable"):
        frame.open_google()
    monkeypatch.setattr(features, "SHOW_GOOGLE_INTEGRATIONS", True)
    frame.open_google()
    assert calls == [(frame, Path("."))]


def test_icloud_command_opens_session(frame, monkeypatch):
    calls = []
    module = ModuleType("perspective_meetings.icloud_ui")
    module.open_icloud = lambda parent: calls.append(parent)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    command = next(command for command in frame.commands if command.title == "iCloud Calendar")
    item = next(item for item, registered in frame.menu_items if registered is command)
    assert "Experimental" not in item.GetItemLabel()
    frame.execute(command)
    assert calls == [frame]


def test_icloud_contacts_menu_opens_independent_session(frame, monkeypatch):
    calls = []
    monkeypatch.setattr(frame, "switch_view", lambda view: calls.append(view))
    command = next(command for command in frame.commands if command.title == "iCloud Contacts View")
    frame.execute(command)
    assert calls == ["contacts"]
    assert not any("ont" in frame.GetMenuBar().GetMenuLabel(index).casefold()
               for index in range(frame.GetMenuBar().GetMenuCount()))


@pytest.mark.parametrize("source", ["Local", "iCloud", "Combined"])
def test_view_menu_opens_requested_calendar_source(frame, monkeypatch, source):
    calls = []
    choice = SimpleNamespace(SetStringSelection=lambda value: calls.append(value))
    panel = SimpleNamespace(source_choice=choice, on_source_choice=lambda _event: calls.append("refresh"))
    frame.view_panels["events"] = panel
    monkeypatch.setattr(frame, "switch_view", lambda view: calls.append(view) or True)
    frame.database_path = Path("calendar.sqlite3")
    command = next(command for command in frame.commands
                   if command.title == f"Show {source} Calendar")
    frame.execute(command)
    assert calls == ["events", source, "refresh"]
    del frame.view_panels["events"]


def test_icloud_meeting_command_prefills_fresh_meeting_without_sending(frame, monkeypatch):
    calls = []
    module = ModuleType("perspective_meetings.icloud_ui")
    module.open_icloud = lambda parent, meeting: calls.append((parent, meeting))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    selected = frame.selected()
    frame.library.edit_meeting(selected["id"], "Updated", "https://example.org/new",
                               selected["folder_id"])
    command = next(command for command in frame.commands
                   if command.title == "Create iCloud Calendar Event from Selected Meeting")
    frame.execute(command)
    assert calls == [(frame, {"name": "Updated", "url": "https://example.org/new"})]
    frame.search.SetValue("no meeting matches this")
    assert command.reason()


@pytest.mark.parametrize(("enabled", "connected"), [(False, True), (True, False), (True, True)])
def test_new_meeting_opens_draft_only_with_enabled_verified_session(
        frame, monkeypatch, enabled, connected):
    class NewMeeting:
        def __init__(self, parent):
            self.parent = parent
            self.saved_id = None

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def ShowModal(self):
            self.saved_id = self.parent.library.add_meeting("New meeting", "https://example.org/new")
            return wx.ID_OK

    calls = []
    module = ModuleType("perspective_meetings.icloud_ui")
    module.open_icloud = lambda parent, meeting: calls.append((parent, meeting))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr("perspective_meetings.app.MeetingDialog", NewMeeting)
    frame.preferences = Preferences(icloud_draft_after_meeting=enabled)
    if connected:
        frame.icloud_calendar_session = SimpleNamespace(close=lambda: None)
    frame.new_meeting()
    assert calls == ([(frame, {"name": "New meeting", "url": "https://example.org/new"})]
                     if enabled and connected else [])
    assert any(item["name"] == "New meeting" for item in frame.library.list_meetings())


def _invitation_meeting_dialog(occurrence, repeat, link="https://zoom.us/j/1?pwd=SECRET",
                               saved_link=None):
    class NewMeeting:
        def __init__(self, parent):
            self.parent = parent
            self.saved_id = None
            self.invitation_used = True
            self.invitation_occurrence = occurrence
            self.invitation_repeat = repeat
            self.invitation_link = link

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def ShowModal(self):
            self.saved_id = self.parent.library.add_meeting("Team Sync", saved_link or link)
            return wx.ID_OK

    return NewMeeting


def _local_event_harness(frame, monkeypatch, answers, *, icloud=False):
    events = []
    calendar = ModuleType("perspective_meetings.calendar_ui")
    calendar.open_calendar = (lambda parent, database_path, meeting=None, *, quick=False:
                              events.append(("calendar", parent, database_path, meeting, quick)))
    monkeypatch.setitem(sys.modules, calendar.__name__, calendar)
    icloud_module = ModuleType("perspective_meetings.icloud_ui")
    icloud_module.open_icloud = (lambda parent, meeting, **kwargs:
                                 events.append(("icloud", meeting)))
    monkeypatch.setitem(sys.modules, icloud_module.__name__, icloud_module)
    answers = iter(answers)

    def message_box(message, caption, style, parent):
        events.append(("ask", message, caption, style, parent))
        return next(answers)

    monkeypatch.setattr(wx, "MessageBox", message_box)
    monkeypatch.setattr(frame.list, "SetFocus", lambda: events.append(("focus", "list")))
    frame.database_path = Path("example.sqlite3")
    frame.preferences = Preferences(icloud_draft_after_meeting=icloud)
    if icloud:
        frame.icloud_calendar_session = SimpleNamespace(close=lambda: None)
    return events


def test_new_meeting_from_invitation_asks_then_opens_local_event_before_icloud(
        frame, monkeypatch):
    from datetime import date, datetime

    from perspective_meetings.invitation import Occurrence, Repeat

    occurrence = Occurrence(datetime(2027, 1, 13, 9, 0), None)
    repeat = Repeat("daily", 1, count=365)
    monkeypatch.setattr("perspective_meetings.app.MeetingDialog",
                        _invitation_meeting_dialog(occurrence, repeat))
    events = _local_event_harness(frame, monkeypatch, [wx.YES, wx.NO], icloud=True)
    frame.new_meeting()

    assert [event[0] for event in events] == ["ask", "calendar", "focus", "ask"]
    _kind, message, caption, style, parent = events[0]
    assert message == (
        "Create a local Calendar event for Team Sync on Wednesday, January 13, 2027 at "
        "9:00 AM (the invitation's time zone is unknown), repeating every day, 365 "
        "occurrences? You can review it before saving.")
    assert caption == "Create local Calendar event?"
    assert style & wx.NO_DEFAULT and style & wx.YES_NO
    assert parent is frame
    assert "zoom" not in message and "SECRET" not in message
    _kind, parent, database_path, meeting, quick = events[1]
    assert parent is frame and database_path == Path("example.sqlite3") and quick is True
    assert meeting == {"name": "Team Sync", "url": "https://zoom.us/j/1?pwd=SECRET",
                       "occurrence": occurrence, "repeat": repeat}
    # The existing iCloud draft question follows, unchanged.
    assert events[3][2] == "Open iCloud draft?"
    assert date(2027, 1, 13) == meeting["occurrence"].start.date()


def test_new_meeting_local_event_converts_known_zone_and_no_keeps_icloud_flow(
        frame, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from perspective_meetings.invitation import Occurrence

    occurrence = Occurrence(datetime(2027, 1, 13, 9, 0), "America/New_York")
    monkeypatch.setattr("perspective_meetings.app.MeetingDialog",
                        _invitation_meeting_dialog(occurrence, None))
    events = _local_event_harness(frame, monkeypatch, [wx.NO, wx.YES], icloud=True)
    frame.new_meeting()

    assert [event[0] for event in events] == ["ask", "focus", "ask", "icloud"]
    local = datetime(2027, 1, 13, 9, 0, tzinfo=ZoneInfo("America/New_York")).astimezone()
    assert (f"{local:%B} {local.day}, {local.year} at "
            + local.strftime("%I:%M %p").lstrip("0") + " your time?") in events[0][1]
    assert "repeating" not in events[0][1]
    assert events[3][1]["occurrence"] == occurrence


def test_new_meeting_local_event_prefill_is_timezone_aware(frame, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from perspective_meetings.invitation import Occurrence

    occurrence = Occurrence(datetime(2027, 1, 13, 9, 0), "Europe/London")
    monkeypatch.setattr("perspective_meetings.app.MeetingDialog",
                        _invitation_meeting_dialog(occurrence, None))
    events = _local_event_harness(frame, monkeypatch, [wx.YES])
    frame.new_meeting()
    passed = events[1][3]["occurrence"]
    assert passed.zone == "Europe/London"
    assert passed.start == datetime(2027, 1, 13, 9, 0, tzinfo=ZoneInfo("Europe/London"))


@pytest.mark.parametrize("case", ["no occurrence", "link changed", "no storage"])
def test_new_meeting_does_not_ask_for_local_event(frame, monkeypatch, case):
    from datetime import datetime

    from perspective_meetings.invitation import Occurrence

    occurrence = None if case == "no occurrence" else Occurrence(datetime(2027, 1, 13, 9, 0), None)
    monkeypatch.setattr(
        "perspective_meetings.app.MeetingDialog",
        _invitation_meeting_dialog(occurrence, None, saved_link=(
            "https://zoom.us/j/2" if case == "link changed" else None)))
    events = _local_event_harness(frame, monkeypatch, [])
    if case == "no storage":
        frame.database_path = None
    frame.new_meeting()
    assert events == []


def test_meeting_buttons_follow_selection_and_filter(frame):
    frame.search.SetValue("no meeting matches this")
    assert not frame.action_buttons["details"].IsEnabled()
    assert not frame.action_buttons["join"].IsEnabled()
    frame.search.SetValue("")
    assert frame.action_buttons["details"].IsEnabled()
    assert frame.action_buttons["join"].IsEnabled()


def test_schedule_selected_meeting_prefills_fresh_title_and_link_without_saving(
    frame, monkeypatch
):
    module = ModuleType("perspective_meetings.calendar_ui")
    calls = []

    def open_calendar(parent, database_path, meeting=None, *, quick=False):
        calls.append((parent, database_path, meeting, quick))

    module.open_calendar = open_calendar
    monkeypatch.setitem(sys.modules, module.__name__, module)
    frame.database_path = Path("example.sqlite3")
    selected = frame.selected()
    frame.library.edit_meeting(
        selected["id"], "Updated title", "https://example.org/current?pwd=private",
        selected["folder_id"],
    )
    command = next(command for command in frame.commands
                   if command.title == "Create Local Calendar Event from Selected Meeting")
    assert command.reason() == ""

    with Palette(frame) as palette:
        palette.search.SetValue("schedule selected")
        assert command in palette.filtered
    frame.execute(command)

    assert calls == [(
        frame,
        Path("example.sqlite3"),
        {"name": "Updated title", "url": "https://example.org/current?pwd=private"},
        True,
    )]
    assert frame.library.list_meetings()[0]["name"] == "Updated title"


def test_schedule_command_availability_is_shared_with_palette_and_menu(frame):
    command = next(command for command in frame.commands
                   if command.title == "Create Local Calendar Event from Selected Meeting")
    assert command.reason() == "Local calendar storage is unavailable."
    item = next(item for item, registered in frame.menu_items if registered is command)
    event = wx.UpdateUIEvent(item.GetId())
    frame.GetEventHandler().ProcessEvent(event)
    assert not event.GetEnabled()

    with Palette(frame) as palette:
        palette.search.SetValue("create local event")
        assert command in palette.filtered
        assert "Local calendar storage is unavailable." in palette.results.GetString(0)

    frame.database_path = Path("example.sqlite3")
    assert command.reason() == ""
    event = wx.UpdateUIEvent(item.GetId())
    frame.GetEventHandler().ProcessEvent(event)
    assert event.GetEnabled()

    frame.search.SetValue("no matching meeting")
    assert command.reason() == "Select a meeting first."
    event = wx.UpdateUIEvent(item.GetId())
    frame.GetEventHandler().ProcessEvent(event)
    assert not event.GetEnabled()
    with Palette(frame) as palette:
        palette.search.SetValue("create local event")
        assert "Select a meeting first." in palette.results.GetString(0)


def test_update_check_is_separate_and_lazily_invokes_updater_api(frame, monkeypatch):
    module = ModuleType("perspective_meetings.updater_ui")
    calls = []
    module.open_update_check = lambda parent, checker: calls.append((parent, checker))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    command = next(command for command in frame.commands
                   if command.title == "Check for Updates")
    assert command in [item for _, item in frame.menu_items]
    frame.execute(command)
    assert [parent for parent, _ in calls] == [frame]
    # The shipped checker is configured: it is not the "not configured" one.
    calls[0][1].check_configuration()


def test_ics_export_command_is_registered_and_passes_active_meeting(frame, monkeypatch):
    module = ModuleType("perspective_meetings.ics_ui")
    calls = []
    module.export_meeting_event = lambda parent, meeting: calls.append((parent, meeting))
    monkeypatch.setitem(sys.modules, module.__name__, module)

    command = next(command for command in frame.commands
                   if command.title == "Export Calendar Event (.ics)")
    assert command.reason() == ""
    record = frame.selected()
    frame.library.edit_meeting(record["id"], "Updated", "https://example.org/new",
                               record["folder_id"])
    frame.execute(command)
    assert calls[0][0] is frame
    assert calls[0][1]["url"] == "https://example.org/new"

    frame.list.SetSelection(wx.NOT_FOUND)
    assert command.reason() == "Select a meeting first."
    frame.list.SetSelection(0)
    with Palette(frame) as palette:
        palette.search.SetValue("ics")
        assert command in palette.filtered


def test_log_folder_command_opens_only_the_log_directory(frame, monkeypatch, tmp_path):
    log_file = tmp_path / "logs" / "perspective-meetings.log"
    frame.log_path = log_file
    opened = []
    monkeypatch.setattr("perspective_meetings.app.os.startfile", opened.append, raising=False)
    frame.open_log_folder()
    assert opened == [str(log_file.parent)]

    frame.log_path = None
    assert frame.log_folder_reason() == (
        "The diagnostics log folder is unavailable because log creation failed."
    )


def test_tray_reminders_action_restores_before_using_safe_reminders_dialog(
    frame, monkeypatch
):
    calls = []
    monkeypatch.setattr(frame, "restore_from_tray", lambda: calls.append("restore"))
    monkeypatch.setattr(frame, "open_reminders", lambda: calls.append("open_reminders"))
    frame.reminders_from_tray()
    assert calls == ["restore", "open_reminders"]


def test_selected_meeting_export_warns_and_exports_only_fresh_active_record(
    frame, monkeypatch, tmp_path
):
    module = ModuleType("perspective_meetings.transfer")
    calls = []
    events = []

    def export_file(library, path, *, meeting_ids=None):
        calls.append((library, path, meeting_ids))

    module.export_file = export_file
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(
        "perspective_meetings.app._record_diagnostic_event",
        lambda event, *, status: events.append((event, status)),
    )
    warnings = []
    monkeypatch.setattr(
        wx, "MessageBox",
        lambda message, title, *_args: warnings.append((message, title)) or wx.YES,
    )

    class FileDialog:
        def __init__(self, _parent, title, **_kwargs):
            assert title == "Export Selected Perspective Meeting"

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(tmp_path / "selected.json")

    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    meeting_id = frame.selected()["id"]
    command = next(command for command in frame.commands
                   if command.title == "Export Selected Meeting")
    assert command.reason() == ""
    frame.execute(command)

    assert "full link may contain a password" in warnings[0][0]
    assert "not encrypted" in warnings[0][0]
    assert calls == [(frame.library, tmp_path / "selected.json", [meeting_id])]
    assert events == [("meeting_export", "started"), ("meeting_export", "success")]


def test_selected_meeting_export_rechecks_trash_after_dialog(frame, monkeypatch, tmp_path):
    module = ModuleType("perspective_meetings.transfer")
    calls = []
    module.export_file = lambda *args, **kwargs: calls.append((args, kwargs))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    meeting_id = frame.selected()["id"]
    messages = []

    def confirm(*_args, **_kwargs):
        frame.library.delete_meeting(meeting_id)
        messages.append("confirmed")
        return wx.YES

    monkeypatch.setattr(wx, "MessageBox", confirm)

    class FileDialog:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(tmp_path / "selected.json")

    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    with pytest.raises(ValueError, match="no longer available"):
        frame.export_selected_meeting()
    assert messages == ["confirmed"]
    assert calls == []


def test_transfer_commands_confirm_before_accessing_files(frame, monkeypatch):
    calls = []
    messages = []
    module = ModuleType("perspective_meetings.transfer")
    module.prepare_import = lambda path: path
    module.preview_import = lambda library, archive: {
        "meetings_added": 2, "meetings_skipped": 0, "folders_added": 2,
    }
    module.import_archive = lambda library, archive: calls.append(("import", archive)) or {
        "meetings_added": 2, "meetings_skipped": 0, "folders_added": 2,
    }
    module.export_file = lambda library, path: calls.append(("export", path))
    monkeypatch.setitem(sys.modules, module.__name__, module)

    class FileDialog:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return "test.json"

    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args[0]) or wx.NO)
    frame.import_meetings()
    frame.export_meetings()
    assert calls == []
    assert "passwords" in messages[1]

    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    frame.import_meetings()
    frame.export_meetings()
    assert calls == [("import", Path("test.json")), ("export", Path("test.json"))]


def test_restore_backup_requires_confirmation(frame, monkeypatch, tmp_path):
    backup = tmp_path / "backup.sqlite3"
    frame.library.backup(backup)
    frame.library.add_meeting("Later", "https://example.org/later")
    frame.refresh()

    class FileDialog:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(backup)

    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
    frame.restore_backup()
    assert len(frame.library.list_meetings()) == 2
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    frame.restore_backup()
    assert [row["name"] for row in frame.library.list_meetings()] == ["Standup"]


def test_transfer_commands_import_and_export_actual_files(frame, monkeypatch, tmp_path):
    source = tmp_path / "input.json"
    destination = tmp_path / "output.json"
    source.write_text(json.dumps({
        "version": 1,
        "folders": [{"id": "10000000-0000-4000-8000-000000000001", "name": "Design"}],
        "meetings": [{"id": "30000000-0000-4000-8000-000000000003", "name": "Weekly",
                      "link": "https://example.org/room?pwd=a%2Bb",
                      "folderID": "10000000-0000-4000-8000-000000000001"}],
    }), encoding="utf-8")

    class FileDialog:
        def __init__(self, _parent, title, **_kwargs):
            self.path = source if title.startswith("Import") else destination

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(self.path)

    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    frame.import_meetings()
    frame.export_meetings()
    exported = json.loads(destination.read_text(encoding="utf-8"))
    assert any(meeting["link"] == "https://example.org/room?pwd=a%2Bb"
               for meeting in exported["meetings"])


def test_nested_folder_navigation_and_parent_choice(frame):
    work = frame.library.list_folders()[0]["id"]
    design = frame.library.add_folder("Design", work)
    frame.library.add_folder("Research", design)
    frame.reload()
    assert frame.child_folders.GetString(0) == "Work - 1 meeting"
    frame.open_child_folder()
    assert frame.current_key() == work
    assert frame.child_folders.GetString(0) == "Design - 0 meetings"
    frame.open_child_folder()
    assert frame.current_key() == design
    assert frame.child_folders.GetString(0) == "Research - 0 meetings"
    frame.parent_folder()
    assert frame.current_key() == work
    folder = next(f for f in frame.folders if f["id"] == work)
    with FolderDialog(frame, folder) as dialog:
        assert work not in dialog.folder_ids
        assert design not in dialog.folder_ids


def test_parent_shortcut_and_location_title(frame):
    work = frame.library.list_folders()[0]["id"]
    design = frame.library.add_folder("Design", work)
    frame.reload()
    frame.select_location(design)
    assert frame.GetTitle() == "Work / Design - Perspective Meetings"

    command = next(command for command in frame.commands if command.title == "Go Up One Level")
    item = next(item for item, registered in frame.menu_items if registered is command)
    shortcut = item.GetAccel()
    assert shortcut.GetFlags() == wx.ACCEL_ALT
    assert shortcut.GetKeyCode() == wx.WXK_LEFT
    frame.GetEventHandler().ProcessEvent(wx.CommandEvent(wx.wxEVT_MENU, item.GetId()))
    assert frame.current_key() == work
    assert frame.GetTitle() == "Work - Perspective Meetings"
    frame.GetEventHandler().ProcessEvent(wx.CommandEvent(wx.wxEVT_MENU, item.GetId()))
    assert frame.current_key() == "root"
    assert frame.GetTitle() == "Top level - Perspective Meetings"


def test_parent_navigation_selects_the_folder_just_left(frame):
    work = frame.library.list_folders()[0]["id"]
    frame.library.add_folder("Earlier", work)
    design = frame.library.add_folder("Later", work)
    frame.library.add_folder("Earlier", None)
    frame.reload()
    frame.select_location(design)
    frame.parent_folder()
    assert frame.current_key() == work
    assert frame.child_folder_ids[frame.child_folders.GetSelection()] == design
    frame.parent_folder()
    assert frame.current_key() == "root"
    assert frame.child_folder_ids[frame.child_folders.GetSelection()] == work


@pytest.mark.parametrize(
    ("title", "control", "key"),
    [("Focus Subfolders", "child_folders", "1"), ("Focus Meetings", "list", "2"),
     ("Focus Search", "search", "E")],
)
def test_list_focus_shortcuts_use_the_registered_commands(frame, monkeypatch, title, control, key):
    target = getattr(frame, control)
    focused = []
    monkeypatch.setattr(target, "SetFocus", lambda: focused.append(True))
    command = next(command for command in frame.commands if command.title == title)
    item = next(item for item, registered in frame.menu_items if registered is command)
    shortcut = item.GetAccel()
    assert shortcut.GetFlags() == wx.ACCEL_CTRL
    assert shortcut.GetKeyCode() == ord(key)
    frame.GetEventHandler().ProcessEvent(wx.CommandEvent(wx.wxEVT_MENU, item.GetId()))
    assert focused == [True]


def test_edit_meeting_uses_the_new_shortcut(frame):
    command = next(command for command in frame.commands if command.title == "Edit Meeting")
    item = next(item for item, registered in frame.menu_items if registered is command)
    shortcut = item.GetAccel()
    assert shortcut.GetFlags() == wx.ACCEL_CTRL | wx.ACCEL_SHIFT
    assert shortcut.GetKeyCode() == ord("M")


def test_folder_navigation_announces_current_location_and_counts(frame, monkeypatch):
    work = frame.library.list_folders()[0]["id"]
    nested = frame.library.add_folder("Research & Design", work)
    frame.reload()
    callbacks = []
    notifications = []
    monkeypatch.setattr(wx, "CallAfter", lambda func, *args: callbacks.append((func, args)))
    monkeypatch.setattr(frame, "IsShownOnScreen", lambda: True)
    monkeypatch.setattr(wx.Accessible, "NotifyEvent", lambda *args: notifications.append(args))

    frame.select_location(work)
    assert frame.location_summary.GetLabel() == "Work: 1 meeting, 1 subfolder"
    frame.select_location(nested)
    assert frame.location_summary.GetLabelText() == "Work / Research & Design: 0 meetings, 0 subfolders"
    for callback, args in callbacks:
        callback(*args)
    assert notifications == [
        (wx.ACC_EVENT_SYSTEM_ALERT, frame.location_summary, wx.OBJID_CLIENT, wx.ACC_SELF)
    ]


def test_single_tray_click_restores_window(monkeypatch):
    import wx.adv
    from perspective_meetings.tray import AppTray

    app = wx.GetApp() or wx.App(False)
    restored = []
    frame = type("Frame", (), {"restore_from_tray": lambda self: restored.append(True)})()
    monkeypatch.setattr(wx.adv.TaskBarIcon, "SetIcon", lambda *_args: True)
    tray = AppTray(frame)
    try:
        event = wx.adv.TaskBarIconEvent(wx.adv.EVT_TASKBAR_LEFT_UP.typeId, tray)
        assert tray.ProcessEvent(event)
        assert restored == [True]
    finally:
        tray.Destroy()
        app.ProcessPendingEvents()


def test_new_folder_has_explorer_shortcut(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    accelerators = []
    add_accel = wx.MenuItem.AddExtraAccel

    def capture(item, entry):
        accelerators.append((item.GetItemLabel(), entry.GetFlags(), entry.GetKeyCode()))
        add_accel(item, entry)

    monkeypatch.setattr(wx.MenuItem, "AddExtraAccel", capture)
    window = MainFrame(Library(":memory:"))
    try:
        assert any(label.startswith("New &Folder\t") and flags == wx.ACCEL_CTRL | wx.ACCEL_SHIFT
                   and key == ord("N") for label, flags, key in accelerators)
    finally:
        window.Close()
        app.ProcessPendingEvents()


def test_subfolder_counts_are_direct_active_and_not_filtered_by_search(frame):
    work = frame.library.list_folders()[0]["id"]
    nested = frame.library.add_folder("Nested", work)
    deleted = frame.library.add_meeting("Deleted", "https://example.org", work)
    frame.library.add_meeting("Another", "https://example.org", work)
    frame.library.add_meeting("Nested meeting", "https://example.org", nested)
    frame.library.delete_meeting(deleted)
    frame.reload()
    assert frame.child_folders.GetString(0) == "Work - 2 meetings"
    frame.search.SetValue("no matching meeting")
    assert frame.child_folders.GetString(0) == "Work - 2 meetings"
    frame.select_location(work)
    assert frame.child_folders.GetString(0) == "Nested - 1 meeting"
    frame.library.delete_meeting(next(
        meeting["id"] for meeting in frame.library.list_meetings()
        if meeting["name"] == "Nested meeting"
    ))
    frame.refresh()
    assert frame.child_folders.GetString(0) == "Nested - 0 meetings"


@pytest.mark.parametrize("location", ["all", "root", "trash", "folder"])
def test_new_folder_selects_new_sibling_without_opening_it(frame, monkeypatch, location):
    work = frame.library.list_folders()[0]["id"]
    frame.select_location(work if location == "folder" else location)
    names = iter(["First", "Second"])

    def show_folder(dialog):
        dialog.SetValue(next(names))
        return wx.ID_OK

    monkeypatch.setattr(wx.TextEntryDialog, "ShowModal", show_folder)
    command = next(command for command in frame.commands if command.title == "New Folder")
    item = next(item for item, registered in frame.menu_items if registered is command)
    shortcut = item.GetAccel()
    assert shortcut.GetFlags() == wx.ACCEL_CTRL | wx.ACCEL_SHIFT
    assert shortcut.GetKeyCode() == ord("E")

    for name in ("First", "Second"):
        frame.new_folder()
        assert frame.current_key() == (work if location == "folder"
                                       else "root" if location == "trash" else location)
        index = frame.child_folders.GetSelection()
        assert frame.child_folders.GetString(index) == f"{name} - 0 meetings"
        selected_id = frame.child_folder_ids[index]
        folder = next(folder for folder in frame.folders if folder["id"] == selected_id)
        assert folder["parent_id"] == (work if location == "folder" else None)


@pytest.mark.parametrize("key", [wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER])
def test_meeting_enter_ignores_empty_list_and_opens_selected(frame, monkeypatch, key):
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args))
    frame.search.SetValue("no matching meeting")
    event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    event.SetKeyCode(key)
    frame.list.GetEventHandler().ProcessEvent(event)
    assert messages == []

    frame.search.SetValue("")
    event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    event.SetKeyCode(key)
    frame.list.GetEventHandler().ProcessEvent(event)
    assert len(messages) == 1
    assert messages[0][1] == "Meeting Details"


def test_folder_editor_preserves_input_when_save_fails(frame, monkeypatch):
    folder = frame.library.list_folders()[0]
    with FolderDialog(frame, folder) as dialog:
        messages = []
        monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args))
        dialog.name.SetValue(" ")
        dialog.on_save(None)
        assert messages
        assert dialog.name.GetValue() == " "


def test_folder_editor_renames_and_moves_subfolder(frame):
    work = frame.library.list_folders()[0]["id"]
    design = frame.library.add_folder("Design", work)
    meeting = frame.library.add_meeting("Design meeting", "https://example.org", design)
    frame.reload()
    folder = next(item for item in frame.folders if item["id"] == design)
    with FolderDialog(frame, folder) as dialog:
        dialog.name.SetValue("Projects")
        dialog.parent_choice.SetSelection(0)
        wx.CallAfter(dialog.on_save, None)
        assert dialog.ShowModal() == wx.ID_OK
    frame.reload()
    moved = next(item for item in frame.folders if item["id"] == design)
    assert moved["name"] == "Projects"
    assert moved["parent_id"] is None
    assert next(item for item in frame.library.list_meetings() if item["id"] == meeting)["folder_id"] == design


def test_deleting_selected_subfolder_promotes_children_and_keeps_parent_view(frame, monkeypatch):
    work = frame.library.list_folders()[0]["id"]
    design = frame.library.add_folder("Design", work)
    research = frame.library.add_folder("Research", design)
    frame.reload()
    frame.select_location(work)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    frame.delete_child_folder()
    assert frame.current_key() == work
    assert frame.child_folders.GetString(0) == "Research - 0 meetings"
    assert next(item for item in frame.folders if item["id"] == research)["parent_id"] == work


def test_minimize_to_tray_is_opt_in_and_close_quits(tmp_path, monkeypatch):
    app = wx.GetApp() or wx.App(False)
    destroyed = []
    module = ModuleType("perspective_meetings.tray")

    class Tray:
        def __init__(self, _frame):
            pass

        def Destroy(self):
            destroyed.append(True)

    module.AppTray = Tray
    monkeypatch.setitem(sys.modules, module.__name__, module)
    frame = MainFrame(Library(":memory:"), tmp_path / "meetings.sqlite3")
    try:
        assert frame.tray is None
        preferences = Preferences(minimize_to_tray=True)
        with PreferencesDialog(frame) as dialog:
            assert not dialog.minimize_to_tray.GetValue()

            def save():
                dialog.minimize_to_tray.SetValue(True)
                dialog.on_save(None)

            wx.CallAfter(save)
            assert dialog.ShowModal() == wx.ID_OK
        assert frame.preferences == preferences
        assert load_preferences(tmp_path / "preferences.json") == preferences

        class MinimizeEvent:
            skipped = False

            def IsIconized(self):
                return True

            def Skip(self):
                self.skipped = True

        hidden = []
        monkeypatch.setattr(frame, "Hide", lambda: hidden.append(True))
        event = MinimizeEvent()
        frame.on_iconize(event)
        assert hidden == [True]
        assert event.skipped
        assert not destroyed
        assert frame.library.list_meetings() == []
    finally:
        frame.Close()
        app.ProcessPendingEvents()
    assert destroyed == [True]


def test_release_hides_google_and_preserves_existing_opt_in(tmp_path, monkeypatch):
    from perspective_meetings import features
    from perspective_meetings.settings import save_preferences

    monkeypatch.setattr(features, "SHOW_GOOGLE_INTEGRATIONS", False)
    monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
    app = wx.GetApp() or wx.App(False)
    save_preferences(tmp_path / "preferences.json", Preferences(beta_features_enabled=True))
    frame = MainFrame(Library(":memory:"), tmp_path / "meetings.sqlite3")
    try:
        assert not any("Google" in command.title for command in frame.commands)
        with PreferencesDialog(frame) as dialog:
            assert not dialog.beta_features_enabled.IsShown()
            assert not dialog.google_account_button.IsShown()
            monkeypatch.setattr(dialog, "EndModal", lambda _result: None)
            dialog.on_save(None)
        assert load_preferences(tmp_path / "preferences.json").beta_features_enabled
        with pytest.raises(ValueError, match="unavailable"):
            frame.open_google_beta()
    finally:
        frame.Close()
        app.ProcessPendingEvents()


def test_google_beta_requires_opt_in_and_restart(tmp_path, monkeypatch):
    from perspective_meetings import features

    monkeypatch.setattr(features, "SHOW_GOOGLE_INTEGRATIONS", True)
    app = wx.GetApp() or wx.App(False)
    database_path = tmp_path / "meetings.sqlite3"
    frame = MainFrame(Library(":memory:"), database_path)
    try:
        assert "Google Calendar Editor" not in [command.title for command in frame.commands]
        assert "Google Contacts" not in [command.title for command in frame.commands]
        with PreferencesDialog(frame) as dialog:
            assert not dialog.beta_features_enabled.GetValue()
            dialog.beta_features_enabled.SetValue(True)
            monkeypatch.setattr(dialog, "EndModal", lambda _result: None)
            dialog.on_save(None)
        assert load_preferences(tmp_path / "preferences.json").beta_features_enabled
        assert "Google Calendar Editor" not in [command.title for command in frame.commands]
    finally:
        frame.Close()
        app.ProcessPendingEvents()

    frame = MainFrame(Library(":memory:"), database_path)
    try:
        command = next(command for command in frame.commands
                       if command.title == "Google Calendar Editor")
        assert not command.reason()
        calls = []
        module = ModuleType("perspective_meetings.google_beta_ui")
        module.open_google_beta = lambda parent, data_dir: calls.append((parent, data_dir))
        monkeypatch.setitem(sys.modules, module.__name__, module)
        frame.open_google_beta()
        assert calls == [(frame, tmp_path)]
        contacts_command = next(command for command in frame.commands
                                if command.title == "Google Contacts")
        contacts = ModuleType("perspective_meetings.google_contacts_ui")
        contacts.open_google_contacts = lambda parent, data_dir: calls.append((parent, data_dir))
        monkeypatch.setitem(sys.modules, contacts.__name__, contacts)
        frame.open_google_contacts()
        assert calls[-1] == (frame, tmp_path)
        frame.apply_preferences(Preferences(beta_features_enabled=False))
        assert "Enable Google integrations" in command.reason()
        assert "Enable Google integrations" in contacts_command.reason()
        with pytest.raises(ValueError, match="Enable Google integrations"):
            frame.open_google_beta()
        with pytest.raises(ValueError, match="Enable Google integrations"):
            frame.open_google_contacts()
    finally:
        frame.Close()
        app.ProcessPendingEvents()


def test_privacy_policy_help_action(frame, monkeypatch):
    from perspective_meetings.google_privacy import PRIVACY_URL

    calls = []
    monkeypatch.setattr(frame, "open_site", lambda message, url: calls.append((message, url)))
    command = next(command for command in frame.commands if command.title == "Privacy Policy")
    frame.execute(command)
    assert calls == [("Open the Privacy Policy in your browser?", PRIVACY_URL)]


def test_about_privacy_policy_action(frame, monkeypatch):
    from perspective_meetings.google_privacy import PRIVACY_URL

    calls = []
    monkeypatch.setattr(frame, "open_site", lambda message, url, parent: calls.append((message, url)))

    def show_modal(dialog):
        button = next(child for child in dialog.GetChildren()
                      if isinstance(child, wx.Button) and child.GetLabel() == "Open Privacy Polic&y...")
        button.GetEventHandler().ProcessEvent(wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId()))
        return wx.ID_CLOSE

    monkeypatch.setattr(wx.Dialog, "ShowModal", show_modal)
    frame.about()
    assert calls == [("Open the Privacy Policy in your browser?", PRIVACY_URL)]


def test_reminder_preferences_are_accessible_editable_and_validated(tmp_path, monkeypatch):
    app = wx.GetApp() or wx.App(False)
    frame = MainFrame(Library(":memory:"), tmp_path / "meetings.sqlite3")
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda message, *_args: messages.append(message))
    try:
        with PreferencesDialog(frame) as dialog:
            assert dialog.reminder_mode.GetSelection() == dialog.reminder_mode_keys.index("both")
            assert dialog.reminder_scope.GetSelection() == dialog.reminder_scope_keys.index("all")
            assert dialog.reminder_notice_minutes.GetValue() == "15"
            assert dialog.reminder_snooze_minutes.GetValue() == "5"
            assert not dialog.icloud_reminders_enabled.GetValue()

            results = []
            monkeypatch.setattr(dialog, "EndModal", results.append)
            dialog.reminder_notice_minutes.SetValue("15, 15")
            dialog.on_save(None)
            assert "duplicates" in messages[-1] and not results

            dialog.reminder_notice_minutes.SetValue("525601")
            dialog.on_save(None)
            assert "1 to 525600" in messages[-1] and not results

            dialog.reminder_notice_minutes.SetValue("15")
            dialog.reminder_snooze_minutes.SetValue("1441")
            dialog.on_save(None)
            assert "1 to 1440" in messages[-1] and not results

            dialog.reminder_mode.SetSelection(dialog.reminder_mode_keys.index("windows"))
            dialog.reminder_scope.SetSelection(dialog.reminder_scope_keys.index("selected"))
            dialog.reminder_notice_minutes.SetValue("30, 10")
            dialog.reminder_snooze_minutes.SetValue("7")
            dialog.icloud_reminders_enabled.SetValue(True)
            dialog.on_save(None)
            assert results == [wx.ID_OK]

        preferences = load_preferences(tmp_path / "preferences.json")
        assert preferences.reminder_mode == "windows"
        assert preferences.reminder_scope == "selected"
        assert preferences.reminder_lead_minutes == (30, 10)
        assert preferences.reminder_snooze_minutes == 7
        assert preferences.icloud_reminders_enabled
    finally:
        frame.Close()
        app.ProcessPendingEvents()


def test_preferences_scroll_to_keyboard_focus_with_fixed_buttons(frame, monkeypatch, tmp_path):
    from perspective_meetings import context_help

    app = wx.GetApp()
    frame.preferences_path = tmp_path / "preferences.json"
    help_requests = []
    monkeypatch.setattr(
        context_help, "show_context_help",
        lambda window: help_requests.append(context_help.context_help_for(window)),
    )
    monkeypatch.setattr(wx, "MessageBox", lambda *_args: wx.OK)
    with PreferencesDialog(frame) as dialog:
        dialog.SetSize(dialog.FromDIP((560, 340)))
        dialog.Show()
        app.Yield()
        assert "iCloud calendar event reminders" in dialog.icloud_reminders_enabled.GetLabel()
        assert "Apple Reminders tasks" in context_help.context_help_for(
            dialog, dialog.icloud_reminders_enabled
        )
        assert dialog.fields.GetVirtualSize().height > dialog.fields.GetClientSize().height
        dialog.icloud_account_button.SetFocus()
        app.Yield()
        assert dialog.fields.GetViewStart()[1] > 0
        focused_rect = dialog.icloud_account_button.GetScreenRect()
        assert dialog.fields.GetScreenRect().Contains(focused_rect)

        event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        event.SetKeyCode(wx.WXK_F1)
        dialog.GetEventHandler().ProcessEvent(event)
        assert help_requests
        assert "app-specific password" in help_requests[-1]

        dialog.icloud_account_button.Navigate()
        app.Yield()
        assert wx.Window.FindFocus() == dialog.reset_confirmations
        dialog.reset_confirmations.Navigate()
        app.Yield()
        assert wx.Window.FindFocus() == dialog.FindWindow(wx.ID_OK)
        dialog.FindWindow(wx.ID_OK).Navigate()
        app.Yield()
        assert wx.Window.FindFocus() == dialog.FindWindow(wx.ID_CANCEL)

        dialog.reminder_notice_minutes.SetValue("0")
        dialog.on_save(None)
        app.Yield()
        assert wx.Window.FindFocus() == dialog.reminder_notice_minutes
        assert dialog.fields.GetScreenRect().Contains(
            dialog.reminder_notice_minutes.GetScreenRect()
        )
        for identifier in (wx.ID_OK, wx.ID_CANCEL):
            button = dialog.FindWindow(identifier)
            assert button.GetParent() == dialog
            button.SetFocus()
            app.Yield()
            assert wx.Window.FindFocus() == button
            assert dialog.GetScreenRect().Contains(button.GetScreenRect())


def test_startup_registration_failure_keeps_preferences_unchanged(tmp_path, monkeypatch):
    app = wx.GetApp() or wx.App(False)
    frame = MainFrame(Library(":memory:"), tmp_path / "meetings.sqlite3")
    original_preferences = load_preferences(tmp_path / "preferences.json")
    monkeypatch.setattr(
        "perspective_meetings.app.get_startup_registration",
        lambda: None,
    )

    def fail_registration(_enabled):
        raise OSError("registration denied")

    monkeypatch.setattr("perspective_meetings.app.set_startup_registration", fail_registration)
    try:
        with pytest.raises(OSError, match="registration denied"):
            frame.apply_preferences(Preferences(start_at_sign_in=True))
        assert frame.preferences == original_preferences
        assert load_preferences(tmp_path / "preferences.json") == original_preferences
    finally:
        frame.exit_app()
        app.ProcessPendingEvents()


def test_startup_registration_rolls_back_if_preferences_save_fails(tmp_path, monkeypatch):
    app = wx.GetApp() or wx.App(False)
    frame = MainFrame(Library(":memory:"), tmp_path / "meetings.sqlite3")
    calls = []
    monkeypatch.setattr(
        "perspective_meetings.app.get_startup_registration",
        lambda: ("old command", 1),
    )
    monkeypatch.setattr(
        "perspective_meetings.app.set_startup_registration",
        lambda enabled: calls.append(("set", enabled)),
    )
    monkeypatch.setattr(
        "perspective_meetings.app.restore_startup_registration",
        lambda value: calls.append(("restore", value)),
    )
    monkeypatch.setattr(
        "perspective_meetings.app.save_preferences",
        lambda *_args: (_ for _ in ()).throw(OSError("disk unavailable")),
    )
    try:
        with pytest.raises(OSError, match="disk unavailable"):
            frame.apply_preferences(Preferences(start_at_sign_in=True))
        assert calls == [("set", True), ("restore", ("old command", 1))]
        assert not frame.preferences.start_at_sign_in
    finally:
        frame.exit_app()
        app.ProcessPendingEvents()


@pytest.mark.parametrize(
    "contents",
    [
        (
            '{"tray_enabled": "not-a-bool", "close_to_tray": false, '
            '"minimize_to_tray": false}'
        ),
        (
            '{"tray_enabled": false, "close_to_tray": false, '
            '"minimize_to_tray": false, "unknown": true}'
        ),
    ],
)
def test_corrupt_or_unknown_preferences_are_not_overwritten(
    tmp_path, monkeypatch, contents
):
    app = wx.GetApp() or wx.App(False)
    database_path = tmp_path / "meetings.sqlite3"
    preferences_path = tmp_path / "preferences.json"
    preferences_path.write_text(contents, encoding="utf-8")
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: messages.append(args))
    frame = MainFrame(Library(":memory:"), database_path)
    try:
        with pytest.raises(ValueError, match="could not be loaded"):
            frame.apply_preferences(Preferences())
        assert preferences_path.read_text(encoding="utf-8") == contents
        assert messages
    finally:
        frame.exit_app()
        app.ProcessPendingEvents()


def test_notification_test_requires_confirmation_and_reports_failure(frame, monkeypatch):
    import wx.adv

    requests = []

    class Notification:
        def __init__(self, title, message, parent):
            requests.append((title, message, parent))

        def Show(self):
            return False

    monkeypatch.setattr(wx.adv, "NotificationMessage", Notification)
    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.NO)
    frame.notify_test()
    assert not requests

    monkeypatch.setattr(wx, "MessageBox", lambda *args, **kwargs: wx.YES)
    with pytest.raises(OSError, match="could not request"):
        frame.notify_test()
    assert len(requests) == 1


def test_default_reminder_notification_contains_no_event_details(
    frame, monkeypatch
):
    import wx.adv

    requests = []

    class Notification:
        def __init__(self, title, message, parent):
            requests.append((title, message, parent))

        def Show(self):
            return True

    monkeypatch.setattr(wx.adv, "NotificationMessage", Notification)
    frame.notify_due_reminder()
    assert len(requests) == 1

    frame.preferences = Preferences(reminder_mode="window")
    frame.notify_due_reminder()
    assert requests == [(
        "Perspective Meetings",
        "A reminder is due. Open Perspective Meetings to review it.",
        frame,
    )]
    assert "Standup" not in requests[0][1]
    assert "sample" not in requests[0][1]


def test_failed_reminder_notification_is_explicit_and_nonfatal(frame, monkeypatch):
    import wx.adv

    class Notification:
        def __init__(self, *_args, **_kwargs):
            pass

        def Show(self):
            return False

    monkeypatch.setattr(wx.adv, "NotificationMessage", Notification)
    frame.preferences = Preferences(reminder_notifications=True)
    with pytest.raises(OSError, match="could not be requested"):
        frame.notify_due_reminder()


def test_reminder_scheduler_starts_and_stops_with_frame(tmp_path, monkeypatch):
    app = wx.GetApp() or wx.App(False)
    calls = []
    module = ModuleType("perspective_meetings.reminder_coordinator")

    class Scheduler:
        def __init__(self, parent, database_path):
            calls.append(("created", parent, database_path))

        def start(self):
            calls.append(("started",))

        def stop(self):
            calls.append(("stopped",))

        def preferences_changed(self):
            calls.append(("changed",))

        def show_current(self):
            calls.append(("shown",))

    module.ReminderCoordinator = Scheduler
    monkeypatch.setitem(sys.modules, module.__name__, module)
    database_path = tmp_path / "meetings.sqlite3"
    window = MainFrame(Library(":memory:"), database_path)
    window.start_reminders()
    assert calls[:2] == [("created", window, database_path), ("started",)]
    window.apply_preferences(Preferences(reminder_mode="window"))
    window.apply_preferences(Preferences(reminder_notifications=True))
    window.apply_preferences(Preferences())
    assert calls.count(("changed",)) == 3
    window.view_due_reminders()
    assert calls[-1] == ("shown",)
    window.exit_app()
    app.ProcessPendingEvents()
    assert calls[-1] == ("stopped",)


def test_outlook_command_opens_opt_in_dialog(frame, monkeypatch):
    module = ModuleType("perspective_meetings.outlook_ui")
    calls = []
    module.open_outlook = lambda parent, data_dir, *, meetings_provider: calls.append(
        (parent, data_dir, meetings_provider)
    )
    monkeypatch.setitem(sys.modules, module.__name__, module)
    frame.database_path = Path("example") / "meetings.sqlite3"
    frame.open_outlook()
    assert calls == [(frame, Path("example"), frame.library.list_meetings)]


def test_official_icon_loads_in_multiple_sizes(frame):
    from perspective_meetings.icons import icon_bundle

    icons = icon_bundle()
    assert icons.GetIconCount() >= 2
    assert icons.GetIcon(wx.Size(16, 16)).IsOk()
    assert icons.GetIcon(wx.Size(32, 32)).IsOk()
