import multiprocessing
import threading
import time

import pytest

from perspective_meetings import google_auth
from perspective_meetings import google_shared_account as shared


def _fake_connect(self, *, consent, expected_subject=None, cancel_event=None):
    subject = "verified-subject"
    if expected_subject is not None and expected_subject != subject:
        raise google_auth.GoogleAuthError("The signed-in Google account does not match.")
    self.cache.save({
        "client_id": self.client_id, "subject": subject,
        "access_token": "access-secret", "refresh_token": "refresh-secret",
        "expires_at": time.time() + 3600, "scopes": list(self.scopes),
    })
    return subject


@pytest.fixture
def fake_auth(monkeypatch):
    monkeypatch.setattr(google_auth.GoogleAuthorization, "connect", _fake_connect)
    monkeypatch.setattr(google_auth, "_dpapi", lambda value, protect: value[::-1])


def _authorize(account, kind):
    return account.authorize("client", "secret", kind, consent=True)


def test_combined_authorization_restores_each_feature_and_refreshes_once(tmp_path, fake_auth):
    account = shared.SharedGoogleAccount(tmp_path)
    with pytest.raises(ValueError):
        account.authorize_all("client", "secret", consent=False)
    account.authorize_all("client", "secret", consent=True)
    assert all(account.status()["grants"].values())
    read, write, contacts = (account.restore(kind) for kind in
                             ("calendar_read", "calendar_write", "contacts"))
    assert all(auth.access_token() == "access-secret" for auth in (read, write, contacts))
    state = account._cache.load()
    for grant in state["grants"].values():
        grant["tokens"]["expires_at"] = 0
    account._cache.save(state)
    calls = []

    def post(url, data):
        calls.append(data["refresh_token"])
        return {"access_token": "fresh", "refresh_token": "rotated", "expires_in": 3600}

    read._post = write._post = contacts._post = post
    assert read.access_token() == write.access_token() == contacts.access_token() == "fresh"
    assert calls == ["refresh-secret"]
    assert all(grant["tokens"]["refresh_token"] == "rotated"
               for grant in account._cache.load()["grants"].values())
    account.disconnect("calendar_read")
    with pytest.raises(google_auth.GoogleAuthError):
        read.access_token()
    assert write.access_token() == "fresh"
    assert not account.status()["grants"]["calendar_read"]


@pytest.mark.parametrize("kind", ["calendar_read", "calendar_write", "contacts"])
def test_combined_sign_in_is_invalidated_by_any_disconnect(tmp_path, fake_auth, monkeypatch, kind):
    account = shared.SharedGoogleAccount(tmp_path)
    entered, finish = threading.Event(), threading.Event()
    errors = []

    def delayed(self, **kwargs):
        entered.set()
        assert finish.wait(10)
        return _fake_connect(self, **kwargs)

    monkeypatch.setattr(google_auth.GoogleAuthorization, "connect", delayed)

    def run():
        try:
            account.authorize_all("client", "secret", consent=True)
        except google_auth.GoogleAuthError as exc:
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    assert entered.wait(10)
    account.disconnect(kind)
    finish.set()
    thread.join(10)
    assert not thread.is_alive()
    assert len(errors) == 1
    assert not any(account.status()["grants"].values())


def test_incomplete_combined_grant_preserves_separate_grants(tmp_path, fake_auth, monkeypatch):
    account = shared.SharedGoogleAccount(tmp_path)
    _authorize(account, "calendar_read")
    original = account._cache.load()

    def incomplete(self, **kwargs):
        result = _fake_connect(self, **kwargs)
        tokens = self.cache.load()
        tokens["scopes"] = list(google_auth.SCOPES)
        self.cache.save(tokens)
        return result

    monkeypatch.setattr(google_auth.GoogleAuthorization, "connect", incomplete)
    with pytest.raises(google_auth.GoogleAuthError, match="complete permission"):
        account.authorize_all(None, None, consent=True)
    assert account._cache.load() == original
    assert account.restore("calendar_read").access_token() == "access-secret"


