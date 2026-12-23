"""The update checker reads QUILL's signed v2 release list (quillville-release-feed/2).

``pm_feed_v2.json`` was produced by QUILL's own ``ReleaseFeed.to_bytes`` (the
publisher's code, in Community-Access/quill) for the real 2.1.0 assets, and
signed with the throwaway test key below, so these tests pin the format the
publisher actually writes. ``family_weather_feed.json`` is a real list signed
with the family's real key, captured from the site, which proves the pinned key
in update_config verifies what the publisher signs.
"""

import base64
import hashlib
import io
import json
import os
from dataclasses import replace
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from perspective_meetings import update_config, updater

FIXTURES = Path(__file__).parent / "fixtures"
PRIVATE_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
PUBLIC_KEY = PRIVATE_KEY.public_key().public_bytes(
    serialization.Encoding.Raw, serialization.PublicFormat.Raw
)
FEED = "https://community-access.github.io/quill/updates/v2/perspectivemeetings.json"
FEED_BYTES = (FIXTURES / "pm_feed_v2.json").read_bytes()
FEED_SIG = (FIXTURES / "pm_feed_v2.json.sig").read_text(encoding="utf-8")
CONTENT = b"synthetic release artifact"
DOWNLOAD = ("https://github.com/Community-Access/perspective-meetings-windows/releases/"
            "download/v2.2.0/Perspective-Meetings-2.2.0-portable.zip")


def checker(**kwargs):
    settings = {"feed_url": FEED, "pinned_key": PUBLIC_KEY, "edition": "installer",
                "channel": "stable", "current_version": "2.0.0"}
    settings.update(kwargs)
    return updater.UpdateChecker(**settings)


def portable(**kwargs):
    return checker(edition="portable", **kwargs)


def sign(data, key=PRIVATE_KEY):
    return ("untrusted comment: quillville release feed signature\nkey id: test\nsig: "
            + base64.b64encode(key.sign(data)).decode() + "\n")


def release(version="2.2.0", **changes):
    data = {
        "version": version, "tag": f"v{version}", "channels": ["stable"],
        "published_at": "2026-12-30T00:00:00Z", "notes_summary": "Synthetic notes",
        "assets": [{
            "kind": "portable", "name": f"Perspective-Meetings-{version}-portable.zip",
            "url": DOWNLOAD.replace("2.2.0", version), "size": len(CONTENT),
            "sha256": hashlib.sha256(CONTENT).hexdigest(),
        }],
        "revoked": False,
    }
    data.update(changes)
    return data


def feed(*releases, **changes):
    data = {
        "format": "quillville-release-feed/2", "app": "perspectivemeetings",
        "app_name": "Perspective Meetings", "sequence": 5,
        "generated_at": "2026-12-23T00:00:00Z", "expires_at": "2099-01-01T00:00:00Z",
        "security_floor": "", "channels": {},
        "releases": list(releases) or [release()],
    }
    data.update(changes)
    return json.dumps(data, indent=2).encode()


# -- the publisher's real format and key ------------------------------------------


def test_reads_the_list_quills_publisher_writes():
    found = checker()._validate(FEED_BYTES, FEED_SIG)
    assert (found.version, found.tag, found.edition) == ("2.1.0", "v2.1.0", "installer")
    assert found.artifact_name == "Perspective-Meetings-2.1.0-setup.exe"
    assert found.artifact_size == 60701352
    assert found.artifact_sha256.startswith("e280a6e9")
    assert found.is_newer
    assert found.page_url.endswith("/releases/tag/v2.1.0")
    assert "Contacts" in found.notes
    assert portable()._validate(FEED_BYTES, FEED_SIG).artifact_name.endswith("portable.zip")
    assert not checker(current_version="2.1.0")._validate(FEED_BYTES, FEED_SIG).is_newer


