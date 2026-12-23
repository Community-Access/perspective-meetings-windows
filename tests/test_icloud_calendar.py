from datetime import date, datetime, timedelta, timezone

import pytest

icalendar = pytest.importorskip("icalendar")
caldav = pytest.importorskip("caldav")

from perspective_meetings import icloud_calendar as cloud


def _event(title="Weekly", repeat="Weekly", count="3"):
    return cloud.create_ical(title, "2027-01-04 09:00", "2027-01-04 10:00",
                             "America/Denver", repeat, "1", count)


def test_recurring_ical_has_wall_time_zone_and_finite_rule():
    event = icalendar.Calendar.from_ical(_event()).walk("VEVENT")[0]
    assert str(event["summary"]) == "Weekly"
    assert event["dtstart"].params["TZID"] == "America/Denver"
    assert event["rrule"]["FREQ"] == ["WEEKLY"]
    assert event["rrule"]["COUNT"] == [3]
    daily = icalendar.Calendar.from_ical(_event(repeat="Daily")).walk("VEVENT")[0]
    assert daily["rrule"]["FREQ"] == ["DAILY"]


def test_monthly_and_yearly_rules_skip_invalid_calendar_dates():
    assert cloud._occurrences(date(2027, 1, 31), "Monthly", 1, 3) == [
        date(2027, 1, 31), date(2027, 3, 31), date(2027, 5, 31)]
    assert cloud._occurrences(date(2096, 2, 29), "Yearly", 1, 3) == [
        date(2096, 2, 29), date(2104, 2, 29), date(2108, 2, 29)]
    data = cloud.create_ical("Monthly", "2027-01-31", "2027-02-01", "",
                             "Monthly", "1", "3", all_day=True)
    item = icalendar.Calendar.from_ical(data).walk("VEVENT")[0]
    assert item["rrule"]["FREQ"] == ["MONTHLY"]
    assert cloud.load_event(Event(data), allow_all_day=True)["repeat"] == "Monthly"


def test_monthly_recurrence_rejects_nonexistent_local_occurrence():
    with pytest.raises(cloud.ICloudError, match="ambiguous or does not exist"):
        cloud.create_ical("Monthly", "2027-02-14 02:30", "2027-02-14 03:30",
                          "America/Denver", "Monthly", "1", "2")


def test_native_choice_fields_can_be_created_edited_and_cleared():
    choices = {"availability": "TRANSPARENT", "privacy": "PRIVATE",
               "event_status": "TENTATIVE", "priority": "0"}
    data = cloud.create_ical("Meeting", "2027-01-04 09:00", "2027-01-04 10:00",
                             "UTC", "None", "1", "1", choices=choices)
    event = Event(data)
    details = cloud.load_event(event)
    assert {name: details[name] for name in choices} == choices
    cloud.update_event(event, '"v1"', _event(),
                       fields={"priority": "", "privacy": "CONFIDENTIAL",
                               "availability": "OPAQUE", "event_status": "CONFIRMED"},
                       title_changed=False, schedule_changed=False)
    item = icalendar.Calendar.from_ical(event.data).walk("VEVENT")[0]
    assert "priority" not in item
    assert str(item["class"]) == "CONFIDENTIAL"
    assert str(item["transp"]) == "OPAQUE"
    assert str(item["status"]) == "CONFIRMED"
    assert str(item["summary"]) == "Meeting"


def test_unknown_or_parameterized_choice_values_are_preserved_or_blocked():
    original = icalendar.Calendar.from_ical(_event())
    item = original.walk("VEVENT")[0]
    item.add("transp", "X-CUSTOM")
    item.add("class", "PRIVATE", parameters={"X-CUSTOM": "keep"})
    event = Event(original.to_ical().decode())
    assert cloud.load_event(event)["availability"] == "X-CUSTOM"
    cloud.update_event(event, '"v1"', _event(title="New"), schedule_changed=False)
    changed = icalendar.Calendar.from_ical(event.data).walk("VEVENT")[0]
    assert str(changed["transp"]) == "X-CUSTOM"
    assert changed["class"].params["X-CUSTOM"] == "keep"
    with pytest.raises(cloud.ICloudError, match="unsupported value"):
        cloud.update_event(event, '"v1"', _event(), fields={"availability": "OPAQUE"})
    with pytest.raises(cloud.ICloudError, match="unsupported details"):
        cloud.update_event(event, '"v1"', _event(), fields={"privacy": "PUBLIC"})
    with pytest.raises(cloud.ICloudError, match="supported event option"):
        cloud.update_event(event, '"v1"', _event(), fields={"priority": "42"})


