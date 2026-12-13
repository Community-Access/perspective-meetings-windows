import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from types import SimpleNamespace
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from perspective_meetings import combined_backup as backup
from perspective_meetings.calendar_store import CalendarStore
from perspective_meetings.library import Library


def test_detached_snapshots_worker_preview_and_guided_restore(tmp_path):
    library = Library(tmp_path / "live.sqlite3")
    calendar = CalendarStore(tmp_path / "live.sqlite3")
    try:
        library.add_meeting("Private", "https://example.test/secret")
        calendar.add_event("Overnight", "2026-12-11", "23:00", "01:00", 10, overnight=True)
        calendar.add_event("Series", "2026-12-10", "08:00", "09:00", 15,
                           recurrence_frequency="daily", occurrence_count=4)
        calendar.add_event("Outside", "2026-12-20", "08:00", "09:00")
        library_data = backup.snapshot_library(library)
        calendar_data = backup.snapshot_local_calendar(calendar, date(2026, 12, 12),
                                                        date(2026, 12, 12))
        target = tmp_path / "backup.zip"
        with ThreadPoolExecutor() as pool:
            pool.submit(backup.create_backup, target, library_snapshot=library_data,
                        calendar_snapshot=calendar_data).result()
        assert backup.inspect_backup(target)["local_range"] == ["2026-12-12", "2026-12-12"]
        extracted = tmp_path / "calendar.sqlite3"
        backup.extract_local_component(target, "calendar", extracted)
        with closing(sqlite3.connect(extracted)) as db:
            assert db.execute("SELECT title, event_date FROM events ORDER BY event_date, title").fetchall() == [
                ("Series", "2026-12-10"), ("Overnight", "2026-12-11"),
                ("Series", "2026-12-11"), ("Series", "2026-12-12"), ("Series", "2026-12-13"),
            ]
            assert db.execute("SELECT COUNT(*) FROM reminders").fetchone()[0] == 5
        out_library = tmp_path / "library.sqlite3"
        backup.extract_local_component(target, "library", out_library)
        restored = Library(":memory:")
        try:
            restored.restore_backup(out_library)
            assert restored.list_meetings()[0]["url"] == "https://example.test/secret"
        finally:
            restored.close()
        with pytest.raises(FileExistsError):
            backup.extract_local_component(target, "library", out_library)
        with pytest.raises(FileExistsError):
            backup.create_backup(target, library_snapshot=library_data)
    finally:
        calendar.close()
        library.close()


def test_invalid_snapshot_and_icloud_failure_leave_no_zip(tmp_path, monkeypatch):
    target = tmp_path / "bad.zip"
    with pytest.raises(backup.CombinedBackupError):
        backup.create_backup(target, library_snapshot=b"not a database")
    assert not target.exists()
    monkeypatch.setattr(backup.icloud_calendar, "create_client",
                        lambda *_: (_ for _ in ()).throw(RuntimeError("secret")))
    with pytest.raises(backup.CombinedBackupError) as error:
        backup.create_backup(target, icloud_credentials=("account", "secret"),
                             include_icloud_contacts=True)
    assert "secret" not in str(error.value)
    assert not target.exists()


@pytest.mark.parametrize("name", ["../escape", "/absolute", "local\\evil", "a/../b"])
def test_zip_rejects_unsafe_paths(tmp_path, name):
    path = tmp_path / "unsafe.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"format": 1, "files": {name: "x"}}))
        archive.writestr(name, "x")
    with pytest.raises(backup.CombinedBackupError):
        backup.inspect_backup(path)


def test_preview_validates_sqlite_before_any_extraction(tmp_path):
    path = tmp_path / "invalid.zip"
    payload = b"invalid"
    name = "local/calendar.sqlite3"
    with ZipFile(path, "w") as archive:
        archive.writestr(name, payload)
        archive.writestr("manifest.json", json.dumps({
            "format": 1, "files": {name: hashlib.sha256(payload).hexdigest()},
        }))
    with pytest.raises(backup.CombinedBackupError):
        backup.inspect_backup(path)
    with pytest.raises(backup.CombinedBackupError):
        backup.extract_local_component(path, "calendar", tmp_path / "out.sqlite3")
    assert not (tmp_path / "out.sqlite3").exists()


