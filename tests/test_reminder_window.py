"""Native-control tests using synthetic data; never show a desktop window."""

import pytest

wx = pytest.importorskip("wx")

from perspective_meetings import context_help
from perspective_meetings.reminder_window import ReminderWindow


def item(key="one", can_join=True):
    return {"key": key, "title": f"Synthetic meeting {key}", "source": "Test calendar",
            "start_text": "09:00", "can_join": can_join}


@pytest.fixture
def window():
    app = wx.GetApp() or wx.App(False)
    calls = []
    owner = wx.Frame(None)
    frame = ReminderWindow(
        owner, lambda key: calls.append(("join", key)),
        lambda key, minutes: calls.append(("snooze", key, minutes)),
        lambda key: calls.append(("dismiss", key)),
    )
    yield frame, calls
    frame.Destroy()
    owner.Destroy()
    app.ProcessPendingEvents()


def select(frame, index):
    old = frame.reminders.GetFirstSelected()
    if old >= 0:
        frame.reminders.Select(old, False)
    frame.reminders.Select(index)
    event = wx.ListEvent(wx.wxEVT_LIST_ITEM_SELECTED, frame.reminders.GetId())
    event.SetIndex(index)
    frame.reminders.GetEventHandler().ProcessEvent(event)


def test_unowned_normal_modeless_frame_and_default(window):
    frame, _ = window
    assert frame.GetParent() is None
    assert frame.owner is not None
    assert not frame.IsShown()
    assert not frame.GetWindowStyleFlag() & (
        wx.FRAME_NO_TASKBAR | wx.FRAME_TOOL_WINDOW | wx.FRAME_FLOAT_ON_PARENT)
    assert frame.snooze_interval.GetValue() == "5"
    assert not frame.join_button.IsEnabled()
    assert not frame.snooze_button.IsEnabled()
    assert not frame.dismiss_button.IsEnabled()
    assert not frame.reminders.GetWindowStyleFlag() & wx.LC_VIRTUAL


def test_snapshot_selection_columns_and_no_focus_theft(window, monkeypatch):
    frame, _ = window
    for target, name in ((frame, "Show"), (frame, "Raise"),
                         (frame.reminders, "SetFocus"), (frame.status, "SetFocus")):
        monkeypatch.setattr(target, name, lambda *_: pytest.fail("refresh stole focus"))
    original = [item(), item("two", False)]
    frame.set_reminders(original)
    original[1]["title"] = "Mutated"
    assert frame.reminders.GetItemText(1) == "Synthetic meeting two"
    select(frame, 1)
    assert not frame.join_button.IsEnabled()
    assert frame.snooze_button.IsEnabled()
    frame.set_reminders([item("two", False), item()])
    assert frame._selected()["key"] == "two"
    assert frame.reminders.GetItemText(0, 1) == "Test calendar"
    assert frame.reminders.GetItemText(0, 2) == "09:00"
    assert frame.reminders.GetItemText(0, 3) == "Not available"
    frame.set_reminders([item()])
    assert frame._selected()["key"] == "one"
    frame.set_reminders([])
    assert frame._selected() is None
    assert frame.status.GetValue() == "No reminders."
    assert not frame.dismiss_button.IsEnabled()


def test_callbacks_keep_items_and_use_keys(window):
    frame, calls = window
    frame.set_reminders([item(), item("two")])
    select(frame, 1)
    frame.on_join(None)
    frame.on_snooze(None)
    frame.on_dismiss(None)
    assert calls == [("join", "two"), ("snooze", "two", 5), ("dismiss", "two")]
    assert frame.reminders.GetItemCount() == 2


@pytest.mark.parametrize("text", ["0", "1441", "-1", "1.5", "", "abc", "５", "1e2"])
def test_invalid_snooze_surfaces_error_without_callback(window, monkeypatch, text):
    frame, calls = window
    frame.set_reminders([item()])
    focus = []
    monkeypatch.setattr(frame.snooze_interval, "SetFocus", lambda: focus.append(True))
    frame.snooze_interval.SetValue(text)
    frame.on_snooze(None)
    assert not calls
    assert "1 to 1440" in frame.status.GetValue()
    assert focus == [True]


@pytest.mark.parametrize("text, minutes", [("1", 1), ("1440", 1440), (" 15 ", 15)])
def test_valid_snooze(window, text, minutes):
    frame, calls = window
    frame.set_reminders([item()])
    frame.snooze_interval.SetValue(text)
    frame.on_snooze(None)
    assert calls == [("snooze", "one", minutes)]


def test_unavailable_join_and_empty_actions(window):
    frame, calls = window
    frame.set_reminders([item(can_join=False)])
    frame.on_join(None)
    assert "not available" in frame.status.GetValue()
    frame.set_reminders([])
    for action in (frame.on_join, frame.on_snooze, frame.on_dismiss):
        action(None)
        assert "Select" in frame.status.GetValue()
    assert not calls


def test_native_activation_button_and_accelerator_events(window):
    frame, calls = window
    frame.set_reminders([item()])
    activated = wx.ListEvent(wx.wxEVT_LIST_ITEM_ACTIVATED, frame.reminders.GetId())
    activated.SetIndex(0)
    frame.reminders.GetEventHandler().ProcessEvent(activated)
    frame.snooze_button.GetEventHandler().ProcessEvent(
        wx.CommandEvent(wx.wxEVT_BUTTON, frame.snooze_button.GetId()))
    frame.GetEventHandler().ProcessEvent(
        wx.CommandEvent(wx.wxEVT_MENU, frame.dismiss_button.GetId()))
    assert calls == [("join", "one"), ("snooze", "one", 5), ("dismiss", "one")]


