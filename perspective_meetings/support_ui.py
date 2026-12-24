"""Prepare an editable support email without sending it from the app."""

import os
import platform
import re
from urllib.parse import quote

import wx

from . import __version__
from .context_help import bind_context_help, standard_buttons

SUPPORT_EMAIL = "support@community-access.org"
MAILTO_LIMIT = 1800

_SECRET_RE = re.compile(
    r"(?i)(?:api[_-]?key|token|secret|password|passphrase|auth(?:orization)?|"
    r"access[_-]?key|client[_-]?secret|cookie|session|bearer)"
    r"[\"']?\s*[=:]\s*[\"']?[^\s\"'\\]+"
)
_URL_RE = re.compile(r"(?i)\b(?:https?|zoom(?:mtg|us)?|msteams|webex|wbx|facetime(?:-audio)?)://[^\s]+")
_WINDOWS_PATH_RE = re.compile(
    r"(?i)\b[A-Z]:\\(?:Users|Documents and Settings)\\[^\\/\s\"']+(?:\\[^\\/\s\"']+)*"
)
_POSIX_HOME_RE = re.compile(r"(?<![\w.\-])/(?:home|Users)/[^/\s\"']+(?:/[^/\s\"']+)*")
_TOKEN_RE = re.compile(r"\b(?:[A-Fa-f0-9_-]{32,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})\b")


def redact_report_text(text):
    """Redact private text before it is copied or handed to a mail program."""
    text = _SECRET_RE.sub("[SECRET]", text)
    text = _URL_RE.sub("[MEETING-LINK]", text)
    text = _WINDOWS_PATH_RE.sub(r"[PATH]\\...", text)
    text = _POSIX_HOME_RE.sub("[PATH]", text)
    text = _TOKEN_RE.sub("[TOKEN]", text)
    return text


def _subject(summary):
    safe_summary = redact_report_text(' '.join(summary.split()))
    return f"[Perspective Meetings for Windows {__version__}] {safe_summary}"


def _body(category, message, expected, steps, reply, reader):
    sections = [
        ("What happened", message),
        ("What I expected", expected),
        ("Steps to reproduce", steps),
    ]
    lines = []
    for label, text in sections:
        if text.strip():
            lines.extend((label, redact_report_text(text.strip()), ""))
    lines.extend((
        "About this report",
        f"Product: Perspective Meetings for Windows {__version__}",
        f"Category: {category}",
        f"Operating system: {platform.platform()}",
    ))
    if reader != "Prefer not to say":
        lines.append(f"Screen reader: {reader}")
    if reply.strip():
        lines.append(f"Reply to: {reply.strip()}")
    return "\n".join(lines)


def _mailto(subject, body):
    return (f"mailto:{SUPPORT_EMAIL}?subject={quote(subject, safe='')}"
            f"&body={quote(body, safe='')}")


def _short_mailto(subject):
    body = ("The full message was copied to the clipboard. "
            "Paste it here with Ctrl+V.")
    suffix = "..."
    low, high = 0, len(subject)
    while low < high:
        middle = (low + high + 1) // 2
        if len(_mailto(subject[:middle] + suffix, body)) <= MAILTO_LIMIT:
            low = middle
        else:
            high = middle - 1
    return _mailto(subject[:low] + suffix, body)


def _copy(text):
    try:
        if not wx.TheClipboard.Open():
            return False
        try:
            return wx.TheClipboard.SetData(wx.TextDataObject(text))
        finally:
            wx.TheClipboard.Close()
    except (wx.wxAssertionError, OSError, RuntimeError):
        return False


