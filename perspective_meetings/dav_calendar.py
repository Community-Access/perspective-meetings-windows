"""Calendar access for origin-bound DAV accounts."""

from dataclasses import dataclass, field
from types import MappingProxyType, SimpleNamespace
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

from . import icloud_calendar, icloud_contacts
from .dav_policy import DAVAddressError, DAVOriginPolicy, create_dav_client


class DAVCalendarError(Exception):
    """A safe-to-display calendar connection error."""


class DAVCalendarConflict(DAVCalendarError):
    """The reviewed event changed or disappeared on the server."""


@dataclass(frozen=True)
class DAVEventSnapshot:
    """A reviewed event version. Raw provider data is never included in repr."""

    url: str = field(repr=False)
    etag: str = field(repr=False)
    details: object = field(repr=False)
    _raw: bytes = field(repr=False)
    _client: object = field(repr=False, compare=False)


def _validate_url(client, url):
    policy = getattr(client, "dav_policy", None)
    if not isinstance(policy, DAVOriginPolicy):
        raise DAVCalendarError("A configured DAV connection is required.")
    try:
        policy.validate(str(url))
    except DAVAddressError:
        raise DAVCalendarError("The server returned an unsupported calendar address.") from None


def _etag(value):
    try:
        return icloud_calendar._strong_etag(SimpleNamespace(etag=value))
    except icloud_calendar.ICloudError:
        raise DAVCalendarError("A strong event version is required; reload the event.") from None


def connect(account, password):
    try:
        client = create_dav_client(account["calendar_url"], account["username"], password)
    except (DAVAddressError, KeyError, TypeError):
        raise DAVCalendarError("Check the DAV account settings and password.") from None
    try:
        principal = client.principal()
        calendars = list(principal.calendars())
        for calendar in calendars:
            client.dav_policy.validate(str(calendar.url))
        return client, calendars
    except Exception:  # noqa: BLE001 - never expose server responses or credentials
        client.close()
        raise DAVCalendarError(
            "Could not find DAV calendars. Check the server, account, password and connection."
        ) from None


def list_events(client, calendar):
    try:
        client.dav_policy.validate(str(calendar.url))
        events = icloud_calendar.list_events(calendar)
        result = []
        for event in events:
            client.dav_policy.validate(str(event.url))
            try:
                result.append(icloud_calendar.event_summary(event))
            except Exception:  # noqa: BLE001 - malformed events must not expose content
                result.append("(Event could not be displayed)")
        return result
    except Exception:  # noqa: BLE001 - provider errors may contain private data
        raise DAVCalendarError(
            "Could not read the selected calendar. Check the connection and permissions."
        ) from None


def load_event(client, event_url):
    """Fetch a single event and strong ETag for review before any mutation."""
    try:
        from .dav_ical_patch import details_for
    except ImportError:
        raise DAVCalendarError("DAV calendar support is missing. Install the iCloud dependencies.") from None

    _validate_url(client, event_url)
    try:
        status, headers, raw, final_url = icloud_contacts._request(client, event_url, "GET")
        if status in (404, 410):
            raise DAVCalendarConflict("The event no longer exists. Refresh the calendar.")
        if status != 200:
            raise DAVCalendarError("Could not load the event. Refresh the calendar and retry.")
        _validate_url(client, final_url)
        etag = _etag(headers.get("ETag", ""))
        details = details_for(raw, etag)
        return DAVEventSnapshot(final_url, etag, MappingProxyType(details), raw, client)
    except DAVCalendarError:
        raise
    except Exception:  # noqa: BLE001 - response and provider details can be private
        raise DAVCalendarError(
            "The event could not be loaded safely. It may use unsupported calendar features."
        ) from None


def _confirmed_calendar(client, calendar_url):
    if not isinstance(calendar_url, str):
        raise DAVCalendarError("Choose a discovered calendar collection.")
    _validate_url(client, calendar_url)
    parts = urlsplit(calendar_url)
    if parts.query or parts.fragment or not parts.path.endswith("/"):
        raise DAVCalendarError("Choose a discovered calendar collection.")
    try:
        calendars = list(client.principal().calendars())
        for calendar in calendars:
            _validate_url(client, calendar.url)
        if not any(str(calendar.url) == calendar_url for calendar in calendars):
            raise DAVCalendarError("The chosen calendar was not found. Refresh calendars first.")
    except DAVCalendarError:
        raise
    except Exception:  # noqa: BLE001 - provider errors may contain private data
        raise DAVCalendarError("Could not verify the calendar. Refresh calendars first.") from None


