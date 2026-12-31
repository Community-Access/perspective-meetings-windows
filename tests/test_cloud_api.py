"""Synthetic Firebase and Meetings responses. These tests never make a network request."""

from io import BytesIO
from urllib.error import HTTPError

import pytest

from perspective_meetings import cloud_api as api

CONFIG = {"firebase": {"projectId": "my-techopolis", "apiKey": "public-test-key"}}
USER = {"localId": "one", "email": "person@example.org", "idToken": "initial-token",
        "refreshToken": "refresh-secret"}
ME = {"uid": "one", "emailVerified": True}
REFRESH = {"user_id": "one", "id_token": "new-token", "refresh_token": "rotated-secret"}


class Transport:
    def __init__(self, monkeypatch, *responses):
        self.responses = iter(responses)
        self.calls = []
        monkeypatch.setattr(api, "build_opener", self.opener)

    def opener(self, handler):
        assert handler.redirect_request(None, None, None, None, None, None) is None
        return self

    def open(self, request, *, timeout):
        assert 0 < timeout <= 30
        self.calls.append(request)
        status, data = next(self.responses)
        if status >= 300:
            raise HTTPError(request.full_url, status, "private-error", {}, BytesIO(b"private"))
        stream = BytesIO(api.encode(data))
        stream.status = status
        return stream


def login():
    return api.sign_in(" person@example.org ", " private password ")


def test_login_and_one_refresh_retry_the_same_operation(monkeypatch):
    http = Transport(monkeypatch, (200, CONFIG), (200, USER), (200, ME),
                     (401, {}), (200, REFRESH), (200, {"revision": "8", "replayed": True}),
                     (204, None))
    session = login()
    assert session.commit({"baseRevision": "7"}) == "8"
    assert session.changes("8") is None
    config, auth, me, post, refresh, replay, poll = http.calls
    assert config.full_url == api.SERVICE + "/auth/config"
    assert auth.full_url == api._SIGN_IN + "?key=public-test-key"
    assert auth.data == api.encode({"email": USER["email"], "password": " private password ",
                                    "returnSecureToken": True})
    assert me.full_url == api.SERVICE + "/me"
    assert me.get_header("Authorization") == "Bearer initial-token"
    assert refresh.data == b"grant_type=refresh_token&refresh_token=refresh-secret"
    assert refresh.get_header("Authorization") is None
    assert post.data == replay.data
    assert replay.get_header("Authorization") == "Bearer new-token"
    assert poll.full_url == api.SERVICE + "/sync/changes?after=8"
    assert all("secret" not in r.full_url and "password" not in r.full_url for r in http.calls)


@pytest.mark.parametrize("account", [dict(ME, uid="other"), dict(ME, emailVerified=False),
                                     dict(ME, emailVerified="true")])
def test_account_must_match_and_be_verified(monkeypatch, account):
    http = Transport(monkeypatch, (200, CONFIG), (200, USER), (200, account))
    with pytest.raises(api.SignInRequired):
        login()
    assert len(http.calls) == 3


def test_unexpected_project_never_receives_password(monkeypatch):
    http = Transport(monkeypatch, (200, {"firebase": {"projectId": "other"}}))
    with pytest.raises(api.CloudError):
        login()
    assert len(http.calls) == 1


@pytest.mark.parametrize("refresh", [REFRESH, dict(REFRESH, user_id="two")])
def test_repeated_401_or_account_switch_stops_sync(monkeypatch, refresh):
    http = Transport(monkeypatch, (200, CONFIG), (200, USER), (200, ME),
                     (401, {}), (200, refresh), (401, {}))
    with pytest.raises(api.SignInRequired):
        login().snapshot()
    assert len(http.calls) == (6 if refresh == REFRESH else 5)


def test_reset_cursor_fetches_snapshot_but_rejected_write_requires_review(monkeypatch):
    snapshot = {"revision": "1", "meetings": [], "folders": [], "trash": []}
    http = Transport(monkeypatch, (200, CONFIG), (200, USER), (200, ME),
                     (409, {}), (200, snapshot), (409, {}), (503, {}))
    session = login()
    assert session.changes("2") == snapshot
    assert http.calls[4].full_url.endswith("/sync/snapshot")
    assert session.commit({"baseRevision": "2"}) is None
    with pytest.raises(api.CloudError) as error:
        session.commit({"baseRevision": "2"})
    assert "private" not in str(error.value)


@pytest.mark.parametrize("response", [(302, {}), (200, []), (200, {"value": "x" * 2_001_100})])
def test_invalid_or_oversize_reply_is_safe(monkeypatch, response):
    Transport(monkeypatch, response)
    with pytest.raises(api.CloudError) as error:
        login()
    assert "private" not in str(error.value)
