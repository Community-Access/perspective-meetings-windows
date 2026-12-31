"""Standalone, explicitly authorized Google Calendar beta."""

import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from threading import Event
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import wx
import wx.lib.scrolledpanel

from .context_help import bind_context_help
from .google_auth import GoogleAuthError, GooglePermissionsError
from .google_calendar import (
    GoogleCalendar,
    GoogleCalendarError,
    GoogleConflict,
    GoogleUnsupportedEvent,
    GoogleWriteUncertain,
)
from .google_shared_account import SharedGoogleAccount
from .google_ui import _event_details, _range, _text, _time_label

_WRITABLE = frozenset({"owner", "writer", "writerWithoutPrivateAccess"})
_DESCRIPTION_LIMIT = 10000
_EVENT_TEXT_LIMIT = 10000
_MARKUP = re.compile(r"<[^>]*>|&(?:#[0-9]+|#x[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]+);")
_EMAIL = re.compile(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+")
_VISIBILITY_OPTIONS = (("Use calendar default", "default"), ("Public", "public"),
                       ("Private", "private"), ("Confidential", "confidential"))
_TRANSPARENCY_OPTIONS = (("Busy (opaque)", "opaque"), ("Free (transparent)", "transparent"))
_COLOR_OPTIONS = (
    ("Use calendar default", "default"), ("Lavender", "1"), ("Sage", "2"),
    ("Grape", "3"), ("Flamingo", "4"), ("Banana", "5"), ("Tangerine", "6"),
    ("Peacock", "7"), ("Graphite", "8"), ("Blueberry", "9"), ("Basil", "10"),
    ("Tomato", "11"),
)
_RECURRENCE_OPTIONS = (
    ("Does not repeat", "none"), ("Daily", "daily"), ("Weekly", "weekly"),
    ("Monthly", "monthly"), ("Yearly", "yearly"),
)
_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_MAX_SERIES_DETAILS = 50
_GUEST_DEFAULTS = {
    "guestsCanInviteOthers": True,
    "guestsCanModify": False,
    "guestsCanSeeOtherGuests": True,
    "anyoneCanAddSelf": False,
}
_NOTICE = (
    "Use a synthetic test calendar and test data, not important events. "
    "Opening this window automatically connects to the saved Google account and loads "
    "events for the selected date range. No changes are made without a separate confirmation. "
    "Google grants read access to events across accessible calendars and write access "
    "across calendars you can edit, not just the selected calendar. No local calendar "
    "is synced. Event data is held in memory, "
    "not saved for offline use. Configure Google Calendar editing access in "
    "File > Preferences > Accounts before opening this window. No links are opened."
)
_GUEST_NOTICE = (
    "This may add, remove, or otherwise affect guests and shared calendars. Google may send notifications "
    "even when sendUpdates is set to none. "
    "Check the account and calendar carefully; use test data."
)


def _when(value):
    """Validate an ISO all-day date or an RFC3339 instant with an explicit offset."""
    value = value.strip()
    try:
        day = date.fromisoformat(value)
        if day.isoformat() != value:
            raise ValueError()
        return {"date": value}, day
    except ValueError:
        pass
    try:
        if (len(value) > 64 or not re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)", value
        )):
            raise ValueError()
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError()
        return {"dateTime": value}, instant
    except (ValueError, OverflowError):
        raise ValueError("Use YYYY-MM-DD or an ISO date/time with an explicit UTC offset.") from None


def _changes(title, start, end, original=None):
    title = title.strip()
    if len(title) > 1000 or (
            not title and (original is None or original.get("summary") not in (None, ""))):
        raise ValueError("Enter a title of 1 to 1000 characters.")
    start_value, first = _when(start)
    end_value, last = _when(end)
    if type(first) is not type(last) or last <= first:
        raise ValueError("Start and end must both be dates or both times, with end after start.")
    changes = {"start": start_value, "end": end_value}
    if title:
        changes["summary"] = title
    if original is not None:
        # Preserve provider timeZone fields and avoid rewriting unchanged values.
        changes = {key: value for key, value in changes.items()
                   if (value != (original.get(key) or "").strip() if key == "summary" else
                       value.get("date", value.get("dateTime")) !=
                       (original.get(key) or {}).get("date", (original.get(key) or {}).get("dateTime")))}
        for key in ("start", "end"):
            if key not in changes:
                continue
            previous = original.get(key) or {}
            if ("dateTime" in previous) != ("dateTime" in changes[key]):
                raise ValueError("Changing between timed and all-day events must be done in Google Calendar.")
            if "dateTime" in changes[key] and "timeZone" in previous:
                zone_name = previous["timeZone"]
                if not isinstance(zone_name, str) or not 1 <= len(zone_name) <= 128:
                    raise ValueError("The original time zone cannot be preserved safely.")
                try:
                    zone = ZoneInfo(zone_name)
                    instant = datetime.fromisoformat(changes[key]["dateTime"].replace("Z", "+00:00"))
                    if instant.astimezone(zone).utcoffset() != instant.utcoffset():
                        raise ValueError()
                except (ValueError, KeyError, OSError, OverflowError, ZoneInfoNotFoundError):
                    raise ValueError(
                        "The new time offset must match the original Google time zone; "
                        "otherwise edit the event in Google Calendar."
                    ) from None
                changes[key]["timeZone"] = zone_name
    return changes


def _editable(event):
    return (isinstance(event.get("id"), str) and bool(event["id"])
            and isinstance(event.get("etag"), str) and bool(event["etag"])
            and (event.get("summary") is None or
                 (isinstance(event["summary"], str)
                  and _text(event["summary"], 1000) == event["summary"]))
            and (not event.get("recurrence") or isinstance(event.get("recurrence"), list))
            and not event.get("recurringEventId")
            and not event.get("originalStartTime") and event.get("status") != "cancelled"
            and event.get("eventType", "default") == "default"
            and all(isinstance(event.get(key), dict)
                    and isinstance(event[key].get("date", event[key].get("dateTime")), str)
                    for key in ("start", "end")))


def _plain_description(value):
    """Only offer editing when a native text box can safely represent the content."""
    return (isinstance(value, str) and len(value) <= _DESCRIPTION_LIMIT
            and not _MARKUP.search(value)
            and all(ch in "\r\n\t" or unicodedata.category(ch) not in {"Cc", "Cf", "Cs"}
                    for ch in value))


def _event_text(value):
    return (isinstance(value, str) and len(value) <= _EVENT_TEXT_LIMIT
            and all(ch in "\r\n\t" or unicodedata.category(ch) not in {"Cc", "Cf", "Cs"}
                    for ch in value))


