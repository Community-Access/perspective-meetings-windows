from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from perspective_meetings import (
    calendar_recurrence, dav_account, dav_agenda, dav_calendar, icloud_agenda,
    icloud_calendar,
)


START = datetime(2026, 3, 1, tzinfo=timezone.utc)
END = datetime(2026, 3, 10, tzinfo=timezone.utc)


def resource(body, name="one"):
    return SimpleNamespace(
        url=f"https://caldav.icloud.com/cal/{name}.ics",
        data="BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + body + "END:VCALENDAR\r\n",
    )


def event(uid="one", extra="", start="20260301T090000Z", end="20260301T100000Z"):
    return ("BEGIN:VEVENT\r\n" + f"UID:{uid}\r\nSUMMARY:Meeting\r\n"
            f"DTSTART:{start}\r\nDTEND:{end}\r\n" + extra + "END:VEVENT\r\n")


def setup_provider(monkeypatch, provider, resources, account_id="account-a"):
    calendar = SimpleNamespace(url="https://caldav.icloud.com/cal/", name="Calendar")
    client = SimpleNamespace(close=lambda: None,
                             dav_policy=SimpleNamespace(validate=lambda value: value))
    monkeypatch.setattr(icloud_calendar, "list_events", lambda _: resources)
    if provider == "iCloud":
        monkeypatch.setattr(icloud_agenda, "_connect", lambda *_: (client, None, [calendar]))

        def browse(start=START, end=END):
            items, status, _ = icloud_agenda.browse(None, start=start, end=end)
            return items, status
    else:
        class Store:
            def __init__(self, _):
                pass

            def get_account(self, selected):
                return {"id": selected, "display_name": selected, "password": "x"}

        monkeypatch.setattr(dav_account, "DAVAccountStore", Store)
        monkeypatch.setattr(dav_calendar, "connect", lambda *_: (client, [calendar]))

        def browse(start=START, end=END):
            items, _, omitted = dav_agenda.browse_account(None, account_id, start, end)
            return items, omitted
    return browse


