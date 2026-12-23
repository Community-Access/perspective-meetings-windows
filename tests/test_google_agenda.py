import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from perspective_meetings import google_agenda
from perspective_meetings.google_agenda import (
    GoogleAgenda,
    GoogleAgendaError,
    enroll_shared_google,
)
from perspective_meetings.google_auth import (
    READ_ONLY_SCOPES,
    SCOPES,
    GoogleAuthError,
    GoogleAuthorization,
    WindowsTokenCache,
)
from perspective_meetings.google_calendar import (
    GoogleCalendarError,
    GoogleConflict,
    GoogleUnsupportedEvent,
    GoogleWriteUncertain,
    _HttpError,
)

pytestmark = pytest.mark.skipif(os.name != "nt", reason="DPAPI-backed Google account")


class MockGoogle:
    def __init__(self):
        self.calls = []
        self.refreshes = 0
        self.current = {"id": "event1", "etag": '"version1"', "summary": "Old"}
        self.write_result = {"id": "event1", "etag": '"version2"', "summary": "New"}

    def post(self, url, data):
        if data.get("grant_type") == "refresh_token":
            self.refreshes += 1
            return {"access_token": "refreshed-token", "expires_in": 3600}
        scopes = SCOPES if self.write_access else READ_ONLY_SCOPES
        return {"access_token": "access-token", "refresh_token": "refresh-token",
                "id_token": "synthetic-id-token", "expires_in": 3600, "scope": " ".join(scopes)}

    def request(self, method, path, query, token, body=None, headers=None):
        self.calls.append((method, path, dict(query), body, headers))
        if path.endswith("/calendarList"):
            return {"items": [{"id": "reader", "summary": "Read only", "accessRole": "reader"},
                              {"id": "calendar", "summary": "My calendar", "accessRole": "writer"}]}
        if path.endswith("/events") and method == "GET":
            if query.get("pageToken"):
                return {"items": [{"id": "recurring-instance", "recurringEventId": "master",
                                   "originalStartTime": {"date": "2026-03-02"},
                                   "start": {"date": "2026-03-02"}, "end": {"date": "2026-03-03"}}]}
            return {"items": [{"id": "all-day", "start": {"date": "2026-03-01"},
                               "end": {"date": "2026-03-02"}}], "nextPageToken": "next"}
        if method == "GET":
            return self.current
        if isinstance(self.write_result, Exception):
            raise self.write_result
        return self.write_result


class SharedAuth:
    def __init__(self):
        self.subject = "verified-subject"
        self.binding = "account-and-grant-generation"
        self.valid = True
        self.original_subject = self.subject
        self.original_binding = self.binding

    def account_subject(self):
        if not self.valid:
            raise GoogleAuthError("Unavailable")
        return self.subject

    def access_token(self, *, expected_subject):
        if self.account_subject() != expected_subject:
            raise GoogleAuthError("Account changed")
        return "synthetic-token"

    def run_if_current(self, action):
        if (self.account_subject() != self.original_subject
                or self.binding != self.original_binding):
            raise GoogleAuthError("Account or grant changed")
        return action()


@pytest.fixture
def enrolled(monkeypatch, tmp_path):
    auth = SharedAuth()
    monkeypatch.setattr(google_agenda, "_shared_authorization", lambda path, write: auth)

    def make(write_access=False, selected="calendar", path=None):
        server = MockGoogle()
        server.write_access = write_access
        path = path or tmp_path / "agenda.dat"
        enrollment = enroll_shared_google(path, write_access=write_access,
                                          post=server.post, request=server.request)
        return enrollment.select(selected, confirmed=True), server, path

    make.auth = auth
    return make


