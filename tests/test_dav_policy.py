import pytest

from perspective_meetings.dav_policy import (
    DAVAddressError,
    DAVOriginPolicy,
    create_dav_client,
)


@pytest.mark.parametrize("endpoint", [
    "http://example.test/", "https://user:pass@example.test/",
    "https://example.test:0/", "https://example.test:bad/",
    "https://example.test/?secret=1", "https://example.test/#fragment",
    "https://example.test\\@evil.test/", "https://exa\nmple.test/",
    "https://%65xample.test/",
])
def test_rejects_unsafe_endpoints(endpoint):
    with pytest.raises(DAVAddressError):
        DAVOriginPolicy(endpoint)


def test_discovery_only_allows_configured_https_origin():
    policy = DAVOriginPolicy("https://example.test:8443/dav/")
    assert policy.resolve(policy.endpoint, "../books/") == "https://example.test:8443/books/"
    for location in ("https://evil.test/", "//evil.test/", "http://example.test:8443/",
                     "https://example.test/", "https://example.test:8444/",
                     "https://example.test:8443.evil.test/", "https://example.test:8443/?x=1"):
        with pytest.raises(DAVAddressError):
            policy.resolve(policy.endpoint, location)


def test_normalizes_default_port_and_hostname_case():
    policy = DAVOriginPolicy("https://EXAMPLE.test/")
    assert policy.validate("https://example.test:443/books/") == "https://example.test:443/books/"


def test_client_restricts_redirects_without_sending_requests():
    from caldav.lib.url import URL

    client = create_dav_client("https://example.test:8443/dav/", "user", "secret")
    try:
        source = URL.objectify("https://example.test:8443/dav/")
        assert not client._follows_redirects("GET")
        assert str(client._redirect_target("PROPFIND", source, 302, {"Location": "/books/"})) == (
            "https://example.test:8443/books/"
        )
        with pytest.raises(DAVAddressError):
            client._redirect_target("GET", source, 302, {"Location": "https://evil.test/"})
        assert client._redirect_target("PUT", source, 307, {"Location": "/other/"}) is None
        with pytest.raises(DAVAddressError):
            client._sync_request("https://evil.test/", "GET")
    finally:
        client.close()


def test_calendar_resources_use_client_policy():
    from types import SimpleNamespace

    from perspective_meetings import icloud_calendar

    policy = DAVOriginPolicy("https://example.test/dav/")
    client = SimpleNamespace(dav_policy=policy)
    event = SimpleNamespace(url="https://example.test/events/1.ics")
    calendar = SimpleNamespace(client=client, events=lambda: [event])
    assert icloud_calendar.list_events(calendar) == [event]
    event.url = "https://evil.test/events/1.ics"
    with pytest.raises(icloud_calendar.ICloudError):
        icloud_calendar.list_events(calendar)