def test_custom_recurrence_allows_metadata_only_and_preserves_every_rule():
    original = icalendar.Calendar.from_ical(_event())
    item = original.walk("VEVENT")[0]
    item["rrule"]["BYDAY"] = ["MO", "WE"]
    item.add("exdate", item.decoded("dtstart"))
    item.add("rdate", item.decoded("dtstart"))
    event = Event(original.to_ical().decode())
    with pytest.raises(cloud.ICloudError, match="unsupported recurrence"):
        cloud.load_event(event)
    details = cloud.load_event(event, allow_complex_recurrence=True)
    assert details["repeat"] == "Custom (preserved)" and details["recurrence_locked"]
    cloud.update_event(event, details["version"], _event(title="New"), schedule_changed=False)
    changed = icalendar.Calendar.from_ical(event.data).walk("VEVENT")[0]
    for key in ("rrule", "exdate", "rdate", "dtstart", "dtend"):
        assert changed[key].to_ical() == item[key].to_ical()
    with pytest.raises(cloud.ICloudError, match="exceptions"):
        cloud.update_event(event, '"v1"', _event(), schedule_changed=True)


def test_custom_rule_without_exceptions_cannot_be_overwritten_by_schedule_change():
    original = icalendar.Calendar.from_ical(_event())
    original.walk("VEVENT")[0]["rrule"]["BYDAY"] = ["MO", "WE"]
    event = Event(original.to_ical().decode())
    with pytest.raises(cloud.ICloudError, match="recurrence pattern"):
        cloud.update_event(event, '"v1"', _event(), schedule_changed=True)
    assert event.saved is None


def test_single_display_reminder_can_be_created_changed_and_removed():
    data = cloud.create_ical("Meeting", "2027-01-04 09:00", "2027-01-04 10:00",
                             "UTC", "None", "1", "1", reminder="15")
    event = Event(data)
    assert cloud.load_event(event)["reminder"] == "15"
    cloud.update_event(event, '"v1"', _event(), fields={"reminder": "0"},
                       title_changed=False, schedule_changed=False)
    changed = icalendar.Calendar.from_ical(event.data).walk("VEVENT")[0]
    alarm = changed.walk("VALARM")[0]
    assert alarm.decoded("trigger") == timedelta(0)
    assert str(alarm["description"]) == "Event reminder"
    cloud.update_event(event, '"v1"', _event(), fields={"reminder": ""},
                       title_changed=False, schedule_changed=False)
    assert not icalendar.Calendar.from_ical(event.data).walk("VALARM")


def test_complex_reminders_are_preserved_and_cannot_be_replaced():
    data = cloud.create_ical("Meeting", "2027-01-04 09:00", "2027-01-04 10:00",
                             "UTC", "None", "1", "1", reminder="15")
    original = icalendar.Calendar.from_ical(data)
    original.walk("VALARM")[0].add("x-custom", "keep")
    event = Event(original.to_ical().decode())
    assert cloud.load_event(event)["reminder"] == cloud.UNSUPPORTED_REMINDER
    cloud.update_event(event, '"v1"', _event(title="New"), schedule_changed=False)
    assert icalendar.Calendar.from_ical(event.data).walk("VALARM")[0]["x-custom"] == "keep"
    with pytest.raises(cloud.ICloudError, match="unsupported reminders"):
        cloud.update_event(event, '"v1"', _event(), fields={"reminder": ""})


