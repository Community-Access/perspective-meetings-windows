import time
from dataclasses import replace

import pytest

wx = pytest.importorskip("wx")

from perspective_meetings import folder_sync_setup as setup
from perspective_meetings import folder_sync_storage as storage
from perspective_meetings.folder_sync_config import save_config
from perspective_meetings.folder_sync_integration import FolderSyncIntegration
from perspective_meetings.folder_sync_ui import FolderSyncDialog
from perspective_meetings.library import Library


def test_window_integration_publishes_saved_meeting_and_respects_pause(tmp_path):
    app = wx.GetApp() or wx.App(False)
    shared = tmp_path / "shared"
    shared.mkdir()
    database = tmp_path / "library.db"
    library = Library(database)
    config_path = tmp_path / "folder-sync.json"
    config = setup.connect(database, config_path, shared, setup.inspect(database, shared))
    frame = wx.Frame(None)
    frame.database_path = database
    frame.library = library
    frame.run_handler = lambda handler: handler()
    frame.refresh_locations = lambda: None
    frame.refresh = lambda: None
    frame.reload = lambda: None
    panel = wx.Panel(frame)
    root = wx.BoxSizer(wx.VERTICAL)
    integration = FolderSyncIntegration(frame)
    integration.add_controls(panel, root)
    panel.SetSizer(root)
    try:
        integration.start()
        assert integration.button.IsEnabled()
        library.add_meeting("Example", "https://example.org")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            app.ProcessPendingEvents()
            if len(storage.inspect(shared)[1]) == 1:
                break
            time.sleep(0.05)
        assert len(storage.inspect(shared)[1]) == 1
        save_config(config_path, replace(config, paused=True))
        integration.reload()
        assert not integration.button.IsEnabled()
        assert "paused" in integration.status
        with pytest.raises(ValueError, match="Resume"):
            integration.sync_now()
        config_path.write_text("{", encoding="utf-8")
        integration.reload()
        assert not integration.button.IsEnabled()
        assert "settings need attention" in integration.status
    finally:
        integration.close()
        if integration.runtime._worker is not None:
            assert integration.runtime._worker.close(timeout=5)
        library.close()
        frame.Destroy()
        app.ProcessPendingEvents()


def test_two_windows_connect_from_settings_and_exchange_meetings(tmp_path, monkeypatch):
    from perspective_meetings.app import MainFrame, PreferencesDialog

    app = wx.GetApp() or wx.App(False)
    shared = tmp_path / "shared"
    shared.mkdir()
    left_dir, right_dir = tmp_path / "left", tmp_path / "right"
    left_dir.mkdir()
    right_dir.mkdir()
    left_db, right_db = left_dir / "meetings.db", right_dir / "meetings.db"
    left = MainFrame(Library(left_db), left_db)
    right = MainFrame(Library(right_db), right_db)
    monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: wx.YES)

    def wait_for(predicate):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            app.Yield()
            if predicate():
                return
            time.sleep(0.05)
        pytest.fail("The expected sync operation did not complete.")

    def connect(frame):
        with PreferencesDialog(frame) as preferences:
            assert preferences.folder_sync_button.IsEnabled()
            opened = []
            original = frame.folder_sync.open_settings
            frame.folder_sync.open_settings = opened.append
            try:
                event = wx.CommandEvent(wx.wxEVT_BUTTON, preferences.folder_sync_button.GetId())
                preferences.folder_sync_button.GetEventHandler().ProcessEvent(event)
                assert opened == [preferences]
            finally:
                frame.folder_sync.open_settings = original
            with FolderSyncDialog(
                preferences, frame.database_path,
                frame.folder_sync.runtime._config_path, frame.folder_sync.reload,
            ) as dialog:
                dialog.folder.ChangeValue(str(shared))
                dialog.on_inspect(None)
                wait_for(lambda: not dialog._busy)
                assert dialog.preview is not None
                dialog.on_connect(None)
                wait_for(lambda: not dialog._busy)
                assert dialog.config is not None and dialog.config.connected

    try:
        connect(left)
        left.library.add_meeting("From left", "https://example.org/left")
        wait_for(lambda: len(storage.inspect(shared)[1]) == 1)
        connect(right)
        assert [row["name"] for row in right.records] == ["From left"]
        right.library.add_meeting("From right", "https://example.org/right")
        wait_for(lambda: len(storage.inspect(shared)[1]) == 2)
        left.folder_sync.sync_now()
        wait_for(lambda: {row["name"] for row in left.records} == {"From left", "From right"})
        first = next(row for row in left.library.list_meetings() if row["name"] == "From left")
        left.library.edit_meeting(first["id"], "Renamed", "https://example.org/left")
        wait_for(lambda: len(storage.inspect(shared)[1]) == 3)
        right.folder_sync.sync_now()
        wait_for(lambda: "Renamed" in {row["name"] for row in right.records})
        right.library.delete_meeting(first["id"])
        wait_for(lambda: len(storage.inspect(shared)[1]) == 4)
        left.folder_sync.sync_now()
        wait_for(lambda: next(
            row for row in left.library.list_meetings(include_deleted=True)
            if row["id"] == first["id"]
        )["deleted"])
    finally:
        workers = [window.folder_sync.runtime._worker for window in (left, right)]
        left.Close()
        right.Close()
        for worker in workers:
            if worker is not None:
                assert worker.close(timeout=5)
        app.ProcessPendingEvents()


