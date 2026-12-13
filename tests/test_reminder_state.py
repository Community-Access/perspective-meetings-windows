import hashlib
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from perspective_meetings.reminder_state import ReminderState


UTC = timezone.utc
START = datetime(2026, 12, 12, 9, tzinfo=UTC)


@pytest.fixture
def state_path(tmp_path):
    return tmp_path / "state.json"


def event(key="event-1", source="icloud", start=START, end=None):
    return {
        "key": key, "title": "Private title", "source": source, "start": start,
        "end": end or start + timedelta(hours=1),
        "url": "https://example.invalid/?password=secret",
    }


def poll(engine, now, events, leads=(15, 5), complete=("icloud",), windows=None):
    return engine.reconcile(now, events, leads, complete, windows)


def test_leads_deduplicate_across_poll_and_restart(state_path):
    item = event()
    state = ReminderState(state_path)
    assert poll(state, START - timedelta(minutes=16), [item]) == ([], [])
    due, new = poll(state, START - timedelta(minutes=15), [item], (5, 15, 15))
    assert due == [item] and new == ["event-1"]
    # Delivery is retried until explicitly acknowledged.
    assert poll(state, START - timedelta(minutes=14), [item])[1] == ["event-1"]
    state.mark_notified("event-1")
    state = ReminderState(state_path)
    assert poll(state, START - timedelta(minutes=10), [item]) == ([item], [])
    assert poll(state, START - timedelta(minutes=5), [item]) == ([item], ["event-1"])
    state.mark_notified("event-1")
    assert poll(state, START, [item]) == ([item], [])
    assert poll(state, START + timedelta(hours=1), [item]) == ([], [])
    poll(state, START + timedelta(hours=1), [])
    assert json.loads(state_path.read_text(encoding="utf-8"))["events"] == {}


def test_missed_offsets_coalesce_and_snooze_survives_restart(state_path):
    state = ReminderState(state_path)
    item = event()
    assert poll(state, START, [item])[1] == ["event-1"]
    state.snooze("event-1", 10, START)
    state = ReminderState(state_path)
    assert poll(state, START + timedelta(minutes=9), [item]) == ([], [])
    assert poll(state, START + timedelta(minutes=10), [item]) == ([item], ["event-1"])
    state.mark_notified("event-1")
    assert poll(state, START + timedelta(minutes=11), [item]) == ([item], [])
    assert poll(ReminderState(state_path), START + timedelta(minutes=12), [item])[1] == []


@pytest.mark.parametrize("key,source", [("local:42", "local"), ("icloud:abc123", "icloud")])
def test_prefixed_keys_remain_visible_without_repeated_alerts(state_path, key, source):
    state = ReminderState(state_path)
    item = event(key, source)
    due, alerts = poll(state, START - timedelta(minutes=15), [item], complete=(source,))
    assert due == [item] and alerts == [key]
    state.mark_notified(key)
    for minute in (14, 13, 12):
        assert poll(state, START - timedelta(minutes=minute), [item], complete=(source,)) == (
            [item], []
        )
    assert poll(state, START - timedelta(minutes=5), [item], complete=(source,))[1] == [key]


def test_snooze_overlaps_new_lead_and_expiry(state_path):
    state = ReminderState(state_path)
    item = event()
    poll(state, START - timedelta(minutes=15), [item])
    state.mark_notified("event-1")
    state.snooze("event-1", 15, START - timedelta(minutes=15))
    assert poll(state, START - timedelta(minutes=5), [item]) == ([], [])
    assert poll(state, START, [item])[1] == ["event-1"]
    state.mark_notified("event-1")
    assert poll(state, START + timedelta(minutes=1), [item])[1] == []
    state.snooze("event-1", 90, START + timedelta(minutes=1))
    assert poll(state, START + timedelta(hours=1), [item]) == ([], [])


