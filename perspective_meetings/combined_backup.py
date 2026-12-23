"""Unencrypted combined backups. Cloud data is export-only, never restored to iCloud."""

import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urljoin, urlsplit
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import icloud_calendar, icloud_contacts
from .calendar_store import CalendarStore
from .library import Library

MAX_MEMBER = 100 * 1024 * 1024
MAX_TOTAL = 200 * 1024 * 1024
MAX_MEMBERS = 10000
_DAV = "{DAV:}"
_CAL = "{urn:ietf:params:xml:ns:caldav}"


class CombinedBackupError(ValueError):
    """A safe, user-visible backup failure."""


@dataclass(frozen=True)
class CalendarSnapshot:
    data: bytes
    first: date
    last: date


class _Files(dict):
    def __init__(self):
        super().__init__()
        self.size = 0

    def __setitem__(self, name, data):
        if (name in self or len(self) + 2 > MAX_MEMBERS or len(data) > MAX_MEMBER
                or self.size + len(data) > MAX_TOTAL):
            raise CombinedBackupError("The selected backup is too large.")
        self.size += len(data)
        super().__setitem__(name, data)


def _safe_icloud_url(url):
    icloud_calendar._apple_url(url)
    parts = urlsplit(str(url))
    if parts.query or parts.fragment:
        raise CombinedBackupError("iCloud returned an unsupported resource address.")


@contextmanager
def _scratch():
    # Existing snapshot/restore APIs accept paths, not in-memory streams.
    fd, filename = tempfile.mkstemp(prefix="perspective-combined-", suffix=".sqlite3")
    path = Path(filename)
    os.close(fd)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def _range(value):
    if (not isinstance(value, (tuple, list)) or len(value) != 2
            or any(type(day) is not date for day in value)
            or value[0] > value[1] or value[1] == date.max):
        raise CombinedBackupError("Choose a valid inclusive date range ending before 9999-12-31.")
    return value


def _read_file(path):
    if path.stat().st_size > MAX_MEMBER:
        raise CombinedBackupError("A backup component is too large.")
    return path.read_bytes()


def _local_snapshot(store, first, last):
    with _scratch() as path:
        with closing(sqlite3.connect(path)) as destination:
            store._db.backup(destination)
        store.validate_backup(path)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            # Keep entire series, including edited/deleted occurrences and reminders.
            previous = (first - timedelta(days=1)).isoformat() if first != date.min else ""
            db.execute(
                """CREATE TEMP TABLE selected_series AS
                   SELECT DISTINCT series_id FROM events WHERE series_id IS NOT NULL AND
                   (event_date BETWEEN ? AND ? OR (overnight = 1 AND event_date = ?))""",
                (first.isoformat(), last.isoformat(), previous),
            )
            db.execute(
                """DELETE FROM events WHERE
                   NOT (event_date BETWEEN ? AND ? OR
                        (overnight = 1 AND event_date = ?))
                   AND (series_id IS NULL OR series_id NOT IN (
                       SELECT series_id FROM selected_series
                   ))""",
                (first.isoformat(), last.isoformat(), previous),
            )
            db.execute("DELETE FROM event_series WHERE id NOT IN "
                       "(SELECT series_id FROM events WHERE series_id IS NOT NULL)")
        store.validate_backup(path)
        return _read_file(path)


