"""Editor for the restricted, non-invitation DAV event API."""

from datetime import date, datetime, timedelta

import wx
import wx.lib.scrolledpanel

from .context_help import bind_context_help
from .library import validate_url


def _validate_schedule(start, end, zone, all_day):
    from . import icloud_calendar

    if all_day:
        icloud_calendar.all_day_dates(start, end, "None", 1, 1)
    else:
        icloud_calendar.event_times(start, end, zone, "None", 1, 1)


class DAVEventEditorDialog(wx.Dialog):
    """Review supported event fields before asking for a separate confirmation."""

    def __init__(self, parent, *, details=None, initial_date=None):
        creating = details is None
        super().__init__(
            parent,
            title="New DAV event" if creating else "Edit DAV event",
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.creating = creating
        self.details = dict(details or {})
        self.changes = None
        self.values = None
        today = initial_date or datetime.now().date()
        start = today.strftime("%Y-%m-%d") + " 09:00"
        end = today.strftime("%Y-%m-%d") + " 10:00"
        all_day = bool(self.details.get("all_day", False))
        if not creating:
            start, end = self.details["start"], self.details["end"]
        zone = self.details.get("zone") or "UTC"
        root = wx.BoxSizer(wx.VERTICAL)
        panel = wx.lib.scrolledpanel.ScrolledPanel(self)
        form = wx.BoxSizer(wx.VERTICAL)
        self.inputs = {}
        for key, label in (
            ("title", "Event &title:"),
            ("location", "&Location:"),
            ("description", "&Description:"),
            ("meeting_url", "Meeting lin&k:"),
        ):
            form.Add(wx.StaticText(panel, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
            style = wx.TE_MULTILINE if key == "description" else 0
            control = wx.TextCtrl(panel, value=str(self.details.get(key, "")), style=style)
            control.SetMaxLength(10000)
            self.inputs[key] = control
            form.Add(control, 0, wx.EXPAND | wx.ALL, 8)

        self.all_day = wx.CheckBox(panel, label="All-day event")
        self.all_day.SetValue(all_day)
        self.all_day.Enable(creating)
        form.Add(self.all_day, 0, wx.ALL, 8)
        if all_day:
            suffix = " (YYYY-MM-DD; end is exclusive)"
            start, end = start[:10], end[:10]
        else:
            suffix = " (YYYY-MM-DD HH:MM)"
        for key, label, value in (
            ("start", f"&Start{suffix}:", start),
            ("end", f"&End{suffix}:", end),
        ):
            form.Add(wx.StaticText(panel, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
            control = wx.TextCtrl(panel, value=value)
            control.SetMaxLength(32)
            self.inputs[key] = control
            form.Add(control, 0, wx.EXPAND | wx.ALL, 8)
        form.Add(wx.StaticText(panel, label="Time &zone (IANA):"), 0,
                 wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.zone = wx.TextCtrl(panel, value=zone)
        self.zone.SetMaxLength(128)
        self.zone.Enable(creating and not all_day)
        form.Add(self.zone, 0, wx.EXPAND | wx.ALL, 8)
        note_text = (
            "DAV events created here do not include invitations or recurrence. "
            "For all-day events, enter the exclusive end date."
        )
        if not creating and self.details.get("repeat") != "None":
            note_text += " This event repeats; its dates cannot be changed here."
            self.inputs["start"].Enable(False)
            self.inputs["end"].Enable(False)
        note = wx.StaticText(panel, label=note_text)
        note.Wrap(self.FromDIP(600))
        form.Add(note, 0, wx.EXPAND | wx.ALL, 8)
        panel.SetSizer(form)
        panel.SetupScrolling()
        root.Add(panel, 1, wx.EXPAND)
        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        self.preview_button = self.FindWindow(wx.ID_OK)
        self.cancel_button = self.FindWindow(wx.ID_CANCEL)
        self.preview_button.SetLabel("&Preview")
        root.Add(buttons, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((640, 680)))
        self.SetMinSize(self.FromDIP((560, 460)))
        self.all_day.Bind(wx.EVT_CHECKBOX, self.on_all_day)
        self.Bind(wx.EVT_BUTTON, self.on_preview, id=wx.ID_OK)
        bind_context_help(
            self,
            {
                **{control: f"Edit the event {key.replace('_', ' ')}."
                   for key, control in self.inputs.items()},
                self.zone: ("Choose the IANA time zone for a timed DAV event. New events default "
                            "to UTC; existing events keep their original zone."),
                self.all_day: "For a new event, choose an all-day event; its end date is exclusive.",
                self.preview_button: "Validate the details and show a separate confirmation.",
                self.cancel_button: "Cancel without changing the remote event.",
            },
            "DAV changes use conditional versions. Review the preview and confirm separately.",
            title="DAV event help",
        )
        self.inputs["title"].SetFocus()

    def on_all_day(self, _event):
        if not self.creating:
            return
        all_day = self.all_day.GetValue()
        self.zone.Enable(not all_day)
        start_text, end_text = (self.inputs[key].GetValue()[:10] for key in ("start", "end"))
        try:
            start_day = date.fromisoformat(start_text)
            end_day = date.fromisoformat(end_text)
            if all_day:
                if end_day <= start_day:
                    end_day = start_day + timedelta(days=1)
                start, end = start_day.isoformat(), end_day.isoformat()
            else:
                if end_day <= start_day:
                    end_day = start_day
                start = f"{start_day.isoformat()} 09:00"
                end = f"{end_day.isoformat()} 10:00"
        except ValueError:
            start = start_text if all_day else start_text + " 09:00"
            end = end_text if all_day else end_text + " 10:00"
        self.inputs["start"].ChangeValue(start)
        self.inputs["end"].ChangeValue(end)

    def on_preview(self, _event):
        from . import icloud_calendar

        values = {key: control.GetValue()
                  for key, control in self.inputs.items()
                  if key in ("title", "location", "description", "meeting_url")}
        values["title"] = values["title"].strip()
        if not values["title"]:
            wx.MessageBox("Enter an event title.", "Cannot preview",
                          wx.OK | wx.ICON_WARNING, self)
            return
        if values["meeting_url"] and not validate_url(values["meeting_url"]):
            wx.MessageBox("Enter a valid meeting link or leave it blank.", "Cannot preview",
                          wx.OK | wx.ICON_WARNING, self)
            return
        all_day = self.all_day.GetValue()
        start = self.inputs["start"].GetValue().strip()
        end = self.inputs["end"].GetValue().strip()
        zone = "" if all_day else self.zone.GetValue().strip()
        try:
            _validate_schedule(start, end, zone, all_day)
        except (ValueError, OverflowError, icloud_calendar.ICloudError) as exc:
            wx.MessageBox(str(exc), "Cannot preview", wx.OK | wx.ICON_WARNING, self)
            return

        if self.creating:
            self.values = dict(values, start=start, end=end, zone=zone, all_day=all_day)
            self.EndModal(wx.ID_OK)
            return

        self.changes = {
            key: value for key, value in values.items()
            if value != self.details.get(key, "")
        }
        original_schedule = (self.details["start"], self.details["end"])
        if (start, end) != original_schedule:
            if self.details.get("repeat") != "None":
                wx.MessageBox("Dates of repeating events cannot be changed here.",
                              "Cannot preview", wx.OK | wx.ICON_WARNING, self)
                return
            self.changes.update(start=start, end=end)
        if not self.changes:
            wx.MessageBox("Make a change before previewing.", "Cannot preview",
                          wx.OK | wx.ICON_INFORMATION, self)
            return
        self.EndModal(wx.ID_OK)