def test_status_leads_with_items_that_need_review():
    from perspective_meetings.folder_sync_integration import review_text

    assert review_text({"blocked": 0, "conflicts": 0}) == ""
    text = review_text({"blocked": 1, "conflicts": 0})
    assert text.startswith("1 folder change needs review.")
    assert "Ctrl+Shift+R" in text and "Review Sync Conflicts" in text and "http" not in text
    assert review_text({"blocked": 2, "conflicts": 1}).startswith(
        "2 folder changes need review and 1 conflict group needs review."
    )
    # Counts are groups, as in Preferences; record counts are never shown.
    assert review_text({"blocked": 0, "conflicts": 2, "conflicting_records": 5}).startswith(
        "2 conflict groups need review."
    )


class _Later:
    """Stands in for wx.CallLater so tests fire timers by hand."""

    def __init__(self, calls, delay, function):
        self.delay, self.function, self.stopped = delay, function, False
        calls.append(self)

    def Stop(self):
        self.stopped = True


@pytest.fixture
def idle_integration(monkeypatch):
    from types import SimpleNamespace

    from perspective_meetings import folder_sync_integration as integration_module

    app = wx.GetApp() or wx.App(False)
    frame = wx.Frame(None)
    frame.database_path = None
    frame.Show()
    integration = FolderSyncIntegration(frame)
    integration.runtime = SimpleNamespace(
        config=SimpleNamespace(connected=True, paused=False, open_review=True),
        _stopping=False, generation=1, close=lambda: True)
    state = SimpleNamespace(active=frame, windows=[frame], timers=[], spoken=[], opened=[])
    monkeypatch.setattr(wx, "GetActiveWindow", lambda: state.active)
    monkeypatch.setattr(wx, "GetTopLevelWindows", lambda: state.windows)
    monkeypatch.setattr(integration_module.wx, "CallLater",
                        lambda delay, function: _Later(state.timers, delay, function))
    monkeypatch.setattr(integration_module.speech, "announce",
                        lambda text, *_a, **_k: state.spoken.append(text))
    monkeypatch.setattr(integration, "open_review", lambda: state.opened.append(1))
    state.frame, state.integration = frame, integration

    def fire():
        timer = state.timers.pop(0)
        assert not timer.stopped
        timer.function()

    state.fire = fire
    yield state
    integration._closed = True
    frame.Destroy()
    app.ProcessPendingEvents()


def _result(conflicts=0, blocked=0):
    return {"applied": 0, "pending": 0, "queued": 0, "conflicts": conflicts,
            "blocked": blocked, "notices": 0, "missing_dependencies": 0}