def test_dismissal_survives_metadata_edits_but_moved_event_alerts(state_path):
    state = ReminderState(state_path)
    item = event()
    poll(state, START - timedelta(minutes=15), [item])
    state.dismiss("event-1")
    changed = event()
    changed["title"] = "New title"
    changed["url"] = None
    state = ReminderState(state_path)
    assert poll(state, START, [changed], (60, 10, 0)) == ([], [])
    with pytest.raises(ValueError):
        state.snooze("event-1", 5, START)
    moved = event(start=START + timedelta(minutes=30))
    assert poll(state, START, [moved]) == ([], [])
    state = ReminderState(state_path)
    assert poll(state, START + timedelta(minutes=15), [moved]) == ([moved], ["event-1"])


def test_moved_event_resets_snooze_and_delivered_leads(state_path):
    state = ReminderState(state_path)
    item = event()
    now = START - timedelta(minutes=15)
    poll(state, now, [item])
    state.mark_notified("event-1")
    state.snooze("event-1", 120, now)
    moved = event(start=START + timedelta(minutes=30))
    assert poll(state, now, [moved]) == ([], [])
    state = ReminderState(state_path)
    assert poll(state, START + timedelta(minutes=15), [moved]) == ([moved], ["event-1"])


def test_edit_reschedules_active_events_but_not_metadata_edits(state_path):
    state = ReminderState(state_path)
    item = event()
    poll(state, START - timedelta(minutes=15), [item])
    state.mark_notified("event-1")
    item["title"] = "Edited"
    assert poll(state, START - timedelta(minutes=14), [item])[1] == []
    moved = event(start=START + timedelta(hours=1))
    assert poll(state, START, [moved]) == ([], [])
    assert poll(state, START + timedelta(minutes=45), [moved])[1] == ["event-1"]


def test_missing_records_only_deleted_for_complete_sources(state_path):
    state = ReminderState(state_path)
    cloud, local = event(), event("local", "local")
    poll(state, START - timedelta(minutes=15), [cloud, local], complete=("icloud", "local"))
    state.dismiss("event-1")
    state.dismiss("local")
    # iCloud failed, but the complete local snapshot shows deletion.
    poll(state, START - timedelta(minutes=14), [], complete={"icloud": False, "local": True})
    state = ReminderState(state_path)
    assert poll(state, START - timedelta(minutes=13), [cloud, local])[1] == ["local"]
    state.dismiss("local")
    poll(state, START - timedelta(minutes=12), [], complete=("icloud",))
    assert poll(state, START - timedelta(minutes=11), [cloud, local])[1] == ["event-1"]
    # Missing partial-source records remain, including past their stored end.
    poll(state, START + timedelta(hours=1), [], complete=())
    assert len(json.loads(state_path.read_text(encoding="utf-8"))["events"]) == 2
    extended = event(end=START + timedelta(hours=2))
    assert poll(state, START + timedelta(hours=1), [extended], complete=())[1] == ["event-1"]
    state.dismiss("event-1")
    poll(state, START + timedelta(hours=2), [], complete=("icloud", "local"))
    assert json.loads(state_path.read_text(encoding="utf-8"))["events"] == {}


def test_source_windows_bound_pruning_and_preserve_partial_sources(state_path):
    state = ReminderState(state_path)
    window_end = START + timedelta(hours=2)
    items = [
        event("old", start=START - timedelta(hours=3)),
        event("touching", start=START - timedelta(hours=1)),
        event("overlap", start=START - timedelta(minutes=30)),
        event("first", start=START),
        event("inside", start=START + timedelta(hours=1)),
        event("boundary", start=window_end),
        event("future", start=window_end + timedelta(days=1)),
        event("partial", "partial", start=START),
        event("unspecified", "unspecified", start=START),
    ]
    poll(state, START - timedelta(days=1), items, complete=())
    state.dismiss("future")
    windows = {"icloud": (START, window_end), "partial": (START, window_end)}
    poll(state, START, [], complete={"icloud": True, "partial": False, "unspecified": True},
         windows=windows)
    persisted = json.loads(state_path.read_text(encoding="utf-8"))["events"]
    keys = {hashlib.sha256(key.encode()).hexdigest() for key in
            ("touching", "overlap", "boundary", "future", "partial", "unspecified")}
    assert set(persisted) == keys
    state = ReminderState(state_path)
    future = items[6]
    assert poll(state, future["start"] - timedelta(minutes=5), [future], complete=(),
                windows=windows) == ([], [])
    poll(state, START, [], complete=("icloud",))  # No windows preserves legacy pruning.
    persisted = json.loads(state_path.read_text(encoding="utf-8"))["events"]
    assert set(persisted) == {
        hashlib.sha256(key.encode()).hexdigest() for key in ("partial", "unspecified")
    }


