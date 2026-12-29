"""DAV account discovery and safe event normalization for the unified agenda."""

from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from .calendar_sources import AgendaItem
from .library import validate_url


class DAVAgendaError(Exception):
    """A safe-to-display DAV calendar loading error."""


class DAVPasswordRequired(DAVAgendaError):
    """An account has no saved password and needs an explicit session prompt."""


MAX_RESOURCE_SIZE = 2 * 1024 * 1024


def _text(value, limit=500):
    return " ".join(str(value or "").split())[:limit]


def _inspect_resources(events):
    """Inspect a whole collection before trusting that exceptions are complete."""
    from icalendar import Calendar

    from .calendar_recurrence import MAX_RESULTS, MAX_WORK

    resources, counts, uncertain, limited = [], {}, False, False
    for index, event in enumerate(events):
        if index >= MAX_WORK:
            limited = True
            break
        try:
            data = event.data
            if not isinstance(data, (str, bytes)) or len(data) > MAX_RESOURCE_SIZE:
                raise ValueError
            components = Calendar.from_ical(data).walk("VEVENT")
            if not components or len(components) > MAX_RESULTS:
                raise ValueError
            uids = set()
            for component in components:
                uid = component.get("uid")
                if uid is None or isinstance(uid, list) or not str(uid).strip():
                    uncertain = True
                else:
                    uids.add(str(uid))
            for uid in uids:
                counts[uid] = counts.get(uid, 0) + 1
            recurring = len(components) != 1 or any(
                key in component for component in components
                for key in ("rrule", "rdate", "exdate", "exrule", "recurrence-id"))
            resources.append((event, data, uids, recurring))
        except Exception:  # noqa: BLE001 - malformed provider data may contain private information
            uncertain = True
            resources.append((event, None, set(), False))
    return resources, counts, uncertain or limited, limited


def _valid_bounds(start, end):
    return (isinstance(start, datetime) and isinstance(end, datetime)
            and start.utcoffset() is not None and end.utcoffset() is not None
            and start < end)


