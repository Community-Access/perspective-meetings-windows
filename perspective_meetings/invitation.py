"""Conservative, offline extraction from pasted meeting invitations."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from html import unescape
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_INVITATION_LENGTH = 1_000_000
_URL = re.compile(r'https://[^\s<>"]+', re.IGNORECASE)
_DATE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?![\d:Zz+-])"
    r"(?:[ \t]*(?:AM|PM)\b)?(?![ \t]*(?:P\.?M|A\.?M(?!erica/)))|"
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember|t)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)\s+\d{1,2},?\s+\d{4}\s+\d{1,2}:\d{2}\s*(?:AM|PM))\b",
    re.IGNORECASE,
)
# The pattern finds zone-like words case-insensitively, but each IANA name is then
# looked up with ZoneInfo, which is case-sensitive. That is deliberate: IANA names have
# one canonical spelling ("America/New_York"), which every invitation generator writes.
# A miscased "america/new_york" is not recognised, so the time is reported as having
# no zone and the person is asked, rather than guessed: tzdata lookups differ between
# platforms, and a wrong zone silently moves a meeting. Only the plain words "Arizona"
# and "UTC" are mapped whatever their case.
_ZONE = re.compile(r"\b(?:America/[A-Za-z_]+|Europe/[A-Za-z_]+|"
                   r"Asia/[A-Za-z_]+|Australia/[A-Za-z_]+|Pacific/[A-Za-z_]+|"
                   r"UTC(?!\s*[+-]\s*\d)|Arizona)\b",
                   re.IGNORECASE)
_FIELD = re.compile(
    r"^(\s*)((?:meeting\s+)?(?:topic|time)|subject|meeting title|title)\s*:\s*(.*)$",
    re.IGNORECASE,
)
_MONTH = re.compile(
    r"^(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember|t)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)$",
    re.IGNORECASE,
)
_EMAIL_HEADER = re.compile(r"^(?:sent|date|received)\s*:", re.IGNORECASE)
_ENTITY = re.compile(r"&(?:#[xX][0-9a-fA-F]+|#\d+|[A-Za-z][A-Za-z0-9]+);")


@dataclass(frozen=True)
class Link:
    url: str = field(repr=False)
    kind: str = "Meeting link"


@dataclass(frozen=True)
class Occurrence:
    start: datetime
    zone: str | None


WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MAX_EXPANSION = 5000
# The iCloud event form repeats on the start's weekday or day of the month only.
FORM_MAX_INTERVAL = 30
FORM_MIN_COUNT = 2
FORM_MAX_COUNT = 366
FORM_REPEAT_LIMITS = ("this form repeats only on the start's weekday or day of the month, "
                      f"up to {FORM_MAX_COUNT} times")


def ordinal(number):
    """Return "1st", "2nd", "3rd", "4th", "11th", "21st" and so on."""
    if 10 <= number % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


@dataclass(frozen=True)
class Repeat:
    """A repeat stated explicitly by the invitation, checked against its single start.

    ``weekdays`` uses ``date.weekday()`` numbers (Monday is 0) and is set only for
    weekly repeats; ``month_day`` only for monthly repeats. ``count`` includes the
    first occurrence; ``until`` is the inclusive last date. At least one is set.
    """
    frequency: str
    interval: int = 1
    weekdays: tuple[int, ...] = ()
    month_day: int | None = None
    count: int | None = None
    until: date | None = None
    source_text: str = field(default="", compare=False, repr=False)

    def describe(self):
        """Plain-language summary, for example "every day, 365 occurrences"."""
        if self.frequency == "daily":
            text = "every day" if self.interval == 1 else f"every {self.interval} days"
        elif self.frequency == "weekly":
            if self.interval == 1 and self.weekdays == (0, 1, 2, 3, 4):
                text = "every weekday, Monday to Friday"
            else:
                names = [WEEKDAY_NAMES[day] for day in self.weekdays]
                days = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
                text = ("every week" if self.interval == 1
                        else f"every {self.interval} weeks") + " on " + days
        else:
            text = ("every month" if self.interval == 1
                    else f"every {self.interval} months") + f" on the {ordinal(self.month_day)} of the month"
        until = (None if self.until is None
                 else f"until {self.until:%B} {self.until.day}, {self.until.year}")
        if self.count is not None and until is not None:
            text += f", {self.count} occurrences ({until})"
        elif self.count is not None:
            text += f", {self.count} occurrences"
        elif until is not None:
            text += f", {until}"
        return text

    def dates(self, start):
        """Yield occurrence dates from ``start`` (a date), without count or until limits."""
        if self.frequency == "daily":
            for index in range(_MAX_EXPANSION):
                yield start + timedelta(days=index * self.interval)
        elif self.frequency == "weekly":
            week = start - timedelta(days=start.weekday())
            for _ in range(_MAX_EXPANSION):
                for day in self.weekdays:
                    current = week + timedelta(days=day)
                    if current >= start:
                        yield current
                week += timedelta(weeks=self.interval)
        else:
            month_index = start.year * 12 + start.month - 1
            for _ in range(_MAX_EXPANSION):
                try:
                    yield date(month_index // 12, month_index % 12 + 1, self.month_day)
                except ValueError:
                    pass  # Months without the day are skipped, as in iCalendar.
                month_index += self.interval

    def total(self, start):
        """Total occurrences from ``start``; derived from ``until`` when no count is stated."""
        if self.count is not None:
            return self.count
        total = 0
        for current in self.dates(start):
            if current > self.until:
                return total
            total += 1
        return None

    def simple_rule(self, start):
        """Return (frequency, interval, total) when the repeat is a plain rule anchored on
        ``start`` (a date): daily; weekly on the start's weekday only; monthly on the
        start's day. Return None when it needs more, such as several weekdays."""
        if self.frequency == "weekly" and self.weekdays != (start.weekday(),):
            return None
        if self.frequency == "monthly" and self.month_day != start.day:
            return None
        total = self.total(start)
        return None if total is None else (self.frequency, self.interval, total)

    def form_rule(self, start):
        """Return (frequency, interval, total) when the event form can hold this repeat
        from ``start`` (a date or datetime): a simple rule with an interval of 1-30 and
        2-366 occurrences. Return None when it must be set by hand."""
        if isinstance(start, datetime):
            start = start.date()
        rule = self.simple_rule(start)
        if rule is None:
            return None
        _frequency, interval, total = rule
        if not 1 <= interval <= FORM_MAX_INTERVAL or not FORM_MIN_COUNT <= total <= FORM_MAX_COUNT:
            return None
        return rule

    def fits_simple_form(self, start):
        """Whether the event form can fill in this repeat; see ``form_rule``."""
        return self.form_rule(start) is not None


