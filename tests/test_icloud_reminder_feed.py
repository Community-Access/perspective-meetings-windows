import logging
import threading
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("icalendar")

from perspective_meetings import icloud_reminder_feed as feed
from perspective_meetings.icloud_calendar import ICloudError

DENVER = ZoneInfo("America/Denver")
UTC = timezone.utc


def ics(*events):
    return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + "".join(events) + "END:VCALENDAR\r\n"


def vevent(uid, start, end, summary="Private title", extra=""):
    return (f"BEGIN:VEVENT\r\nUID:{uid}\r\nSUMMARY:{summary}\r\n{start}\r\n{end}\r\n"
            f"{extra}END:VEVENT\r\n")


def resource(name, data):
    return SimpleNamespace(url=f"https://caldav.icloud.com/123/cal/{name}.ics", data=data)


def calendar(name, resources, fail=False):
    def events():
        if fail:
            raise RuntimeError("server said private things")
        return resources
    return SimpleNamespace(url=f"https://caldav.icloud.com/123/{name}/", name=name, events=events)


@pytest.fixture
def server(monkeypatch):
    state = SimpleNamespace(calendars=[], calls=[], closed=0)
    client = SimpleNamespace(close=lambda: setattr(state, "closed", state.closed + 1))

    def connect(email, password):
        state.calls.append((email, password))
        return client, None, state.calendars

    monkeypatch.setattr(feed.cloud, "connect", connect)
    return state


