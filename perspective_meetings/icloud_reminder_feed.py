"""Read-only, bounded iCloud occurrence feed for meeting reminders.

The caller decides whether the iCloud account is enabled, supplies the session
credentials and runs :func:`fetch_icloud_reminder_events` on a worker thread.
Credentials are passed straight to the existing connection helper and never
stored. Nothing is written to the server and nothing is logged. Only detached,
immutable records cross back to the caller; CalDAV objects never do.
"""

import hashlib
import re
import threading
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from . import calendar_recurrence as rec
from . import icloud_calendar as cloud
from .library import validate_url
from .meeting_provider import detect_meeting_provider

MAX_WINDOW = timedelta(days=400)
MAX_EVENTS = rec.MAX_RESULTS
_RECURRENCE_KEYS = ("rrule", "rdate", "exdate", "exrule", "recurrence-id")
_LINK_PROPERTIES = ("url", "conference", "location", "description")
_LINK = re.compile(
    r"(?:(?:https?|zoommtg|zoomus|msteams|webex|wbx)://|facetime(?:-audio)?:)[^\s<>\"'`]+",
    re.IGNORECASE,
)
_CLOSERS = {")": "(", "]": "[", "}": "{"}
_MISSING = object()


@dataclass(frozen=True)
class ICloudReminderEvent:
    """One detached occurrence.

    Timed occurrences have aware ``start``/``end`` datetimes in the event's own
    IANA zone (or UTC) named by ``time_zone``. All-day occurrences are floating
    ``date`` values with an exclusive ``end`` and ``time_zone`` of ``None``.
    ``occurrence_id`` is a stable hash of the calendar, UID and recurrence ID.
    """

    occurrence_id: str
    calendar_name: str
    uid: str
    recurrence_id: str | None
    title: str
    start: datetime | date
    end: datetime | date
    all_day: bool
    time_zone: str | None
    meeting_url: str | None
    meeting_provider: str | None
    link_status: str  # "none", "found" or "ambiguous"


@dataclass(frozen=True)
class ICloudFeedIssue:
    """Something that could not be represented; reasons never contain provider text."""

    kind: str  # "unsupported", "uninspected", "calendar_failed" or "limit"
    calendar_name: str
    title: str | None
    reason: str


@dataclass(frozen=True)
class ICloudReminderFeed:
    status: str  # "complete", "partial", "error" or "disabled"
    events: tuple
    issues: tuple
    message: str
    window_start: datetime
    window_end: datetime
    cancelled_resources: int = 0


def _validate_window(window_start, window_end, all_day_zone):
    for value in (window_start, window_end):
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError("The reminder window needs time-zone-aware start and end times.")
    if window_end <= window_start:
        raise ValueError("The reminder window end must follow its start.")
    if window_end - window_start > MAX_WINDOW:
        raise ValueError(f"The reminder window must not exceed {MAX_WINDOW.days} days.")
    zone = window_start.tzinfo if all_day_zone is None else all_day_zone
    if datetime(2000, 1, 1, tzinfo=zone).utcoffset() is None:
        raise ValueError("All-day events need a time zone for the reminder window.")
    return zone


