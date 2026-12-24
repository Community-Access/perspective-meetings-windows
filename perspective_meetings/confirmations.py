"""Optional, per-action confirmation prompts."""

import json
import os
import tempfile
from pathlib import Path

import wx

from .context_help import bind_context_help


def _path(parent):
    while parent is not None:
        preferences = getattr(parent, "preferences_path", None)
        if preferences is not None:
            return Path(preferences).parent / "confirmation-prompts.json"
        database = getattr(parent, "database_path", None)
        if database is not None:
            return Path(database).parent / "confirmation-prompts.json"
        parent = parent.GetParent()
    return None


def _load(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    except (OSError, UnicodeError, ValueError):
        raise ValueError("Could not read saved confirmation preferences.") from None
    if not isinstance(data, list) or any(not isinstance(item, str) for item in data):
        raise ValueError("Saved confirmation preferences are invalid.")
    return set(data)


def _save(path, keys):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False, prefix=".confirmations-") as stream:
            temporary = Path(stream.name)
            json.dump(sorted(keys), stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class ConfirmationDialog(wx.Dialog):
    def __init__(self, parent, message, title, *, can_remember):
        super().__init__(parent, title=title)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Confirmation details:"), 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)
        text = wx.TextCtrl(self, value=message, style=wx.TE_READONLY | wx.TE_MULTILINE,
                           size=self.FromDIP((560, 160)))
        root.Add(text, 0, wx.ALL | wx.EXPAND, 12)
        self.remember = wx.CheckBox(self, label="Do not show this confirmation again")
        self.remember.Enable(can_remember)
        root.Add(self.remember, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)
        buttons = wx.StdDialogButtonSizer()
        yes = wx.Button(self, wx.ID_YES, "&Yes")
        no = wx.Button(self, wx.ID_NO, "&No")
        buttons.AddButton(yes)
        buttons.AddButton(no)
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 12)
        self.SetSizerAndFit(root)
        self.Bind(wx.EVT_BUTTON, lambda _event: self.EndModal(wx.ID_YES), yes)
        self.Bind(wx.EVT_BUTTON, lambda _event: self.EndModal(wx.ID_NO), no)
        no.SetDefault()
        bind_context_help(self, {
            text: "The full question, as read-only text you can read line by line or copy. "
                  "Nothing happens until you choose Yes or No.",
            self.remember: "Check this before choosing Yes to skip this question next time "
                           "and go ahead without asking. Restore confirmation prompts in "
                           "Preferences brings every skipped question back.",
            yes: "Go ahead with the action described above.",
            no: "Do not go ahead; nothing changes. This is the default button.",
        }, "Confirm an action before it happens.", title=f"{title} Help")
        text.SetFocus()


def confirm(parent, key, message, title):
    path = _path(parent)
    keys = set()
    if path is not None:
        try:
            keys = _load(path)
        except ValueError as exc:
            wx.MessageBox(str(exc) + " This confirmation will still be shown.",
                          title, wx.OK | wx.ICON_WARNING, parent)
            path = None
    if key in keys:
        return True
    if path is None:
        return wx.MessageBox(message, title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                             parent) == wx.YES
    with ConfirmationDialog(parent, message, title, can_remember=path is not None) as dialog:
        if dialog.ShowModal() != wx.ID_YES:
            return False
        if dialog.remember.GetValue() and path is not None:
            try:
                _save(path, keys | {key})
            except OSError:
                wx.MessageBox("Could not save this preference. The confirmation will appear again.",
                              title, wx.OK | wx.ICON_WARNING, parent)
    return True


def reset(parent):
    path = _path(parent)
    if path is None:
        raise OSError("Confirmation preference storage is unavailable.")
    path.unlink(missing_ok=True)
