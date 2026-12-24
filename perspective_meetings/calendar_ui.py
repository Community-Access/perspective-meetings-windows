"""Accessible native combined agenda with local calendar management."""

import calendar
import html
import os
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import wx
import wx.lib.scrolledpanel

from . import features
from .calendar_sources import (
    adjacent_item,
    filter_items,
    google_item,
    local_item,
    outlook_item,
)
from .calendar_store import CalendarStore, validate_meeting_link
from .calendar_view import (
    COLUMNS,
    read_preferences,
    recurrence_text,
    sort_agenda,
    write_preferences,
)
from .choice_commit import bind_commit_choice
from .speech import announce
from .context_help import bind_context_help, first_child, standard_buttons
from .date_format import for_window
from .diagnostics import log_event
from .library import validate_url


def _google_beta_enabled(parent, data_dir):
    if not features.SHOW_GOOGLE_INTEGRATIONS:
        return False
    top = wx.GetTopLevelParent(parent) if parent else None
    preferences = getattr(top, "preferences", None)
    if preferences is not None:
        return (getattr(preferences, "beta_features_enabled", False) is True
                and getattr(top, "beta_enabled_at_start", True) is True)
    if data_dir is None:
        return False
    from .settings import load_preferences

    try:
        return load_preferences(Path(data_dir) / "preferences.json").beta_features_enabled
    except (OSError, ValueError):
        log_event("google_calendar_settings", status="failed", reason="preferences_unavailable")
        return False


def _google_time_changes(snapshot, start_text, end_text):
    """Validate both boundaries without changing an event's all-day or zone semantics."""
    original = (snapshot["start"], snapshot["end"])
    if not all(isinstance(item, dict) and set(item) <= {"date", "dateTime", "timeZone"}
               for item in original):
        raise ValueError("This event's time metadata cannot be safely edited here.")
    if all("date" in item and "dateTime" not in item for item in original):
        key = "date"
    elif all("dateTime" in item and "date" not in item for item in original):
        key = "dateTime"
    else:
        raise ValueError("This event's start and end have incompatible time formats.")
    changes, moments = {}, []
    for name, old, text in zip(("start", "end"), original, (start_text, end_text)):
        text = text.strip()
        try:
            if key == "date":
                moment = date.fromisoformat(text)
                if moment.isoformat() != text:
                    raise ValueError
            else:
                if not re.fullmatch(
                    r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)", text
                ):
                    raise ValueError
                moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
                if moment.utcoffset() is None:
                    raise ValueError
                zone_name = old.get("timeZone")
                if zone_name:
                    zoned = moment.astimezone(ZoneInfo(zone_name))
                    if (zoned.replace(tzinfo=None) != moment.replace(tzinfo=None)
                            or zoned.utcoffset() != moment.utcoffset()):
                        raise ValueError
            moments.append(moment)
        except (ValueError, TypeError, OverflowError, ZoneInfoNotFoundError):
            raise ValueError(
                "Enter valid dates or date-times with explicit offsets matching the original time zones."
            ) from None
        changes[name] = dict(old, **{key: text})
    if moments[1] <= moments[0]:
        raise ValueError("End must be after start. All-day end dates are exclusive.")
    return changes


_URL_RE = re.compile(
    r"(?i)(?:\b[a-z][a-z0-9+.-]{1,15}://|\bwww\.|\b(?:mailto|tel|sip|zoommtg|msteams):)[^\s<>\"']*")
# Links without a scheme, such as "zoom.us/j/123" or "teams.microsoft.com/l/meetup-join/...".
_BARE_LINK_RE = re.compile(r"(?i)\b(?:[a-z0-9-]+\.)+[a-z]{2,}/[^\s<>\"']*")
# SIP and similar addresses that embed a meeting ID, such as "81234567890@zoomcrc.com".
_SIP_RE = re.compile(r"[^\s<>\"'@]*\d{9,}[^\s<>\"'@]*@[^\s<>\"']+")
# One-tap dial strings: "+13125550100,,81234567890#,,,,*111111#" keeps only the phone number.
_DIAL_RE = re.compile(r"(?<=\d)(?:,,|;)[0-9#*,;]+")
_SECRET_RE = re.compile(
    r"\b((?i:pass\s?codes?|passwords?|passwd|pwd|"
    r"(?:access|meeting|conference|participant|host|attendee|dial-in|webinar)\s+"
    r"(?:codes?|ids?\s+and\s+passwords?|ids?|numbers?|passwords?|pins?))|PINs?)\b"
    r"(\s*(?:(?i:is)\b|:|=|#|-)?\s*)(\d[\d \-]*\d|[^\s,;]+)")
_MEETING_SERVICES = (
    ("zoom.us", "Zoom"), ("zoomgov.com", "Zoom"), ("teams.microsoft.com", "Microsoft Teams"),
    ("teams.live.com", "Microsoft Teams"), ("meet.google.com", "Google Meet"),
    ("webex.com", "Webex"), ("gotomeeting.com", "GoTo Meeting"), ("goto.com", "GoTo"),
    ("whereby.com", "Whereby"), ("chime.aws", "Amazon Chime"), ("bluejeans.com", "BlueJeans"),
    ("skype.com", "Skype"), ("meet.jit.si", "Jitsi Meet"),
)
MAX_DETAIL_ATTENDEES = 50


def _redact(text, limit=2000):
    """Make free text safe to show or speak: no links, meeting IDs, SIP addresses,
    dial-in codes, passcodes, passwords or PINs."""
    text = html.unescape(re.sub(r"<[^>]{0,500}>", " ", str(text or "")))
    text = " ".join(text.split())
    text = _URL_RE.sub("[link]", text)
    text = _SIP_RE.sub("[hidden]", text)
    text = _BARE_LINK_RE.sub("[link]", text)
    text = _DIAL_RE.sub(",,[hidden]", text)
    text = _SECRET_RE.sub(lambda match: match.group(1) + (match.group(2) or " ") + "[hidden]", text)
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


DETAIL_LINE_LIMIT = 250  # Windows list items show at most about 260 characters.


def _detail_chunks(label, text, limit=DETAIL_LINE_LIMIT):
    """Split a long value into list lines: "Label: ...", then "Label, continued: ..."."""
    lines, prefix = [], f"{label}: "
    while text:
        room = max(40, limit - len(prefix))
        if len(text) <= room:
            part, text = text, ""
        else:
            cut = text.rfind(" ", 0, room)
            cut = cut if cut > room // 2 else room
            part, text = text[:cut].rstrip(), text[cut:].lstrip()
        lines.append(prefix + part)
        prefix = f"{label}, continued: "
    return lines


def _meeting_link_name(link):
    """Name the meeting service without revealing the link, its query or any passcode."""
    try:
        host = (urlsplit(link).hostname or "").casefold()
    except ValueError:
        host = ""
    for domain, name in _MEETING_SERVICES:
        if host == domain or host.endswith("." + domain):
            return f"{name} meeting"
    return "Online meeting"


def _event_link(event):
    """Return the stored meeting link of an agenda row (never displayed)."""
    item = event.get("_agenda_item")
    if item is None:
        link = event.get("meeting_link")
    elif item.source == "Outlook":
        from .outlook import meeting_join_url

        link = meeting_join_url(item.raw)
    else:
        link = item.raw.get("hangoutLink")
        if not link and item.source == "Google":
            conference = item.raw.get("conferenceData")
            points = conference.get("entryPoints") if isinstance(conference, dict) else None
            for point in points if isinstance(points, list) else ():
                if isinstance(point, dict) and point.get("entryPointType") == "video":
                    link = point.get("uri")
                    break
    return link if isinstance(link, str) else ""


def _saved_message(date_format, event_date, values):
    title = _redact(" ".join(values[0].split()), 120) or "(No title)"
    return f"Event saved: {title}, {date_format.format(event_date)} {values[2]}."


def _event_context_capabilities(event, *, data_dir, busy):
    """Use known list metadata; remote permissions and freshness are rechecked on action."""
    item = event.get("_agenda_item")
    link = _event_link(event)
    if item is None:
        return not busy, bool(validate_url(link))

    raw = item.raw
    writable = not busy and data_dir is not None and not raw.get("read_only")
    if item.source == "Google":
        writable = writable and not (
            raw.get("recurrence") or raw.get("recurringEventId") or raw.get("originalStartTime")
            or raw.get("status") == "cancelled" or raw.get("eventType", "default") != "default"
        )
    elif item.source == "Outlook":
        writable = writable and not (
            raw.get("isCancelled") is True or raw.get("isAllDay") is True
            or raw.get("isOrganizer") is False
            or ("type" in raw and raw["type"] != "singleInstance")
            or raw.get("recurrence")
        )
    elif item.source != "iCloud":
        writable, link = False, None
    return bool(writable), bool(validate_url(link))


