import urllib.error

import pytest

from perspective_meetings import google_calendar as google


class Auth:
    def account_subject(self):
        return "verified-subject"

    def access_token(self, *, expected_subject=None):
        assert expected_subject == "verified-subject"
        return "synthetic-token"


class Transport:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def __call__(self, method, path, query, token, body=None, headers=None):
        self.calls.append((method, path, dict(query), body, headers))
        value = next(self.responses)
        if isinstance(value, Exception):
            raise value
        return value


def client(responses, calendar_id="selected@example.invalid"):
    transport = Transport(responses)
    return google.GoogleCalendar(Auth(), calendar_id, two_way_enabled=True, request=transport), transport


def test_import_and_construction_do_not_connect():
    with pytest.raises(ValueError, match="consent"):
        google.GoogleCalendar(Auth(), "primary", two_way_enabled=False)
    instance, transport = client([])
    assert instance.calendar_id
    assert transport.calls == []


def test_calendar_discovery_filters_read_only_and_deleted():
    api, transport = client([{"items": [
        {"id": "a", "accessRole": "writer"}, {"id": "b", "accessRole": "reader"},
        {"id": "c", "accessRole": "owner", "deleted": True},
        {"id": "d", "accessRole": "writerWithoutPrivateAccess"},
    ]}])
    assert [entry["id"] for entry in api.list_writable_calendars()] == ["a", "d"]
    assert transport.calls[0][2]["minAccessRole"] == "writerWithoutPrivateAccess"


def test_sync_paginates_retains_raw_series_exceptions_tombstones_and_token():
    events = [
        {"id": "series", "recurrence": ["RRULE:FREQ=WEEKLY"]},
        {"id": "exception", "recurringEventId": "series", "originalStartTime": {"date": "2026-01-01"}},
        {"id": "deleted", "status": "cancelled"},
    ]
    api, transport = client([
        {"items": events[:1], "nextPageToken": "next"},
        {"items": events[1:], "nextSyncToken": "sensitive-sync"},
        {"items": [], "nextSyncToken": "new-sync"},
    ])
    batch = api.sync()
    assert batch.items == tuple(events)
    assert batch.full and batch.cursor.calendar_id == api.calendar_id
    assert "sensitive-sync" not in repr(batch.cursor)
    assert "RRULE" not in repr(batch)
    assert transport.calls[0][2]["singleEvents"] == "false"
    assert transport.calls[1][2]["pageToken"] == "next"
    assert api.sync(batch.cursor).full is False
    assert transport.calls[2][2]["syncToken"] == "sensitive-sync"


def test_sync_rejects_mismatched_cursors_incomplete_and_cyclic_pagination():
    api, transport = client([])
    with pytest.raises(ValueError):
        api.sync(google.SyncCursor("other", "x"))
    assert not transport.calls
    api, _ = client([{"items": []}])
    with pytest.raises(google.GoogleCalendarError):
        api.sync()
    api, _ = client([{"nextPageToken": "same"}, {"nextPageToken": "same"}])
    with pytest.raises(google.GoogleCalendarError, match="pagination"):
        api.sync()
    api, _ = client([google._HttpError(410)])
    with pytest.raises(google.GoogleSyncExpired):
        api.sync(google.SyncCursor(api.calendar_id, "old"))


def test_occurrences_are_separate_from_sync_and_do_not_fetch_links():
    event = {"id": "instance", "description": "https://zoom.us/j/123?pwd=private"}
    api, transport = client([{"items": [event]}])
    assert api.occurrences("2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z") == (event,)
    assert transport.calls[0][2]["singleEvents"] == "true"
    assert len(transport.calls) == 1
    with pytest.raises(ValueError):
        api.occurrences("2026-01-01", "2026-02-01")


def test_conditional_patch_requires_explicit_choice_and_preserves_other_fields():
    event = {"id": "x", "etag": '"v1"', "attendees": [{"email": "private"}],
             "conferenceData": {"entryPoints": []}}
    api, transport = client([event, {"id": "x", "etag": '"v2"'}])
    with pytest.raises(ValueError):
        api.update_event("x", '"v1"', {"summary": "New"}, confirmed=False, notifications_confirmed=True, send_updates="all")
    assert not transport.calls
    api.update_event("x", '"v1"', {"summary": "New"}, confirmed=True, notifications_confirmed=True, send_updates="all")
    _, _, query, body, headers = transport.calls[-1]
    assert headers == {"If-Match": '"v1"'}
    assert body == {"summary": "New"}
    assert query["sendUpdates"] == "all"
    assert query["conferenceDataVersion"] == 1
    assert query["supportsAttachments"] == "true"


