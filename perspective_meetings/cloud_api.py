"""My Techopolis email sign-in and Meetings v1. Session tokens live in memory only."""

import json
import re
from http.client import HTTPException
from threading import Event
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

SERVICE = "https://perspectivemeetings.com/api/v1"
_SIGN_IN = "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword"
_REFRESH = "https://securetoken.googleapis.com/v1/token"
MAX_BYTES = 2_000_000
_INVALID = "Meetings returned an unexpected response. Try again later."
_UNAVAILABLE = "Could not reach My Techopolis. Check your connection and try again."
_VERIFY = "Verify your email at perspectivemeetings.com, then sign in again."


class CloudError(ValueError):
    """Safe to display. Never include request data or a server error body."""


class SignInRequired(CloudError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _request(url, *, token=None, data=None, form=False):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if data is not None:
        headers["Content-Type"] = ("application/x-www-form-urlencoded" if form
                                   else "application/json")
        data = urlencode(data).encode("ascii") if form else encode(data)
    try:
        request = Request(url, data=data, headers=headers)
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            if response.status == 204:
                return 204, None
            raw = response.read(MAX_BYTES + 1025)  # allow the snapshot revision envelope
            if response.status != 200 or len(raw) > MAX_BYTES + 1024:
                raise CloudError(_INVALID)
            body = json.loads(raw.decode("utf-8"))
            if not isinstance(body, dict):
                raise CloudError(_INVALID)
            return 200, body
    except HTTPError as exc:
        exc.close()
        return exc.code, None
    except (OSError, HTTPException):
        raise CloudError(_UNAVAILABLE) from None
    except (ValueError, RecursionError):
        raise CloudError(_INVALID) from None


def _required(body, key):
    value = body.get(key) if isinstance(body, dict) else None
    if not isinstance(value, str) or not value or not value.isprintable():
        raise CloudError(_INVALID)
    return value


def revision(value):
    if (not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]{0,18}", value)
            or int(value) > 2**63 - 1):
        raise CloudError(_INVALID)
    return value


def sign_in(email, password):
    if not email.strip() or not password:
        raise CloudError("Enter your My Techopolis email and password.")
    status, config = _request(SERVICE + "/auth/config")
    firebase = config.get("firebase") if status == 200 else None
    if not isinstance(firebase, dict) or firebase.get("projectId") != "my-techopolis":
        raise CloudError("My Techopolis sign-in is unavailable. Try again later.")
    query = "?" + urlencode({"key": _required(firebase, "apiKey")})
    status, body = _request(_SIGN_IN + query, data={
        "email": email.strip(), "password": password, "returnSecureToken": True,
    })
    if status != 200:
        if status >= 500:
            raise CloudError(_UNAVAILABLE)
        raise CloudError("Could not sign in. Check your email and password or try again later.")
    session = Session(query, body)
    _, account = session._call("/me")
    if _required(account, "uid") != session.uid:
        raise SignInRequired("Could not confirm your My Techopolis account. Sign in again.")
    if account.get("emailVerified") is not True:
        raise SignInRequired(_VERIFY)
    return session


class Session:
    """Used by one network worker at a time. Only the Meetings API gets the ID token."""

    def __init__(self, query, body):
        self._closed = Event()
        self._query = query
        self.uid = _required(body, "localId")
        self.email = _required(body, "email")
        self._token = _required(body, "idToken")
        self._refresh_token = _required(body, "refreshToken")

    def close(self):
        self._closed.set()
        self._token = self._refresh_token = None

    def _check_open(self):
        if self._closed.is_set():
            raise SignInRequired("Signed out.")

    def _refresh(self):
        self._check_open()
        status, body = _request(_REFRESH + self._query, form=True, data={
            "grant_type": "refresh_token", "refresh_token": self._refresh_token,
        })
        self._check_open()
        if status >= 500 or status == 429:
            raise CloudError(_UNAVAILABLE)
        if status != 200 or _required(body, "user_id") != self.uid:
            raise SignInRequired("Your session ended. Sign in again.")
        self._token = _required(body, "id_token")
        self._refresh_token = _required(body, "refresh_token")

    def _call(self, path, data=None):
        self._check_open()
        url = SERVICE + path
        status, body = _request(url, token=self._token, data=data)
        if status == 401:
            self._refresh()
            self._check_open()
            status, body = _request(url, token=self._token, data=data)
        if status == 401:
            raise SignInRequired("Your session ended. Sign in again.")
        if status == 403:
            raise SignInRequired(_VERIFY)
        if status >= 500 or status == 429:
            raise CloudError(_UNAVAILABLE)
        if status not in (200, 204, 409, 400, 413, 422):
            raise CloudError(_INVALID)
        return status, body

    def snapshot(self):
        status, body = self._call("/sync/snapshot")
        if status != 200:
            raise CloudError(_INVALID)
        return body

    def changes(self, after):
        status, body = self._call("/sync/changes?after=" + revision(after))
        if status == 409:  # The local cursor is ahead of the server.
            return self.snapshot()
        if status not in (200, 204):
            raise CloudError(_INVALID)
        return body

    def commit(self, operation):
        """Return the receipt revision, or None for changes requiring review."""
        status, body = self._call("/sync/operations", operation)
        if status in (400, 409, 413, 422):
            return None
        if (status != 200 or type(body.get("replayed")) is not bool
                or int(revision(body.get("revision"))) != int(operation["baseRevision"]) + 1):
            raise CloudError(_INVALID)
        return body["revision"]