def test_review_opens_once_only_when_idle(idle_integration):
    state = idle_integration
    integration = state.integration
    # A modal dialog is open: nothing opens; it retries every 5 seconds.
    modal = wx.Dialog(state.frame)
    modal.IsModal = lambda: True
    state.windows = [state.frame, modal]
    integration._deliver(_result(conflicts=1, blocked=1), None, 1)
    assert state.opened == [] and state.spoken == []
    assert state.timers[-1].delay == 5000
    # A key was just pressed: still waiting.
    state.windows = [state.frame]
    integration._on_key(type("Key", (), {"Skip": lambda self: None})())
    state.fire()
    assert state.opened == [] and state.timers[-1].delay == 5000
    # Idle (no key for 3 s): announce first, then open.
    integration._last_key -= 3.1
    state.fire()
    assert state.spoken == ["2 meeting sync items need review. Opening review."]
    state.fire()
    assert state.opened == [1]
    # The same set is never opened twice.
    integration._review_open = False
    integration._deliver(_result(conflicts=1, blocked=1), None, 1)
    assert state.opened == [1] and not state.timers
    modal.Destroy()


def test_queued_review_is_dropped_when_count_falls(idle_integration):
    state = idle_integration
    state.active = None  # another application is active
    state.integration._deliver(_result(conflicts=2), None, 1)
    assert state.timers and state.integration._queued == 2
    state.integration._deliver(_result(conflicts=1), None, 1)
    assert state.integration._queued == 0 and state.timers[0].stopped
    assert state.opened == []


_KEY = type("Key", (), {"Skip": lambda self: None})


def test_user_sync_now_opens_without_typing_wait(idle_integration):
    state = idle_integration
    integration = state.integration
    integration.runtime.request = lambda: None
    integration._on_key(_KEY())  # the key that chose Sync Now comes first
    integration.sync_now()
    integration._deliver(_result(conflicts=1), None, 1)
    assert state.spoken == ["1 meeting sync item needs review. Opening review."]
    state.fire()
    assert state.opened == [1]


def test_key_after_sync_now_applies_the_normal_idle_rule(idle_integration):
    state = idle_integration
    integration = state.integration
    integration.runtime.request = lambda: None
    integration.sync_now()
    integration._on_key(_KEY())  # typing while the check runs
    integration._deliver(_result(conflicts=1), None, 1)
    assert state.spoken == [] and state.timers[-1].delay == 5000
    integration._last_key -= 3.1
    state.fire()
    assert state.spoken == ["1 meeting sync item needs review. Opening review."]


def test_key_during_opening_delay_stops_the_open(idle_integration):
    state = idle_integration
    integration = state.integration
    integration._deliver(_result(conflicts=2), None, 1)
    assert state.spoken == ["2 meeting sync items need review. Opening review."]
    assert state.timers[-1].delay == 1200
    integration._on_key(_KEY())
    state.fire()
    # Not opened: it stays queued and retries with the normal idle rule.
    assert state.opened == [] and integration._queued == 2
    assert state.timers[-1].delay == 5000
    state.fire()
    assert state.opened == [] and len(state.spoken) == 1  # still typing
    integration._last_key -= 3.1
    state.fire()
    state.fire()
    assert state.opened == [1]


def test_open_menu_is_not_idle(idle_integration):
    state = idle_integration
    integration = state.integration
    runtime, integration.runtime = integration.runtime, None
    integration.start()  # binds the menu events on the frame
    integration.runtime = runtime
    menu = wx.Menu()
    state.frame.ProcessEvent(wx.MenuEvent(wx.wxEVT_MENU_OPEN, 0, menu))
    assert integration._menu_open
    integration._deliver(_result(conflicts=1), None, 1)
    assert state.spoken == [] and state.timers[-1].delay == 5000
    state.frame.ProcessEvent(wx.MenuEvent(wx.wxEVT_MENU_CLOSE, 0, menu))
    assert not integration._menu_open
    # Closing a menu counts as activity, like a key press.
    state.fire()
    assert state.spoken == []
    integration._last_key -= 3.1
    state.fire()
    assert state.spoken == ["1 meeting sync item needs review. Opening review."]
    menu.Destroy()


