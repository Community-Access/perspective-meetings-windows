"""iCloud calendar primitives; credentials and event contents must never be logged."""

import calendar as calendar_module
import logging
import re
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urljoin, urlparse
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .tz_offsets import valid_offsets as _valid_offsets
from .library import validate_url

ENDPOINT = "https://caldav.icloud.com/"

CHOICE_FIELDS = {
    "availability": ("transp", (("", "Default (not specified)"), ("OPAQUE", "Busy"),
                                 ("TRANSPARENT", "Free"))),
    "privacy": ("class", (("", "Default (not specified)"), ("PUBLIC", "Public"),
                           ("PRIVATE", "Private"), ("CONFIDENTIAL", "Confidential"))),
    "event_status": ("status", (("", "Default (not specified)"),
                                ("TENTATIVE", "Tentative"), ("CONFIRMED", "Confirmed"),
                                ("CANCELLED", "Cancelled"))),
    "priority": ("priority", (("", "Default (not specified)"), ("0", "0 (undefined)"),
                               ("1", "1 (highest)")) +
                 tuple((str(number), str(number)) for number in range(2, 9)) +
                 (("9", "9 (lowest)"),)),
}
REMINDER_OPTIONS = (("", "None"), ("0", "At event start"), ("5", "5 minutes before"),
                    ("15", "15 minutes before"), ("30", "30 minutes before"),
                    ("60", "1 hour before"), ("1440", "1 day before"),
                    ("10080", "1 week before"))
EDITABLE_OPTIONS = {name: choices for name, (_, choices) in CHOICE_FIELDS.items()}
EDITABLE_OPTIONS["reminder"] = REMINDER_OPTIONS
UNSUPPORTED_REMINDER = "__unsupported__"


class ICloudError(Exception):
    """A message safe to display without exposing provider responses."""


class ICloudConflict(ICloudError):
    """An event changed after it was displayed."""

    def __init__(self, message, current=None):
        super().__init__(message)
        self.current = current


def _occurrences(start, repeat, interval, count):
    if repeat in ("None", "Daily", "Weekly"):
        step = timedelta(days=interval * (7 if repeat == "Weekly" else 1))
        return [start + index * step for index in range(count)]
    values, index = [], 0
    while len(values) < count:
        if repeat == "Monthly":
            month_index = (start.year - 1) * 12 + start.month - 1 + index * interval
            year, month = month_index // 12 + 1, month_index % 12 + 1
        else:
            year, month = start.year + index * interval, start.month
        if year > 9999:
            raise OverflowError
        if start.day <= calendar_module.monthrange(year, month)[1]:
            values.append(start.replace(year=year, month=month))
        index += 1
    return values


def event_times(start_text, end_text, zone_name, repeat, interval, count):
    try:
        zone = ZoneInfo(zone_name)
        start = datetime.strptime(start_text, "%Y-%m-%d %H:%M")
        end = datetime.strptime(end_text, "%Y-%m-%d %H:%M")
        if (start.strftime("%Y-%m-%d %H:%M") != start_text
                or end.strftime("%Y-%m-%d %H:%M") != end_text):
            raise ValueError
        if repeat not in ("None", "Daily", "Weekly", "Monthly", "Yearly"):
            raise ValueError
        interval, count = int(interval), int(count)
        if not 1 <= interval <= 30 or not 1 <= count <= 366:
            raise ValueError
        if repeat == "None":
            count = 1
        elif count < 2:
            raise ValueError
        if end <= start:
            raise ValueError
        for current_start in _occurrences(start, repeat, interval, count):
            current_end = current_start + (end - start)
            for value in (current_start, current_end):
                if len(_valid_offsets(value, zone)) != 1:
                    raise ICloudError(
                        "A date in this series is ambiguous or does not exist in that time zone."
                    )
            if (current_end.replace(tzinfo=zone).astimezone(timezone.utc)
                    <= current_start.replace(tzinfo=zone).astimezone(timezone.utc)):
                raise ICloudError("Every occurrence must end after it starts.")
        return start.replace(tzinfo=zone), end.replace(tzinfo=zone), interval, count
    except (ValueError, TypeError, ZoneInfoNotFoundError, OverflowError):
        raise ICloudError(
            "Enter valid dates, times and an IANA time zone; the end must follow the start. "
            "Repeat intervals must be 1–30 and occurrences 1–366."
        ) from None