@pytest.mark.parametrize("windows", [
    [],
    {"icloud": (START, START)},
    {"icloud": (START.replace(tzinfo=None), START)},
    {"icloud": (START,)},
    {"": (START, START + timedelta(hours=1))},
])
def test_invalid_source_windows_leave_state_unchanged(state_path, windows):
    state = ReminderState(state_path)
    poll(state, START, [event()])
    original = state_path.read_bytes()
    with pytest.raises(ValueError):
        poll(state, START, [], windows=windows)
    assert state_path.read_bytes() == original


def test_dismissed_event_remains_dismissed_when_extended_after_expiry(state_path):
    state = ReminderState(state_path)
    item = event()
    poll(state, START, [item])
    state.dismiss("event-1")
    assert poll(state, START + timedelta(hours=1), [item]) == ([], [])
    extended = event(end=START + timedelta(hours=2))
    assert poll(ReminderState(state_path), START + timedelta(hours=1), [extended]) == ([], [])


def test_timezone_instants_and_dst_fold(state_path):
    zone = ZoneInfo("America/New_York")
    start = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=1)
    item = event(start=start, end=datetime(2026, 11, 1, 2, 30, tzinfo=zone))
    state = ReminderState(state_path)
    # The first 01:15 is 75 real minutes before the second 01:30.
    assert poll(state, datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=0), [item]) == ([], [])
    assert poll(state, datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1), [item])[1] == ["event-1"]


def test_persistent_state_contains_no_titles_urls_or_raw_identifiers(state_path):
    state = ReminderState(state_path)
    item = event("https://private.invalid/key", "https://private.invalid/source")
    state.reconcile(START, [item], [15], [])
    data = state_path.read_text(encoding="utf-8")
    for private in (item["key"], item["source"], item["title"], item["url"], "password", "secret"):
        assert private not in data


def test_invalid_input_is_transactional_and_errors_are_explicit(state_path):
    state = ReminderState(state_path)
    item = event()
    poll(state, START, [item])
    original = state_path.read_bytes()
    with pytest.raises(ValueError):
        poll(state, START, [item, item])
    with pytest.raises(ValueError):
        poll(state, START.replace(tzinfo=None), [item])
    with pytest.raises(ValueError):
        poll(state, START, [dict(item, end=START)])
    with pytest.raises(ValueError):
        poll(state, START, [item], leads=[True])
    with pytest.raises(ValueError):
        poll(state, START, [item], complete={"icloud": 1})
    with pytest.raises(ValueError):
        state.snooze("event-1", 0, START)
    with pytest.raises(KeyError):
        state.dismiss("missing")
    assert state_path.read_bytes() == original
    with pytest.raises(ValueError):
        state.mark_notified("missing")
    state_path.write_text('{"version": 1, "events": {"bad": {}}}', encoding="utf-8")
    with pytest.raises(ValueError):
        ReminderState(state_path)


def test_failed_atomic_write_does_not_change_live_or_disk_state(state_path):
    state = ReminderState(state_path)
    item = event()
    poll(state, START, [item])
    original = state_path.read_bytes()
    with patch("perspective_meetings.reminder_state.os.replace", side_effect=OSError("failure")):
        with pytest.raises(OSError):
            state.dismiss("event-1")
    assert state_path.read_bytes() == original
    assert list(state_path.parent.iterdir()) == [state_path]
    assert poll(state, START, [item])[1] == ["event-1"]
