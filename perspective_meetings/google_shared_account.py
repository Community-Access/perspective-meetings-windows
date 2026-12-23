"""A single protected Google identity with independently managed grants."""

import contextlib
import copy
import math
import secrets
from pathlib import Path

from .google_agenda import GoogleAgendaError, _lock_file
from .google_auth import (
    COMBINED_SCOPES,
    CONTACTS_SCOPES,
    READ_ONLY_SCOPES,
    SCOPES,
    GoogleAuthError,
    GoogleAuthorization,
    WindowsTokenCache,
)

_SCOPES = {
    "calendar_read": READ_ONLY_SCOPES,
    "calendar_write": SCOPES,
    "contacts": CONTACTS_SCOPES,
}


def _kind(kind):
    if not isinstance(kind, str) or kind not in _SCOPES:
        raise ValueError("Choose a valid Google permission.")


def _id():
    return secrets.token_hex(24)


def _new_state():
    return {
        "version": 1, "generation": _id(), "account": None,
        "epochs": {kind: _id() for kind in _SCOPES}, "grants": {},
    }


def _valid_text(value):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 16384


def _valid_grant(state, kind):
    grant = state["grants"].get(kind)
    account = state["account"]
    if not isinstance(grant, dict) or not isinstance(account, dict):
        return False
    tokens = grant.get("tokens")
    if not isinstance(tokens, dict):
        return False
    scopes = tokens.get("scopes")
    group = grant.get("group")
    required = COMBINED_SCOPES if group is not None else _SCOPES[kind]
    return (
        _valid_text(grant.get("binding"))
        and (group is None or _valid_text(group))
        and tokens.get("client_id") == account["client_id"]
        and tokens.get("subject") == account["subject"]
        and _valid_text(tokens.get("refresh_token"))
        and isinstance(scopes, (tuple, list))
        and all(isinstance(scope, str) for scope in scopes)
        and set(required).issubset(scopes)
        and (tokens.get("access_token") is None or _valid_text(tokens["access_token"]))
        and (tokens.get("access_token") is None or (
            isinstance(tokens.get("expires_at"), (int, float))
            and not isinstance(tokens["expires_at"], bool)
            and math.isfinite(tokens["expires_at"])
        ))
    )


class _MemoryCache:
    def __init__(self):
        self.value = None

    def load(self):
        return copy.deepcopy(self.value)

    def save(self, data):
        self.value = copy.deepcopy(data)


class _BoundCache:
    """Grant cache used only while the shared-account lock is held."""

    def __init__(self, owner, kind, generation, binding, subject):
        self.owner = owner
        self.kind = kind
        self.generation = generation
        self.binding = binding
        self.subject = subject

    def _state(self):
        state = self.owner._load()
        if (state["generation"] != self.generation or not _valid_grant(state, self.kind)
                or state["account"]["subject"] != self.subject
                or state["grants"][self.kind]["binding"] != self.binding):
            raise GoogleAuthError("The Google account or permission changed. Connect again.")
        return state

    def load(self):
        return copy.deepcopy(self._state()["grants"][self.kind]["tokens"])

    def save(self, data):
        state = self._state()
        state["grants"][self.kind]["tokens"] = copy.deepcopy(data)
        group = state["grants"][self.kind].get("group")
        if group is not None:
            for kind, grant in state["grants"].items():
                if kind != self.kind and isinstance(grant, dict) and grant.get("group") == group:
                    grant["tokens"] = copy.deepcopy(data)
        if not _valid_grant(state, self.kind):
            raise GoogleAuthError("The Google permission could not be saved.")
        self.owner._cache.save(state)


class _SharedAuthorization(GoogleAuthorization):
    def __init__(self, owner, kind, state):
        account = state["account"]
        grant = state["grants"][kind]
        self._owner = owner
        self._kind = kind
        self._subject = account["subject"]
        self.binding = state["generation"] + ":" + grant["binding"]
        cache = _BoundCache(owner, kind, state["generation"], grant["binding"], self._subject)
        super().__init__(account["client_id"], account["client_secret"], cache,
                         read_only=kind == "calendar_read" and "group" not in grant,
                         contacts=kind == "contacts" and "group" not in grant,
                         combined="group" in grant)

    def connect(self, **kwargs):
        raise GoogleAuthError("Use the shared account to authorize Google permissions.")

    def account_subject(self):
        with self._owner._locked():
            return super().account_subject()

    def run_if_current(self, action):
        """Run a local action while this account and grant remain unchanged.

        Callers holding an agenda lock must acquire it before this method.
        The action must not reenter shared-account methods or perform network I/O.
        """
        if not callable(action):
            raise ValueError("A local action is required.")  # noqa: TRY004
        with self._owner._locked():
            self.cache._state()
            return action()

    def access_token(self, *, expected_subject=None):
        with self._owner._locked():
            return super().access_token(expected_subject=expected_subject)

    def disconnect(self, *, revoke=False):
        if revoke:
            raise ValueError("Shared permissions can only be disconnected locally.")
        with self._owner._locked():
            state = self.cache._state()
            self._owner._disconnect(state, self._kind)