def _strict_rows(client, url, method, body, depth):
    status, _, data, base = icloud_contacts._request(
        client, url, method, body.encode("utf-8"),
        {"Depth": str(depth), "Content-Type": "application/xml; charset=utf-8"},
    )
    if status != 207:
        raise CombinedBackupError("iCloud returned an incomplete or invalid DAV response.")
    _safe_icloud_url(base)
    try:
        text = data.decode("utf-8-sig")
        if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
            raise CombinedBackupError("iCloud returned unsupported DAV data.")
        root = ElementTree.fromstring(text)
    except (ElementTree.ParseError, UnicodeError):
        raise CombinedBackupError("iCloud returned invalid DAV data.") from None
    if root.tag != _DAV + "multistatus" or root.find(".//" + _DAV + "error") is not None:
        raise CombinedBackupError("iCloud returned an incomplete DAV response.")
    rows, seen = [], set()
    for response in root:
        if response.tag != _DAV + "response":
            raise CombinedBackupError("iCloud returned an incomplete DAV response.")
        href = response.findtext(_DAV + "href")
        status_text = response.findtext(_DAV + "status")
        if not href or (status_text and not re.match(r"^HTTP/\S+ 2\d\d(?:\s|$)", status_text)):
            raise CombinedBackupError("iCloud returned a failed DAV resource.")
        address = urljoin(base, href)
        _safe_icloud_url(address)
        if address in seen:
            raise CombinedBackupError("iCloud returned duplicate DAV resources.")
        seen.add(address)
        props = {}
        propstats = response.findall(_DAV + "propstat")
        if not propstats:
            raise CombinedBackupError("iCloud returned incomplete DAV properties.")
        for item in propstats:
            if not re.match(r"^HTTP/\S+ 2\d\d(?:\s|$)", item.findtext(_DAV + "status", "")):
                raise CombinedBackupError("iCloud could not provide all requested DAV properties.")
            prop = item.find(_DAV + "prop")
            if prop is None:
                raise CombinedBackupError("iCloud returned incomplete DAV properties.")
            for value in prop:
                if value.tag in props:
                    raise CombinedBackupError("iCloud returned duplicate DAV properties.")
                props[value.tag] = value
        rows.append((address, props))
        if len(rows) > MAX_MEMBERS:
            raise CombinedBackupError("Too many iCloud resources to back up.")
    return rows


def _discover_calendars(client):
    def find(url, props, depth):
        return _strict_rows(
            client, url, "PROPFIND",
            '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            f"<d:prop>{props}</d:prop></d:propfind>", depth,
        )

    principal = icloud_contacts._property_href(
        find(icloud_calendar.ENDPOINT, "<d:current-user-principal/>", 0),
        _DAV + "current-user-principal",
    )
    rows = find(principal, "<c:calendar-home-set/>", 0)
    homes = []
    for base, props in rows:
        value = props.get(_CAL + "calendar-home-set")
        if value is None:
            raise CombinedBackupError("iCloud returned an incomplete calendar home list.")
        for href in value.findall(_DAV + "href"):
            if not href.text:
                raise CombinedBackupError("iCloud returned an invalid calendar home.")
            address = urljoin(base, href.text)
            _safe_icloud_url(address)
            if address in homes:
                raise CombinedBackupError("iCloud returned duplicate calendar homes.")
            homes.append(address)
    if not homes:
        raise CombinedBackupError("iCloud did not provide a calendar home.")
    calendars, seen = [], set()
    for home in homes:
        for address, props in find(home, "<d:resourcetype/>", 1):
            kind = props.get(_DAV + "resourcetype")
            if kind is None:
                raise CombinedBackupError("iCloud returned an incomplete calendar list.")
            if kind.find(_CAL + "calendar") is not None:
                if address in seen:
                    raise CombinedBackupError("iCloud returned duplicate calendars.")
                seen.add(address)
                calendars.append(SimpleNamespace(url=address, name="(iCloud calendar)"))
            elif (kind.find(_DAV + "collection") is not None
                  and address.rstrip("/") != home.rstrip("/")):
                raise CombinedBackupError("iCloud returned an unsupported nested calendar collection.")
    return calendars


def _check_cancel(cancelled):
    if cancelled and cancelled():
        raise CombinedBackupError("Backup cancelled.")