def test_native_fields_patch_only_selected_values_and_keep_provider_arrays_untouched():
    event = {
        "id": "x", "etag": '"v1"',
        "attendees": [{"email": "guest@example.invalid", "responseStatus": "accepted"}],
        "attachments": [{"fileUrl": "https://drive.google.com/file/d/test", "title": "Agenda"}],
        "conferenceData": {"entryPoints": [{"entryPointType": "video", "uri": "https://meet.invalid"}]},
        "extendedProperties": {"private": {"custom": "keep"}},
    }
    api, transport = client([event, {"etag": '"v1"'}])
    api.update_event("x", '"v1"', {
        "location": "Room 2", "visibility": "private", "transparency": "transparent",
        "guestsCanModify": True, "reminders": {
            "useDefault": False, "overrides": [{"method": "popup", "minutes": 15}],
        },
    }, confirmed=True, notifications_confirmed=True, send_updates="none")
    _, _, query, body, _ = transport.calls[-1]
    assert body == {
        "location": "Room 2", "visibility": "private", "transparency": "transparent",
        "guestsCanModify": True, "reminders": {
            "useDefault": False, "overrides": [{"method": "popup", "minutes": 15}],
        },
    }
    assert not {"attendees", "attachments", "conferenceData", "extendedProperties"} & body.keys()
    assert query["supportsAttachments"] == "true"
    assert query["conferenceDataVersion"] == 1


def test_attendee_array_replacement_preserves_existing_writable_details_and_adds_guests():
    event = {
        "etag": '"v1"',
        "attendees": [
            {"email": "organizer@example.invalid", "organizer": True, "id": "readonly-id"},
            {"email": "guest@example.invalid", "responseStatus": "accepted",
             "optional": True, "self": False},
            {"email": "remove@example.invalid", "responseStatus": "declined"},
        ],
    }
    api, transport = client([event, {"etag": '"v1"'}])
    api.update_event("x", '"v1"', {
        "attendees": ["organizer@example.invalid", "guest@example.invalid",
                      "new@example.invalid"],
    }, confirmed=True, notifications_confirmed=True, send_updates="none")
    body = transport.calls[-1][3]
    assert body["attendees"] == [
        {"email": "organizer@example.invalid"},
        {"email": "guest@example.invalid", "responseStatus": "accepted", "optional": True},
        {"email": "new@example.invalid"},
    ]


def test_attendee_replacement_refuses_incomplete_or_mandatory_guest_lists():
    incomplete, incomplete_transport = client([{
        "etag": '"v1"', "attendeesOmitted": True,
        "attendees": [{"email": "visible@example.invalid"}],
    }])
    with pytest.raises(google.GoogleUnsupportedEvent, match="omitted"):
        incomplete.update_event("x", '"v1"', {"attendees": []}, confirmed=True,
                                notifications_confirmed=True, send_updates="none")
    assert [call[0] for call in incomplete_transport.calls] == ["GET"]

    organizer, organizer_transport = client([{
        "etag": '"v1"', "attendees": [
            {"email": "owner@example.invalid", "organizer": True},
        ],
    }])
    with pytest.raises(google.GoogleUnsupportedEvent, match="organizer"):
        organizer.update_event("x", '"v1"', {"attendees": []}, confirmed=True,
                               notifications_confirmed=True, send_updates="none")
    assert [call[0] for call in organizer_transport.calls] == ["GET"]