def test_cloud_preserves_full_raw_complex_resources_and_overlap(tmp_path, monkeypatch):
    pytest.importorskip("icalendar")
    recurrence = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:one\r\n"
                  b"DTSTART:20200101T090000Z\r\nDTEND:20200101T100000Z\r\n"
                  b"RRULE:FREQ=MONTHLY;BYDAY=1MO\r\nEND:VEVENT\r\n"
                  b"BEGIN:VEVENT\r\nUID:one\r\nRECURRENCE-ID:20261207T090000Z\r\n"
                  b"DTSTART:20261208T090000Z\r\nDTEND:20261208T100000Z\r\n"
                  b"END:VEVENT\r\nEND:VCALENDAR\r\n")
    overlap = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:two\r\n"
               b"DTSTART:20261212T073000Z\r\nDTEND:20261212T083000Z\r\n"
               b"END:VEVENT\r\nEND:VCALENDAR\r\n")
    outside = overlap.replace(b"20261212", b"20261101")
    raw = {"https://caldav.icloud.com/a": recurrence,
           "https://caldav.icloud.com/b": overlap, "https://caldav.icloud.com/c": outside}
    client = SimpleNamespace(close=lambda: None)
    calendar = SimpleNamespace(url="https://caldav.icloud.com/cal/", name="Test")
    monkeypatch.setattr(backup.icloud_calendar, "create_client", lambda *_: client)
    monkeypatch.setattr(backup, "_discover_calendars", lambda *_: [calendar])
    prop = ElementTree.Element(backup._CAL + "calendar-data")
    prop.text = "present"
    etag = ElementTree.Element(backup._DAV + "getetag")
    etag.text = '"one"'
    monkeypatch.setattr(backup, "_strict_rows",
                        lambda *_: [(key, {backup._CAL + "calendar-data": prop,
                                           backup._DAV + "getetag": etag}) for key in raw])
    monkeypatch.setattr(backup, "_get_resource", lambda _c, address, _p: raw[address])
    path = tmp_path / "cloud.zip"
    meta = backup.create_backup(path, icloud_credentials=("account", "password"),
                                icloud_range=(date(2026, 12, 11), date(2026, 12, 11)),
                                icloud_timezone="America/Los_Angeles")
    entries = meta["icloud_calendars"][0]["resources"]
    assert [row["resource"] for row in entries] == list(raw)[:2]
    with ZipFile(path) as archive:
        assert archive.read(entries[0]["file"]) == recurrence
        assert archive.read(entries[1]["file"]) == overlap


def test_cloud_dav_failure_and_changed_etag_fail_closed(monkeypatch):
    response = (b'<d:multistatus xmlns:d="DAV:"><d:response><d:href>/event</d:href>'
                b'<d:propstat><d:prop/><d:status>HTTP/1.1 404 Missing</d:status>'
                b'</d:propstat></d:response></d:multistatus>')
    monkeypatch.setattr(backup.icloud_contacts, "_request",
                        lambda *_args, **_kw: (207, {}, response, "https://caldav.icloud.com/"))
    with pytest.raises(backup.CombinedBackupError):
        backup._strict_rows(None, "https://caldav.icloud.com/", "REPORT", "", 1)
    tag = ElementTree.Element(backup._DAV + "getetag")
    tag.text = '"one"'
    monkeypatch.setattr(backup.icloud_contacts, "_request",
                        lambda *_args, **_kw: (200, {"ETag": '"two"'}, b"data", ""))
    with pytest.raises(backup.CombinedBackupError):
        backup._get_resource(None, "https://caldav.icloud.com/event", {backup._DAV + "getetag": tag})