def _occurrence_id(calendar_url, uid, recurrence_id):
    text = "\x1f".join(("icloud-v1", calendar_url, uid, recurrence_id or ""))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _recurrence_id(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return value.strftime("%Y%m%d")


def _values(component, key):
    value = component.get(key)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _trim(link):
    while link:
        last = link[-1]
        if last in ".,;:!?" or last in _CLOSERS and link.count(last) > link.count(_CLOSERS[last]):
            link = link[:-1]
        else:
            break
    return link


def _meeting_link(component):
    """Return (url, provider, status); only one distinct supported link is accepted."""
    found = {}
    for key in _LINK_PROPERTIES:
        for value in _values(component, key):
            text = str(value)
            if key in ("url", "conference"):
                candidates = [text.strip()]
            else:
                candidates = [_trim(match) for match in _LINK.findall(text)]
            for candidate in candidates:
                if not validate_url(candidate):
                    continue
                provider = detect_meeting_provider(candidate)
                if provider != "Other":
                    found.setdefault(candidate, provider)
    if not found:
        return None, None, "none"
    if len(found) > 1:
        return None, None, "ambiguous"
    (url, provider), = found.items()
    return url, provider, "found"


def _link_component(item, master):
    return item if any(key in item for key in _LINK_PROPERTIES) else master


def _overlaps(start, end, window_start, window_end, all_day_zone):
    if not isinstance(start, datetime):
        start = datetime.combine(start, time(), all_day_zone)
        end = datetime.combine(end, time(), all_day_zone)
    return start < window_end and end > window_start


def _uid(component):
    uid = component.get("uid")
    if uid is None or isinstance(uid, list) or not str(uid).strip():
        return None
    return str(uid)


def _single(parsed, component, window_start, window_end, all_day_zone):
    zone, embedded = rec._zone(component, parsed)
    start = rec._point(component["dtstart"], zone, embedded)
    end = rec._point(component["dtend"], zone, embedded)
    if end <= start:
        raise rec.UnsupportedRecurrence("The event end must follow the start.")
    if not _overlaps(start, end, window_start, window_end, all_day_zone):
        return zone, []
    return zone, [(None, start, end, rec._component_title(component), component)]


def _series(parsed, components, window_start, window_end, all_day_zone):
    (master, zone, embedded, start, end, frequency, interval, count, until,
     excluded, included, overrides) = rec._series(parsed, components)
    override_components = {rec._point(item["recurrence-id"], zone, embedded): item
                           for item in components if item is not master}
    duration = end - start
    if zone is None:
        first_day = window_start.astimezone(all_day_zone).date() - duration
        last_day = window_end.astimezone(all_day_zone).date()
    else:
        first_day = (window_start - duration).astimezone(zone).date()
        last_day = window_end.astimezone(zone).date()
    low = max(1, first_day.toordinal() - 1)
    high = min(date.max.toordinal(), last_day.toordinal() + 1)
    for key in overrides:
        original_day = key.astimezone(zone).date() if zone else key
        low, high = min(low, original_day.toordinal()), max(high, original_day.toordinal())
    day_start = start.astimezone(zone).date() if zone else start
    index = 0 if count is not None or frequency == "RDATE" else rec._start_index(
        day_start, low, frequency, interval)
    wall_time = start.astimezone(zone).replace(tzinfo=None).time() if zone else None
    candidates = set(included)
    candidates.add(start)
    checked = generated = 0
    while frequency != "RDATE":
        checked += 1
        if checked > rec.MAX_WORK:
            raise rec.UnsupportedRecurrence("The expansion work limit was reached.")
        day = rec._period_day(day_start, frequency, interval, index)
        index += 1
        if day is None:
            break
        if day is False:
            continue
        if day.toordinal() > high:
            break
        if zone:
            moment = rec._wall(datetime.combine(day, wall_time), zone, embedded)
            if moment is None:  # RFC 5545 ignores nonexistent local recurrence times.
                continue
            moment = moment.astimezone(timezone.utc)
        else:
            moment = day
        if until is not None and moment > until:
            break
        generated += 1
        if count is not None and generated > count:
            break
        if day.toordinal() >= low or moment in overrides:
            candidates.add(moment)
            if len(candidates) > rec.MAX_RESULTS:
                raise rec.UnsupportedRecurrence("The occurrence limit was reached.")
    if not set(overrides).issubset(candidates):
        raise rec.UnsupportedRecurrence("An override could not be matched to the recurrence.")
    title = rec._component_title(master)
    found = []
    for original in candidates - excluded:
        replacement = overrides.get(original, _MISSING)
        if replacement is None:
            continue
        if replacement is _MISSING:
            actual_start, actual_end, actual_title = original, original + duration, title
            link_source = master
        else:
            actual_start, actual_end, actual_title = replacement
            link_source = _link_component(override_components[original], master)
        if not _overlaps(actual_start, actual_end, window_start, window_end, all_day_zone):
            continue
        if zone is not None:
            rec._check_instant(actual_start, zone, embedded)
            rec._check_instant(actual_end, zone, embedded)
        found.append((original, actual_start, actual_end, actual_title, link_source))
    return zone, found


def _records(calendar_url, calendar_name, uid, zone, found):
    records = []
    for original, start, end, title, link_source in found:
        recurrence_id = None if original is None else _recurrence_id(original)
        url, provider, link_status = _meeting_link(link_source)
        timed = zone is not None
        records.append(ICloudReminderEvent(
            occurrence_id=_occurrence_id(calendar_url, uid, recurrence_id),
            calendar_name=calendar_name, uid=uid, recurrence_id=recurrence_id, title=title,
            start=start.astimezone(zone) if timed else start,
            end=end.astimezone(zone) if timed else end,
            all_day=not timed,
            time_zone=(getattr(zone, "key", None) or "UTC") if timed else None,
            meeting_url=url, meeting_provider=provider, link_status=link_status,
        ))
    return records


def _cancelled(component):
    return str(component.get("status", "")).upper() == "CANCELLED"


def _calendar(calendar, window_start, window_end, all_day_zone, events, issues):
    """Collect one calendar; return the number of cancelled resources skipped."""
    from icalendar import Calendar

    name = " ".join(str(calendar.name or "").split()) or "(Unnamed calendar)"
    try:
        calendar_url = str(calendar.url)
        cloud._apple_url(calendar_url)
        resources = cloud.list_events(calendar)
    except Exception:
        issues.append(ICloudFeedIssue("calendar_failed", name, None,
                                      "This calendar could not be loaded."))
        return 0
    if len(resources) > rec.MAX_WORK:
        issues.append(ICloudFeedIssue("limit", name, None,
                                      "This calendar has too many events to inspect safely."))
        return 0
    parsed_resources, uid_counts, uncertain = [], {}, False
    for resource in resources:
        try:
            parsed = Calendar.from_ical(resource.data)
            components = parsed.walk("VEVENT")
        except Exception:
            components = None
        if not components:
            uncertain = True
            issues.append(ICloudFeedIssue("uninspected", name, None,
                                          "An event could not be read."))
            continue
        uids = {_uid(component) for component in components}
        if None in uids:
            uncertain = True
        for uid in uids - {None}:
            uid_counts[uid] = uid_counts.get(uid, 0) + 1
        parsed_resources.append((parsed, components, uids))
    cancelled = 0
    for parsed, components, uids in parsed_resources:
        masters = [item for item in components if "recurrence-id" not in item]
        title = rec._component_title(masters[0] if masters else components[0])
        recurring = any(key in item for item in components for key in _RECURRENCE_KEYS)
        try:
            if None in uids or len(uids) != 1:
                raise rec.UnsupportedRecurrence("The event has no single unambiguous UID.")
            uid = next(iter(uids))
            if uid_counts[uid] > 1:
                raise rec.UnsupportedRecurrence(
                    "Multiple events share this UID; detached exceptions may exist.")
            if len(masters) == 1 and _cancelled(masters[0]):
                cancelled += 1
                continue
            if any("dtend" not in item for item in masters):
                raise rec.UnsupportedRecurrence("Events without an end time are not supported.")
            if recurring:
                if uncertain:
                    raise rec.UnsupportedRecurrence(
                        "Some events in this calendar could not be inspected; "
                        "they may contain recurrence exceptions.")
                zone, found = _series(parsed, components, window_start, window_end, all_day_zone)
            else:
                if len(components) != 1:
                    raise rec.UnsupportedRecurrence("The event has multiple components.")
                zone, found = _single(parsed, components[0], window_start, window_end,
                                      all_day_zone)
            events.extend(_records(calendar_url, name, uid, zone, found))
        except rec.UnsupportedRecurrence as exc:
            issues.append(ICloudFeedIssue("unsupported", name, title, str(exc)))
        except Exception:
            issues.append(ICloudFeedIssue("unsupported", name, title,
                                          "The event has invalid or unsupported dates."))
    return cancelled


def _sort_key(all_day_zone):
    def key(event):
        start = event.start
        if not isinstance(start, datetime):
            start = datetime.combine(start, time(), all_day_zone)
        return start.astimezone(timezone.utc), event.title.casefold(), event.occurrence_id
    return key


def _message(status, events, issues, cancelled):
    if status == "complete":
        text = f"{len(events)} iCloud occurrences loaded."
    else:
        text = (f"{len(events)} iCloud occurrences loaded; {len(issues)} items could not be "
                "included. Open Apple Calendar to review them.")
    if cancelled:
        text += f" {cancelled} cancelled events were skipped."
    return text


def fetch_icloud_reminder_events(email, password, window_start, window_end, *, enabled,
                                 all_day_zone=None):
    """Fetch iCloud occurrences overlapping ``[window_start, window_end)``.

    Blocking; call it from a worker thread only. ``enabled`` and the
    credentials come from the caller; when disabled nothing is contacted.
    All-day dates are placed in the window using ``all_day_zone`` (default:
    ``window_start.tzinfo``). Unsupported or unreadable events are reported in
    ``issues`` and make the status ``partial``; failures to connect return
    ``error``. Invalid windows raise ``ValueError``.
    """
    if threading.current_thread() is threading.main_thread():
        raise RuntimeError("Fetch iCloud reminder events on a worker thread.")
    all_day_zone = _validate_window(window_start, window_end, all_day_zone)

    def result(status, message, events=(), issues=(), cancelled=0):
        return ICloudReminderFeed(status, tuple(events), tuple(issues), message,
                                  window_start, window_end, cancelled)

    if not enabled:
        return result("disabled", "iCloud reminders are off because the iCloud account is disabled.")
    try:
        import icalendar  # noqa: F401
    except ImportError:
        return result("error", "iCloud calendar support is missing. "
                      "Install the iCloud optional dependencies.")
    try:
        client, _, calendars = cloud.connect(email, password)
    except cloud.ICloudError as exc:
        return result("error", str(exc))
    except Exception:
        return result("error", "Could not connect to iCloud.")
    events, issues, cancelled = [], [], 0
    try:
        for calendar in calendars:
            cancelled += _calendar(calendar, window_start, window_end, all_day_zone,
                                   events, issues)
    finally:
        with suppress(Exception):
            client.close()
    events.sort(key=_sort_key(all_day_zone))
    if len(events) > MAX_EVENTS:
        del events[MAX_EVENTS:]
        issues.append(ICloudFeedIssue("limit", "", None,
                                      f"Only the first {MAX_EVENTS} occurrences are included; "
                                      "narrow the window."))
    status = "partial" if issues else "complete"
    return result(status, _message(status, events, issues, cancelled), events, issues, cancelled)