def test_create_attendees_and_google_reminder_shapes_are_validated():
    api, transport = client([{}])
    api.create_event({
        "summary": "Synthetic", "start": {"date": "2026-01-01"},
        "end": {"date": "2026-01-02"},
        "attendees": ["guest@example.invalid"],
        "reminders": {"useDefault": False, "overrides": []},
    }, confirmed=True, notifications_confirmed=True, send_updates="none",
       event_id="abc123")
    assert transport.calls[0][3]["attendees"] == [{"email": "guest@example.invalid"}]
    assert transport.calls[0][3]["reminders"] == {"useDefault": False, "overrides": []}

    with pytest.raises(ValueError):
        google.GoogleCalendar._check_changes({"attendees": ["not an email"]})
    with pytest.raises(ValueError):
        google.GoogleCalendar._check_changes({
            "reminders": {"useDefault": False, "overrides": [
                {"method": "popup", "minutes": 40321},
            ]},
        })
    with pytest.raises(ValueError):
        google.GoogleCalendar._check_changes({
            "recurrence": ["RRULE:FREQ=DAILY"],
        })


def test_bounded_recurrence_rules_are_validated_and_normalized():
    rule = ["RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;COUNT=12"]
    assert google.GoogleCalendar._recurrence_spec(rule) == {
        "frequency": "weekly", "interval": 2, "count": 12, "weekdays": ("MO", "WE"),
    }
    assert google.GoogleCalendar._recurrence_rule({
        "frequency": "weekly", "interval": 2, "count": 12, "weekdays": ["MO", "WE"],
    }) == rule
    for unsupported in (
        ["RRULE:FREQ=DAILY;COUNT=999"],
        ["RRULE:FREQ=WEEKLY;COUNT=10;BYDAY=MO,MO"],
        ["RRULE:FREQ=MONTHLY;COUNT=10;BYDAY=MO"],
        ["RRULE:FREQ=DAILY;COUNT=10", "RDATE:20260101"],
        ["RRULE:FREQ=DAILY;COUNT=10;UNTIL=20270101"],
    ):
        with pytest.raises(ValueError):
            google.GoogleCalendar._check_changes({"recurrence": unsupported})


@pytest.mark.parametrize("event", [
    {"etag": '"v1"', "recurrence": ["RRULE:FREQ=DAILY"]},
    {"etag": '"v1"', "recurringEventId": "parent"},
    {"etag": '"v1"', "originalStartTime": {"date": "2026-01-01"}},
    {"etag": '"v1"', "status": "cancelled"},
    {"etag": '"v1"', "eventType": "focusTime"},
])
def test_unsupported_recurrence_and_special_events_are_never_written(event):
    api, transport = client([event])
    with pytest.raises(google.GoogleUnsupportedEvent):
        api.delete_event("id", '"v1"', confirmed=True, delete_confirmed=True, notifications_confirmed=True, send_updates="none")
    assert [call[0] for call in transport.calls] == ["GET"]


def test_recurring_master_patch_changes_only_recurrence_or_selected_fields():
    current = {
        "id": "series", "etag": '"v1"',
        "recurrence": ["RRULE:FREQ=WEEKLY;COUNT=10;BYDAY=MO,WE"],
        "attendees": [{"email": "private@example.invalid"}],
        "attachments": [{"fileUrl": "https://drive.google.com/private"}],
        "conferenceData": {"entryPoints": [{"uri": "https://meet.invalid"}]},
    }
    api, transport = client([current, {"etag": '"v2"'}])
    replacement = ["RRULE:FREQ=MONTHLY;COUNT=8"]
    api.update_event("series", '"v1"', {"recurrence": replacement}, confirmed=True,
                     notifications_confirmed=True, send_updates="none")
    assert transport.calls[-1][3] == {"recurrence": replacement}

    api, transport = client([current, {"etag": '"v2"'}])
    api.update_event("series", '"v1"', {"summary": "New title"}, confirmed=True,
                     notifications_confirmed=True, send_updates="none")
    assert transport.calls[-1][3] == {"summary": "New title"}


def test_complex_recurrence_cannot_be_replaced_and_series_cannot_be_deleted():
    complex_series = {
        "etag": '"v1"', "recurrence": [
            "RRULE:FREQ=WEEKLY;COUNT=10", "EXDATE:20260105T100000Z",
        ],
    }
    api, transport = client([complex_series])
    with pytest.raises(google.GoogleUnsupportedEvent, match="preserved"):
        api.update_event("series", '"v1"', {"recurrence": []}, confirmed=True,
                         notifications_confirmed=True, send_updates="none")
    assert [call[0] for call in transport.calls] == ["GET"]

    api, transport = client([{
        "etag": '"v1"', "recurrence": ["RRULE:FREQ=DAILY;COUNT=10"],
    }])
    with pytest.raises(google.GoogleUnsupportedEvent, match="all its occurrences"):
        api.delete_event("series", '"v1"', confirmed=True, delete_confirmed=True,
                         notifications_confirmed=True, send_updates="none")
    assert [call[0] for call in transport.calls] == ["GET"]