def test_silent_restore_and_raw_paginated_occurrences(enrolled):
    _, server, path = enrolled()
    assert b"desktop-secret" not in path.read_bytes()
    assert b"refresh-token" not in path.read_bytes()
    server.calls.clear()
    restored = GoogleAgenda.restore(path, request=server.request, post=server.post)
    assert server.calls == []
    assert restored.account_subject == "verified-subject"
    assert restored.calendar_id == "calendar"
    assert not restored.write_access
    result = restored.list_events("2026-03-01T00:00:00Z", "2026-03-03T00:00:00Z")
    assert result[0]["start"] == {"date": "2026-03-01"}
    assert result[1]["recurringEventId"] == "master"
    assert result[1]["originalStartTime"] == {"date": "2026-03-02"}
    assert server.calls[-1][2]["pageToken"] == "next"
    assert all(call[0] == "GET" for call in server.calls)
    master = {"id": "master", "etag": '"v"', "recurrence": ["RRULE:FREQ=WEEKLY"],
              "start": {"dateTime": "2026-03-01T10:00:00-07:00", "timeZone": "America/Denver"}}
    server.current = master
    assert restored.get_event("master") == master
    with pytest.raises(GoogleAgendaError, match="read-only"):
        restored.delete_event("event1", '"v"', calendar_confirmed=True, delete_confirmed=True,
                              notifications_confirmed=True, send_updates="all")


def test_shared_binding_and_verified_subject_are_preserved(enrolled):
    _, server, path = enrolled()
    cache = WindowsTokenCache(path)
    restored = GoogleAgenda.restore(path, request=server.request, post=server.post)
    assert server.refreshes == 0
    restored.list_events("2026-03-01T00:00:00Z", "2026-03-02T00:00:00Z")
    persisted = cache.load()
    assert persisted["subject"] == "verified-subject"
    assert persisted["grant_generation"] == enrolled.auth.binding
    assert "client_secret" not in persisted and "refresh_token" not in persisted
    assert persisted["calendar_id"] == "calendar"


def test_edit_and_delete_use_etags_and_independent_confirmations(enrolled):
    agenda, server, _ = enrolled(write_access=True)
    server.calls.clear()
    with pytest.raises(ValueError):
        agenda.update_event("event1", '"version1"', {"summary": "New"},
                            calendar_confirmed=True, notifications_confirmed=False, send_updates="all")
    assert not server.calls
    agenda.update_event("event1", '"version1"', {"summary": "New"},
                        calendar_confirmed=True, notifications_confirmed=True, send_updates="all")
    assert [call[0] for call in server.calls] == ["GET", "PATCH"]
    assert server.calls[-1][-1] == {"If-Match": '"version1"'}
    assert server.calls[-1][2]["sendUpdates"] == "all"
    server.calls.clear()
    with pytest.raises(ValueError):
        agenda.delete_event("event1", '"version1"', calendar_confirmed=True, delete_confirmed=False,
                            notifications_confirmed=True, send_updates="all")
    assert not server.calls
    agenda.delete_event("event1", '"version1"', calendar_confirmed=True, delete_confirmed=True,
                        notifications_confirmed=True, send_updates="externalOnly")
    assert server.calls[-1][-1] == {"If-Match": '"version1"'}


def test_conflicts_uncertainty_and_recurrence_fail_closed(enrolled):
    agenda, server, _ = enrolled(write_access=True)
    server.calls.clear()
    with pytest.raises(GoogleConflict):
        agenda.update_event("event1", '"stale"', {"summary": "New"},
                            calendar_confirmed=True, notifications_confirmed=True, send_updates="none")
    assert [call[0] for call in server.calls] == ["GET"]
    server.current["recurrence"] = ["RRULE:FREQ=WEEKLY"]
    server.calls.clear()
    with pytest.raises(GoogleUnsupportedEvent):
        agenda.delete_event("event1", '"version1"', calendar_confirmed=True, delete_confirmed=True,
                            notifications_confirmed=True, send_updates="all")
    assert [call[0] for call in server.calls] == ["GET"]
    del server.current["recurrence"]
    server.write_result = _HttpError(503)
    server.calls.clear()
    with pytest.raises(GoogleWriteUncertain):
        agenda.update_event("event1", '"version1"', {"summary": "New"},
                            calendar_confirmed=True, notifications_confirmed=True, send_updates="all")
    assert [call[0] for call in server.calls] == ["GET", "PATCH"]
    assert agenda.pending_write()["event_id"] == "event1"
    restored = GoogleAgenda.restore(agenda._path, request=server.request, post=server.post)
    server.calls.clear()
    with pytest.raises(GoogleAgendaError, match="uncertain"):
        restored.update_event("event1", '"version1"', {"summary": "New"},
                              calendar_confirmed=True, notifications_confirmed=True, send_updates="all")
    assert server.calls == []
    with pytest.raises(GoogleAgendaError, match="pending"):
        restored.disconnect()
    with pytest.raises(ValueError):
        restored.review_pending_write("event1", reviewed=False, outcome="not_applied")
    restored.review_pending_write("event1", reviewed=True, outcome="not_applied")
    assert restored.pending_write() is None