def test_combined_refresh_rejects_reduced_scopes_without_changing_grants(tmp_path, fake_auth):
    account = shared.SharedGoogleAccount(tmp_path)
    account.authorize_all("client", "secret", consent=True)
    state = account._cache.load()
    for grant in state["grants"].values():
        grant["tokens"]["expires_at"] = 0
    account._cache.save(state)
    auth = account.restore("calendar_read")
    auth._post = lambda *args: {"access_token": "new", "expires_in": 3600,
                               "scope": " ".join(google_auth.SCOPES)}
    with pytest.raises(google_auth.GooglePermissionsError):
        auth.access_token()
    assert account._cache.load() == state


def _process_authorize(path, kind, barrier, results):
    google_auth._dpapi = lambda value, protect: value[::-1]
    original = google_auth.GoogleAuthorization.connect

    def connect(self, **kwargs):
        barrier.wait(timeout=10)
        return _fake_connect(self, **kwargs)

    google_auth.GoogleAuthorization.connect = connect
    try:
        _authorize(shared.SharedGoogleAccount(path), kind)
        results.put("ok")
    except (google_auth.GoogleAuthError, OSError, ValueError, RuntimeError) as exc:
        results.put(type(exc).__name__ + ": " + str(exc))
    finally:
        google_auth.GoogleAuthorization.connect = original


def test_independent_grants_restore_and_local_status(tmp_path, fake_auth):
    account = shared.SharedGoogleAccount(tmp_path)
    assert account.status() == {
        "connected": False,
        "grants": {"calendar_read": False, "calendar_write": False, "contacts": False},
    }
    with pytest.raises(google_auth.GoogleAuthError):
        account.authorize(None, None, "contacts", consent=True)
    read = _authorize(account, "calendar_read")
    contacts = account.authorize(None, None, "contacts", consent=True)
    assert read.account_subject() == "verified-subject"
    assert account.restore("contacts").access_token() == "access-secret"
    assert set(contacts.scopes) == set(google_auth.CONTACTS_SCOPES)
    assert account.status() == {
        "connected": True,
        "grants": {"calendar_read": True, "calendar_write": False, "contacts": True},
    }
    assert "secret" not in repr(account.status())
    with pytest.raises(google_auth.GoogleAuthError):
        account.restore("calendar_write")
    with pytest.raises(google_auth.GoogleAuthError):
        account.authorize("client", "wrong", "calendar_write", consent=True)
    with pytest.raises(ValueError):
        account.authorize("client", "secret", "contacts", consent=False)
    with pytest.raises(ValueError):
        account.authorize(None, "secret", "contacts", consent=True)
    with pytest.raises(ValueError):
        account.restore("unknown")


def test_stale_instances_after_disconnect_regrant_and_remove(tmp_path, fake_auth):
    account = shared.SharedGoogleAccount(tmp_path)
    old = _authorize(account, "calendar_read")
    other = _authorize(account, "contacts")
    old_binding = old.binding
    account.disconnect("calendar_read")
    for operation in (old.access_token, old.account_subject, old.disconnect):
        with pytest.raises(google_auth.GoogleAuthError):
            operation()
    assert other.access_token() == "access-secret"
    replacement = _authorize(account, "calendar_read")
    assert replacement.binding != old_binding
    latest = _authorize(account, "calendar_read")
    assert latest.binding != replacement.binding
    with pytest.raises(google_auth.GoogleAuthError):
        replacement.access_token()
    account.remove()
    _authorize(account, "contacts")
    for operation in (latest.access_token, other.account_subject):
        with pytest.raises(google_auth.GoogleAuthError):
            operation()


