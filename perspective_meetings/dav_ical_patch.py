"""Lossless edits to a restricted subset of iCalendar event properties."""

from icalendar import Calendar, Event

from . import icloud_calendar
from .library import validate_url


class UnsafeEvent(ValueError):
    """The event cannot be edited without risking its other data."""


def details_for(raw, etag):
    class LoadedEvent:
        def __init__(self):
            self.data = raw.decode("utf-8")
            self.etag = etag

        def load(self, **_kwargs):
            return None

    return icloud_calendar.load_event(
        LoadedEvent(), allow_all_day=True, allow_complex_recurrence=True
    )


def _header(line):
    quoted = False
    for index, value in enumerate(line):
        if value == 34:
            quoted = not quoted
        elif value == 58 and not quoted:
            header = line[:index]
            name = header.split(b";", 1)[0].upper()
            return header, name, line[index + 1:]
    raise UnsafeEvent("Invalid content line.")


def _groups(raw):
    if not isinstance(raw, bytes) or not raw.endswith(b"\r\n"):
        raise UnsafeEvent("Invalid line endings.")
    lines = raw.splitlines(keepends=True)
    if any(not line.endswith(b"\r\n") for line in lines):
        raise UnsafeEvent("Invalid line endings.")
    groups = []
    for line in lines:
        if line.startswith((b" ", b"\t")):
            if not groups:
                raise UnsafeEvent("Invalid folded line.")
            groups[-1].append(line)
        else:
            groups.append([line])
    return groups


def _unfold(group):
    return group[0][:-2] + b"".join(line[1:-2] for line in group[1:])


def _fold(line):
    result = []
    limit = 75
    while len(line) > limit:
        end = limit
        while end and (line[end] & 0xC0) == 0x80:
            end -= 1
        if not end:
            raise UnsafeEvent("Invalid UTF-8.")
        result.append(line[:end] + b"\r\n")
        line = line[end:]
        limit = 74
        line = b" " + line
        limit = 75
    return b"".join(result) + line + b"\r\n"


def patch(raw, etag, changes):
    if (not isinstance(changes, dict) or not changes
            or set(changes) - {"title", "location", "description", "meeting_url", "start", "end"}):
        raise UnsafeEvent("Choose supported changes.")
    if any(not isinstance(value, str) for value in changes.values()):
        raise UnsafeEvent("Invalid event value.")
    if any(len(value.encode("utf-8")) > 1024 * 1024 for value in changes.values()):
        raise UnsafeEvent("An event value is too large.")
    if "title" in changes and not changes["title"].strip():
        raise UnsafeEvent("Enter an event title.")
    if "meeting_url" in changes and changes["meeting_url"] and not validate_url(changes["meeting_url"]):
        raise UnsafeEvent("Enter a valid meeting link.")
    if any(any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in value)
           for value in changes.values()):
        raise UnsafeEvent("Invalid control character.")
    if bool({"start", "end"} & set(changes)) and not {"start", "end"} <= set(changes):
        raise UnsafeEvent("Start and end must be changed together.")

    details = details_for(raw, etag)
    if "start" in changes:
        if details["repeat"] != "None":
            raise UnsafeEvent("Dates of repeating events cannot be changed here.")
        if details["all_day"]:
            start, end, _, _ = icloud_calendar.all_day_dates(
                changes["start"], changes["end"], "None", 1, 1)
        else:
            start, end, _, _ = icloud_calendar.event_times(
                changes["start"], changes["end"], details["zone"], "None", 1, 1)

    parsed = Calendar.from_ical(raw)
    components = parsed.walk("VEVENT")
    if len(components) != 1:
        raise UnsafeEvent("Unsupported event.")
    item = components[0]
    wanted = {"title": "SUMMARY", "location": "LOCATION", "description": "DESCRIPTION",
              "meeting_url": "URL", "start": "DTSTART", "end": "DTEND"}
    replacements = {}
    for name, value in changes.items():
        key = wanted[name]
        old = item.get(key)
        if isinstance(old, list):
            raise UnsafeEvent("Multiple editable properties.")
        allowed = {"LANGUAGE"} if name in ("title", "location", "description") else (
            {"TZID", "VALUE"} if name in ("start", "end") else set())
        if old is not None and set(old.params) - allowed:
            raise UnsafeEvent("Unsupported property parameters.")
        if name in ("start", "end"):
            value = start if name == "start" else end
        if value == "" and name in ("location", "description", "meeting_url"):
            replacements[key.encode()] = None
        else:
            new = Event()
            new.add(key, value)
            replacements[key.encode()] = new[key].to_ical()

    groups = _groups(raw)
    stack, found, result = [], set(), []
    for group in groups:
        line = _unfold(group)
        header, name, value = _header(line)
        if name == b"BEGIN":
            stack.append(value.upper())
        if name == b"END" and value.upper() == b"VEVENT" and stack == [b"VCALENDAR", b"VEVENT"]:
            for key, new_value in replacements.items():
                if key not in found and new_value is not None:
                    result.append(_fold(key + b":" + new_value))
            found.update(replacements)
        if stack == [b"VCALENDAR", b"VEVENT"] and name in replacements:
            if name in found:
                raise UnsafeEvent("Multiple editable properties.")
            found.add(name)
            new_value = replacements[name]
            if new_value is not None:
                result.append(_fold(header + b":" + new_value))
        else:
            result.extend(group)
        if name == b"END" and (not stack or stack.pop() != value.upper()):
            raise UnsafeEvent("Invalid component nesting.")
    if stack or found != set(replacements):
        raise UnsafeEvent("Incomplete event.")
    updated = b"".join(result)
    Calendar.from_ical(updated)
    return updated