def test_access_selection_and_bounded_ranges(enrolled):
    agenda, server, _ = enrolled()
    server.calls.clear()
    for start, end in (("bad", "2026-01-01T00:00:00Z"),
                       ("2026-01-01T00:00:00Z", "2028-01-01T00:00:00Z"),
                       ("2026-01-01T00:00:00", "2026-01-02T00:00:00")):
        with pytest.raises(ValueError):
            agenda.list_events(start, end)
    assert not server.calls
    with pytest.raises(GoogleAgendaError, match="writable"):
        enrolled(write_access=True, selected="reader")


def test_replaced_connection_invalidates_old_instance(enrolled):
    agenda, server, path = enrolled()
    replacement, _, _ = enrolled(write_access=True, path=path.with_name("replacement.dat"))
    other = WindowsTokenCache(replacement._path).load()
    WindowsTokenCache(path).save(other)
    server.calls.clear()
    with pytest.raises(GoogleAgendaError, match="changed"):
        agenda.list_events("2026-03-01T00:00:00Z", "2026-03-02T00:00:00Z")
    assert not server.calls


def test_disconnect_removes_credentials_without_network(enrolled):
    agenda, server, path = enrolled()
    server.calls.clear()
    agenda.disconnect()
    assert not path.exists()
    assert not server.calls
    with pytest.raises(GoogleAgendaError):
        GoogleAgenda.restore(path)


def test_enrollment_requires_selection_and_replacement_confirmation(monkeypatch, tmp_path):
    auth = SharedAuth()
    monkeypatch.setattr(google_agenda, "_shared_authorization", lambda path, write: auth)
    server = MockGoogle()
    server.write_access = False
    path = tmp_path / "agenda.dat"

    def make_enrollment():
        return enroll_shared_google(path, post=server.post, request=server.request)

    first = make_enrollment()
    assert not path.exists()
    with pytest.raises(ValueError):
        first.select("calendar", confirmed=False)
    first_agenda = first.select("calendar", confirmed=True)
    second = make_enrollment()
    with pytest.raises(GoogleAgendaError, match="replacing"):
        second.select("reader", confirmed=True)
    next_agenda = second.select("reader", confirmed=True, replace_existing=True)
    assert next_agenda.calendar_id == "reader"
    server.calls.clear()
    with pytest.raises(GoogleAgendaError, match="changed"):
        first_agenda.get_event("event1")
    assert not server.calls


@pytest.mark.parametrize("change", ["removed", "subject", "generation"])
def test_shared_change_invalidates_saved_connection(enrolled, change):
    _, server, path = enrolled(write_access=True)
    auth = enrolled.auth
    if change == "removed":
        auth.valid = False
    elif change == "subject":
        auth.subject = "different-subject"
    else:
        auth.binding = "new-grant-generation"
    server.calls.clear()
    with pytest.raises((GoogleAgendaError, GoogleAuthError)):
        GoogleAgenda.restore(path, request=server.request).get_event("event1")
    assert not server.calls
    assert path.exists()


def test_open_enrollment_cannot_save_after_shared_grant_changes(monkeypatch, tmp_path):
    auth = SharedAuth()
    server = MockGoogle()
    monkeypatch.setattr(google_agenda, "_shared_authorization", lambda path, write: auth)
    path = tmp_path / "agenda.dat"
    enrollment = enroll_shared_google(path, request=server.request)
    auth.binding = "regranted"
    with pytest.raises(GoogleAuthError, match="changed"):
        enrollment.select("calendar", confirmed=True)
    assert not path.exists()


