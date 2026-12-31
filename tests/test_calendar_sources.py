from datetime import date, datetime, timezone

import pytest

from perspective_meetings.calendar_sources import (
    AgendaItem,
    CalendarSourceError,
    adjacent_item,
    filter_items,
    google_item,
    local_item,
    outlook_item,
    sort_items,
)


def test_combined_events_sort_by_local_time_and_keep_source():
    local = local_item({"id": "l", "title": "Local", "date": "2026-02-01",
                        "start": "12:00", "end": "13:00"})
    google = google_item({"id": "g", "summary": "Google",
                          "start": {"date": "2026-02-01"},
                          "end": {"date": "2026-02-02"}})
    graph = outlook_item({"id": "o", "subject": "Outlook",
                          "start": {"dateTime": "2026-02-01T10:00:00", "timeZone": "UTC"},
                          "end": {"dateTime": "2026-02-01T11:00:00", "timeZone": "UTC"}})
    assert graph.start == datetime(2026, 2, 1, 10, tzinfo=timezone.utc).astimezone().replace(
        tzinfo=None
    )
    assert google.start == date(2026, 2, 1)
    assert {item.source for item in sort_items([local, graph, google])} == {
        "Local", "Google", "Outlook",
    }
    assert sort_items([local, google])[0] == google
    assert filter_items([local, graph, google], "Google") == [google]
    assert filter_items([local, graph, google], "Local") == [local]
    assert filter_items([local, graph, google], "Outlook") == [graph]
    assert len(filter_items([local, graph, google], "All")) == 3
    with pytest.raises(ValueError):
        filter_items([local], "Unknown")


def test_calendar_filter_targets_account_and_calendar_without_dropping_combined_local():
    local = local_item({"id": "l", "title": "Local", "date": "2026-02-01",
                        "start": "12:00", "end": "13:00"})
    first = google_item({"id": "g", "summary": "First",
                         "start": {"date": "2026-02-01"},
                         "end": {"date": "2026-02-02"}})
    first = type(first)(
        first.source, first.event_id, first.title, first.start, first.end, first.raw,
        account_id="account-one", calendar_id="calendar-one", calendar_name="Work",
    )
    second = type(first)(
        first.source, "g2", "Second", first.start, first.end, first.raw,
        account_id="account-two", calendar_id="calendar-two", calendar_name="Work",
    )
    dav = type(first)(
        "DAV", "same-resource", "DAV copy", first.start, first.end, {},
        account_id="dav-one", account_name="Fastmail", calendar_id="https://dav.test/work/",
        calendar_name="Work",
    )

    assert filter_items([local, first, second, dav], "Google",
                        first.calendar_key) == [first]
    assert filter_items([local, first, second, dav], "Combined",
                        ("iCloud", "", "calendar")) == [local]
    assert filter_items([local, first, second, dav], "DAV") == [dav]
    assert dav.selection_key == (
        "DAV", "dav-one", "https://dav.test/work/", "same-resource"
    )
    assert dav.source_label == "DAV — Fastmail — Work"
    with pytest.raises(ValueError, match="account calendar"):
        filter_items([local], "All", "calendar-one")


def test_account_filter_includes_only_its_calendars_and_adjacent_uses_account_identity():
    day = date(2027, 1, 1)
    first = AgendaItem("DAV", "same-url", "A", day, day, {}, account_id="one",
                       calendar_id="cal-a")
    second = AgendaItem("DAV", "same-url", "B", day, day, {}, account_id="two",
                        calendar_id="cal-a")
    third = AgendaItem("DAV", "other-url", "C", day, day, {}, account_id="one",
                       calendar_id="cal-b")
    entries = [first, second, third]
    assert filter_items(entries, "All", ("DAV", "one", "")) == [first, third]
    assert filter_items(entries, "DAV", ("DAV", "one", "cal-a")) == [first]
    assert adjacent_item(entries, second, day, 1) is third
    assert adjacent_item(entries, second, day, -1) is first


def test_outlook_all_day_dates_do_not_shift_with_computer_timezone():
    item = outlook_item({
        "id": "o", "subject": None, "isAllDay": True,
        "start": {"dateTime": "2026-02-01T00:00:00", "timeZone": "UTC"},
        "end": {"dateTime": "2026-02-02T00:00:00", "timeZone": "UTC"},
    })
    assert item.start == date(2026, 2, 1)
    assert item.end == date(2026, 2, 2)
    assert item.title == "(No title)"


@pytest.mark.parametrize("event", [
    {"id": "x", "start": {"dateTime": "2026-02-01T09:00:00"},
     "end": {"dateTime": "2026-02-01T10:00:00"}},
    {"id": "x", "start": {"date": "2026-02-01"},
     "end": {"dateTime": "2026-02-01T10:00:00Z"}},
])
def test_unsupported_google_time_data_fails_explicitly(event):
    with pytest.raises(CalendarSourceError):
        google_item(event)


def test_outlook_ambiguous_all_day_time_does_not_shift_silently():
    with pytest.raises(CalendarSourceError):
        outlook_item({
            "id": "x", "isAllDay": True,
            "start": {"dateTime": "2026-02-01T07:00:00", "timeZone": "UTC"},
            "end": {"dateTime": "2026-02-02T07:00:00", "timeZone": "UTC"},
        })


@pytest.mark.parametrize("clock", ["2026-11-01T01:30:00", "2026-03-08T02:30:00"])
def test_google_ambiguous_or_nonexistent_local_time_is_rejected(clock):
    with pytest.raises(CalendarSourceError):
        google_item({
            "id": "x",
            "start": {"dateTime": clock, "timeZone": "America/New_York"},
            "end": {"dateTime": "2026-11-01T04:30:00", "timeZone": "America/New_York"},
        })