class SupportDialog(wx.Dialog):
    def __init__(self, parent):
        super().__init__(parent, title="Get Help from Support",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        intro = wx.StaticText(
            self, label=f"Write to {SUPPORT_EMAIL}. Your mail program opens with a draft; "
                        "nothing is sent until you send it there. Do not include passwords "
                        "or private meeting links.")
        intro.Wrap(self.FromDIP(560))
        root.Add(intro, 0, wx.ALL | wx.EXPAND, 12)
        fields = wx.FlexGridSizer(0, 2, 8, 8)
        fields.AddGrowableCol(1, 1)

        def field(label, *, multiline=False):
            fields.Add(wx.StaticText(self, label=label), 0, wx.ALIGN_CENTER_VERTICAL)
            control = wx.TextCtrl(self, style=wx.TE_MULTILINE if multiline else 0,
                                  size=self.FromDIP((360, 65 if multiline else -1)))
            fields.Add(control, 1, wx.EXPAND)
            return control

        def choice(label, choices):
            fields.Add(wx.StaticText(self, label=label), 0, wx.ALIGN_CENTER_VERTICAL)
            control = wx.Choice(self, choices=choices)
            control.SetSelection(0)
            fields.Add(control, 1, wx.EXPAND)
            return control

        self.category = choice("&What kind of message:", (
            "Something is broken", "A question", "An accessibility problem", "An idea or request"))
        self.summary = field("&Subject:")
        self.message = field("What &happened:", multiline=True)
        self.expected = field("What you e&xpected:", multiline=True)
        self.steps = field("Steps to &reproduce:", multiline=True)
        self.reply = field("Reply &email (optional):")
        self.reader = choice("Screen re&ader:", (
            "Prefer not to say", "Not using a screen reader", "NVDA", "JAWS", "Narrator", "Other"))
        root.Add(fields, 1, wx.ALL | wx.EXPAND, 12)
        included = wx.StaticText(
            self, label="The message also includes the app version and Windows version. "
                        "No logs, contacts or meeting data are attached.")
        included.Wrap(self.FromDIP(560))
        root.Add(included, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)
        root.Add(wx.StaticText(self, label="&Preview: exactly what will be copied"),
                 0, wx.LEFT | wx.RIGHT, 12)
        self.preview = wx.TextCtrl(
            self,
            style=wx.TE_MULTILINE | wx.TE_READONLY,
            size=self.FromDIP((560, 180)),
        )
        root.Add(self.preview, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)
        buttons = wx.StdDialogButtonSizer()
        send = wx.Button(self, wx.ID_OK, "Open email draft")
        copy = wx.Button(self, label="Copy message")
        buttons.AddButton(send)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        buttons.Realize()
        root.Add(copy, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 12)
        self.SetSizerAndFit(root)
        self.Bind(wx.EVT_BUTTON, self.on_send, send)
        self.Bind(wx.EVT_BUTTON, self.on_copy, copy)
        for control in (self.category, self.summary, self.message, self.expected,
                        self.steps, self.reply, self.reader):
            event_type = wx.EVT_TEXT if isinstance(control, wx.TextCtrl) else wx.EVT_CHOICE
            control.Bind(event_type, lambda _event: self.refresh_preview())
        bind_context_help(self, {
            self.category: "Choose the kind of help you need.",
            self.summary: "Enter a short subject for your message.",
            self.message: "Describe what happened.",
            self.expected: "Optionally describe what you expected.",
            self.steps: "Optionally describe steps that reproduce the problem.",
            self.reply: "Optional alternate address for support to reply to.",
            self.reader: "Optionally tell support which screen reader you use.",
            copy: "Copy the complete message for use in webmail or another mail app.",
            send: "Open your mail program with a draft. You must send it there.",
            self.preview: "Read-only preview of the complete support message.",
            **standard_buttons(self, cancel="Close without opening a draft or copying "
                                            "anything. What you typed is not kept."),
        }, "Write to support. Nothing is sent until you send the draft in your mail program.",
            title="Support Help")
        self.refresh_preview()
        self.summary.SetFocus()

    def _content(self):
        subject = _subject(self.summary.GetValue())
        body = _body(self.category.GetStringSelection(), self.message.GetValue(),
                     self.expected.GetValue(), self.steps.GetValue(),
                     self.reply.GetValue(), self.reader.GetStringSelection())
        return subject, body

    def refresh_preview(self):
        subject, body = self._content()
        self.preview.SetValue(f"To: {SUPPORT_EMAIL}\nSubject: {subject}\n\n{body}")

    def on_copy(self, _event):
        subject, body = self._content()
        if _copy(f"To: {SUPPORT_EMAIL}\nSubject: {subject}\n\n{body}"):
            wx.MessageBox("Message copied. Paste it into your email program.", "Get Help",
                          wx.OK | wx.ICON_INFORMATION, self)
        else:
            wx.MessageBox("Could not copy the message. Your text is still in this window.",
                          "Get Help", wx.OK | wx.ICON_ERROR, self)

    def on_send(self, _event):
        if not self.summary.GetValue().strip():
            wx.MessageBox("Enter a subject.", "Get Help", wx.OK | wx.ICON_INFORMATION, self)
            self.summary.SetFocus()
            return
        if not self.message.GetValue().strip():
            wx.MessageBox("Describe what happened.", "Get Help", wx.OK | wx.ICON_INFORMATION, self)
            self.message.SetFocus()
            return
        subject, body = self._content()
        url = _mailto(subject, body)
        if len(url) > MAILTO_LIMIT:
            answer = wx.MessageBox(
                "This message is too long for the mail link. Copy the full message to the "
                "clipboard and open a draft? Paste the message into the draft with Ctrl+V.",
                "Copy long message", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self)
            if answer != wx.YES:
                return
            if not _copy(f"To: {SUPPORT_EMAIL}\nSubject: {subject}\n\n{body}"):
                wx.MessageBox("Could not copy the message. Your text is still in this window.",
                              "Get Help", wx.OK | wx.ICON_ERROR, self)
                return
            url = _short_mailto(subject)
        try:
            os.startfile(url)
        except OSError:
            wx.MessageBox(f"Could not open a mail program. Nothing was sent. Use Copy message "
                          f"and write to {SUPPORT_EMAIL} using your usual email service.",
                          "Get Help", wx.OK | wx.ICON_ERROR, self)
            return
        wx.MessageBox("The email draft was handed to Windows. Nothing is sent until you send "
                      "it in your mail program.", "Get Help", wx.OK | wx.ICON_INFORMATION, self)
        self.EndModal(wx.ID_OK)


def open_support(parent):
    with SupportDialog(parent) as dialog:
        dialog.ShowModal()