def test_contacts_only_exports_all_books_raw_without_calendar_discovery(tmp_path, monkeypatch):
    root = "https://contacts.icloud.com/"
    principal = ElementTree.fromstring(
        '<d:current-user-principal xmlns:d="DAV:"><d:href>/principal</d:href>'
        '</d:current-user-principal>')
    homes = ElementTree.fromstring(
        '<c:addressbook-home-set xmlns:c="urn:ietf:params:xml:ns:carddav" xmlns:d="DAV:">'
        '<d:href>/home</d:href></c:addressbook-home-set>')
    kind = ElementTree.fromstring(
        '<d:resourcetype xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
        '<c:addressbook/></d:resourcetype>')
    card = ElementTree.Element(backup.icloud_contacts.CARD + "address-data")
    card.text = "BEGIN:VCARD\nVERSION:3.0\nFN:Test\nEND:VCARD\n"
    etag = ElementTree.Element(backup._DAV + "getetag")
    etag.text = '"one"'
    raw = b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Test\r\nX-UNKNOWN:kept\r\nEND:VCARD\r\n"

    def rows(_client, url, method, _body, _depth):
        if url == root:
            return [(root, {backup._DAV + "current-user-principal": principal})]
        if url == root + "principal":
            return [(url, {backup.icloud_contacts.CARD + "addressbook-home-set": homes})]
        if url == root + "home":
            return [(root + "book1", {backup._DAV + "resourcetype": kind}),
                    (root + "book2", {backup._DAV + "resourcetype": kind})]
        assert method == "REPORT"
        return [(url + "/card", {backup.icloud_contacts.CARD + "address-data": card,
                                 backup._DAV + "getetag": etag})]

    closed = []
    monkeypatch.setattr(backup.icloud_calendar, "create_client",
                        lambda *_: SimpleNamespace(close=lambda: closed.append(True)))
    monkeypatch.setattr(backup, "_strict_rows", rows)
    monkeypatch.setattr(backup, "_get_resource", lambda *_: raw)
    monkeypatch.setattr(backup, "_discover_calendars",
                        lambda *_: pytest.fail("Contacts must not discover calendars"))
    path = tmp_path / "contacts.zip"
    meta = backup.create_backup(path, icloud_credentials=("account", "password"),
                                include_icloud_contacts=True)
    assert closed == [True]
    with ZipFile(path) as archive:
        assert [archive.read(book["resources"][0]["file"])
                for book in meta["icloud_contacts"]] == [raw, raw]


def test_changed_calendar_listing_discards_archive(tmp_path, monkeypatch):
    pytest.importorskip("icalendar")
    client = SimpleNamespace(close=lambda: None)
    calendar = SimpleNamespace(url="https://caldav.icloud.com/cal/", name="Test")
    monkeypatch.setattr(backup.icloud_calendar, "create_client", lambda *_: client)
    monkeypatch.setattr(backup, "_discover_calendars", lambda *_: [calendar])
    prop = ElementTree.Element(backup._CAL + "calendar-data")
    prop.text = "present"
    etag = ElementTree.Element(backup._DAV + "getetag")
    etag.text = '"one"'
    responses = iter([[("https://caldav.icloud.com/event",
                        {backup._CAL + "calendar-data": prop, backup._DAV + "getetag": etag})],
                      []])
    monkeypatch.setattr(backup, "_strict_rows", lambda *_: next(responses))
    monkeypatch.setattr(backup, "_get_resource", lambda *_: (
        b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:one\r\n"
        b"DTSTART:20261212T090000Z\r\nDTEND:20261212T100000Z\r\n"
        b"END:VEVENT\r\nEND:VCALENDAR\r\n"))
    target = tmp_path / "changed.zip"
    with pytest.raises(backup.CombinedBackupError, match="changed during backup"):
        backup.create_backup(target, icloud_credentials=("account", "password"),
                             icloud_range=(date(2026, 12, 12), date(2026, 12, 12)),
                             icloud_timezone="UTC")
    assert not target.exists()