def test_legacy_record_stays_available_for_pending_review_and_is_not_used(enrolled):
    _, server, path = enrolled(write_access=True)
    cache = WindowsTokenCache(path)
    data = cache.load()
    data.update(format_version=1, client_id="old-id", client_secret="old-secret",
                refresh_token="old-token",
                pending_write={"operation": "update", "event_id": "event1", "etag": '"v"'})
    cache.save(data)
    restored = GoogleAgenda.restore(path, request=server.request)
    server.calls.clear()
    with pytest.raises(GoogleAgendaError, match="legacy"):
        restored.get_event("event1")
    with pytest.raises(GoogleAgendaError, match="pending"):
        restored.disconnect()
    assert not server.calls
    assert cache.load() == data
    restored.review_pending_write("event1", reviewed=True, outcome="not_applied")
    assert restored.pending_write() is None


def test_pending_write_prevents_shared_replacement(enrolled):
    _, server, path = enrolled(write_access=True)
    data = WindowsTokenCache(path).load()
    data["pending_write"] = {"operation": "update", "event_id": "event1", "etag": '"v"'}
    WindowsTokenCache(path).save(data)
    candidate = enroll_shared_google(path, request=server.request)
    with pytest.raises(GoogleAgendaError, match="pending"):
        candidate.select("calendar", confirmed=True, replace_existing=True)
    assert WindowsTokenCache(path).load() == data


@pytest.mark.parametrize("change", ["removed", "regranted", "account"])
def test_pending_write_review_is_offline_after_shared_change(enrolled, change):
    _, server, path = enrolled(write_access=True)
    cache = WindowsTokenCache(path)
    data = cache.load()
    data["pending_write"] = {"operation": "delete", "event_id": "event1", "etag": '"v"'}
    cache.save(data)
    if change == "removed":
        enrolled.auth.valid = False
    elif change == "regranted":
        enrolled.auth.binding = "new-grant"
    else:
        enrolled.auth.subject = "another-account"
    server.calls.clear()
    restored = GoogleAgenda.restore(path)
    assert restored.pending_write()["event_id"] == "event1"
    with pytest.raises(GoogleAgendaError, match="pending"):
        restored.disconnect()
    restored.review_pending_write("event1", reviewed=True, outcome="not_applied")
    assert restored.pending_write() is None
    assert not server.calls


@pytest.fixture
def shared_account(monkeypatch, tmp_path):
    from perspective_meetings.google_shared_account import SharedGoogleAccount

    def connect(auth, *, consent, expected_subject=None, cancel_event=None):
        assert consent and expected_subject in (None, "verified-subject")
        auth.cache.save({
            "client_id": auth.client_id, "subject": "verified-subject",
            "access_token": "private-token", "refresh_token": "private-refresh",
            "expires_at": time.time() + 3600, "scopes": list(auth.scopes),
        })
        return "verified-subject"

    monkeypatch.setattr(GoogleAuthorization, "connect", connect)
    return SharedGoogleAccount(tmp_path)


@pytest.mark.parametrize("kind", ["calendar_read", "calendar_write"])
def test_real_shared_account_enrollment_and_grant_replacement(shared_account, tmp_path, kind):
    write = kind == "calendar_write"
    server = MockGoogle()
    path = tmp_path / "agenda.dat"
    shared_account.authorize("client", "secret", kind, consent=True)
    enrollment = enroll_shared_google(path, write_access=write, request=server.request)
    agenda = enrollment.select("calendar", confirmed=True)
    assert GoogleAgenda.restore(path, request=server.request).get_event("event1") == server.current
    saved = WindowsTokenCache(path).load()
    assert saved["grant_generation"] == shared_account.restore(kind).binding
    assert "private-token" not in repr(saved) and "secret" not in repr(saved)
    shared_account.authorize(None, None, kind, consent=True)
    server.calls.clear()
    with pytest.raises(GoogleAgendaError, match="changed"):
        agenda.get_event("event1")
    assert not server.calls