@dataclass(frozen=True)
class Invitation:
    title: str | None
    links: tuple[Link, ...]
    occurrences: tuple[Occurrence, ...]
    warnings: tuple[str, ...]
    repeat: Repeat | None = None


_NAMED_ZONES = {
    "eastern": "America/New_York", "central": "America/Chicago",
    "mountain": "America/Denver", "pacific": "America/Los_Angeles",
}
# Zoom and Outlook write North American zones as e.g. "Eastern Time (US and Canada)",
# which names one DST-observing IANA zone. Bare "Eastern time" or "EST" stay ambiguous.
_NAMED_ZONE = re.compile(
    r"\b(Eastern|Central|Mountain|Pacific)\s+(?:Standard\s+|Daylight\s+)?Time\s*"
    r"\(\s*US\s*(?:and|&)\s*Canada\s*\)", re.IGNORECASE)
# Outlook writes a zone as its Windows display name, for example "(UTC-05:00) Eastern
# Time (US & Canada)". Only names that map to one IANA zone are listed, each with its
# standard offset; a different stated offset makes the zone ambiguous.
_OUTLOOK_ZONES = (
    ("-10:00", "Hawaii", "Pacific/Honolulu"),
    ("-09:00", "Alaska", "America/Anchorage"),
    ("-08:00", "Pacific Time (US & Canada)", "America/Los_Angeles"),
    ("-07:00", "Mountain Time (US & Canada)", "America/Denver"),
    ("-07:00", "Arizona", "America/Phoenix"),
    ("-06:00", "Central Time (US & Canada)", "America/Chicago"),
    ("-06:00", "Saskatchewan", "America/Regina"),
    ("-05:00", "Eastern Time (US & Canada)", "America/New_York"),
    ("-04:00", "Atlantic Time (Canada)", "America/Halifax"),
    ("-03:30", "Newfoundland", "America/St_Johns"),
    ("", "Coordinated Universal Time", "UTC"),
    ("+00:00", "Dublin, Edinburgh, Lisbon, London", "Europe/London"),
    ("+01:00", "Amsterdam, Berlin, Bern, Rome, Stockholm, Vienna", "Europe/Berlin"),
    ("+01:00", "Belgrade, Bratislava, Budapest, Ljubljana, Prague", "Europe/Budapest"),
    ("+01:00", "Brussels, Copenhagen, Madrid, Paris", "Europe/Paris"),
    ("+01:00", "Sarajevo, Skopje, Warsaw, Zagreb", "Europe/Warsaw"),
    ("+02:00", "Athens, Bucharest", "Europe/Bucharest"),
    ("+02:00", "Helsinki, Kyiv, Riga, Sofia, Tallinn, Vilnius", "Europe/Helsinki"),
)


