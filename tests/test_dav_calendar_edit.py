from types import SimpleNamespace

import icalendar
import pytest

from perspective_meetings import dav_calendar
from perspective_meetings.dav_policy import DAVOriginPolicy

BASE = "https://calendar.example.test/"
CALENDAR = BASE + "cal/"
EVENT = CALENDAR + "existing.ics"
RAW = (
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Example//EN\r\n"
    b"X-ROOT;X-UNUSUAL=YES:root data\r\nBEGIN:VEVENT\r\nUID:test-id\r\n"
    b"DTSTAMP:20270101T000000Z\r\nDTSTART:20270103T100000Z\r\n"
    b"DTEND:20270103T110000Z\r\nSUMMARY;LANGUAGE=en:Original\r\n"
    b'X-KEEP;X-PARAM="a:b":line one\r\n continued\r\n'
    b"BEGIN:VALARM\r\nACTION:DISPLAY\r\nDESCRIPTION:Reminder\r\n"
    b"TRIGGER:-PT15M\r\nX-ALARM:keep\r\nEND:VALARM\r\nEND:VEVENT\r\n"
    b"X-AFTER:unchanged\r\nEND:VCALENDAR\r\n"
)


class Response:
    def __init__(self, status, data=b"", headers=None):
        self.status_code, self.data, self.headers = status, data, headers or {}

    def iter_content(self, chunk_size):
        yield self.data

    def close(self):
        pass


class Session:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return next(self.responses)


def client(*responses):
    session = Session(responses)
    instance = SimpleNamespace(
        dav_policy=DAVOriginPolicy(BASE), session=session, auth=object(), proxy=None,
        timeout=20, ssl_verify_cert=True, ssl_cert=None,
    )
    instance.principal = lambda: SimpleNamespace(
        calendars=lambda: [SimpleNamespace(url=CALENDAR)])
    return instance


def test_create_requires_discovered_calendar_and_non_overwrite():
    c = client(Response(201))
    values = {"title": "New", "start": "2027-01-03 10:00",
              "end": "2027-01-03 11:00", "zone": "UTC"}
    url = dav_calendar.create_event(c, CALENDAR, values)
    method, sent_url, options = c.session.calls[0]
    assert method == "PUT" and sent_url == url and url.startswith(CALENDAR)
    assert options["headers"]["If-None-Match"] == "*"
    assert str(icalendar.Calendar.from_ical(options["data"]).walk("VEVENT")[0]["summary"]) == "New"
    with pytest.raises(dav_calendar.DAVCalendarError):
        dav_calendar.create_event(c, BASE + "unknown/", values)
    assert len(c.session.calls) == 1


def test_update_preserves_all_untouched_lines_and_uses_match():
    c = client(Response(200, RAW, {"ETag": '"v1"'}), Response(204))
    snapshot = dav_calendar.load_event(c, EVENT)
    assert snapshot.details["title"] == "Original"
    assert "Original" not in repr(snapshot) and EVENT not in repr(snapshot)
    dav_calendar.update_event(c, snapshot, {"title": "Revised"})
    method, url, options = c.session.calls[1]
    assert (method, url) == ("PUT", EVENT)
    assert options["headers"]["If-Match"] == '"v1"'
    assert options["data"] == RAW.replace(
        b"SUMMARY;LANGUAGE=en:Original\r\n", b"SUMMARY;LANGUAGE=en:Revised\r\n")


def test_update_time_and_long_unicode_text_keep_unknown_bytes():
    c = client(Response(200, RAW, {"ETag": '"v1"'}), Response(204))
    snapshot = dav_calendar.load_event(c, EVENT)
    title = "Résumé " * 25
    dav_calendar.update_event(c, snapshot, {
        "title": title, "start": "2027-01-03 12:00", "end": "2027-01-03 13:00",
    })
    data = c.session.calls[1][2]["data"]
    parsed = icalendar.Calendar.from_ical(data).walk("VEVENT")[0]
    assert str(parsed["summary"]) == title
    assert parsed["dtstart"].to_ical() == b"20270103T120000Z"
    assert b'X-KEEP;X-PARAM="a:b":line one\r\n continued\r\n' in data
    assert b"X-ALARM:keep\r\n" in data
    assert all(len(line) <= 75 for line in data.split(b"\r\n"))


@pytest.mark.parametrize("etag", ["", '*', 'W/"weak"', "unquoted"])
def test_missing_or_weak_etag_blocks_loading(etag):
    c = client(Response(200, RAW, {"ETag": etag}))
    with pytest.raises(dav_calendar.DAVCalendarError, match="strong"):
        dav_calendar.load_event(c, EVENT)
    assert len(c.session.calls) == 1


@pytest.mark.parametrize("operation", ["update", "delete"])
@pytest.mark.parametrize("status", [404, 409, 410, 412])
def test_precondition_conflicts_are_reported_without_retry(operation, status):
    c = client(Response(200, RAW, {"ETag": '"v1"'}), Response(status))
    snapshot = dav_calendar.load_event(c, EVENT)
    with pytest.raises(dav_calendar.DAVCalendarConflict):
        if operation == "update":
            dav_calendar.update_event(c, snapshot, {"title": "Change"})
        else:
            dav_calendar.delete_event(c, snapshot)
    assert len(c.session.calls) == 2
    assert c.session.calls[1][2]["headers"]["If-Match"] == '"v1"'


