"""Standalone modeless reminders. All methods must run on the wx GUI thread.

The caller owns this frame's lifetime (call Destroy on application shutdown),
persists snoozes/dismissals, opens meetings, and supplies refreshed snapshots.
Closing merely hides the frame; callbacks never implicitly remove list items.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from itertools import pairwise

import wx

from .context_help import handle_context_help_key, set_context_help


def _minutes(value: object) -> int:
    text = str(value).strip()
    if (isinstance(value, bool) or not text.isascii() or not text.isdecimal()
            or not 1 <= int(text) <= 1440):
        raise ValueError("Enter a whole number of minutes from 1 to 1440.")
    return int(text)


class ReminderWindow(wx.Frame):
    """ReminderWindow(owner, on_join, on_snooze, on_dismiss, snooze_minutes=5).

    owner is retained for application context, NOT used as a native parent:
    an unowned normal Windows frame gets its own taskbar/Alt+Tab entry.
    Construction and set_reminders never show, activate, or focus the window.
    """

    def __init__(
        self,
        owner: wx.Window | None,
        on_join: Callable[[str], None],
        on_snooze: Callable[[str, int], None],
        on_dismiss: Callable[[str], None],
        snooze_minutes: int = 5,
    ):
        minutes = _minutes(snooze_minutes)
        if not all(callable(callback) for callback in (on_join, on_snooze, on_dismiss)):
            raise TypeError("Reminder callbacks must be callable.")
        super().__init__(None, title="Perspective Meetings — Reminders",
                         style=wx.DEFAULT_FRAME_STYLE)
        self.owner = owner
        self._on_join = on_join
        self._on_snooze = on_snooze
        self._on_dismiss = on_dismiss
        self._items: list[dict] = []

        panel = wx.Panel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(panel, label="&Reminders:"), 0, wx.ALL, 10)
        self.reminders = wx.ListCtrl(panel, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        for index, (label, width) in enumerate(
            (("Meeting", 240), ("Source", 120), ("Starts", 160), ("Join availability", 150))
        ):
            self.reminders.InsertColumn(index, label, width=self.FromDIP(width))
        root.Add(self.reminders, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        interval = wx.BoxSizer(wx.HORIZONTAL)
        interval.Add(wx.StaticText(panel, label="Snooze &minutes (1–1440):"), 0,
                     wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.snooze_interval = wx.ComboBox(
            panel, value=str(minutes), choices=["1", "5", "10", "15", "30", "60", "120"],
            style=wx.CB_DROPDOWN,
        )
        interval.Add(self.snooze_interval, 1, wx.EXPAND)
        root.Add(interval, 0, wx.EXPAND | wx.ALL, 10)
        actions = wx.BoxSizer(wx.HORIZONTAL)
        self.join_button = wx.Button(panel, label="&Join Meeting")
        self.snooze_button = wx.Button(panel, label="&Snooze")
        self.dismiss_button = wx.Button(panel, label="&Dismiss")
        self.hide_button = wx.Button(panel, wx.ID_CLOSE, label="&Hide")
        for button in (self.join_button, self.snooze_button, self.dismiss_button,
                       self.hide_button):
            actions.Add(button, 0, wx.RIGHT, 8)
        root.Add(actions, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(panel, label="&Status:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.status = wx.TextCtrl(panel, value="No reminders.",
                                  style=wx.TE_READONLY | wx.TE_MULTILINE)
        root.Add(self.status, 0, wx.EXPAND | wx.ALL, 10)
        panel.SetSizer(root)
        frame_sizer = wx.BoxSizer(wx.VERTICAL)
        frame_sizer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(frame_sizer)
        self.SetMinSize(self.FromDIP((620, 340)))
        self.SetSize(self.FromDIP((760, 400)))
        # Creation order is also reading order; make the interactive order explicit.
        controls = (self.reminders, self.snooze_interval, self.join_button,
                    self.snooze_button, self.dismiss_button, self.hide_button, self.status)
        for before, after in pairwise(controls):
            after.MoveAfterInTabOrder(before)
        self.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_selection, self.reminders)
        self.Bind(wx.EVT_LIST_ITEM_DESELECTED, self._on_selection, self.reminders)
        self.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_join, self.reminders)
        self.Bind(wx.EVT_BUTTON, self.on_join, self.join_button)
        self.Bind(wx.EVT_BUTTON, self.on_snooze, self.snooze_button)
        self.Bind(wx.EVT_BUTTON, self.on_dismiss, self.dismiss_button)
        self.Bind(wx.EVT_BUTTON, self._on_hide, self.hide_button)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_CTRL, ord("J"), self.join_button.GetId()),
            (wx.ACCEL_CTRL, ord("S"), self.snooze_button.GetId()),
            (wx.ACCEL_CTRL, ord("D"), self.dismiss_button.GetId()),
        ]))
        # Accelerator commands arrive as menu events.
        self.Bind(wx.EVT_MENU, self.on_join, id=self.join_button.GetId())
        self.Bind(wx.EVT_MENU, self.on_snooze, id=self.snooze_button.GetId())
        self.Bind(wx.EVT_MENU, self.on_dismiss, id=self.dismiss_button.GetId())
        set_context_help(self, {
            self.reminders: "Use arrow keys to select a reminder. Enter or double-click "
                            "joins when available. Title, source, start and join availability "
                            "are shown in columns.",
            self.snooze_interval: "Choose or type whole minutes from 1 to 1440, then Snooze.",
            self.join_button: "Join the selected meeting (Ctrl+J), if available.",
            self.snooze_button: "Snooze the selected reminder (Ctrl+S) for the chosen interval.",
            self.dismiss_button: "Dismiss the selected reminder (Ctrl+D).",
            self.hide_button: "Hide this window without dismissing reminders.",
            self.status: "Reminder count, action results and validation errors.",
        }, "This modeless reminder window leaves the main application usable. "
           "Tab moves between controls. Escape or Close hides without dismissing. "
           "Press F1 for help. The application handles all reminder actions.",
           title="Reminder Window Help")
        self._update_buttons()

    def set_reminders(self, items: Iterable[Mapping]) -> None:
        """Replace a snapshot atomically, preserving selection by stable key.

        Each item requires key/title/source/start_text strings and can_join bool.
        Invalid snapshots raise ValueError without changing the current list.
        No private values are included in errors, and input mappings are copied.
        """
        records = []
        keys = set()
        for item in items:
            if (not isinstance(item, Mapping)
                    or any(not isinstance(item.get(field), str)
                           for field in ("key", "title", "source", "start_text"))
                    or not item["key"]
                    or not isinstance(item.get("can_join"), bool)
                    or item["key"] in keys):
                raise ValueError("Reminders require unique nonempty string keys, text fields "
                                 "and a boolean can_join.")
            keys.add(item["key"])
            records.append({field: item[field] for field in
                            ("key", "title", "source", "start_text", "can_join")})
        old_index = self.reminders.GetFirstSelected()
        selected = self._selected()
        selected_key = selected["key"] if selected else None
        self.Freeze()
        try:
            self._items = records
            self.reminders.DeleteAllItems()
            for index, item in enumerate(records):
                self.reminders.InsertItem(index, item["title"])
                self.reminders.SetItem(index, 1, item["source"])
                self.reminders.SetItem(index, 2, item["start_text"])
                self.reminders.SetItem(index, 3,
                                       "Available" if item["can_join"] else "Not available")
            if records:
                index = next((i for i, item in enumerate(records)
                              if item["key"] == selected_key),
                             min(max(old_index, 0), len(records) - 1))
                self.reminders.Select(index)
            self._update_buttons()
            self._set_status(f"{len(records)} reminder(s)." if records else "No reminders.")
            self.Layout()
        finally:
            self.Thaw()

    def show_for_due(self) -> None:
        """Explicitly present/activate on a due event; never called by refresh."""
        if self.IsIconized():
            self.Iconize(False)
        self.Show()
        self.Raise()
        self.reminders.SetFocus()

    def _selected(self) -> dict | None:
        index = self.reminders.GetFirstSelected()
        return self._items[index] if 0 <= index < len(self._items) else None

    def _update_buttons(self) -> None:
        item = self._selected()
        self.join_button.Enable(bool(item and item["can_join"]))
        self.snooze_button.Enable(item is not None)
        self.dismiss_button.Enable(item is not None)

    def _on_selection(self, event: wx.ListEvent) -> None:
        self._update_buttons()
        event.Skip()

    def _set_status(self, message: str) -> None:
        self.status.ChangeValue(message)
        if wx.Platform == "__WXMSW__":
            wx.Accessible.NotifyEvent(wx.ACC_EVENT_OBJECT_VALUECHANGE, self.status,
                                      wx.OBJID_CLIENT, wx.ACC_SELF)

    def _act(self, action: str) -> None:
        item = self._selected()
        if item is None:
            self._set_status("Select a reminder first.")
            return
        if action == "join" and not item["can_join"]:
            self._set_status("Joining is not available for this reminder.")
            return
        if action == "snooze":
            try:
                minutes = _minutes(self.snooze_interval.GetValue())
            except ValueError as exc:
                self._set_status(str(exc))
                self.snooze_interval.SetFocus()
                return
        try:
            if action == "join":
                self._on_join(item["key"])
            elif action == "snooze":
                self._on_snooze(item["key"], minutes)
            else:
                self._on_dismiss(item["key"])
        except (ValueError, OSError, RuntimeError):
            # Callback errors may contain meeting links or account information.
            self._set_status("The reminder action failed. Please try again.")
            self.status.SetFocus()
            return
        self._set_status("Reminder action sent to the application.")

    def on_join(self, event: wx.CommandEvent | None) -> None:
        self._act("join")

    def on_snooze(self, event: wx.CommandEvent | None) -> None:
        self._act("snooze")

    def on_dismiss(self, event: wx.CommandEvent | None) -> None:
        self._act("dismiss")

    def _on_hide(self, event: wx.CommandEvent | None) -> None:
        self.Hide()

    def _on_close(self, event: wx.CloseEvent) -> None:
        self.Hide()
        if event.CanVeto():
            event.Veto()

    def _on_key(self, event: wx.KeyEvent) -> None:
        if handle_context_help_key(self, event):
            return
        if event.GetKeyCode() == wx.WXK_ESCAPE and event.GetModifiers() == wx.MOD_NONE:
            self.Hide()
            return
        event.Skip()