def test_real_shared_pending_review_after_grant_disconnect_and_regrant(shared_account, tmp_path):
    server = MockGoogle()
    path = tmp_path / "google-agenda-account.dat"
    shared_account.authorize("client", "secret", "calendar_write", consent=True)
    agenda = enroll_shared_google(path, write_access=True, request=server.request).select(
        "calendar", confirmed=True)
    server.write_result = _HttpError(503)
    with pytest.raises(GoogleWriteUncertain):
        agenda.update_event("event1", '"version1"', {"summary": "New"},
                            calendar_confirmed=True, notifications_confirmed=True, send_updates="all")
    shared_account.disconnect("calendar_write")
    shared_account.authorize(None, None, "calendar_write", consent=True)
    server.calls.clear()
    restored = GoogleAgenda.restore(path, request=server.request)
    assert restored.pending_write()["event_id"] == "event1"
    with pytest.raises(GoogleAgendaError, match="pending"):
        restored.disconnect()
    restored.review_pending_write("event1", reviewed=True, outcome="not_applied")
    assert restored.pending_write() is None
    with pytest.raises(GoogleAgendaError, match="changed"):
        restored.get_event("event1")
    assert not server.calls


def test_real_shared_missing_grant_and_cancelled_listing(shared_account, tmp_path):
    server = MockGoogle()
    path = tmp_path / "agenda.dat"
    shared_account.authorize("client", "secret", "calendar_write", consent=True)
    with pytest.raises(GoogleAuthError):
        enroll_shared_google(path, request=server.request)
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(GoogleCalendarError, match="cancelled"):
        enroll_shared_google(path, write_access=True, request=server.request,
                             cancel_event=cancelled)
    assert not server.calls and not path.exists()


def test_stale_enrollment_cannot_replace_pending_record(shared_account, tmp_path):
    server = MockGoogle()
    path = tmp_path / "google-agenda-account.dat"
    shared_account.authorize("client", "secret", "calendar_write", consent=True)
    enroll_shared_google(path, write_access=True, request=server.request).select(
        "calendar", confirmed=True)
    cache = WindowsTokenCache(path)
    saved = cache.load()
    saved["pending_write"] = {"operation": "update", "event_id": "event1", "etag": '"v"'}
    cache.save(saved)
    enrollment = enroll_shared_google(path, write_access=True, request=server.request)
    with pytest.raises(GoogleAgendaError, match="pending"):
        enrollment.select("calendar", confirmed=True, replace_existing=True)
    assert cache.load() == saved
    shared_account.disconnect("calendar_write")
    shared_account.authorize(None, None, "calendar_write", consent=True)
    with pytest.raises(GoogleAuthError):
        enrollment.select("calendar", confirmed=True, replace_existing=True)
    assert cache.load() == saved
    restored = GoogleAgenda.restore(path)
    restored.review_pending_write("event1", reviewed=True, outcome="not_applied")
    assert restored.pending_write() is None


def test_enrollment_commit_serializes_with_grant_disconnect(shared_account, tmp_path, monkeypatch):
    server = MockGoogle()
    path = tmp_path / "google-agenda-account.dat"
    shared_account.authorize("client", "secret", "calendar_read", consent=True)
    enrollment = enroll_shared_google(path, request=server.request)
    entered, release, disconnect_started, disconnected = (threading.Event() for _ in range(4))
    save = WindowsTokenCache.save

    def blocked_save(cache, data):
        if cache.path == path:
            entered.set()
            assert release.wait(5)
        return save(cache, data)

    def disconnect():
        disconnect_started.set()
        shared_account.disconnect("calendar_read")
        disconnected.set()

    monkeypatch.setattr(WindowsTokenCache, "save", blocked_save)
    with ThreadPoolExecutor(max_workers=2) as executor:
        selection = executor.submit(enrollment.select, "calendar", confirmed=True)
        try:
            assert entered.wait(5)
            removal = executor.submit(disconnect)
            assert disconnect_started.wait(5)
            assert not disconnected.wait(0.2)
        finally:
            release.set()
        agenda = selection.result(timeout=5)
        removal.result(timeout=5)
    server.calls.clear()
    with pytest.raises(GoogleAuthError):
        agenda.get_event("event1")
    assert not server.calls
