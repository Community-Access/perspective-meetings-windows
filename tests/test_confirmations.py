from types import SimpleNamespace

import pytest

wx = pytest.importorskip("wx")
from perspective_meetings import confirmations


def test_confirmation_remembers_only_yes_and_can_be_reset(tmp_path, monkeypatch):
    parent = SimpleNamespace(database_path=tmp_path / "meetings.sqlite3")
    responses = [wx.ID_NO, wx.ID_YES]
    shown = []

    class Dialog:
        def __init__(self, _parent, message, _title, *, can_remember):
            shown.append(message)
            assert can_remember
            self.remember = SimpleNamespace(GetValue=lambda: True)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            return responses.pop(0)

    monkeypatch.setattr(confirmations, "ConfirmationDialog", Dialog)
    assert not confirmations.confirm(parent, "export", "Private details", "Export")
    assert not (tmp_path / "confirmation-prompts.json").exists()
    assert confirmations.confirm(parent, "export", "Private details", "Export")
    assert confirmations.confirm(parent, "export", "Different details", "Export")
    assert shown == ["Private details", "Private details"]
    assert "Private details" not in (tmp_path / "confirmation-prompts.json").read_text()
    confirmations.reset(parent)
    assert not (tmp_path / "confirmation-prompts.json").exists()


def test_invalid_confirmation_preferences_never_skip(tmp_path, monkeypatch):
    parent = SimpleNamespace(database_path=tmp_path / "meetings.sqlite3")
    (tmp_path / "confirmation-prompts.json").write_text("bad", encoding="utf-8")
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda message, *_args: messages.append(message) or wx.NO)
    assert not confirmations.confirm(parent, "export", "Confirm?", "Export")
    assert len(messages) == 2


def test_confirmation_buttons_and_checkbox_are_keyboard_accessible(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = confirmations.ConfirmationDialog(None, "Confirm?", "Confirm", can_remember=True)
    ended = []
    monkeypatch.setattr(dialog, "EndModal", ended.append)
    try:
        assert dialog.remember.IsEnabled()
        assert not dialog.remember.GetValue()
        event = wx.CommandEvent(wx.wxEVT_BUTTON, wx.ID_NO)
        dialog.GetEventHandler().ProcessEvent(event)
        assert ended == [wx.ID_NO]
        event = wx.CommandEvent(wx.wxEVT_BUTTON, wx.ID_YES)
        dialog.GetEventHandler().ProcessEvent(event)
        assert ended == [wx.ID_NO, wx.ID_YES]
    finally:
        dialog.Destroy()
        del app