def test_create_event_accepts_only_bounded_recurrence():
    api, transport = client([{}])
    api.create_event({
        "summary": "Synthetic", "start": {"date": "2026-01-01"},
        "end": {"date": "2026-01-02"},
        "recurrence": ["RRULE:FREQ=DAILY;COUNT=4"],
    }, confirmed=True, notifications_confirmed=True, send_updates="none",
       event_id="abc123")
    assert transport.calls[0][3]["recurrence"] == ["RRULE:FREQ=DAILY;COUNT=4"]


def test_conflicts_never_retry_and_deletion_requires_confirmation():
    api, transport = client([{"etag": '"new"'}])
    with pytest.raises(google.GoogleConflict):
        api.delete_event("id", '"old"', confirmed=True, delete_confirmed=True, notifications_confirmed=True, send_updates="all")
    assert len(transport.calls) == 1
    api, transport = client([{"etag": '"old"'}, google._HttpError(412)])
    with pytest.raises(google.GoogleConflict):
        api.delete_event("id", '"old"', confirmed=True, delete_confirmed=True, notifications_confirmed=True, send_updates="all")
    assert [c[0] for c in transport.calls] == ["GET", "DELETE"]
    assert transport.calls[-1][-1] == {"If-Match": '"old"'}
    assert transport.calls[-1][2] == {"sendUpdates": "all"}
    api, transport = client([])
    with pytest.raises(ValueError):
        api.delete_event("id", '"old"', confirmed=False, delete_confirmed=True, notifications_confirmed=True, send_updates="none")
    assert not transport.calls


def test_delete_and_notification_confirmation_are_independent():
    api, transport = client([])
    with pytest.raises(ValueError, match="deletion"):
        api.delete_event("id", '"v"', confirmed=True, delete_confirmed=False,
                         notifications_confirmed=True, send_updates="all")
    with pytest.raises(ValueError, match="notification"):
        api.delete_event("id", '"v"', confirmed=True, delete_confirmed=True,
                         notifications_confirmed=False, send_updates="none")
    assert not transport.calls


def test_no_blind_retry_for_ambiguous_create_and_id_is_available():
    api, transport = client([google._HttpError(503)])
    with pytest.raises(google.GoogleWriteUncertain) as exc:
        api.create_event({"summary": "Meeting", "start": {"date": "2026-01-01"},
                          "end": {"date": "2026-01-02"}}, confirmed=True, notifications_confirmed=True, send_updates="none")
    assert exc.value.event_id == transport.calls[0][3]["id"]
    assert len(transport.calls) == 1
    assert exc.value.event_id not in str(exc.value)


def test_bad_event_changes_and_versions_are_rejected():
    api, transport = client([])
    with pytest.raises(ValueError):
        api.update_event("id", '"v1"', {
            "recurrence": ["RRULE:FREQ=DAILY"],
        }, confirmed=True, notifications_confirmed=True, send_updates="none")
    with pytest.raises(ValueError):
        api.update_event("id", "*", {"summary": "a"}, confirmed=True, notifications_confirmed=True, send_updates="none")
    with pytest.raises(ValueError):
        api.create_event({"summary": "a", "start": {"date": "x", "dateTime": "x"},
                          "end": {"date": "x"}}, confirmed=True, notifications_confirmed=True, send_updates="none")
    assert not transport.calls


def test_http_layer_redacts_server_errors_and_never_redirects(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(request.full_url, 400, "sensitive-body", {}, None)
    monkeypatch.setattr(google.urllib.request, "build_opener", lambda *args: Opener())
    with pytest.raises(google._HttpError) as exc:
        google._request("GET", "/calendars/primary/events", {}, "secret")
    assert exc.value.status == 400
    assert "secret" not in str(exc.value) and "sensitive-body" not in str(exc.value)