def run(*args, **kwargs):
    box = {}

    def target():
        try:
            box["value"] = feed.fetch_icloud_reminder_events(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    worker = threading.Thread(target=target)
    worker.start()
    worker.join(30)
    if "error" in box:
        raise box["error"]
    return box["value"]


def fetch(start, end, **kwargs):
    return run("user@example.com", "app-pass", start, end, enabled=True, **kwargs)


SERIES = ics(
    vevent("series", "DTSTART;TZID=America/Denver:20270308T090000",
           "DTEND;TZID=America/Denver:20270308T100000", "Standup",
           "RRULE:FREQ=WEEKLY;COUNT=4\r\nEXDATE;TZID=America/Denver:20270322T090000\r\n"
           "LOCATION:https://zoom.us/j/111\r\n"),
    vevent("series", "DTSTART;TZID=America/Denver:20270316T140000",
           "DTEND;TZID=America/Denver:20270316T150000", "Moved",
           "RECURRENCE-ID;TZID=America/Denver:20270315T090000\r\n"
           "DESCRIPTION:Join: https://acme.zoom.us/j/222?pwd=x.\r\n"),
    vevent("series", "DTSTART;TZID=America/Denver:20270329T090000",
           "DTEND;TZID=America/Denver:20270329T100000", "Standup",
           "RECURRENCE-ID;TZID=America/Denver:20270329T090000\r\nSTATUS:CANCELLED\r\n"),
)


def test_requires_worker_thread_and_disabled_or_invalid_never_connects(server):
    start = datetime(2027, 3, 1, tzinfo=DENVER)
    with pytest.raises(RuntimeError, match="worker thread"):
        feed.fetch_icloud_reminder_events("a", "b", start, start + timedelta(days=1), enabled=True)
    result = run("a", "b", start, start + timedelta(days=1), enabled=False)
    assert result.status == "disabled" and not result.events
    with pytest.raises(ValueError, match="time-zone-aware"):
        fetch(datetime(2027, 3, 1), datetime(2027, 3, 2))
    with pytest.raises(ValueError, match="must not exceed"):
        fetch(start, start + feed.MAX_WINDOW + timedelta(seconds=1))
    with pytest.raises(ValueError, match="follow"):
        fetch(start, start)
    assert server.calls == []


def test_recurring_series_with_exceptions_keeps_zone_identity_and_links(server, caplog):
    server.calendars = [calendar("Work", [resource("series", SERIES)])]
    window = (datetime(2027, 3, 1, tzinfo=DENVER), datetime(2027, 4, 5, tzinfo=DENVER))
    with caplog.at_level(logging.DEBUG):
        result = fetch(*window)
    assert result.status == "complete" and not result.issues
    assert [(e.title, e.start, e.end) for e in result.events] == [
        ("Standup", datetime(2027, 3, 8, 9, tzinfo=DENVER), datetime(2027, 3, 8, 10, tzinfo=DENVER)),
        ("Moved", datetime(2027, 3, 16, 14, tzinfo=DENVER), datetime(2027, 3, 16, 15, tzinfo=DENVER)),
    ]
    first, moved = result.events
    assert first.start.utcoffset() == timedelta(hours=-7)
    assert moved.start.utcoffset() == timedelta(hours=-6)
    assert {e.time_zone for e in result.events} == {"America/Denver"}
    assert [e.recurrence_id for e in result.events] == ["20270308T160000Z", "20270315T150000Z"]
    assert (first.meeting_url, first.meeting_provider, first.link_status) == (
        "https://zoom.us/j/111", "Zoom", "found")
    assert moved.meeting_url == "https://acme.zoom.us/j/222?pwd=x"
    assert len({e.occurrence_id for e in result.events}) == 2
    again = fetch(*window)
    assert [e.occurrence_id for e in again.events] == [e.occurrence_id for e in result.events]
    assert server.calls[0] == ("user@example.com", "app-pass") and server.closed == 2
    assert not caplog.records


def test_overrides_moved_into_and_out_of_window(server):
    server.calendars = [calendar("Work", [resource("series", SERIES)])]
    moved_in = fetch(datetime(2027, 3, 16, tzinfo=DENVER), datetime(2027, 3, 17, tzinfo=DENVER))
    assert [e.title for e in moved_in.events] == ["Moved"]
    moved_out = fetch(datetime(2027, 3, 15, tzinfo=DENVER), datetime(2027, 3, 16, tzinfo=DENVER))
    assert moved_out.status == "complete" and moved_out.events == ()


def test_unbounded_series_single_and_all_day_events_overlap_window(server):
    server.calendars = [calendar("Home", [
        resource("daily", ics(vevent("daily", "DTSTART:20260101T090000Z",
                                     "DTEND:20260101T093000Z", "Daily",
                                     "RRULE:FREQ=DAILY\r\n"))),
        resource("ongoing", ics(vevent("ongoing", "DTSTART:20270531T230000Z",
                                       "DTEND:20270601T010000Z", "Ongoing"))),
        resource("ended", ics(vevent("ended", "DTSTART:20270531T220000Z",
                                     "DTEND:20270531T230000Z", "Ended"))),
        resource("holiday", ics(vevent("holiday", "DTSTART;VALUE=DATE:20270602",
                                       "DTEND;VALUE=DATE:20270603", "Holiday"))),
    ])]
    result = fetch(datetime(2027, 6, 1, tzinfo=UTC), datetime(2027, 6, 3, tzinfo=UTC),
                   all_day_zone=DENVER)
    assert result.status == "complete"
    assert [(e.title, e.start) for e in result.events] == [
        ("Ongoing", datetime(2027, 5, 31, 23, tzinfo=UTC)),
        ("Daily", datetime(2027, 6, 1, 9, tzinfo=UTC)),
        ("Holiday", date(2027, 6, 2)),
        ("Daily", datetime(2027, 6, 2, 9, tzinfo=UTC)),
    ]
    holiday = result.events[2]
    assert holiday.all_day and holiday.end == date(2027, 6, 3) and holiday.time_zone is None
    assert result.events[0].recurrence_id is None and result.events[0].time_zone == "UTC"


def test_unsupported_and_failed_items_are_reported_not_dropped(server):
    start, end = "DTSTART:20270601T090000Z", "DTEND:20270601T100000Z"
    server.calendars = [
        calendar("Work", [
            resource("ok", ics(vevent("ok", start, end, "Kept"))),
            resource("byday", ics(vevent("byday", start, end, "ByDay",
                                         "RRULE:FREQ=WEEKLY;BYDAY=MO,TU\r\n"))),
            resource("floating", ics(vevent("floating", "DTSTART:20270601T090000",
                                            "DTEND:20270601T100000", "Floating"))),
            resource("dup-a", ics(vevent("dup", start, end, "Dup"))),
            resource("dup-b", ics(vevent("dup", start, end, "Dup",
                                         "RECURRENCE-ID:20270601T090000Z\r\n"))),
            resource("cancelled", ics(vevent("gone", start, end, "Gone", "STATUS:CANCELLED\r\n"))),
        ]),
        calendar("Shared", [
            resource("broken", "not a calendar"),
            resource("repeat", ics(vevent("repeat", start, end, "Repeat", "RRULE:FREQ=DAILY\r\n"))),
            resource("single", ics(vevent("single", start, end, "Single"))),
        ]),
        calendar("Down", [], fail=True),
    ]
    result = fetch(datetime(2027, 6, 1, tzinfo=UTC), datetime(2027, 6, 2, tzinfo=UTC))
    assert result.status == "partial" and result.cancelled_resources == 1
    assert sorted(e.title for e in result.events) == ["Kept", "Single"]
    issues = {(i.kind, i.calendar_name, i.title) for i in result.issues}
    assert issues == {
        ("unsupported", "Work", "ByDay"), ("unsupported", "Work", "Floating"),
        ("unsupported", "Work", "Dup"), ("uninspected", "Shared", None),
        ("unsupported", "Shared", "Repeat"), ("calendar_failed", "Down", None),
    }
    assert all("private" not in i.reason for i in result.issues)
    assert server.closed == 1


def test_meeting_link_must_be_single_supported_link():
    from icalendar import Event

    def link(**props):
        item = Event()
        for key, value in props.items():
            item.add(key, value)
        return feed._meeting_link(item)

    assert link(description="Call (https://meet.google.com/abc-defg-hij).") == (
        "https://meet.google.com/abc-defg-hij", "Google Meet", "found")
    assert link(url="https://teams.microsoft.com/l/meetup-join/x",
                description="<https://teams.microsoft.com/l/meetup-join/x>")[2] == "found"
    assert link(location="https://zoom.us/j/1",
                description="https://zoom.us/j/2") == (None, None, "ambiguous")
    assert link(description="https://example.com/agenda https://zoom.us.evil.test/j/1") == (
        None, None, "none")


def test_connection_failure_is_explicit_error(monkeypatch):
    def connect(*_):
        raise ICloudError("Could not connect to iCloud.")

    monkeypatch.setattr(feed.cloud, "connect", connect)
    result = fetch(datetime(2027, 6, 1, tzinfo=UTC), datetime(2027, 6, 2, tzinfo=UTC))
    assert (result.status, result.events, result.message) == (
        "error", (), "Could not connect to iCloud.")