def test_bound_action_is_atomic_with_grant_changes(tmp_path, fake_auth):
    account = shared.SharedGoogleAccount(tmp_path)
    auth = _authorize(account, "calendar_write")
    start, attempting, finished = threading.Event(), threading.Event(), threading.Event()

    def disconnect():
        assert start.wait(10)
        attempting.set()
        account.disconnect("calendar_write")
        finished.set()

    thread = threading.Thread(target=disconnect)
    thread.start()

    def commit():
        start.set()
        assert attempting.wait(10)
        assert not finished.wait(0.1)
        return "committed"

    def rejected():
        raise shared.GoogleAgendaError("Pending write")

    with pytest.raises(shared.GoogleAgendaError, match="Pending write"):
        auth.run_if_current(rejected)
    assert auth.run_if_current(commit) == "committed"
    thread.join(10)
    assert not thread.is_alive() and finished.is_set()
    called = []
    with pytest.raises(google_auth.GoogleAuthError):
        auth.run_if_current(lambda: called.append(True))
    assert not called


def test_partial_grant_is_not_reported_or_restored(tmp_path, fake_auth):
    account = shared.SharedGoogleAccount(tmp_path)
    _authorize(account, "contacts")
    state = account._cache.load()
    del state["grants"]["contacts"]["tokens"]["refresh_token"]
    account._cache.save(state)
    assert account.status()["grants"]["contacts"] is False
    with pytest.raises(google_auth.GoogleAuthError):
        account.restore("contacts")
    state["grants"]["contacts"]["tokens"]["refresh_token"] = "refresh"
    state["grants"]["contacts"]["tokens"]["expires_at"] = None
    account._cache.save(state)
    assert account.status()["grants"]["contacts"] is False


def test_remove_checks_pending_agenda_without_modifying_it(tmp_path, fake_auth):
    account = shared.SharedGoogleAccount(tmp_path)
    _authorize(account, "calendar_write")
    agenda = google_auth.WindowsTokenCache(tmp_path / "google-agenda-account.dat")
    agenda.save({"pending_write": {"event_id": "sensitive"}, "other": "keep"})
    before = agenda.path.read_bytes()
    with pytest.raises(google_auth.GoogleAuthError, match="pending"):
        account.remove()
    assert agenda.path.read_bytes() == before
    assert account.status()["grants"]["calendar_write"]
    agenda.save({"pending_write": {}, "other": "keep"})
    with pytest.raises(google_auth.GoogleAuthError, match="pending"):
        account.remove()
    agenda.save({"other": "keep"})
    before = agenda.path.read_bytes()
    account.remove()
    assert agenda.path.read_bytes() == before
    assert not account.status()["connected"]


def test_real_windows_protection_persists_secret_encrypted(tmp_path, monkeypatch):
    monkeypatch.setattr(google_auth.GoogleAuthorization, "connect", _fake_connect)
    account = shared.SharedGoogleAccount(tmp_path)
    _authorize(account, "contacts")
    protected = account._path.read_bytes()
    assert b"secret" not in protected
    assert shared.SharedGoogleAccount(tmp_path).restore("contacts").access_token() == "access-secret"


def test_authorize_uses_real_identity_and_scope_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(google_auth, "_dpapi", lambda value, protect: value[::-1])
    monkeypatch.setattr(google_auth, "_receive_authorization",
                        lambda *args: ("code", "verifier", "redirect"))
    original_init = google_auth.GoogleAuthorization.__init__
    subject = ["first"]

    def init(self, *args, **kwargs):
        def post(url, data):
            return {
                "access_token": "access", "refresh_token": "refresh",
                "scope": " ".join(self.scopes), "expires_in": 3600, "id_token": "identity",
            }

        original_init(self, *args, post=post,
                      verify_identity=lambda *args: subject[0], **kwargs)

    monkeypatch.setattr(google_auth.GoogleAuthorization, "__init__", init)
    account = shared.SharedGoogleAccount(tmp_path)
    _authorize(account, "calendar_read")
    subject[0] = "different"
    with pytest.raises(google_auth.GoogleAuthError, match="does not match"):
        _authorize(account, "contacts")
    assert account.status()["grants"] == {
        "calendar_read": True, "calendar_write": False, "contacts": False,
    }