def test_pinned_family_key_verifies_a_real_signed_list():
    data = (FIXTURES / "family_weather_feed.json").read_bytes()
    sig = (FIXTURES / "family_weather_feed.json.sig").read_text(encoding="utf-8")
    real = updater.UpdateChecker(feed_url=FEED, pinned_keys=update_config.pinned_keys(),
                                 edition="installer", channel="stable")
    # The signature verifies under the shipped key; only the app name is wrong.
    with pytest.raises(updater.UpdateError, match="Unsupported"):
        real._validate(data, sig)
    with pytest.raises(updater.UpdateError, match="signature"):
        real._validate(data + b" ", sig)


def test_build_configuration_is_complete(monkeypatch):
    monkeypatch.delenv("PERSPECTIVE_MEETINGS_UPDATE_FEED_URL", raising=False)
    built = updater.build_checker()
    built.check_configuration()
    assert built._feed_url == update_config.FEED_URL
    assert update_config.pinned_keys() == (
        base64.b64decode("qg3CgfxIDONxMjjPz4d/kZK44zFBf2t/BoyzYv2ywLY="),)
    assert built._edition == "installer" and built._app_key == "perspectivemeetings"


def test_feed_override_still_needs_a_trusted_host(monkeypatch):
    monkeypatch.setenv("PERSPECTIVE_MEETINGS_UPDATE_FEED_URL",
                       "https://evil.example.test/perspectivemeetings.json")
    with pytest.raises(updater.UpdateNotConfigured, match="not trusted"):
        updater.build_checker().check_configuration()


# -- configuration ----------------------------------------------------------------


@pytest.mark.parametrize("change", [
    {"feed_url": None}, {"pinned_key": None}, {"pinned_key": b"short"},
    {"edition": "other"}, {"channel": "Stable"},
    {"feed_url": "http://community-access.github.io/x.json"},
    {"feed_url": "https://example.test/x.json"},
])
def test_unconfigured_never_contacts_network(monkeypatch, change):
    monkeypatch.setattr(updater, "build_opener", lambda *a: pytest.fail("network"))
    with pytest.raises(updater.UpdateNotConfigured):
        checker(**change).check()


# -- signature, identity, replay, expiry ------------------------------------------


def test_signature_tampering_and_wrong_key_rejected():
    data = feed()
    other = Ed25519PrivateKey.from_private_bytes(bytes(reversed(range(32))))
    for bad_data, bad_sig in ((data, sign(data, other)), (data + b"\n", sign(data)),
                              (data, ""), (data, "sig: !!!"), (data, sign(data)[:-10])):
        with pytest.raises(updater.UpdateError, match="signature"):
            checker()._validate(bad_data, bad_sig)


def test_a_second_signature_line_supports_key_rotation():
    data = feed()
    other = Ed25519PrivateKey.from_private_bytes(bytes(reversed(range(32))))
    both = sign(data, other) + sign(data).split("\n", 2)[2]
    assert portable()._validate(data, both).version == "2.2.0"


@pytest.mark.parametrize("changes", [
    {"app": "weather"}, {"format": "quillville-release-feed/1"}, {"sequence": "5"},
    {"sequence": -1}, {"expires_at": "2000-01-01T00:00:00Z"}, {"expires_at": "soon"},
    {"releases": {}},
])
def test_signed_but_unusable_lists_rejected(changes):
    data = feed(**changes)
    with pytest.raises(updater.UpdateError):
        portable()._validate(data, sign(data))


def test_replayed_older_list_is_refused(tmp_path):
    state = tmp_path / "update-feed-state.json"
    state.write_text(json.dumps({"perspectivemeetings": {"sequence": 9}}), encoding="utf-8")
    data = feed()
    with pytest.raises(updater.UpdateError, match="older"):
        portable(state_path=state)._validate(data, sign(data))


# -- choosing a release -----------------------------------------------------------


def test_newest_listed_unrevoked_release_for_this_edition_and_channel_wins():
    data = feed(
        release("2.1.0"),
        release("2.3.0", revoked=True),
        release("2.4.0", channels=["beta"]),
        release("2.2.0"),
        release("2.2.0-rc.1"),
        release("2.5.0", assets=[]),
    )
    assert portable()._validate(data, sign(data)).version == "2.2.0"
    beta = checker(edition="portable", channel="beta")
    assert beta._validate(data, sign(data)).version == "2.4.0"