def test_categories_round_trip_and_can_be_changed_or_removed():
    data = cloud.create_ical("Meeting", "2027-01-04 09:00", "2027-01-04 10:00",
                             "UTC", "None", "1", "1", categories="Work\nFriends and family")
    event = Event(data)
    assert cloud.load_event(event)["categories"] == "Work\nFriends and family"
    cloud.update_event(event, '"v1"', _event(), fields={"categories": "New\nOther"},
                       title_changed=False, schedule_changed=False)
    assert cloud.load_event(event)["categories"] == "New\nOther"
    cloud.update_event(event, '"v1"', _event(), fields={"categories": ""},
                       title_changed=False, schedule_changed=False)
    assert "categories" not in icalendar.Calendar.from_ical(event.data).walk("VEVENT")[0]
    with pytest.raises(cloud.ICloudError, match="nonempty category"):
        cloud.update_event(event, '"v1"', _event(), fields={"categories": "One\n\nTwo"})


def test_escaped_categories_are_blocked_before_parser_can_change_them():
    original = icalendar.Calendar.from_ical(_event())
    original.walk("VEVENT")[0].add("categories", ["Friends, family"])
    data = original.to_ical().decode()
    event = Event(data)
    with pytest.raises(cloud.ICloudError, match="safely preserved"):
        cloud.load_event(event)
    with pytest.raises(cloud.ICloudError, match="safely preserved"):
        cloud.update_event(event, '"v1"', _event(title="New"))
    assert event.data == data and event.saved is None
    with pytest.raises(cloud.ICloudError, match="without commas"):
        cloud.create_ical("Meeting", "2027-01-04 09:00", "2027-01-04 10:00",
                          "UTC", "None", "1", "1", categories="Friends, family")


def test_unsupported_categories_are_preserved_and_not_replaced():
    original = icalendar.Calendar.from_ical(_event())
    item = original.walk("VEVENT")[0]
    item.add("categories", ["First"], parameters={"X-EXAMPLE": "keep"})
    event = Event(original.to_ical().decode())
    assert cloud.load_event(event)["categories"] is None
    cloud.update_event(event, '"v1"', _event(title="New"), schedule_changed=False)
    item = icalendar.Calendar.from_ical(event.data).walk("VEVENT")[0]
    assert item["categories"].params["X-EXAMPLE"] == "keep"
    with pytest.raises(cloud.ICloudError, match="unsupported categories"):
        cloud.update_event(event, '"v1"', _event(), fields={"categories": "New"})


def test_participants_are_not_scheduling_attendees_without_opt_in():
    event = icalendar.Calendar.from_ical(cloud.create_ical(
        "Meeting", "2027-01-04 09:00", "2027-01-04 10:00", "UTC", "None", "1", "1",
        participants=[("Alex", "alex@example.test")], meeting_url="https://example.test/room",
    )).walk("VEVENT")[0]
    assert "attendee" not in event
    assert "organizer" not in event
    assert "Alex <alex@example.test>" in str(event["description"])
    assert str(event["url"]) == "https://example.test/room"


def test_invitation_requires_confirmation_and_advertised_auto_scheduling(monkeypatch):
    from types import SimpleNamespace
    from perspective_meetings import icloud_contacts

    calls = []
    client = SimpleNamespace(request=lambda *_: SimpleNamespace(
        status=200, headers={"DAV": "1, calendar-access, calendar-auto-schedule"}))
    calendar = SimpleNamespace(client=client, url="https://caldav.icloud.com/book/",
                               add_event=lambda data, **kw: calls.append((data, kw)))
    def put(_client, url, method, data, headers):
        calls.append((data, headers))
        assert method == "PUT"
        assert url.startswith("https://caldav.icloud.com/book/")
        return 201, {}, b"", url
    monkeypatch.setattr(icloud_contacts, "_request", put)
    principal = SimpleNamespace(calendar_user_address_set=lambda: ["mailto:owner@example.test"])
    values = ("Meeting", "2027-01-04 09:00", "2027-01-04 10:00", "UTC", "None", "1", "1")
    people = [("Alex", "alex@example.test")]
    with pytest.raises(cloud.ICloudError, match="Confirm sending"):
        cloud.create_meeting_event(calendar, principal, values, people, "", send_invitations=True)
    assert not calls
    cloud.create_meeting_event(calendar, principal, values, people, "https://example.test/room",
                               send_invitations=True, confirmed_invitations=True)
    event = icalendar.Calendar.from_ical(calls[0][0]).walk("VEVENT")[0]
    assert str(event["organizer"]) == "mailto:owner@example.test"
    assert str(event["attendee"]) == "mailto:alex@example.test"
    assert calls[0][1]["If-None-Match"] == "*"
    client.request = lambda *_: SimpleNamespace(status=200, headers={"DAV": "calendar-access"})
    with pytest.raises(cloud.ICloudError, match="did not confirm"):
        cloud.create_meeting_event(calendar, principal, values, people, "",
                                   send_invitations=True, confirmed_invitations=True)
    assert len(calls) == 1


