from datetime import date, datetime, time, timezone
from types import SimpleNamespace

import pytest

from perspective_meetings import dav_account, dav_agenda, dav_calendar, icloud_calendar


def _ical(uid, start, end, extra=""):
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n"
        f"UID:{uid}\r\nSUMMARY:{uid}\r\nDTSTART:{start}\r\nDTEND:{end}\r\n"
        + extra
        + "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )


def _account():
    return {
        "id": "account-id",
        "display_name": "Work",
        "provider": "custom",
        "username": "person",
        "password": "saved-secret",
        "calendar_url": "https://dav.example.test/",
        "contacts_url": "https://dav.example.test/addressbook/",
    }


def test_browse_normalizes_nonrecurring_and_bounded_recurring_dav_events(monkeypatch, tmp_path):
    account = _account()
    client = SimpleNamespace(
        dav_policy=SimpleNamespace(validate=lambda url: url),
        close=lambda: None,
    )
    calendar = SimpleNamespace(url="https://dav.example.test/work/", name="Work calendar")
    events = [
        SimpleNamespace(
            url="https://dav.example.test/work/timed.ics",
            data=_ical("Timed", "20270110T100000Z", "20270110T110000Z",
                       "URL:https://meet.example.test/room\r\n"),
        ),
        SimpleNamespace(
            url="https://dav.example.test/work/repeating.ics",
            data=_ical("Repeating", "20270110T100000Z", "20270110T110000Z",
                       "RRULE:FREQ=DAILY;COUNT=2\r\n"),
        ),
        SimpleNamespace(
            url="https://dav.example.test/work/outside.ics",
            data=_ical("Outside", "20270112T100000Z", "20270112T110000Z"),
        ),
    ]

    class Store:
        def __init__(self, _data_dir):
            pass

        def get_account(self, account_id):
            assert account_id == account["id"]
            return account

    monkeypatch.setattr(dav_account, "DAVAccountStore", Store)
    monkeypatch.setattr(dav_calendar, "connect", lambda *_args: (client, [calendar]))
    monkeypatch.setattr(icloud_calendar, "list_events", lambda _calendar: events)

    start = datetime(2027, 1, 10, tzinfo=timezone.utc)
    end = datetime(2027, 1, 11, tzinfo=timezone.utc)
    items, calendars, omitted = dav_agenda.browse_account(
        tmp_path, account["id"], start, end)

    assert len(items) == 2
    item = items[0]
    assert item.source == "DAV"
    assert item.event_id == "https://dav.example.test/work/timed.ics"
    assert item.title == "Timed"
    assert item.start == datetime(2027, 1, 10, 10, tzinfo=timezone.utc).astimezone().replace(
        tzinfo=None
    )
    assert item.calendar_key == ("DAV", account["id"], calendar.url)
    assert item.source_label == "DAV — Work — Work calendar"
    assert item.raw["meeting_link"] == "https://meet.example.test/room"
    assert item.raw["read_only"] is True
    assert calendars == [(account["id"], calendar.url, "Work", "Work calendar")]
    assert items[1].raw["recurrence_id"]
    assert items[1].raw["read_only"]
    assert omitted == 0


def test_unsaved_dav_password_never_connects(monkeypatch, tmp_path):
    account = dict(_account(), password="")

    class Store:
        def __init__(self, _data_dir):
            pass

        def get_account(self, _account_id):
            return account

    monkeypatch.setattr(dav_account, "DAVAccountStore", Store)
    monkeypatch.setattr(dav_calendar, "connect",
                        lambda *_args: pytest.fail("DAV network access started without a password"))
    with pytest.raises(dav_agenda.DAVPasswordRequired):
        dav_agenda.browse_account(
            tmp_path, account["id"], datetime(2027, 1, 10, tzinfo=timezone.utc),
            datetime(2027, 1, 11, tzinfo=timezone.utc), None)


def test_all_day_end_is_exclusive_for_range_filter():
    item = SimpleNamespace(
        start=date(2027, 1, 10),
        end=date(2027, 1, 11),
    )
    start = datetime.combine(date(2027, 1, 11), time.min).astimezone()
    end = datetime.combine(date(2027, 1, 12), time.min).astimezone()
    assert not dav_agenda._overlaps(item, start, end)


def test_load_for_review_keeps_snapshot_bound_to_discovered_live_client(monkeypatch, tmp_path):
    account = _account()
    calendar = SimpleNamespace(url="https://dav.example.test/work/", name="Work")
    client = SimpleNamespace(
        dav_policy=SimpleNamespace(validate=lambda value: value),
        close=lambda: pytest.fail("client closed before the reviewed event was mutated"),
    )
    snapshot = object()

    class Store:
        def __init__(self, _data_dir):
            pass

        def get_account(self, account_id):
            assert account_id == account["id"]
            return account

    monkeypatch.setattr(dav_account, "DAVAccountStore", Store)
    monkeypatch.setattr(dav_calendar, "connect", lambda *_args: (client, [calendar]))
    monkeypatch.setattr(
        dav_calendar, "load_event",
        lambda loaded_client, url: (loaded_client is client and
                                    url == "https://dav.example.test/work/event.ics"
                                    and snapshot),
    )
    opened, loaded_account, loaded_calendar, loaded_snapshot = dav_agenda.load_event_for_review(
        tmp_path, account["id"], calendar.url, "https://dav.example.test/work/event.ics"
    )
    assert opened is client
    assert loaded_account["id"] == account["id"]
    assert loaded_calendar is calendar
    assert loaded_snapshot is snapshot


def test_load_for_review_rejects_event_outside_discovered_collection_and_closes(monkeypatch, tmp_path):
    account = _account()
    calendar = SimpleNamespace(url="https://dav.example.test/work/", name="Work")
    closed = []
    client = SimpleNamespace(
        dav_policy=SimpleNamespace(validate=lambda value: value),
        close=lambda: closed.append(True),
    )

    class Store:
        def __init__(self, _data_dir):
            pass

        def get_account(self, _account_id):
            return account

    monkeypatch.setattr(dav_account, "DAVAccountStore", Store)
    monkeypatch.setattr(dav_calendar, "connect", lambda *_args: (client, [calendar]))
    monkeypatch.setattr(
        dav_calendar, "load_event",
        lambda *_args: pytest.fail("event outside the selected calendar must not be loaded"),
    )
    with pytest.raises(dav_agenda.DAVAgendaError, match="outside its calendar"):
        dav_agenda.load_event_for_review(
            tmp_path, account["id"], calendar.url, "https://dav.example.test/work-evil/event.ics"
        )
    assert closed == [True]