def test_no_release_for_edition_is_a_plain_message():
    data = feed(release("2.2.0"))
    with pytest.raises(updater.UpdateError, match="no release for this edition"):
        checker()._validate(data, sign(data))


@pytest.mark.parametrize(("older", "newer"), [
    ("2.1.0", "2.1.1"), ("2.1.0", "2.1.0+1"), ("2.2.0-beta.1", "2.2.0-rc.1"),
    ("2.2.0-rc.2", "2.2.0"), ("2.2.0-dev.20261223", "2.2.0-alpha.1"), ("2.9.9", "2.10.0"),
])
def test_version_order(older, newer):
    assert updater.version_key(older) < updater.version_key(newer)


def test_unreadable_versions_are_never_newer():
    assert updater.version_key("2.1") is None and updater.version_key(None) is None
    data = feed()
    assert not portable(current_version="unknown")._validate(data, sign(data)).is_newer


# -- where a download may come from -------------------------------------------------


@pytest.mark.parametrize("url", [
    "https://evil.example.test/Perspective-Meetings-2.2.0-portable.zip",
    DOWNLOAD.replace("https://", "http://"),
    DOWNLOAD.replace("perspective-meetings-windows", "other"),
    DOWNLOAD.replace("github.com", "github.com:444"),
    DOWNLOAD.replace("github.com", "user@github.com"),
    DOWNLOAD.replace("github.com", "github.com.evil.test"),
    DOWNLOAD + "?x=1",
    DOWNLOAD.replace("v2.2.0", "v2.1.0"),  # the file must belong to its own tag
    "https://release-assets.githubusercontent.com/Perspective-Meetings-2.2.0-portable.zip",
])
def test_artifact_must_be_this_apps_own_github_release(url):
    entry = release()
    entry["assets"][0]["url"] = url
    data = feed(entry)
    with pytest.raises(updater.UpdateError):
        portable()._validate(data, sign(data))


@pytest.mark.parametrize("asset_change", [
    {"size": True}, {"size": 0}, {"size": updater.MAX_ARTIFACT_BYTES + 1},
    {"sha256": "A" * 64}, {"sha256": "a" * 63}, {"name": "other.zip"},
])
def test_invalid_artifact_metadata_rejected(asset_change):
    entry = release()
    entry["assets"][0].update(asset_change)
    data = feed(entry)
    with pytest.raises(updater.UpdateError):
        portable()._validate(data, sign(data))


def test_redirects_are_followed_only_to_allowlisted_hosts():
    from urllib.request import Request

    feed_handler = updater._AllowlistRedirect(updater.FEED_HOSTS)
    download_handler = updater._AllowlistRedirect(updater.DOWNLOAD_REDIRECT_HOSTS)
    for handler, url in (
        (feed_handler, "https://evil.example.test/perspectivemeetings.json"),
        (feed_handler, "http://quillforall.org/updates/v2/perspectivemeetings.json"),
        (feed_handler, "https://quillforall.org:8443/updates/v2/perspectivemeetings.json"),
        (download_handler, "https://quillforall.org/file.zip"),
        (download_handler, "https://release-assets.githubusercontent.com.evil.test/x"),
        (download_handler, "https://github.com/elsewhere"),
    ):
        assert handler.redirect_request(Request(FEED), None, 302, "", {}, url) is None
    assert feed_handler.redirect_request(
        Request(FEED), None, 301, "", {},
        "https://quillforall.org/updates/v2/perspectivemeetings.json") is not None
    assert download_handler.redirect_request(
        Request(DOWNLOAD), None, 302, "", {},
        "https://release-assets.githubusercontent.com/github-production-release-asset/1/x"
        "?sp=r&sv=2018-11-09&sig=abc") is not None
    assert updater._AllowlistRedirect.max_redirections == updater.MAX_REDIRECTS == 3


# -- the network path, with a fake opener -------------------------------------------