def test_recurrence_rejects_nonexistent_local_time():
    with pytest.raises(cloud.ICloudError, match="ambiguous or does not exist"):
        cloud.create_ical("Meeting", "2027-03-07 02:30", "2027-03-07 03:30",
                          "America/Denver", "Weekly", "1", "2")


def test_only_icloud_https_urls_are_accepted():
    cloud._apple_url("https://p12-caldav.icloud.com/123/calendar/")
    for url in ("http://caldav.icloud.com/", "https://icloud.com.example.net/",
                "https://user@icloud.com/", "https://icloud.com:8443/"):
        with pytest.raises(cloud.ICloudError):
            cloud._apple_url(url)


def test_connection_rejects_redirects_outside_icloud(monkeypatch):
    from types import SimpleNamespace

    from caldav.lib.url import URL

    principal = SimpleNamespace(calendars=lambda: [])
    monkeypatch.setattr(caldav.DAVClient, "principal", lambda _self: principal)
    client, _, _ = cloud.connect("user@example.test", "app-password")
    try:
        source = URL.objectify("https://caldav.icloud.com/")
        assert not client._follows_redirects("GET")
        target = client._redirect_target("GET", source, 302, {"Location": "https://p12-caldav.icloud.com/"})
        assert str(target) == "https://p12-caldav.icloud.com/"
        with pytest.raises(cloud.ICloudError):
            client._redirect_target("GET", source, 302, {"Location": "https://example.test/"})
    finally:
        client.close()


def test_connection_does_not_require_preloaded_caldav_lib_attribute(monkeypatch):
    from types import SimpleNamespace

    principal = SimpleNamespace(calendars=lambda: [])
    monkeypatch.setattr(caldav.DAVClient, "principal", lambda _self: principal)
    monkeypatch.delattr(caldav, "lib", raising=False)
    client, _, _ = cloud.connect("user@example.test", "app-password")
    client.close()


class Event:
    def __init__(self, data, etag='"v1"'):
        self.data = data
        self.etag = etag
        self.saved = None
        self.deleted = None

    def load(self, **kwargs):
        assert kwargs["multiget_fallback"] is False

    def save(self, **kwargs):
        self.saved = kwargs

    def delete(self, **kwargs):
        self.deleted = kwargs


def test_event_changes_preserve_unknown_properties_and_require_etag():
    original = icalendar.Calendar.from_ical(_event())
    item = original.walk("VEVENT")[0]
    item.add("description", "Keep this private description")
    event = Event(original.to_ical().decode())
    details = cloud.load_event(event)
    cloud.update_event(event, details["version"], _event(title="Updated"))
    changed = icalendar.Calendar.from_ical(event.data).walk("VEVENT")[0]
    assert changed["summary"] == "Updated"
    assert changed["description"] == "Keep this private description"
    assert str(changed["uid"]) == str(item["uid"])
    assert event.saved == {"no_create": True, "precondition": "etag"}
    cloud.delete_event(event, '"v1"')
    assert event.deleted == {"if_match": '"v1"'}
    with pytest.raises(cloud.ICloudConflict):
        cloud.delete_event(event, '"old"')
    event.etag = 'W/"weak"'
    with pytest.raises(cloud.ICloudError, match="strong event version"):
        cloud.update_event(event, event.etag, _event())