def _display_name_pattern(name):
    return "".join(r"\s*" if char == " " else r"(?:&|and)" if char == "&" else re.escape(char)
                   for char in name)


_OUTLOOK_ZONE = re.compile(
    r"\(\s*UTC\s*(?P<offset>[+-]\s*\d{1,2}:\d{2})?\s*\)\s*(?P<name>"
    + "|".join(f"(?:{_display_name_pattern(name)})" for _offset, name, _iana in _OUTLOOK_ZONES)
    + r")(?![A-Za-z])", re.IGNORECASE)


def _outlook_zones(text):
    """Return the IANA zones of Outlook display names in ``text``, or None on a conflict."""
    found = set()
    for match in _OUTLOOK_ZONE.finditer(text):
        entry = next((item for item in _OUTLOOK_ZONES
                      if re.fullmatch(_display_name_pattern(item[1]), match.group("name"),
                                      re.IGNORECASE)), None)
        stated = ""
        if match.group("offset"):
            sign, hours, minutes = re.fullmatch(
                r"([+-])\s*(\d{1,2}):(\d{2})", match.group("offset")).groups()
            stated = f"{sign}{int(hours):02d}:{minutes}"
        if entry is not None and entry[2] == "UTC" and stated in ("+00:00", "-00:00"):
            stated = ""
        if entry is None or stated != entry[0]:
            return None
        found.add(entry[2])
    return found


def _zone(text):
    outlook = _outlook_zones(text)
    if outlook is None:
        return None
    text = _OUTLOOK_ZONE.sub(" ", text)
    named = {_NAMED_ZONES[match.group(1).casefold()] for match in _NAMED_ZONE.finditer(text)}
    named |= outlook
    text = _NAMED_ZONE.sub(" ", text)
    if re.search(
        r"\b(?:PST|PDT|MST|MDT|CST|CDT|EST|EDT|"
        r"(?:Pacific|Mountain|Central|Eastern)\s+(?:standard\s+|daylight\s+)?time)\b",
        text, re.IGNORECASE,
    ):
        return None
    found = set()
    for match in _ZONE.finditer(text):
        value = match.group()
        if value.casefold() == "arizona":
            value = "America/Phoenix"
        elif value.casefold() == "utc":
            value = "UTC"
        try:
            found.add(ZoneInfo(value).key)
        except ZoneInfoNotFoundError:
            return None
    found |= named
    return next(iter(found)) if len(found) == 1 else None


def _valid_local(start, zone):
    if not zone:
        return True
    tz = ZoneInfo(zone)
    choices = set()
    for fold in (0, 1):
        aware = start.replace(tzinfo=tz, fold=fold)
        utc = aware.astimezone(timezone.utc)
        if utc.astimezone(tz).replace(tzinfo=None) == start:
            choices.add(utc)
    return len(choices) == 1


def _meeting_link(candidate):
    if re.search(r"\s|%(?![0-9A-Fa-f]{2})", candidate):
        return False
    try:
        parts = urlsplit(candidate)
        _ = parts.port
        host = (parts.hostname or "").lower()
        path = parts.path.lower()
        if parts.username is not None or parts.password is not None:
            return False
    except ValueError:
        return False
    if host in {"zoom.us", "zoom.com"} or host.endswith((".zoom.us", ".zoom.com")):
        if _zoom_other_page(path):
            return False
        return bool(re.match(r"^/(?:j|s|my|w)/[^/]+|^/wc/(?:join/[^/]+|[^/]+/join)", path))
    if host in {"teams.microsoft.com", "teams.microsoft.us", "teams.live.com",
                "teams.cloud.microsoft"}:
        return bool(re.match(r"^/(?:l/meetup-join|meet)/[^/]+", path))
    return False


def _zoom_other_page(path):
    """Zoom links that are not meetings: .ics downloads, insights and invitation pages."""
    return bool(re.match(r"^/(?:meeting/[^/]+/ics|launch/|meetings/[^/]+/invitations)", path))