def _icloud_events(client, calendars, first, last, zone, files, cancelled):
    from icalendar import Calendar

    from .tz_offsets import valid_offsets as _valid_offsets

    if not calendars:
        raise CombinedBackupError("No iCloud calendars were found.")
    lower = datetime.combine(first, time.min)
    upper = datetime.combine(last + timedelta(days=1), time.min)
    if len(_valid_offsets(lower, zone)) != 1 or len(_valid_offsets(upper, zone)) != 1:
        raise CombinedBackupError("The selected time zone has an ambiguous date boundary.")
    lower = lower.replace(tzinfo=zone).astimezone(timezone.utc)
    upper = upper.replace(tzinfo=zone).astimezone(timezone.utc)
    calendars_meta = []
    for index, calendar in enumerate(calendars):
        _check_cancel(cancelled)
        _safe_icloud_url(calendar.url)
        query = (
            '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            '<d:prop><d:getetag/><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR">'
            '<c:comp-filter name="VEVENT"/></c:comp-filter></c:filter></c:calendar-query>'
        )
        rows = _strict_rows(client, str(calendar.url), "REPORT", query, 1)
        versions = _versions(rows)
        entries = []
        for address, props in rows:
            _check_cancel(cancelled)
            element = props.get(_CAL + "calendar-data")
            if element is None or element.text is None:
                raise CombinedBackupError("iCloud returned an incomplete calendar resource.")
            raw = _get_resource(client, address, props)
            try:
                parsed = Calendar.from_ical(raw)
                events = parsed.walk("VEVENT")
                if parsed.name != "VCALENDAR" or not events:
                    raise ValueError
            except Exception:  # noqa: BLE001
                raise CombinedBackupError("iCloud returned an invalid calendar resource.") from None
            try:
                # Complex resources are retained whole, even outside the range. This
                # avoids losing detached exceptions, unsupported rules and overrides.
                keep = True
                if (len(events) == 1 and events[0].get("uid")
                    and not isinstance(events[0].get("uid"), list)
                    and str(events[0].get("status", "")).upper() != "CANCELLED"
                    and not parsed.get("method") and not any(
                    key in events[0] for key in ("rrule", "rdate", "exdate", "exrule",
                                                 "recurrence-id", "duration")
                )):
                    event = events[0]
                    start, end = event.decoded("dtstart"), event.decoded("dtend")
                    if type(start) is date and type(end) is date and end > start:
                        keep = start <= last and end > first
                    elif isinstance(start, datetime) and isinstance(end, datetime):
                        if start.tzinfo is None or end.tzinfo is None or end <= start:
                            raise ValueError
                        keep = start.astimezone(timezone.utc) < upper and \
                            end.astimezone(timezone.utc) > lower
            except Exception:  # noqa: BLE001
                # Never guess whether an unrecognized resource overlaps.
                keep = True
            if keep:
                name = f"icloud/calendar-{index:04d}/event-{len(entries):05d}.ics"
                files[name] = raw
                entries.append({"file": name, "resource": address})
        if _versions(_strict_rows(client, str(calendar.url), "REPORT", query, 1)) != versions:
            raise CombinedBackupError("An iCloud calendar changed during backup.")
        calendars_meta.append({"url": str(calendar.url), "name": str(calendar.name or "(Unnamed calendar)"),
                               "resources": entries})
    return calendars_meta


def _versions(rows):
    versions = {}
    for address, props in rows:
        etag = props.get(_DAV + "getetag")
        etag = etag.text if etag is not None else None
        if not etag or not re.fullmatch(r'"[\x21\x23-\x7e\x80-\xff]*"', etag):
            raise CombinedBackupError("iCloud did not provide a reliable resource version.")
        versions[address] = etag
    return versions


def _get_resource(client, address, props):
    etag = _versions([(address, props)])[address]
    status, headers, raw, _ = icloud_contacts._request(
        client, address, "GET", headers={"If-Match": etag},
    )
    if status != 200 or headers.get("ETag") != etag or not raw:
        raise CombinedBackupError("An iCloud resource changed or could not be downloaded.")
    return raw