def test_edit_fields_preserves_schedule_parameters_alarms_and_other_data():
    original = icalendar.Calendar.from_ical(_event())
    item = original.walk("VEVENT")[0]
    item["summary"].params["LANGUAGE"] = "en"
    item["dtstart"].params["X-APPLE-EXAMPLE"] = "keep"
    item.add("location", "Old room", parameters={"LANGUAGE": "en"})
    item.add("description", "Old notes")
    item.add("url", "https://example.test/old")
    item.add("x-custom", "keep")
    alarm = icalendar.Alarm()
    alarm.add("action", "DISPLAY")
    alarm.add("description", "Reminder")
    alarm.add("trigger", timedelta(minutes=-15))
    item.add_component(alarm)
    event = Event(original.to_ical().decode())
    details = cloud.load_event(event)
    assert (details["location"], details["description"], details["meeting_url"]) == (
        "Old room", "Old notes", "https://example.test/old")
    cloud.update_event(event, details["version"], _event(title="New title"),
                       fields={"location": "New room", "description": "",
                               "meeting_url": "https://example.test/new"},
                       schedule_changed=False)
    changed = icalendar.Calendar.from_ical(event.data).walk("VEVENT")[0]
    assert str(changed["summary"]) == "New title"
    assert changed["summary"].params["LANGUAGE"] == "en"
    assert changed["location"].params["LANGUAGE"] == "en"
    assert str(changed["location"]) == "New room"
    assert "description" not in changed
    assert str(changed["url"]) == "https://example.test/new"
    assert changed["dtstart"].params["X-APPLE-EXAMPLE"] == "keep"
    assert changed["rrule"].to_ical() == item["rrule"].to_ical()
    assert str(changed["x-custom"]) == "keep"
    assert len(changed.walk("VALARM")) == 1


def test_schedule_with_unrecognized_parameters_cannot_be_replaced():
    original = icalendar.Calendar.from_ical(_event())
    original.walk("VEVENT")[0]["dtstart"].params["X-APPLE-EXAMPLE"] = "keep"
    event = Event(original.to_ical().decode())
    data = event.data
    replacement = cloud.create_ical("Weekly", "2027-01-04 11:00", "2027-01-04 12:00",
                                    "America/Denver", "Weekly", "1", "3")
    with pytest.raises(cloud.ICloudError, match="unsupported schedule"):
        cloud.update_event(event, '"v1"', replacement)
    assert event.data == data
    assert event.saved is None


def test_changed_url_must_be_valid_and_repeated_fields_are_not_overwritten():
    event = Event(_event())
    with pytest.raises(cloud.ICloudError, match="valid meeting link"):
        cloud.update_event(event, '"v1"', _event(), fields={"meeting_url": "not a URL"})
    assert event.saved is None
    original = icalendar.Calendar.from_ical(event.data)
    original.walk("VEVENT")[0].add("location", "One")
    original.walk("VEVENT")[0].add("location", "Two")
    event.data = original.to_ical().decode()
    with pytest.raises(cloud.ICloudError, match="multiple values"):
        cloud.load_event(event)
    with pytest.raises(cloud.ICloudError, match="multiple values"):
        cloud.update_event(event, '"v1"', _event(), fields={"location": "New"})
    assert event.saved is None


def test_creation_combines_notes_with_noninvited_recipients():
    event = icalendar.Calendar.from_ical(cloud.create_ical(
        "Meeting", "2027-01-04 09:00", "2027-01-04 10:00", "UTC", "None", "1", "1",
        location="Room 1", description="Notes", participants=[("Alex", "alex@example.test")]
    )).walk("VEVENT")[0]
    assert str(event["location"]) == "Room 1"
    assert str(event["description"]) == "Notes\n\nParticipants (not invited):\nAlex <alex@example.test>"
    assert "attendee" not in event


def _all_day(start="2027-03-13", end="2027-03-15", repeat="Weekly", count="3"):
    return cloud.create_ical("All day", start, end, "", repeat, "1", count, all_day=True)


def test_all_day_dates_are_exclusive_and_repeat_without_timezone():
    calendar = icalendar.Calendar.from_ical(_all_day())
    item = calendar.walk("VEVENT")[0]
    assert item.decoded("dtstart") == date(2027, 3, 13)
    assert item.decoded("dtend") == date(2027, 3, 15)
    assert item["dtstart"].params["VALUE"] == "DATE"
    assert item["dtend"].params["VALUE"] == "DATE"
    assert not calendar.walk("VTIMEZONE")
    assert item["rrule"]["COUNT"] == [3]
    with pytest.raises(cloud.ICloudError, match="iCloud Calendar editor"):
        cloud.load_event(Event(_all_day()))
    details = cloud.load_event(Event(_all_day()), allow_all_day=True)
    assert details["all_day"] and details["start"] == "2027-03-13"
    assert details["end"] == "2027-03-15" and details["zone"] == ""