def _occurrence_key(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    return value.isoformat()


def _recurring_rows(data, calendar_name, start, end):
    """Expand one safe resource, retaining original rather than moved occurrence IDs."""
    from icalendar import Calendar

    from .calendar_recurrence import _series, ical_rows

    if not _valid_bounds(start, end):
        raise ValueError("A bounded, timezone-aware range is required.")
    parsed = Calendar.from_ical(data)
    (_, _, _, original_start, original_end, _, _, _, _, _, _, overrides) = _series(
        parsed, parsed.walk("VEVENT"))
    durations = [original_end - original_start]
    durations.extend(value[1] - value[0] for value in overrides.values() if value is not None)
    # ical_rows selects by start day; include starts before the range which overlap it.
    padding = max(value.days + 2 for value in durations)
    first_ordinal = max(1, start.astimezone().date().toordinal() - padding)
    first = date.fromordinal(first_ordinal)
    last = end.astimezone().date()
    rows = ical_rows(data, calendar_name, "Occurrences", first, last)
    if rows is None or any(row.start is None for row in rows):
        raise ValueError("This recurrence cannot be expanded safely.")

    def signature(start_value, end_value, title):
        return _occurrence_key(start_value), _occurrence_key(end_value), title

    changed = {}
    for key, value in overrides.items():
        if value is not None:
            sig = signature(*value)
            if sig in changed:
                raise ValueError("Occurrence identities are ambiguous.")
            changed[sig] = key
    seen_signatures, seen_keys, result = set(), set(), []
    for row in rows:
        sig = signature(row.start, row.end, row.title)
        if sig in seen_signatures:
            raise ValueError("Occurrence identities are ambiguous.")
        seen_signatures.add(sig)
        key = _occurrence_key(changed.get(sig, row.start))
        if key in seen_keys:
            raise ValueError("Occurrence identities are ambiguous.")
        seen_keys.add(key)
        result.append((row, key))
    return result


def _occurrence_item(source, calendar_url, event_url, calendar_name, row, key,
                     account_id="", account_label=""):
    start, end = row.start, row.end
    if isinstance(start, datetime):
        start = start.astimezone().replace(tzinfo=None)
        end = end.astimezone().replace(tzinfo=None)
    raw = {"source_calendar_url": calendar_url, "resource_url": event_url,
           "calendar_name": calendar_name, "recurrence_id": key, "read_only": True}
    if account_id:
        raw.update(account_id=account_id, account_name=account_label)
    return AgendaItem(source, event_url + "#occurrence:" + quote(key, safe=""),
                      _text(row.title) or "(No title)", start, end, raw,
                      account_id=account_id, account_name=account_label,
                      calendar_id=calendar_url, calendar_name=calendar_name)


def _event_item(client, account, calendar, event):
    from icalendar import Calendar

    calendar_url = client.dav_policy.validate(str(calendar.url))
    event_url = client.dav_policy.validate(str(event.url))
    parsed = Calendar.from_ical(event.data)
    components = parsed.walk("VEVENT")
    if len(components) != 1:
        return None
    component = components[0]
    if any(component.get(key) for key in (
            "rrule", "rdate", "exdate", "exrule", "recurrence-id")):
        return None
    if "dtstart" not in component or "dtend" not in component or "duration" in component:
        return None
    start, end = component.decoded("dtstart"), component.decoded("dtend")
    if type(start) is not type(end) or type(start) not in (date, datetime) or end <= start:
        return None
    if isinstance(start, datetime):
        if start.utcoffset() is None or end.utcoffset() is None:
            return None
        start = start.astimezone().replace(tzinfo=None)
        end = end.astimezone().replace(tzinfo=None)
    account_id = account["id"]
    calendar_name = _text(calendar.name, 120) or "(Unnamed calendar)"
    account_name = _text(account.get("display_name"), 120) or _text(
        account.get("username"), 120) or "DAV account"
    link = component.get("url")
    link = str(link) if link is not None else ""
    if not validate_url(link):
        link = ""
    raw = {
        "account_id": account_id,
        "account_name": account_name,
        "calendar_url": calendar_url,
        "calendar_name": calendar_name,
        "event_url": event_url,
        "meeting_link": link,
        "read_only": True,
    }
    return AgendaItem("DAV", event_url, _text(component.get("summary")) or "(No title)",
                      start, end, raw, account_id=account_id, account_name=account_name,
                      calendar_id=calendar_url, calendar_name=calendar_name)


def _overlaps(item, start, end):
    first = item.start
    last = item.end
    if isinstance(first, date) and not isinstance(first, datetime):
        first = datetime.combine(first, datetime.min.time()).astimezone()
        last = datetime.combine(last, datetime.min.time()).astimezone()
    elif isinstance(first, datetime):
        first = first.astimezone()
        last = last.astimezone()
    return first < end.astimezone() and last > start.astimezone()


def browse_account(data_dir, account_id, start, end, password=None):
    """Read one account's calendars; never create, update, or delete server data."""
    from .dav_account import DAVAccountError, DAVAccountStore
    from .dav_calendar import DAVCalendarError, connect
    from .icloud_calendar import list_events

    if not _valid_bounds(start, end):
        raise DAVAgendaError("A valid bounded calendar range is required.")
    from .calendar_recurrence import MAX_RESULTS

    store = DAVAccountStore(data_dir)
    try:
        account = store.get_account(account_id)
    except (DAVAccountError, OSError, ValueError):
        raise DAVAgendaError("Could not read the selected DAV account.") from None
    if not account:
        raise DAVAgendaError("The selected DAV account is unavailable.")
    secret = password if password is not None else account.get("password")
    if not secret:
        raise DAVPasswordRequired("Enter the DAV account password to load its calendars.")
    try:
        client, calendars = connect(account, secret)
    except (DAVCalendarError, OSError, ValueError):
        raise DAVAgendaError("Could not connect to the selected DAV account.") from None
    try:
        items, choices, omitted = [], [], 0
        for calendar in calendars:
            calendar_url = client.dav_policy.validate(str(calendar.url))
            calendar_name = _text(calendar.name, 120) or "(Unnamed calendar)"
            choices.append((account_id, calendar_url, account_name(account), calendar_name))
            try:
                resources = list_events(calendar)
            except Exception:  # noqa: BLE001 - provider data is private
                omitted += 1
                resources = []
            resources, counts, uncertain, limited = _inspect_resources(resources)
            if limited:
                omitted += 1
            for event, data, uids, recurring in resources:
                try:
                    if recurring:
                        if uncertain or any(counts[uid] > 1 for uid in uids):
                            raise ValueError("The collection may contain detached exceptions.")
                        event_url = client.dav_policy.validate(str(event.url))
                        rows = _recurring_rows(data, calendar_name, start, end)
                        found = [_occurrence_item(
                            "DAV", calendar_url, event_url, calendar_name, row, key,
                            account_id, account_name(account)) for row, key in rows]
                        found = [item for item in found if _overlaps(item, start, end)]
                        if len(items) + len(found) > MAX_RESULTS:
                            raise ValueError("The agenda occurrence limit was reached.")
                        items.extend(found)
                        continue
                    item = _event_item(client, account, calendar, event)
                except Exception:  # noqa: BLE001 - omit malformed/untrusted entries
                    omitted += 1
                    continue
                if item is None:
                    omitted += 1
                elif _overlaps(item, start, end):
                    items.append(item)
        return items, choices, omitted
    except Exception:  # noqa: BLE001 - provider responses may contain private data
        raise DAVAgendaError("Could not read DAV calendars. Check the account and connection.") from None
    finally:
        client.close()


def open_account(data_dir, account_id, password=None):
    """Open one explicitly selected account and return its live client and calendars."""
    from .dav_account import DAVAccountError, DAVAccountStore
    from .dav_calendar import connect

    try:
        account = DAVAccountStore(data_dir).get_account(account_id)
    except (DAVAccountError, OSError, ValueError):
        raise DAVAgendaError("Could not read the selected DAV account.") from None
    if not account:
        raise DAVAgendaError("The selected DAV account is unavailable.")
    secret = password if password is not None else account.get("password")
    if not secret:
        raise DAVPasswordRequired("Enter the DAV account password to continue.")
    try:
        client, calendars = connect(account, secret)
        return client, account, calendars
    except Exception as exc:  # noqa: BLE001 - provider errors may contain private data
        raise DAVAgendaError("Could not connect to the selected DAV account.") from exc


def load_event_for_review(data_dir, account_id, calendar_url, event_url, password=None):
    """Load a reviewed DAV event using the live client returned for its later mutation."""
    from urllib.parse import urlsplit

    from .dav_calendar import DAVCalendarError, load_event
    from .dav_policy import DAVAddressError

    client, account, calendars = open_account(data_dir, account_id, password)
    try:
        calendar = next(
            (item for item in calendars
             if client.dav_policy.validate(str(item.url)) == calendar_url),
            None,
        )
        if calendar is None:
            raise DAVAgendaError("The selected DAV calendar is no longer available.")
        resource = client.dav_policy.validate(event_url)
        collection = urlsplit(calendar_url)
        target = urlsplit(resource)
        collection_path = collection.path.rstrip("/") + "/"
        if (target.scheme != collection.scheme or target.netloc != collection.netloc
                or target.query or target.fragment
                or not target.path.startswith(collection_path)):
            raise DAVAgendaError("The selected DAV event is outside its calendar.")
        snapshot = load_event(client, resource)
        return client, account, calendar, snapshot
    except (DAVCalendarError, DAVAddressError, DAVAgendaError):
        client.close()
        raise
    except Exception:  # noqa: BLE001 - provider responses may contain private data
        client.close()
        raise DAVAgendaError("The DAV event could not be loaded safely.") from None


def account_name(account):
    return (_text(account.get("display_name"), 120)
            or _text(account.get("username"), 120)
            or "DAV account")


def browse_accounts(data_dir, accounts, start, end, passwords=None):
    """Aggregate independent account results without discarding healthy accounts."""
    passwords = passwords or {}
    items, calendars, failures, omitted = [], [], [], 0
    for account in accounts:
        account_id = account.get("id")
        if not isinstance(account_id, str) or not account_id:
            continue
        try:
            found, choices, skipped = browse_account(
                data_dir, account_id, start, end, passwords.get(account_id))
        except DAVPasswordRequired:
            failures.append(account_id)
            continue
        except DAVAgendaError:
            failures.append(account_id)
            continue
        items.extend(found)
        calendars.extend(choices)
        omitted += skipped
    return items, calendars, failures, omitted
