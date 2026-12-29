"""Short-lived iCloud sessions for the unified agenda.

Only detached data crosses the worker/UI boundary; CalDAV objects never do.
"""

from datetime import date, datetime
from urllib.parse import unquote

from . import icloud_calendar as cloud
from .calendar_sources import AgendaItem, CalendarSourceError
from .icloud_account import ICloudAccountError, ICloudAccountStore


class ICloudPasswordRequired(cloud.ICloudError):
    """The configured account requires an explicitly supplied session password."""

    def __init__(self, email):
        super().__init__("An app-specific password is required for this session.")
        self.email = email


def _connect(data_dir, session=None):
    if data_dir is None:
        raise cloud.ICloudError("Configure an iCloud account before browsing iCloud calendars.")
    try:
        account = ICloudAccountStore(data_dir).load()
    except ICloudAccountError as exc:
        raise cloud.ICloudError(str(exc)) from None
    if not account:
        raise cloud.ICloudError("Configure and save an iCloud account before browsing calendars.")
    password = account["password"]
    if not password and session and session[0].strip().casefold() == account["email"].strip().casefold():
        password = session[1]
    if not password:
        raise ICloudPasswordRequired(account["email"])
    return cloud.connect(account["email"], password)


def _item(calendar, event):
    from icalendar import Calendar

    parsed = Calendar.from_ical(event.data)
    components = parsed.walk("VEVENT")
    if len(components) != 1:
        raise CalendarSourceError("Unsupported iCloud recurrence or event.")
    component = components[0]
    if any(key in component for key in ("rrule", "rdate", "exdate", "exrule", "recurrence-id")):
        raise CalendarSourceError("Unsupported iCloud recurrence.")
    start, end = component.decoded("dtstart"), component.decoded("dtend")
    if type(start) is not type(end) or not isinstance(start, (date, datetime)):
        raise CalendarSourceError("Unsupported iCloud event dates.")
    if isinstance(start, datetime):
        if start.utcoffset() is None or end.utcoffset() is None:
            raise CalendarSourceError("Unsupported floating iCloud event time.")
        start = start.astimezone().replace(tzinfo=None)
        end = end.astimezone().replace(tzinfo=None)
    if end <= start:
        raise CalendarSourceError("Unsupported iCloud event dates.")
    calendar_url, event_url = str(calendar.url), str(event.url)
    # Validate even when a test double or future CalDAV version bypasses list_events.
    cloud._apple_url(calendar_url)
    cloud._apple_url(event_url)
    title = " ".join(str(component.get("summary", "")).split()) or "(No title)"
    raw = {"calendar_url": calendar_url, "event_url": event_url,
           "calendar_name": str(calendar.name or "(Unnamed calendar)")}
    return AgendaItem("iCloud", event_url, title, start, end, raw)


def browse(data_dir, session=None, *, start=None, end=None):
    from .calendar_recurrence import MAX_RESULTS
    from .dav_agenda import (
        _inspect_resources, _occurrence_item, _overlaps, _recurring_rows, _valid_bounds,
    )

    if (start is not None or end is not None) and not _valid_bounds(start, end):
        raise cloud.ICloudError("A valid bounded calendar range is required.")
    client, _, calendars = _connect(data_dir, session) if session else _connect(data_dir)
    items, unsupported, recurrences, failed = [], 0, 0, 0
    try:
        try:
            import icalendar  # noqa: F401
        except ImportError:
            raise cloud.ICloudError(
                "iCloud calendar support is missing. Install the iCloud optional dependencies."
            ) from None
        calendar_choices = []
        for calendar in calendars:
            calendar_url = str(calendar.url)
            cloud._apple_url(calendar_url)
            calendar_choices.append((calendar_url, str(calendar.name or "(Unnamed calendar)")))
            try:
                events = cloud.list_events(calendar)
            except Exception:
                failed += 1
                continue
            resources, counts, uncertain, limited = _inspect_resources(events)
            if limited:
                unsupported += 1
            for event, data, uids, recurring in resources:
                try:
                    if recurring:
                        if start is None or uncertain or any(counts[uid] > 1 for uid in uids):
                            raise CalendarSourceError("Unsupported iCloud recurrence.")
                        event_url = str(event.url)
                        cloud._apple_url(event_url)
                        found = [
                            _occurrence_item("iCloud", calendar_url, event_url,
                                             str(calendar.name or "(Unnamed calendar)"), row, key)
                            for row, key in _recurring_rows(
                                data, calendar.name, start, end)
                        ]
                        found = [item for item in found if _overlaps(item, start, end)]
                        if len(items) + len(found) > MAX_RESULTS:
                            raise CalendarSourceError("Unsupported iCloud recurrence.")
                        items.extend(found)
                    else:
                        items.append(_item(calendar, event))
                except CalendarSourceError as exc:
                    if "recurrence" in str(exc):
                        recurrences += 1
                    else:
                        unsupported += 1
                except Exception:
                    if recurring:
                        recurrences += 1
                    else:
                        unsupported += 1
        parts = ["connected"]
        if recurrences:
            parts.append(f"{recurrences} unsupported recurring events omitted; "
                         "open Apple Calendar to view them")
        if unsupported:
            parts.append(f"{unsupported} unsupported events omitted; "
                         "open Apple Calendar to view them")
        if failed:
            parts.append(f"{failed} calendars could not be loaded")
        return items, "; ".join(parts), calendar_choices
    finally:
        client.close()