@pytest.mark.parametrize("provider", ["iCloud", "DAV"])
def test_exceptions_and_moved_occurrence_have_original_identity(monkeypatch, provider):
    master = event(extra="RRULE:FREQ=DAILY;COUNT=3\r\n"
                         "EXDATE:20260302T090000Z\r\nRDATE:20260306T090000Z\r\n")
    override = event(extra="RECURRENCE-ID:20260303T090000Z\r\n",
                     start="20260308T120000Z", end="20260308T130000Z")
    browse = setup_provider(monkeypatch, provider, [resource(master + override)])
    items, status = browse()
    assert len(items) == 3
    moved = next(item for item in items if item.raw["recurrence_id"].startswith("2026-03-03"))
    assert moved.start == datetime(2026, 3, 8, 12, tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
    assert all(item.raw["read_only"] and "event_url" not in item.raw for item in items)
    assert len({item.selection_key for item in items}) == 3
    assert status == ("connected" if provider == "iCloud" else 0)
    narrow, _ = browse(datetime(2026, 3, 8, tzinfo=timezone.utc),
                       datetime(2026, 3, 9, tzinfo=timezone.utc))
    assert narrow[0].event_id == moved.event_id


@pytest.mark.parametrize("provider", ["iCloud", "DAV"])
def test_detached_or_uninspectable_resources_report_omission(monkeypatch, provider):
    master = resource(event(extra="RRULE:FREQ=DAILY;COUNT=3\r\n"))
    override = resource(event(extra="RECURRENCE-ID:20260302T090000Z\r\n"), "other")
    browse = setup_provider(monkeypatch, provider, [master, override])
    items, status = browse()
    assert not items
    assert ("omitted" in status) if provider == "iCloud" else status == 2
    browse = setup_provider(monkeypatch, provider, [master, resource("bad", "bad")])
    items, status = browse()
    assert not items
    assert ("omitted" in status) if provider == "iCloud" else status >= 1


@pytest.mark.parametrize("provider", ["iCloud", "DAV"])
def test_overlapping_long_occurrence_and_exclusive_end(monkeypatch, provider):
    data = event(extra="RRULE:FREQ=DAILY;COUNT=1\r\n",
                 start="20260227T090000Z", end="20260302T100000Z")
    browse = setup_provider(monkeypatch, provider, [resource(data)])
    items, _ = browse()
    assert len(items) == 1
    items, _ = browse(datetime(2026, 3, 2, 10, tzinfo=timezone.utc), END)
    assert not items


@pytest.mark.parametrize("provider", ["iCloud", "DAV"])
def test_unsupported_rule_and_limit_are_not_silent(monkeypatch, provider):
    browse = setup_provider(monkeypatch, provider, [
        resource(event(extra="RRULE:FREQ=DAILY;BYDAY=MO\r\n"))])
    items, status = browse()
    assert not items
    assert ("omitted" in status) if provider == "iCloud" else status == 1
    monkeypatch.setattr(calendar_recurrence, "MAX_RESULTS", 1)
    browse = setup_provider(monkeypatch, provider, [
        resource(event(extra="RRULE:FREQ=DAILY;COUNT=3\r\n"))])
    items, status = browse()
    assert not items
    assert ("omitted" in status) if provider == "iCloud" else status == 1


def test_dav_account_identity_separates_same_resource(monkeypatch):
    data = [resource(event(extra="RRULE:FREQ=DAILY;COUNT=1\r\n"))]
    first, _ = setup_provider(monkeypatch, "DAV", data, "account-a")()
    second, _ = setup_provider(monkeypatch, "DAV", data, "account-b")()
    assert first[0].event_id == second[0].event_id
    assert first[0].selection_key != second[0].selection_key


def test_icloud_occurrence_mutations_rejected_without_connecting(monkeypatch):
    monkeypatch.setattr(icloud_agenda, "_connect", lambda *_: pytest.fail("connected"))
    raw = {"read_only": True, "recurrence_id": "2026-03-01"}
    with pytest.raises(icloud_calendar.ICloudError, match="read-only"):
        icloud_agenda.prepare(None, raw)
    with pytest.raises(icloud_calendar.ICloudError, match="read-only"):
        icloud_agenda.change(None, raw, {}, delete=True)


@pytest.mark.parametrize("provider", ["iCloud", "DAV"])
def test_dst_and_all_day_cancelled_exception(monkeypatch, provider):
    timed = ("BEGIN:VEVENT\r\nUID:dst\r\nSUMMARY:DST\r\n"
             "DTSTART;TZID=America/New_York:20260307T090000\r\n"
             "DTEND;TZID=America/New_York:20260307T100000\r\n"
             "RRULE:FREQ=DAILY;COUNT=3\r\nEND:VEVENT\r\n")
    all_day = ("BEGIN:VEVENT\r\nUID:day\r\nSUMMARY:Day\r\n"
               "DTSTART;VALUE=DATE:20260307\r\nDTEND;VALUE=DATE:20260308\r\n"
               "RRULE:FREQ=DAILY;COUNT=3\r\nEND:VEVENT\r\n")
    cancel = ("BEGIN:VEVENT\r\nUID:day\r\n"
              "RECURRENCE-ID;VALUE=DATE:20260308\r\nSTATUS:CANCELLED\r\nEND:VEVENT\r\n")
    browse = setup_provider(monkeypatch, provider,
                            [resource(timed), resource(all_day + cancel, "two")])
    items, status = browse()
    timed_items = [item for item in items if item.title == "DST"]
    assert [item.raw["recurrence_id"] for item in timed_items] == [
        "2026-03-07T14:00:00+00:00", "2026-03-08T13:00:00+00:00",
        "2026-03-09T13:00:00+00:00",
    ]
    assert [item.raw["recurrence_id"] for item in items if item.title == "Day"] == [
        "2026-03-07", "2026-03-09",
    ]
    assert status == ("connected" if provider == "iCloud" else 0)


@pytest.mark.parametrize("provider", ["iCloud", "DAV"])
def test_overlapping_occurrences_with_ambiguous_identity_are_omitted(monkeypatch, provider):
    master = event(extra="RRULE:FREQ=DAILY;COUNT=2\r\n")
    override = event(extra="RECURRENCE-ID:20260301T090000Z\r\n",
                     start="20260302T090000Z", end="20260302T100000Z")
    browse = setup_provider(monkeypatch, provider, [resource(master + override)])
    items, status = browse()
    assert not items
    assert ("omitted" in status) if provider == "iCloud" else status == 1