def all_day_dates(start_text, end_text, repeat, interval, count):
    """Validate DATE values; end_text is the exclusive iCalendar end."""
    try:
        start, end = date.fromisoformat(start_text), date.fromisoformat(end_text)
        if start.isoformat() != start_text or end.isoformat() != end_text or end <= start:
            raise ValueError
        if repeat not in ("None", "Daily", "Weekly", "Monthly", "Yearly"):
            raise ValueError
        interval, count = int(interval), int(count)
        if not 1 <= interval <= 30 or not 1 <= count <= 366:
            raise ValueError
        if repeat == "None":
            count = 1
        elif count < 2:
            raise ValueError
        end + (_occurrences(start, repeat, interval, count)[-1] - start)
        return start, end, interval, count
    except (ValueError, TypeError, OverflowError):
        raise ICloudError("Enter valid all-day dates; the last day must not precede the start. "
                          "Repeat intervals must be 1–30 and occurrences 1–366.") from None


def create_ical(title, start_text, end_text, zone_name, repeat, interval, count, *,
                participants=(), meeting_url="", organizer=None, send_invitations=False,
                location="", description="", all_day=False, choices=None, reminder="",
                categories=""):
    from icalendar import Alarm, Calendar, Event, Timezone, vCalAddress, vText

    title = title.strip()
    if not title:
        raise ICloudError("Enter an event title.")
    if meeting_url and not validate_url(meeting_url):
        raise ICloudError("Enter a valid meeting link or leave it blank.")
    people = _validate_participants(participants)
    if send_invitations and (not people or not organizer):
        raise ICloudError("Invitations require recipients and a supported organizer address.")
    if organizer and not send_invitations:
        raise ICloudError("An organizer is only used when sending invitations.")
    choices = choices or {}
    _validate_choice_fields(choices)
    if reminder not in dict(REMINDER_OPTIONS):
        raise ICloudError("Choose a supported reminder.")
    category_list = _parse_categories(categories)
    if all_day:
        start, end, interval, count = all_day_dates(start_text, end_text, repeat, interval, count)
    else:
        start, end, interval, count = event_times(
            start_text, end_text, zone_name, repeat, interval, count
        )
    calendar = Calendar()
    calendar.add("prodid", "-//Perspective Meetings//Calendar//EN")
    calendar.add("version", "2.0")
    if not all_day and zone_name != "UTC":
        first = date(max(1, start.year - 1), 1, 1)
        last_occurrence = end + (_occurrences(start, repeat, interval, count)[-1] - start)
        last = date(min(9999, last_occurrence.year + 1), 12, 31)
        calendar.add_component(Timezone.from_tzinfo(start.tzinfo, first_date=first, last_date=last))
    event = Event()
    event.add("uid", str(uuid4()))
    event.add("dtstamp", datetime.now(timezone.utc))
    event.add("summary", title)
    event.add("dtstart", start)
    event.add("dtend", end)
    if meeting_url:
        event.add("url", meeting_url.strip())
    if location:
        event.add("location", location)
    if description:
        event.add("description", description)
    if category_list:
        event.add("categories", category_list)
    for name, value in choices.items():
        if value:
            event.add(CHOICE_FIELDS[name][0], int(value) if name == "priority" else value)
    if send_invitations:
        event.add("organizer", vCalAddress(organizer))
        for name, address in people:
            attendee = vCalAddress("mailto:" + address)
            attendee.params["CN"] = vText(name)
            attendee.params["RSVP"] = "TRUE"
            attendee.params["PARTSTAT"] = "NEEDS-ACTION"
            event.add("attendee", attendee)
    elif people:
        participant_text = "Participants (not invited):\n" + "\n".join(
            f"{name} <{address}>" for name, address in people)
        if description:
            del event["description"]
        event.add("description", f"{description}\n\n{participant_text}" if description
                  else participant_text)
    if repeat != "None":
        event.add("rrule", {"freq": repeat.upper(),
                            "interval": interval, "count": count})
    if reminder:
        alarm = Alarm()
        alarm.add("action", "DISPLAY")
        alarm.add("description", "Event reminder")
        alarm.add("trigger", -timedelta(minutes=int(reminder)))
        event.add_component(alarm)
    calendar.add_component(event)
    return calendar.to_ical().decode("utf-8")