def _attendee_emails(value):
    if not isinstance(value, str):
        raise TypeError("Enter one guest email address per line.")
    emails = [line.strip() for line in value.splitlines() if line.strip()]
    if (len(emails) > 2000 or any(len(email) > 320 or not _EMAIL.fullmatch(email)
                                  for email in emails)
            or len({email.casefold() for email in emails}) != len(emails)):
        raise ValueError("Enter unique, valid guest email addresses, one per line.")
    return emails


def _reminder_overrides(value):
    if not isinstance(value, str) or not value.strip():
        return []
    result = []
    for item in value.split(","):
        match = re.fullmatch(r"\s*(popup|email)\s*:\s*(\d{1,5})\s*", item, re.IGNORECASE)
        if not match:
            raise ValueError("Use reminders such as popup:10,email:30, up to five reminders.")
        minutes = int(match.group(2))
        if minutes > 40320:
            raise ValueError("Reminder times must be from 0 to 40320 minutes before the event.")
        result.append({"method": match.group(1).lower(), "minutes": minutes})
    if len(result) > 5:
        raise ValueError("Google Calendar allows up to five custom reminders.")
    return result


def _weekdays(value):
    if not isinstance(value, str) or not value.strip():
        return []
    days = [item.strip().upper() for item in value.split(",")]
    if (len(days) > 7 or any(day not in _WEEKDAYS for day in days)
            or len(set(days)) != len(days)):
        raise ValueError("Use unique weekday codes such as MO,WE,FR.")
    return days


def _event_option_changes(original, values):
    """Return only selected event-field edits, leaving unsupported data untouched."""
    changes = {}
    if "location" in values and values["location"] != (original or {}).get("location", ""):
        changes["location"] = values["location"]

    for key in ("colorId", "visibility", "transparency"):
        if key not in values:
            continue
        selected = values.get(key)
        if selected == "__unchanged__":
            continue
        defaults = {"colorId": "default", "visibility": "default", "transparency": "opaque"}
        old = (original or {}).get(key, defaults[key])
        if selected != old and not (original is None and key == "colorId" and selected == "default"):
            changes[key] = None if key == "colorId" and selected == "default" else selected

    for key, default in _GUEST_DEFAULTS.items():
        if key not in values:
            continue
        selected = values.get(key)
        old = (original or {}).get(key, default)
        if selected != old:
            changes[key] = selected

    if "attendees" in values:
        emails = _attendee_emails(values["attendees"])
        if (original or {}).get("attendeesOmitted"):
            raise ValueError("Google omitted part of the guest list; change guests in Google Calendar.")
        baseline = (original or {}).get("attendees", [])
        if not isinstance(baseline, list):
            raise ValueError("Google returned unsupported guest data; edit guests in Google Calendar.")
        old_emails = []
        for person in baseline:
            if (not isinstance(person, dict) or not isinstance(person.get("email"), str)
                    or not _EMAIL.fullmatch(person["email"])):
                raise ValueError("Google returned unsupported guest data; edit guests in Google Calendar.")
            old_emails.append(person["email"])
        requested = {email.casefold() for email in emails}
        mandatory = {person["email"].casefold() for person in baseline
                     if person.get("organizer") or person.get("self")}
        if not mandatory <= requested:
            raise ValueError("The organizer and signed-in attendee cannot be removed here.")
        if [email.casefold() for email in emails] != [email.casefold() for email in old_emails]:
            changes["attendees"] = emails

    if "reminders" in values:
        use_default = values["reminders"]["useDefault"]
        if use_default:
            new_reminders = {"useDefault": True}
        else:
            new_reminders = {"useDefault": False,
                             "overrides": _reminder_overrides(values["reminders"]["overrides"])}
        old = (original or {}).get("reminders", {"useDefault": True})
        if isinstance(old, dict) and old.get("useDefault", True) is True:
            old = {"useDefault": True}
        elif isinstance(old, dict) and old.get("useDefault") is False:
            old = {"useDefault": False, "overrides": old.get("overrides", [])}
        if old != new_reminders:
            changes["reminders"] = new_reminders

    if "recurrence" in values and values["recurrence"] != "__unchanged__":
        selected = values["recurrence"]
        if selected == "none":
            existing = (original or {}).get("recurrence")
            if existing:
                try:
                    GoogleCalendar._recurrence_spec(existing)
                except ValueError:
                    raise ValueError(
                        "This recurrence has extra Google Calendar details and is preserved unchanged."
                    ) from None
                changes["recurrence"] = []
        else:
            recurrence = GoogleCalendar._recurrence_rule(selected)
            old = (original or {}).get("recurrence")
            try:
                old_spec = GoogleCalendar._recurrence_spec(old) if old else None
            except ValueError:
                raise ValueError(
                    "This recurrence has extra Google Calendar details and is preserved unchanged."
                ) from None
            if old_spec != GoogleCalendar._recurrence_spec(recurrence):
                changes["recurrence"] = recurrence
    return changes


def event_changes_from_snapshot(event, values):
    """Build a safe PATCH from a complete event snapshot and selected form values.

    Required keys are ``title``, ``start``, and ``end``. Optional ``description``
    and native Google event properties are included only when changed. This
    helper performs no network or UI operations and is reusable by other agenda
    views; pass the unmodified provider event snapshot as ``event``.
    """
    allowed = {
        "title", "start", "end", "description", "location", "colorId",
        "visibility", "transparency", "guestsCanInviteOthers", "guestsCanModify",
        "guestsCanSeeOtherGuests", "anyoneCanAddSelf", "attendees", "reminders",
        "recurrence",
    }
    if (event is not None and not isinstance(event, dict)) or not isinstance(values, dict) or set(values) - allowed:
        raise ValueError("The event edit contains unsupported fields.")
    changes = _changes(values.get("title", ""), values.get("start", ""),
                       values.get("end", ""), event)
    if "description" in values:
        description = values["description"]
        if not _plain_description(description):
            raise ValueError(
                "Use plain text or a link up to 10000 characters; edit rich or complex descriptions in Google Calendar."
            )
        old_description = (event or {}).get("description", "") or ""
        if description != old_description and event is not None and not _plain_description(old_description):
            raise ValueError(
                "The existing description is complex and must be preserved unchanged in Google Calendar."
            )
        if (description != old_description
                and (description or event is not None)):
            changes["description"] = description
    changes.update(_event_option_changes(event, values))
    if changes:
        GoogleCalendar._check_changes(changes)
    return changes