def test_edit_all_day_dates_preserves_recurrence_alarm_timezone_and_unknown_data():
    original = icalendar.Calendar.from_ical(_all_day())
    item = original.walk("VEVENT")[0]
    del item["rrule"]["INTERVAL"]
    item.add("x-custom", "keep")
    alarm = icalendar.Alarm()
    alarm.add("action", "DISPLAY")
    alarm.add("description", "Reminder")
    alarm.add("trigger", timedelta(days=-1))
    item.add_component(alarm)
    original.add_component(icalendar.Calendar.from_ical(_event()).walk("VTIMEZONE")[0])
    event = Event(original.to_ical().decode())
    original_rule = item["rrule"].to_ical()
    original_zone = original.walk("VTIMEZONE")[0].to_ical()
    replacement = _all_day("2027-03-14", "2027-03-16")
    cloud.update_event(event, '"v1"', replacement, title_changed=False,
                       recurrence_changed=False)
    result = icalendar.Calendar.from_ical(event.data)
    changed = result.walk("VEVENT")[0]
    assert changed.decoded("dtstart") == date(2027, 3, 14)
    assert changed.decoded("dtend") == date(2027, 3, 16)
    assert changed["rrule"].to_ical() == original_rule
    assert result.walk("VTIMEZONE")[0].to_ical() == original_zone
    assert len(changed.walk("VALARM")) == 1
    assert str(changed["x-custom"]) == "keep"
    assert event.saved == {"no_create": True, "precondition": "etag"}
    with pytest.raises(cloud.ICloudConflict):
        cloud.update_event(event, '"old"', replacement)


@pytest.mark.parametrize(("start", "end", "repeat", "count"), [
    ("2027-03-13", "2027-03-13", "None", "1"),
    ("2027-03-14", "2027-03-13", "None", "1"),
    ("9999-12-30", "9999-12-31", "Daily", "2"),
    ("2027-02-30", "2027-03-01", "None", "1"),
])
def test_all_day_dates_reject_invalid_ranges(start, end, repeat, count):
    with pytest.raises(cloud.ICloudError, match="all-day dates"):
        _all_day(start, end, repeat, count)


def test_unsafe_all_day_representations_and_conversion_are_refused():
    original = icalendar.Calendar.from_ical(_all_day())
    item = original.walk("VEVENT")[0]
    item["dtstart"].params["TZID"] = "America/Denver"
    with pytest.raises(cloud.ICloudError, match="unsupported time zone"):
        cloud.load_event(Event(original.to_ical().decode()), allow_all_day=True)
    del item["dtstart"].params["TZID"]
    del item["dtend"]
    item.add("dtend", datetime(2027, 3, 15, tzinfo=timezone.utc))
    with pytest.raises(cloud.ICloudError, match="all-day events or timed events"):
        cloud.load_event(Event(original.to_ical().decode()))
    event = Event(_all_day())
    with pytest.raises(cloud.ICloudError, match="between all-day and timed"):
        cloud.update_event(event, '"v1"', _event())
    assert event.saved is None


def test_all_day_exceptions_and_implicit_end_are_refused():
    original = icalendar.Calendar.from_ical(_all_day())
    item = original.walk("VEVENT")[0]
    item.add("exdate", date(2027, 3, 20))
    with pytest.raises(cloud.ICloudError, match="unsupported recurrence"):
        cloud.load_event(Event(original.to_ical().decode()))
    del item["exdate"]
    del item["dtend"]
    with pytest.raises(cloud.ICloudError, match="unsupported start or end"):
        cloud.load_event(Event(original.to_ical().decode()))


