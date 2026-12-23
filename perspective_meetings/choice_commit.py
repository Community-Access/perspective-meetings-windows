"""Choices whose change is expensive apply on Enter, focus-out or a mouse pick.

On Windows a closed ``wx.Choice`` reports ``EVT_CHOICE`` for every arrow key.
For choices that reload data or reach the network, arrowing must only preview
the value; the person commits it explicitly. Escape restores the applied value.

Focus moving to the dialog's Cancel or Close button (``wx.ID_CANCEL``,
``wx.ID_CLOSE`` or the window's escape button) also restores it instead of
applying: that button is Escape's button, and the person heading for it is
leaving, not choosing. Every choice bound here sits in a dialog whose Close is
``wx.ID_CANCEL`` (Calendar, iCloud Contacts, Folder Sync, Sync Conflicts), and
in Folder Sync the choice saves a setting, so applying on the way out would save
a value nobody confirmed. No commit choice is directly before its Close button
in the tab order, so Tab never lands there from the choice: Tab still applies.
"""

from __future__ import annotations

from collections.abc import Callable

import wx

_BROWSE_KEYS = frozenset({
    wx.WXK_UP, wx.WXK_DOWN, wx.WXK_LEFT, wx.WXK_RIGHT, wx.WXK_HOME, wx.WXK_END,
    wx.WXK_PAGEUP, wx.WXK_PAGEDOWN, wx.WXK_NUMPAD_UP, wx.WXK_NUMPAD_DOWN,
})
_ENTER_KEYS = frozenset({wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER})


class CommitChoice:
    """Bind ``commit`` so it runs only when a new value is explicitly applied."""

    def __init__(self, choice: wx.Choice, commit: Callable[[], object], *,
                 on_pending: Callable[[str], object] | None = None):
        self.choice = choice
        self._commit = commit
        self._on_pending = on_pending
        self.applied = choice.GetSelection()
        self._keyboard = False
        self._hinted = False
        choice.Bind(wx.EVT_CHOICE, self._on_choice)
        # Char hook runs before a dialog's default button or Escape handling.
        choice.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        choice.Bind(wx.EVT_LEFT_DOWN, self._on_mouse)
        # Picking from the open drop-down (mouse, or Alt+Down then Enter) applies on close.
        choice.Bind(wx.EVT_COMBOBOX_CLOSEUP, self._on_closeup)
        choice.Bind(wx.EVT_KILL_FOCUS, self._on_kill_focus)

    @property
    def pending(self) -> bool:
        return self.choice.GetSelection() != self.applied

    def sync(self) -> None:
        """Accept the current selection as applied (after a programmatic change)."""
        self.applied = self.choice.GetSelection()

    def apply(self) -> bool:
        if not self.pending:
            return False
        self.applied = self.choice.GetSelection()
        self._hinted = False
        self._commit()
        return True

    def revert(self) -> bool:
        if not self.pending:
            return False
        self.choice.SetSelection(self.applied)
        return True

    def _on_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key in _ENTER_KEYS and not event.HasAnyModifiers():
            if not self.apply():
                event.Skip()  # nothing pending: let Enter reach the default button
            return
        if key == wx.WXK_ESCAPE and self.revert():
            self._hinted = False
            if self._on_pending is not None:
                self._on_pending(f"Kept {self._applied_text()}.")
            return
        self._keyboard = key in _BROWSE_KEYS or (
            not event.HasAnyModifiers() and 32 <= key < 127)
        event.Skip()

    def _applied_text(self) -> str:
        if 0 <= self.applied < self.choice.GetCount():
            return self.choice.GetString(self.applied)
        return "the current value"

    def _on_closeup(self, event: wx.CommandEvent) -> None:
        self._keyboard = False
        wx.CallAfter(self._apply_if_alive)
        event.Skip()

    def _on_mouse(self, event: wx.MouseEvent) -> None:
        self._keyboard = False
        event.Skip()

    def _on_choice(self, _event: wx.CommandEvent) -> None:
        if self._keyboard and self.choice.HasFocus():
            if self._on_pending is not None and self.pending and not self._hinted:
                self._hinted = True  # say how to apply once, not on every arrow press
                self._on_pending(
                    f"{self.choice.GetStringSelection()}: press Enter or Tab to apply, "
                    f"Escape to keep {self._applied_text()}.")
            return
        self.apply()

    def _on_kill_focus(self, event: wx.FocusEvent) -> None:
        self._keyboard = False
        if self._is_leave_button(event.GetWindow()):
            self.revert()
            self._hinted = False
        else:
            # Run after focus has moved so a dialog opened by commit doesn't fight it.
            wx.CallAfter(self._apply_if_alive)
        event.Skip()

    def _is_leave_button(self, window) -> bool:
        """Whether *window* is the Cancel or Close button of the choice's window."""
        if not isinstance(window, wx.Button):
            return False
        ids = {wx.ID_CANCEL, wx.ID_CLOSE}
        top = wx.GetTopLevelParent(self.choice)
        if isinstance(top, wx.Dialog) and top.GetEscapeId() not in (wx.ID_ANY, wx.ID_NONE):
            ids.add(top.GetEscapeId())
        return window.GetId() in ids

    def _apply_if_alive(self) -> None:
        try:
            if self.choice and not self.choice.IsBeingDeleted():
                self.apply()
        except RuntimeError:
            pass


def bind_commit_choice(choice, commit, *, on_pending=None) -> CommitChoice:
    return CommitChoice(choice, commit, on_pending=on_pending)