class GoogleWriteConfirmation(wx.Dialog):
    """A scrollable full change summary with a default-No confirmation."""

    def __init__(self, parent, message, operation):
        super().__init__(parent, title="Confirm Google " + operation,
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Review the complete change before confirming:"),
                 0, wx.ALL, 8)
        self.summary = wx.TextCtrl(self, value=message, style=wx.TE_MULTILINE | wx.TE_READONLY)
        root.Add(self.summary, 1, wx.ALL | wx.EXPAND, 8)
        buttons = self.CreateStdDialogButtonSizer(wx.YES | wx.NO)
        root.Add(buttons, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((680, 460)))
        self.SetMinSize(self.FromDIP((400, 250)))
        # Keep the dialog's own buttons rather than looking them up by ID, so an
        # ID-based search can never land on a same-ID button in another window
        # (the folder-sync conflict dialog once disabled its parent's Close).
        self.yes_button = buttons.GetAffirmativeButton()
        self.no_button = buttons.GetNegativeButton()
        no_button = self.no_button
        no_button.SetDefault()
        self.SetDefaultItem(no_button)
        no_button.SetFocus()
        self.Bind(wx.EVT_BUTTON, lambda event: self.EndModal(wx.ID_YES), id=wx.ID_YES)
        self.Bind(wx.EVT_BUTTON, lambda event: self.EndModal(wx.ID_NO), id=wx.ID_NO)
        self.Bind(wx.EVT_SHOW, self._on_show)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        # _on_key passes F1 on, and this handler passes every other key on.
        bind_context_help(self, {
            self.summary: "Everything this change will do in Google Calendar, as read-only "
                          "text. Read it before choosing Yes.",
            self.yes_button: "Send this change to Google Calendar now. Guests may be affected.",
            self.no_button: "Do not send the change; Google is not contacted. This is the "
                            "default, so Enter chooses No unless Yes has focus.",
        }, "Confirm one change to Google Calendar before it is sent.",
            title="Confirm Google Change Help")

    def _on_show(self, event):
        if event.IsShown():
            wx.CallAfter(self._set_no_default)
        event.Skip()

    def _on_key(self, event):
        if (event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                and event.GetModifiers() == wx.MOD_NONE):
            answer = (wx.ID_YES if wx.Window.FindFocus() is self.yes_button
                      else wx.ID_NO)
            self.EndModal(answer)
        else:
            event.Skip()

    def _set_no_default(self):
        if self and not self.IsBeingDeleted():
            no_button = self.no_button
            if no_button:
                no_button.SetDefault()
                self.SetDefaultItem(no_button)
                no_button.SetFocus()


def _confirm_write(parent, message, operation):
    with GoogleWriteConfirmation(parent, message, operation) as dialog:
        return dialog.ShowModal() == wx.ID_YES


class GoogleBetaService:
    """Blocking operations; the dialog runs all methods on its worker."""

    def __init__(self, data_dir):
        self.account = SharedGoogleAccount(data_dir)
        self.omitted_series = 0

    def connect(self, cancel):
        auth = self.account.restore("calendar_write")
        return auth, GoogleCalendar(auth, "primary", two_way_enabled=True,
                                    cancel_event=cancel).list_calendars()

    def events(self, auth, calendar_id, start, end, cancel):
        client = GoogleCalendar(auth, calendar_id, two_way_enabled=True, cancel_event=cancel)
        occurrences = client.occurrences(start, end)
        series_ids = tuple(dict.fromkeys(
            event.get("recurringEventId") for event in occurrences
            if isinstance(event.get("recurringEventId"), str) and event["recurringEventId"]
        ))
        masters = []
        omitted = max(0, len(series_ids) - _MAX_SERIES_DETAILS)
        for series_id in series_ids[:_MAX_SERIES_DETAILS]:
            try:
                master = client.get_event(series_id)
            except GoogleCalendarError:
                omitted += 1
                continue
            if (master.get("id") == series_id and master.get("recurrence")
                    and not master.get("recurringEventId")
                    and not master.get("originalStartTime") and _editable(master)):
                masters.append(master)
            else:
                omitted += 1
        self.omitted_series = omitted
        return tuple(occurrences) + tuple(masters)

    def write(self, auth, calendar_id, operation, event, changes, cancel):
        client = GoogleCalendar(auth, calendar_id, two_way_enabled=True, cancel_event=cancel)
        options = {"confirmed": True, "notifications_confirmed": True, "send_updates": "none"}
        if operation == "create":
            return client.create_event(changes, **options)
        if operation == "edit":
            return client.update_event(event["id"], event["etag"], changes, **options)
        if operation == "delete":
            return client.delete_event(event["id"], event["etag"], delete_confirmed=True, **options)
        raise ValueError("Unknown operation.")

