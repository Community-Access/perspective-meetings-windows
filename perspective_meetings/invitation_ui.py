"""Explicit paste and preview for meeting invitations."""

from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
from zoneinfo import ZoneInfoNotFoundError

import wx

from .context_help import bind_context_help, standard_buttons
from .invitation import MAX_INVITATION_LENGTH, parse_invitation


class InvitationDialog(wx.Dialog):
    NO_REPEAT_HELP = "Choose at most one date and time. Repeating schedules are not imported."
    REPEAT_HELP = ("Choose the first date and time. The invitation states a repeat; "
                   "check Use the invitation's repeat to use it with this date. Do not use "
                   "a date also turns off the repeat. Some repeats must be set by hand in "
                   "the event form.")
    NO_DATE = "Do not use a date"
    NO_DATE_NO_REPEAT = "Do not use a date (no repeat)"
    BY_HAND = " (set it by hand in the event form)"

    def __init__(self, parent):
        super().__init__(parent, title="Paste meeting invitation",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="invitation")
        self.future = None
        self.result = None
        self.selection = None
        self.selected_repeat = None
        self._repeat_wanted = True
        self.timer = wx.Timer(self)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Paste the invitation below, then choose Preview. "
                              "Nothing is sent or saved from this window."), 0, wx.ALL, 8)
        root.Add(wx.StaticText(self, label="&Invitation text:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.text = wx.TextCtrl(self, style=wx.TE_MULTILINE, size=self.FromDIP((650, 140)))
        root.Add(self.text, 1, wx.ALL | wx.EXPAND, 8)
        self.preview_button = wx.Button(self, label="&Preview invitation")
        root.Add(self.preview_button, 0, wx.ALL, 8)
        root.Add(wx.StaticText(self, label="Preview and limitations:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.summary = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY,
                                   size=self.FromDIP((-1, 120)))
        root.Add(self.summary, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="Meeting &link to use:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.links = wx.Choice(self)
        root.Add(self.links, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="Selected link (private):"), 0, wx.LEFT | wx.RIGHT, 8)
        self.selected_link = wx.TextCtrl(self, style=wx.TE_READONLY)
        root.Add(self.selected_link, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="Single &occurrence to use:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.occurrences = wx.Choice(self)
        root.Add(self.occurrences, 0, wx.ALL | wx.EXPAND, 8)
        # Shown only when the invitation states a repeat; its label names the repeat.
        self.repeat_check = wx.CheckBox(self, label="&Repeat")
        self.repeat_check.Hide()
        root.Add(self.repeat_check, 0, wx.ALL | wx.EXPAND, 8)
        self.apply_button = wx.Button(self, wx.ID_OK, "Apply preview")
        self.apply_button.Enable(False)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        buttons.Add(self.apply_button, 0, wx.RIGHT, 8)
        buttons.Add(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        root.Add(buttons, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((600, 650)))
        self.Bind(wx.EVT_BUTTON, self.on_preview, self.preview_button)
        self.Bind(wx.EVT_BUTTON, self.on_apply, self.apply_button)
        self.Bind(wx.EVT_TIMER, self.on_finished, self.timer)
        self.Bind(wx.EVT_TEXT, self.on_text, self.text)
        self.Bind(wx.EVT_CHOICE, self.on_link, self.links)
        self.Bind(wx.EVT_CHOICE, self.on_occurrence, self.occurrences)
        self.Bind(wx.EVT_CHECKBOX, self.on_repeat, self.repeat_check)
        self.Bind(wx.EVT_WINDOW_DESTROY, self.on_destroy)
        bind_context_help(self, {
            self.text: "Paste an invitation here. Preview parses it locally without contacting a server.",
            self.preview_button: "Extract candidates without changing the meeting.",
            self.summary: "Review the title and limitations before applying.",
            self.links: "Choose the link to use. Private query parameters are hidden in this list.",
            self.selected_link: "Review the complete selected link, which may contain a private token.",
            self.occurrences: self.NO_REPEAT_HELP,
            self.repeat_check: "Use the repeat stated in the invitation. It is filled in only "
                               "in a draft you review; nothing is sent. Some repeats must be "
                               "set by hand in the event form.",
            self.apply_button: "Replace the meeting name and link with the selected preview values.",
            **standard_buttons(self, cancel="Close without changing the meeting. Nothing "
                                            "from the invitation is kept."),
        }, "Paste, preview, choose candidates, and apply explicitly. Cancel leaves the meeting unchanged.",
            title="Invitation Help")
        self.text.SetFocus()

    def on_text(self, event):
        self.result = None
        self.apply_button.Enable(False)
        self.selected_link.Clear()
        self._show_repeat(None)
        self.summary.SetValue("Invitation changed. Preview it again before applying.")
        event.Skip()

    def on_preview(self, _event):
        text = self.text.GetValue()
        if len(text) > MAX_INVITATION_LENGTH:
            self.summary.SetValue("Invitation is too large to preview.")
            return
        self.result = None
        self.apply_button.Enable(False)
        self.summary.SetValue("Parsing invitation locally...")
        if wx.Window.FindFocus() in (self.text, self.preview_button):
            self.summary.SetFocus()  # Never disable the focused control.
        self.text.Enable(False)
        self.preview_button.Enable(False)
        self.future = self.executor.submit(parse_invitation, text)
        self.timer.Start(50)

    def on_finished(self, _event):
        if not self.future or not self.future.done():
            return
        self.timer.Stop()
        try:
            result = self.future.result()
        except (ValueError, OverflowError, ZoneInfoNotFoundError):
            self.summary.SetValue("Could not parse this invitation. Enter the details manually.")
        else:
            self.result = result
            self.summary.SetValue("Title: " + (result.title or "(not detected)") + "\n\n"
                                  + "\n".join(result.warnings)
                                  + "\nApplying may replace the current name and link.")
            self.links.Set(["Do not change the link"] + [
                f"{index}. {link.kind} — {urlsplit(link.url).hostname}"
                for index, link in enumerate(result.links, 1)])
            self.links.SetSelection(1 if len(result.links) == 1 else 0)
            self.on_link(None)
            self.occurrences.Set([self.NO_DATE] + [
                f"{item.start:%Y-%m-%d %H:%M} ({item.zone or 'time zone unknown'})"
                for item in result.occurrences])
            self.occurrences.SetSelection(1 if len(result.occurrences) == 1 else 0)
            self._show_repeat(result.repeat)
            self.apply_button.Enable(True)
        finally:
            self.future = None
            self.text.Enable(True)
            self.preview_button.Enable(True)
        self.summary.SetFocus()

    def _show_repeat(self, repeat):
        """Offer an invitation's stated repeat, or hide the check box when there is none."""
        self._repeat_wanted = True
        if repeat is None:
            if wx.Window.FindFocus() == self.repeat_check:
                self.occurrences.SetFocus()
            self.repeat_check.SetValue(False)
            self.repeat_check.Hide()
            self._set_no_date_item(self.NO_DATE)
            self._context_help_topics[self.occurrences] = self.NO_REPEAT_HELP
        else:
            label = "Use the invitation's &repeat: " + repeat.describe()
            occurrences = self.result.occurrences if self.result is not None else ()
            if len(occurrences) == 1 and not repeat.fits_simple_form(occurrences[0].start):
                label += self.BY_HAND
            self.repeat_check.SetLabel(label)
            self.repeat_check.Show()
            self._set_no_date_item(self.NO_DATE_NO_REPEAT)
            self._context_help_topics[self.occurrences] = self.REPEAT_HELP
            self.on_occurrence(None)
        self.Layout()

    def _set_no_date_item(self, text):
        if self.occurrences.GetCount() and self.occurrences.GetString(0) != text:
            selection = self.occurrences.GetSelection()
            self.occurrences.SetString(0, text)
            self.occurrences.SetSelection(selection)

    def on_occurrence(self, _event):
        if not self.repeat_check.IsShown():
            return
        has_date = self.occurrences.GetSelection() > 0
        if not has_date and wx.Window.FindFocus() == self.repeat_check:
            self.occurrences.SetFocus()  # Never disable the focused control.
        self.repeat_check.SetValue(has_date and self._repeat_wanted)
        self.repeat_check.Enable(has_date)

    def on_repeat(self, _event):
        self._repeat_wanted = self.repeat_check.GetValue()

    def on_link(self, _event):
        index = self.links.GetSelection() - 1
        self.selected_link.SetValue(
            self.result.links[index].url if self.result is not None and index >= 0 else "")

    def on_apply(self, _event):
        if self.result is None:
            return
        link_index = self.links.GetSelection() - 1
        occurrence_index = self.occurrences.GetSelection() - 1
        if occurrence_index >= 0 and link_index < 0:
            self.summary.SetValue("Select a meeting link before using an occurrence, "
                                  "or choose Do not use a date.")
            self.summary.SetFocus()
            return
        self.selection = (
            self.result.title,
            self.result.links[link_index].url if link_index >= 0 else None,
            self.result.occurrences[occurrence_index] if occurrence_index >= 0 else None,
        )
        self.selected_repeat = (
            self.result.repeat if occurrence_index >= 0 and self.repeat_check.IsShown()
            and self.repeat_check.IsEnabled() and self.repeat_check.GetValue() else None)
        self.EndModal(wx.ID_OK)

    def on_destroy(self, event):
        if event.GetEventObject() == self:
            self.timer.Stop()
            self.executor.shutdown(wait=False, cancel_futures=True)
        event.Skip()