def browse_recurrences(data_dir, mode, first=None, last=None, session=None):
    """Inspect all resources before expanding, so detached overrides cannot be missed."""
    try:
        from icalendar import Calendar
    except ImportError:
        raise cloud.ICloudError(
            "iCloud calendar support is missing. Install the iCloud optional dependencies."
        ) from None

    from .calendar_recurrence import MAX_RESULTS, MAX_WORK, ical_rows, sort_rows, validate_range

    if mode not in ("Series", "Occurrences"):
        raise ValueError("Choose series or occurrences.")
    if mode == "Occurrences":
        validate_range(first, last)
    client, _, calendars = _connect(data_dir, session) if session else _connect(data_dir)
    rows, failed, uninspected, limited, truncated = [], 0, 0, 0, False
    try:
        for calendar in calendars:
            try:
                events = cloud.list_events(calendar)
                name = str(calendar.name or "(Unnamed calendar)")
            except Exception:
                failed += 1
                continue
            resources, uid_counts, uncertain, over_limit = [], {}, False, False
            for index, event in enumerate(events):
                if index >= MAX_WORK:
                    limited += 1
                    resources = []
                    over_limit = True
                    break
                try:
                    data = event.data
                    components = Calendar.from_ical(data).walk("VEVENT")
                    if not components:
                        uninspected += 1
                        uncertain = True
                        continue
                    uids = set()
                    missing_uid = False
                    for component in components:
                        uid = component.get("uid")
                        if uid is None or isinstance(uid, list) or not str(uid).strip():
                            uncertain = True
                            missing_uid = True
                            continue
                        uids.add(str(uid))
                    if missing_uid:
                        uninspected += 1
                    for uid in uids:
                        uid_counts[uid] = uid_counts.get(uid, 0) + 1
                    resources.append((data, uids))
                except Exception:
                    uninspected += 1
                    uncertain = True
            if over_limit:
                continue
            for data, uids in resources:
                reason = None
                if uncertain:
                    reason = ("Some calendar resources could not be inspected or have no UID; "
                              "they may contain recurrence exceptions.")
                elif any(uid_counts[uid] > 1 for uid in uids):
                    reason = "Multiple resources share this UID; detached exceptions may exist."
                try:
                    found = ical_rows(data, name, mode, first, last, block_reason=reason)
                except Exception:
                    uninspected += 1
                    continue
                if found:
                    if len(rows) + len(found) > MAX_RESULTS:
                        truncated = True
                        break
                    rows.extend(found)
            if truncated:
                break
        unsupported = sum(row.recurrence.startswith("Unsupported:") for row in rows)
        parts = ["connected"]
        if unsupported:
            parts.append(f"{unsupported} unsupported recurring resources are shown with errors")
        if uninspected:
            parts.append(f"{uninspected} resources could not be inspected for recurrence")
        if failed:
            parts.append(f"{failed} calendars could not be loaded")
        if limited:
            parts.append(f"{limited} calendars exceeded the resource inspection limit; "
                         "their series were not shown")
        if truncated:
            parts.append(f"Results truncated at {MAX_RESULTS} rows; some series and errors are not shown")
        return sort_rows(rows), "; ".join(parts)
    finally:
        client.close()


def _find(calendars, raw):
    for calendar in calendars:
        if str(calendar.url) == raw["calendar_url"]:
            for event in cloud.list_events(calendar):
                if str(event.url) == raw["event_url"]:
                    return event
    raise cloud.ICloudConflict("The event no longer exists. Refresh and review it again.")