def _validate_choice_fields(choices):
    if not isinstance(choices, dict) or set(choices) - set(CHOICE_FIELDS):
        raise ICloudError("An unsupported event field cannot be changed.")
    for name, value in choices.items():
        if value not in dict(CHOICE_FIELDS[name][1]):
            raise ICloudError("Choose a supported event option.")


def _parse_categories(value):
    if not isinstance(value, str):
        raise ICloudError("Enter one category per line.")
    if not value:
        return []
    values = value.split("\n")
    if any(not entry.strip() or any(ord(char) < 32 or ord(char) == 127 or char in ",;\\"
                                    for char in entry)
           for entry in values):
        raise ICloudError("Enter one nonempty category per line, without commas, semicolons, "
                          "backslashes or control characters.")
    return values


def _validate_participants(participants):
    if len(participants) > 100:
        raise ICloudError("Choose no more than 100 recipients.")
    result, seen = [], set()
    for participant in participants:
        if (not isinstance(participant, (tuple, list)) or len(participant) != 2
                or not all(isinstance(value, str) for value in participant)):
            raise ICloudError("A recipient is invalid.")
        name, address = (value.strip() for value in participant)
        if (not name or any(ord(char) < 32 or ord(char) == 127 for char in name)
                or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", address)):
            raise ICloudError("A recipient needs a name and a valid email address.")
        if address.casefold() not in seen:
            result.append((name, address))
            seen.add(address.casefold())
    return tuple(result)


def create_meeting_event(calendar, principal, values, participants, meeting_url, *,
                         send_invitations=False, confirmed_invitations=False,
                         location="", description="", all_day=False, choices=None, reminder="",
                         categories=""):
    organizer = None
    if send_invitations:
        if not confirmed_invitations:
            raise ICloudError("Confirm sending invitations separately before creating the event.")
        if not participants:
            raise ICloudError("Add at least one recipient before sending invitations.")
        response = calendar.client.request(str(calendar.url), "OPTIONS")
        capabilities = response.headers.get("DAV", "")
        if response.status not in (200, 204) or "calendar-auto-schedule" not in {
            part.strip().lower() for part in capabilities.split(",")
        }:
            raise ICloudError("iCloud did not confirm automatic invitation support. "
                              "No event was created or invitations sent.")
        addresses = principal.calendar_user_address_set()
        organizer = next((address for address in addresses
                          if isinstance(address, str) and address.lower().startswith("mailto:")), None)
        if not organizer:
            raise ICloudError("iCloud did not provide an organizer email. "
                              "No event was created or invitations sent.")
        _validate_participants((("Organizer", organizer[7:]),))
    ical = create_ical(*values, participants=participants, meeting_url=meeting_url,
                       organizer=organizer, send_invitations=send_invitations,
                       location=location, description=description, all_day=all_day,
                       choices=choices, reminder=reminder, categories=categories)
    if send_invitations:
        from icalendar import Calendar
        from . import icloud_contacts

        uid = str(Calendar.from_ical(ical).walk("VEVENT")[0]["uid"])
        url = urljoin(str(calendar.url).rstrip("/") + "/", uid + ".ics")
        try:
            status, _, _, _ = icloud_contacts._request(
                calendar.client, url, "PUT", ical.encode("utf-8"),
                {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"},
            )
        except icloud_contacts.ContactsError:
            raise ICloudError("The event or invitations may have been sent. Check Apple Calendar "
                              "before retrying.") from None
        if status not in (200, 201, 204):
            raise ICloudError(f"iCloud returned HTTP {status}. The event or invitations may have "
                              "been sent. Check Apple Calendar before retrying.")
        return None
    return add_event(calendar, ical)


def _strong_etag(event):
    etag = event.etag
    if not isinstance(etag, str) or not re.fullmatch(r'"[\x21\x23-\x7e\x80-\xff]*"', etag):
        raise ICloudError("The server did not provide a strong event version; changes are blocked.")
    return etag


def _apple_url(value):
    parts = urlparse(str(value))
    host = (parts.hostname or "").lower()
    if (parts.scheme != "https" or not (host == "icloud.com" or host.endswith(".icloud.com"))
            or parts.username or parts.password or parts.port not in (None, 443)):
        raise ICloudError("iCloud returned an unsupported calendar address.")


def _client_url(client, value):
    policy = getattr(client, "dav_policy", None)
    if policy is None:
        return _apple_url(value)
    from .dav_policy import DAVAddressError

    try:
        policy.validate(str(value))
    except DAVAddressError:
        raise ICloudError("The server returned an unsupported DAV address.") from None


def create_client(email, password):
    if not email.strip() or not password:
        raise ICloudError("Enter your Apple Account email and app-specific password.")
    try:
        import caldav
        from caldav.lib import error as caldav_error
        client_class = caldav.DAVClient
    except ImportError:
        raise ICloudError("iCloud support is missing. Install the iCloud optional dependencies.") from None
    # CalDAV's debug and communication-dump modes can include private event data.
    for name in ("caldav", "caldav.response", "caldav.discovery", "caldav.lib.vcal"):
        logging.getLogger(name).disabled = True
    caldav_error.debug_dump_communication = False

    class AppleClient(client_class):
        @staticmethod
        def _follows_redirects(method):
            return False

        def _sync_request(self, url, method="GET", body="", headers=None, redirects=0):
            _apple_url(url)
            return super()._sync_request(url, method, body, headers, redirects)

        def _redirect_target(self, method, url_obj, status_code, headers):
            if status_code not in (301, 302, 307, 308) or not headers.get("Location"):
                return None
            from caldav.lib.url import URL

            target = urljoin(str(url_obj), headers["Location"])
            _apple_url(target)
            return URL.objectify(target)

    return AppleClient(url=ENDPOINT, username=email.strip(), password=password,
                       timeout=20, require_tls=True, rate_limit_handle=False)


def connect(email, password):
    client = create_client(email, password)
    try:
        principal = client.principal()
        calendars = principal.calendars()
        for calendar in calendars:
            _client_url(getattr(principal, "client", None), calendar.url)
        return client, principal, calendars
    except Exception:
        client.close()
        raise ICloudError("Could not connect to iCloud. Check the account, app-specific password, "
                          "connection and Apple service availability.") from None


def create_calendar(principal, name):
    name = name.strip()
    if not name:
        raise ICloudError("Enter a calendar name.")
    calendar = principal.make_calendar(name=name, cal_id=str(uuid4()))
    _apple_url(calendar.url)
    return calendar


def list_events(calendar):
    events = calendar.events()
    for event in events:
        _client_url(getattr(calendar, "client", None), event.url)
    return events


def event_summary(event):
    component = event.component
    summary = str(component.get("summary", "(Untitled)"))
    start = component.decoded("dtstart")
    end = component.decoded("dtend")
    return f"{start} to {end} — {summary}"


def add_event(calendar, ical):
    return calendar.add_event(ical, no_overwrite=True)


def _reminder_value(item):
    alarms = [component for component in item.subcomponents if component.name == "VALARM"]
    if not alarms:
        return ""
    if len(alarms) != 1:
        return UNSUPPORTED_REMINDER
    alarm = alarms[0]
    if (set(alarm) != {"ACTION", "DESCRIPTION", "TRIGGER"} or alarm.subcomponents
            or any(isinstance(alarm.get(key), list) for key in ("action", "description", "trigger"))):
        return UNSUPPORTED_REMINDER
    action, description, trigger = (alarm.get(key) for key in ("action", "description", "trigger"))
    if (str(action).upper() != "DISPLAY" or action.params or description.params
            or set(trigger.params) - {"RELATED", "VALUE"}
            or str(trigger.params.get("RELATED", "START")).upper() != "START"
            or str(trigger.params.get("VALUE", "DURATION")).upper() != "DURATION"
            or not isinstance(trigger.dt, timedelta)):
        return UNSUPPORTED_REMINDER
    for value, _ in REMINDER_OPTIONS:
        if value and trigger.dt == -timedelta(minutes=int(value)):
            return value
    return UNSUPPORTED_REMINDER


def _categories_value(item):
    prop = item.get("categories")
    if prop is None:
        return ""
    if isinstance(prop, list) or prop.params or not hasattr(prop, "cats"):
        return None
    result = "\n".join(str(value) for value in prop.cats)
    try:
        _parse_categories(result)
    except ICloudError:
        return None
    if any("\n" in str(value) or "\r" in str(value) for value in prop.cats):
        return None
    return result


def _check_category_encoding(data):
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    lines = []
    for line in data.splitlines():
        if line.startswith((" ", "\t")) and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
    if any(re.match(r"^CATEGORIES[;:]", line, re.IGNORECASE) and "\\" in line
           for line in lines):
        raise ICloudError("This event has categories that cannot be safely preserved here; "
                          "edit it in Apple Calendar.")


def load_event(event, *, allow_all_day=False, allow_complex_recurrence=False):
    event.load(multiget_fallback=False)
    from icalendar import Calendar

    _check_category_encoding(event.data)
    parsed = Calendar.from_ical(event.data)
    components = parsed.walk("VEVENT")
    if len(components) != 1:
        raise ICloudError("This event has recurrence exceptions; edit it in Apple Calendar.")
    item = components[0]
    if item.get("recurrence-id") or any(item.get(key) for key in ("attendee", "organizer")):
        raise ICloudError("This event has unsupported recurrence or attendees; "
                          "edit it in Apple Calendar.")
    recurrence_locked = bool(item.get("exdate") or item.get("rdate"))
    if recurrence_locked and not allow_complex_recurrence:
        raise ICloudError("This event has unsupported recurrence; edit it in Apple Calendar.")
    if any(isinstance(item.get(key), list) for key in (
            "summary", "location", "description", "url",
            *(prop for prop, _ in CHOICE_FIELDS.values()))):
        raise ICloudError("This event has multiple values for an editable field; "
                          "edit it in Apple Calendar.")
    if "dtstart" not in item or "dtend" not in item or "duration" in item:
        raise ICloudError("This event has an unsupported start or end; edit it in Apple Calendar.")
    if isinstance(item["dtstart"], list) or isinstance(item["dtend"], list):
        raise ICloudError("This event has multiple start or end values; edit it in Apple Calendar.")
    start, end = item.decoded("dtstart"), item.decoded("dtend")
    all_day = type(start) is date and type(end) is date
    if all_day:
        if not allow_all_day:
            raise ICloudError("All-day events must be edited in the iCloud Calendar editor.")
        if any("TZID" in item[key].params for key in ("dtstart", "dtend")):
            raise ICloudError("This all-day event has an unsupported time zone; edit it in Apple Calendar.")
        zone = ""
    else:
        if (not isinstance(start, datetime) or not isinstance(end, datetime)
                or start.tzinfo is None or end.tzinfo is None
                or start.second or end.second or start.microsecond or end.microsecond):
            raise ICloudError("Only all-day events or timed events with a time zone and minute precision "
                              "can be edited.")
        zone = item["dtstart"].params.get("TZID", "UTC" if start.utcoffset() == timedelta(0) else "")
        end_zone = item["dtend"].params.get("TZID", "UTC" if end.utcoffset() == timedelta(0) else "")
        if not zone or zone != end_zone:
            raise ICloudError("This event uses unsupported time zones; edit it in Apple Calendar.")
    rule = item.get("rrule")
    repeat, interval, count = "None", 1, 1
    if rule:
        try:
            if isinstance(rule, list) or set(rule) - {"FREQ", "INTERVAL", "COUNT"}:
                raise ValueError
            freq, intervals, counts = rule.get("FREQ", []), rule.get("INTERVAL", [1]), rule.get("COUNT", [])
            if len(freq) != 1 or len(intervals) != 1 or len(counts) != 1:
                raise ValueError
            repeat = {"DAILY": "Daily", "WEEKLY": "Weekly", "MONTHLY": "Monthly",
                      "YEARLY": "Yearly"}[str(freq[0]).upper()]
            interval, count = int(intervals[0]), int(counts[0])
        except (ValueError, KeyError, TypeError):
            recurrence_locked = True
    if recurrence_locked:
        if not allow_complex_recurrence:
            raise ICloudError("This recurrence pattern is not supported for editing.")
        repeat, interval, count = "Custom (preserved)", 1, 1
    validation_repeat = "None" if recurrence_locked else repeat
    if all_day:
        start_text, end_text = start.isoformat(), end.isoformat()
        all_day_dates(start_text, end_text, validation_repeat, interval, count)
    else:
        start_text, end_text = start.strftime("%Y-%m-%d %H:%M"), end.strftime("%Y-%m-%d %H:%M")
        event_times(start_text, end_text, zone, validation_repeat, interval, count)
    details = {
        "title": str(item.get("summary", "")), "start": start_text, "end": end_text,
        "zone": zone, "repeat": repeat, "interval": str(interval), "count": str(count),
        "all_day": all_day,
        "recurrence_locked": recurrence_locked,
        "location": str(item.get("location", "")),
        "description": str(item.get("description", "")),
        "meeting_url": str(item.get("url", "")),
        "version": _strong_etag(event),
    }
    details.update({name: str(item.get(prop, "")) for name, (prop, _) in CHOICE_FIELDS.items()})
    details["reminder"] = _reminder_value(item)
    details["categories"] = _categories_value(item)
    return details


def update_event(event, version, ical, *, fields=None, schedule_changed=True,
                 title_changed=True, recurrence_changed=True):
    from caldav.lib.error import ETagMismatchError, NotFoundError
    from icalendar import Calendar

    if _strong_etag(event) != version:
        raise ICloudConflict("The event changed. Refresh and review it again.")
    _check_category_encoding(event.data)
    old = Calendar.from_ical(event.data)
    new = Calendar.from_ical(ical)
    old_events = old.walk("VEVENT")
    if (len(old_events) != 1 or old_events[0].get("recurrence-id")
            or any(old_events[0].get(key) for key in ("attendee", "organizer"))
            or (schedule_changed and any(old_events[0].get(key) for key in ("exdate", "rdate")))):
        raise ICloudError("This event has exceptions, attendees or other unsupported recurrence; "
                          "edit it in Apple Calendar instead.")
    target, replacement = old_events[0], new.walk("VEVENT")[0]
    if schedule_changed:
        rule = target.get("rrule")
        if rule:
            try:
                if isinstance(rule, list) or set(rule) - {"FREQ", "INTERVAL", "COUNT"}:
                    raise ValueError
                freq, intervals, counts = rule.get("FREQ", []), rule.get("INTERVAL", [1]), rule.get("COUNT", [])
                if (len(freq) != 1 or str(freq[0]).upper() not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
                        or len(intervals) != 1 or len(counts) != 1
                        or not 1 <= int(intervals[0]) <= 30 or not 2 <= int(counts[0]) <= 366):
                    raise ValueError
            except (TypeError, ValueError):
                raise ICloudError("This recurrence pattern must be edited in Apple Calendar.") from None
        for key in ("dtstart", "dtend"):
            if key not in target or key not in replacement:
                raise ICloudError("This event has an unsupported start or end; edit it in Apple Calendar.")
            if type(target.decoded(key)) is not type(replacement.decoded(key)):
                raise ICloudError("Changing between all-day and timed events is not supported here.")
    fields = fields or {}
    if set(fields) - ({"location", "description", "meeting_url", "reminder", "categories"}
                      | set(CHOICE_FIELDS)):
        raise ICloudError("An unsupported event field cannot be changed.")
    if any(not isinstance(value, str) for value in fields.values()):
        raise ICloudError("An event field has an invalid value.")
    if "meeting_url" in fields and fields["meeting_url"] and not validate_url(fields["meeting_url"]):
        raise ICloudError("Enter a valid meeting link or leave it blank.")
    _validate_choice_fields({key: value for key, value in fields.items() if key in CHOICE_FIELDS})
    if "reminder" in fields and fields["reminder"] not in dict(REMINDER_OPTIONS):
        raise ICloudError("Choose a supported reminder.")
    if "categories" in fields:
        _parse_categories(fields["categories"])
    for name in fields:
        if name in ("reminder", "categories"):
            continue
        key = CHOICE_FIELDS[name][0] if name in CHOICE_FIELDS else (
            "url" if name == "meeting_url" else name)
        if isinstance(target.get(key), list):
            raise ICloudError("This event has multiple values for an editable field; "
                              "edit it in Apple Calendar.")
    existing_zones = {str(item.get("tzid")) for item in old.walk("VTIMEZONE")}
    if schedule_changed:
        for zone in new.walk("VTIMEZONE"):
            if str(zone.get("tzid")) not in existing_zones:
                old.add_component(zone)
    keys = (("summary",) if title_changed else ()) + (
        ("dtstart", "dtend") if schedule_changed else ()) + (
        ("rrule",) if schedule_changed and recurrence_changed else ())
    for key in keys:
        prop = target.get(key)
        if isinstance(prop, list):
            raise ICloudError("This event has multiple values for an editable field; "
                              "edit it in Apple Calendar.")
        known_params = {"TZID", "VALUE"} if key in ("dtstart", "dtend") else set()
        if (key in target and key in replacement
                and target[key].to_ical() == replacement[key].to_ical()
                and all(target[key].params.get(name) == replacement[key].params.get(name)
                        for name in known_params)):
            continue
        if key != "summary" and prop is not None and set(prop.params) - known_params:
            raise ICloudError("This event has unsupported schedule details; "
                              "change its dates or recurrence in Apple Calendar.")
        if key == "summary" and prop is not None and set(prop.params) - {"LANGUAGE"}:
            raise ICloudError("This title has unsupported details; edit it in Apple Calendar.")
        params = deepcopy(target[key].params) if key == "summary" and key in target else None
        if key in target:
            del target[key]
        if key in replacement:
            target[key] = replacement[key]
            if params is not None:
                target[key].params = params
    for name, value in fields.items():
        if name == "categories":
            existing = _categories_value(target)
            if existing is None:
                raise ICloudError("This event has unsupported categories; edit them in Apple Calendar.")
            if existing == value:
                continue
            if "categories" in target:
                del target["categories"]
            values = _parse_categories(value)
            if values:
                target.add("categories", values)
            continue
        if name == "reminder":
            existing = _reminder_value(target)
            if existing == value:
                continue
            if existing == UNSUPPORTED_REMINDER:
                raise ICloudError("This event has unsupported reminders; edit them in Apple Calendar.")
            if existing:
                alarm = next(component for component in target.subcomponents
                             if component.name == "VALARM")
                if not value:
                    target.subcomponents.remove(alarm)
                else:
                    params = deepcopy(alarm["trigger"].params)
                    del alarm["trigger"]
                    alarm.add("trigger", -timedelta(minutes=int(value)), parameters=params)
            elif value:
                from icalendar import Alarm

                alarm = Alarm()
                alarm.add("action", "DISPLAY")
                alarm.add("description", "Event reminder")
                alarm.add("trigger", -timedelta(minutes=int(value)))
                target.add_component(alarm)
            continue
        key = CHOICE_FIELDS[name][0] if name in CHOICE_FIELDS else (
            "url" if name == "meeting_url" else name)
        original = target.get(key)
        if (str(original) if original is not None else "") == value:
            continue
        if (name in CHOICE_FIELDS and original is not None
                and str(original) not in dict(CHOICE_FIELDS[name][1])):
            raise ICloudError("This field has an unsupported value; edit it in Apple Calendar.")
        permitted_params = set() if name in CHOICE_FIELDS else {"LANGUAGE"}
        if original is not None and set(original.params) - permitted_params:
            raise ICloudError("This field has unsupported details; edit it in Apple Calendar.")
        params = deepcopy(original.params) if original is not None else None
        if original is not None:
            del target[key]
        if value:
            target.add(key, int(value) if name == "priority" else value, parameters=params)
    previous_data = event.data
    event.data = old.to_ical().decode("utf-8")
    try:
        event.save(no_create=True, precondition="etag")
    except ETagMismatchError:
        raise ICloudConflict("The event changed on iCloud.", load_event(
            event, allow_all_day=True, allow_complex_recurrence=True)) from None
    except NotFoundError:
        raise ICloudConflict("The event no longer exists on iCloud.") from None
    except Exception:
        event.data = previous_data
        raise


def delete_event(event, version):
    from caldav.lib.error import ETagMismatchError, NotFoundError

    if _strong_etag(event) != version:
        raise ICloudConflict("The event changed. Refresh and review it again.")
    try:
        event.delete(if_match=version)
    except ETagMismatchError:
        raise ICloudConflict("The event changed on iCloud.", load_event(
            event, allow_all_day=True, allow_complex_recurrence=True)) from None
    except NotFoundError:
        raise ICloudConflict("The event no longer exists on iCloud.") from None