def test_close_escape_and_hide_preserve_reminders(window, monkeypatch):
    frame, calls = window
    frame.set_reminders([item()])
    hidden = []
    monkeypatch.setattr(frame, "Hide", lambda: hidden.append(True))
    event = wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW)
    event.SetCanVeto(True)
    frame.GetEventHandler().ProcessEvent(event)
    assert event.GetVeto()
    escape = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    escape.SetKeyCode(wx.WXK_ESCAPE)
    frame.GetEventHandler().ProcessEvent(escape)
    frame.hide_button.GetEventHandler().ProcessEvent(
        wx.CommandEvent(wx.wxEVT_BUTTON, frame.hide_button.GetId()))
    assert hidden == [True, True, True]
    assert frame.reminders.GetItemCount() == 1
    assert not calls
    assert not frame.IsBeingDeleted()


def test_show_for_due_is_explicit_without_showing_desktop(window, monkeypatch):
    frame, _ = window
    calls = []
    monkeypatch.setattr(frame, "IsIconized", lambda: True)
    monkeypatch.setattr(frame, "Iconize", lambda value: calls.append(("iconize", value)))
    monkeypatch.setattr(frame, "Show", lambda: calls.append("show"))
    monkeypatch.setattr(frame, "Raise", lambda: calls.append("raise"))
    monkeypatch.setattr(frame.reminders, "SetFocus", lambda: calls.append("focus"))
    frame.set_reminders([item()])
    assert calls == []
    frame.show_for_due()
    assert calls == [("iconize", False), "show", "raise", "focus"]


def test_f1_help_and_reading_order(window, monkeypatch):
    frame, _ = window
    controls = (frame.reminders, frame.snooze_interval, frame.join_button,
                frame.snooze_button, frame.dismiss_button, frame.hide_button, frame.status)
    assert all(control in frame._context_help_topics for control in controls)
    assert "Enter" in context_help.context_help_for(frame, frame.reminders)
    labels = [child.GetLabel() for child in frame.reminders.GetParent().GetChildren()
              if isinstance(child, wx.StaticText)]
    assert "&Reminders:" in labels
    assert "Snooze &minutes (1–1440):" in labels
    assert "&Status:" in labels
    assert all(button.GetLabel() for button in controls[2:6])
    assert not frame.status.IsEditable()
    shown = []
    monkeypatch.setattr(context_help, "show_context_help", lambda window: shown.append(window))
    event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    event.SetKeyCode(wx.WXK_F1)
    frame.GetEventHandler().ProcessEvent(event)
    assert shown == [frame]


@pytest.mark.parametrize("error_type", [ValueError, OSError, RuntimeError])
def test_callback_failure_is_generic_and_does_not_delete(
    window, monkeypatch, caplog, error_type
):
    frame, _ = window
    frame.set_reminders([item()])

    def fail(_key):
        raise error_type("synthetic-private-value")

    frame._on_join = fail
    focus = []
    monkeypatch.setattr(frame.status, "SetFocus", lambda: focus.append(True))
    frame.on_join(None)
    assert "failed" in frame.status.GetValue()
    assert "synthetic-private-value" not in frame.status.GetValue()
    assert "synthetic-private-value" not in caplog.text
    assert focus == [True]
    assert frame.reminders.GetItemCount() == 1


@pytest.mark.parametrize("error_type", [TypeError, AssertionError, KeyError])
def test_unexpected_callback_errors_propagate(window, error_type):
    frame, _ = window
    frame.set_reminders([item()])

    def fail(_key):
        raise error_type("synthetic failure")

    frame._on_join = fail
    with pytest.raises(error_type):
        frame.on_join(None)
    assert frame.reminders.GetItemCount() == 1
    assert "action failed" not in frame.status.GetValue()


@pytest.mark.parametrize("bad", [
    [item(), item()], [dict(item(), key="")], [dict(item(), can_join=1)],
    [dict(item(), title=None)], [{}], [None],
])
def test_invalid_snapshot_is_atomic(window, bad):
    frame, _ = window
    frame.set_reminders([item()])
    with pytest.raises(ValueError):
        frame.set_reminders(bad)
    assert frame.reminders.GetItemCount() == 1
    assert frame._selected()["key"] == "one"


@pytest.mark.parametrize("minutes", [0, 1441, True, 1.5, "invalid"])
def test_invalid_initial_interval_raises_before_creating_window(window, minutes):
    frame, _ = window
    with pytest.raises(ValueError, match="1 to 1440"):
        ReminderWindow(frame.owner, lambda *_: None, lambda *_: None,
                       lambda *_: None, minutes)


def test_custom_initial_interval(window):
    frame, _ = window
    custom = ReminderWindow(frame.owner, lambda *_: None, lambda *_: None,
                            lambda *_: None, snooze_minutes=30)
    try:
        assert custom.snooze_interval.GetValue() == "30"
        assert not custom.IsShown()
    finally:
        custom.Destroy()
