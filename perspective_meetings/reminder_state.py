"""Persistent, GUI-independent event reminder scheduling.

Keys must identify individual occurrences globally and must not be reused for
different occurrences. All datetimes must be aware. One instance owns a state
file; concurrent writers are not supported.

``reconcile`` returns (due_records, new_notification_keys). Each due record
is a copy of the supplied event dictionary, with only key, title, source,
start, end and url. A due record remains visible after notification until
dismissed, snoozed or expired. Call ``mark_notified(key)`` only after a
notification is successfully delivered; otherwise it is offered again.
Several elapsed offsets for one event are coalesced into one notification.
"""

import copy
import hashlib
import json
import os
import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _instant(value, name):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _minutes(value, name, minimum):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer of at least {minimum}")
    try:
        timedelta(minutes=value)
    except OverflowError as exc:
        raise ValueError(f"{name} is too large") from exc
    return value


def _parse_instant(value):
    if not isinstance(value, str):
        raise ValueError("Invalid reminder state timestamp")
    try:
        return _instant(datetime.fromisoformat(value), "state timestamp")
    except (ValueError, OverflowError) as exc:
        raise ValueError("Invalid reminder state timestamp") from exc


def _is_digest(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


class ReminderState:
    """Persist scheduling state in ``path``; the parent directory must exist."""

    def __init__(self, path):
        self.path = Path(path)
        self._ready = {}
        try:
            with self.path.open("r", encoding="utf-8") as file:
                document = json.load(file)
        except FileNotFoundError:
            self._events = {}
            return
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("Invalid reminder state file") from exc
        self._events = self._validate_state(document)

    @staticmethod
    def _validate_state(document):
        if (not isinstance(document, dict) or set(document) != {"version", "events"}
                or type(document["version"]) is not int or document["version"] != 1
                or not isinstance(document["events"], dict)):
            raise ValueError("Invalid reminder state file")
        for key, state in document["events"].items():
            if (not _is_digest(key) or not isinstance(state, dict)
                    or set(state) != {"source", "start", "end", "dismissed",
                                      "notified", "snooze_until"}
                    or not _is_digest(state["source"])
                    or type(state["dismissed"]) is not bool
                    or not isinstance(state["notified"], list)):
                raise ValueError("Invalid reminder state record")
            start = _parse_instant(state["start"])
            end = _parse_instant(state["end"])
            if end <= start:
                raise ValueError("Invalid reminder state interval")
            if state["snooze_until"] is not None:
                _parse_instant(state["snooze_until"])
            for lead in state["notified"]:
                _minutes(lead, "stored lead", 0)
            if len(set(state["notified"])) != len(state["notified"]):
                raise ValueError("Invalid reminder state offsets")
        return document["events"]

    def _commit(self, events):
        if events == self._events:
            return
        data = json.dumps({"version": 1, "events": events}, sort_keys=True)
        temporary = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        self._events = events

    def reconcile(self, now, events, lead_minutes, complete_sources, source_windows=None):
        """Reconcile snapshots and return ``(due_records, new_notification_keys)``.

        ``complete_sources`` is an iterable of complete source strings, or a
        mapping of sources to boolean completeness. Missing events are removed
        only for complete sources.
        If ``source_windows`` is provided, it maps sources to aware
        ``(start, end)`` bounds. Missing state is removed only when its start
        is in the half-open window, or its end is strictly before the window.
        Sources without a window are retained, even if marked complete.
        No metadata for absent events is available, so they cannot be due.
        Expired state is retained until a complete snapshot omits the event,
        preserving dismissals if an event is extended or a source is partial.
        """
        now = _instant(now, "now")
        if isinstance(lead_minutes, (str, bytes)):
            raise ValueError("lead_minutes must be an iterable of integers")
        leads = sorted({_minutes(value, "lead", 0) for value in lead_minutes},
                       reverse=True)
        if isinstance(complete_sources, (str, bytes)):
            raise ValueError("complete_sources must be an iterable of sources")
        if isinstance(complete_sources, Mapping):
            if any(type(value) is not bool for value in complete_sources.values()):
                raise ValueError("source completeness must be boolean")
            sources = set(complete_sources)
            complete_sources = (source for source, value in complete_sources.items() if value)
        else:
            sources = set(complete_sources)
            complete_sources = sources
        if any(not isinstance(source, str) or not source for source in sources):
            raise ValueError("sources must be nonempty strings")
        complete = {_digest(source) for source in complete_sources}
        windows = None
        if source_windows is not None:
            if not isinstance(source_windows, Mapping):
                raise ValueError("source_windows must be a mapping")
            windows = {}
            for source, bounds in source_windows.items():
                if not isinstance(source, str) or not source:
                    raise ValueError("window sources must be nonempty strings")
                if not isinstance(bounds, (tuple, list)) or len(bounds) != 2:
                    raise ValueError("source window must contain start and end")
                window_start = _instant(bounds[0], "window start")
                window_end = _instant(bounds[1], "window end")
                if window_end <= window_start:
                    raise ValueError("window end must follow window start")
                windows[_digest(source)] = (window_start, window_end)
        snapshots = []
        seen = set()
        for event in events:
            if not isinstance(event, dict):
                raise ValueError("each event must be a dictionary")
            for field in ("key", "source"):
                if not isinstance(event.get(field), str) or not event[field]:
                    raise ValueError(f"event {field} must be a nonempty string")
            if not isinstance(event.get("title"), str):
                raise ValueError("event title must be a string")
            if event.get("url") is not None and not isinstance(event["url"], str):
                raise ValueError("event url must be a string or None")
            start = _instant(event.get("start"), "event start")
            end = _instant(event.get("end"), "event end")
            if end <= start:
                raise ValueError("event end must follow start")
            key = _digest(event["key"])
            if key in seen:
                raise ValueError("duplicate event key")
            seen.add(key)
            # Validate all trigger arithmetic before changing any state.
            try:
                triggers = {lead: start - timedelta(minutes=lead) for lead in leads}
            except OverflowError as exc:
                raise ValueError("lead produces an out-of-range trigger") from exc
            record = {field: event.get(field) for field in
                      ("key", "title", "source", "start", "end", "url")}
            snapshots.append((key, record, start, end, triggers))

        updated = copy.deepcopy(self._events)
        due, new, ready = [], [], {}
        for key, record, start, end, triggers in snapshots:
            if now >= end and key not in updated:
                continue
            state = updated.setdefault(key, {
                "source": _digest(record["source"]), "start": start.isoformat(),
                "end": end.isoformat(), "dismissed": False, "notified": [],
                "snooze_until": None,
            })
            state["source"] = _digest(record["source"])
            if state["start"] != start.isoformat():
                state["start"] = start.isoformat()
                state["notified"] = []
                state["dismissed"] = False
                state["snooze_until"] = None
            state["end"] = end.isoformat()
            if now >= end or state["dismissed"]:
                continue
            elapsed = {lead for lead, trigger in triggers.items() if now >= trigger}
            snooze = state["snooze_until"]
            if snooze is not None and now < _parse_instant(snooze):
                continue
            if snooze is None and not elapsed:
                continue
            due.append(record)
            if snooze is not None or elapsed.difference(state["notified"]):
                new.append(record["key"])
                ready[key] = (elapsed, snooze)
        for key, state in list(updated.items()):
            if key in seen or state["source"] not in complete:
                continue
            if windows is not None:
                window = windows.get(state["source"])
                if window is None:
                    continue
                window_start, window_end = window
                start = _parse_instant(state["start"])
                end = _parse_instant(state["end"])
                if not (window_start <= start < window_end or end < window_start):
                    continue
            del updated[key]
        self._commit(updated)
        self._ready = ready
        return due, new

    def mark_notified(self, key):
        """Acknowledge a key returned in the latest ``new_notification_keys``."""
        digest = _digest(key) if isinstance(key, str) else None
        if digest not in self._ready:
            raise ValueError("key is not awaiting notification")
        elapsed, snooze = self._ready[digest]
        updated = copy.deepcopy(self._events)
        state = updated[digest]
        state["notified"] = sorted(set(state["notified"]) | elapsed)
        if snooze is not None:
            state["snooze_until"] = None
        self._commit(updated)
        del self._ready[digest]

    def snooze(self, key, minutes, now):
        """Suppress reminders for an existing event until ``now + minutes``."""
        minutes = _minutes(minutes, "snooze", 1)
        now = _instant(now, "now")
        digest = _digest(key) if isinstance(key, str) else None
        if digest not in self._events:
            raise KeyError(key)
        state = self._events[digest]
        if state["dismissed"] or now >= _parse_instant(state["end"]):
            raise ValueError("cannot snooze a dismissed or expired event")
        try:
            until = now + timedelta(minutes=minutes)
        except OverflowError as exc:
            raise ValueError("snooze produces an out-of-range time") from exc
        updated = copy.deepcopy(self._events)
        updated[digest]["snooze_until"] = until.isoformat()
        self._commit(updated)
        self._ready.pop(digest, None)

    def dismiss(self, key):
        """Dismiss an existing event, including future offsets."""
        digest = _digest(key) if isinstance(key, str) else None
        if digest not in self._events:
            raise KeyError(key)
        updated = copy.deepcopy(self._events)
        updated[digest]["dismissed"] = True
        updated[digest]["snooze_until"] = None
        self._commit(updated)
        self._ready.pop(digest, None)
