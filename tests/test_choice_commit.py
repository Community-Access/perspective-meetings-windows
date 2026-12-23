import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
wx = pytest.importorskip("wx")

from perspective_meetings.choice_commit import CommitChoice


@pytest.fixture
def frame():
    app = wx.GetApp() or wx.App(False)
    window = wx.Frame(None)
    yield window
    window.Destroy()
    del app


def key(choice, code):
    event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    event.SetEventObject(choice)
    event.SetId(choice.GetId())
    event.SetKeyCode(code)
    choice.GetEventHandler().ProcessEvent(event)


def select(choice, index):
    choice.SetSelection(index)
    event = wx.CommandEvent(wx.wxEVT_CHOICE, choice.GetId())
    event.SetEventObject(choice)
    event.SetInt(index)
    choice.GetEventHandler().ProcessEvent(event)


def test_arrow_previews_enter_applies_escape_reverts(frame, monkeypatch):
    choice = wx.Choice(frame, choices=["Day", "Week", "Month"])
    choice.SetSelection(0)
    applied, hints = [], []
    commit = CommitChoice(choice, lambda: applied.append(choice.GetStringSelection()),
                          on_pending=hints.append)
    monkeypatch.setattr(choice, "HasFocus", lambda: True)

    key(choice, wx.WXK_DOWN)
    select(choice, 1)
    assert applied == [] and commit.pending
    assert "press Enter or Tab to apply" in hints[-1]

    key(choice, wx.WXK_RETURN)
    assert applied == ["Week"] and not commit.pending

    key(choice, wx.WXK_DOWN)
    select(choice, 2)
    key(choice, wx.WXK_ESCAPE)
    assert choice.GetSelection() == 1 and applied == ["Week"]
    assert hints[-1] == "Kept Week."


def test_mouse_pick_applies_immediately(frame, monkeypatch):
    choice = wx.Choice(frame, choices=["Local", "iCloud"])
    choice.SetSelection(0)
    applied = []
    CommitChoice(choice, lambda: applied.append(choice.GetStringSelection()))
    monkeypatch.setattr(choice, "HasFocus", lambda: True)
    choice.GetEventHandler().ProcessEvent(wx.MouseEvent(wx.wxEVT_LEFT_DOWN))
    select(choice, 1)
    assert applied == ["iCloud"]


def test_focus_out_applies_pending_value(frame, monkeypatch):
    choice = wx.Choice(frame, choices=["A", "B"])
    choice.SetSelection(0)
    applied = []
    commit = CommitChoice(choice, lambda: applied.append(choice.GetStringSelection()))
    monkeypatch.setattr(choice, "HasFocus", lambda: True)
    key(choice, wx.WXK_DOWN)
    select(choice, 1)
    assert applied == []
    commit._apply_if_alive()  # what the deferred kill-focus handler runs
    assert applied == ["B"]


def test_programmatic_sync_prevents_spurious_commit(frame):
    choice = wx.Choice(frame, choices=["A", "B"])
    choice.SetSelection(0)
    applied = []
    commit = CommitChoice(choice, lambda: applied.append(1))
    choice.SetSelection(1)
    commit.sync()
    commit._apply_if_alive()
    assert applied == []


def test_dropdown_closeup_applies(frame, monkeypatch):
    choice = wx.Choice(frame, choices=["A", "B"])
    choice.SetSelection(0)
    applied = []
    commit = CommitChoice(choice, lambda: applied.append(choice.GetStringSelection()))
    monkeypatch.setattr(choice, "HasFocus", lambda: True)
    key(choice, wx.WXK_DOWN)
    select(choice, 1)
    assert applied == []
    choice.GetEventHandler().ProcessEvent(
        wx.CommandEvent(wx.wxEVT_COMBOBOX_CLOSEUP, choice.GetId()))
    commit._apply_if_alive()
    assert applied == ["B"]


def kill_focus(choice, target):
    event = wx.FocusEvent(wx.wxEVT_KILL_FOCUS, choice.GetId())
    event.SetEventObject(choice)
    event.SetWindow(target)
    choice.GetEventHandler().ProcessEvent(event)


@pytest.mark.parametrize("button_id", [wx.ID_CANCEL, wx.ID_CLOSE])
def test_focus_to_cancel_or_close_reverts_the_preview(frame, monkeypatch, button_id):
    dialog = wx.Dialog(frame)
    try:
        choice = wx.Choice(dialog, choices=["Open for review", "Only announce"])
        choice.SetSelection(0)
        leave = wx.Button(dialog, button_id, "Close")
        other = wx.Button(dialog, label="Review")
        applied = []
        commit = CommitChoice(choice, lambda: applied.append(choice.GetStringSelection()))
        monkeypatch.setattr(choice, "HasFocus", lambda: True)
        key(choice, wx.WXK_DOWN)
        select(choice, 1)
        kill_focus(choice, leave)
        wx.GetApp().ProcessPendingEvents()
        assert applied == [] and choice.GetSelection() == 0 and not commit.pending
        # Moving anywhere else still applies, as Tab does.
        key(choice, wx.WXK_DOWN)
        select(choice, 1)
        kill_focus(choice, other)
        commit._apply_if_alive()
        assert applied == ["Only announce"]
    finally:
        dialog.Destroy()


def _next_tab_stop(control):
    siblings = list(control.GetParent().GetChildren())
    for window in siblings[siblings.index(control) + 1:]:
        if window.AcceptsFocusFromKeyboard() and not isinstance(window, wx.StaticText):
            return window
    return None


def test_tab_from_a_commit_choice_never_lands_on_close(frame, tmp_path):
    """The revert rule relies on Tab never going straight from a commit choice to Close."""
    from pathlib import Path

    from perspective_meetings import folder_sync_ui
    from perspective_meetings.calendar_store import CalendarStore
    from perspective_meetings.calendar_ui import CalendarDialog

    package = Path(__file__).resolve().parents[1] / "perspective_meetings"
    users = sorted(p.name for p in package.glob("*.py") if p.name != "choice_commit.py"
                   and "bind_commit_choice(" in p.read_text(encoding="utf-8"))
    # A new user of bind_commit_choice must be added to the checks below.
    assert users == ["calendar_ui.py", "folder_sync_ui.py", "icloud_contacts_ui.py"]
    leave = {wx.ID_CANCEL, wx.ID_CLOSE}
    sync = folder_sync_ui.FolderSyncDialog(frame, tmp_path / "db", tmp_path / "cfg",
                                           lambda: None)
    try:
        assert _next_tab_stop(sync.review_mode_commit.choice).GetId() not in leave
    finally:
        sync.Destroy()
    store = CalendarStore(tmp_path / "meetings.sqlite3")
    calendar = CalendarDialog(None, store)
    try:
        for commit in calendar._commit_choices:
            assert _next_tab_stop(commit.choice).GetId() not in leave
    finally:
        calendar.Destroy()
        store.close()
