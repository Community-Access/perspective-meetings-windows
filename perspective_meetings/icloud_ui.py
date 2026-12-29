"""iCloud calendar session using saved account settings when available."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import available_timezones

import wx
import wx.lib.scrolledpanel

from . import icloud_calendar as cloud
from .context_help import bind_context_help, first_child, standard_buttons
from .date_format import for_window
from .icloud_setup import APPLE_ACCOUNT_URL
from .invitation import FORM_REPEAT_LIMITS


def _safe_set_focus(control):
    if control is None:
        return False
    try:
        if (control.IsBeingDeleted() or not control.IsEnabled()
                or not control.IsShown()):
            return False
        control.SetFocus()
        return True
    except (RuntimeError, wx.wxAssertionError):
        return False
from .timezone_picker import bind_timezone_filter


def draft_repeat_fields(repeat, start):
    """Map an invitation repeat to this form's Repeat, interval and count, or None.

    The form repeats on the start's weekday or day of the month only, with intervals
    1-30 and 2-366 occurrences, so several weekdays (or a weekday list without the
    start) and larger values cannot be represented.
    """
    rule = repeat.form_rule(start)
    if rule is None:
        return None
    frequency, interval, count = rule
    return {"daily": "Daily", "weekly": "Weekly", "monthly": "Monthly"}[frequency], interval, count


class ICloudCalendarSession:
    def __init__(self, client, principal, calendars, executor):
        self.client = client
        self.principal = principal
        self.calendars = calendars
        self.executor = executor

    def close(self):
        try:
            self.client.close()
        finally:
            self.executor.shutdown(wait=False)


class ICloudDialog(wx.Dialog):
    def __init__(self, parent, meeting=None, account=None, calendar_url=None, session_owner=None):
        super().__init__(parent, title="iCloud Calendar",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.date_format = for_window(parent)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="icloud")
        self.future = self.callback = None
        self.failure_message = None
        self._previous_focus = self._focus_after = None
        self.client = self.principal = self.calendar = None
        self.session_owner = session_owner
        self._connection_verified = False
        self.calendars = []
        self.events = []
        self.loaded_event = None
        self.loaded_version = None
        self.loaded_details = None
        self.participants = []
        self.account = account
        self.initial_calendar_url = calendar_url or (account or {}).get("default_calendar", "")
        self._end_date_follows_start = True
        self.saved_account = bool(account and account["password"])
        self.timer = wx.Timer(self)
        self._closing = False
        self.panel = wx.lib.scrolledpanel.ScrolledPanel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        description = wx.StaticText(
            self.panel, label="Live iCloud calendar operations are not yet fully verified. "
                        "Back up important calendar data before trying this. Changes are made directly on iCloud, not "
                        "in your local calendar. Account storage is configured in Preferences."
        )
        description.Wrap(self.FromDIP(700))
        root.Add(description, 0, wx.ALL | wx.EXPAND, 10)
        self.account_button = wx.Button(self.panel, label="Open Apple Account in &Browser")
        root.Add(self.account_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.inputs = {}
        email_label = self._text(root, "email", "Apple Account &email:",
                                 account["email"] if account else "")
        password_label = self._text(root, "password", "App-specific &password:",
                                    style=wx.TE_PASSWORD)
        self.connect_button = wx.Button(
            self.panel, label="Retr&y connection" if self.saved_account else "&Connect")
        root.Add(self.connect_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        if self.saved_account:
            for control in (self.account_button, email_label, self.inputs["email"],
                            password_label, self.inputs["password"], self.connect_button):
                root.Show(control, False)
        self.calendar_pane = wx.CollapsiblePane(
            self.panel, label="Choose or create an iCloud calendar", style=wx.CP_NO_TLW_RESIZE)
        calendar_panel = self.calendar_pane.GetPane()
        calendar_sizer = wx.BoxSizer(wx.VERTICAL)
        calendar_sizer.Add(wx.StaticText(calendar_panel, label="&iCloud calendar:"),
                           0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.calendar_choice = wx.Choice(calendar_panel)
        calendar_sizer.Add(self.calendar_choice, 0, wx.ALL | wx.EXPAND, 8)
        self.refresh_calendars_button = wx.Button(calendar_panel, label="Refresh iCloud calendars")
        calendar_sizer.Add(self.refresh_calendars_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.create_calendar_button = wx.Button(calendar_panel, label="Create new iCloud calendar...")
        calendar_sizer.Add(self.create_calendar_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        calendar_panel.SetSizer(calendar_sizer)
        root.Add(self.calendar_pane, 0, wx.ALL | wx.EXPAND, 8)
        self._text(root, "title", "Event &title:")
        self.all_day = wx.CheckBox(self.panel, label="&All day")
        root.Add(self.all_day, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self._text(root, "start_date", f"Start &date ({self.date_format.label}):")
        self._text(root, "start_time", "&Start time (24-hour HH:MM):")
        root.Add(wx.StaticText(self.panel, label="D&uration:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.duration = wx.Choice(self.panel, choices=[
            "Custom", "15 minutes", "30 minutes", "45 minutes", "60 minutes",
            "90 minutes", "120 minutes"])
        self.duration.SetSelection(0)
        root.Add(self.duration, 0, wx.ALL | wx.EXPAND, 6)
        self._text(root, "end_date", f"E&nd date ({self.date_format.label}; last day for all-day events):")
        self._text(root, "end_time", "End ti&me (24-hour HH:MM):")
        root.Add(wx.StaticText(self.panel, label="Time &zone (IANA name):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        zones = sorted(available_timezones())
        self.inputs["zone"] = wx.ComboBox(
            self.panel, value=(account or {}).get("default_timezone", "UTC"), choices=zones,
                                          style=wx.CB_DROPDOWN)
        bind_timezone_filter(self.inputs["zone"], zones)
        root.Add(self.inputs["zone"], 0, wx.ALL | wx.EXPAND, 6)
        if not zones:
            root.Add(wx.StaticText(
                self.panel, label="Time-zone data is unavailable. Install or repair tzdata."),
                0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self.panel, label="&Repeat:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.repeat = wx.Choice(self.panel, choices=["None", "Daily", "Weekly", "Monthly", "Yearly",
                                                    "Custom (preserved)"])
        self.repeat.SetSelection(0)
        root.Add(self.repeat, 0, wx.ALL, 8)
        self._text(root, "interval", "Repeat every (days, weeks, months or years):", "1")
        self._text(root, "count", "Number of occurrences:", "1")
        self._text(root, "location", "&Location (optional):")
        self._text(root, "description", "Descripti&on (optional):", style=wx.TE_MULTILINE)
        self.inputs["description"].SetMinSize(self.FromDIP((-1, 80)))
        self._text(root, "categories", "Categories (one per line, optional):", style=wx.TE_MULTILINE)
        self.inputs["categories"].SetMinSize(self.FromDIP((-1, 60)))
        self._text(root, "meeting_url", "Meeting lin&k (optional):",
                   meeting.get("url", "") if meeting else "")
        self.event_choices = {}
        for key, label in (("availability", "Show time as:"), ("privacy", "Privacy:"),
                           ("event_status", "Event status:"), ("priority", "Priority:"),
                           ("reminder", "Reminder:")):
            root.Add(wx.StaticText(self.panel, label=label), 0, wx.LEFT | wx.RIGHT, 10)
            choice = wx.Choice(self.panel, choices=[option for _, option in cloud.EDITABLE_OPTIONS[key]]
                               + ["Other (preserved; edit in Apple Calendar)"])
            choice.SetSelection(0)
            self.event_choices[key] = choice
            root.Add(choice, 0, wx.ALL | wx.EXPAND, 6)
        if meeting:
            self.inputs["title"].SetValue(meeting.get("name", ""))
        self.recipients_pane = wx.CollapsiblePane(
            self.panel, label="Recipients and invitations", style=wx.CP_NO_TLW_RESIZE)
        recipients = self.recipients_pane.GetPane()
        recipient_sizer = wx.BoxSizer(wx.VERTICAL)
        self.select_contacts_button = wx.Button(recipients, label="Select contacts for a new event...")
        self.clear_contacts_button = wx.Button(recipients, label="Clear all recipients")
        recipient_sizer.Add(self.select_contacts_button, 0, wx.ALL, 8)
        recipient_sizer.Add(wx.StaticText(recipients, label="Recipient email address:"),
                            0, wx.LEFT | wx.RIGHT, 8)
        self.recipient_email = wx.TextCtrl(recipients)
        recipient_sizer.Add(self.recipient_email, 0, wx.ALL | wx.EXPAND, 8)
        self.add_recipient_button = wx.Button(recipients, label="Add email recipient")
        recipient_sizer.Add(self.add_recipient_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        recipient_sizer.Add(wx.StaticText(recipients, label="Recipients for a new event:"),
                            0, wx.LEFT | wx.RIGHT, 8)
        self.participants_list = wx.ListBox(recipients, size=self.FromDIP((650, 90)))
        recipient_sizer.Add(self.participants_list, 0, wx.ALL | wx.EXPAND, 8)
        self.remove_recipient_button = wx.Button(recipients, label="Remove selected recipient")
        recipient_sizer.Add(self.remove_recipient_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        recipient_sizer.Add(self.clear_contacts_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.invite_check = wx.CheckBox(
            recipients, label="Send invitations when creating a new event "
                              "(separate confirmation required)"
        )
        recipient_sizer.Add(self.invite_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        recipients.SetSizer(recipient_sizer)
        root.Add(self.recipients_pane, 0, wx.ALL | wx.EXPAND, 8)
        self.browse_pane = wx.CollapsiblePane(
            self.panel, label="Browse and edit existing events", style=wx.CP_NO_TLW_RESIZE)
        browse = self.browse_pane.GetPane()
        browse_sizer = wx.BoxSizer(wx.VERTICAL)
        browse_sizer.Add(wx.StaticText(browse, label="Browse instructions:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.browse_help = wx.TextCtrl(
            browse, value="Select an iCloud calendar, then choose Refresh events to load its events.",
            style=wx.TE_READONLY | wx.TE_MULTILINE, size=self.FromDIP((-1, 55)))
        browse_sizer.Add(self.browse_help, 0, wx.ALL | wx.EXPAND, 8)
        self.refresh_button = wx.Button(browse, label="Refres&h events")
        browse_sizer.Add(self.refresh_button, 0, wx.ALL, 8)
        browse_sizer.Add(wx.StaticText(browse, label="E&xisting events and series:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.event_list = wx.ListBox(browse, size=self.FromDIP((650, 120)))
        browse_sizer.Add(self.event_list, 0, wx.ALL | wx.EXPAND, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.load_button = wx.Button(browse, label="Load selected for editing")
        self.delete_button = wx.Button(browse, label="Delete loaded event...")
        row.Add(self.load_button, 0, wx.RIGHT, 8)
        row.Add(self.delete_button)
        browse_sizer.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        browse.SetSizer(browse_sizer)
        root.Add(self.browse_pane, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self.panel, label="Status:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.status = wx.TextCtrl(self.panel, value="Not connected.",
                                  style=wx.TE_READONLY | wx.TE_MULTILINE,
                                  size=self.FromDIP((-1, 60)))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 10)
        self.panel.SetSizer(root)
        self.panel.SetupScrolling()
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(self.panel, 1, wx.EXPAND)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.add_button = wx.Button(self, label="Create e&vent... (Ctrl+Enter)")
        self.save_button = wx.Button(self, label="Save loaded event...")
        self.close_button = wx.Button(self, wx.ID_CANCEL, label="Close")
        row.Add(self.add_button, 0, wx.RIGHT, 8)
        row.Add(self.save_button, 0, wx.RIGHT, 8)
        row.AddStretchSpacer()
        row.Add(self.close_button)
        outer.Add(row, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizer(outer)
        self.SetSize(self.FromDIP((760, 850)))
        self.SetMinSize(self.FromDIP((650, 650)))
        self.Bind(wx.EVT_TIMER, self._finish, self.timer)
        for control, handler in (
            (self.account_button, self.on_account), (self.connect_button, self.on_connect),
            (self.create_calendar_button, self.on_create_calendar),
            (self.refresh_calendars_button, self.on_refresh_calendars),
            (self.refresh_button, self.on_refresh), (self.load_button, self.on_load),
            (self.add_button, self.on_add), (self.save_button, self.on_save),
            (self.delete_button, self.on_delete), (self.close_button, self.on_close),
            (self.select_contacts_button, self.on_select_contacts),
            (self.clear_contacts_button, self.on_clear_contacts),
            (self.add_recipient_button, self.on_add_recipient),
            (self.remove_recipient_button, self.on_remove_recipient),
        ):
            self.Bind(wx.EVT_BUTTON, handler, control)
        self.Bind(wx.EVT_LISTBOX, lambda _event: self._enable(), self.participants_list)
        self.Bind(wx.EVT_COLLAPSIBLEPANE_CHANGED, self.on_pane_changed, self.recipients_pane)
        self.Bind(wx.EVT_COLLAPSIBLEPANE_CHANGED, self.on_pane_changed, self.browse_pane)
        self.Bind(wx.EVT_COLLAPSIBLEPANE_CHANGED, self.on_pane_changed, self.calendar_pane)
        self.inputs["start_date"].Bind(wx.EVT_TEXT, self.on_start_date)
        self.inputs["start_time"].Bind(wx.EVT_TEXT, self.on_start_time)
        self.inputs["end_date"].Bind(wx.EVT_TEXT, self.on_end_date)
        self.Bind(wx.EVT_CHOICE, self.on_duration, self.duration)
        self.Bind(wx.EVT_CHECKBOX, self.on_all_day, self.all_day)
        self.Bind(wx.EVT_CHOICE, self.on_calendar, self.calendar_choice)
        self.Bind(wx.EVT_CHOICE, self.on_repeat, self.repeat)
        self.Bind(wx.EVT_LISTBOX, self.on_event_selection, self.event_list)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_CHAR_HOOK, self.on_accordion_key)
        self.create_event_id = wx.NewIdRef()
        self.Bind(wx.EVT_MENU, self.on_add, id=self.create_event_id)
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_CTRL, wx.WXK_RETURN, self.create_event_id),
        ]))
        topics = {
            self.account_button: "Open Apple Account to generate an app-specific password.",
            self.connect_button: "Connect or retry using the iCloud account. "
                                 "Account storage is configured in Preferences.",
            self.create_calendar_button: "Create a new named calendar on iCloud after confirmation.",
            self.refresh_calendars_button: "Find the current list of iCloud calendars.",
            self.calendar_choice: "Select the iCloud calendar to use. It is separate from local events.",
            self.calendar_pane: "Expand to choose or create an iCloud calendar. "
                                "The saved default is selected automatically when available.",
            self.recipients_pane: "Expand to add contacts or email recipients and optionally send invitations.",
            self.browse_pane: "Expand to browse and edit existing iCloud events.",
            self.browse_help: "Select a calendar and refresh its events before browsing.",
            self.refresh_button: "Read events and series from the selected iCloud calendar.",
            self.event_list: "Select an event or series, then load it to review or edit.",
            self.load_button: "Load the selected event and its server version for review.",
            self.delete_button: "Confirm deletion of the loaded event or entire series. "
                                "A newer server version is not overwritten.",
            self.repeat: "Choose no recurrence, daily, weekly, monthly or yearly. "
                         "The occurrence count includes the first. Months without the start day "
                         "and years without the start date are skipped.",
            self.duration: "Choose a duration to calculate the end date and time from the start. "
                           "Choose Custom to enter the end yourself.",
            self.all_day: "Choose an all-day event. Enter the first and last day, both inclusive. "
                          "A loaded event cannot be converted between all-day and timed here.",
            self.add_button: "Preview and confirm a new event before sending it to iCloud. "
                             "Press Ctrl+Enter to create from anywhere in this window.",
            self.save_button: "Preview and confirm changes to the loaded event or series. "
                              "Conflicting server changes prevent the update.",
            self.close_button: (
                "Close this window. If the meeting-draft preference is enabled, a verified "
                "calendar session remains available until preferences or the account change "
                "or the application closes. Saved account settings are unchanged."
            ),
            self.status: "Read the current iCloud operation status or error.",
            self.select_contacts_button: "Choose iCloud contact email addresses for a new event. "
                                         "Selection does not send invitations.",
            self.clear_contacts_button: "Remove all recipients from the new event draft.",
            self.recipient_email: "Type an email address, then choose Add email recipient. "
                                  "This does not send an invitation.",
            self.add_recipient_button: "Add the typed email address to the event draft.",
            self.remove_recipient_button: "Remove the selected recipient from the event draft.",
            self.participants_list: "Recipients selected or entered for a new event.",
            self.invite_check: "Optional. Ask iCloud to send invitations only after a separate "
                               "confirmation. Otherwise selected contacts are saved as plain "
                               "text in the event description without invitations.",
        }
        for name, control in self.inputs.items():
            topics[control] = {
                "email": "Enter your Apple Account email address.",
                "password": "Enter your app-specific password, not your main Apple Account password.",
                "title": "Enter an event title.",
                "start_date": f"Enter the start date as {self.date_format.label}.",
                "start_time": "Enter the start time in 24-hour HH:MM format.",
                "end_date": f"Enter the end date as {self.date_format.label}. "
                            "For all-day events this is the last day, inclusive.",
                "end_time": "Enter the end time in 24-hour HH:MM format.",
                "zone": "Select or type the event's IANA time zone, such as America/Denver or UTC. "
                        "The saved iCloud default is used when available; otherwise UTC is selected.",
                "interval": "Enter a repeat interval from 1 to 30 days, weeks, months or years.",
                "count": "Enter the total number of occurrences, from 2 to 366 for a recurring event.",
                "location": "Enter the event location, or leave it blank.",
                "description": "Enter event notes, or leave them blank. On creation, "
                               "recipients not invited are appended to these notes.",
                "categories": "Enter one category per line, without commas, semicolons or "
                              "backslashes. Unsupported existing categories are preserved.",
                "meeting_url": "Optional meeting link. It may contain a password "
                               "and will be shared with invitees.",
            }[name]
        for name, control in self.event_choices.items():
            topics[control] = {
                "availability": "Choose whether this event shows the time as busy or free.",
                "privacy": "Choose the event privacy classification.",
                "event_status": "Choose tentative, confirmed or cancelled event status.",
                "priority": "Choose priority 1 for highest through 9 for lowest; 0 means undefined.",
                "reminder": "Choose a single display reminder relative to the event start.",
            }[name] + " Unsupported existing values are preserved and cannot be changed here."
        bind_context_help(self, topics, "Manage an optional iCloud calendar directly. "
                          "The local calendar is not uploaded or synchronized.",
                          title="iCloud Calendar Help")
        occurrence = meeting.get("occurrence") if meeting else None
        if occurrence is not None:
            self.inputs["start_date"].ChangeValue(self.date_format.format(occurrence.start))
            self.inputs["start_time"].ChangeValue(occurrence.start.strftime("%H:%M"))
            self.inputs["zone"].ChangeValue(occurrence.zone or "")
            self.inputs["end_date"].ChangeValue("")
            self.inputs["end_time"].ChangeValue("")
            repeat = meeting.get("repeat")
            fields = draft_repeat_fields(repeat, occurrence.start) if repeat else None
            if fields:
                choice, interval, count = fields
                self.repeat.SetStringSelection(choice)
                self.inputs["interval"].ChangeValue(str(interval))
                self.inputs["count"].ChangeValue(str(count))
                self.status.SetValue(
                    f"Unsaved draft with the invitation's repeat: {repeat.describe()}. Review the "
                    "date, time zone and repeat, and enter the end date and time. "
                    "No invitations were imported."
                )
            elif repeat:
                self.status.SetValue(
                    "Unsaved single-occurrence draft. Review the date and time zone and enter "
                    f"the end date and time. The invitation's repeat ({repeat.describe()}) "
                    f"could not be filled in because {FORM_REPEAT_LIMITS}; set it yourself. "
                    "No invitations were imported."
                )
            else:
                self.status.SetValue(
                    "Unsaved single-occurrence draft. Review the date and time zone and enter "
                    "the end date and time. No repeating schedule or invitations were imported."
                )
        self._enable()

    def _text(self, root, key, label, value="", style=0):
        text = wx.StaticText(self.panel, label=label)
        root.Add(text, 0, wx.LEFT | wx.RIGHT, 10)
        control = wx.TextCtrl(self.panel, value=value, style=style)
        self.inputs[key] = control
        root.Add(control, 0, wx.ALL | wx.EXPAND, 6)
        return text

    def _enable(self):
        idle = self.future is None
        for control in (self.account_button, self.connect_button, self.calendar_choice,
                        self.refresh_button, self.create_calendar_button, self.event_list,
                        self.load_button, self.delete_button, self.add_button, self.save_button,
                        self.repeat, self.duration, self.all_day,
                        self.select_contacts_button, self.clear_contacts_button,
                        self.recipient_email, self.add_recipient_button,
                        self.remove_recipient_button, self.participants_list,
                        self.invite_check, *self.inputs.values(), *self.event_choices.values()):
            control.Enable(idle)
        self.connect_button.Enable(idle and self.client is None)
        self.calendar_choice.Enable(idle and bool(self.calendars))
        self.create_calendar_button.Enable(idle and self.client is not None)
        self.refresh_calendars_button.Enable(idle and self.client is not None)
        for control in (self.refresh_button, self.event_list):
            control.Enable(idle and self.calendar is not None)
        self.load_button.Enable(idle and self.calendar is not None
                                and self.event_list.GetSelection() != wx.NOT_FOUND)
        for control in (self.save_button, self.delete_button):
            control.Enable(idle and self.loaded_event is not None)
        self.select_contacts_button.Enable(idle and self.client is not None)
        self.remove_recipient_button.Enable(
            idle and self.participants_list.GetSelection() != wx.NOT_FOUND)
        self.clear_contacts_button.Enable(idle and bool(self.participants))
        self.invite_check.Enable(idle and bool(self.participants))
        repeating = self.repeat.GetSelection() != 0
        self.inputs["interval"].Enable(idle and repeating)
        self.inputs["count"].Enable(idle and repeating)
        self.all_day.Enable(idle and self.loaded_event is None)
        for control in (self.inputs["start_time"], self.inputs["end_time"],
                        self.inputs["zone"], self.duration):
            control.Enable(idle and not self.all_day.GetValue())
        for name, control in self.event_choices.items():
            value = (self.loaded_details or {}).get(name, "")
            control.Enable(idle and value in dict(cloud.EDITABLE_OPTIONS[name]))
        self.inputs["categories"].Enable(
            idle and (self.loaded_details or {}).get("categories", "") is not None)
        if (self.loaded_details or {}).get("recurrence_locked"):
            for control in (self.inputs["start_date"], self.inputs["start_time"],
                            self.inputs["end_date"], self.inputs["end_time"],
                            self.inputs["zone"], self.inputs["interval"], self.inputs["count"],
                            self.duration, self.repeat):
                control.Enable(False)

    def on_all_day(self, _event):
        if self.all_day.GetValue():
            self.duration.SetSelection(0)
        self._enable()

    def on_repeat(self, _event):
        if (self.repeat.GetStringSelection() == "Custom (preserved)"
                and not (self.loaded_details or {}).get("recurrence_locked")):
            self.repeat.SetSelection(0)
            self.status.SetValue("Custom recurrence can only be preserved on a loaded event.")
        if self.repeat.GetSelection() != 0 and self.inputs["count"].GetValue().strip() == "1":
            self.inputs["count"].SetValue("2")
        self._enable()

    def on_pane_changed(self, _event):
        self.panel.Layout()
        self.panel.SetupScrolling()

    def on_accordion_key(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            focus = wx.Window.FindFocus()
            if focus is not None:
                for pane in (self.calendar_pane, self.recipients_pane, self.browse_pane):
                    if pane.IsExpanded() and pane.GetPane().IsDescendant(focus):
                        pane.Collapse()
                        self.on_pane_changed(None)
                        header = next((child for child in pane.GetChildren()
                                       if child != pane.GetPane()
                                       and child.AcceptsFocusFromKeyboard()), pane)
                        header.SetFocusFromKbd()
                        return
        event.Skip()

    def on_start_date(self, event):
        if self.duration.GetSelection() > 0:
            self._update_duration()
            event.Skip()
            return
        end = self.inputs["end_date"]
        if self._end_date_follows_start or not end.GetValue().strip():
            end.ChangeValue(self.inputs["start_date"].GetValue())
            self._end_date_follows_start = True
        event.Skip()

    def on_start_time(self, event):
        self._update_duration()
        event.Skip()

    def on_duration(self, _event):
        self._update_duration()

    def _update_duration(self):
        index = self.duration.GetSelection()
        if index <= 0:
            return
        try:
            start = self.date_format.parse_datetime(self._draft_datetime("start"))
            end = start + timedelta(minutes=(15, 30, 45, 60, 90, 120)[index - 1])
        except (ValueError, OverflowError):
            return
        self.inputs["end_date"].ChangeValue(self.date_format.format(end))
        self.inputs["end_time"].ChangeValue(end.strftime("%H:%M"))
        self._end_date_follows_start = False

    def on_end_date(self, event):
        self._end_date_follows_start = False
        event.Skip()

    def _start(self, function, callback, *, failure_message=None):
        self._previous_focus = wx.Window.FindFocus()
        self._focus_after = None
        self.future = self.executor.submit(function)
        self.callback = callback
        self.failure_message = failure_message
        self.status.SetValue("Working with iCloud. Please wait.")
        if self._previous_focus is not None and self.IsDescendant(self._previous_focus):
            _safe_set_focus(self.status)
        self._enable()
        self.timer.Start(100)

    def _finish(self, _event):
        if self._closing:
            self.timer.Stop()
            return
        if self._closing:
            return
        if self.future is None or not self.future.done():
            return
        self.timer.Stop()
        future, callback = self.future, self.callback
        self.future = self.callback = None
        failed = True
        try:
            result = future.result()
        except cloud.ICloudConflict as exc:
            self._connection_verified = False
            self._show_conflict(exc)
        except cloud.ICloudError as exc:
            self._connection_verified = False
            self.loaded_event = self.loaded_version = self.loaded_details = None
            self.status.SetValue(str(exc))
        except Exception:  # noqa: BLE001 - provider exceptions can expose private data
            self._connection_verified = False
            self.loaded_event = self.loaded_version = self.loaded_details = None
            self.status.SetValue(
                self.failure_message or
                "iCloud operation failed or its outcome is uncertain. Check Apple Calendar "
                "before retrying a change, then refresh and reload the event."
            )
        else:
            callback(result)
            self._connection_verified = self.client is not None
            failed = False
        if failed and self.saved_account and self.client is None:
            self.connect_button.Show()
            self.panel.Layout()
            self.panel.SetupScrolling()
        self._enable()
        self.Layout()
        if not failed and wx.Window.FindFocus() == self.status:
            target = self._focus_after or self._previous_focus
            _safe_set_focus(target)
        self._previous_focus = self._focus_after = None

    def _show_conflict(self, error):
        if error.current is None:
            self.loaded_event = self.loaded_version = self.loaded_details = None
            self.status.SetValue(str(error) + " Refresh the calendar.")
            return
        current = error.current
        draft = {key: self.inputs[key].GetValue()
                 for key in ("title", "zone", "interval", "count",
                             "location", "description", "meeting_url", "categories")}
        if (self.loaded_details or {}).get("categories", "") is None:
            draft["categories"] = None
        draft.update(start=self._draft_datetime("start"), end=self._draft_datetime("end"))
        draft["repeat"] = self.repeat.GetStringSelection()
        draft["all_day"] = self.all_day.GetValue()
        draft["choice_labels"] = {name: control.GetStringSelection()
                                  for name, control in self.event_choices.items()}
        def describe(values):
            when = ("All day" if values.get("all_day") else values["zone"])
            labels = values.get("choice_labels") or {
                name: dict(cloud.EDITABLE_OPTIONS[name]).get(
                    values.get(name, ""), "Other (preserved; edit in Apple Calendar)")
                for name in cloud.EDITABLE_OPTIONS}
            return (f"{values['title']}\n{values['start']} to {values['end']} "
                    f"({when})\n{values['repeat']}; every {values['interval']}, "
                    f"{values['count']} occurrences\n"
                    f"Location: {values.get('location', '')}\n"
                    f"Description: {values.get('description', '')}\n"
                    f"Meeting link: {values.get('meeting_url', '')}\n"
                    f"Categories: {values.get('categories') if values.get('categories') is not None else 'Unsupported (preserved)'}\n"
                    f"Availability: {labels['availability']}; Privacy: {labels['privacy']}; "
                    f"Status: {labels['event_status']}; Priority: {labels['priority']}; "
                    f"Reminder: {labels['reminder']}")
        choice = wx.MessageBox(
            "The iCloud event changed. Nothing was saved or deleted.\n\n"
            f"Current iCloud version:\n{describe(self._display_details(current))}\n\n"
            f"Your draft:\n{describe(draft)}\n\n"
            "Choose Yes to keep your draft, or No to load the iCloud version. "
            "Saving or deleting still requires a separate confirmation.",
            "Review iCloud Conflict", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        )
        self.loaded_version = current["version"]
        self.loaded_details = current
        if choice == wx.NO:
            self._fill(current)
        else:
            if current.get("categories", "") is None:
                self.inputs["categories"].SetValue("")
            for name, control in self.event_choices.items():
                if current.get(name, "") not in dict(cloud.EDITABLE_OPTIONS[name]):
                    control.SetStringSelection("Other (preserved; edit in Apple Calendar)")
        if (choice != wx.NO and (current.get("categories", "") is None or any(
                current.get(name, "") not in dict(options)
                for name, options in cloud.EDITABLE_OPTIONS.items()))):
            self.status.SetValue("Conflict reviewed. Unsupported iCloud options and categories "
                                 "are preserved instead of the corresponding draft values.")
        else:
            self.status.SetValue("Conflict reviewed. No change was sent.")

    def on_account(self, _event):
        if not wx.LaunchDefaultBrowser(APPLE_ACCOUNT_URL):
            self.status.SetValue("Could not open a browser. Visit https://account.apple.com/ directly.")

    def start_saved_connection(self):
        self.on_connect(None)

    def on_connect(self, _event):
        self._connection_verified = False
        if self.saved_account:
            from .icloud_account import ICloudAccountError, account_for_window

            try:
                account = account_for_window(self.GetParent())
            except ICloudAccountError as exc:
                self.status.SetValue(str(exc))
                self.status.SetFocus()
                self.connect_button.Show()
                self.panel.Layout()
                return
            if not account or not account["password"]:
                self.status.SetValue("The saved iCloud account is unavailable. "
                                     "Update it in Preferences and retry.")
                self.status.SetFocus()
                self.connect_button.Show()
                self.panel.Layout()
                return
            if account["email"].casefold() != self.account["email"].casefold():
                self.status.SetValue("The saved iCloud account changed. Close this window and reopen it.")
                self.status.SetFocus()
                return
            email, password = account["email"], account["password"]
        else:
            email = self.inputs["email"].GetValue()
            password = self.inputs["password"].GetValue()
            self.inputs["password"].Clear()
        account_matches = (self.account is not None
                           and email.strip().casefold() == self.account["email"].casefold())
        if self.account is not None and not account_matches and not self.saved_account:
            self.initial_calendar_url = ""
        cached = list((self.account or {}).get("calendars", [])) if account_matches else []
        if self.initial_calendar_url and all(url != self.initial_calendar_url for url, _ in cached):
            cached.append([self.initial_calendar_url, "Selected iCloud calendar"])
        client = None
        try:
            for url, _ in cached:
                cloud._apple_url(url)
            client = cloud.create_client(email, password)
            calendars = [client.calendar(url=url, name=name) for url, name in cached]
        except cloud.ICloudError as exc:
            if client is not None:
                client.close()
            self.status.SetValue(str(exc))
            self.status.SetFocus()
            if self.saved_account:
                self.connect_button.Show()
                self.panel.Layout()
                self.panel.SetupScrolling()
            return
        finally:
            password = ""
        self._connected((client, None, calendars))
        self._enable()
        self.inputs["title"].SetFocus()

    def _connected(self, result):
        self.client, self.principal, self.calendars = result
        if self.saved_account:
            self.connect_button.Hide()
            self.panel.Layout()
            self.panel.SetupScrolling()
        self._calendars_changed()
        match = next((index for index, cal in enumerate(self.calendars)
                      if self.initial_calendar_url and str(cal.url) == self.initial_calendar_url), None)
        if match is not None or (not self.initial_calendar_url and len(self.calendars) == 1):
            self.calendar_choice.SetSelection(match if match is not None else 0)
            self.on_calendar(None)
        elif self.initial_calendar_url:
            self.status.SetValue("The preferred iCloud calendar is unavailable. "
                                 "Expand calendar options to choose an available calendar.")
        else:
            self.status.SetValue("Expand calendar options to choose or refresh iCloud calendars.")
        self.calendar_pane.Collapse()
        self._focus_after = self.inputs["title"]
        self.panel.Layout()
        self.panel.SetupScrolling()

    def _calendars_changed(self):
        self.calendar_choice.Set([str(cal.name or "(Unnamed calendar)") for cal in self.calendars])
        self.calendar = None
        self.calendar_pane.SetLabel("Choose or create an iCloud calendar")
        self.event_list.Clear()
        self.events = []
        self.loaded_event = self.loaded_version = self.loaded_details = None

    def on_refresh_calendars(self, _event):
        def find():
            principal = self.client.principal()
            calendars = principal.calendars()
            for calendar in calendars:
                cloud._apple_url(calendar.url)
            return self.client, principal, calendars

        self._start(find, self._refreshed_calendars,
                    failure_message="Could not refresh iCloud calendars. Check your account and connection.")

    def _refreshed_calendars(self, result):
        if self.calendar is not None:
            self.initial_calendar_url = str(self.calendar.url)
        self._connected(result)
        self.calendar_pane.Expand()
        self.on_pane_changed(None)
        self._focus_after = self.calendar_choice if self.calendars else self.create_calendar_button
        self._remember_calendars()

    def _remember_calendars(self):
        if not self.saved_account:
            return
        from .icloud_account import ICloudAccountError, account_store_for_window

        try:
            store = account_store_for_window(self.GetParent())
            if store is None:
                raise ICloudAccountError("Account storage is unavailable.")
            account = store.load()
            if not account or account["email"].casefold() != self.account["email"].casefold():
                raise ICloudAccountError("The saved iCloud account changed.")
            calendars = [[str(cal.url), str(cal.name or "(Unnamed calendar)")]
                         for cal in self.calendars]
            store.save(account["email"], account["password"],
                       account.get("default_calendar", ""), calendars,
                       account.get("default_timezone", ""))
        except ICloudAccountError as exc:
            self.status.SetValue(f"Calendars refreshed, but the list was not saved: {exc}")

    def on_create_calendar(self, _event):
        with wx.TextEntryDialog(self, "Enter a name for the new iCloud calendar:",
                                "Create iCloud Calendar") as dialog:
            bind_context_help(dialog, {
                first_child(dialog, wx.TextCtrl): "Type a name for the new calendar.",
                **standard_buttons(
                    dialog,
                    ok="Go on with this name. You are asked to confirm before the calendar "
                       "is created on iCloud.",
                    cancel="Close without creating a calendar.",
                ),
            }, "Name a new calendar to create in your iCloud account.",
                title="Create iCloud Calendar Help")
            while True:
                if dialog.ShowModal() != wx.ID_OK:
                    return
                name = dialog.GetValue().strip()
                if name:
                    break
                wx.MessageBox("Enter a calendar name.", "Create iCloud Calendar",
                              wx.OK | wx.ICON_INFORMATION, dialog)
        from .confirmations import confirm

        if not confirm(self, "create-icloud-calendar",
                       f"Create the iCloud calendar “{name}”?", "Create Calendar"):
            return
        def create():
            principal = self.principal or self.client.principal()
            created = cloud.create_calendar(principal, name)
            calendars = principal.calendars()
            for calendar in calendars:
                cloud._apple_url(calendar.url)
            return created, calendars
        self._start(create, self._created_calendar)

    def _created_calendar(self, result):
        created, calendars = result
        self.calendars = list(calendars)
        created_url = str(created.url).rstrip("/")
        selected = next((index for index, cal in enumerate(self.calendars)
                         if str(cal.url).rstrip("/") == created_url), None)
        if selected is None:
            selected = len(self.calendars)
            self.calendars.append(created)
        self._calendars_changed()
        self.calendar_choice.SetSelection(selected)
        self.on_calendar(None)
        self.status.SetValue("Calendar created and selected.")
        self._remember_calendars()
        self._focus_after = self.calendar_choice

    def on_calendar(self, _event):
        selected = self.calendar_choice.GetSelection()
        self.calendar = self.calendars[selected] if selected != wx.NOT_FOUND else None
        self.event_list.Clear()
        self.events = []
        self.loaded_event = self.loaded_version = self.loaded_details = None
        if self.calendar is not None:
            self.calendar_pane.SetLabel(f"Calendar: {self.calendar_choice.GetStringSelection()}")
            self.status.SetValue("Calendar selected. Choose Refresh events to browse its events.")
        else:
            self.calendar_pane.SetLabel("Choose or create an iCloud calendar")
            self.status.SetValue("Choose an iCloud calendar.")
        self._enable()

    def on_refresh(self, _event):
        self.loaded_event = self.loaded_version = self.loaded_details = None
        def fetch():
            events = cloud.list_events(self.calendar)
            labels = []
            for event in events:
                try:
                    component = event.component
                    start, end = component.decoded("dtstart"), component.decoded("dtend")
                    def display(value):
                        if isinstance(value, datetime):
                            return self.date_format.format_datetime(value)
                        return self.date_format.format(value)
                    all_day = type(start) is date and type(end) is date and end > start
                    if all_day:
                        end -= timedelta(days=1)
                    labels.append(f"{display(start)} to {display(end)}"
                                  f"{' (all day)' if all_day else ''} — "
                                  f"{component.get('summary', '(Untitled)')}")
                except (ValueError, KeyError, TypeError, AttributeError):
                    labels.append("Unsupported event; open in Apple Calendar")
            return events, labels
        self._start(fetch, self._refreshed)

    def _refreshed(self, result):
        self.events, labels = result
        self.event_list.Set(labels)
        self.loaded_event = self.loaded_version = self.loaded_details = None
        self.status.SetValue(f"Loaded {len(labels)} events and series.")
        self._focus_after = self.event_list if labels else self.status

    def on_event_selection(self, _event):
        self.loaded_event = self.loaded_version = self.loaded_details = None
        self._enable()

    def on_load(self, _event):
        index = self.event_list.GetSelection()
        if index == wx.NOT_FOUND:
            self.status.SetValue("Select an event first.")
            return
        event = self.events[index]
        self._start(lambda: cloud.load_event(
            event, allow_all_day=True, allow_complex_recurrence=True),
                    lambda details: self._loaded(event, details))

    def _loaded(self, event, details):
        self.loaded_event, self.loaded_version = event, details["version"]
        self.loaded_details = details
        self._fill(details)
        if details.get("recurrence_locked"):
            self.status.SetValue("Event loaded. Its custom recurrence is preserved; dates and "
                                 "repeat cannot be changed here. Edits apply to the series.")
        else:
            self.status.SetValue("Event loaded. Changes apply to the entire series.")
        self._focus_after = self.inputs["title"]

    def _fill(self, details):
        details = self._display_details(details)
        self.all_day.SetValue(details.get("all_day", False))
        self.duration.SetSelection(0)
        for key in ("title", "zone", "interval", "count", "location", "description",
                    "meeting_url", "categories"):
            self.inputs[key].SetValue(details.get(key) or "")
        for key in ("start", "end"):
            if details.get("all_day"):
                day, clock = details[key], ""
            else:
                day, clock = details[key].rsplit(" ", 1)
            self.inputs[f"{key}_date"].SetValue(day)
            self.inputs[f"{key}_time"].SetValue(clock)
        self.repeat.SetStringSelection(details["repeat"])
        for name, control in self.event_choices.items():
            label = dict(cloud.EDITABLE_OPTIONS[name]).get(
                details.get(name, ""), "Other (preserved; edit in Apple Calendar)")
            control.SetStringSelection(label)

    def _choice_values(self):
        result = {}
        for name, control in self.event_choices.items():
            choices = {label: value for value, label in cloud.EDITABLE_OPTIONS[name]}
            label = control.GetStringSelection()
            if label in choices:
                result[name] = choices[label]
            else:
                original = (self.loaded_details or {}).get(name)
                result[name] = (original if original is not None and original not in choices.values()
                                else cloud.UNSUPPORTED_REMINDER)
        return result

    def _display_details(self, details):
        result = dict(details)
        for key in ("start", "end"):
            if details.get("all_day"):
                value = datetime.strptime(details[key], "%Y-%m-%d")
                if key == "end":
                    value -= timedelta(days=1)
                result[key] = self.date_format.format(value)
            else:
                result[key] = self.date_format.format_datetime(
                    datetime.strptime(details[key], "%Y-%m-%d %H:%M"), timespec="minutes"
                )
        return result

    def _draft_datetime(self, key):
        if self.all_day.GetValue():
            return self.inputs[f"{key}_date"].GetValue().strip()
        return f"{self.inputs[f'{key}_date'].GetValue().strip()} {self.inputs[f'{key}_time'].GetValue().strip()}"

    def _input_time(self, key):
        try:
            self.date_format.parse(self.inputs[f"{key}_date"].GetValue())
        except ValueError:
            raise ValueError(f"Enter a valid {key} date in {self.date_format.label} format.") from None
        try:
            value = self.date_format.parse_datetime(self._draft_datetime(key))
        except ValueError:
            raise ValueError(f"Enter a valid {key} time in 24-hour HH:MM format.") from None
        return value.isoformat(" ", timespec="minutes")

    def _event_times(self):
        if self.all_day.GetValue():
            try:
                start = self.date_format.parse(self.inputs["start_date"].GetValue())
                end = self.date_format.parse(self.inputs["end_date"].GetValue())
                if end < start:
                    raise ValueError
                return start.isoformat(), (end + timedelta(days=1)).isoformat()
            except (ValueError, OverflowError):
                raise ValueError("Enter valid all-day dates; the last day cannot precede the start.") from None
        start, end = self._input_time("start"), self._input_time("end")
        if end[:10] < start[:10]:
            raise ValueError("The end date cannot be before the start date.")
        if end <= start:
            raise ValueError("The end time must be after the start time on the same day.")
        return start, end

    def _ical(self):
        values = {key: control.GetValue() for key, control in self.inputs.items()}
        values["start"], values["end"] = self._event_times()
        locked = (self.loaded_details or {}).get("recurrence_locked", False)
        return cloud.create_ical(values["title"], values["start"], values["end"], values["zone"],
                                 "None" if locked else self.repeat.GetStringSelection(),
                                 "1" if locked else values["interval"],
                                 "1" if locked else values["count"],
                                 all_day=self.all_day.GetValue())

    def _confirm(self, action, *, new_event=False):
        title = self.inputs["title"].GetValue()
        repeat = self.repeat.GetStringSelection()
        existing_repeat = (self.loaded_details or {}).get("repeat", "None")
        subject = "event series" if repeat != "None" or (
            not new_event and existing_repeat != "None") else "event"
        day_type = ("All day (end date is inclusive)" if self.all_day.GetValue()
                    else f"Time zone: {self.inputs['zone'].GetValue()}")
        details = (f"{action} this {subject} on iCloud?\n\nTitle: {title}\n"
                   f"Start: {self._draft_datetime('start')}\nEnd: {self._draft_datetime('end')}\n"
                   f"{day_type}\nRepeat: {repeat}")
        if repeat not in ("None", "Custom (preserved)"):
            interval = self.inputs["interval"].GetValue()
            count = self.inputs["count"].GetValue()
            unit = {"Daily": "day", "Weekly": "week", "Monthly": "month",
                    "Yearly": "year"}[repeat]
            details += f", every {interval} {unit}{'' if interval == '1' else 's'}, for {count} occurrences"
            if repeat in ("Monthly", "Yearly"):
                details += "; dates that do not exist are skipped"
        elif repeat == "Custom (preserved)":
            details += " (dates and repeat cannot be changed here)"
        details += (f"\nLocation: {self.inputs['location'].GetValue() or 'None'}"
                    f"\nDescription: {self.inputs['description'].GetValue() or 'None'}"
                    f"\nMeeting link: {self.inputs['meeting_url'].GetValue() or 'None'}"
                    f"\nCategories: "
                    f"{'Unsupported (preserved)' if (self.loaded_details or {}).get('categories', '') is None else self.inputs['categories'].GetValue() or 'None'}")
        details += "".join(f"\n{label}: {self.event_choices[name].GetStringSelection()}"
                           for name, label in (("availability", "Availability"), ("privacy", "Privacy"),
                                               ("event_status", "Status"), ("priority", "Priority"),
                                               ("reminder", "Reminder")))
        if new_event:
            people = "\n".join(f"{name} <{email}>" for name, email in self.participants) or "None"
            disposition = ("iCloud may send invitations" if self.invite_check.GetValue()
                           else "No invitations; recipients are stored as event description text")
            details += f"\nContacts:\n{people}\n{disposition}."
        if new_event and not self.invite_check.GetValue():
            from .confirmations import confirm

            return confirm(self, "create-icloud-event", details, "Confirm iCloud Change")
        return wx.MessageBox(details, "Confirm iCloud Change",
                             wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) == wx.YES

    def on_add(self, _event):
        if self.future is not None:
            self.status.SetValue("Wait for the current iCloud operation to finish.")
            self.status.SetFocus()
            return
        if self.calendar is None:
            message = "Select an iCloud calendar before creating an event."
            self.status.SetValue(message)
            wx.MessageBox(message, "Choose a calendar", wx.OK | wx.ICON_INFORMATION, self)
            self.calendar_pane.Expand()
            self.on_pane_changed(None)
            if self.calendar_choice.IsEnabled():
                self.calendar_choice.SetFocus()
            else:
                self.status.SetFocus()
            return
        if (self.loaded_details or {}).get("recurrence_locked"):
            self.status.SetValue("This event has a custom recurrence. Refresh events before "
                                 "creating a new event.")
            self.status.SetFocus()
            return
        if (self.loaded_details or {}).get("categories", "") is None:
            self.status.SetValue("This event has unsupported categories. Refresh events before "
                                 "creating a new event.")
            self.status.SetFocus()
            return
        participants = tuple(self.participants)
        meeting_url = self.inputs["meeting_url"].GetValue().strip()
        location = self.inputs["location"].GetValue()
        description = self.inputs["description"].GetValue()
        categories = self.inputs["categories"].GetValue()
        send = self.invite_check.GetValue()
        all_day = self.all_day.GetValue()
        choice_values = self._choice_values()
        if any(value not in dict(cloud.EDITABLE_OPTIONS[name])
               for name, value in choice_values.items()):
            self.status.SetValue("This loaded event has an unsupported option. "
                                 "Refresh events before creating a new event.")
            self.status.SetFocus()
            return
        reminder = choice_values.pop("reminder")
        choices = {name: value for name, value in choice_values.items() if value}
        try:
            start, end = self._event_times()
            values = (self.inputs["title"].GetValue(), start,
                      end, self.inputs["zone"].GetValue(),
                      self.repeat.GetStringSelection(), self.inputs["interval"].GetValue(),
                      self.inputs["count"].GetValue())
            cloud.create_ical(*values, participants=participants, meeting_url=meeting_url,
                              location=location, description=description, all_day=all_day,
                              choices=choices, reminder=reminder, categories=categories)
        except (ValueError, cloud.ICloudError) as exc:
            self.status.SetValue(str(exc))
            self.status.SetFocus()
            return
        if not self._confirm("Create", new_event=True):
            return
        if send and wx.MessageBox(
            "Ask iCloud to send invitations to the selected contacts? The event details and "
            "meeting link, which may contain a password, will be shared. iCloud controls "
            "delivery. This cannot be undone by closing this window.",
            "Confirm Sending Invitations", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        def create():
            principal = self.principal or (self.client.principal() if send else None)
            extra = {"all_day": True} if all_day else {}
            if choices:
                extra["choices"] = choices
            if reminder:
                extra["reminder"] = reminder
            if categories:
                extra["categories"] = categories
            return cloud.create_meeting_event(
                self.calendar, principal, values, participants, meeting_url,
                send_invitations=send, confirmed_invitations=send,
                location=location, description=description, **extra)

        self._start(create, lambda result: self._added(result, send))

    def on_select_contacts(self, _event):
        from .icloud_contacts_ui import open_contacts

        selected = open_contacts(self, self.client, picker=True)
        if selected:
            self._add_recipients(selected)
        self._enable()

    def _add_recipients(self, recipients):
        merged = list(self.participants)
        seen = {email.casefold() for _, email in merged}
        for name, email in recipients:
            if email.strip().casefold() not in seen:
                merged.append((name, email))
                seen.add(email.strip().casefold())
        try:
            participants = cloud._validate_participants(merged)
        except cloud.ICloudError as exc:
            self.status.SetValue(str(exc))
            self.status.SetFocus()
            return False
        self.participants = list(participants)
        self.participants_list.Set([f"{name} <{email}>" for name, email in participants])
        self.status.SetValue(f"{len(participants)} recipients in the event draft. "
                             "No invitations have been sent.")
        self._enable()
        return True

    def on_add_recipient(self, _event):
        address = self.recipient_email.GetValue().strip()
        if self._add_recipients([(address, address)]):
            self.recipient_email.Clear()
            self.recipient_email.SetFocus()

    def on_remove_recipient(self, _event):
        index = self.participants_list.GetSelection()
        if index == wx.NOT_FOUND:
            return
        self.participants.pop(index)
        self.participants_list.Set([f"{name} <{email}>" for name, email in self.participants])
        if self.participants:
            self.participants_list.SetSelection(min(index, len(self.participants) - 1))
        else:
            self.recipient_email.SetFocus()
        if not self.participants:
            self.invite_check.SetValue(False)
        self.status.SetValue(f"Recipient removed. {len(self.participants)} remain in the draft.")
        self._enable()

    def on_clear_contacts(self, _event):
        self.participants = []
        self.participants_list.Clear()
        self.invite_check.SetValue(False)
        self._enable()

    def on_save(self, _event):
        try:
            original = self.loaded_details or {}
            if original and self.all_day.GetValue() != original.get("all_day", False):
                raise cloud.ICloudError("The event type changed. Reload it before saving.")
            ical = self._ical()
            fields = {key: self.inputs[key].GetValue()
                      for key in ("location", "description", "meeting_url")}
            if original.get("categories", "") is not None:
                fields["categories"] = self.inputs["categories"].GetValue()
            choices = self._choice_values()
            if any(value not in dict(cloud.EDITABLE_OPTIONS[name])
                   and value != original.get(name) for name, value in choices.items()):
                raise cloud.ICloudError("Choose a supported event option before saving.")
            fields.update(choices)
            fields = {key: value for key, value in fields.items()
                      if value != original.get(key, "")}
            if fields.get("meeting_url") and not cloud.validate_url(fields["meeting_url"]):
                raise cloud.ICloudError("Enter a valid meeting link or leave it blank.")
            start, end = self._event_times()
            schedule = {"start": start, "end": end,
                        "zone": "" if self.all_day.GetValue() else self.inputs["zone"].GetValue(),
                        "repeat": self.repeat.GetStringSelection(),
                        "interval": self.inputs["interval"].GetValue(),
                        "count": self.inputs["count"].GetValue()}
            schedule_changed = any(value != original.get(key) for key, value in schedule.items())
            recurrence_changed = any(schedule[key] != original.get(key)
                                     for key in ("repeat", "interval", "count"))
            if original.get("recurrence_locked") and schedule_changed:
                raise cloud.ICloudError("The custom recurrence changed. Reload the event before saving.")
            title_changed = self.inputs["title"].GetValue() != original.get("title")
        except (ValueError, cloud.ICloudError) as exc:
            self.status.SetValue(str(exc))
            self.status.SetFocus()
            return
        if self._confirm("Save changes to"):
            self._start(lambda: cloud.update_event(self.loaded_event, self.loaded_version, ical,
                                                    fields=fields, schedule_changed=schedule_changed,
                                                    title_changed=title_changed,
                                                    recurrence_changed=recurrence_changed),
                        self._changed)

    def on_delete(self, _event):
        detail = self._display_details(self.loaded_details)
        day_type = ("All day (end date is inclusive)" if detail.get("all_day")
                    else f"Time zone: {detail['zone']}")
        notice = (f"Delete this entire event or series from iCloud?\n\n"
                  f"Title: {detail['title']}\nStart: {detail['start']}\nEnd: {detail['end']}\n"
                  f"{day_type}\nRepeat: {detail['repeat']}")
        if wx.MessageBox(notice, "Confirm iCloud Deletion",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) == wx.YES:
            self._start(lambda: cloud.delete_event(self.loaded_event, self.loaded_version),
                        self._changed)

    def _changed(self, _result):
        self.loaded_event = self.loaded_version = self.loaded_details = None
        self.status.SetValue("Change completed. Refresh events to view the current calendar.")
        self._focus_after = self.status

    def _added(self, result, sent):
        self._changed(result)
        self.on_clear_contacts(None)
        if sent:
            self.status.SetValue("Event created. iCloud controls invitation delivery; "
                                 "check Apple Calendar.")

    def on_close(self, event):
        if self.future is not None:
            self.status.SetValue("Wait for the current iCloud operation to finish.")
            _safe_set_focus(self.status)
            if isinstance(event, wx.CloseEvent):
                event.Veto()
            return
        self._closing = True
        self.timer.Stop()
        if (self.client is not None and self._connection_verified
                and self.session_owner is not None
                and self.session_owner.preferences.icloud_draft_after_meeting):
            self.session_owner.close_icloud_session()
            self.session_owner.icloud_calendar_session = ICloudCalendarSession(
                self.client, self.principal, self.calendars, self.executor
            )
        else:
            try:
                if self.client is not None:
                    self.client.close()
            finally:
                self.executor.shutdown(wait=False)
        self.EndModal(wx.ID_CANCEL)


def open_icloud(parent, meeting=None, calendar_url=None, *, require_session=False,
                account_override=None):
    from .icloud_account import account_for_window

    owner = parent
    while owner is not None and not hasattr(owner, "icloud_calendar_session"):
        owner = owner.GetParent()
    if account_override is not None:
        owner = None
    if require_session and (owner is None or owner.icloud_calendar_session is None
                            or not owner.preferences.icloud_draft_after_meeting):
        return
    account = account_override if account_override is not None else account_for_window(parent)
    with ICloudDialog(parent, meeting=meeting, account=account, calendar_url=calendar_url,
                      session_owner=owner) as dialog:
        session = owner.icloud_calendar_session if owner is not None else None
        if require_session and (session is None or not owner.preferences.icloud_draft_after_meeting):
            dialog.executor.shutdown(wait=False)
            return
        if session is not None:
            owner.icloud_calendar_session = None
            dialog.executor.shutdown(wait=False)
            dialog.executor = session.executor
            dialog._connected((session.client, session.principal, session.calendars))
            dialog._connection_verified = True
            dialog._enable()
        elif dialog.saved_account:
            wx.CallAfter(dialog.start_saved_connection)
        dialog.ShowModal()
