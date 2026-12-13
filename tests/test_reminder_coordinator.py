from datetime import datetime
from types import SimpleNamespace

import wx
import pytest

from perspective_meetings import reminder_coordinator as coordinator


class Cloud:
    def __init__(self, _data_dir):
        self.window = None
        self.calls = []

    def poll(self, enabled, now, lead):
        self.calls.append((enabled, lead))
        return [], False, ""

    def close(self):
        pass


class Window:
    def __init__(self, _parent, _join, _snooze, _dismiss, snooze_minutes):
        self.snooze_interval = SimpleNamespace(SetValue=lambda _value: None)
        self.rows = []
        self.shown = 0
        self.hidden = False

    def set_reminders(self, rows):
        self.rows = rows

    def show_for_due(self):
        self.shown += 1

    def Hide(self):
        self.hidden = True

    def Destroy(self):
        pass


def setup_scheduler(tmp_path, monkeypatch, mode="both", scope="all"):
    app = wx.GetApp() or wx.App(False)
    monkeypatch.setattr(coordinator, "ICloudReminderPoller", Cloud)
    monkeypatch.setattr(coordinator, "ReminderWindow", Window)
    frame = wx.Frame(None)
    frame.preferences = SimpleNamespace(
        reminder_mode=mode, reminder_scope=scope, reminder_lead_minutes=(15, 5),
        reminder_snooze_minutes=5, icloud_reminders_enabled=False,
    )
    notices = []
    frame.notify_due_reminder = lambda: notices.append("notice")
    scheduler = coordinator.ReminderCoordinator(frame, tmp_path / "calendar.sqlite3")
    scheduler.running = True
    return app, frame, scheduler, notices


def test_automatic_and_explicit_reminders_merge_and_snooze(tmp_path, monkeypatch):
    app, frame, scheduler, notices = setup_scheduler(tmp_path, monkeypatch)
    event_id = scheduler.store.add_event(
        "Meeting", "2026-12-13", "09:00", "10:00", 15,
        meeting_link="https://example.com/meeting",
    )
    now = datetime(2026, 12, 13, 8, 45).astimezone()
    try:
        scheduler._check(now)
        assert notices == ["notice"]
        assert scheduler.window.shown == 1
        assert len(scheduler.window.rows) == 1
        item = scheduler.current["local:" + event_id]
        assert item["automatic"] and len(item["explicit"]) == 1
        scheduler._check(now)
        assert notices == ["notice"] and scheduler.window.shown == 1
        scheduler.state.snooze("local:" + event_id, 5, now)
        coordinator.snooze_reminder(scheduler.store, item["explicit"][0], 5, now.timestamp())
        scheduler._check(now)
        assert scheduler.current == {}
        scheduler._check(now.replace(minute=50))
        assert notices == ["notice", "notice"]
        assert scheduler.window.shown == 2
    finally:
        scheduler.stop()
        frame.Destroy()
        app.ProcessPendingEvents()


def test_selected_only_uses_explicit_and_neither_disables(tmp_path, monkeypatch):
    app, frame, scheduler, notices = setup_scheduler(tmp_path, monkeypatch, "window", "selected")
    scheduler.store.add_event("No explicit reminder", "2026-12-13", "09:00", "10:00")
    scheduler.store.add_event("Selected", "2026-12-13", "09:00", "10:00", 15)
    now = datetime(2026, 12, 13, 8, 45).astimezone()
    try:
        scheduler._check(now)
        assert [row["title"] for row in scheduler.window.rows] == ["Selected"]
        assert notices == []
        assert scheduler.icloud.calls[-1][0] is False
        frame.preferences.reminder_mode = "none"
        scheduler._check(now)
        assert not scheduler.current and scheduler.window.hidden
    finally:
        scheduler.stop()
        frame.Destroy()
        app.ProcessPendingEvents()


def test_join_uses_current_local_link_and_dismiss_prevents_repeat(tmp_path, monkeypatch):
    app, frame, scheduler, _notices = setup_scheduler(tmp_path, monkeypatch, "window")
    event_id = scheduler.store.add_event(
        "Meeting", "2026-12-13", "09:00", "10:00", 15,
        meeting_link="https://example.com/old",
    )
    now = datetime(2026, 12, 13, 8, 45).astimezone()
    opened = []
    monkeypatch.setattr(coordinator.os, "startfile", opened.append)
    try:
        scheduler._check(now)
        scheduler.store.edit_event(
            event_id, "Meeting", "2026-12-13", "09:00", "10:00",
            meeting_link="https://example.com/new",
        )
        scheduler.join("local:" + event_id)
        assert opened == ["https://example.com/new"]
        item = scheduler.current["local:" + event_id]
        scheduler.state.dismiss("local:" + event_id)
        for reminder_id in item["explicit"]:
            coordinator.dismiss_reminder(scheduler.store, reminder_id)
        scheduler._check(now.replace(minute=55))
        assert scheduler.current == {}
    finally:
        scheduler.stop()
        frame.Destroy()
        app.ProcessPendingEvents()


def test_outstanding_reminder_survives_restart_without_new_windows_alert(tmp_path, monkeypatch):
    app, frame, scheduler, notices = setup_scheduler(tmp_path, monkeypatch, "both")
    scheduler.store.add_event("Meeting", "2026-12-13", "09:00", "10:00", 15)
    now = datetime(2026, 12, 13, 8, 45).astimezone()
    try:
        scheduler._check(now)
        assert notices == ["notice"]
        scheduler.stop()
        scheduler = coordinator.ReminderCoordinator(frame, tmp_path / "calendar.sqlite3")
        scheduler.running = True
        scheduler._check(now)
        assert notices == ["notice"]
        assert scheduler.window.shown == 1
    finally:
        scheduler.stop()
        frame.Destroy()
        app.ProcessPendingEvents()


def test_icloud_event_is_offered_when_background_access_is_enabled(tmp_path, monkeypatch):
    app, frame, scheduler, notices = setup_scheduler(tmp_path, monkeypatch, "both")
    now = datetime(2026, 12, 13, 8, 45).astimezone()
    event = {
        "key": "icloud:occurrence", "title": "Cloud meeting", "source": "iCloud",
        "start": now.replace(hour=9, minute=0), "end": now.replace(hour=10, minute=0),
        "url": "https://example.com/meeting",
    }

    def poll(enabled, _now, _lead):
        return ([event] if enabled else [], False, "")

    scheduler.icloud.poll = poll
    try:
        scheduler._check(now)
        assert scheduler.current == {} and notices == []
        frame.preferences.icloud_reminders_enabled = True
        scheduler._check(now)
        assert scheduler.window.rows[0]["title"] == "Cloud meeting"
        assert scheduler.window.rows[0]["can_join"]
        assert notices == ["notice"]
    finally:
        scheduler.stop()
        frame.Destroy()
        app.ProcessPendingEvents()


def test_only_one_scheduler_can_own_a_data_directory(tmp_path, monkeypatch):
    app, frame, scheduler, _notices = setup_scheduler(tmp_path, monkeypatch)
    try:
        with pytest.raises(OSError, match="another application instance"):
            coordinator.ReminderCoordinator(frame, tmp_path / "calendar.sqlite3")
        scheduler.stop()
        scheduler = coordinator.ReminderCoordinator(frame, tmp_path / "calendar.sqlite3")
    finally:
        scheduler.stop()
        frame.Destroy()
        app.ProcessPendingEvents()
