"""Modal editor for creating and editing local calendar events.

Used for New event, Edit event and "Create local event from meeting". The
dialog saves directly to the local store; callers read ``saved_id`` and
``saved_date`` after ``ShowModal()`` returns ``wx.ID_OK``.
"""

import sqlite3
from datetime import date, datetime

import wx

from .calendar_store import validate_meeting_link
from .context_help import bind_context_help

# Limits of the local store's repeating series.
MAX_INTERVAL = 30
MIN_OCCURRENCES, MAX_OCCURRENCES = 2, 366

# Attribute names of the editable fields, in Tab order.
FIELDS = ("title_input", "link_input", "date_input", "start_input", "end_input",
          "overnight_input", "recurrence_choice", "recurrence_interval", "recurrence_count",
          "reminder_enabled", "reminder_minutes")


class EventEditorDialog(wx.Dialog):
    """Create or edit one local event; Enter or Ctrl+S saves, Esc asks before discarding."""

    def __init__(self, parent, store, date_format, *, event=None, meeting=None,
                 initial_date=None, focus=None):
        from .calendar_ui import _redact

        # The window title is spoken; never read links or passcodes in it.
        title = _redact(event.get("title", ""), 120) if event else ""
        super().__init__(parent, title=f"Edit event: {title}" if event else "New event",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.store = store
        self.date_format = date_format
        self.event = event
        self.editing_id = event["id"] if event else None
        self.editing_series = bool(event and event.get("series_id"))
        self.saved_id = None
        self.saved_date = None
        self.saved_values = None
        self._last_field = None
        initial_date = initial_date or date.today()
        reminders = store.list_reminders(event["id"]) if event else []

        root = wx.BoxSizer(wx.VERTICAL)
        self.note = wx.StaticText(self, label="")
        root.Add(self.note, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)
        form = wx.FlexGridSizer(cols=2, vgap=8, hgap=10)
        form.AddGrowableCol(1, 1)

        def row(label, control):
            form.Add(wx.StaticText(self, label=label), 0, wx.ALIGN_CENTER_VERTICAL)
            form.Add(control, 1, wx.EXPAND)
            return control

        self.title_input = row("Event t&itle:", wx.TextCtrl(self))
        self.link_input = row("Meeting &link (optional):", wx.TextCtrl(self))
        self.date_input = row(f"Event &date ({date_format.label}):",
                              wx.TextCtrl(self, value=date_format.format(initial_date)))
        self.start_input = row("St&art time (HH:MM):", wx.TextCtrl(self))
        self.end_input = row("E&nd time (HH:MM):", wx.TextCtrl(self))
        root.Add(form, 0, wx.EXPAND | wx.ALL, 10)
        self.overnight_input = wx.CheckBox(self, label="Ends the ne&xt day")
        root.Add(self.overnight_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        repeat = wx.FlexGridSizer(cols=2, vgap=8, hgap=10)
        repeat.Add(wx.StaticText(self, label="&Repeat:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.recurrence_choice = wx.Choice(self, choices=["Does not repeat", "Daily", "Weekly"])
        self.recurrence_choice.SetSelection(0)
        repeat.Add(self.recurrence_choice)
        repeat.Add(wx.StaticText(self, label="Interval (days or wee&ks):"), 0,
                   wx.ALIGN_CENTER_VERTICAL)
        self.recurrence_interval = wx.TextCtrl(self, value="1", size=self.FromDIP((60, -1)))
        repeat.Add(self.recurrence_interval)
        repeat.Add(wx.StaticText(self, label="Total &occurrences:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.recurrence_count = wx.TextCtrl(self, value="5", size=self.FromDIP((60, -1)))
        repeat.Add(self.recurrence_count)
        self.repeat_sizer = repeat
        root.Add(repeat, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        self.reminder_enabled = wx.CheckBox(self, label="Ena&ble the first reminder")
        root.Add(self.reminder_enabled, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        reminder_row = wx.BoxSizer(wx.HORIZONTAL)
        reminder_row.Add(wx.StaticText(self, label="Reminder lead time in min&utes:"), 0,
                         wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.reminder_minutes = wx.TextCtrl(self, value="15")
        reminder_row.Add(self.reminder_minutes)
        root.Add(reminder_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        buttons = wx.StdDialogButtonSizer()
        self.save_button = wx.Button(self, wx.ID_SAVE, label="&Save")
        self.cancel_button = wx.Button(self, wx.ID_CANCEL, label="Cancel")
        buttons.AddButton(self.save_button)
        buttons.AddButton(self.cancel_button)
        buttons.Realize()
        root.Add(buttons, 0, wx.EXPAND | wx.ALL, 10)
        self.save_button.SetDefault()
        self.SetAffirmativeId(wx.ID_SAVE)
        self.SetEscapeId(wx.ID_CANCEL)

        notes = []
        self.repeat_message = ""
        if event:
            self.title_input.SetValue(event["title"])
            self.link_input.SetValue(event.get("meeting_link") or "")
            self.date_input.SetValue(date_format.format(date.fromisoformat(event["date"])))
            self.start_input.SetValue(event["start"])
            self.end_input.SetValue(event["end"])
            self.overnight_input.SetValue(bool(event.get("overnight")))
            # Repeat settings of an existing event or series cannot change here.
            root.Show(repeat, False, recursive=True)
            reminder = reminders[0] if reminders else None
            self.reminder_enabled.SetValue(reminder is not None)
            if reminder is not None:
                self.reminder_minutes.SetValue(str(reminder["lead_minutes"]))
            if self.editing_series:
                notes.append("This event is part of a series. Repeat settings stay fixed; "
                             "Save asks whether to update this occurrence or the whole series.")
            if len(reminders) > 1:
                notes.append("Only the first reminder is edited here. "
                             "Other reminders are in the reminders list.")
        elif meeting is not None:
            self.prefill_meeting(meeting)
            notes.append("New local event from the selected meeting. Set the date and times, "
                         "then Save. Nothing is uploaded or opened.")
            self.repeat_message = self.prefill_repeat(meeting)
            if self.repeat_message:
                notes.append(self.repeat_message)
        self.note.SetLabel(" ".join(notes))
        self.note.Wrap(self.FromDIP(560))
        self.note.Show(bool(notes))

        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((520, -1)))
        self.on_reminder_toggle(None)
        self.on_recurrence_choice(None)
        self.form_baseline = self._form_values()

        save_id = wx.NewIdRef()
        self.Bind(wx.EVT_MENU, self.on_save, id=save_id)
        self.SetAcceleratorTable(wx.AcceleratorTable([(wx.ACCEL_CTRL, ord("S"), save_id)]))
        self.Bind(wx.EVT_BUTTON, self.on_save, self.save_button)
        self.Bind(wx.EVT_BUTTON, self.on_cancel, id=wx.ID_CANCEL)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_CHECKBOX, self.on_reminder_toggle, self.reminder_enabled)
        self.Bind(wx.EVT_CHOICE, self.on_recurrence_choice, self.recurrence_choice)
        self.Bind(wx.EVT_CHILD_FOCUS, self._on_child_focus)
        series_help = (" This event is part of a series. Repeat settings stay fixed; Save asks "
                       "whether to update this occurrence or the whole series."
                       if self.editing_series else "")
        bind_context_help(self, {
            self.title_input: "Enter a short event title." + series_help,
            self.link_input: "Optionally paste a complete meeting link using Ctrl+V. Query strings "
                             "and passcodes are kept but never shown in event details. Leave empty "
                             "for an event without a link. Links stay local and are included "
                             "unencrypted in calendar backups.",
            self.date_input: f"Enter the event date in {date_format.label} format.",
            self.start_input: "Enter the event start time in 24-hour HH:MM format.",
            self.end_input: "Enter the event end time in 24-hour HH:MM format, later than the "
                            "start time. For an overnight event, select Ends the next day and "
                            "enter an earlier end time.",
            self.overnight_input: "Select when the event ends on the following local date. Dates "
                                  "and times use the computer's current local time zone.",
            self.recurrence_choice: "Create a finite daily or weekly series of 2 to 366 "
                                    "occurrences. Monthly and indefinite repeats are not supported.",
            self.recurrence_interval: "Repeat every 1 to 30 days or weeks.",
            self.recurrence_count: "Enter 2 to 366 total occurrences, including the first event.",
            self.reminder_enabled: "Select to get one local reminder for this event. In-app "
                                   "reminders need the app running and the device awake.",
            self.reminder_minutes: "Enter the number of minutes before the event to alert.",
            self.save_button: "Validate and save the event in the local calendar. Enter or "
                              "Ctrl+S also saves.",
            self.cancel_button: "Close without saving. If you changed anything you are asked "
                                "before the changes are discarded.",
        }, "Enter the event details. Enter or Ctrl+S saves; Escape cancels and asks before "
           "discarding changes. F1 does not save or discard anything.", title="Event help")
        target = getattr(self, focus, None) if focus in FIELDS else None
        if target is None or not target.IsShown():
            target = self.date_input if meeting is not None and not event else self.title_input
        target.SetFocus()
        self._last_field = target

    # ------------------------------------------------------------------ state
    def prefill_meeting(self, meeting):
        """Fill an unsaved draft from a saved meeting's name/title and url/link."""
        title = meeting.get("name", meeting.get("title", ""))
        link = validate_meeting_link(meeting.get("url", meeting.get("meeting_link", "")))
        if not isinstance(title, str):
            raise ValueError("The selected meeting needs a text title.")  # noqa: TRY004
        self.title_input.SetValue(title)
        self.link_input.SetValue(link)
        return True

    def prefill_repeat(self, meeting):
        """Fill date, start and Repeat from an invitation's ``occurrence`` and ``repeat``.

        Only daily and weekly-on-the-start's-weekday repeats within this form's limits are
        filled in. Returns a status message (empty when nothing needs saying)."""
        occurrence = meeting.get("occurrence")
        repeat = meeting.get("repeat")
        start = getattr(occurrence, "start", None)
        if not isinstance(start, datetime):
            return ""
        local = start.astimezone() if start.tzinfo is not None else start
        self.date_input.SetValue(self.date_format.format(local.date()))
        self.start_input.SetValue(local.strftime("%H:%M"))
        if repeat is None:
            return ""
        try:
            rule = repeat.simple_rule(start.date())
        except (AttributeError, TypeError, ValueError, OverflowError):
            rule = None
        if rule is not None:
            frequency, interval, total = rule
            if (frequency in ("daily", "weekly") and 1 <= interval <= MAX_INTERVAL
                    and MIN_OCCURRENCES <= total <= MAX_OCCURRENCES):
                self.recurrence_choice.SetStringSelection(frequency.capitalize())
                self.recurrence_interval.SetValue(str(interval))
                self.recurrence_count.SetValue(str(total))
                return ""
        try:
            described = repeat.describe()
        except (AttributeError, TypeError, ValueError):
            described = "unknown"
        return (f"The invitation's repeat ({described}) could not be filled in; "
                "set it yourself.")

    def _form_values(self):
        return (self.title_input.GetValue(), self.date_input.GetValue(),
                self.start_input.GetValue(), self.end_input.GetValue(),
                self.overnight_input.GetValue(),
                self.reminder_enabled.GetValue(), self.reminder_minutes.GetValue(),
                self.recurrence_choice.GetSelection(), self.recurrence_interval.GetValue(),
                self.recurrence_count.GetValue(), self.link_input.GetValue())

    def is_dirty(self):
        return self._form_values() != self.form_baseline

    def _on_child_focus(self, event):
        window = event.GetWindow()
        if window is not None and any(window is getattr(self, name) for name in FIELDS):
            self._last_field = window
        event.Skip()

    def on_reminder_toggle(self, _event):
        self.reminder_minutes.Enable(self.reminder_enabled.GetValue())

    def on_recurrence_choice(self, _event):
        enabled = self.recurrence_choice.GetSelection() != 0 and not self.editing_id
        self.recurrence_interval.Enable(enabled)
        self.recurrence_count.Enable(enabled)

    # ---------------------------------------------------------------- closing
    def confirm_discard(self):
        """Return True when the dialog may close without saving."""
        if not self.is_dirty():
            return True
        if wx.MessageBox("Discard changes to this event?", "Unsaved event",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) == wx.YES:
            return True
        field = self._last_field
        if field is not None and field.IsShown() and field.IsEnabled():
            field.SetFocus()
        return False

    def on_cancel(self, _event):
        if self.confirm_discard():
            self._finish(wx.ID_CANCEL)

    def on_close(self, event):
        if event.CanVeto() and not self.confirm_discard():
            event.Veto()
            return
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.SetReturnCode(wx.ID_CANCEL)
            event.Skip()

    def _finish(self, code):
        if self.IsModal():
            self.EndModal(code)
        else:
            self.SetReturnCode(code)
            self.Hide()

    def _field_for_error(self, message):
        """The field a validation message is about, so focus can go to the problem."""
        text = message.casefold()
        for words, name in ((("reminder",), "reminder_minutes"),
                            (("interval",), "recurrence_interval"),
                            (("recurring series", "occurrence count", "recurrence extends"),
                             "recurrence_count"),
                            (("recurrence",), "recurrence_choice"),
                            (("link",), "link_input"),
                            (("title",), "title_input"),
                            (("overnight", "end time"), "end_input"),
                            (("start time",), "start_input"),
                            (("date",), "date_input")):
            if any(word in text for word in words):
                return getattr(self, name)
        return None

    def _show_error(self, title, error):
        wx.MessageBox(str(error), title, wx.OK | wx.ICON_ERROR, self)

    def on_save(self, _event):
        values = self._form_values()
        try:
            event_date = self.date_format.parse(values[1])
            stored = (values[0], event_date.isoformat(), *values[2:4])
            reminder_minutes = None
            if values[5]:
                if not values[6].isdigit():
                    raise ValueError("Enter a reminder lead time in whole minutes.")
                reminder_minutes = int(values[6])
            options = {"overnight": values[4], "meeting_link": values[10]}
            if self.editing_id:
                edit = self.store.edit_event
                if self.editing_series:
                    scope = wx.MessageBox(
                        "Update every remaining occurrence in this recurring series?\n\n"
                        "Choose Yes for the whole series, No for this occurrence only, "
                        "or Cancel to keep editing.",
                        "Edit recurring event",
                        wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
                    )
                    if scope == wx.CANCEL:
                        return
                    if scope == wx.YES:
                        edit = self.store.edit_series
                edit(self.editing_id, *stored, reminder_minutes, **options)
                saved_id = self.editing_id
            else:
                frequency = {"Daily": "daily", "Weekly": "weekly"}.get(
                    self.recurrence_choice.GetStringSelection())
                interval_text = self.recurrence_interval.GetValue()
                count_text = self.recurrence_count.GetValue()
                if frequency and (not interval_text.isdigit() or not count_text.isdigit()):
                    raise ValueError("Enter whole-number recurrence interval and occurrence count.")
                saved_id = self.store.add_event(
                    *stored, reminder_minutes, **options,
                    recurrence_frequency=frequency,
                    recurrence_interval=int(interval_text) if frequency else 1,
                    occurrence_count=int(count_text) if frequency else 1,
                )
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not save event", exc)
            field = self._field_for_error(str(exc)) if isinstance(exc, ValueError) else None
            if field is not None and field.IsShown() and field.IsEnabled():
                field.SetFocus()
                if isinstance(field, wx.TextCtrl):
                    field.SelectAll()
            return
        self.saved_id = saved_id
        self.saved_date = event_date
        self.saved_values = values
        self.form_baseline = values
        self._finish(wx.ID_OK)