def test_delete_sends_reviewed_etag():
    c = client(Response(200, RAW, {"ETag": '"v1"'}), Response(204))
    snapshot = dav_calendar.load_event(c, EVENT)
    dav_calendar.delete_event(c, snapshot)
    method, url, options = c.session.calls[1]
    assert (method, url) == ("DELETE", EVENT)
    assert options["headers"]["If-Match"] == '"v1"'


def test_off_origin_redirect_and_snapshot_reuse_are_blocked():
    c = client(Response(302, headers={"Location": "https://evil.test/event.ics"}))
    with pytest.raises(dav_calendar.DAVCalendarError):
        dav_calendar.load_event(c, EVENT)
    assert len(c.session.calls) == 1
    c = client(Response(200, RAW, {"ETag": '"v1"'}))
    snapshot = dav_calendar.load_event(c, EVENT)
    other = client()
    with pytest.raises(dav_calendar.DAVCalendarError):
        dav_calendar.delete_event(other, snapshot)
    assert other.session.calls == []


def test_attendees_and_unsupported_recurrence_date_edits_are_blocked():
    with_attendee = RAW.replace(b"SUMMARY;", b"ATTENDEE:mailto:a@example.test\r\nSUMMARY;")
    c = client(Response(200, with_attendee, {"ETag": '"v1"'}))
    with pytest.raises(dav_calendar.DAVCalendarError):
        dav_calendar.load_event(c, EVENT)
    repeated = RAW.replace(b"SUMMARY;", b"RRULE:FREQ=DAILY;COUNT=3\r\nSUMMARY;")
    c = client(Response(200, repeated, {"ETag": '"v1"'}))
    snapshot = dav_calendar.load_event(c, EVENT)
    with pytest.raises(dav_calendar.DAVCalendarError):
        dav_calendar.update_event(c, snapshot, {
            "start": "2027-01-04 10:00", "end": "2027-01-04 11:00",
        })
    assert len(c.session.calls) == 1


def test_text_edit_cannot_inject_properties_and_preserves_complex_recurrence():
    raw = RAW.replace(b"SUMMARY;", b"RRULE:FREQ=MONTHLY;BYDAY=1MO\r\nSUMMARY;")
    c = client(Response(200, raw, {"ETag": '"v1"'}), Response(204))
    snapshot = dav_calendar.load_event(c, EVENT)
    assert snapshot.details["recurrence_locked"]
    dav_calendar.update_event(c, snapshot, {"description": "Hello\nATTENDEE:mailto:evil@test"})
    data = c.session.calls[1][2]["data"]
    assert b"RRULE:FREQ=MONTHLY;BYDAY=1MO\r\n" in data
    event = icalendar.Calendar.from_ical(data).walk("VEVENT")[0]
    assert event.get("attendee") is None
    assert str(event["description"]) == "Hello\nATTENDEE:mailto:evil@test"


def test_all_day_schedule_updates_preserve_other_properties():
    raw = RAW.replace(b"DTSTART:20270103T100000Z", b"DTSTART;VALUE=DATE:20270103")
    raw = raw.replace(b"DTEND:20270103T110000Z", b"DTEND;VALUE=DATE:20270104")
    c = client(Response(200, raw, {"ETag": '"v1"'}), Response(204))
    snapshot = dav_calendar.load_event(c, EVENT)
    dav_calendar.update_event(c, snapshot, {"start": "2027-01-05", "end": "2027-01-07"})
    result = c.session.calls[1][2]["data"]
    assert b"DTSTART;VALUE=DATE:20270105\r\n" in result
    assert b"DTEND;VALUE=DATE:20270107\r\n" in result
    assert b'X-KEEP;X-PARAM="a:b":line one\r\n continued\r\n' in result


def test_create_conflict_and_ambiguous_response_never_retry():
    values = {"title": "New", "start": "2027-01-03 10:00",
              "end": "2027-01-03 11:00", "zone": "UTC"}
    c = client(Response(412))
    with pytest.raises(dav_calendar.DAVCalendarConflict):
        dav_calendar.create_event(c, CALENDAR, values)
    assert len(c.session.calls) == 1
    c = client(Response(200))
    with pytest.raises(dav_calendar.DAVCalendarError, match="may have been created"):
        dav_calendar.create_event(c, CALENDAR, values)
    assert len(c.session.calls) == 1


def test_unsupported_parameters_refuse_to_modify_raw_data():
    raw = RAW.replace(b"SUMMARY;LANGUAGE=en:", b"SUMMARY;X-UNKNOWN=preserve:")
    c = client(Response(200, raw, {"ETag": '"v1"'}))
    snapshot = dav_calendar.load_event(c, EVENT)
    with pytest.raises(dav_calendar.DAVCalendarError):
        dav_calendar.update_event(c, snapshot, {"title": "New"})
    assert len(c.session.calls) == 1