def _icloud_contacts(client, files, cancelled):
    # Strict discovery must not silently skip failed properties or address books.
    def find(url, props, depth):
        return _strict_rows(
            client, url, "PROPFIND",
            '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
            f"<d:prop>{props}</d:prop></d:propfind>", depth,
        )

    principal = icloud_contacts._property_href(
        find(icloud_contacts.ENDPOINT, "<d:current-user-principal/>", 0),
        _DAV + "current-user-principal",
    )
    home_rows = find(principal, "<c:addressbook-home-set/>", 0)
    homes = []
    for base, props in home_rows:
        value = props.get(icloud_contacts.CARD + "addressbook-home-set")
        if value is None:
            raise CombinedBackupError("iCloud returned an incomplete address book home list.")
        for href in value.findall(_DAV + "href"):
            if not href.text:
                raise CombinedBackupError("iCloud returned an invalid address book home.")
            address = urljoin(base, href.text)
            _safe_icloud_url(address)
            if address in homes:
                raise CombinedBackupError("iCloud returned duplicate address book homes.")
            homes.append(address)
    if not homes:
        raise CombinedBackupError("iCloud did not provide an address book home.")
    books = []
    for home in homes:
        for address, props in find(home, "<d:resourcetype/>", 1):
            kind = props.get(_DAV + "resourcetype")
            if kind is None:
                raise CombinedBackupError("iCloud returned an incomplete address book list.")
            if kind.find(icloud_contacts.CARD + "addressbook") is not None:
                if address in books:
                    raise CombinedBackupError("iCloud returned duplicate address books.")
                books.append(address)
            elif (kind.find(_DAV + "collection") is not None
                  and address.rstrip("/") != home.rstrip("/")):
                raise CombinedBackupError("iCloud returned an unsupported nested address book collection.")
    if not books:
        raise CombinedBackupError("No iCloud address books were found.")
    result = []
    for index, book in enumerate(books):
        _check_cancel(cancelled)
        query = (
            '<c:addressbook-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
            '<d:prop><d:getetag/><c:address-data/></d:prop></c:addressbook-query>'
        )
        rows = _strict_rows(client, book, "REPORT", query, 1)
        versions = _versions(rows)
        entries = []
        for address, props in rows:
            _check_cancel(cancelled)
            element = props.get(icloud_contacts.CARD + "address-data")
            text = element.text if element is not None else None
            if not text or not text.strip().upper().startswith("BEGIN:VCARD") or \
                    not text.strip().upper().endswith("END:VCARD"):
                raise CombinedBackupError("iCloud returned an incomplete contact.")
            raw = _get_resource(client, address, props)
            if not raw.strip().upper().startswith(b"BEGIN:VCARD") or \
                    not raw.strip().upper().endswith(b"END:VCARD"):
                raise CombinedBackupError("iCloud returned invalid contact data.")
            name = f"icloud/contacts-{index:04d}/contact-{len(entries):05d}.vcf"
            files[name] = raw
            entries.append({"file": name, "resource": address})
        if _versions(_strict_rows(client, book, "REPORT", query, 1)) != versions:
            raise CombinedBackupError("An iCloud address book changed during backup.")
        result.append({"url": book, "resources": entries})
    return result


def snapshot_library(library):
    """Call on the library connection's owning thread; return detached SQLite bytes."""
    with _scratch() as snapshot:
        with closing(sqlite3.connect(snapshot)) as destination:
            library._db.backup(destination)
        data = _read_file(snapshot)
    _validate_local("library", data)
    return data


def snapshot_local_calendar(calendar, first, last):
    """Call on the calendar connection's owning thread; return a detached snapshot."""
    first, last = _range((first, last))
    return CalendarSnapshot(_local_snapshot(calendar, first, last), first, last)