class GoogleBetaDialog(wx.Dialog):
    def __init__(self, parent, data_dir, *, service=None, expected_destination=None):
        super().__init__(parent, title="Google Calendar",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.service = service or GoogleBetaService(data_dir)
        self.expected_destination = expected_destination
        self.auth = None
        self.calendars = self.events = ()
        self._closed = False
        self._future = self._action = None
        self._cancel = Event()
        self._auto_connect_started = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="google-beta")
        self._timer = wx.Timer(self)
        self._description_supported = True
        self._description_baseline = ""
        self._description_event = None
        self._field_supported = {}
        self._choice_values = {}

        panel = wx.lib.scrolledpanel.ScrolledPanel(self)
        self.panel = panel
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(panel, label=_NOTICE)
        notice.Wrap(self.FromDIP(480))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 8)

        def field(label, value=""):
            root.Add(wx.StaticText(panel, label=label), 0, wx.LEFT | wx.RIGHT, 8)
            control = wx.TextCtrl(panel, value=value)
            root.Add(control, 0, wx.ALL | wx.EXPAND, 5)
            return control

        row = wx.BoxSizer(wx.VERTICAL)
        self.cancel_button = wx.Button(panel, label="Cancel connection")
        row.Add(self.cancel_button, 0, wx.BOTTOM, 5)
        root.Add(row, 0, wx.ALL, 5)
        root.Add(wx.StaticText(panel, label="&Calendar (name, access and ID):"), 0, wx.LEFT | wx.RIGHT, 8)
        self.calendar_choice = wx.Choice(panel)
        root.Add(self.calendar_choice, 0, wx.ALL | wx.EXPAND, 5)
        today = datetime.now(timezone.utc).date()
        self.start = field("&Browse start, UTC date inclusive (YYYY-MM-DD):", today.isoformat())
        self.end = field("Browse en&d, UTC date exclusive (YYYY-MM-DD):",
                         (today + timedelta(days=7)).isoformat())
        self.load_button = wx.Button(panel, label="&Show events")
        root.Add(self.load_button, 0, wx.ALL, 5)
        root.Add(wx.StaticText(panel, label="Google &events:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.agenda = wx.ListBox(panel, size=self.FromDIP((-1, 100)))
        root.Add(self.agenda, 1, wx.ALL | wx.EXPAND, 5)
        root.Add(wx.StaticText(panel, label="Event details (links are not opened):"), 0, wx.LEFT | wx.RIGHT, 8)
        self.details = wx.TextCtrl(panel, size=self.FromDIP((-1, 100)),
                                   style=wx.TE_MULTILINE | wx.TE_READONLY)
        root.Add(self.details, 1, wx.ALL | wx.EXPAND, 5)
        self.title = field("Event &title:")
        self.event_start = field("Event start (YYYY-MM-DD or ISO time with offset):")
        self.event_end = field("Event end (exclusive for all-day; ISO time with offset):")
        self.location = field("Event &location:")
        root.Add(wx.StaticText(panel, label="Descr&iption or meeting link (plain text):"),
                 0, wx.LEFT | wx.RIGHT, 8)
        self.description = wx.TextCtrl(panel, size=self.FromDIP((-1, 100)), style=wx.TE_MULTILINE)
        root.Add(self.description, 0, wx.ALL | wx.EXPAND, 5)
        self.description_notice = wx.StaticText(panel, label="Links are text only and are never opened.")
        self.description_notice.Wrap(self.FromDIP(480))
        root.Add(self.description_notice, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        root.Add(wx.StaticText(panel, label="Event color:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.color_choice = wx.Choice(panel)
        root.Add(self.color_choice, 0, wx.ALL | wx.EXPAND, 5)
        root.Add(wx.StaticText(panel, label="Event visibility:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.visibility_choice = wx.Choice(panel)
        root.Add(self.visibility_choice, 0, wx.ALL | wx.EXPAND, 5)
        root.Add(wx.StaticText(panel, label="Show as:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.transparency_choice = wx.Choice(panel)
        root.Add(self.transparency_choice, 0, wx.ALL | wx.EXPAND, 5)
        self._add_event_choices(self.color_choice, _COLOR_OPTIONS)
        self._add_event_choices(self.visibility_choice, _VISIBILITY_OPTIONS)
        self._add_event_choices(self.transparency_choice, _TRANSPARENCY_OPTIONS)
        root.Add(wx.StaticText(panel, label="Repeat:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.repeat_choice = wx.Choice(panel)
        root.Add(self.repeat_choice, 0, wx.ALL | wx.EXPAND, 5)
        self._add_event_choices(self.repeat_choice, _RECURRENCE_OPTIONS)
        self.repeat_interval = field("Repeat every (1 to 30):", "1")
        self.repeat_count = field("Number of occurrences (2 to 365):", "10")
        self.repeat_weekdays = field("Weekly on weekdays (optional, e.g. MO,WE,FR):")
        self.recurrence_notice = wx.StaticText(
            panel, label="Recurrence is limited to 365 occurrences. Editing a series affects the full series.")
        self.recurrence_notice.Wrap(self.FromDIP(480))
        root.Add(self.recurrence_notice, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        root.Add(wx.StaticText(panel, label="Guest permissions:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.guest_permissions = {}
        for key, label in (
            ("guestsCanInviteOthers", "Guests can invite others"),
            ("guestsCanModify", "Guests can modify the event"),
            ("guestsCanSeeOtherGuests", "Guests can see other guests"),
            ("anyoneCanAddSelf", "Anyone can add themselves"),
        ):
            control = wx.CheckBox(panel, label=label)
            self.guest_permissions[key] = control
            root.Add(control, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)

        root.Add(wx.StaticText(panel, label="Guests (one email address per line):"),
                 0, wx.LEFT | wx.RIGHT, 8)
        self.attendees = wx.TextCtrl(
            panel, size=self.FromDIP((-1, 80)), style=wx.TE_MULTILINE)
        root.Add(self.attendees, 0, wx.ALL | wx.EXPAND, 5)
        self.attendees_notice = wx.StaticText(
            panel, label="Guest changes replace the full guest list and may affect invitations.")
        self.attendees_notice.Wrap(self.FromDIP(480))
        root.Add(self.attendees_notice, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self.reminders_default = wx.CheckBox(panel, label="Use calendar default reminders")
        root.Add(self.reminders_default, 0, wx.ALL, 8)
        self.reminders = field("Custom reminders (popup:10,email:30; minutes before):")
        self.reminders_notice = wx.StaticText(
            panel, label="Up to five popup or email reminders, from 0 to 40320 minutes.")
        root.Add(self.reminders_notice, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.reminders_default.Bind(wx.EVT_CHECKBOX, self.on_reminders_default)
        row = wx.BoxSizer(wx.VERTICAL)
        self.new_button = wx.Button(panel, label="&New event")
        self.create_button = wx.Button(panel, label="C&reate...")
        self.edit_button = wx.Button(panel, label="S&ave selected event...")
        self.delete_button = wx.Button(panel, label="Delete selected e&vent...")
        for button in (self.new_button, self.create_button, self.edit_button, self.delete_button):
            row.Add(button, 0, wx.BOTTOM, 5)
        root.Add(row, 0, wx.ALL, 5)
        self.status = wx.StaticText(panel, label="Not connected.")
        self.status.Wrap(self.FromDIP(480))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 8)
        self.close_button = wx.Button(panel, wx.ID_CANCEL, label="Close")
        root.Add(self.close_button, 0, wx.ALL | wx.ALIGN_RIGHT, 5)
        panel.SetSizer(root)
        panel.SetupScrolling(scroll_x=False)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.SetSize(self.FromDIP((760, 750)))
        self.SetMinSize(self.FromDIP((600, 450)))
        self.Bind(wx.EVT_TIMER, self._on_timer, self._timer)
        for button, handler in ((self.cancel_button, self.on_cancel),
                                (self.load_button, self.on_load),
                                (self.new_button, self.on_new),
                                (self.create_button, self.on_create),
                                (self.edit_button, self.on_edit),
                                (self.delete_button, self.on_delete),
                                (self.close_button, self.on_close)):
            self.Bind(wx.EVT_BUTTON, handler, button)
        self.Bind(wx.EVT_CHOICE, self.on_calendar, self.calendar_choice)
        self.Bind(wx.EVT_CHOICE, self.on_recurrence_choice, self.repeat_choice)
        self.Bind(wx.EVT_LISTBOX, self.on_select, self.agenda)
        self.Bind(wx.EVT_TEXT, self.on_dates_changed, self.start)
        self.Bind(wx.EVT_TEXT, self.on_dates_changed, self.end)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_SHOW, self._on_show)
        bind_context_help(self, {
            self.cancel_button: "Request cancellation; a network request may still need to finish.",
            self.calendar_choice: "Select a calendar. Read-only calendars cannot be changed.",
            self.start: "Enter the inclusive UTC date for browsing.",
            self.end: "Enter the exclusive UTC date, at most 93 days after the start.",
            self.load_button: "Load occurrences without saving them locally.",
            self.agenda: "Select an event to inspect and edit it.",
            self.details: "Selected event details; links are text only.",
            self.title: "Enter the event title.",
            self.event_start: "Enter an all-day date or a time with an explicit UTC offset.",
            self.event_end: "Enter an end after the start; all-day end dates are exclusive.",
            self.description: "Enter plain text or a meeting link. Links are never opened automatically.",
            self.location: "Enter the event location. Unsupported existing text is preserved unchanged.",
            self.color_choice: "Choose an event color or keep the current value.",
            self.visibility_choice: "Choose who can see this event.",
            self.transparency_choice: "Choose whether this event blocks time as busy or free.",
            self.repeat_choice: "Choose no repeat or a bounded daily, weekly, monthly, or yearly series.",
            self.repeat_interval: "Repeat every 1 to 30 days, weeks, months, or years.",
            self.repeat_count: "Set a finite number of occurrences, from 2 to 365.",
            self.repeat_weekdays: "For weekly events, list weekday codes such as MO,WE,FR; blank follows the start day.",
            self.attendees: "One guest email per line. Editing replaces the complete guest list.",
            self.reminders_default: "Use the calendar's default reminder settings.",
            self.reminders: "Custom popup or email reminders, for example popup:10,email:30.",
            self.new_button: "Clear the event fields to prepare a new event without changing Google.",
            self.create_button: "Confirm before creating a one-off event and any selected guest invitations.",
            self.edit_button: "Confirm before changing the selected one-off event.",
            self.delete_button: "Confirm before deleting the selected one-off event.",
            self.close_button: "Close when the current operation finishes.",
            self.guest_permissions["guestsCanInviteOthers"]: (
                "Let guests invite more people to this event. Sent to Google only when you "
                "create or change the event."),
            self.guest_permissions["guestsCanModify"]: (
                "Let guests change the event's details, such as its time. Sent to Google only "
                "when you create or change the event."),
            self.guest_permissions["guestsCanSeeOtherGuests"]: (
                "Let guests see who else is invited. Clear it to keep the guest list private."),
            self.guest_permissions["anyoneCanAddSelf"]: (
                "Let anyone who has the event add themselves as a guest, without an "
                "invitation."),
        }, "Google Calendar. Press F6 to read the current status. "
           "F1 does not connect or change data.", title="Google Calendar Help")
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)
        self._set_event_fields()
        self._enable()

    def _add_event_choices(self, control, options):
        self._choice_options = getattr(self, "_choice_options", {})
        values = []
        for label, value in options:
            control.Append(label)
            values.append(value)
        self._choice_options[control] = values

    def _set_event_choice(self, control, value):
        options = {
            self.color_choice: _COLOR_OPTIONS,
            self.visibility_choice: _VISIBILITY_OPTIONS,
            self.transparency_choice: _TRANSPARENCY_OPTIONS,
            self.repeat_choice: _RECURRENCE_OPTIONS,
        }[control]
        control.Clear()
        values = []
        known = {value for _, value in options}
        if value not in known:
            control.Append("Keep current value")
            values.append("__unchanged__")
        for label, option_value in options:
            control.Append(label)
            values.append(option_value)
        self._choice_options[control] = values
        control.SetSelection(values.index(value) if value in values else 0)

    def _choice_value(self, control):
        index = control.GetSelection()
        values = self._choice_options.get(control, ())
        return values[index] if 0 <= index < len(values) else "__unchanged__"

    def _set_event_fields(self, event=None):
        event = event or {}
        self._field_supported = {}

        location = event.get("location", "")
        self._field_supported["location"] = _event_text(location)
        self.location.ChangeValue(location if self._field_supported["location"] else "")

        for control, key, default in (
            (self.color_choice, "colorId", "default"),
            (self.visibility_choice, "visibility", "default"),
            (self.transparency_choice, "transparency", "opaque"),
        ):
            self._set_event_choice(control, event.get(key, default))

        for key, control in self.guest_permissions.items():
            value = event.get(key, _GUEST_DEFAULTS[key])
            self._field_supported[key] = type(value) is bool
            control.SetValue(value if self._field_supported[key] else _GUEST_DEFAULTS[key])

        attendees = event.get("attendees", [])
        attendee_emails = []
        attendees_supported = (not event.get("attendeesOmitted")
                              and isinstance(attendees, list))
        if attendees_supported:
            for person in attendees:
                if (not isinstance(person, dict) or not isinstance(person.get("email"), str)
                        or not _EMAIL.fullmatch(person["email"])):
                    attendees_supported = False
                    break
                attendee_emails.append(person["email"])
            if len({email.casefold() for email in attendee_emails}) != len(attendee_emails):
                attendees_supported = False
        self._field_supported["attendees"] = attendees_supported
        self.attendees.ChangeValue("\n".join(attendee_emails) if attendees_supported else "")
        self.attendees_notice.SetLabel(
            "Guest changes replace the full guest list and may affect invitations."
            if attendees_supported else
            "Google omitted or returned unsupported guest data. Guests are preserved unchanged; "
            "edit them in Google Calendar.")

        reminders = event.get("reminders", {"useDefault": True})
        reminders_supported = (isinstance(reminders, dict)
                               and not set(reminders) - {"useDefault", "overrides"}
                               and type(reminders.get("useDefault", True)) is bool)
        use_default = reminders.get("useDefault", True) if isinstance(reminders, dict) else True
        overrides = reminders.get("overrides", []) if isinstance(reminders, dict) else []
        reminder_text = []
        if reminders_supported and not use_default:
            if not isinstance(overrides, list) or len(overrides) > 5:
                reminders_supported = False
            else:
                for item in overrides:
                    if (not isinstance(item, dict) or set(item) != {"method", "minutes"}
                            or item.get("method") not in {"popup", "email"}
                            or type(item.get("minutes")) is not int
                            or not 0 <= item["minutes"] <= 40320):
                        reminders_supported = False
                        break
                    reminder_text.append(f"{item['method']}:{item['minutes']}")
        self._field_supported["reminders"] = reminders_supported
        self.reminders_default.SetValue(use_default)
        self.reminders.ChangeValue(",".join(reminder_text) if reminders_supported else "")
        self._update_reminder_enabled()

        recurrence = event.get("recurrence")
        recurrence_spec = None
        recurrence_supported = recurrence is None or recurrence == []
        if not recurrence_supported:
            try:
                recurrence_spec = GoogleCalendar._recurrence_spec(recurrence)
                recurrence_supported = True
            except ValueError:
                recurrence_supported = False
        self._field_supported["recurrence"] = recurrence_supported
        if not recurrence_supported:
            self._set_event_choice(self.repeat_choice, "__unchanged__")
            self.repeat_interval.ChangeValue("")
            self.repeat_count.ChangeValue("")
            self.repeat_weekdays.ChangeValue("")
        else:
            selected = recurrence_spec["frequency"] if recurrence_spec else "none"
            self._set_event_choice(self.repeat_choice, selected)
            self.repeat_interval.ChangeValue(str(recurrence_spec["interval"] if recurrence_spec else 1))
            self.repeat_count.ChangeValue(str(recurrence_spec["count"] if recurrence_spec else 10))
            self.repeat_weekdays.ChangeValue(
                ",".join(recurrence_spec["weekdays"]) if recurrence_spec else "")
        self._update_recurrence_enabled()

    def _update_reminder_enabled(self):
        supported = self._field_supported.get("reminders", True)
        self.reminders_default.Enable(self._future is None and supported)
        self.reminders.Enable(self._future is None and supported
                              and not self.reminders_default.GetValue())
        self.reminders_notice.Enable(supported)

    def on_reminders_default(self, _event):
        self._update_reminder_enabled()

    def _update_recurrence_enabled(self):
        supported = self._field_supported.get("recurrence", True)
        frequency = self._choice_value(self.repeat_choice)
        editable = self._future is None and supported
        self.repeat_choice.Enable(editable)
        repeating = editable and frequency not in {"none", "__unchanged__"}
        self.repeat_interval.Enable(repeating)
        self.repeat_count.Enable(repeating)
        self.repeat_weekdays.Enable(repeating and frequency == "weekly")
        self.recurrence_notice.Enable(supported)

    def on_recurrence_choice(self, _event):
        self._update_recurrence_enabled()

    def _event_option_values(self, *, create=False):
        values = {}
        if self._field_supported.get("location", True):
            values["location"] = self.location.GetValue()
        values["colorId"] = self._choice_value(self.color_choice)
        values["visibility"] = self._choice_value(self.visibility_choice)
        values["transparency"] = self._choice_value(self.transparency_choice)
        values.update({key: control.GetValue() for key, control in self.guest_permissions.items()
                       if self._field_supported.get(key, True)})
        if self._field_supported.get("attendees", True):
            values["attendees"] = self.attendees.GetValue()
        if self._field_supported.get("reminders", True):
            values["reminders"] = {
                "useDefault": self.reminders_default.GetValue(),
                "overrides": self.reminders.GetValue(),
            }
        if self._field_supported.get("recurrence", True):
            frequency = self._choice_value(self.repeat_choice)
            if frequency == "none" or frequency == "__unchanged__":
                values["recurrence"] = frequency
            else:
                try:
                    interval = int(self.repeat_interval.GetValue())
                    count = int(self.repeat_count.GetValue())
                except ValueError:
                    raise ValueError("Use a repeat interval from 1 to 30 and count from 2 to 365.") from None
                values["recurrence"] = {
                    "frequency": frequency,
                    "interval": interval,
                    "count": count,
                    "weekdays": _weekdays(self.repeat_weekdays.GetValue())
                    if frequency == "weekly" else [],
                }
        return values

    def on_key(self, event):
        if event.GetKeyCode() == wx.WXK_F6 and event.GetModifiers() == wx.MOD_NONE:
            wx.MessageBox(self.status.GetLabel(), "Google Calendar status", wx.OK, self)
        else:
            event.Skip()

    def _selected(self):
        index = self.agenda.GetSelection()
        return self.events[index] if 0 <= index < len(self.events) else None

    def _calendar(self):
        index = self.calendar_choice.GetSelection()
        return self.calendars[index] if 0 <= index < len(self.calendars) else None

    def _enable(self):
        idle = self._future is None
        calendar = self._calendar()
        writable = bool(calendar and calendar.get("accessRole") in _WRITABLE)
        selected = self._selected()
        self.cancel_button.Enable(not idle and self._action == "connect" and not self._cancel.is_set())
        self.calendar_choice.Enable(idle and bool(self.calendars))
        for control in (self.start, self.end, self.agenda, self.details,
                        self.title, self.event_start, self.event_end):
            control.Enable(idle)
        self.description.Enable(idle and self._description_supported)
        self.location.Enable(idle and self._field_supported.get("location", True))
        for control in (self.color_choice, self.visibility_choice, self.transparency_choice):
            control.Enable(idle)
        for key, control in self.guest_permissions.items():
            control.Enable(idle and self._field_supported.get(key, True))
        self.attendees.Enable(idle and self._field_supported.get("attendees", True))
        self._update_reminder_enabled()
        self._update_recurrence_enabled()
        self.new_button.Enable(idle and self.auth is not None and writable)
        self.load_button.Enable(idle and self.auth is not None and calendar is not None)
        self.create_button.Enable(idle and self.auth is not None and writable)
        editable = selected is not None and _editable(selected)
        self.edit_button.Enable(idle and self.auth is not None and writable and editable)
        self.delete_button.Enable(
            idle and self.auth is not None and writable and editable
            and not bool(selected and selected.get("recurrence")))
        self.close_button.Enable(idle)

    def _start(self, action, function, *args):
        if self._closed or self._future is not None:
            return
        self._cancel.clear()
        try:
            self._future = self._executor.submit(function, *args, self._cancel)
        except RuntimeError:
            self.status.SetLabel("Could not start the operation.")
            return
        self._action = action
        self.status.SetLabel("Working in the background. Please wait before closing.")
        self._enable()
        self._timer.Start(100)

    def on_connect(self, _event):
        self._start("connect", self.service.connect)

    def _on_show(self, event):
        if event.IsShown() and not self._auto_connect_started:
            self._auto_connect_started = True
            wx.CallAfter(self._auto_connect)
        event.Skip()

    def _auto_connect(self):
        if not self._closed and self._future is None:
            self.on_connect(None)

    def on_cancel(self, _event):
        if self._action == "connect":
            self._cancel.set()
            self.status.SetLabel("Cancellation requested. Waiting for connection to finish.")
            self._enable()

    def on_load(self, _event):
        calendar = self._calendar()
        if self.auth is None or calendar is None:
            return
        try:
            start, end = _range(self.start.GetValue(), self.end.GetValue())
        except ValueError as error:
            self.status.SetLabel(str(error))
            return
        self._start("load", self.service.events, self.auth, calendar["id"], start, end)

    def _clear_events(self):
        self.events = ()
        self.agenda.Clear()
        self.details.Clear()
        self._reset_description()
        self._set_event_fields()

    def _reset_description(self):
        self.description.ChangeValue("")
        self._description_baseline = self.description.GetValue()
        self._description_event = None
        self._description_supported = True
        self.description_notice.SetLabel("Links are text only and are never opened.")

    def on_calendar(self, _event):
        self._clear_events()
        self.status.SetLabel("Calendar changed. Choose Show events.")
        self._enable()

    def on_dates_changed(self, _event):
        self._clear_events()
        self.status.SetLabel("Date range changed. Choose Show events.")
        self._enable()

    def on_select(self, _event):
        event = self._selected()
        if event:
            self.details.SetValue(_event_details(event))
            self.title.ChangeValue(_text(event.get("summary"), 1000))
            for control, key in ((self.event_start, "start"), (self.event_end, "end")):
                value = event.get(key)
                control.ChangeValue(_text(value.get("date", value.get("dateTime")), 128)
                                    if isinstance(value, dict) else "")
            description = event.get("description", "")
            self._description_supported = _plain_description(description)
            self._description_event = (event.get("id"), event.get("etag"))
            self.description.ChangeValue(description if self._description_supported else "")
            self._description_baseline = self.description.GetValue()
            self.description_notice.SetLabel(
                "Links are text only and are never opened." if self._description_supported else
                "Description is complex or too large to edit here. It will be preserved exactly; "
                "use Google Calendar to change it.")
            self._set_event_fields(event)
        self._enable()

    def on_new(self, _event):
        index = self.agenda.GetSelection()
        if index != wx.NOT_FOUND:
            self.agenda.Deselect(index)
        for control in (self.title, self.event_start, self.event_end):
            control.ChangeValue("")
        self.details.Clear()
        self._reset_description()
        self._set_event_fields()
        self.status.SetLabel("Enter a new event. Nothing has been sent to Google.")
        self._enable()
        self.title.SetFocus()

    def _write(self, operation):
        calendar, event = self._calendar(), self._selected()
        if (self._future is not None or self.auth is None or not calendar
                or calendar.get("accessRole") not in _WRITABLE):
            return
        if operation != "create" and (event is None or not _editable(event)):
            self.status.SetLabel("Select an editable event or recurring series; use Google for special events.")
            return
        if operation == "delete" and event.get("recurrence"):
            self.status.SetLabel("Delete a recurring series in Google Calendar to review its full impact.")
            return
        changes = {}
        if operation != "delete":
            if operation == "edit" and self._description_event != (event.get("id"), event.get("etag")):
                self.status.SetLabel("Select the event again before editing.")
                return
            if operation == "create" and not self._description_supported:
                self.status.SetLabel("Choose New event before entering its description.")
                return
            try:
                values = {
                    "title": self.title.GetValue(),
                    "start": self.event_start.GetValue(),
                    "end": self.event_end.GetValue(),
                }
                description = self.description.GetValue()
                if (operation == "create" or
                        (self._description_supported and description != self._description_baseline)):
                    if not _plain_description(description):
                        raise ValueError("Use plain text or a link up to 10000 characters; "
                                         "edit rich or complex descriptions in Google Calendar.")
                    values["description"] = description
                values.update(self._event_option_values(create=operation == "create"))
                changes = event_changes_from_snapshot(
                    event if operation == "edit" else None, values)
            except ValueError as error:
                self.status.SetLabel(str(error))
                return
            if not changes:
                self.status.SetLabel("No event changes to save.")
                return
        name = _text(calendar.get("summary"), 200) or "(Unnamed calendar)"
        calendar_id = _text(calendar["id"], 1024)
        current = _text(event.get("summary"), 300) if event else ""
        effect = (f"Create: {changes.get('summary')}" if operation == "create" else
                  f"{'Change' if operation == 'edit' else 'Delete'}: {current or '(No title)'}")
        if operation == "edit":
            effect += "\nFields to change: " + ", ".join(changes)
            if event.get("recurrence"):
                effect += "\nScope: the entire recurring series, including future occurrences."
        if operation != "delete":
            effect += (f"\nTitle: {self.title.GetValue().strip()}\n"
                       f"Start: {self.event_start.GetValue().strip()}\n"
                       f"End: {self.event_end.GetValue().strip()}")
        if "description" in changes:
            effect += "\n\nNew description (complete):\n" + (changes["description"] or "(empty)")
        elif operation == "edit":
            effect += "\nDescription: unchanged."
        if "location" in changes:
            effect += "\nLocation: " + changes["location"]
        if "colorId" in changes:
            effect += "\nColor: " + ("Use calendar default" if changes["colorId"] is None
                                    else changes["colorId"])
        if "visibility" in changes:
            effect += "\nVisibility: " + changes["visibility"]
        if "transparency" in changes:
            effect += "\nShow as: " + ("Free" if changes["transparency"] == "transparent" else "Busy")
        for key in _GUEST_DEFAULTS:
            if key in changes:
                effect += f"\n{key}: {'Yes' if changes[key] else 'No'}"
        if "attendees" in changes:
            effect += "\nComplete guest list:\n" + (
                "\n".join(changes["attendees"]) if changes["attendees"] else "(No guests)")
        if "reminders" in changes:
            reminder = changes["reminders"]
            if reminder["useDefault"]:
                effect += "\nReminders: use calendar defaults."
            else:
                formatted = ", ".join(f"{item['method']} at {item['minutes']} minutes before"
                                      for item in reminder["overrides"])
                effect += "\nReminders: " + (formatted or "none")
        if "recurrence" in changes:
            if not changes["recurrence"]:
                effect += "\nRepeat: no longer recurring."
            else:
                recurrence = GoogleCalendar._recurrence_spec(changes["recurrence"])
                unit = {
                    "daily": "day", "weekly": "week", "monthly": "month", "yearly": "year",
                }[recurrence["frequency"]]
                plural = "" if recurrence["interval"] == 1 else "s"
                effect += (f"\nRepeat: every {recurrence['interval']} {unit}{plural} "
                           f"for {recurrence['count']} occurrences")
                if recurrence["weekdays"]:
                    effect += " on " + ", ".join(recurrence["weekdays"])
        if not _confirm_write(self,
            f"{effect}\n\nCalendar: {name}\nCalendar ID: {calendar_id}\n"
            "Google account: the account you selected during sign-in.\n\n"
            + _GUEST_NOTICE + "\n\nRequest this change with guest updates set to none?",
            operation):
            return
        self._start(operation, self.service.write, self.auth, calendar["id"], operation,
                    dict(event) if event else None, changes)

    def on_create(self, _event):
        self._write("create")

    def on_edit(self, _event):
        self._write("edit")

    def on_delete(self, _event):
        self._write("delete")

    def _on_timer(self, _event):
        if self._closed or self._future is None or not self._future.done():
            return
        self._timer.Stop()
        future, action = self._future, self._action
        self._future = self._action = None
        if action == "connect" and self._cancel.is_set():
            self.status.SetLabel("Connection cancelled.")
            self._enable()
            return
        try:
            result = future.result()
        except GoogleWriteUncertain as error:
            self._clear_events()
            message = ("The write may have succeeded. Do not retry until you inspect the "
                       "selected calendar in Google Calendar and compare the event.")
            if getattr(error, "event_id", None):
                message += "\nCreated event identifier for investigation: " + error.event_id
            wx.MessageBox(message, "Google write outcome unknown", wx.OK | wx.ICON_WARNING, self)
            self.status.SetLabel("Write outcome unknown. Inspect Google Calendar before retrying.")
        except GoogleConflict:
            self._clear_events()
            self.status.SetLabel("The event changed or is no longer available. Reload and review it.")
        except GoogleUnsupportedEvent:
            self._clear_events()
            self.status.SetLabel("This event cannot be changed here. Use Google Calendar instead.")
        except GooglePermissionsError:
            if action in ("create", "edit", "delete"):
                self._clear_events()
            self.status.SetLabel("Calendar editing permission is unavailable. Configure it in Preferences Accounts.")
        except GoogleAuthError:
            if action in ("create", "edit", "delete"):
                self._clear_events()
            self.status.SetLabel("Google account unavailable. Check Preferences Accounts and your connection.")
        except (GoogleCalendarError, OSError, ValueError):
            if action in ("create", "edit", "delete"):
                self._clear_events()
                self.status.SetLabel("The operation failed. Reload and inspect Google before retrying.")
            else:
                self.status.SetLabel(
                    "Google operation failed. Check sign-in, permissions, connection, "
                    "and whether optional Google support is installed."
                )
        else:
            if action == "connect":
                self.auth, self.calendars = result
                self.calendar_choice.Clear()
                if self.expected_destination is not None:
                    expected_account, expected_calendar = self.expected_destination
                    try:
                        matched_account = self.auth.account_subject() == expected_account
                    except (AttributeError, GoogleAuthError, ValueError):
                        matched_account = False
                    if not matched_account:
                        self.auth = None
                        self.calendars = ()
                        self.status.SetLabel(
                            "The default Google account is unavailable or changed; no event was created.")
                        self._enable()
                        return
                for item in self.calendars:
                    self.calendar_choice.Append(
                        f"{_text(item.get('summary'), 200) or '(Unnamed calendar)'} — "
                        f"{_text(item.get('accessRole'), 60)} — ID: {_text(item.get('id'), 300)}")
                if self.calendars:
                    if self.expected_destination is not None:
                        selected = next((index for index, item in enumerate(self.calendars)
                                         if item.get("id") == expected_calendar), None)
                        if selected is None:
                            self.status.SetLabel(
                                "The default Google calendar is unavailable; no event was created.")
                            self._enable()
                            return
                        self.calendar_choice.SetSelection(selected)
                        self.status.SetLabel("Connected to the default Google calendar.")
                        self._enable()
                        return
                    primary = next((index for index, item in enumerate(self.calendars)
                                    if item.get("primary") is True or item.get("id") == "primary"), None)
                    writable = next((index for index, item in enumerate(self.calendars)
                                     if item.get("accessRole") in _WRITABLE), None)
                    selected = primary if primary is not None and (
                        self.calendars[primary].get("accessRole") in _WRITABLE
                    ) else writable if writable is not None else primary if primary is not None else 0
                    self.calendar_choice.SetSelection(selected)
                    if self._auto_connect_started:
                        self.status.SetLabel("Connected. Loading events for the selected date range.")
                        self.on_load(None)
                    else:
                        self.status.SetLabel("Connected. Choose a calendar and show events.")
                else:
                    self.status.SetLabel("Connected, but no accessible calendars were found.")
            elif action == "load":
                self._clear_events()
                self.events = tuple(result)
                for event in self.events:
                    summary = _text(event.get("summary"), 300) or "(No title)"
                    if event.get("recurrence"):
                        summary = "Recurring series: " + summary
                    self.agenda.Append(f"{_time_label(event.get('start'))} — "
                                       f"{summary}")
                omitted = getattr(self.service, "omitted_series", 0)
                status = f"Loaded {len(self.events)} events."
                if omitted:
                    status += (
                        f" Series details were unavailable for {omitted} series; "
                        "their displayed occurrences remain read-only."
                    )
                self.status.SetLabel(status)
            else:
                self._clear_events()
                self.status.SetLabel("Google change completed. Choose Show events to reload.")
        self._enable()

    def on_close(self, event):
        if self._closed:
            return
        if self._future is not None:
            if event is not None and hasattr(event, "CanVeto") and event.CanVeto():
                event.Veto()
            return
        self._closed = True
        self._cancel.set()
        self._timer.Stop()
        self._executor.shutdown(wait=False, cancel_futures=True)
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Destroy()


def open_google_beta(parent, data_dir, *, expected_destination=None):
    """Open the beta dialog; no Google request occurs until explicit sign-in."""
    with GoogleBetaDialog(parent, data_dir, expected_destination=expected_destination) as dialog:
        dialog.ShowModal()
