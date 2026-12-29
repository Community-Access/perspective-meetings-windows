"""Windows-protected multi-account settings for non-iCloud DAV servers."""

from copy import deepcopy
from functools import wraps
from pathlib import Path
from threading import Lock, RLock
from uuid import UUID, uuid4

from .dav_policy import (
    FASTMAIL_CALDAV,
    FASTMAIL_CARDDAV,
    DAVAddressError,
    DAVOriginPolicy,
)
from .google_auth import GoogleAuthError, WindowsTokenCache


class DAVAccountError(ValueError):
    """A credential-storage error safe to display."""


_LOCKS = {}
_LOCKS_GUARD = Lock()


def _locked(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapped


class DAVAccountStore:
    """One DPAPI-protected, atomically replaced file for all DAV accounts."""

    def __init__(self, data_dir):
        path = (Path(data_dir) / "dav-account.dpapi").resolve()
        self.cache = WindowsTokenCache(path)
        with _LOCKS_GUARD:
            self._lock = _LOCKS.setdefault(str(path).casefold(), RLock())

    @staticmethod
    def validate(data):
        if (not isinstance(data, dict)
                or set(data) != {"provider", "username", "password", "calendar_url", "contacts_url"}
                or data["provider"] not in ("fastmail", "custom")
                or not isinstance(data["username"], str) or not data["username"].strip()
                or not isinstance(data["password"], str)):
            raise DAVAccountError("The DAV account settings are invalid.")
        if (data["provider"] == "fastmail"
                and (data["calendar_url"] != FASTMAIL_CALDAV
                     or data["contacts_url"] != FASTMAIL_CARDDAV)):
            raise DAVAccountError("The Fastmail server addresses are invalid.")
        try:
            DAVOriginPolicy(data["calendar_url"])
            DAVOriginPolicy(data["contacts_url"])
        except DAVAddressError:
            raise DAVAccountError("Enter valid HTTPS calendar and contacts server addresses.") from None
        return data

    @classmethod
    def _validate_state(cls, state):
        if (not isinstance(state, dict)
                or set(state) != {"version", "accounts", "default_calendar", "default_contacts"}
                or type(state["version"]) is not int or state["version"] != 2
                or not isinstance(state["accounts"], list)):
            raise DAVAccountError("The saved DAV account list is invalid. It was not changed.")
        ids = set()
        for account in state["accounts"]:
            if (not isinstance(account, dict)
                    or set(account) != {"id", "display_name", "provider", "username", "password",
                                        "calendar_url", "contacts_url"}):
                raise DAVAccountError("A saved DAV account is invalid. It was not changed.")
            try:
                account_id = account["id"]
                if not isinstance(account_id, str) or str(UUID(account_id)) != account_id:
                    raise ValueError
            except (ValueError, AttributeError):
                raise DAVAccountError("A saved DAV account ID is invalid.") from None
            name = account["display_name"]
            if (account_id in ids or not isinstance(name, str) or not name.strip()
                    or len(name) > 128 or any(ord(char) < 32 or ord(char) == 127 for char in name)):
                raise DAVAccountError("A saved DAV account name or ID is invalid.")
            ids.add(account_id)
            cls.validate({key: account[key] for key in
                          ("provider", "username", "password", "calendar_url", "contacts_url")})
        for kind in ("calendar", "contacts"):
            default = state["default_" + kind]
            if default is None:
                continue
            if (not isinstance(default, dict) or set(default) != {"account_id", "url"}
                    or not isinstance(default["account_id"], str)):
                raise DAVAccountError("A saved DAV default destination is invalid.")
            owner = next((account for account in state["accounts"]
                          if account["id"] == default["account_id"]), None)
            if owner is None:
                raise DAVAccountError("A saved DAV default account is unavailable.")
            try:
                DAVOriginPolicy(owner[kind + "_url"]).validate(default["url"])
            except DAVAddressError:
                raise DAVAccountError("A DAV default must use its account's server origin. "
                                      "Clear an existing default before changing its server.") from None
        return state

    def _write(self, state):
        self._validate_state(state)
        try:
            self.cache.save(state)
        except (GoogleAuthError, OSError):
            raise DAVAccountError(
                "Could not securely save DAV accounts. Reload settings to check the result."
            ) from None

    def _load_state(self):
        try:
            data = self.cache.load()
        except (GoogleAuthError, OSError):
            raise DAVAccountError("Could not open the Windows-protected DAV accounts.") from None
        if data is None:
            return {"version": 2, "accounts": [], "default_calendar": None,
                    "default_contacts": None}
        if isinstance(data, dict) and "version" not in data:
            self.validate(data)
            account = {"id": str(uuid4()), "display_name": "Imported DAV account", **data}
            state = {"version": 2, "accounts": [account], "default_calendar": None,
                     "default_contacts": None}
            self._write(state)
            return state
        return self._validate_state(data)

    @_locked
    def list_accounts(self):
        result = []
        for account in self._load_state()["accounts"]:
            public = {key: value for key, value in account.items() if key != "password"}
            public["has_password"] = bool(account["password"])
            result.append(public)
        return result

    @_locked
    def get_account(self, account_id):
        state = self._load_state()
        match = next((account for account in state["accounts"] if account["id"] == account_id), None)
        if match is None:
            raise DAVAccountError("The selected DAV account is unavailable.")
        return deepcopy(match)

    @_locked
    def get_default(self, kind):
        if kind not in ("calendar", "contacts"):
            raise DAVAccountError("Choose a calendar or contacts destination.")
        return deepcopy(self._load_state()["default_" + kind])

    @_locked
    def save_account(self, account, *, expected=None):
        if not isinstance(account, dict):
            raise DAVAccountError("The DAV account settings are invalid.")
        value = deepcopy(account)
        is_new = not value.get("id")
        if is_new:
            value["id"] = str(uuid4())
        state = self._load_state()
        index = next((i for i, existing in enumerate(state["accounts"])
                      if existing["id"] == value["id"]), None)
        if index is None:
            if not is_new:
                raise DAVAccountError("The selected DAV account is unavailable.")
            state["accounts"].append(value)
        else:
            if expected is None or state["accounts"][index] != expected:
                raise DAVAccountError("The DAV account changed. Reload it before saving.")
            state["accounts"][index] = value
        self._write(state)
        return value["id"]

    @_locked
    def remove_account(self, account_id):
        state = self._load_state()
        accounts = [account for account in state["accounts"] if account["id"] != account_id]
        if len(accounts) == len(state["accounts"]):
            raise DAVAccountError("The selected DAV account is unavailable.")
        state["accounts"] = accounts
        for kind in ("calendar", "contacts"):
            key = "default_" + kind
            if state[key] and state[key]["account_id"] == account_id:
                state[key] = None
        self._write(state)

    @_locked
    def set_default(self, kind, account_id=None, url=""):
        if kind not in ("calendar", "contacts"):
            raise DAVAccountError("Choose a calendar or contacts destination.")
        if account_id is None and url:
            raise DAVAccountError("Choose an account for the default destination.")
        state = self._load_state()
        state["default_" + kind] = (None if account_id is None else
                                     {"account_id": account_id, "url": url})
        self._write(state)