def test_all_day_custom_date_parameters_cannot_be_lost_and_invitees_block_editing():
    original = icalendar.Calendar.from_ical(_all_day())
    item = original.walk("VEVENT")[0]
    item["dtstart"].params["X-EXAMPLE"] = "keep"
    event = Event(original.to_ical().decode())
    with pytest.raises(cloud.ICloudError, match="unsupported schedule"):
        cloud.update_event(event, '"v1"', _all_day("2027-03-14", "2027-03-16"),
                           recurrence_changed=False)
    assert event.saved is None
    item.add("attendee", "mailto:person@example.test")
    with pytest.raises(cloud.ICloudError, match="attendees"):
        cloud.load_event(Event(original.to_ical().decode()))


def test_all_day_conflict_loads_current_version():
    from caldav.lib.error import ETagMismatchError

    event = Event(_all_day())
    def conflict(**_kwargs):
        raise ETagMismatchError("changed")

    def reload(**_kwargs):
        event.data = _all_day("2027-04-10", "2027-04-11", "None", "1")
        event.etag = '"v2"'

    event.save, event.load = conflict, reload
    with pytest.raises(cloud.ICloudConflict) as error:
        cloud.update_event(event, '"v1"', _all_day("2027-03-14", "2027-03-16"))
    assert error.value.current["all_day"] is True
    assert error.value.current["end"] == "2027-04-11"
    assert error.value.current["version"] == '"v2"'


def test_event_with_exceptions_is_not_editable():
    original = icalendar.Calendar.from_ical(_event())
    original.walk("VEVENT")[0].add("exdate", original.walk("VEVENT")[0].decoded("dtstart"))
    with pytest.raises(cloud.ICloudError, match="unsupported recurrence"):
        cloud.load_event(Event(original.to_ical().decode()))


def test_invalid_etags_cannot_authorize_changes():
    for etag in ('*', 'unquoted', 'W/"weak"', '"one", "two"'):
        with pytest.raises(cloud.ICloudError, match="strong event version"):
            cloud._strong_etag(Event(_event(), etag))


def test_failed_update_restores_the_original_event_data():
    event = Event(_event())
    original = event.data

    def fail(**_kwargs):
        raise OSError("connection lost")

    event.save = fail
    with pytest.raises(OSError):
        cloud.update_event(event, '"v1"', _event(title="Updated"))
    assert event.data == original


def test_server_conflict_loads_current_version_for_review():
    from caldav.lib.error import ETagMismatchError

    event = Event(_event(title="Original"))
    current = _event(title="Changed elsewhere")

    def conflict(**_kwargs):
        raise ETagMismatchError("changed")

    def reload(**_kwargs):
        event.data = current
        event.etag = '"v2"'

    event.save = conflict
    event.load = reload
    with pytest.raises(cloud.ICloudConflict) as error:
        cloud.update_event(event, '"v1"', _event(title="My draft"))
    assert error.value.current["title"] == "Changed elsewhere"
    assert error.value.current["version"] == '"v2"'


def test_real_caldav_event_sends_version_on_update_and_delete(monkeypatch):
    from types import SimpleNamespace

    from caldav.elements import dav
    from caldav.lib.url import URL

    client = caldav.DAVClient(url=cloud.ENDPOINT)
    event = caldav.Event(client=client, url="https://caldav.icloud.com/test/event.ics",
                         data=_event(), props={dav.GetEtag.tag: '"v1"'})
    event.parent = SimpleNamespace(get_event_by_uid=lambda _uid: event,
                                   url=URL.objectify("https://caldav.icloud.com/test/"))
    requests = []

    def put(url, data, headers):
        requests.append(("PUT", url, headers))
        return SimpleNamespace(status=204, headers={}, redirected_to=None)

    def delete(url, headers):
        requests.append(("DELETE", url, headers))
        return SimpleNamespace(status=204, headers={})

    monkeypatch.setattr(client, "put", put)
    monkeypatch.setattr(client, "delete", delete)
    cloud.update_event(event, '"v1"', _event(title="Updated"))
    assert requests[0][0] == "PUT"
    assert requests[0][2]["if-match"] == '"v1"'
    event.props[dav.GetEtag.tag] = '"v2"'
    cloud.delete_event(event, '"v2"')
    assert requests[1][0] == "DELETE"
    assert requests[1][2]["if-match"] == '"v2"'
    client.close()
