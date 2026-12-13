"""Convert calendar occurrences to detached reminder snapshots."""

from datetime import datetime, time, timedelta

from .calendar_sources import local_item
from .library import validate_url


def local_reminder_event(event):
    item = local_item(event)
    link = event.get("meeting_link")
    return {
        "key": "local:" + item.event_id,
        "title": item.title,
        "source": "Local",
        "start": item.start.astimezone(),
        "end": item.end.astimezone(),
        "url": link if validate_url(link) else None,
    }


def icloud_reminder_event(event):
    if event.all_day:
        start = datetime.combine(event.start, time.min).astimezone()
        end = datetime.combine(event.end, time.min).astimezone()
    else:
        start, end = event.start, event.end
    return {
        "key": "icloud:" + event.occurrence_id,
        "title": event.title,
        "source": "iCloud",
        "start": start,
        "end": end,
        "url": event.meeting_url if validate_url(event.meeting_url) else None,
    }


def local_events(store, now, max_lead):
    """Include overnight events and events within the configured lead window."""
    first = (now - timedelta(days=1)).date().isoformat()
    last = (now + timedelta(minutes=max_lead, days=1)).date().isoformat()
    return [local_reminder_event(event) for event in store.list_events_range(first, last)]