def create_backup(destination, *, library_snapshot=None, calendar_snapshot=None,
                  icloud_credentials=None, icloud_range=None, icloud_timezone=None,
                  include_icloud_contacts=False, cancelled=None):
    """Create a ZIP from detached snapshot bytes; safe to call on a worker thread.

    Date ranges are (date, date), inclusive. Credentials are (email, password).
    Complex iCloud resources and complete local series may extend outside the range.
    """
    if calendar_snapshot is not None:
        if not isinstance(calendar_snapshot, CalendarSnapshot):
            raise CombinedBackupError("Use a detached local calendar snapshot.")
        first, last = _range((calendar_snapshot.first, calendar_snapshot.last))
    if icloud_range is not None:
        cloud_first, cloud_last = _range(icloud_range)
        try:
            zone = ZoneInfo(icloud_timezone)
        except (TypeError, ValueError, ZoneInfoNotFoundError):
            raise CombinedBackupError("Choose a valid iCloud IANA time zone.") from None
    elif icloud_timezone is not None:
        raise CombinedBackupError("An iCloud time zone requires an iCloud range.")
    if not any((library_snapshot is not None, calendar_snapshot is not None, icloud_range is not None,
                include_icloud_contacts)):
        raise CombinedBackupError("Choose at least one backup component.")
    if (icloud_range is not None or include_icloud_contacts) and (
        not isinstance(icloud_credentials, (tuple, list)) or len(icloud_credentials) != 2
        or not all(isinstance(item, str) and item for item in icloud_credentials)
    ):
        raise CombinedBackupError("iCloud credentials are required.")
    files, meta = _Files(), {"format": 1, "unencrypted": True}
    path = Path(destination)
    created = False
    try:
        _check_cancel(cancelled)
        with path.open("xb") as stream:
            created = True
            if library_snapshot is not None:
                _validate_local("library", library_snapshot)
                files["local/library.sqlite3"] = library_snapshot
            if calendar_snapshot is not None:
                _validate_local("calendar", calendar_snapshot.data)
                files["local/calendar.sqlite3"] = calendar_snapshot.data
                meta["local_range"] = [first.isoformat(), last.isoformat()]
            if icloud_range is not None or include_icloud_contacts:
                client = None
                try:
                    client = icloud_calendar.create_client(*icloud_credentials)
                    if icloud_range is not None:
                        calendars = _discover_calendars(client)
                        meta["icloud_range"] = [cloud_first.isoformat(), cloud_last.isoformat()]
                        meta["icloud_timezone"] = icloud_timezone
                        meta["icloud_calendars"] = _icloud_events(
                            client, calendars, cloud_first, cloud_last, zone, files, cancelled
                        )
                    if include_icloud_contacts:
                        meta["icloud_contacts"] = _icloud_contacts(client, files, cancelled)
                except CombinedBackupError:
                    raise
                except Exception:  # noqa: BLE001
                    raise CombinedBackupError("iCloud backup failed or was incomplete.") from None
                finally:
                    if client is not None:
                        try:
                            client.close()
                        except Exception:  # noqa: BLE001
                            raise CombinedBackupError("The iCloud session could not be closed.") from None
            if len(files) + 1 > MAX_MEMBERS or any(len(v) > MAX_MEMBER for v in files.values()) \
                    or sum(map(len, files.values())) > MAX_TOTAL:
                raise CombinedBackupError("The selected backup is too large.")
            meta["scope"] = ("Local recurring series are complete; complex iCloud resources "
                             "are retained even outside the selected range. iCloud is export-only; "
                             "collections are checked individually, not as one atomic snapshot.")
            meta["files"] = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
            manifest = json.dumps(meta, ensure_ascii=False, sort_keys=True).encode("utf-8")
            with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
                archive.writestr("manifest.json", manifest)
                for name, data in files.items():
                    _check_cancel(cancelled)
                    archive.writestr(name, data)
        _check_cancel(cancelled)
        inspect_backup(path)
        return meta
    except BaseException:
        if created:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                raise CombinedBackupError(
                    "Backup failed and an incomplete ZIP may remain at the chosen location."
                ) from None
        raise