class ICloudAgendaEditDialog(wx.Dialog):
    """Edit supported iCloud event details and schedule."""

    def __init__(self, parent, snapshot):
        super().__init__(parent, title="Edit iCloud event",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.snapshot = snapshot
        self.date_format = for_window(parent)
        self.changes = None
        self.schedule = None
        root = wx.BoxSizer(wx.VERTICAL)
        panel = wx.lib.scrolledpanel.ScrolledPanel(self)
        form = wx.BoxSizer(wx.VERTICAL)
        self.inputs = {}
        for key, label in (("title", "Event &title:"), ("location", "&Location:"),
                           ("description", "&Description:"), ("meeting_url", "Meeting lin&k:")):
            form.Add(wx.StaticText(panel, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
            style = wx.TE_MULTILINE if key == "description" else 0
            control = wx.TextCtrl(panel, value=snapshot.get(key, ""), style=style)
            self.inputs[key] = control
            form.Add(control, 0, wx.EXPAND | wx.ALL, 8)
        self.change_schedule = wx.CheckBox(panel, label="Change dates or re&currence")
        form.Add(self.change_schedule, 0, wx.ALL, 8)
        all_day = snapshot.get("all_day", False)
        end = snapshot["end"]
        if all_day:
            end = (date.fromisoformat(end) - timedelta(days=1)).isoformat()
        hint = self.date_format.label + ("" if all_day else " HH:MM")
        for key, label, value in (
            ("start", f"&Start ({hint}):", self.date_format.display_iso(snapshot["start"])),
            ("end", f"&End ({hint}{'; last day inclusive' if all_day else ''}):",
             self.date_format.display_iso(end)),
            ("zone", "Time &zone (IANA):", snapshot["zone"]),
            ("interval", "Repeat &interval:", snapshot["interval"]),
            ("count", "Number of &occurrences:", snapshot["count"]),
        ):
            form.Add(wx.StaticText(panel, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
            self.inputs[key] = wx.TextCtrl(panel, value=str(value))
            form.Add(self.inputs[key], 0, wx.EXPAND | wx.ALL, 8)
        form.Add(wx.StaticText(panel, label="&Repeat:"), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.repeat = wx.Choice(panel, choices=["None", "Daily", "Weekly"])
        self.repeat.SetStringSelection(snapshot["repeat"])
        form.Add(self.repeat, 0, wx.EXPAND | wx.ALL, 8)
        form.Add(wx.StaticText(panel, label="Recurring iCloud events are not shown in this agenda."),
                 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        panel.SetSizer(form)
        panel.SetupScrolling()
        root.Add(panel, 1, wx.EXPAND)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((650, 650)))
        self.SetMinSize(self.FromDIP((600, 450)))
        self.change_schedule.Bind(wx.EVT_CHECKBOX, self.on_change_schedule)
        self.Bind(wx.EVT_BUTTON, self.on_preview, id=wx.ID_OK)
        help_text = {control: f"Change the event {key.replace('_', ' ')}; review before saving."
                     for key, control in self.inputs.items()}
        help_text[self.change_schedule] = (
            "Select to change dates, time zone or recurrence. Clear to preserve the schedule.")
        help_text[self.repeat] = "Choose no repeat, daily or weekly."
        help_text.update(standard_buttons(
            self,
            ok="Preview the changes. Nothing is sent to iCloud until you confirm the "
               "preview that follows.",
            cancel="Close without changing the iCloud event.",
        ))
        bind_context_help(
            self, help_text,
            "Change iCloud event details or select Change dates or recurrence to edit the schedule.",
            title="iCloud event help",
        )
        self.on_change_schedule(None)
        self.inputs["title"].SetFocus()

    def on_change_schedule(self, _event):
        enabled = self.change_schedule.GetValue()
        for key in ("start", "end", "interval", "count"):
            self.inputs[key].Enable(enabled)
        self.inputs["zone"].Enable(enabled and not self.snapshot.get("all_day", False))
        self.repeat.Enable(enabled)

    def on_preview(self, _event):
        from . import icloud_calendar as cloud

        values = {key: self.inputs[key].GetValue()
                  for key in ("title", "location", "description", "meeting_url")}
        if not values["title"].strip():
            wx.MessageBox("Enter an event title.", "Cannot preview", wx.OK | wx.ICON_WARNING, self)
            return
        if values["title"] != self.snapshot.get("title", ""):
            values["title"] = values["title"].strip()
        if (values["meeting_url"] != self.snapshot.get("meeting_url", "")
                and values["meeting_url"] and not validate_url(values["meeting_url"])):
            wx.MessageBox("Enter a valid meeting link or leave it blank.", "Cannot preview",
                          wx.OK | wx.ICON_WARNING, self)
            return
        self.changes = {key: value for key, value in values.items()
                        if value != self.snapshot.get(key, "")}
        self.schedule = None
        if self.change_schedule.GetValue():
            try:
                all_day = self.snapshot.get("all_day", False)
                if all_day:
                    start = self.date_format.parse(self.inputs["start"].GetValue())
                    end = self.date_format.parse(self.inputs["end"].GetValue()) + timedelta(days=1)
                    start, end = start.isoformat(), end.isoformat()
                else:
                    start, end = (self.date_format.parse_datetime(self.inputs[key].GetValue()).isoformat(
                        " ", timespec="minutes") for key in ("start", "end"))
                schedule = {"start": start, "end": end,
                            "zone": "" if all_day else self.inputs["zone"].GetValue().strip(),
                            "repeat": self.repeat.GetStringSelection(),
                            "interval": self.inputs["interval"].GetValue().strip(),
                            "count": self.inputs["count"].GetValue().strip()}
                validator = cloud.all_day_dates if all_day else cloud.event_times
                args = (start, end) if all_day else (start, end, schedule["zone"])
                validator(*args, schedule["repeat"], schedule["interval"], schedule["count"])
                if any(str(schedule[key]) != str(self.snapshot[key]) for key in schedule):
                    self.schedule = schedule
            except (ValueError, OverflowError, cloud.ICloudError) as exc:
                wx.MessageBox(str(exc), "Cannot preview", wx.OK | wx.ICON_WARNING, self)
                return
        if not self.changes and not self.schedule:
            wx.MessageBox("Make a change before previewing.", "Cannot preview",
                          wx.OK | wx.ICON_INFORMATION, self)
            return
        self.EndModal(wx.ID_OK)


class RemoteEditDialog(wx.Dialog):
    """Edit a title and, when supported, explicit remote event boundaries."""

    def __init__(self, parent, source, title, snapshot):
        super().__init__(parent, title=f"Edit {source} event",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.source = source
        self.date_format = for_window(parent)
        self.snapshot = snapshot
        self.original_title = title
        self.changes = None
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Event &title:"), 0, wx.ALL, 8)
        self.title_input = wx.TextCtrl(self, value=title)
        self.title_input.SetMaxLength(255 if source == "Outlook" else 1000)
        root.Add(self.title_input, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.change_time = wx.CheckBox(self, label="Change start and end")
        root.Add(self.change_time, 0, wx.ALL, 8)
        if source == "Google":
            begin, finish = snapshot["start"], snapshot["end"]
            start = begin.get("date", begin.get("dateTime", ""))
            end = finish.get("date", finish.get("dateTime", ""))
            def zone_label(value):
                return " ".join(value.split())[:128] if isinstance(value, str) and value else "fixed offset"

            start_zone = zone_label(begin.get("timeZone"))
            end_zone = zone_label(finish.get("timeZone"))
            notice = (f"For timed events use {self.date_format.label}THH:MM:SS with an explicit UTC offset. "
                      "Offsets must match the event's "
                      f"original time zone. Start zone: {start_zone}; end zone: {end_zone}. "
                      f"All-day dates use {self.date_format.label}; the end date is exclusive.")
            can_change_time = True
        else:
            original_times = (snapshot.start, snapshot.end)
            precise = all(len(value.partition(".")[2].rstrip("0")) <= 6
                          for value in original_times)
            start, end = (datetime.fromisoformat(value).isoformat() + "Z"
                          for value in original_times)
            can_change_time = (snapshot.original_start_timezone == "UTC"
                               and snapshot.original_end_timezone == "UTC" and precise)
            notice = (f"Enter UTC times as {self.date_format.label}THH:MM:SSZ. "
                      "Only events originally scheduled in UTC can be rescheduled here."
                      if can_change_time else
                      "This event's original time zone or precision cannot be preserved here. "
                      "Its title can be edited, but reschedule it in Outlook.")
        note = wx.StaticText(self, label=notice)
        note.Wrap(self.FromDIP(600))
        root.Add(note, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        root.Add(wx.StaticText(self, label="&Start:"), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.start_input = wx.TextCtrl(self, value=self.date_format.display_iso(start))
        self.start_input.SetMaxLength(64)
        root.Add(self.start_input, 0, wx.EXPAND | wx.ALL, 8)
        root.Add(wx.StaticText(self, label="&End:"), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.end_input = wx.TextCtrl(self, value=self.date_format.display_iso(end))
        self.end_input.SetMaxLength(64)
        root.Add(self.end_input, 0, wx.EXPAND | wx.ALL, 8)
        self.change_time.Enable(can_change_time)
        self.start_input.Enable(False)
        self.end_input.Enable(False)
        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        self.preview_button = self.FindWindow(wx.ID_OK)
        self.cancel_button = self.FindWindow(wx.ID_CANCEL)
        self.preview_button.SetLabel("&Preview")
        root.Add(buttons, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((650, 400)))
        self.Bind(wx.EVT_CHECKBOX, self.on_change_time, self.change_time)
        self.Bind(wx.EVT_BUTTON, self.on_preview, id=wx.ID_OK)
        bind_context_help(self, {
            self.title_input: "Edit the event title. No changes are sent until preview and confirmation.",
            self.change_time: "Select to change both event boundaries; leave clear to preserve them.",
            self.start_input: notice,
            self.end_input: notice,
            self.preview_button: "Validate the changes and show a separate confirmation.",
            self.cancel_button: "Cancel without changing the remote event.",
        }, "Edit the event and preview before any remote change.", title="Remote event help")
        self.title_input.SetFocus()

    def on_change_time(self, _event):
        enabled = self.change_time.GetValue()
        self.start_input.Enable(enabled)
        self.end_input.Enable(enabled)

    def on_preview(self, _event):
        title = self.title_input.GetValue().strip()
        if not title:
            wx.MessageBox("Enter an event title.", "Cannot preview",
                          wx.OK | wx.ICON_WARNING, self)
            return
        changes = {}
        if title != self.original_title:
            changes["title"] = title
        if self.change_time.GetValue():
            try:
                if self.source == "Google":
                    changes.update(_google_time_changes(
                        self.snapshot, self.date_format.input_iso(self.start_input.GetValue()),
                        self.date_format.input_iso(self.end_input.GetValue())
                    ))
                else:
                    values = tuple(self.date_format.input_iso(control.GetValue())
                                   for control in (self.start_input, self.end_input))
                    if any(not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", value)
                           for value in values):
                        raise ValueError(f"Use UTC times in {self.date_format.label}THH:MM:SSZ format.")
                    start, end = (datetime.fromisoformat(value.replace("Z", "+00:00"))
                                  for value in values)
                    if end <= start:
                        raise ValueError("End must be after start.")
                    changes.update(start=start, end=end)
            except (ValueError, KeyError, TypeError) as exc:
                wx.MessageBox(str(exc), "Cannot preview", wx.OK | wx.ICON_WARNING, self)
                return
        if not changes:
            wx.MessageBox("Make a change before previewing.", "Cannot preview",
                          wx.OK | wx.ICON_INFORMATION, self)
            return
        self.changes = changes
        self.EndModal(wx.ID_OK)


class EventDetailsDialog(wx.Dialog):
    def __init__(self, parent, text):
        super().__init__(parent, title="Event details", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Event &details (read only):"), 0, wx.ALL, 10)
        self.details = wx.TextCtrl(self, value=text, style=wx.TE_MULTILINE | wx.TE_READONLY)
        root.Add(self.details, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        root.Add(self.CreateStdDialogButtonSizer(wx.CLOSE), 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((600, 400)))
        bind_context_help(self, {
            self.details: "Read and copy the selected event details. Meeting links may contain "
                          "private passcodes; viewing details does not open a link.",
            **standard_buttons(self, close="Return to the calendar. Escape does the same."),
        }, "Read-only details of the selected event. Close to return to the calendar.",
            title="Event details help")
        self.details.SetFocus()


class AccessibleStatus(wx.TextCtrl):
    """Keyboard-readable status with the label API used by calendar handlers."""

    def __init__(self, parent):
        super().__init__(parent, style=wx.TE_READONLY | wx.TE_MULTILINE,
                         size=parent.FromDIP((-1, 50)))

    def SetLabel(self, label):
        if self.GetValue() != label:
            self.ChangeValue(label)
            wx.Accessible.NotifyEvent(wx.ACC_EVENT_OBJECT_VALUECHANGE, self,
                                      wx.OBJID_CLIENT, wx.ACC_SELF)

    def GetLabel(self):
        return self.GetValue()


class AgendaList(wx.ListCtrl):
    """Native report view with a single selected event."""

    def __init__(self, parent):
        super().__init__(parent, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN)

    def GetSelection(self):
        return self.GetFirstSelected()

    def SetSelection(self, index):
        selected = self.GetFirstSelected()
        if selected != wx.NOT_FOUND:
            self.Select(selected, False)
        if 0 <= index < self.GetItemCount():
            self.Select(index)
            self.Focus(index)

    def GetCount(self):
        return self.GetItemCount()

    def GetString(self, index):
        """Return the visible row as text for existing calendar callers."""
        values = [self.GetItemText(index, column) for column in range(self.GetColumnCount())]
        return values[0] + ": " + "  ".join(values[1:]) if values else ""


class CalendarColumnsDialog(wx.Dialog):
    """Configure visible columns and ordering using native keyboard controls."""

    def __init__(self, parent, preferences):
        super().__init__(parent, title="Calendar columns",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.keys = preferences["order"].copy()
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="&Columns (Space checks or unchecks):"),
                 0, wx.ALL, 10)
        self.columns = wx.CheckListBox(self, choices=[COLUMNS[key] for key in self.keys])
        for index, key in enumerate(self.keys):
            self.columns.Check(index, key in preferences["visible"])
        root.Add(self.columns, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.up = wx.Button(self, label="Move &up")
        self.down = wx.Button(self, label="Move &down")
        row.Add(self.up, 0, wx.RIGHT, 8)
        row.Add(self.down)
        root.Add(row, 0, wx.ALL, 10)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((400, 300)))
        self.up.Bind(wx.EVT_BUTTON, lambda _event: self._move(-1))
        self.down.Bind(wx.EVT_BUTTON, lambda _event: self._move(1))
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        bind_context_help(self, {
            self.columns: "Use arrows to select a column and Space to show or hide it.",
            self.up: "Move the selected column earlier in the table.",
            self.down: "Move the selected column later in the table.",
            **standard_buttons(
                self,
                ok="Apply these columns and their order to the agenda table. At least one "
                   "column must stay checked.",
                cancel="Close without changing the agenda's columns.",
            ),
        }, "Choose at least one visible column and its order.", title="Calendar columns help")
        self.columns.SetSelection(0)
        self.columns.SetFocus()

    def _move(self, direction):
        index = self.columns.GetSelection()
        other = index + direction
        if index == wx.NOT_FOUND or not 0 <= other < len(self.keys):
            return
        checks = [self.columns.IsChecked(i) for i in range(len(self.keys))]
        self.keys[index], self.keys[other] = self.keys[other], self.keys[index]
        checks[index], checks[other] = checks[other], checks[index]
        self.columns.Set([COLUMNS[key] for key in self.keys])
        for i, checked in enumerate(checks):
            self.columns.Check(i, checked)
        self.columns.SetSelection(other)
        self.columns.SetFocus()

    def selected_columns(self):
        return [key for index, key in enumerate(self.keys) if self.columns.IsChecked(index)]

    def on_ok(self, _event):
        if not self.selected_columns():
            wx.MessageBox("Show at least one calendar column.", "Calendar columns",
                          wx.OK | wx.ICON_WARNING, self)
            self.columns.SetFocus()
            return
        self.EndModal(wx.ID_OK)


class _CalendarContent:
    def _init_calendar(self, parent, store, data_dir, meeting_database, initial_source, *,
                       dialog, initial_date=None):
        self._is_dialog = dialog
        self.store = store
        self.date_format = for_window(parent)
        self.view_date = initial_date or date.today()
        self.events = []
        self.view_mode = "Day"
        self.jump_unit = "Current view"
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self._google_parent = parent
        self._google_beta_gated = _google_beta_enabled(parent, self.data_dir)
        self._google_enabled = features.SHOW_GOOGLE_INTEGRATIONS and (
            features.SHOW_REMOTE_CALENDARS or self._google_beta_gated
        )
        self._google_disabled = False
        self.view_preferences, self.preferences_message = read_preferences(self.data_dir)
        self.meeting_database = Path(meeting_database) if meeting_database is not None else None
        self._closed = False
        self._generation = 0
        self._remote_busy = False
        self._icloud_session = None
        self._remote_items = {"Google": [], "Outlook": [], "iCloud": []}
        self._source_states = {"Google": "not connected", "Outlook": "not connected",
                               "iCloud": "not loaded"}
        self._icloud_calendars = []
        self._icloud_calendar_filter = None
        self._pending_selection = None
        self._executors = {name: ThreadPoolExecutor(max_workers=1, thread_name_prefix=name.lower())
                           for name in self._remote_items}
        self._futures = {}
        self._local_events = []
        self._rendering = False
        # Read-only details list state.
        self._details_event = None
        self._details_key = None
        self._details_from_agenda = False
        self._details_extra = []
        self._details_targets = []
        self._details_generation = 0
        self._details_loading_key = None
        self._icloud_details = {}

        root = wx.BoxSizer(wx.VERTICAL)
        # Access keys avoid the main menu titles (F, E, V, M, C, T, H) and each other.
        date_row = wx.BoxSizer(wx.HORIZONTAL)
        date_row.Add(wx.StaticText(self, label=f"A&genda date ({self.date_format.label}):"), 0,
                     wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.agenda_date = wx.TextCtrl(self, value=self.date_format.format(self.view_date),
                                       style=wx.TE_PROCESS_ENTER)
        date_row.Add(self.agenda_date, 1, wx.RIGHT, 8)
        self.previous_button = wx.Button(self, label="&Previous")
        self.next_button = wx.Button(self, label="Ne&xt")
        self.today_button = wx.Button(self, label="Toda&y")
        for button in (self.previous_button, self.next_button, self.today_button):
            date_row.Add(button, 0, wx.RIGHT, 6)
        root.Add(date_row, 0, wx.EXPAND | wx.ALL, 10)

        choice_row = wx.BoxSizer(wx.HORIZONTAL)
        choice_row.Add(wx.StaticText(self, label="Calendar vie&w:"), 0,
                       wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.view_choice = wx.Choice(self, choices=["Day", "Week", "Month", "Agenda"])
        self.view_choice.SetSelection(0)
        choice_row.Add(self.view_choice, 0, wx.RIGHT, 16)
        choice_row.Add(wx.StaticText(self, label="Calendar sou&rce:"), 0,
                       wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        sources = ["Local", "iCloud", "Combined"]
        if self._google_enabled:
            sources += ["All", "Google"]
        if features.SHOW_REMOTE_CALENDARS:
            sources.append("Outlook")
        self.source_choice = wx.Choice(self, choices=sources)
        self.source_choice.SetStringSelection(initial_source)
        choice_row.Add(self.source_choice, 0, wx.RIGHT, 16)
        self.icloud_calendar_label = wx.StaticText(self, label="iClo&ud calendar:")
        choice_row.Add(self.icloud_calendar_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.icloud_calendar_choice = wx.Choice(self, choices=["All iCloud calendars"])
        self.icloud_calendar_choice.SetSelection(0)
        choice_row.Add(self.icloud_calendar_choice, 1)
        root.Add(choice_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        # Shown only while a selected source has a problem.
        self.source_status_label = wx.StaticText(self, label="Calendar source problem (read only):")
        root.Add(self.source_status_label, 0, wx.LEFT | wx.RIGHT, 10)
        self.source_status = AccessibleStatus(self)
        root.Add(self.source_status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        # Shown only when view settings could not be read or saved.
        self.preferences_notice = wx.StaticText(self, label=self.preferences_message)
        root.Add(self.preferences_notice, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        root.Add(wx.StaticText(self, label="Event&s:"), 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.agenda = AgendaList(self)
        root.Add(self.agenda, 2, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        self.details_label = wx.StaticText(self, label="&Details:")
        root.Add(self.details_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.details = wx.ListCtrl(self, size=self.FromDIP((-1, 150)),
                                   style=wx.LC_REPORT | wx.LC_NO_HEADER | wx.LC_SINGLE_SEL
                                   | wx.BORDER_SUNKEN)
        self.details.InsertColumn(0, "Detail", width=self.FromDIP(700))
        root.Add(self.details, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)

        actions = wx.BoxSizer(wx.HORIZONTAL)
        self.new_button = wx.Button(self, label="&New event...")
        self.details_button = wx.Button(self, label="&Open details")
        self.edit_button = wx.Button(self, label="Ed&it event...")
        self.delete_button = wx.Button(self, label="De&lete event")
        self.actions_button = wx.Button(self, label="Event &actions")
        for button in (self.new_button, self.details_button, self.edit_button,
                       self.delete_button, self.actions_button):
            actions.Add(button, 0, wx.RIGHT, 6)
        root.Add(actions, 0, wx.ALL, 10)

        root.Add(wx.StaticText(self, label="Calendar status (read only):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.status = AccessibleStatus(self)
        root.Add(self.status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        if dialog:
            close_row = wx.BoxSizer(wx.HORIZONTAL)
            close_row.AddStretchSpacer()
            # Escape activates the ID_CANCEL button; no access key needed.
            self.close_button = wx.Button(self, wx.ID_CANCEL, label="Close")
            close_row.Add(self.close_button)
            root.Add(close_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        for control in (self.icloud_calendar_label, self.icloud_calendar_choice,
                        self.source_status_label, self.source_status,
                        self.details_label, self.details):
            control.Hide()
        self.preferences_notice.Show(self._preferences_failed())
        if dialog:
            self.SetSizerAndFit(root)
            self.SetMinSize(self.FromDIP((700, 520)))
        else:
            self.SetSizer(root)

        bind = self.Bind
        bind(wx.EVT_BUTTON, self.on_previous, self.previous_button)
        bind(wx.EVT_BUTTON, self.on_next, self.next_button)
        bind(wx.EVT_BUTTON, self.on_today, self.today_button)
        bind(wx.EVT_BUTTON, self.on_new, self.new_button)
        bind(wx.EVT_BUTTON, self.on_details, self.details_button)
        bind(wx.EVT_BUTTON, self.on_edit, self.edit_button)
        bind(wx.EVT_BUTTON, self.on_delete, self.delete_button)
        bind(wx.EVT_BUTTON, lambda _event: self.on_actions_menu(None, self.actions_button),
             self.actions_button)
        self.agenda_date.Bind(wx.EVT_TEXT_ENTER, self.on_go_to_date)
        # Check whether Google was turned off every 2 s instead of on every idle event.
        self._google_timer = None
        if self._google_enabled:
            self._google_timer = wx.Timer(self)
            bind(wx.EVT_TIMER, self._on_google_idle, self._google_timer)
            self._google_timer.Start(2000)
        self._window_id = self.GetId()
        bind(wx.EVT_WINDOW_DESTROY, self.on_destroy)
        # Arrowing the agenda only selects; Enter (item activated) shows details.
        bind(wx.EVT_LIST_ITEM_SELECTED, self.on_agenda_selection, self.agenda)
        bind(wx.EVT_LIST_ITEM_DESELECTED, self.on_agenda_selection, self.agenda)
        bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_details, self.agenda)
        bind(wx.EVT_LIST_COL_CLICK, self.on_column_click, self.agenda)
        bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_detail_activated, self.details)
        for control in (self.agenda, self.details):
            control.Bind(wx.EVT_CONTEXT_MENU,
                         lambda event, control=control: self.on_actions_menu(event, control))
            control.Bind(wx.EVT_KEY_DOWN, self.on_list_key)
        self.details.Bind(wx.EVT_SET_FOCUS, self._on_details_focus)
        # Esc on the details list hides them; EVT_CHAR_HOOK runs before the dialog's
        # own Escape handling (which would close a Calendar dialog).
        self.details.Bind(wx.EVT_CHAR_HOOK, self._on_details_char_hook)
        self.agenda.Bind(wx.EVT_SET_FOCUS, self._on_agenda_focus)
        self._edit_detail_row = None
        # Arrowing these choices only previews; Enter, focus-out or a mouse pick applies.
        self._commit_choices = [
            bind_commit_choice(choice, lambda handler=handler: handler(None),
                               on_pending=self._choice_hint)
            for choice, handler in (
                (self.view_choice, self.on_view_choice),
                (self.source_choice, self.on_source_choice),
                (self.icloud_calendar_choice, self.on_icloud_calendar_choice),
            )
        ]
        if dialog:
            bind(wx.EVT_BUTTON, self.on_close_button, self.close_button)
            bind(wx.EVT_CLOSE, self.on_close)
            self.agenda_date.SetFocus()
        # Keyboard shortcuts; F5 (refresh) and F6 (read status) belong to the main window.
        self._shortcuts = {}
        accelerators = []
        for name, flags, key, handler in (
            ("go_to_date", wx.ACCEL_CTRL, ord("G"), self.on_focus_date),
            ("previous", wx.ACCEL_ALT, wx.WXK_LEFT, self.on_previous),
            ("next", wx.ACCEL_ALT, wx.WXK_RIGHT, self.on_next),
            ("previous_event", wx.ACCEL_ALT | wx.ACCEL_SHIFT, wx.WXK_LEFT, self.on_previous_event),
            ("next_event", wx.ACCEL_ALT | wx.ACCEL_SHIFT, wx.WXK_RIGHT, self.on_next_event),
            ("find", wx.ACCEL_CTRL, ord("F"), self.on_search_events),
        ):
            command_id = wx.NewIdRef()
            self._shortcuts[name] = (flags, key, command_id)
            bind(wx.EVT_MENU, handler, id=command_id)
            accelerators.append((flags, key, command_id))
        self.SetAcceleratorTable(wx.AcceleratorTable(accelerators))
        self.refresh_agenda()
        disclosure = (
            "Dates and times use this computer's current local time zone. "
            + (("Google and Outlook refresh" if features.SHOW_REMOTE_CALENDARS else "Google refreshes")
               + " when selected. Agenda loads events for 90 days from the selected date. "
               if self._google_enabled else "")
            + "In-app reminders require the app to be running and the device awake; "
            "delivery is not guaranteed. New events are saved to the local calendar. "
            "Calendar backups include complete private meeting links and passcodes and are "
            "not encrypted. "
        )
        bind_context_help(
            self,
            {
                self.agenda_date: "Press Ctrl+G to focus this field. Type the date to show in "
                                  f"{self.date_format.label} format and press Enter.",
                self.previous_button: "Show the previous period. Alt+Left also goes back. Choose "
                                      "Jump by in Event actions to move by a day, week, month, "
                                      "year or event.",
                self.next_button: "Show the next period. Alt+Right also goes forward. "
                                  "Alt+Shift+Left or Right moves to the previous or next event.",
                self.today_button: "Show today's agenda.",
                self.view_choice: "Choose a day, week, month or future agenda list. Arrow keys "
                                  "preview; Enter or Tab applies.",
                self.source_choice: "Choose a calendar source. Combined includes local and iCloud "
                                    "events. Changing the filter does not change or delete events.",
                self.icloud_calendar_choice: "Choose all iCloud calendars or one calendar. The "
                                             "agenda updates without downloading again.",
                self.source_status: "Read which calendar source has a problem and how to fix it. "
                                    "Press F5 to refresh calendars.",
                self.agenda: "Browse the event table; arrow keys only select. Enter shows details, "
                             "F2 edits, Delete deletes, and Shift+F10 or the Applications key "
                             "opens Event actions.",
                self.details: "Details of the open event, one per line. Arrow keys read them. Enter "
                              "edits that field; on the meeting link line Enter offers Join meeting "
                              "or Copy link. Ctrl+C copies a line. Links and passcodes are never "
                              "shown.",
                self.new_button: "Create a local event in a dialog. Ctrl+N creates a new meeting, "
                                 "not an event.",
                self.details_button: "Show the selected event's details without editing it or "
                                     "opening its meeting link. Enter on an event does the same.",
                self.edit_button: "Edit the selected event in a dialog. Remote events are changed "
                                  "only after authorization and confirmation. F2 also edits.",
                self.delete_button: "Delete the selected event only after confirmation. Remote "
                                    "deletions can send cancellation messages to guests.",
                self.actions_button: "Open all event, navigation, view, account and backup actions.",
                self.status: "Read calendar actions, errors and navigation status. F6 reads it too.",
                **({self.close_button: "Close the calendar and return to the main window. "
                                       "While a remote calendar change is still running, it "
                                       "stays open and says so. Escape does the same."}
                   if dialog else {}),
            },
            "The calendar can show local and configured iCloud events. " + disclosure
            + ("Choose Close or press Escape to return. " if dialog else
               "Use your application's navigation to leave this view. ")
            + "F1 does not save, discard, navigate, or reveal event contents.",
            title="Calendar Help",
        )

    def _preferences_failed(self):
        return self.preferences_message.startswith("Could not")

    def _read_agenda_date(self):
        text = self.agenda_date.GetValue()
        try:
            return self.date_format.parse(text)
        except ValueError as exc:
            self.status.SetLabel(str(exc))
            return None

    def _google_is_available(self):
        if not self._google_enabled or self._google_disabled:
            return False
        if self._google_beta_gated and not _google_beta_enabled(
                self._google_parent, self.data_dir):
            self._google_disabled = True
            return False
        return True

    def _require_google(self):
        if self._google_is_available():
            return True
        message = "Google calendar is disabled. Enable Google integrations and restart to use it."
        self._source_states["Google"] = message
        self._remote_items["Google"] = []
        future = self._futures.get("Google")
        if future is not None:
            future.cancel()
        self.status.SetLabel(message)
        self._show_source_status()
        return False

    def _on_google_idle(self, event):
        if self._closed:
            self._stop_google_timer()
            return
        if (not self._closed and self._google_enabled and not self._google_disabled
                and not self._google_is_available()):
            self._require_google()
            self._render_agenda()
        event.Skip()

    def refresh_agenda(self, local_events=None, *, allow_prompt=False):
        self._local_events = (self._events_for_view(self.view_date)
                              if local_events is None else local_events)
        self._remote_items = {"Google": [], "Outlook": [], "iCloud": []}
        self._generation += 1
        generation = self._generation
        self._render_agenda()
        self.agenda_date.SetValue(self.date_format.format(self.view_date))
        chosen = self.source_choice.GetStringSelection()
        sources = []
        if chosen in ("iCloud", "Combined", "All"):
            sources.append("iCloud")
        google_disabled = self._google_enabled and not self._google_is_available()
        if google_disabled:
            self._require_google()
        if self._google_enabled and not google_disabled and chosen in ("Google", "All"):
            sources.append("Google")
        if features.SHOW_REMOTE_CALENDARS and chosen in ("Outlook", "All"):
            sources.append("Outlook")
        for source in self._source_states:
            if source not in sources and not (source == "Google" and google_disabled):
                self._source_states[source] = "not loaded"
        for source in sources:
            if self.data_dir is None:
                self._source_states[source] = "configure and save an account first"
            else:
                previous = self._futures.get(source)
                if previous is not None:
                    previous.cancel()
                self._source_states[source] = "loading"
                try:
                    start, end = self._remote_range()
                except (ValueError, OverflowError):
                    self._source_states[source] = "date range unsupported"
                    continue
                args = (source, self.data_dir, start, end)
                if source == "iCloud" and self._icloud_session:
                    args += (self._icloud_session,)
                future = self._executors[source].submit(self._load_remote, *args)
                self._futures[source] = future
                future.add_done_callback(
                    lambda result, source=source, generation=generation, allow_prompt=allow_prompt:
                    wx.CallAfter(self._remote_loaded, source, generation, result, allow_prompt)
                )
        self._show_source_status()

    def _remote_range(self):
        current = self.view_date
        if self.view_mode == "Day":
            start, end = current, current + timedelta(days=1)
        elif self.view_mode == "Week":
            start = current - timedelta(days=current.weekday())
            end = start + timedelta(days=7)
        elif self.view_mode == "Month":
            start = current.replace(day=1)
            end = start + timedelta(days=calendar.monthrange(start.year, start.month)[1])
        else:
            start, end = current, current + timedelta(days=90)
        return (datetime.combine(start, time.min).astimezone(),
                datetime.combine(end, time.min).astimezone())

    @staticmethod
    def _load_remote(source, data_dir, start, end, session=None):
        if source == "iCloud":
            from .icloud_agenda import browse

            return browse(data_dir, session)
        if source == "Google":
            from .google_agenda import GoogleAgenda

            path = data_dir / "google-agenda-account.dat"
            if not path.exists():
                return [], "not connected"
            client = GoogleAgenda.restore(path)
            events = client.list_events(start.isoformat(), end.isoformat())
            return [google_item(event) for event in events], "connected"
        from .outlook import OutlookClient

        client = OutlookClient(data_dir)
        if client.restore() is None:
            return [], "not connected"
        return [outlook_item(event) for event in client.list_events(start, end)], "connected"

    def _remote_loaded(self, source, generation, future, allow_prompt=False):
        if self._closed or generation != self._generation or future.cancelled():
            return
        if source == "Google" and not self._google_is_available():
            self._require_google()
            self._render_agenda()
            return
        try:
            result = future.result()
            if source == "iCloud":
                items, state, calendars = result
                removed = self._set_icloud_calendars(calendars)
                if removed:
                    state += "; previously selected calendar is unavailable; showing all"
                self._remote_items[source], self._source_states[source] = items, state
            else:
                self._remote_items[source], self._source_states[source] = result
        except Exception as exc:
            # Provider failures may contain private event data; never show or log them.
            self._remote_items[source] = []
            if source == "iCloud":
                from .icloud_calendar import ICloudError
                from .icloud_agenda import ICloudPasswordRequired

                if isinstance(exc, ICloudPasswordRequired):
                    self._source_states[source] = "sign-in required; choose Refresh calendars to sign in"
                    self._show_source_status()
                    if not allow_prompt:
                        self._render_agenda()
                        return
                    if self._prompt_icloud_password(exc.email):
                        self.refresh_agenda(allow_prompt=True)
                    else:
                        self._source_states[source] = "sign-in cancelled; refresh to try again"
                        self._show_source_status()
                        self._report_sources()
                    return
                self._icloud_session = None
                self._source_states[source] = (str(exc) if isinstance(exc, ICloudError)
                                               else "unavailable; check account and connection")
            elif source == "Google":
                from .google_agenda import GoogleAgendaError
                from .google_auth import GoogleAuthError

                log_event("google_list", status="failed", reason="unexpected")
                if isinstance(exc, (GoogleAgendaError, GoogleAuthError)):
                    self._source_states[source] = (
                        "shared Google account or calendar permission unavailable or changed; "
                        "check account and agenda connection settings")
                else:
                    self._source_states[source] = "unavailable; check connection or event time zones"
            else:
                log_event("outlook_list", status="failed", reason="unexpected")
                self._source_states[source] = "unavailable; check connection or event time zones"
        self._render_agenda()
        self._show_source_status()
        if allow_prompt and not any(self._source_states[name] == "loading"
                                    for name in self._relevant_sources()):
            self._report_sources()

    def _report_sources(self):
        """After an explicit refresh, speak the source summary without moving focus."""
        self._set_status(self.source_status.GetValue() + ".", speak=True)

    def _prompt_icloud_password(self, email, owner=None):
        account_label = " ".join(email.split())[:254]
        message = (f"Enter the app-specific password for {account_label}.\n\n"
                   "Use an Apple app-specific password, not your main Apple Account password. "
                   "It is kept only in memory until this calendar closes and is not saved. "
                   "Cancel to leave iCloud disconnected.")
        with wx.PasswordEntryDialog(owner or self, message, "iCloud session sign-in") as dialog:
            bind_context_help(
                dialog,
                {
                    first_child(dialog, wx.TextCtrl): (
                        "Type or paste the app-specific password. Characters are hidden, and "
                        "the password is kept in memory only until the calendar closes."
                    ),
                    **standard_buttons(
                        dialog,
                        ok="Sign in to iCloud for this calendar session and load its events.",
                        cancel="Leave iCloud disconnected. Local events still show; refresh "
                               "calendars to be asked again.",
                    ),
                },
                "Sign in to iCloud for this calendar session only. Use an Apple "
                "app-specific password, not your main Apple Account password; it is never "
                "saved.",
                title="iCloud Sign-in Help",
            )
            if dialog.ShowModal() != wx.ID_OK:
                return False
            password = dialog.GetValue()
            dialog.SetValue("")
        if not password:
            self.status.SetLabel("No password entered. Refresh calendars to sign in.")
            return False
        self._icloud_session = (email, password)
        return True

    def _render_agenda(self):
        old_index = self.agenda.GetSelection()
        old_key = None
        if 0 <= old_index < len(self.events):
            old_key = self._event_key(self.events[old_index])
        items = [local_item(event) for event in self._local_events]
        for source, values in self._remote_items.items():
            if source == "iCloud":
                values = [item for item in self._filtered_icloud_items() if self._in_view(item)]
            items.extend(values)
        selected = sort_agenda(
            filter_items(items, self.source_choice.GetStringSelection()),
            self.view_preferences["sort"], self.view_preferences["descending"],
        )
        self.events = [
            item.raw if item.source == "Local" else {"id": item.event_id, "_agenda_item": item}
            for item in selected
        ]
        self._rendering = True
        self.agenda.Freeze()
        try:
            self.agenda.ClearAll()
            direction = "descending" if self.view_preferences["descending"] else "ascending"
            for index, column in enumerate(self.view_preferences["visible"]):
                title = COLUMNS[column]
                if column == self.view_preferences["sort"]:
                    title += f" ({direction})"
                widths = {"source": 110, "start": 200, "end": 200, "title": 240, "recurrence": 180}
                self.agenda.InsertColumn(index, title, width=self.FromDIP(widths[column]))
            for row, item in enumerate(selected):
                for column, key in enumerate(self.view_preferences["visible"]):
                    text = self._column_text(item, key)
                    if column == 0:
                        self.agenda.InsertItem(row, text)
                    else:
                        self.agenda.SetItem(row, column, text)
            target_key = self._pending_selection or old_key
            for index, item in enumerate(selected):
                if (item.source, item.event_id) == target_key:
                    self.agenda.SetSelection(index)
                    self._pending_selection = None
                    break
        finally:
            self.agenda.Thaw()
            self._rendering = False
        self._sync_details()

    def _set_icloud_calendars(self, calendars):
        self._icloud_calendars = sorted(calendars, key=lambda item: (item[1].casefold(), item[0]))
        counts = {}
        for _, name in self._icloud_calendars:
            counts[name] = counts.get(name, 0) + 1
        seen = {}
        labels = ["All iCloud calendars"]
        for _, name in self._icloud_calendars:
            seen[name] = seen.get(name, 0) + 1
            labels.append(f"{name} ({seen[name]})" if counts[name] > 1 else name)
        self.icloud_calendar_choice.Set(labels)
        selected = next((index + 1 for index, (url, _) in enumerate(self._icloud_calendars)
                         if url == self._icloud_calendar_filter), 0)
        removed = self._icloud_calendar_filter is not None and selected == 0
        if removed:
            self._icloud_calendar_filter = None
        self.icloud_calendar_choice.SetSelection(selected)
        self._choices_applied(self.icloud_calendar_choice)
        return removed

    def on_icloud_calendar_choice(self, _event):
        index = self.icloud_calendar_choice.GetSelection()
        self._icloud_calendar_filter = self._icloud_calendars[index - 1][0] if index > 0 else None
        self._pending_selection = None
        self._render_agenda()
        self._choices_applied()
        self.status.SetLabel(f"Showing {self.icloud_calendar_choice.GetStringSelection()}.")

    def _filtered_icloud_items(self):
        return [item for item in self._remote_items["iCloud"]
                if self._icloud_calendar_filter is None
                or item.raw["calendar_url"] == self._icloud_calendar_filter]

    def _column_text(self, item, column):
        if column == "source":
            return item.source
        if column == "title":
            return item.title
        if column == "recurrence":
            return recurrence_text(item)
        value = getattr(item, column)
        text = self._moment(value)
        if not isinstance(value, datetime):
            text += " (all day" + (", exclusive end)" if column == "end" else ")")
        return text

    def _save_view_preferences(self):
        saved = write_preferences(self.data_dir, self.view_preferences)
        self.preferences_message = ("Calendar view settings saved in app data." if saved else
                                    "Could not save calendar view settings; changes are session-only.")
        self.preferences_notice.SetLabel(self.preferences_message)
        self.preferences_notice.Show(self._preferences_failed())
        self._relayout()

    def _sort_by(self, column, descending):
        if column not in self.view_preferences["visible"]:
            return
        self.view_preferences["sort"] = column
        self.view_preferences["descending"] = descending
        self._render_agenda()
        self._save_view_preferences()
        self._set_status(f"Sorted by {COLUMNS[column]}, "
                         f"{'descending' if descending else 'ascending'}.", speak=True)

    def on_column_click(self, event):
        index = event.GetColumn()
        if 0 <= index < len(self.view_preferences["visible"]):
            column = self.view_preferences["visible"][index]
            descending = (not self.view_preferences["descending"]
                          if column == self.view_preferences["sort"] else False)
            self._sort_by(column, descending)

    def on_columns(self, _event):
        with CalendarColumnsDialog(self, self.view_preferences) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            order, visible = dialog.keys.copy(), dialog.selected_columns()
        if not visible:
            return
        self.view_preferences["order"] = order
        self.view_preferences["visible"] = visible
        if self.view_preferences["sort"] not in visible:
            self.view_preferences["sort"] = visible[0]
            self.view_preferences["descending"] = False
        self._render_agenda()
        self._save_view_preferences()
        self.status.SetLabel("Calendar columns updated.")

    # ----------------------------------------------------------- layout helpers
    def _relayout(self):
        self.Layout()
        if isinstance(self, wx.lib.scrolledpanel.ScrolledPanel):
            self.FitInside()

    def _show_controls(self, controls, show):
        """Show or hide controls; focus inside a hidden control moves to the agenda."""
        changed = False
        focus = wx.Window.FindFocus()
        for control in controls:
            if control.IsShown() == show:
                continue
            if not show and focus is control:
                self.agenda.SetFocus()
            control.Show(show)
            changed = True
        if changed:
            self._relayout()

    def _set_status(self, text, *, speak=False, delay_ms=0):
        self.status.SetLabel(text)
        if speak:
            announce(text, self.status, delay_ms=delay_ms)

    def _restore_focus(self, window):
        try:
            if window is not None and window.IsShownOnScreen() and window.IsEnabled():
                window.SetFocus()
        except RuntimeError:
            pass

    @staticmethod
    def _event_key(event):
        item = event.get("_agenda_item")
        return (item.source if item else "Local", event["id"])

    def _selected_event(self):
        index = self.agenda.GetSelection()
        return self.events[index] if 0 <= index < len(self.events) else None

    def on_agenda_selection(self, _event):
        """Arrowing only selects. Details of another event are stale, so hide them."""
        if self._rendering or self._details_key is None:
            return
        selected = self._selected_event()
        if selected is None or self._event_key(selected) != self._details_key:
            self._hide_details()

    def _relevant_sources(self):
        chosen = self.source_choice.GetStringSelection()
        names = []
        if self._google_enabled and chosen in ("Google", "All"):
            names.append("Google")
        if features.SHOW_REMOTE_CALENDARS and chosen in ("Outlook", "All"):
            names.append("Outlook")
        if chosen in ("iCloud", "Combined", "All"):
            names.append("iCloud")
        return names

    def _show_source_status(self):
        names = (["Google"] if self._google_enabled else [])
        if features.SHOW_REMOTE_CALENDARS:
            names.append("Outlook")
        names.append("iCloud")
        self._show_controls(
            (self.icloud_calendar_label, self.icloud_calendar_choice),
            self.source_choice.GetStringSelection() in ("iCloud", "Combined", "All")
            and self._source_states["iCloud"].startswith("connected")
            and bool(self._icloud_calendars),
        )
        self.source_status.SetLabel(
            "Local: available; " + "; ".join(
                f"{source}: {self._source_states[source]}" for source in names
            )
        )
        problem = any(
            not (self._source_states[name].startswith("connected")
                 or self._source_states[name] in ("loading", "not loaded"))
            for name in self._relevant_sources()
        )
        self._show_controls((self.source_status_label, self.source_status), problem)

    def _choice_hint(self, text):
        self.status.SetLabel(text)
        announce(text, self.status)

    def _choices_applied(self, *controls):
        """Mark programmatic or just-applied choice values as applied."""
        for commit in getattr(self, "_commit_choices", ()):
            if not controls or commit.choice in controls:
                commit.sync()

    def on_source_choice(self, _event):
        self._pending_selection = None
        try:
            self.refresh_agenda()
        finally:
            self._choices_applied()

    def on_refresh(self, _event):
        self._icloud_details.clear()
        try:
            self.refresh_agenda(allow_prompt=True)
            if not self._relevant_sources():
                self._report_sources()
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not load calendar", exc)

    def on_recurring_events(self, _event):
        from .calendar_recurrence_ui import RecurringEventsDialog

        previous = wx.Window.FindFocus()
        with RecurringEventsDialog(self, self.store, self.data_dir) as dialog:
            dialog.ShowModal()
        self._restore_focus(previous)

    def on_search_events(self, _event):
        from .calendar_search_ui import open_search

        previous = wx.Window.FindFocus()
        hit = open_search(
            self, self.store, self.data_dir, self.source_choice.GetStringSelection(),
            self.view_date, self.date_format, self._icloud_session,
        )
        if hit is None:
            self._restore_focus(previous)
            return
        item = hit.item
        if item.raw.get("read_only"):
            self._show_details(
                {"id": item.event_id, "_agenda_item": item}, from_agenda=False,
                extra=[(f"Matched: {', '.join(sorted(hit.matched_fields))}", None),
                       (("This recurring occurrence is read-only. Use Recurring events to "
                         "browse the series, or its original calendar to make changes."), None)],
            )
            return
        old_source = self.source_choice.GetStringSelection()
        if old_source not in (item.source, "Combined", "All"):
            self.source_choice.SetStringSelection("Combined")
        self._pending_selection = (item.source, item.event_id)
        day = item.start.date() if isinstance(item.start, datetime) else item.start
        if self._navigate(day):
            self.agenda.SetFocus()
        else:
            self._pending_selection = None
            self.source_choice.SetStringSelection(old_source)
            self._restore_focus(previous)
        self._choices_applied(self.source_choice)

    def on_google_settings(self, _event):
        if self._remote_busy or self.data_dir is None:
            return
        if not self._require_google():
            return
        from .google_agenda_ui import open_google_agenda_settings

        open_google_agenda_settings(self, self.data_dir, enabled=self._google_is_available)
        self.refresh_agenda()

    def on_google_review(self, _event):
        if not features.SHOW_GOOGLE_INTEGRATIONS:
            return
        if self._remote_busy or self.data_dir is None:
            return

        def pending():
            from .google_agenda import GoogleAgenda

            client = GoogleAgenda.restore(self.data_dir / "google-agenda-account.dat")
            return client, client.pending_write()

        self._submit_remote("Google", pending, self._review_google_pending, allow_disabled=True)

    def on_google_title_sync(self, _event):
        if self._remote_busy or self.data_dir is None or self.meeting_database is None:
            return
        if not self._require_google():
            return
        from .google_title_sync_ui import open_google_title_sync

        open_google_title_sync(self, self.data_dir, self.meeting_database,
                               self._local_events, self._remote_items["Google"])
        self.refresh_agenda()

    def on_outlook_sync(self, _event):
        if self._remote_busy or self.data_dir is None or self.meeting_database is None:
            return
        from .outlook_sync_ui import open_outlook_sync

        open_outlook_sync(self, self.data_dir, self.meeting_database,
                          self._local_events, self._remote_items["Outlook"])
        self.refresh_agenda()

    def _review_google_pending(self, result):
        client, pending = result
        if pending is None:
            self.status.SetLabel("There is no pending Google write to review.")
            return
        answer = wx.MessageBox(
            "First inspect this event in Google Calendar and check any guest messages. "
            "The previous change was not automatically retried.\n\n"
            f"Operation: {pending['operation']}\nEvent ID: {pending['event_id']}\n\n"
            "Did the change take effect? Choose Yes for applied, No for not applied, "
            "or Cancel if you have not checked.",
            "Review uncertain Google write", wx.YES_NO | wx.CANCEL | wx.ICON_WARNING, self,
        )
        if answer == wx.CANCEL:
            return
        outcome = "applied" if answer == wx.YES else "not_applied"
        self._submit_remote(
            "Google", lambda: client.review_pending_write(
                pending["event_id"], reviewed=True, outcome=outcome
            ),
            lambda _: self._google_reviewed(),
            allow_disabled=True,
        )

    def _google_reviewed(self):
        self.status.SetLabel("Google write reviewed. No change was retried.")

    def _stop_google_timer(self):
        # The timer is owned by this window: wx keeps delivering WM_TIMER to the
        # owner pointer after the window is deleted (use after free, heap corruption).
        timer = getattr(self, "_google_timer", None)
        if timer is not None:
            timer.Stop()

    def _close_session(self):
        timer = getattr(self, "_google_timer", None)
        if timer is not None:
            timer.Stop()
        if not self._closed:
            self._closed = True
            self._icloud_session = None
            self._generation += 1
            for executor in self._executors.values():
                executor.shutdown(wait=False, cancel_futures=True)

    def can_leave(self):
        """Check whether the host may hide or close this view."""
        if self._closed:
            return True
        if self._remote_busy:
            self.status.SetLabel("Wait for the remote calendar operation to finish before closing.")
            return False
        # Event changes are made in a modal dialog, so there is never an unsaved draft here.
        return True

    def shutdown(self):
        """Release owned resources after can_leave(); running reads finish asynchronously.

        This panel cannot be reused after shutdown. The caller retains ownership of the store.
        """
        self._close_session()

    def on_destroy(self, event):
        # A top-level window deleted later by wx (Destroy() defers to idle time) gets
        # a new generic wrapper as the event object, so "is self" alone misses it.
        if event.GetEventObject() is self or event.GetId() == getattr(self, "_window_id", None):
            self._close_session()
        event.Skip()

    def Destroy(self):
        self._close_session()
        return super().Destroy()

    def _moment(self, value):
        if isinstance(value, datetime):
            return self.date_format.format_datetime(value)
        return self.date_format.format(value)

    def _format_event(self, event):
        next_day = " (ends next day)" if event.get("overnight") else ""
        repeat = ""
        if event.get("series_id"):
            repeat = (
                f" — occurrence {event['occurrence_index']} of {event['occurrence_count']} "
                f"({event['recurrence_frequency']})"
            )
        day = self.date_format.format(date.fromisoformat(event["date"]))
        return f"{day}  {event['start']}–{event['end']}{next_day}  {event['title']}{repeat}"

    def _events_for_view(self, current):
        if self.view_mode == "Day":
            return self.store.list_events(current.isoformat())
        if self.view_mode == "Agenda":
            return self.store.list_events_range(current.isoformat())
        if self.view_mode == "Week":
            start = current - timedelta(days=min(current.weekday(), current.toordinal() - 1))
            end = min(date.max.toordinal(), start.toordinal() + 6)
            return self.store.list_events_range(start.isoformat(), date.fromordinal(end).isoformat())
        start = current.replace(day=1)
        end = current.replace(day=calendar.monthrange(current.year, current.month)[1])
        return self.store.list_events_range(start.isoformat(), end.isoformat())

    def _in_view(self, item):
        start = item.start.date() if isinstance(item.start, datetime) else item.start
        if isinstance(item.end, datetime):
            end = item.end.date()
            if item.end.time() == time.min:
                end = date.fromordinal(end.toordinal() - 1)
        else:
            end = date.fromordinal(item.end.toordinal() - 1)
        if self.view_mode == "Agenda":
            return end >= self.view_date
        if self.view_mode == "Day":
            return start <= self.view_date <= end
        if self.view_mode == "Week":
            first = self.view_date.toordinal() - self.view_date.weekday()
            return start.toordinal() <= first + 6 and end.toordinal() >= first
        first = self.view_date.replace(day=1).toordinal()
        last = first + calendar.monthrange(self.view_date.year, self.view_date.month)[1] - 1
        return start.toordinal() <= last and end.toordinal() >= first

    def on_view_choice(self, _event):
        old = self.view_mode
        self._pending_selection = None
        self.view_mode = self.view_choice.GetStringSelection()
        try:
            self.refresh_agenda()
            self.status.SetLabel("")
        except (ValueError, sqlite3.Error, OSError) as exc:
            self.view_mode = old
            self.view_choice.SetStringSelection(old)
            self._show_error("Could not load calendar", exc)
        finally:
            self._choices_applied()

    def _navigate(self, new_date):
        try:
            events = self._events_for_view(new_date)
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not load calendar", exc)
            return False
        self.view_date = new_date
        self.agenda_date.SetValue(self.date_format.format(new_date))
        self.refresh_agenda(events)
        self.status.SetLabel("")
        return True

    def _go_to(self, new_date):
        self._pending_selection = None
        self._navigate(new_date)

    def _show_error(self, title, error):
        self.status.SetLabel(str(error))
        wx.MessageBox(str(error), title, wx.OK | wx.ICON_ERROR, self)

    def on_previous(self, _event):
        current = self._read_agenda_date()
        if current:
            self._step(current, -1)

    def on_next(self, _event):
        current = self._read_agenda_date()
        if current:
            self._step(current, 1)

    def _step(self, current, direction):
        try:
            unit = self.jump_unit
            if unit == "Current view":
                unit = self.view_mode
            if unit == "Event":
                self._navigate_event(current, direction)
                return
            if unit in ("Month", "Year"):
                index = current.year * 12 + current.month - 1 + direction * (12 if unit == "Year" else 1)
                year, month = divmod(index, 12)
                month += 1
                target = date(year, month, min(current.day, calendar.monthrange(year, month)[1]))
            else:
                days = {"Day": 1, "Week": 7, "Agenda": 30}[unit]
                target = current + timedelta(days=direction * days)
        except (OverflowError, ValueError):
            self._show_error("Could not change date", ValueError("Date is outside the supported range."))
            return
        self._go_to(target)

    def on_previous_event(self, _event):
        current = self._read_agenda_date()
        if current:
            self._navigate_event(current, -1)

    def on_next_event(self, _event):
        current = self._read_agenda_date()
        if current:
            self._navigate_event(current, 1)

    def _navigate_event(self, current, direction):
        source = self.source_choice.GetStringSelection()
        if source in ("Google", "Outlook", "All"):
            self.status.SetLabel("Event navigation is available for Local, iCloud, and Combined.")
            return
        if source in ("iCloud", "Combined") and self._source_states["iCloud"] == "loading":
            self.status.SetLabel("Wait for iCloud calendars to finish loading.")
            return
        if source in ("iCloud", "Combined") and not self._source_states["iCloud"].startswith("connected"):
            self.status.SetLabel("iCloud is unavailable; check the calendar source problem "
                                 "and press F5 to refresh.")
            return
        try:
            items = []
            if source in ("Local", "Combined"):
                items.extend(local_item(event) for event in
                             self.store.list_events_range(date.min.isoformat()))
            if source in ("iCloud", "Combined"):
                items.extend(self._filtered_icloud_items())
            index = self.agenda.GetSelection()
            selected = None
            if 0 <= index < len(self.events):
                event = self.events[index]
                selected = event.get("_agenda_item") or local_item(event)
            target = adjacent_item(items, selected, current, direction)
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not navigate events", exc)
            return
        if target is None:
            self.status.SetLabel("No previous event found." if direction < 0 else "No next event found.")
            return
        day = target.start.date() if isinstance(target.start, datetime) else target.start
        self._pending_selection = (target.source, target.event_id)
        if self._navigate(day):
            self.agenda.SetFocus()
        else:
            self._pending_selection = None

    def on_today(self, _event):
        self._go_to(date.today())

    def on_go_to_date(self, _event):
        selected = self._read_agenda_date()
        if selected:
            self._go_to(selected)

    def on_focus_date(self, _event):
        self.agenda_date.SetFocus()
        self.agenda_date.SelectAll()
        self.status.SetLabel(f"Enter a date in {self.date_format.label} format and press Enter.")

    # ------------------------------------------------------------ list keys
    def on_list_key(self, event):
        """F2 edits and Delete deletes on the lists only, so Delete still edits text fields."""
        key, modifiers = event.GetKeyCode(), event.GetModifiers()
        source = event.GetEventObject()
        if key == wx.WXK_F2 and modifiers == wx.MOD_NONE:
            if source is self.details:
                self._activate_detail(self.details.GetFirstSelected(), edit_only=True)
            else:
                self.on_edit(None)
            return
        if (key in (wx.WXK_DELETE, wx.WXK_NUMPAD_DELETE) and modifiers == wx.MOD_NONE
                and source is self.agenda):
            self.on_delete(None)
            return
        if key == ord("C") and modifiers == wx.MOD_CONTROL and source is self.details:
            self._copy_detail(self.details.GetFirstSelected())
            return
        if key == wx.WXK_ESCAPE and modifiers == wx.MOD_NONE and source is self.details:
            self._close_details()
            return
        event.Skip()

    def _on_details_char_hook(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE and event.GetModifiers() == wx.MOD_NONE:
            self._close_details()
            return  # Consumed: Esc here never closes the Calendar dialog.
        event.Skip()

    def _close_details(self):
        """Hide the details and return focus to the same event's agenda row."""
        key = self._details_key
        self._hide_details()
        if key is not None:
            for index, event in enumerate(self.events):
                if self._event_key(event) == key:
                    if self.agenda.GetSelection() != index:
                        self.agenda.SetSelection(index)
                    break
        self.agenda.SetFocus()

    def _on_agenda_focus(self, event):
        event.Skip()
        if not self.events and not self._closed:
            self._set_status("No events in view. Alt+N creates one.", speak=True, delay_ms=150)

    # ------------------------------------------------------- read-only details
    def on_details(self, _event):
        selected = self._selected_event()
        if selected is None:
            self._set_status("Select an event to view its details.", speak=True)
            return
        self._show_details(selected)

    def _when_text(self, item):
        start, end = item.start, item.end
        if isinstance(start, datetime):
            if start.date() == end.date():
                return (f"{self.date_format.format(start.date())}, "
                        f"{start:%H:%M} to {end:%H:%M}")
            return (f"{self.date_format.format_datetime(start)} to "
                    f"{self.date_format.format_datetime(end)}")
        last = end - timedelta(days=1)
        if last <= start:
            return f"{self.date_format.format(start)}, all day"
        return f"{self.date_format.format(start)} to {self.date_format.format(last)}, all day"

    @staticmethod
    def _same_zone(zone, moment):
        local = moment.astimezone()
        if zone.casefold() == (local.tzname() or "").casefold():
            return True
        try:
            return local.astimezone(ZoneInfo(zone)).utcoffset() == local.utcoffset()
        except (ZoneInfoNotFoundError, ValueError, OverflowError):
            return False

    def _zone_text(self, item, organiser_zone):
        if not isinstance(item.start, datetime):
            return "Time zone: none (all-day event)"
        local = item.start.astimezone().tzname() or "this computer's time zone"
        text = f"Time zone: {local} (this computer)"
        organiser_zone = " ".join(str(organiser_zone or "").split())[:80]
        if organiser_zone and not self._same_zone(organiser_zone, item.start):
            text += f"; organiser's time zone: {organiser_zone}"
        return text

    @staticmethod
    def _attendee_lines(names, total):
        names = [_redact(name, 120) for name in names if name][:MAX_DETAIL_ATTENDEES]
        if not names:
            return []
        text = ", ".join(names)
        if total > len(names):
            text += f", and {total - len(names)} more"
        return _detail_chunks(f"Attendees ({total})", text)

    def _detail_lines(self, event):
        """Lines of (text, target). Targets name an editor field or "link"; never a URL."""
        item = event.get("_agenda_item") or local_item(event)
        raw = item.raw
        local = item.source == "Local"
        extra = self._icloud_details.get(item.event_id, {}) if item.source == "iCloud" else {}
        # Title and time are editable for every source (remote edits use their own dialog).
        lines = [(f"Title: {_redact(item.title, 240)}", "title_input"),
                 (f"When: {self._when_text(item)}", "date_input")]
        zone = {"Google": (raw.get("start") or {}).get("timeZone")
                if isinstance(raw.get("start"), dict) else None,
                "Outlook": raw.get("originalStartTimeZone"),
                "iCloud": extra.get("zone")}.get(item.source)
        lines.append((self._zone_text(item, zone if isinstance(zone, str) else ""), None))
        if local:
            repeat = (f"{str(raw['recurrence_frequency']).capitalize()}, occurrence "
                      f"{raw['occurrence_index']} of {raw['occurrence_count']}"
                      if raw.get("series_id") else "No")
        elif item.source == "Google":
            repeat = "Yes, part of a series" if raw.get("recurringEventId") else "No"
        elif item.source == "Outlook":
            repeat = {"occurrence": "Yes, part of a series", "exception": "Yes, changed occurrence",
                      "seriesMaster": "Yes", "singleInstance": "No"}.get(raw.get("type"))
        elif raw.get("read_only"):
            repeat = "Yes, read-only occurrence"
        else:
            repeat = extra.get("repeat") or "No"
        if repeat:
            lines.append((f"Repeats: {repeat}", None))
        if item.source == "Google":
            location = raw.get("location")
        elif item.source == "Outlook":
            location = (raw.get("location") or {}).get("displayName") \
                if isinstance(raw.get("location"), dict) else None
        else:
            location = extra.get("location")
        if isinstance(location, str) and location.strip():
            lines.extend((text, None) for text in _detail_chunks("Location", _redact(location, 600)))
        link = _event_link(event) or (extra.get("url") if validate_url(extra.get("url")) else "")
        if link:
            lines.append(((f"Meeting link: {_meeting_link_name(link)}. "
                           "Press Enter to join or copy the link."), "link"))
        elif local:
            lines.append(("Meeting link: none", "link_input"))
        names, total = [], 0
        if item.source == "Google" and isinstance(raw.get("attendees"), list):
            people = [person for person in raw["attendees"] if isinstance(person, dict)]
            names = [person.get("displayName") or person.get("email") or "" for person in people]
            total = len(people)
        elif item.source == "Outlook" and isinstance(raw.get("attendees"), list):
            people = [person.get("emailAddress") for person in raw["attendees"]
                      if isinstance(person, dict)]
            people = [person for person in people if isinstance(person, dict)]
            names = [person.get("name") or person.get("address") or "" for person in people]
            total = len(people)
        elif extra.get("attendees"):
            names = [name or email for name, email in extra["attendees"]]
            total = extra.get("attendee_count", len(names))
        names = [name for name in names if isinstance(name, str)]
        lines.extend((text, None) for text in self._attendee_lines(names, total))
        notes = {"Google": raw.get("description"), "Outlook": raw.get("bodyPreview"),
                 "iCloud": extra.get("description")}.get(item.source)
        if isinstance(notes, str) and notes.strip():
            lines.extend((text, None) for text in _detail_chunks("Notes", _redact(notes)))
        reminder = None
        if local:
            try:
                reminders = self.store.list_reminders(event["id"])
                reminder = (f"{reminders[0]['lead_minutes']} minutes before"
                            if reminders else "None")
            except (ValueError, sqlite3.Error, OSError, KeyError):
                reminder = None
        elif item.source == "Google" and isinstance(raw.get("reminders"), dict):
            overrides = raw["reminders"].get("overrides")
            if raw["reminders"].get("useDefault"):
                reminder = "Calendar default"
            elif isinstance(overrides, list) and overrides:
                minutes = [str(entry.get("minutes")) for entry in overrides
                           if isinstance(entry, dict) and isinstance(entry.get("minutes"), int)]
                reminder = (", ".join(minutes) + " minutes before") if minutes else None
            else:
                reminder = "None"
        elif item.source == "iCloud" and "reminder" in extra:
            reminder = extra["reminder"] or "None"
        if reminder:
            lines.append((f"Reminder: {reminder}", "reminder_enabled" if local else None))
        calendar_name = {"Local": "Local calendar", "Google": "Google", "Outlook": "Outlook"}.get(
            item.source, f"iCloud, {_redact(raw.get('calendar_name', ''), 120)}".rstrip(", "))
        lines.append((f"Calendar: {calendar_name}", None))
        if not isinstance(item.start, datetime):
            lines.append(("All-day event; the end date shown is the last day.", None))
        return lines

    def _details_lines_for_view(self):
        event = self._details_event
        lines = self._detail_lines(event) + list(self._details_extra)
        if self._details_loading_key == self._details_key:
            lines.append(("Loading more details from iCloud…", None))
        return lines

    def _set_detail_lines(self, lines):
        row = self.details.GetFirstSelected()
        self.details.Freeze()
        try:
            self.details.DeleteAllItems()
            for index, (text, _target) in enumerate(lines):
                self.details.InsertItem(index, text)
            self._details_targets = [target for _text, target in lines]
            if 0 <= row < len(lines):
                self.details.Select(row)
                self.details.Focus(row)
        finally:
            self.details.Thaw()

    def _current_detail_texts(self):
        return [self.details.GetItemText(row) for row in range(self.details.GetItemCount())]

    def _show_details(self, event, *, from_agenda=True, extra=(), focus=True):
        """Show the read-only details list for an event and (normally) move focus to it."""
        self._details_generation += 1
        self._details_event = event
        self._details_key = self._event_key(event)
        self._details_from_agenda = from_agenda
        self._details_extra = list(extra)
        self._details_loading_key = None
        item = event.get("_agenda_item")
        if item is not None and item.source == "iCloud" and self._start_icloud_details(item):
            self._details_loading_key = self._details_key
        self.details.DeleteAllItems()
        self._set_detail_lines(self._details_lines_for_view())
        title = _redact((item.title if item else event.get("title", "")) or "event", 80)
        self.details_label.SetLabel("&Details for " + title.replace("&", "&&") + ":")
        self._show_controls((self.details_label, self.details), True)
        if focus and self.details.GetItemCount():
            self.details.Select(0)
            self.details.Focus(0)
            self.details.EnsureVisible(0)
            self.details.SetFocus()

    def _hide_details(self):
        self._details_generation += 1
        self._details_event = self._details_key = None
        self._details_loading_key = None
        self._details_extra = []
        self._details_targets = []
        self._show_controls((self.details_label, self.details), False)

    def _sync_details(self):
        """After the agenda is redrawn, refresh or hide details opened from it."""
        if self._details_key is None or not self._details_from_agenda:
            return
        selected = self._selected_event()
        if selected is None or self._event_key(selected) != self._details_key:
            self._hide_details()
            return
        self._details_event = selected
        lines = self._details_lines_for_view()
        if [text for text, _target in lines] != self._current_detail_texts():
            self._set_detail_lines(lines)

    def _on_details_focus(self, event):
        if self.details.GetFirstSelected() == wx.NOT_FOUND and self.details.GetItemCount():
            self.details.Select(0)
            self.details.Focus(0)
        event.Skip()

    def _start_icloud_details(self, item):
        """Load extra iCloud details in the background; never moves focus."""
        raw = item.raw
        if (self.data_dir is None or self._closed or raw.get("read_only")
                or "event_url" not in raw or item.event_id in self._icloud_details):
            return False
        from . import icloud_agenda

        generation = self._details_generation
        session = self._icloud_session
        try:
            future = self._executors["iCloud"].submit(
                icloud_agenda.details, self.data_dir, raw, session)
        except RuntimeError:
            return False
        future.add_done_callback(
            lambda result: wx.CallAfter(self._icloud_details_loaded, generation,
                                        item.event_id, result))
        return True

    def _icloud_details_loaded(self, generation, event_id, future):
        if self._closed or future.cancelled():
            return
        try:
            result = future.result()
        except Exception:  # noqa: BLE001
            # Provider failures may contain private event data; never show or log them.
            result = None
        if result is not None:
            self._icloud_details[event_id] = result
        if (generation != self._details_generation
                or self._details_key != ("iCloud", event_id)):
            return
        self._details_loading_key = None
        if result is None:
            self._details_extra.append(("More details could not be loaded from iCloud.", None))
        row = self.details.GetFirstSelected()
        current = self.details.GetItemText(row) if row >= 0 else None
        self._set_detail_lines(self._details_lines_for_view())
        if current is not None:
            # Keep the user on the same line (by text), not on a shifted row number.
            texts = self._current_detail_texts()
            if current in texts and texts.index(current) != self.details.GetFirstSelected():
                selected = self.details.GetFirstSelected()
                if selected >= 0:
                    self.details.Select(selected, False)
                index = texts.index(current)
                self.details.Select(index)
                self.details.Focus(index)
                self.details.EnsureVisible(index)
        self._set_status("More details loaded." if result is not None
                         else "More details could not be loaded.", speak=True)

    def _activate_detail(self, row, *, edit_only=False):
        target = self._details_targets[row] if 0 <= row < len(self._details_targets) else None
        if target == "link" and not edit_only:
            self._link_menu(row)
            return
        if target is None and not edit_only:
            self._set_status("This line can't be edited. F2 edits the event.", speak=True)
            return
        if not self._details_from_agenda or self._selected_event() is not self._details_event:
            self._set_status("This event is read-only here.", speak=True)
            return
        self._edit_detail_row = row if row >= 0 else None
        try:
            self.on_edit(None, focus=target if target not in (None, "link") else
                         ("link_input" if target == "link" else None))
        finally:
            self._edit_detail_row = None

    def on_detail_activated(self, event):
        self._activate_detail(event.GetIndex())

    def _copy_text(self, text, message):
        ok = False
        if wx.TheClipboard.Open():
            try:
                ok = wx.TheClipboard.SetData(wx.TextDataObject(text))
            finally:
                wx.TheClipboard.Close()
        self._set_status(message if ok else "Could not open the clipboard.", speak=True)

    def _copy_detail(self, row):
        if 0 <= row < self.details.GetItemCount():
            line = self.details.GetItemText(row)
            self._copy_text(line.split(": ", 1)[1] if ": " in line else line, "Copied.")

    def _copy_link(self, _event=None):
        link = _event_link(self._details_event or {}) if self._details_event else ""
        if not link and self._details_event is not None:
            item = self._details_event.get("_agenda_item")
            extra = self._icloud_details.get(item.event_id, {}) if item else {}
            link = extra.get("url") if validate_url(extra.get("url")) else ""
        if not link:
            self._set_status("This event has no meeting link.", speak=True)
            return
        self._copy_text(link, "Meeting link copied.")

    def _join_details_event(self, _event=None):
        if self._details_from_agenda and self._selected_event() is self._details_event:
            self.on_join(None)
        else:
            self._set_status("Open this event from the agenda to join it.", speak=True)

    def _link_menu(self, row):
        menu = wx.Menu()
        try:
            for label, handler in (("Join meeting", self._join_details_event),
                                   ("Copy link", self._copy_link)):
                item = menu.Append(wx.ID_ANY, label)
                menu.Bind(wx.EVT_MENU, handler, item)
            rect = self.details.GetItemRect(row) if row >= 0 else wx.Rect(0, 0, 0, 0)
            self.details.PopupMenu(menu, wx.Point(rect.x, rect.y + rect.height))
        finally:
            menu.Destroy()

    # ------------------------------------------------------------ actions menu
    def _event_actions(self):
        """Rows of (group, label, handler or submenu key, enabled, visible)."""
        selected = self._selected_event()
        can_change = can_join = False
        if selected is not None:
            can_change, can_join = _event_context_capabilities(
                selected, data_dir=self.data_dir, busy=self._remote_busy)
        has_data = self.data_dir is not None
        sync_ready = has_data and self.meeting_database is not None
        idle = not self._remote_busy
        google = self._google_enabled
        remote = features.SHOW_REMOTE_CALENDARS
        google_ready = google and self._google_is_available()
        return [
            ("Event", "Open details\tEnter", self.on_details, selected is not None, True),
            ("Event", "Edit event...\tF2", self.on_edit, selected is not None and can_change, True),
            ("Event", "Delete event...\tDel", self.on_delete,
             selected is not None and can_change, True),
            ("Event", "Join meeting", self.on_join, selected is not None and can_join, True),
            ("Event", "New event...", self.on_new, True, True),
            ("Event", "New iCloud event...", self.on_new_icloud, True, True),
            ("Go", "Previous\tAlt+Left", self.on_previous, True, True),
            ("Go", "Next\tAlt+Right", self.on_next, True, True),
            ("Go", "Today", self.on_today, True, True),
            ("Go", "Previous event\tAlt+Shift+Left", self.on_previous_event, True, True),
            ("Go", "Next event\tAlt+Shift+Right", self.on_next_event, True, True),
            ("Go", "Go to date...\tCtrl+G", self.on_focus_date, True, True),
            ("Go", "Jump by", "jump", True, True),
            ("Go", "Find events...\tCtrl+F", self.on_search_events, True, True),
            ("Go", "Recurring events...", self.on_recurring_events, True, True),
            ("View", "Calendar view", "view", True, True),
            ("View", "Calendar source", "source", True, True),
            ("View", "Sort by", "sort", True, True),
            ("View", "Sort order", "order", True, True),
            ("View", "Choose columns...", self.on_columns, True, True),
            ("Accounts and data", "Refresh calendars\tF5", self.on_refresh, True, True),
            ("Accounts and data", "Google connection...", self.on_google_settings,
             has_data and idle and google_ready, google),
            ("Accounts and data", "Review Google write...", self.on_google_review,
             has_data and idle, google),
            ("Accounts and data", "Google sync and copy...", self.on_google_title_sync,
             sync_ready and idle and google_ready, google and remote),
            ("Accounts and data", "Outlook event sync...", self.on_outlook_sync,
             sync_ready and idle, remote),
            ("Accounts and data", "Back up local calendar...", self.on_backup, True, True),
            ("Accounts and data", "Restore local calendar...", self.on_restore, idle, True),
        ]

    def _choice_submenu(self, key):
        """Return (labels, checked index, select(index)) for a radio submenu."""
        if key == "jump":
            labels = ["Current view", "Day", "Week", "Month", "Year", "Event"]
            return labels, labels.index(self.jump_unit), lambda index: self._set_jump_unit(labels[index])
        if key in ("view", "source"):
            choice, handler = ((self.view_choice, self.on_view_choice) if key == "view"
                               else (self.source_choice, self.on_source_choice))
            return (list(choice.GetStrings()), choice.GetSelection(),
                    lambda index: self._select_context_choice(choice, index, handler))
        visible = self.view_preferences["visible"]
        if key == "sort":
            return ([COLUMNS[column] for column in visible],
                    visible.index(self.view_preferences["sort"]),
                    lambda index: self._sort_by(visible[index], self.view_preferences["descending"]))
        return (["Ascending", "Descending"], int(self.view_preferences["descending"]),
                lambda index: self._sort_by(self.view_preferences["sort"], index == 1))

    def _set_jump_unit(self, unit):
        self.jump_unit = unit
        self._set_status(f"Previous and Next now jump by {unit.lower()}.", speak=True)

    def _select_context_choice(self, choice, index, handler):
        if index != choice.GetSelection():
            choice.SetSelection(index)
            if handler is not None:
                handler(None)

    @staticmethod
    def _access_keys(labels):
        """Give each label a unique & access key within one menu.

        Prefers the first letter of a word, then any letter or digit; labels keep any
        "	Shortcut" suffix, and literal ampersands are doubled."""
        used, result = set(), []
        for label in labels:
            text, tab, shortcut = label.partition("	")
            text = text.replace("&", "")
            words = [index for index, char in enumerate(text)
                     if char.isalnum() and (index == 0 or not text[index - 1].isalnum())]
            others = [index for index, char in enumerate(text) if char.isalnum()]
            pick = next((index for index in words + others
                         if text[index].casefold() not in used), None)
            escaped = text.replace("&", "&&")
            if pick is not None:
                used.add(text[pick].casefold())
                escaped = (text[:pick].replace("&", "&&") + "&"
                           + text[pick:].replace("&", "&&"))
            result.append(escaped + tab + shortcut)
        return result

    def _append_items(self, menu, rows, texts=None):
        """Append (label, handler or submenu key or wx.Menu, enabled) rows with access keys.

        ``texts`` are already-keyed labels; by default keys are assigned here."""
        texts = texts or self._access_keys([row[0] for row in rows])
        for (_label, handler, enabled), text in zip(rows, texts):
            if isinstance(handler, wx.Menu):
                menu.AppendSubMenu(handler, text).Enable(bool(enabled))
            elif isinstance(handler, str):
                labels, checked, select = self._choice_submenu(handler)
                submenu = wx.Menu()
                for index, choice_text in enumerate(self._access_keys(labels)):
                    item = submenu.AppendRadioItem(wx.ID_ANY, choice_text)
                    item.Check(index == checked)
                    submenu.Bind(wx.EVT_MENU, lambda _event, index=index, select=select:
                                 select(index), item)
                menu.AppendSubMenu(submenu, text).Enable(bool(enabled))
            else:
                item = menu.Append(wx.ID_ANY, text)
                item.Enable(bool(enabled))
                menu.Bind(wx.EVT_MENU, lambda _event, handler=handler: handler(None), item)

    def _build_actions_menu(self, line_rows=()):
        """Build the shared Event actions menu; ``line_rows`` are details-line items.

        Event items (and any details-line items) stay at the top level; Go, View and
        Accounts and data are submenus. Every item has a unique access key per menu."""
        menu = wx.Menu()
        line_labels = {label.split("	")[0] for label, _handler, _enabled in line_rows}
        groups = {}
        for name, label, handler, enabled, visible in self._event_actions():
            if not visible:
                continue
            if name == "Event" and label.split("	")[0] in line_labels:
                continue  # The details line already offers it (for example Join meeting).
            groups.setdefault(name, []).append((label, handler, enabled))
        top = list(line_rows)
        line_count = len(top)
        top += groups.pop("Event", [])
        for name, rows in groups.items():
            submenu = wx.Menu()
            self._append_items(submenu, rows)
            top.append((name, submenu, True))
        # One access-key namespace for the whole top level; separators between parts.
        texts = self._access_keys([row[0] for row in top])
        submenu_start = next((index for index, row in enumerate(top)
                              if isinstance(row[1], wx.Menu)), len(top))
        for index, ((_label, handler, enabled), text) in enumerate(zip(top, texts)):
            if index and index in (line_count, submenu_start):
                menu.AppendSeparator()
            self._append_items(menu, [(text, handler, enabled)], [text])
        return menu

    def on_actions_menu(self, event, window=None):
        """One menu for the Event actions button, the Applications key and Shift+F10."""
        window = window or self.agenda
        position = wx.DefaultPosition
        line_rows = ()
        if window is self.actions_button:
            position = wx.Point(0, window.GetSize().height)
        else:
            if event is not None:
                position = event.GetPosition()
                if position != wx.DefaultPosition:
                    position = window.ScreenToClient(position)
                    index, _flags = window.HitTest(position)
                    if index < 0:
                        return  # A right-click on empty space opens nothing.
                    if window is self.agenda:
                        self.agenda.SetSelection(index)
                    elif index >= 0:
                        self.details.Select(index)
            index = (self.agenda.GetSelection() if window is self.agenda
                     else self.details.GetFirstSelected())
            if window is self.details and 0 <= index < len(self._details_targets):
                target = self._details_targets[index]
                editable = target not in (None, "link") and self._details_from_agenda
                line_rows = [("Copy line\tCtrl+C", lambda _e, row=index: self._copy_detail(row),
                              True)]
                if target == "link":
                    line_rows = [("Join meeting", self._join_details_event, True),
                                 ("Copy link", self._copy_link, True)] + line_rows
                elif editable:
                    line_rows.insert(0, ("Edit this field\tEnter",
                                         lambda _e, row=index: self._activate_detail(row), True))
            if position == wx.DefaultPosition:
                if index >= 0:
                    rect = window.GetItemRect(index)
                    position = wx.Point(rect.x, rect.y + rect.height)
                else:
                    position = wx.Point(0, 0)
        menu = self._build_actions_menu(line_rows)
        try:
            window.PopupMenu(menu, position)
        finally:
            menu.Destroy()

    # --------------------------------------------------------- edit and create
    def on_edit(self, _event, focus=None):
        selected = self._selected_event()
        if selected is None:
            self._set_status("Select an event to edit.", speak=True)
            return
        if "_agenda_item" in selected:
            self._prepare_remote(selected["_agenda_item"], delete=False)
            return
        self._open_editor(event=selected, focus=focus)

    def on_new(self, _event):
        self._open_editor()

    def _open_editor(self, *, event=None, focus=None):
        from .calendar_event_editor import EventEditorDialog

        previous = wx.Window.FindFocus()
        detail_row = self._edit_detail_row
        try:
            dialog = EventEditorDialog(self, self.store, self.date_format, event=event,
                                       initial_date=self.view_date, focus=focus)
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not open event", exc)
            return
        try:
            result = dialog.ShowModal()
            saved = (dialog.saved_id, dialog.saved_date, dialog.saved_values)
        finally:
            dialog.Destroy()
        if result != wx.ID_OK or saved[0] is None:
            self._restore_focus(previous)
            return
        self._after_save(*saved, new=event is None, detail_row=detail_row)

    def _after_save(self, event_id, event_date, values, *, new, detail_row=None):
        self._pending_selection = ("Local", event_id)
        if not self._navigate(event_date):
            return
        self._pending_selection = None
        shown = any(self._event_key(event) == ("Local", event_id) for event in self.events)
        if (detail_row is not None and self._details_key == ("Local", event_id)
                and self.details.IsShown() and 0 <= detail_row < self.details.GetItemCount()):
            # The edit started on a details line: stay on that line.
            self.details.Select(detail_row)
            self.details.Focus(detail_row)
            self.details.EnsureVisible(detail_row)
            self.details.SetFocus()
        else:
            self.agenda.SetFocus()
        message = (_saved_message(self.date_format, event_date, values) if new
                   else "Event updated.")
        if not shown:
            message += " Not shown in this calendar source."
        self._set_status(message, speak=True, delay_ms=150)

    def on_new_icloud(self, _event):
        from .icloud_ui import open_icloud

        open_icloud(self, calendar_url=self._icloud_calendar_filter)
        if self.source_choice.GetStringSelection() in ("iCloud", "Combined", "All"):
            self.refresh_agenda()

    def on_join(self, _event):
        selected = self._selected_event()
        if selected is None:
            self._set_status("Select a saved event to join.", speak=True)
            return
        if "_agenda_item" in selected:
            link = _event_link(selected)
            if not validate_url(link):
                self._set_status("This event has no supported direct meeting link.", speak=True)
                return
            try:
                os.startfile(link)
            except (OSError, RuntimeError, ValueError):
                self._show_error("Cannot join event", ValueError(
                    "The meeting could not be opened. Check the registered application."
                ))
                return
            self.status.SetLabel("Requested opening the selected event's meeting.")
            return
        try:
            current = self.store.get_event(selected["id"])
            link = current["meeting_link"]
            if not link:
                raise ValueError("This event has no meeting link. Edit it to add one.")
            if not validate_url(link):
                raise ValueError("This event's meeting link is unsupported or invalid. Edit it first.")
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Cannot join event", exc)
            return
        try:
            os.startfile(link)
        except (OSError, RuntimeError):
            self._show_error(
                "Cannot join event",
                ValueError("The meeting could not be opened. Check the registered application."),
            )
            return
        self.status.SetLabel("Requested opening the selected event's meeting.")

    def on_delete(self, _event):
        index = self.agenda.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.events):
            self._set_status("Select an event to delete.", speak=True)
            return
        selected = self.events[index]
        if "_agenda_item" in selected:
            self._prepare_remote(selected["_agenda_item"], delete=True)
            return
        if selected.get("series_id"):
            answer = wx.MessageBox(
                f"Delete all remaining occurrences in the recurring series for "
                f"“{selected['title']}” and their reminders?\n\n"
                "Choose Yes for the entire series, No for this occurrence only, "
                "or Cancel to keep it.",
                "Delete recurring event",
                wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT | wx.ICON_QUESTION,
                self,
            )
            if answer == wx.CANCEL:
                return
            delete_series = answer == wx.YES
        else:
            answer = wx.MessageBox(
                f"Delete “{selected['title']}” and its local reminders?",
                "Delete calendar event",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                self,
            )
            if answer != wx.YES:
                return
            delete_series = False
        try:
            if delete_series:
                self.store.delete_series(selected["id"])
            else:
                self.store.delete_event(selected["id"])
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not delete event", exc)
            return
        self._pending_selection = None
        if self._navigate(self.view_date):
            count = self.agenda.GetCount()
            if count:
                self.agenda.SetSelection(min(index, count - 1))
            self.agenda.SetFocus()
            noun = "event" if count == 1 else "events"
            self._set_status(f"Event deleted. {count} {noun} in view.", speak=True, delay_ms=150)

    def on_backup(self, _event):
        from .confirmations import confirm

        if not confirm(self, "backup-local-calendar",
            "This calendar backup includes complete private meeting links and passcodes "
            "and is not encrypted. Keep it private. Continue?",
            "Back up local calendar",
        ):
            return
        with wx.FileDialog(
            self, "Back up local calendar (separate from meeting library)",
            wildcard="SQLite database (*.sqlite3)|*.sqlite3|All files (*.*)|*.*",
            style=wx.FD_SAVE,
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            try:
                self.store.backup_to(dialog.GetPath())
                self.status.SetLabel(
                    "Calendar, reminders, and private links backed up unencrypted; "
                    "meeting library not included."
                )
            except (ValueError, sqlite3.Error, OSError) as exc:
                self._show_error("Could not back up calendar", exc)

    def on_restore(self, _event):
        with wx.FileDialog(
            self, "Select a local calendar backup",
            wildcard="SQLite database (*.sqlite3)|*.sqlite3|All files (*.*)|*.*",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = dialog.GetPath()
        try:
            self.store.validate_backup(path)
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Invalid calendar backup", exc)
            return
        answer = wx.MessageBox(
            "Replace all local calendar events and reminders with this backup? "
            "The meeting library is not affected. This cannot be undone.",
            "Restore local calendar", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        )
        if answer != wx.YES:
            return
        try:
            self.store.restore_from(path)
        except (ValueError, sqlite3.Error, OSError) as exc:
            self._show_error("Could not restore calendar", exc)
            return
        self._hide_details()
        if self._navigate(self.view_date):
            self._set_status("Calendar and reminders restored; meeting library unchanged.",
                             speak=True)

    def on_close_button(self, _event):
        if self.can_leave():
            self.shutdown()
            if self.IsModal():
                self.EndModal(wx.ID_CANCEL)
            else:
                self.Hide()

    def on_close(self, event):
        if self.can_leave():
            self.shutdown()
            event.Skip()
        else:
            event.Veto()

    def _submit_remote(self, source, operation, done, *, allow_disabled=False):
        if source == "Google" and not allow_disabled and not self._require_google():
            return
        self._remote_busy = True
        self.status.SetLabel(f"Working with {source}; please wait.")
        future = self._executors[source].submit(operation)
        future.add_done_callback(lambda result: wx.CallAfter(self._remote_done, source, result, done))

    def _remote_done(self, source, future, done):
        if self._closed:
            return
        self._remote_busy = False
        try:
            result = future.result()
        except Exception as exc:
            if source == "iCloud":
                from .icloud_calendar import ICloudError
                from .icloud_agenda import ICloudPasswordRequired

                if isinstance(exc, ICloudPasswordRequired):
                    self._icloud_session = None
                    message = ("iCloud sign-in is required or the account changed. Refresh "
                               "calendars and sign in, then review the event again.")
                else:
                    message = (str(exc) if isinstance(exc, ICloudError) else
                           "The iCloud operation failed or its outcome is uncertain. Check Apple "
                           "Calendar before retrying; refresh and review the event.")
                self._show_error("iCloud calendar", ValueError(message))
                return
            from .google_calendar import (
                GoogleConflict,
                GoogleUnsupportedEvent,
                GoogleWriteUncertain,
            )
            from .outlook import OutlookError

            if isinstance(exc, GoogleConflict) or (
                isinstance(exc, OutlookError) and exc.reason == "conflict"
            ):
                message = "The event changed or was deleted. Refresh and review it again."
            elif isinstance(exc, GoogleWriteUncertain) or (
                isinstance(exc, OutlookError) and exc.reason == "uncertain"
            ):
                message = ("The change may have succeeded. Check the calendar and sent messages "
                           "before trying again. No automatic retry was made.")
            elif isinstance(exc, GoogleUnsupportedEvent):
                message = ("This recurring, cancelled, or special event cannot be changed here. "
                           "Use Google Calendar instead.")
            else:
                message = ("The remote calendar operation failed. Check connection, permissions, "
                           "event support, and any pending Google write before trying again.")
            log_event("google_update" if source == "Google" else "outlook_change",
                      status="failed", reason="unexpected")
            self._show_error("Remote calendar", ValueError(message))
            return
        done(result)

    def _prepare_remote(self, item, *, delete):
        if self._remote_busy:
            self.status.SetLabel("Wait for the current remote calendar operation.")
            return
        if item.source == "Google" and not self._require_google():
            return
        if item.source == "iCloud":
            from . import icloud_agenda

            session = self._icloud_session
            self._submit_remote(
                "iCloud", lambda: icloud_agenda.prepare(self.data_dir, item.raw, session),
                lambda snapshot: self._confirm_icloud(item, snapshot, delete=delete),
            )
            return
        if item.source == "Outlook" and wx.MessageBox(
            "Changing an Outlook event requires calendar write permission. "
            "A browser sign-in may open for the connected account. Continue?",
            "Outlook write access", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return

        def prepare():
            if item.source == "Google":
                from .google_agenda import GoogleAgenda

                client = GoogleAgenda.restore(self.data_dir / "google-agenda-account.dat")
                if not client.write_access:
                    raise ValueError("Google was connected read-only.")
                snapshot = client.get_event(item.event_id)
                return client, snapshot
            from .outlook import OutlookClient

            client = OutlookClient(self.data_dir)
            if client.restore() is None:
                raise ValueError("Outlook is not connected.")
            client.authorize_write()
            return client, client.get_event_for_edit(item.event_id)

        self._submit_remote(
            item.source, prepare,
            lambda result: self._confirm_remote(item.source, result, delete=delete),
        )

    def _confirm_icloud(self, item, snapshot, *, delete):
        from . import icloud_agenda

        title = snapshot["title"]
        start, end = snapshot["start"], snapshot["end"]
        if snapshot.get("all_day"):
            end = (date.fromisoformat(end) - timedelta(days=1)).isoformat()
            timing = f"{start} to {end} (all day; last day inclusive)"
        else:
            timing = f"{start} to {end} ({snapshot['zone']})"
        details = (f"Calendar: {item.raw['calendar_name']}\n"
                   f"{timing}\n"
                   f"Repeat: {snapshot['repeat']}; {snapshot['count']} occurrence(s)")
        changes = {}
        schedule = None
        if not delete:
            with ICloudAgendaEditDialog(self, snapshot) as dialog:
                if dialog.ShowModal() != wx.ID_OK:
                    return
                changes = dialog.changes
                schedule = dialog.schedule
        action = "Delete" if delete else "Update"
        preview = "".join(f"\n{key.replace('_', ' ').capitalize()}: {value or '(cleared)'}"
                          for key, value in changes.items())
        if schedule:
            end = schedule["end"]
            if snapshot.get("all_day"):
                end = (date.fromisoformat(end) - timedelta(days=1)).isoformat()
            preview += (f"\nNew start: {schedule['start']}\nNew end: {end}"
                        f"{' (last day inclusive)' if snapshot.get('all_day') else ''}"
                        f"\nTime zone: {schedule['zone'] or 'All day'}"
                        f"\nRepeat: {schedule['repeat']}; every {schedule['interval']}, "
                        f"{schedule['count']} occurrence(s)")
            if schedule["repeat"] != "None":
                preview += ("\nRecurring iCloud events are not shown in this agenda; "
                            "use the iCloud Calendar editor to find the series.")
        if wx.MessageBox(
            f"{action} this iCloud event in its original calendar?\n\n{title}\n{details}{preview}\n\n"
            "The change applies to the whole series and may affect other calendar clients.",
            f"Confirm iCloud {action.lower()}",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        session = self._icloud_session
        kwargs = {"title": changes.get("title"), "delete": delete, "session": session}
        fields = {key: value for key, value in changes.items() if key != "title"}
        if fields:
            kwargs["fields"] = fields
        if schedule:
            kwargs["schedule"] = schedule
        self._submit_remote(
            "iCloud",
            lambda: icloud_agenda.change(self.data_dir, item.raw, snapshot, **kwargs),
            lambda _: self._remote_changed(),
        )

    def _confirm_remote(self, source, result, *, delete):
        if source == "Google" and not self._require_google():
            return
        client, snapshot = result
        if source == "Google":
            try:
                item = google_item(snapshot)
                event_id, etag, title = item.event_id, snapshot["etag"], item.title
                calendar_name = " ".join(client.calendar_name.split()) or "(Unnamed calendar)"
                details = (f"Calendar: {calendar_name}\n"
                           "Google account: the selected shared Google account; "
                           "its name is not displayed here.\n"
                           f"{self._moment(item.start)} to {self._moment(item.end)}")
            except (KeyError, ValueError, TypeError):
                self._show_error("Remote calendar", ValueError("The event could not be safely previewed."))
                return
        else:
            title = snapshot.subject
            account = " ".join((client.account.get("username") or "Microsoft account").split())
            details = (f"Account: {account}\nPrimary calendar\n"
                       f"{self.date_format.display_iso(snapshot.start)} to "
                       f"{self.date_format.display_iso(snapshot.end)} UTC")

        if delete:
            if wx.MessageBox(
                f"Delete this {source} event?\n\n{title}\n{details}\n\n"
                "This removes the remote event and may affect guests.",
                "Confirm remote deletion", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            ) != wx.YES:
                return
        else:
            with RemoteEditDialog(self, source, title, snapshot) as dialog:
                if dialog.ShowModal() != wx.ID_OK:
                    return
                changes = dialog.changes
            preview = []
            if "title" in changes:
                preview.append(f"New title: {changes['title']}")
            if "start" in changes:
                start = changes["start"]
                end = changes["end"]
                if source == "Google":
                    start = start.get("date", start.get("dateTime"))
                    end = end.get("date", end.get("dateTime"))
                else:
                    start, end = start.isoformat(), end.isoformat()
                start, end = self.date_format.display_iso(start), self.date_format.display_iso(end)
                preview.append(f"New start: {start}\nNew end: {end}")
            if wx.MessageBox(
                f"Update this {source} event?\n\n{title}\n{details}\n" + "\n".join(preview),
                "Confirm remote edit", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
            ) != wx.YES:
                return

        if source == "Google":
            answer = wx.MessageBox(
                "Notify all guests about this change? Choose Yes to notify all, "
                "No to request no notifications, or Cancel to stop. Google may still send "
                "messages even when no notifications are requested.",
                "Google guest notifications",
                wx.YES_NO | wx.CANCEL | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            )
            if answer == wx.CANCEL:
                return
            send_updates = "all" if answer == wx.YES else "none"

            def change():
                options = dict(calendar_confirmed=True, notifications_confirmed=True,
                               send_updates=send_updates)
                if delete:
                    return client.delete_event(event_id, etag, delete_confirmed=True, **options)
                google_changes = dict(changes)
                if "title" in google_changes:
                    google_changes["summary"] = google_changes.pop("title")
                return client.update_event(event_id, etag, google_changes, **options)
        else:
            if wx.MessageBox(
                "Outlook may send meeting updates or cancellation messages to attendees. "
                "Continue with this change?",
                "Outlook attendee notifications",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            ) != wx.YES:
                return

            def change():
                if delete:
                    return client.delete_event(snapshot, confirmed_preview=True,
                                               confirmed_cancellation=True)
                return client.update_event(snapshot, subject=changes.get("title"),
                                           start=changes.get("start"), end=changes.get("end"),
                                           confirmed_preview=True, confirmed_invitations=True)

        self._submit_remote(source, change, lambda _: self._remote_changed())

    def _remote_changed(self):
        self.refresh_agenda()
        self._set_status("Remote event changed. Calendars are refreshing.", speak=True)


def _validate_initial_source(initial_source):
    if initial_source not in ("Local", "iCloud", "Combined"):
        raise ValueError("Choose Local, iCloud, or Combined.")


class CalendarPanel(_CalendarContent, wx.lib.scrolledpanel.ScrolledPanel):
    """Embeddable calendar; the host owns navigation, store and panel lifetime."""

    def __init__(self, parent, store, data_dir=None, meeting_database=None,
                 initial_source="Local"):
        _validate_initial_source(initial_source)
        super().__init__(parent)
        self._init_calendar(parent, store, data_dir, meeting_database, initial_source,
                            dialog=False)
        self.SetupScrolling(scroll_x=False)


class CalendarDialog(_CalendarContent, wx.Dialog):
    def __init__(self, parent, store, *, data_dir=None, meeting_database=None,
                 initial_source="Local", initial_date=None):
        _validate_initial_source(initial_source)
        super().__init__(parent, title="Calendar", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self._init_calendar(parent, store, data_dir, meeting_database, initial_source,
                            dialog=True, initial_date=initial_date)


def _open_event_editor(parent, store, meeting):
    """Create a local event, optionally prefilled from a meeting; never opens the link."""
    from .calendar_event_editor import EventEditorDialog

    date_format = for_window(parent)
    with EventEditorDialog(parent, store, date_format, meeting=meeting,
                           initial_date=date.today()) as dialog:
        result = dialog.ShowModal()
        saved = (dialog.saved_id, dialog.saved_date, dialog.saved_values)
    if result == wx.ID_OK and saved[0] is not None:
        panels = getattr(parent, "view_panels", None)
        panel = panels.get("events") if isinstance(panels, dict) else None
        if isinstance(panel, _CalendarContent) and not panel._closed:
            try:
                panel.refresh_agenda()
            except (ValueError, sqlite3.Error, OSError):
                pass
        announce(_saved_message(date_format, saved[1], saved[2]), None, delay_ms=150)
    return result


def open_calendar(parent, database_path, meeting=None, initial_source="Local", *, quick=False):
    """Open the calendar; with ``quick`` or a meeting, open only the event editor.

    ``meeting`` uses name/url (or title/meeting_link) to prefill an unsaved local event.
    """
    try:
        if initial_source not in ("Local", "iCloud", "Combined"):
            raise ValueError("Choose Local, iCloud, or Combined.")
        if meeting is not None:
            validate_meeting_link(meeting.get("url", meeting.get("meeting_link", "")))
            if not isinstance(meeting.get("name", meeting.get("title", "")), str):
                raise ValueError("The selected meeting needs a text title.")
        store = CalendarStore(database_path)
    except (ValueError, sqlite3.Error, OSError) as exc:
        wx.MessageBox(str(exc), "Could not open calendar", wx.OK | wx.ICON_ERROR, parent)
        return wx.ID_CANCEL
    try:
        if quick or meeting is not None:
            return _open_event_editor(parent, store, meeting)
        with CalendarDialog(parent, store, data_dir=Path(database_path).parent,
                            meeting_database=database_path,
                            initial_source=initial_source) as dialog:
            return dialog.ShowModal()
    finally:
        store.close()
