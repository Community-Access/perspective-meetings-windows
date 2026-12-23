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