def _load_archive(source):
    try:
        with ZipFile(source) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_MEMBERS or not infos:
                raise CombinedBackupError("Invalid backup member count.")
            names = [item.filename for item in infos]
            if len(set(names)) != len(names) or "manifest.json" not in names:
                raise CombinedBackupError("Invalid or duplicate backup members.")
            total = 0
            for item in infos:
                name = item.filename
                if (not re.fullmatch(r"[a-zA-Z0-9._/-]+", name)
                    or any(part in ("", ".", "..") for part in name.split("/"))
                    or item.flag_bits & 1 or item.is_dir()
                    or stat.S_ISLNK(item.external_attr >> 16)
                    or item.file_size > MAX_MEMBER):
                    raise CombinedBackupError("Unsafe backup member.")
                total += item.file_size
                if total > MAX_TOTAL or (item.file_size > 1024 * 1024 and
                                           item.file_size > max(1, item.compress_size) * 1000):
                    raise CombinedBackupError("Backup is too large or excessively compressed.")
            if archive.getinfo("manifest.json").file_size > 1024 * 1024:
                raise CombinedBackupError("Backup manifest is too large.")
            meta = json.loads(archive.read("manifest.json"))
            if not isinstance(meta, dict) or meta.get("format") != 1 or not isinstance(meta.get("files"), dict):
                raise CombinedBackupError("Unsupported backup manifest.")
            hashes = meta["files"]
            if set(names) != set(hashes) | {"manifest.json"} or "manifest.json" in hashes:
                raise CombinedBackupError("Backup contents do not match the manifest.")
            files = {}
            for name, expected in hashes.items():
                data = archive.read(name)
                if not isinstance(expected, str) or hashlib.sha256(data).hexdigest() != expected:
                    raise CombinedBackupError("A backup component failed its integrity check.")
                files[name] = data
            return meta, files
    except (BadZipFile, OSError, UnicodeError, json.JSONDecodeError, RuntimeError, NotImplementedError):
        raise CombinedBackupError("The backup ZIP could not be read safely.") from None


def inspect_backup(source):
    """Verify ZIP, checksums and local databases; return manifest without restoring."""
    meta, files = _load_archive(source)
    for component in ("library", "calendar"):
        name = f"local/{component}.sqlite3"
        if name in files:
            _validate_local(component, files[name])
    return meta


def _validate_local(component, data):
    if not isinstance(data, bytes) or len(data) > MAX_MEMBER:
        raise CombinedBackupError("Invalid local backup component.")
    with _scratch() as path:
        with path.open("wb") as stream:
            stream.write(data)
        try:
            if component == "library":
                target = Library(":memory:")
                try:
                    target.restore_backup(path)
                finally:
                    target.close()
            else:
                validator = CalendarStore.__new__(CalendarStore)
                validator.path = path.with_name("perspective-validation-" + uuid4().hex)
                validator.validate_backup(path)
        except Exception:  # noqa: BLE001
            raise CombinedBackupError("The local backup component is invalid.") from None


def extract_local_component(source, component, destination):
    """Validate and extract 'library' or 'calendar' to a new file for guided local restore.

    Pass that file to Library.restore_backup or CalendarStore.restore_from after
    explicit user confirmation. This function never modifies a live database.
    """
    if component not in ("library", "calendar"):
        raise CombinedBackupError("Only local library or calendar extraction is supported.")
    _, files = _load_archive(source)
    name = f"local/{component}.sqlite3"
    if name not in files:
        raise CombinedBackupError("That local component is not in this backup.")
    for item in ("library", "calendar"):
        local_name = f"local/{item}.sqlite3"
        if local_name in files:
            _validate_local(item, files[local_name])
    created = False
    try:
        with Path(destination).open("xb") as output:
            created = True
            output.write(files[name])
    except BaseException:
        if created:
            Path(destination).unlink(missing_ok=True)
        raise