def create_event(client, calendar_url, values):
    """Create one non-recurring event using a random URL and If-None-Match: *."""
    if (not isinstance(values, dict)
            or set(values) - {"title", "start", "end", "zone", "all_day", "location",
                              "description", "meeting_url"}
            or not {"title", "start", "end", "zone"} <= set(values)
            or not isinstance(values.get("all_day", False), bool)
            or any(not isinstance(value, str) for key, value in values.items() if key != "all_day")):
        raise DAVCalendarError("Enter supported event details.")
    try:
        if any(len(value.encode("utf-8")) > 1024 * 1024
               or any((ord(char) < 32 and char not in "\n\t") or ord(char) == 127
                      for char in value)
               for key, value in values.items() if key != "all_day"):
            raise ValueError
        data = icloud_calendar.create_ical(
            values["title"], values["start"], values["end"], values["zone"], "None", 1, 1,
            all_day=values.get("all_day", False), location=values.get("location", ""),
            description=values.get("description", ""), meeting_url=values.get("meeting_url", ""),
        ).encode("utf-8")
    except Exception:  # noqa: BLE001 - validation errors must not include event content
        raise DAVCalendarError("Enter valid event details, dates, times and time zone.") from None
    _confirmed_calendar(client, calendar_url)
    target = urljoin(calendar_url, f"{uuid4()}.ics")
    _validate_url(client, target)
    if urlsplit(target).path.rsplit("/", 1)[0] + "/" != urlsplit(calendar_url).path:
        raise DAVCalendarError("Could not create an address within the chosen calendar.")
    try:
        status, _, _, _ = icloud_contacts._request(
            client, target, "PUT", data,
            {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"},
        )
        if status in (409, 412):
            raise DAVCalendarConflict("The event could not be created without replacing data.")
        if status not in (201, 204):
            raise DAVCalendarError("The event may have been created. Refresh before retrying.")
        return target
    except DAVCalendarError:
        raise
    except Exception:  # noqa: BLE001 - failure may follow a completed request
        raise DAVCalendarError("The event may have been created. Refresh before retrying.") from None


def update_event(client, snapshot, changes):
    """Update supported properties without rewriting untouched raw iCalendar lines."""
    try:
        from .dav_ical_patch import patch
    except ImportError:
        raise DAVCalendarError("DAV calendar support is missing. Install the iCloud dependencies.") from None

    if not isinstance(snapshot, DAVEventSnapshot) or snapshot._client is not client:
        raise DAVCalendarError("Load and review the event before changing it.")
    _validate_url(client, snapshot.url)
    _etag(snapshot.etag)
    try:
        data = patch(snapshot._raw, snapshot.etag, changes)
        if len(data) > icloud_contacts.MAX_RESPONSE:
            raise ValueError
    except Exception:  # noqa: BLE001 - do not expose event contents or provider errors
        raise DAVCalendarError(
            "This event or change cannot be edited safely. Review it in your calendar provider."
        ) from None
    try:
        status, _, _, _ = icloud_contacts._request(
            client, snapshot.url, "PUT", data,
            {"Content-Type": "text/calendar; charset=utf-8", "If-Match": snapshot.etag},
        )
        if status in (404, 409, 410, 412):
            raise DAVCalendarConflict("The event changed or disappeared. Refresh and reload it.")
        if status not in (200, 204):
            raise DAVCalendarError("The change may have been saved. Refresh before retrying.")
    except DAVCalendarError:
        raise
    except Exception:  # noqa: BLE001 - failure may follow a completed request
        raise DAVCalendarError("The change may have been saved. Refresh before retrying.") from None


def delete_event(client, snapshot):
    """Delete exactly the reviewed event version with If-Match."""
    if not isinstance(snapshot, DAVEventSnapshot) or snapshot._client is not client:
        raise DAVCalendarError("Load and review the event before deleting it.")
    _validate_url(client, snapshot.url)
    _etag(snapshot.etag)
    try:
        status, _, _, _ = icloud_contacts._request(
            client, snapshot.url, "DELETE", headers={"If-Match": snapshot.etag},
        )
        if status in (404, 409, 410, 412):
            raise DAVCalendarConflict("The event changed or disappeared. Refresh and reload it.")
        if status not in (200, 204):
            raise DAVCalendarError("The event may have been deleted. Refresh before retrying.")
    except DAVCalendarError:
        raise
    except Exception:  # noqa: BLE001 - failure may follow a completed request
        raise DAVCalendarError("The event may have been deleted. Refresh before retrying.") from None