def _known_other_link(candidate):
    try:
        parts = urlsplit(candidate)
        host = (parts.hostname or "").lower()
    except ValueError:
        return False
    zoom = host in {"zoom.us", "zoom.com"} or host.endswith((".zoom.us", ".zoom.com"))
    return zoom and _zoom_other_page(parts.path.lower())


def _same_meeting_key(candidate):
    """Variants such as "Join and take notes" (&mynotes=on) are the same meeting."""
    parts = urlsplit(candidate)
    query = [item for item in parts.query.split("&")
             if item and not item.lower().startswith("mynotes=")]
    return ((parts.hostname or "").lower(), parts.path, "&".join(sorted(query)))


def _unescape_entities(text):
    return _ENTITY.sub(lambda match: unescape(match.group()), text)


def _unfold_fields(plain):
    source = [re.sub(r"(\*\*|__|`)(.+?)\1", r"\2", line)
              for line in plain.splitlines()]
    lines = []
    index = 0
    while index < len(source):
        line = source[index]
        match = _FIELD.match(line)
        if not match:
            lines.append(line.strip())
            index += 1
            continue
        indent, label, value = match.groups()
        piped = value.startswith("|")
        value = value[1:].strip() if piped else value.strip()
        if piped:
            is_title = re.sub(r"\s+", " ", label).lower() not in ("time", "meeting time")
            while index + 1 < len(source):
                following = source[index + 1]
                content = following.strip()
                next_indent = len(following) - len(following.lstrip())
                if (not content or next_indent <= len(indent) or _FIELD.match(following)
                        or _URL.search(content) or content.startswith(("-", "*", "["))
                        or re.match(r"^(?:join|start|when|where|passcode|password|dial)\b",
                                    content, re.IGNORECASE)):
                    break
                if not is_title:
                    if not value and not (_MONTH.fullmatch(content) or _DATE.search(content)):
                        break
                    if value and not (_MONTH.fullmatch(value) and re.match(r"\d{1,2}\b", content)):
                        break
                value = (value + " " + content).strip()
                index += 1
                if not is_title and _DATE.search(value):
                    break
        lines.append(f"{label}: {value}")
        index += 1
    return lines


def _markdown_destinations(line):
    """Return exact destinations, masking labels so they cannot become URLs."""
    masked = list(line)
    destinations = []
    incomplete = False
    offset = 0
    while (label_start := line.find("[", offset)) >= 0:
        cursor = label_start + 1
        brackets = 1
        while cursor < len(line) and brackets:
            if line[cursor] == "\\":
                cursor += 2
                continue
            if line[cursor] == "[":
                brackets += 1
            elif line[cursor] == "]":
                brackets -= 1
            cursor += 1
        if brackets:
            break
        if cursor >= len(line) or line[cursor] != "(":
            offset = cursor
            continue
        cursor += 1
        start = cursor
        depth = 1
        escaped = False
        while cursor < len(line) and depth:
            char = line[cursor]
            if char == "\\":
                escaped = True
                cursor += 2
                continue
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            cursor += 1
        if depth:
            masked[label_start:] = " " * (len(line) - label_start)
            incomplete = True
            break
        masked[label_start:cursor] = " " * (cursor - label_start)
        if escaped:
            incomplete = True
        else:
            destinations.append((label_start, line[start:cursor - 1]))
        offset = cursor
    return "".join(masked), destinations, incomplete