def test_review_button_stays_enabled_while_open_and_focus_returns(idle_integration,
                                                                  monkeypatch):
    from perspective_meetings import folder_sync_integration as integration_module

    state = idle_integration
    integration = state.integration
    panel = wx.Panel(state.frame)
    root = wx.BoxSizer(wx.VERTICAL)
    integration.add_controls(panel, root)
    panel.SetSizer(root)
    integration.review_count = 2
    integration._update_controls()
    integration._review_open = True
    integration._update_controls()
    assert integration.review_button.IsEnabled()

    class Dialog:
        remaining = 1
        closing_message = "Group resolved. No more sync items need review."

        def __init__(self, *_args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def ShowModal(self):
            return wx.ID_OK

    from perspective_meetings import folder_sync_ui
    monkeypatch.setattr(folder_sync_ui, "ConflictGroupsDialog", Dialog)
    delays = []
    monkeypatch.setattr(integration_module.speech, "announce",
                        lambda text, *_a, **k: state.spoken.append(text)
                        or delays.append(k.get("delay_ms", 0)))
    later = []
    monkeypatch.setattr(integration_module.wx, "CallAfter",
                        lambda function, *args: later.append((function, args)))
    focused = []
    integration.review_button.SetFocus = lambda: focused.append("review")
    integration._show_review(("group",), None, integration.review_button)
    assert not integration._review_open and integration.review_count == 1
    assert state.spoken[-1] == "Group resolved. No more sync items need review."
    assert delays[-1] == 300
    monkeypatch.setattr(integration.review_button, "IsShownOnScreen", lambda: True)
    for function, args in later:
        function(*args)
    assert focused == ["review"]


def test_check_error_in_status_is_redacted(idle_integration):
    integration = idle_integration.integration
    integration._deliver(
        None, OSError("https://zoom.us/j/1?pwd=SECRET Passcode: 424242 unreadable"), 1)
    assert "SECRET" not in integration.status and "424242" not in integration.status
    assert "zoom" not in integration.status


def test_just_tell_me_only_announces(idle_integration):
    state = idle_integration
    state.integration.runtime.config.open_review = False
    state.integration._deliver(_result(blocked=2), None, 1)
    assert state.spoken == [
        "2 meeting sync items need review. Press Ctrl+Shift+R to review."
    ]
    assert state.opened == [] and not state.timers


def test_review_button_enables_with_items_and_moves_focus_first(idle_integration):
    state = idle_integration
    integration = state.integration
    panel = wx.Panel(state.frame)
    root = wx.BoxSizer(wx.VERTICAL)
    integration.add_controls(panel, root)
    panel.SetSizer(root)
    assert integration.review_button.GetLabel() == "Revie&w Sync Conflicts…"
    assert not integration.review_button.IsEnabled()
    integration.runtime.config.open_review = False
    integration._deliver(_result(conflicts=1), None, 1)
    assert integration.review_button.IsEnabled()
    focused = []
    integration.review_button.HasFocus = lambda: True
    integration.read_status_button.SetFocus = lambda: focused.append(1)
    integration._deliver(_result(), None, 1)
    assert focused == [1] and not integration.review_button.IsEnabled()


def test_review_sync_conflicts_menu_command(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from perspective_meetings.app import MainFrame

    app = wx.GetApp() or wx.App(False)
    database = tmp_path / "meetings.db"
    frame = MainFrame(Library(database), database)
    try:
        commands = [command for command in frame.commands
                    if command.shortcut == "Ctrl+Shift+R"]
        assert [command.title for command in commands] == ["Review Sync Conflicts"]
        command, = commands
        labels = [item.GetItemLabel() for item, _command in frame.menu_items]
        assert "Re&view Sync Conflicts...\tCtrl+Shift+R" in labels
        assert command.reason() == "Configure meeting folder sync in Preferences first."
        sync = frame.folder_sync
        monkeypatch.setattr(sync.runtime, "config",
                            SimpleNamespace(connected=True, paused=False, open_review=True))
        assert command.reason() == "No meeting sync conflicts need review."
        sync.review_count = 2
        assert command.reason() == ""
        opened = []
        monkeypatch.setattr(sync, "open_review", lambda: opened.append(1))
        frame.execute(command)
        assert opened == [1]
    finally:
        frame.folder_sync.runtime.config = None
        frame.Close()
        app.ProcessPendingEvents()