class SharedGoogleAccount:
    """Manage a DPAPI-protected account; only authorization and refresh use network."""

    def __init__(self, data_dir):
        self._path = Path(data_dir) / "google-shared-account.dat"
        self._agenda_path = Path(data_dir) / "google-agenda-account.dat"
        self._cache = WindowsTokenCache(self._path)

    @contextlib.contextmanager
    def _locked(self, path=None):
        with contextlib.ExitStack() as stack:
            try:
                stack.enter_context(_lock_file(path or self._path))
            except GoogleAgendaError as exc:
                raise GoogleAuthError(str(exc)) from exc
            except OSError:
                raise GoogleAuthError("The shared Google account could not be accessed.") from None
            try:
                yield
            except OSError:
                raise GoogleAuthError("The shared Google account could not be accessed.") from None

    def _load(self):
        state = self._cache.load()
        if state is None:
            return _new_state()
        if (not isinstance(state, dict) or state.get("version") != 1
                or "account" not in state
                or not _valid_text(state.get("generation"))
                or not isinstance(state.get("epochs"), dict)
                or any(not _valid_text(state["epochs"].get(k)) for k in _SCOPES)
                or not isinstance(state.get("grants"), dict)):
            raise GoogleAuthError("The shared Google account could not be opened.")
        account = state.get("account")
        if account is not None and (
            not isinstance(account, dict)
            or any(not _valid_text(account.get(k)) for k in ("client_id", "client_secret", "subject"))
            or not account["subject"].isascii()
        ):
            raise GoogleAuthError("The shared Google account could not be opened.")
        if account is None and state["grants"]:
            raise GoogleAuthError("The shared Google account could not be opened.")
        return state

    def authorize(self, client_id, client_secret, kind, *, consent, cancel_event=None):
        _kind(kind)
        return self._authorize(client_id, client_secret, (kind,), consent=consent,
                               cancel_event=cancel_event)

    def authorize_all(self, client_id, client_secret, *, consent, cancel_event=None):
        """Authorize all shared features after explicit consent to their combined scopes."""
        return self._authorize(client_id, client_secret, tuple(_SCOPES), consent=consent,
                               cancel_event=cancel_event)

    def _authorize(self, client_id, client_secret, kinds, *, consent, cancel_event):
        if consent is not True:
            raise ValueError("Explicit permission for Google access is required.")
        if (client_id is None) != (client_secret is None):
            raise ValueError("Provide both Google client credentials, or neither.")
        memory = _MemoryCache()
        with self._locked():
            state = self._load()
            account = state["account"]
            if client_id is None:
                if account is None:
                    raise GoogleAuthError("Connect a Google account with desktop client credentials first.")
                client_id, client_secret = account["client_id"], account["client_secret"]
            combined = len(kinds) > 1
            kind = kinds[0]
            auth = GoogleAuthorization(client_id, client_secret, memory,
                                       read_only=not combined and kind == "calendar_read",
                                       contacts=not combined and kind == "contacts",
                                       combined=combined)
            if account and (account["client_id"] != auth.client_id
                            or account["client_secret"] != auth.client_secret):
                raise GoogleAuthError("Use the same Google desktop OAuth registration.")
            generation = state["generation"]
            epochs = {key: state["epochs"][key] for key in kinds}
            expected = account["subject"] if account else None
            # Persist the generation even when no account exists, so removal can
            # invalidate an authorization currently open in the browser.
            self._cache.save(state)
        subject = auth.connect(consent=True, expected_subject=expected, cancel_event=cancel_event)
        tokens = memory.load()
        with self._locked():
            current = self._load()
            account = current["account"]
            if (current["generation"] != generation
                    or any(current["epochs"][key] != epochs[key] for key in kinds)
                    or (account and (account["client_id"] != auth.client_id
                                     or account["client_secret"] != auth.client_secret
                                     or account["subject"] != subject))):
                raise GoogleAuthError("The Google account or permission changed. Sign in again.")
            if cancel_event and cancel_event.is_set():
                raise GoogleAuthError("Google sign-in was cancelled.")
            current["account"] = {"client_id": auth.client_id, "client_secret": auth.client_secret,
                                  "subject": subject}
            group = _id() if combined else None
            for key in kinds:
                current["epochs"][key] = _id()
                grant = {"binding": _id(), "tokens": copy.deepcopy(tokens)}
                if group is not None:
                    grant["group"] = group
                current["grants"][key] = grant
            if not all(_valid_grant(current, key) for key in kinds):
                raise GoogleAuthError("Google did not provide a complete permission.")
            self._cache.save(current)
            return _SharedAuthorization(self, kind, current)

    def restore(self, kind):
        _kind(kind)
        with self._locked():
            state = self._load()
            if not _valid_grant(state, kind):
                raise GoogleAuthError("This Google permission is unavailable. Connect it again.")
            return _SharedAuthorization(self, kind, state)

    def status(self):
        with self._locked():
            state = self._load()
            account = state["account"]
            return {
                "connected": account is not None,
                "grants": {kind: _valid_grant(state, kind) for kind in _SCOPES},
            }

    def _disconnect(self, state, kind):
        state["epochs"][kind] = _id()
        state["grants"].pop(kind, None)
        self._cache.save(state)

    def disconnect(self, kind):
        _kind(kind)
        with self._locked():
            self._disconnect(self._load(), kind)

    def remove(self):
        with self._locked(self._agenda_path), self._locked():
            agenda = WindowsTokenCache(self._agenda_path).load()
            if agenda is not None and "pending_write" in agenda:
                raise GoogleAuthError("Review the pending Google write before removing this account.")
            self._cache.save(_new_state())