def attendee_entries(attendees):
    """Parse an iCalendar ATTENDEE value into ``[(name, email)]`` and a partial flag.

    The flag is true when a CN parameter or an address could not be read; such
    entries keep whatever part was readable (possibly two empty strings).
    """
    entries, partial = [], False
    if attendees is None:
        return entries, partial
    for attendee in attendees if isinstance(attendees, list) else [attendees]:
        cn = attendee.params.get("CN")
        name = cn if isinstance(cn, str) and cn else ""
        if cn is not None and not name:
            partial = True
        address = str(attendee)
        email = unquote(address[7:]) if address[:7].casefold() == "mailto:" and address[7:] else ""
        if not email:
            partial = True
        entries.append((name, email))
    return entries, partial


MAX_DETAIL_ATTENDEES = 50


def event_details(data):
    """Return detached, display-only details for one iCalendar VEVENT resource."""
    from icalendar import Calendar

    components = Calendar.from_ical(data).walk("VEVENT")
    if len(components) != 1:
        raise CalendarSourceError("Unsupported iCloud event.")
    component = components[0]

    def text(prop):
        value = component.get(prop)
        return "" if value is None or isinstance(value, list) else str(value)

    zone = ""
    start = component.get("dtstart")
    if start is not None and not isinstance(start, list):
        zone = str(start.params.get("TZID", ""))
    entries, _ = attendee_entries(component.get("attendee"))
    organizer = component.get("organizer")
    organizer_name = ""
    if organizer is not None and not isinstance(organizer, list):
        organizer_name, organizer_email = attendee_entries(organizer)[0][0]
        organizer_name = organizer_name or organizer_email
    repeat = ""
    rule = component.get("rrule")
    if rule is not None:
        try:
            frequency = str(rule.get("FREQ", [""])[0]).capitalize()
            interval = int(rule.get("INTERVAL", [1])[0])
            count = rule.get("COUNT")
            repeat = frequency or "Custom"
            if interval > 1:
                repeat += f", every {interval}"
            if count:
                repeat += f", {int(count[0])} occurrences"
        except (AttributeError, TypeError, ValueError, IndexError):
            repeat = "Custom"
    reminder = cloud._reminder_value(component)
    reminder_text = dict(cloud.REMINDER_OPTIONS).get(reminder, "Custom" if reminder else "")
    return {
        "location": text("location"),
        "description": text("description"),
        "url": text("url"),
        "zone": zone,
        "organizer": organizer_name,
        "attendees": entries[:MAX_DETAIL_ATTENDEES],
        "attendee_count": len(entries),
        "repeat": repeat,
        "reminder": reminder_text,
    }


def details(data_dir, raw, session=None):
    """Read-only extra details for an agenda event; never changes the event."""
    client, _, calendars = _connect(data_dir, session) if session else _connect(data_dir)
    try:
        event = _find(calendars, raw)
        if not getattr(event, "data", None):
            event.load(multiget_fallback=False)
        return event_details(event.data)
    finally:
        client.close()


def prepare(data_dir, raw, session=None):
    if raw.get("read_only") or raw.get("recurrence_id"):
        raise cloud.ICloudError("Recurring occurrences are read-only.")
    client, _, calendars = _connect(data_dir, session) if session else _connect(data_dir)
    try:
        return cloud.load_event(_find(calendars, raw), allow_all_day=True)
    finally:
        client.close()


def change(data_dir, raw, snapshot, *, title=None, fields=None, schedule=None, delete=False, session=None):
    if raw.get("read_only") or raw.get("recurrence_id"):
        raise cloud.ICloudError("Recurring occurrences are read-only.")
    client, _, calendars = _connect(data_dir, session) if session else _connect(data_dir)
    try:
        event = _find(calendars, raw)
        current = cloud.load_event(event, allow_all_day=True)
        if current["version"] != snapshot["version"]:
            raise cloud.ICloudConflict("The event changed. Refresh and review it again.")
        if delete:
            cloud.delete_event(event, snapshot["version"])
        else:
            new_title = current["title"] if title is None else title
            values = current if schedule is None else schedule
            ical = cloud.create_ical(new_title, values["start"], values["end"], values["zone"],
                                     values["repeat"], values["interval"], values["count"],
                                     all_day=current.get("all_day", False))
            recurrence_changed = schedule is not None and any(
                str(schedule[key]) != str(current[key]) for key in ("repeat", "interval", "count"))
            cloud.update_event(event, snapshot["version"], ical, fields=fields,
                               schedule_changed=schedule is not None, title_changed=title is not None,
                               recurrence_changed=recurrence_changed)
    finally:
        client.close()
