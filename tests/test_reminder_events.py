from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from perspective_meetings.calendar_store import CalendarStore
from perspective_meetings.reminder_events import icloud_reminder_event, local_events


def test_local_snapshot_includes_overnight_and_safe_join_link(tmp_path):
    store = CalendarStore(tmp_path / "calendar.sqlite3")
    try:
        store.add_event(
            "Late meeting", "2026-12-12", "23:00", "01:00", overnight=True,
            meeting_link="https://example.com/meeting",
        )
        now = datetime(2026, 12, 13, 0, 30).astimezone()
        [event] = local_events(store, now, 15)
        assert event["start"].utcoffset() is not None
        assert event["end"] > event["start"]
        assert event["url"] == "https://example.com/meeting"
        assert event["key"].startswith("local:")
    finally:
        store.close()


def test_icloud_snapshot_uses_local_midnight_for_all_day_events():
    item = SimpleNamespace(
        occurrence_id="event", title="All day", all_day=True,
        start=date(2026, 12, 13), end=date(2026, 12, 14), meeting_url=None,
    )
    event = icloud_reminder_event(item)
    assert event["start"] == datetime(2026, 12, 13).astimezone()
    assert event["end"] == datetime(2026, 12, 14).astimezone()
    assert event["key"] == "icloud:event"


def test_icloud_snapshot_preserves_timed_event_zone_and_rejects_bad_link():
    start = datetime(2026, 12, 13, 12, tzinfo=timezone(timedelta(hours=2)))
    item = SimpleNamespace(
        occurrence_id="event", title="Event", all_day=False,
        start=start, end=start + timedelta(hours=1), meeting_url="file:///secret",
    )
    event = icloud_reminder_event(item)
    assert event["start"] == start
    assert event["url"] is None