@pytest.mark.parametrize("operation", ["remove", "disconnect"])
def test_open_authorization_is_invalidated_by_removal(tmp_path, fake_auth, monkeypatch, operation):
    account = shared.SharedGoogleAccount(tmp_path)
    entered, finish = threading.Event(), threading.Event()
    errors = []

    def delayed(self, **kwargs):
        entered.set()
        assert finish.wait(10)
        return _fake_connect(self, **kwargs)

    monkeypatch.setattr(google_auth.GoogleAuthorization, "connect", delayed)

    def run():
        try:
            _authorize(account, "contacts")
        except google_auth.GoogleAuthError as exc:
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    assert entered.wait(10)
    if operation == "remove":
        account.remove()
    else:
        account.disconnect("contacts")
    finish.set()
    thread.join(10)
    assert not thread.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], google_auth.GoogleAuthError)
    assert not account.status()["grants"]["contacts"]


def test_concurrent_first_authorizations_must_match_subject(tmp_path, fake_auth, monkeypatch):
    account = shared.SharedGoogleAccount(tmp_path)
    barrier = threading.Barrier(2)
    results = []

    def connect(self, **kwargs):
        subject = threading.current_thread().name
        barrier.wait(timeout=10)
        _fake_connect(self, **kwargs)
        data = self.cache.load()
        data["subject"] = subject
        self.cache.save(data)
        return subject

    monkeypatch.setattr(google_auth.GoogleAuthorization, "connect", connect)

    def run(kind):
        try:
            results.append(_authorize(account, kind))
        except google_auth.GoogleAuthError as exc:
            results.append(exc)

    threads = [threading.Thread(target=run, args=(kind,), name=kind)
               for kind in ("calendar_read", "contacts")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()
    assert sum(isinstance(item, google_auth.GoogleAuthError) for item in results) == 1
    assert sum(account.status()["grants"].values()) == 1


def test_refresh_serialized_and_other_grants_preserved(tmp_path, fake_auth):
    account = shared.SharedGoogleAccount(tmp_path)
    first = _authorize(account, "calendar_read")
    second = account.restore("calendar_read")
    _authorize(account, "contacts")
    state = account._cache.load()
    state["grants"]["calendar_read"]["tokens"]["expires_at"] = 0
    account._cache.save(state)
    entered, release = threading.Event(), threading.Event()
    calls = []

    def post(url, data):
        calls.append(data["refresh_token"])
        entered.set()
        assert release.wait(10)
        return {"access_token": "fresh", "refresh_token": "rotated", "expires_in": 3600}

    first._post = second._post = post
    results = []
    threads = [threading.Thread(target=lambda obj=obj: results.append(obj.access_token()))
               for obj in (first, second)]
    threads[0].start()
    assert entered.wait(10)
    threads[1].start()
    release.set()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()
    assert sorted(results) == ["fresh", "fresh"]
    assert calls == ["refresh-secret"]
    assert account.restore("contacts").access_token() == "access-secret"
    assert account._cache.load()["grants"]["calendar_read"]["tokens"]["refresh_token"] == "rotated"


def test_concurrent_process_grants_do_not_lose_updates(tmp_path, fake_auth):
    account = shared.SharedGoogleAccount(tmp_path)
    # Initialize the empty generation before starting the two sign-ins.
    account.disconnect("contacts")
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    results = ctx.Queue()
    workers = [ctx.Process(target=_process_authorize, args=(str(tmp_path), kind, barrier, results))
               for kind in ("calendar_read", "contacts")]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(20)
        assert not worker.is_alive()
        assert worker.exitcode == 0
    assert [results.get(timeout=5) for _ in workers] == ["ok", "ok"]
    assert account.status()["grants"] == {
        "calendar_read": True, "calendar_write": False, "contacts": True,
    }
