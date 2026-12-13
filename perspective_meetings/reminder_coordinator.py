"""Coordinate local and iCloud reminders on the wx application thread."""

import errno
import os
import sqlite3
from datetime import datetime, time, timedelta

import wx

from .calendar_store import CalendarStore
from .library import validate_url
from .reminder_events import local_events, local_reminder_event
from .reminder_icloud import ICloudReminderPoller
from .reminder_state import ReminderState
from .reminders import dismiss_reminder, due_reminders, snooze_reminder
from .reminder_window import ReminderWindow


class _SchedulerLock:
    def __init__(self, path):
        self.file = path.open("a+b")
        try:
            if self.file.seek(0, os.SEEK_END) == 0:
                self.file.write(b"\0")
                self.file.flush()
            self.file.seek(0)
        except OSError:
            self.file.close()
            raise
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.file.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise OSError("Reminders are already running in another application instance.") from exc
            raise

    def close(self):
        if self.file.closed:
            return
        try:
            self.file.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        finally:
            self.file.close()


class ReminderCoordinator:
    def __init__(self, parent, database_path, interval_ms=30000):
        self.parent = parent
        self.lock = _SchedulerLock(database_path.parent / "reminder-state.lock")
        try:
            self.store = CalendarStore(database_path)
            self.state = ReminderState(database_path.parent / "reminder-state.json")
            self.explicit_state = ReminderState(database_path.parent / "explicit-reminder-state.json")
            self.icloud = ICloudReminderPoller(database_path.parent)
        except (OSError, ValueError, sqlite3.Error):
            if hasattr(self, "store"):
                self.store.close()
            self.lock.close()
            raise
        self.timer = wx.Timer(parent)
        parent.Bind(wx.EVT_TIMER, self._on_timer, self.timer)
        self.interval_ms = interval_ms
        self.running = False
        self.checking = False
        self.window = None
        self.current = {}
        self._displayed = None
        self._presented = set()
        self._cloud_problem = ""
        self._notification_problem = False

    def start(self):
        if not self.running:
            self.running = True
            self.timer.Start(self.interval_ms)
            self.check_now()

    def stop(self):
        if self.store is None:
            return
        self.running = False
        self.timer.Stop()
        self.parent.Unbind(wx.EVT_TIMER, handler=self._on_timer, source=self.timer)
        try:
            self.icloud.close()
            if self.window is not None:
                self.window.Destroy()
                self.window = None
            self.store.close()
            self.store = None
        finally:
            self.lock.close()

    def _on_timer(self, _event):
        self.check_now()

    def preferences_changed(self):
        if self.window is not None:
            self.window.snooze_interval.SetValue(str(self.parent.preferences.reminder_snooze_minutes))
        self.check_now()

    def _get_window(self):
        if self.window is None:
            self.window = ReminderWindow(
                self.parent, self.join, self.snooze, self.dismiss,
                snooze_minutes=self.parent.preferences.reminder_snooze_minutes,
            )
        return self.window

    def show_current(self):
        self.check_now()
        self._refresh_window(force=True)
        self._get_window().show_for_due()

    def _refresh_window(self, force=False):
        if self.window is None and not force:
            return
        rows = [
            {"key": key, "title": item["event"]["title"],
             "source": item["event"]["source"],
             "start_text": item["event"]["start"].astimezone().strftime("%Y-%m-%d %H:%M"),
             "can_join": bool(item["event"]["url"])}
            for key, item in sorted(self.current.items(), key=lambda entry: entry[1]["event"]["start"])
        ]
        if rows != self._displayed or force:
            self._get_window().set_reminders(rows)
            self._displayed = rows

    def check_now(self):
        if not self.running or self.checking:
            return
        self.checking = True
        try:
            self._check(datetime.now().astimezone())
        except (ValueError, KeyError, sqlite3.Error, OSError, RuntimeError) as exc:
            self.timer.Stop()
            self.running = False
            wx.MessageBox(
                "Reminder checking stopped. Review your calendar and reminder settings.\n"
                f"{type(exc).__name__}",
                "Reminders unavailable", wx.OK | wx.ICON_ERROR, self.parent,
            )
        finally:
            self.checking = False

    def _check(self, now):
        preferences = self.parent.preferences
        mode = preferences.reminder_mode
        if mode == "none":
            self.icloud.poll(False, now, max(preferences.reminder_lead_minutes))
            self.current = {}
            self._presented.clear()
            self._refresh_window()
            if self.window is not None:
                self.window.Hide()
            return

        max_lead = max(preferences.reminder_lead_minutes)
        all_events = preferences.reminder_scope == "all"
        cloud, cloud_complete, problem = self.icloud.poll(
            all_events and preferences.icloud_reminders_enabled, now, max_lead
        )
        if problem and problem != self._cloud_problem:
            wx.MessageBox(problem, "iCloud reminders", wx.OK | wx.ICON_WARNING, self.parent)
        self._cloud_problem = problem
        events = local_events(self.store, now, max_lead) if all_events else []
        events += cloud
        sources = {"Local": all_events, "iCloud": cloud_complete}
        first = datetime.combine((now - timedelta(days=1)).date(), time.min).astimezone()
        last = datetime.combine(
            (now + timedelta(minutes=max_lead, days=1)).date() + timedelta(days=1), time.min
        ).astimezone()
        windows = {"Local": (first, last)}
        if cloud_complete and self.icloud.window:
            windows["iCloud"] = self.icloud.window
        due, alerts = self.state.reconcile(
            now, events, preferences.reminder_lead_minutes, sources, source_windows=windows
        )
        items = {event["key"]: {"event": event, "automatic": True, "explicit": []}
                 for event in due}
        explicit = due_reminders(self.store, now.timestamp())
        explicit_events = []
        explicit_rows = {}
        for row in explicit:
            event = local_reminder_event(self.store.get_event(row["event_id"]))
            trigger = row["snooze_until"]
            if trigger is None:
                trigger = event["start"].timestamp() - row["lead_minutes"] * 60
            explicit_key = "explicit:" + row["id"]
            explicit_rows[explicit_key] = (row, event)
            explicit_events.append({
                **event, "key": explicit_key, "source": "Explicit",
                "start": datetime.fromtimestamp(trigger).astimezone(),
            })
        explicit_due, explicit_alerts = self.explicit_state.reconcile(
            now, explicit_events, (0,), ("Explicit",)
        )
        for explicit_event in explicit_due:
            row, event = explicit_rows[explicit_event["key"]]
            item = items.setdefault(event["key"], {"event": event, "automatic": False, "explicit": []})
            item["explicit"].append(row["id"])
        self.current = items
        self._presented.intersection_update(items)
        should_show = bool(items.keys() - self._presented or alerts or explicit_alerts)
        window_success = False
        if mode in ("window", "both"):
            self._refresh_window(force=bool(items) and self.window is None)
            if items and should_show:
                self._get_window().show_for_due()
                self._presented.update(items)
                window_success = True
        elif self.window is not None:
            self._refresh_window()
            self.window.Hide()

        notify_success = False
        if mode in ("windows", "both") and (alerts or explicit_alerts):
            try:
                self.parent.notify_due_reminder()
                notify_success = True
                self._notification_problem = False
            except (OSError, RuntimeError):
                if not self._notification_problem:
                    wx.MessageBox(
                        "Windows could not show the reminder notification. Check Windows "
                        "notification settings; use View Due Reminders to review reminders.",
                        "Reminder notification", wx.OK | wx.ICON_WARNING, self.parent,
                    )
                self._notification_problem = True
        if window_success or notify_success:
            for key in alerts:
                self.state.mark_notified(key)
            for key in explicit_alerts:
                self.explicit_state.mark_notified(key)

    def join(self, key):
        item = self.current.get(key)
        if not item:
            raise ValueError("This reminder is no longer available.")
        event = item["event"]
        if event["source"] == "Local":
            event = local_reminder_event(self.store.get_event(key.removeprefix("local:")))
        if not validate_url(event["url"]):
            raise ValueError("This event has no supported meeting link.")
        try:
            os.startfile(event["url"])
        except (OSError, ValueError) as exc:
            raise OSError("The meeting could not be opened.") from exc

    def _change(self, key, minutes=None):
        item = self.current.get(key)
        if item is None:
            raise ValueError("This reminder is no longer available.")
        now = datetime.now().astimezone()
        try:
            if item["automatic"]:
                if minutes is None:
                    self.state.dismiss(key)
                else:
                    self.state.snooze(key, minutes, now)
            for reminder_id in item["explicit"]:
                if minutes is None:
                    dismiss_reminder(self.store, reminder_id)
                else:
                    snooze_reminder(self.store, reminder_id, minutes, now.timestamp())
        except (sqlite3.Error, KeyError) as exc:
            raise RuntimeError("The reminder could not be updated.") from exc
        self.check_now()

    def snooze(self, key, minutes):
        self._change(key, minutes)

    def dismiss(self, key):
        self._change(key)