class Response(io.BytesIO):
    status = 200

    def __init__(self, content, headers=None):
        super().__init__(content)
        self.headers = headers or {}


def serve(monkeypatch, pages, seen=None):
    class Opener:
        def __init__(self, handlers):
            self.handlers = handlers

        def open(self, request, timeout):
            assert timeout == updater.NETWORK_TIMEOUT_SECONDS
            if seen is not None:
                seen.append((request.full_url, self.handlers))
            page = pages[request.full_url]
            if isinstance(page, Exception):
                raise page
            return page if isinstance(page, Response) else Response(page)

    monkeypatch.setattr(updater, "build_opener", lambda *handlers: Opener(handlers))


def test_check_fetches_list_and_signature_with_feed_allowlist(monkeypatch):
    data = feed()
    seen = []
    serve(monkeypatch, {FEED: data, FEED + ".sig": sign(data).encode()}, seen)
    found = portable().check()
    assert found.version == "2.2.0" and found.is_newer
    assert [url for url, _ in seen] == [FEED, FEED + ".sig"]
    for _url, handlers in seen:
        redirect = next(h for h in handlers if isinstance(h, updater._AllowlistRedirect))
        assert redirect.hosts == updater.FEED_HOSTS


def test_high_water_mark_is_remembered(monkeypatch, tmp_path):
    state = tmp_path / "update-feed-state.json"
    data = feed()
    serve(monkeypatch, {FEED: data, FEED + ".sig": sign(data).encode()})
    portable(state_path=state).check()
    assert json.loads(state.read_text())["perspectivemeetings"]["sequence"] == 5
    older = feed(sequence=4)
    serve(monkeypatch, {FEED: older, FEED + ".sig": sign(older).encode()})
    with pytest.raises(updater.UpdateError, match="older"):
        portable(state_path=state).check()


def test_unpublished_list_says_so(monkeypatch):
    serve(monkeypatch, {FEED: HTTPError(FEED, 404, "Not Found", {}, None)})
    with pytest.raises(updater.UpdateNotPublished, match="No update list"):
        portable().check()


@pytest.mark.parametrize("failure", [
    HTTPError(FEED, 500, "secret detail", {}, None), URLError("secret transport detail"),
    OSError("secret"),
])
def test_network_errors_are_safe(monkeypatch, failure):
    serve(monkeypatch, {FEED: failure})
    with pytest.raises(updater.UpdateError) as caught:
        portable().check()
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("response", [
    Response(b"x" * (updater.MAX_METADATA_BYTES + 1)),
    Response(b"", {"Content-Length": str(updater.MAX_METADATA_BYTES + 1)}),
    Response(b"", {"Content-Encoding": "gzip"}),
])
def test_response_limits(monkeypatch, response):
    serve(monkeypatch, {FEED: response})
    with pytest.raises(updater.UpdateError):
        portable().check()


# -- staging and verifying a download -----------------------------------------------


def validated():
    data = feed()
    client = portable()
    return client, client._validate(data, sign(data))


def test_stage_download_uses_the_download_allowlist_and_verifies(monkeypatch, tmp_path):
    client, found = validated()
    seen = []
    serve(monkeypatch, {DOWNLOAD: Response(CONTENT, {"Content-Length": str(len(CONTENT))})},
          seen)
    path = tmp_path / "staged"
    client.stage_artifact(found, path)
    assert path.read_bytes() == CONTENT
    client.verify_artifact(found, path)
    redirect = next(h for h in seen[0][1] if isinstance(h, updater._AllowlistRedirect))
    assert redirect.hosts == updater.DOWNLOAD_REDIRECT_HOSTS


def test_stage_existing_destination_never_overwrites(monkeypatch, tmp_path):
    client, found = validated()
    path = tmp_path / "existing"
    path.write_bytes(b"keep")
    monkeypatch.setattr(updater, "build_opener", lambda *a: pytest.fail("network"))
    with pytest.raises(updater.UpdateError):
        client.stage_artifact(found, path)
    assert path.read_bytes() == b"keep"


