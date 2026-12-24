"""Small, offline, focus-sensitive help dialogs for the wx application."""

from __future__ import annotations

import wx


class ContextHelpDialog(wx.Dialog):
    """Accessible, non-destructive viewer for one short help topic."""

    def __init__(self, parent: wx.Window, title: str, message: str):
        super().__init__(
            parent,
            title=title,
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        root = wx.BoxSizer(wx.VERTICAL)
        self.help_text = wx.TextCtrl(
            self, value=message, name="Help text",
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2,
            size=self.FromDIP((560, 220)),
        )
        root.Add(self.help_text, 1, wx.EXPAND | wx.ALL, 12)
        buttons = wx.StdDialogButtonSizer()
        close = wx.Button(self, wx.ID_OK, label="Close")
        close.SetDefault()
        buttons.AddButton(close)
        buttons.Realize()
        root.Add(buttons, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((360, 220)))
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)
        self.Bind(wx.EVT_SHOW, self.on_show)

    def on_show(self, event: wx.ShowEvent) -> None:
        if event.IsShown():
            self.help_text.SetFocus()
        event.Skip()

    def on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_F1:
            return
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_OK)
        else:
            event.Skip()


_STANDARD_BUTTON_IDS = {
    "ok": wx.ID_OK, "cancel": wx.ID_CANCEL, "close": wx.ID_CLOSE,
    "yes": wx.ID_YES, "no": wx.ID_NO,
}


def standard_buttons(window: wx.Window, **topics: str) -> dict[wx.Window, str]:
    """Topics for a window's standard buttons, found by their stock IDs.

    ``standard_buttons(dialog, ok="Save the folder.", cancel="...")`` returns
    entries for a topics dict. Buttons a window does not have are skipped.
    """
    found: dict[wx.Window, str] = {}
    for name, text in topics.items():
        button = window.FindWindow(_STANDARD_BUTTON_IDS[name])
        if button is not None:
            found[button] = text
    return found


def first_child(window: wx.Window, kind: type) -> wx.Window | None:
    """The first direct child of ``kind``: the field of a stock wx dialog."""
    return next((child for child in window.GetChildren() if isinstance(child, kind)), None)


def set_context_help(
    window: wx.Window,
    topics: dict[wx.Window, str],
    fallback: str,
    *,
    title: str = "Help",
) -> None:
    """Associate concise help with controls.

    Every focusable control should have its own topic: F1 then says what that
    control does, followed by ``fallback`` (the window's purpose).
    tests/test_f1_help_coverage.py fails on a control without one.
    """
    topics.pop(None, None)  # first_child found nothing; keep the dict's identity
    window._context_help_topics = topics
    window._context_help_fallback = fallback
    window._context_help_title = title


def _help_chain(window: wx.Window, focused: wx.Window | None) -> list[wx.Window]:
    """The focused window and its parents, innermost first, ending at ``window``.

    A focused window outside ``window`` yields ``[window]`` alone.
    """
    chain: list[wx.Window] = []
    node = focused
    while node is not None:
        chain.append(node)
        if node is window:
            return chain
        node = node.GetParent()
    return [window]


def context_help_for(window: wx.Window, focused: wx.Window | None = None) -> str:
    """Return help for the focused control, or the window's sensible fallback.

    Topics are looked up in the window and in any panel between it and the
    focused control that installed its own topics (an embedded calendar or
    contact editor, for example). The focused control itself is tried first;
    then its parents, so the inner part of a composite control (a collapsible
    pane's header) answers with the composite's topic.
    """
    if focused is None:
        focused = wx.Window.FindFocus()
    chain = _help_chain(window, focused)
    owners = [node for node in chain if hasattr(node, "_context_help_topics")]
    for node in chain:
        for owner in owners:
            topic = owner._context_help_topics.get(node)
            if topic:
                return topic
    return getattr(window, "_context_help_fallback", "")


def show_context_help(window: wx.Window, focused: wx.Window | None = None) -> None:
    """Show help without closing the parent or reading/modifying its control data."""
    target_focus = focused if focused is not None else wx.Window.FindFocus()
    message = context_help_for(window, target_focus)
    if not message:
        return
    fallback = getattr(window, "_context_help_fallback", "")
    if fallback and message != fallback:
        # The QUILL family order: the focused control first, because that is
        # what the user asked about, then the window's purpose.
        message = f"About this control\n\n{message}\n\nAbout this window\n\n{fallback}"
    title = getattr(window, "_context_help_title", "Help")
    with ContextHelpDialog(window, title, message) as dialog:
        dialog.ShowModal()
    if target_focus and not target_focus.IsBeingDeleted() and target_focus.IsEnabled():
        target_focus.SetFocus()


def handle_context_help_key(window: wx.Window, event: wx.KeyEvent) -> bool:
    """Handle unmodified F1; return True when consumed."""
    if event.GetKeyCode() != wx.WXK_F1 or event.GetModifiers() != wx.MOD_NONE:
        return False
    show_context_help(window)
    return True


def bind_context_help(
    window: wx.Window,
    topics: dict[wx.Window, str],
    fallback: str,
    *,
    title: str = "Help",
) -> None:
    """Install control topics and a top-level F1 handler."""
    set_context_help(window, topics, fallback, title=title)
    window.Bind(wx.EVT_CHAR_HOOK, lambda event: _on_context_help_key(window, event))


def _on_context_help_key(window: wx.Window, event: wx.KeyEvent) -> None:
    if not handle_context_help_key(window, event):
        event.Skip()