_WEEKDAY_WORDS = {
    **{name.casefold(): index for index, name in enumerate(WEEKDAY_NAMES)},
    **{name[:3].casefold(): index for index, name in enumerate(WEEKDAY_NAMES)},
    "tues": 1, "thur": 3, "thurs": 3,
}
_MONTH_NUMBERS = {name: index for index, name in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
# Lines that state a schedule. Any such line that is not recognized exactly makes the
# whole repeat ambiguous, so nothing is offered.
_REPEAT_LINE = re.compile(
    r"^(?:when\s*:\s*)?(?:occurs\s|every\s+(?:\d+\s+|other\s+)?"
    r"(?:days?\b|weeks?\b|months?\b|years?\b|weekdays?\b|mon|tue|wed|thu|fri|sat|sun))",
    re.IGNORECASE)
# Zoom: "Every 2 weeks on Mon, Wed, until Mar 3, 2027, 10 occurrence(s)".
_ZOOM_REPEAT = re.compile(
    r"^every\s+(?:(?P<interval>\d{1,3})\s+)?(?P<unit>day|week|month)(?P<plural>s?)"
    r"(?:\s+on\s+(?P<on>.+?))?"
    r"(?:\s*,\s*until\s+(?P<until>[A-Za-z]+\.?\s+\d{1,2},?\s+\d{4}))?"
    r"(?:\s*,\s*(?P<count>\d{1,4})\s+occurrences?(?:\(s\))?)?\s*\.?$",
    re.IGNORECASE)
# Outlook and Teams: "Occurs every Tuesday effective 1/5/2027 until 3/2/2027 from
# 10:00 AM to 11:00 AM (UTC-07:00) Arizona."
_OUTLOOK_REPEAT = re.compile(
    r"^(?:when\s*:\s*)?occurs\s+(?P<pattern>.+?)\s+effective\s+(?P<effective>\d{1,2}/\d{1,2}/\d{4})"
    r"(?:\s+until\s+(?P<until>\d{1,2}/\d{1,2}/\d{4}))?"
    r"(?:\s+from\s+(?P<time>\d{1,2}:\d{2}\s*(?:AM|PM)?)\s+to\s+\d{1,2}:\d{2}\s*(?:AM|PM)?)?"
    r"(?:\s.*)?$",
    re.IGNORECASE)


def _weekday_list(text):
    """Parse "Mon, Wed", "Monday and Wednesday" or "Monday, Wednesday, and Friday"."""
    days = []
    for part in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", text.strip()):
        day = _WEEKDAY_WORDS.get(part.rstrip(".").casefold())
        if day is None or day in days:
            return None
        days.append(day)
    return tuple(sorted(days)) if days else None


def _month_name_date(text):
    match = re.fullmatch(r"([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})", text.strip())
    if not match or not _MONTH.fullmatch(match.group(1)):
        return None
    try:
        return date(int(match.group(3)), _MONTH_NUMBERS[match.group(1)[:3].casefold()],
                    int(match.group(2)))
    except ValueError:
        return None


def _zoom_repeat(line):
    match = _ZOOM_REPEAT.match(line)
    if not match:
        return None
    interval = int(match.group("interval") or 1)
    unit = match.group("unit").casefold()
    if interval < 1 or bool(match.group("plural")) != (match.group("interval") is not None
                                                       and interval != 1):
        return None
    on = match.group("on")
    weekdays, month_day = (), None
    if unit == "day":
        if on is not None:
            return None
    elif unit == "week":
        weekdays = _weekday_list(on or "")
        if weekdays is None:
            return None
    else:
        day = re.fullmatch(r"the\s+(\d{1,2})(?:st|nd|rd|th)", on or "", re.IGNORECASE)
        if not day or not 1 <= int(day.group(1)) <= 31:
            return None
        month_day = int(day.group(1))
    until = None
    if match.group("until"):
        until = _month_name_date(match.group("until"))
        if until is None:
            return None
    count = int(match.group("count")) if match.group("count") else None
    return Repeat({"day": "daily", "week": "weekly", "month": "monthly"}[unit], interval,
                  weekdays, month_day, count, until, line)


def _outlook_pattern(pattern):
    """Return (frequency, interval, weekdays, month_day) for an Outlook "Occurs" pattern."""
    pattern = re.sub(r"\s+", " ", pattern.strip())
    if match := re.fullmatch(r"every (?:(\d{1,3}) days|day)", pattern, re.IGNORECASE):
        return "daily", int(match.group(1) or 1), (), None
    if re.fullmatch(r"every weekday", pattern, re.IGNORECASE):
        return "weekly", 1, (0, 1, 2, 3, 4), None
    if match := re.fullmatch(r"every (?:(\d{1,3}) weeks on )?(.+)", pattern, re.IGNORECASE):
        weekdays = _weekday_list(match.group(2))
        if weekdays is not None:
            return "weekly", int(match.group(1) or 1), weekdays, None
        return None
    if match := re.fullmatch(r"day (\d{1,2}) of every (?:(\d{1,3}) months|month)",
                             pattern, re.IGNORECASE):
        if 1 <= int(match.group(1)) <= 31:
            return "monthly", int(match.group(2) or 1), (), int(match.group(1))
    return None


def _outlook_repeat(line, start):
    match = _OUTLOOK_REPEAT.match(line)
    if not match or start is None:
        return None
    pattern = _outlook_pattern(match.group("pattern"))
    if pattern is None:
        return None
    if match.group("time"):
        stated = _clock(match.group("time"))
        if stated is None or stated != start.time():
            return None
    # The effective date must be the invitation's start date; the reading (month/day or
    # day/month) that gives that date is also used for the end date.
    first, second, year = (int(part) for part in match.group("effective").split("/"))
    readings = [month_first for month_first in (True, False)
                if (_safe_date(year, first, second) if month_first
                    else _safe_date(year, second, first)) == start.date()]
    if not readings:
        return None
    until = None
    if match.group("until"):
        values = set()
        u_first, u_second, u_year = (int(part) for part in match.group("until").split("/"))
        for month_first in readings:
            values.add(_safe_date(u_year, u_first, u_second) if month_first
                       else _safe_date(u_year, u_second, u_first))
        # An impossible reading (such as month 26) is not a second meaning.
        values.discard(None)
        if len(values) != 1:
            return None
        until = values.pop()
    frequency, interval, weekdays, month_day = pattern
    return Repeat(frequency, interval, weekdays, month_day, None, until, line)


def _safe_date(year, month, day):
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _clock(text):
    """Parse "9:00 AM" or "13:30"; return a time or None."""
    clock = re.sub(r"\s+", " ", text.strip()).upper()
    clock = re.sub(r"(\d)(AM|PM)$", r"\1 \2", clock)
    try:
        return (datetime.strptime(clock, "%I:%M %p") if clock.endswith(("AM", "PM"))
                else datetime.strptime(clock, "%H:%M")).time()
    except ValueError:
        return None


def _effective_date(text):
    """Read an Outlook "effective" date such as 1/13/2027 only when it has one reading.

    Returns (date, None), (None, warning) when month and day could be swapped, or
    (None, None) when the date is invalid."""
    first, second, year = (int(part) for part in text.split("/"))
    if first == second:
        return _safe_date(year, first, second), None
    if first <= 12 and second <= 12:
        month_first, day_first = date(year, first, second), date(year, second, first)
        return None, (f"The start date {text} could mean {month_first:%B} {month_first.day} "
                      f"or {day_first:%B} {day_first.day}; enter the date yourself.")
    if first <= 12:
        return _safe_date(year, first, second), None
    if second <= 12:
        return _safe_date(year, second, first), None
    return None, None


def _repeat_line_starts(lines, zone_for):
    """Start occurrences stated only by Outlook/Teams "Occurs … effective … from …" lines.

    Returns (occurrences, warnings, invalid). Nothing is returned when the lines disagree
    or any effective date could be read two ways."""
    found, warnings, invalid = [], [], False
    for raw in lines:
        line = re.sub(r"\s+", " ", raw).strip()
        match = _OUTLOOK_REPEAT.match(line)
        if (not match or not match.group("time")
                or _outlook_pattern(match.group("pattern")) is None):
            continue
        day, warning = _effective_date(match.group("effective"))
        clock = _clock(match.group("time"))
        if warning:
            if warning not in warnings:
                warnings.append(warning)
            continue
        if day is None or clock is None:
            invalid = True
            continue
        start = datetime.combine(day, clock)
        zone = zone_for(line)
        if not _valid_local(start, zone):
            invalid = True
            continue
        occurrence = Occurrence(start, zone)
        if occurrence not in found:
            found.append(occurrence)
    if warnings or invalid or len(found) != 1:
        return [], warnings, invalid
    return found, warnings, invalid


def _checked_repeat(repeat, start):
    """Keep a repeat only if it is bounded, consistent with its start and self-consistent."""
    first = start.date()
    if repeat.interval < 1 or (repeat.count is None and repeat.until is None):
        return None
    if repeat.frequency == "weekly" and first.weekday() not in repeat.weekdays:
        return None
    if repeat.frequency == "monthly" and first.day != repeat.month_day:
        return None
    if repeat.until is not None and repeat.until < first:
        return None
    if repeat.until is not None:
        derived = Repeat(repeat.frequency, repeat.interval, repeat.weekdays,
                         repeat.month_day, None, repeat.until).total(first)
        if derived is None or (repeat.count is not None and derived != repeat.count):
            return None
        if derived < 2:
            return None
    elif repeat.count < 2:
        return None
    return repeat


def _stated_repeat(lines, occurrences):
    """Return the one explicit repeat, or None when absent, unsupported or ambiguous."""
    stated = [re.sub(r"\s+", " ", line).strip() for line in lines]
    stated = [line for line in stated if _REPEAT_LINE.match(line)]
    if not stated or len(occurrences) != 1:
        return None
    start = occurrences[0].start
    repeats = []
    for line in stated:
        repeat = _zoom_repeat(line) or _outlook_repeat(line, start)
        if repeat is None or _checked_repeat(repeat, start) is None:
            return None
        repeats.append(repeat)
    # Several lines (for example Zoom's and Outlook's) may state the same schedule; they
    # must agree on the pattern, the stated count, the stated end and the total.
    patterns = {(item.frequency, item.interval, item.weekdays, item.month_day,
                 item.total(start.date())) for item in repeats}
    counts = {item.count for item in repeats if item.count is not None}
    untils = {item.until for item in repeats if item.until is not None}
    if len(patterns) != 1 or len(counts) > 1 or len(untils) > 1:
        return None
    first = repeats[0]
    return Repeat(first.frequency, first.interval, first.weekdays, first.month_day,
                  next(iter(counts), None), next(iter(untils), None), first.source_text)


def parse_invitation(text):
    """Extract candidates; never infer recurrence, year, duration or missing zone.

    A repeat is offered only when the invitation states it explicitly in a supported
    Zoom, Outlook or Teams phrasing, it has an end, and it matches the single start.
    When no other start is stated, an Outlook/Teams "Occurs … effective <date> … from
    <time>" line gives it, but only if the date cannot be read as both month/day and
    day/month.
    """
    if len(text) > MAX_INVITATION_LENGTH:
        raise ValueError("Invitation is too large to preview.")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    html_content = bool(re.search(r"<(?:a|p|div|span|br|li|tr)\b", text, re.IGNORECASE))
    # Preserve links in HTML attributes, without fetching or rendering HTML.
    hrefs = [(_unescape_entities(match.group(2)),
              text[max(0, match.start() - 160):match.end() + 160].lower())
             for match in re.finditer(r"""(?i)\bhref\s*=\s*(["'])(https://[^\r\n]*?)\1""", text)]
    plain = re.sub(r"(?i)<br\s*/?>|</(?:p|div|li|tr)>", "\n", text)
    # Outlook's plain-text form writes links as "<https://…>"; keep them, they aren't tags.
    plain = re.sub(r"(?i)<(https://[^\s<>\"]+)>", r" \1 ", plain)
    plain = re.sub(r"<[^>]*>", "", plain)
    decoded_plain = _unescape_entities(plain)
    lines = [line for line in _unfold_fields(decoded_plain)
             if not _EMAIL_HEADER.match(line)]

    titles = []
    has_topic = any(re.match(r"^(?:meeting\s+)?topic\s*:\s*\S", line, re.IGNORECASE)
                    for line in lines)
    for index, line in enumerate(lines):
        match = re.match(r"^(topic|meeting topic|subject|meeting title|title)\s*:\s*(.*)$",
                         line, re.IGNORECASE)
        if match and has_topic and match.group(1).casefold() == "subject":
            continue
        if match:
            value = match.group(2).strip()
            if not value and index + 1 < len(lines) and not re.match(
                    r"^[^:]{1,40}:", lines[index + 1]):
                value = lines[index + 1].strip()
            if value and value not in titles:
                titles.append(value)
    registrations = re.finditer(
        r"\bThank you for registering for\s+(.{1,200}?)\.\s+"
        r"You can find\s+information about this meeting below\.",
        decoded_plain, re.IGNORECASE | re.DOTALL,
    )
    for match in registrations:
        value = re.sub(r"\s+", " ", match.group(1)).strip()
        if value and value not in titles:
            titles.append(value)

    links = []
    seen = set()
    seen_meetings = set()
    incomplete_link = False
    plain_lines = plain.splitlines()
    for index, line in enumerate(plain_lines):
        previous = plain_lines[index - 1] if index else ""
        context = ((previous if not _URL.search(previous) else "") + " " + line).lower()
        masked, markdown, incomplete = _markdown_destinations(line)
        incomplete_link = incomplete_link or incomplete
        candidates = [(position, candidate, True) for position, candidate in markdown]
        candidates += [(match.start(), match.group(), False) for match in _URL.finditer(masked)]
        for position, candidate, is_markdown in sorted(candidates):
            following = plain_lines[index + 1].strip() if index + 1 < len(plain_lines) else ""
            if (line[position:position + len(candidate)] == candidate
                    and not line[position + len(candidate):].strip()
                    and re.fullmatch(r"[A-Za-z0-9_%+/=-]+", following)):
                incomplete_link = True
                continue
            if is_markdown or html_content:
                candidate = _unescape_entities(candidate)
            if not _meeting_link(candidate):
                if (("zoom." in candidate.lower() or "teams." in candidate.lower())
                        and not _known_other_link(candidate)):
                    incomplete_link = True
                continue
            if _same_meeting_key(candidate) in seen_meetings:
                continue
            if candidate not in seen:
                seen_meetings.add(_same_meeting_key(candidate))
                kind = ("Alternative host/start link" if re.search(
                    r"alternative.host|alternate.host|start (?:the )?meeting", context)
                    else "Join/meeting link")
                links.append(Link(candidate, kind))
                seen.add(candidate)
    for candidate, context in hrefs:
        if (_meeting_link(candidate) and candidate not in seen
                and _same_meeting_key(candidate) not in seen_meetings):
            seen_meetings.add(_same_meeting_key(candidate))
            kind = ("Alternative host/start link" if re.search(
                r"alternative.host|alternate.host|start (?:the )?meeting", context)
                else "Join/meeting link")
            links.append(Link(candidate, kind))
            seen.add(candidate)

    zone_lines = []
    for index, line in enumerate(lines):
        if _DATE.search(line) or re.match(
                r"^(?:meeting\s+time|time|time zone|timezone|when)\b", line, re.IGNORECASE):
            zone_lines.append(line)
            if line.endswith(":") and index + 1 < len(lines):
                zone_lines.append(lines[index + 1])
    common_zone = _zone("\n".join(zone_lines))
    occurrences = []
    seen_occurrences = set()
    invalid = False
    for line in lines:
        for match in _DATE.finditer(line):
            raw = re.sub(r"\s+", " ", match.group()).replace(",", "")
            try:
                if re.match(r"\d{4}-", raw):
                    if re.search(r"(?:AM|PM)$", raw, re.IGNORECASE):
                        timestamp = re.sub(r"\s*(AM|PM)$", r" \1", raw, flags=re.IGNORECASE)
                        start = datetime.strptime(timestamp[:10] + " " + timestamp[11:],
                                                  "%Y-%m-%d %I:%M %p")
                    else:
                        start = datetime.fromisoformat(raw)
                else:
                    try:
                        start = datetime.strptime(raw, "%b %d %Y %I:%M %p")
                    except ValueError:
                        start = datetime.strptime(raw, "%B %d %Y %I:%M %p")
            except ValueError:
                invalid = True
                continue
            zone = _zone(line) or common_zone
            if not _valid_local(start, zone):
                invalid = True
                continue
            occurrence = Occurrence(start, zone)
            if occurrence not in seen_occurrences:
                occurrences.append(occurrence)
                seen_occurrences.add(occurrence)
    start_notes = []
    if not occurrences and not invalid:
        # Outlook and Teams may state the start only in their "Occurs … effective <date>
        # … from <time>" line; use it when the date can be read only one way.
        occurrences, start_notes, invalid = _repeat_line_starts(
            lines, lambda line: _zone(line) or common_zone)
        if occurrences:
            start_notes.append("Start date and time taken from the invitation's repeat line; "
                               "check them.")
    warnings = list(start_notes)
    if len(titles) != 1:
        warnings.append("Title missing or ambiguous; enter it yourself.")
    if not links:
        warnings.append("No supported Zoom or Teams meeting link recognized; enter one yourself.")
    if incomplete_link:
        warnings.append("A link may be incomplete or unsupported; review the original invitation.")
    if not occurrences:
        warnings.append("No unambiguous supported date and time recognized; enter them yourself.")
    if any(item.zone is None for item in occurrences):
        warnings.append("Time zone missing or ambiguous; enter it yourself.")
    if invalid:
        warnings.append("Some dates or local times could not be interpreted safely.")
    repeat = _stated_repeat(lines, occurrences)
    if repeat is not None:
        # The single occurrence is preselected, so the check box starts checked.
        text = (f"Repeat found: {repeat.describe()}. The repeat check "
                "box below is checked; uncheck it to use only the chosen date.")
        if not repeat.fits_simple_form(occurrences[0].start):
            text += (f" The event form cannot fill in this repeat because {FORM_REPEAT_LIMITS};"
                     " set it by hand in the event form.")
        warnings.append(text)
    elif len(occurrences) > 1 or re.search(r"\b(?:recurr\w*|every|occurrences|repeat\w*)\b", plain, re.IGNORECASE):
        warnings.append("Repeating schedules are not imported. Choose one occurrence only; "
                        "review the original invitation for all other dates.")
    warnings.append("End time is not imported; enter it yourself.")
    return Invitation(titles[0] if len(titles) == 1 else None, tuple(links),
                      tuple(occurrences), tuple(warnings), repeat)