@pytest.mark.parametrize("kind", ["modified", "signature"])
def test_stage_revalidates_before_file_or_network(monkeypatch, tmp_path, kind):
    client, found = validated()
    if kind == "modified":
        found = replace(found, artifact_size=1)
    else:
        found = replace(found, _signature=sign(found._feed, Ed25519PrivateKey.generate()))
    monkeypatch.setattr(updater, "build_opener", lambda *a: pytest.fail("network"))
    path = tmp_path / "staging"
    with pytest.raises(updater.UpdateError):
        client.stage_artifact(found, path)
    assert not path.exists()


@pytest.mark.parametrize(("data", "headers"), [
    (CONTENT[:-1], {}), (CONTENT + b"x", {}), (b"x" * len(CONTENT), {}),
    (CONTENT, {"Content-Length": str(len(CONTENT) + 1)}),
    (CONTENT, {"Content-Encoding": "gzip"}),
])
def test_stage_rejects_bad_response_and_cleans_file(monkeypatch, tmp_path, data, headers):
    client, found = validated()
    serve(monkeypatch, {DOWNLOAD: Response(data, headers)})
    path = tmp_path / "staging"
    with pytest.raises(updater.UpdateError):
        client.stage_artifact(found, path)
    assert not path.exists()


def test_stage_network_failure_and_interrupt_clean_file(monkeypatch, tmp_path):
    client, found = validated()

    class Interrupted(Response):
        def read1(self, size):
            raise OSError("private network error")

    path = tmp_path / "staging"
    serve(monkeypatch, {DOWNLOAD: Interrupted(CONTENT)})
    with pytest.raises(updater.UpdateError) as caught:
        client.stage_artifact(found, path)
    assert "private" not in str(caught.value)
    assert not path.exists()

    class Cancelled(Response):
        def read1(self, size):
            raise KeyboardInterrupt

    serve(monkeypatch, {DOWNLOAD: Cancelled(CONTENT)})
    with pytest.raises(KeyboardInterrupt):
        client.stage_artifact(found, path)
    assert not path.exists()


def test_stage_timeout_cleans_file(monkeypatch, tmp_path):
    client, found = validated()
    path = tmp_path / "staging"
    serve(monkeypatch, {DOWNLOAD: Response(CONTENT)})
    clock = iter((0, updater.DOWNLOAD_DEADLINE_SECONDS + 1))
    monkeypatch.setattr(updater.time, "monotonic", lambda: next(clock))
    with pytest.raises(updater.UpdateError, match="timed out"):
        client.stage_artifact(found, path)
    assert not path.exists()


def test_verify_artifact_rejects_changed_files(tmp_path):
    client, found = validated()
    path = tmp_path / "artifact"
    for data in (CONTENT[:-1], CONTENT + b"x", b"x" * len(CONTENT)):
        path.write_bytes(data)
        with pytest.raises(updater.UpdateError):
            client.verify_artifact(found, path)


# -- live, opt-in: the real 2.1.0 download through GitHub's redirect ------------------


@pytest.mark.skipif(os.environ.get("PM_LIVE_UPDATE_TESTS") != "1",
                    reason="set PM_LIVE_UPDATE_TESTS=1 to contact GitHub")
def test_live_download_follows_githubs_redirect_and_verifies(tmp_path):
    client = checker()
    found = client._validate(FEED_BYTES, FEED_SIG)
    path = tmp_path / found.artifact_name
    client.stage_artifact(found, path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == found.artifact_sha256


def test_check_report_writes_the_outcome(monkeypatch, tmp_path):
    monkeypatch.delenv("PERSPECTIVE_MEETINGS_UPDATE_FEED_URL", raising=False)
    serve(monkeypatch, {update_config.FEED_URL: HTTPError(FEED, 404, "Not Found", {}, None)})
    target = tmp_path / "report.json"
    assert updater.write_check_report(target) == 1
    report = json.loads(target.read_text(encoding="utf-8"))
    assert report["status"] == "UpdateNotPublished" and report["app_version"]
