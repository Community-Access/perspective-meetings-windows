"""Origin-bound URL validation for explicitly configured DAV servers.

This policy is separate from iCloud's host policy.  In particular it must not
be used to broaden the Apple client to arbitrary hosts.
"""

import logging
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit


class DAVAddressError(ValueError):
    """A DAV address is unsafe or outside the configured server."""


def _origin(value):
    if not isinstance(value, str) or not value:
        raise DAVAddressError("Enter a valid HTTPS server address.")
    if any(ord(char) <= 32 or ord(char) == 127 for char in value) or "\\" in value:
        raise DAVAddressError("The server address contains invalid characters.")
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        port = parts.port
        if (parts.scheme.lower() != "https" or not hostname or parts.username is not None
                or parts.password is not None or parts.fragment or parts.query
                or "%" in hostname or port == 0):
            raise ValueError
        hostname = hostname.encode("idna").decode("ascii").lower()
    except (ValueError, UnicodeError):
        raise DAVAddressError("Enter a valid HTTPS server address without credentials or a query.") from None
    return hostname, port or 443


@dataclass(frozen=True)
class DAVOriginPolicy:
    """Allow credentials and discovered resources only on the configured origin."""

    endpoint: str

    def __post_init__(self):
        _origin(self.endpoint)

    def validate(self, address):
        if _origin(address) != _origin(self.endpoint):
            raise DAVAddressError("The DAV server returned an address on another origin.")
        return address

    def resolve(self, base, reference):
        self.validate(base)
        if not isinstance(reference, str) or not reference:
            raise DAVAddressError("The DAV server returned an invalid address.")
        if any(ord(char) <= 32 or ord(char) == 127 for char in reference) or "\\" in reference:
            raise DAVAddressError("The DAV server returned an invalid address.")
        return self.validate(urljoin(base, reference))


FASTMAIL_CALDAV = "https://caldav.fastmail.com/"
FASTMAIL_CARDDAV = "https://carddav.fastmail.com/"


def create_dav_client(endpoint, username, password):
    """Create a CalDAV client that never sends credentials off its origin."""
    policy = DAVOriginPolicy(endpoint)
    if not isinstance(username, str) or not username.strip() or not password:
        raise DAVAddressError("Enter a username and password.")
    try:
        import caldav
        from caldav.lib import error as caldav_error
        from caldav.lib.url import URL
    except ImportError:
        raise DAVAddressError("DAV support is missing. Install the iCloud optional dependencies.") from None
    for name in ("caldav", "caldav.response", "caldav.discovery", "caldav.lib.vcal"):
        logging.getLogger(name).disabled = True
    caldav_error.debug_dump_communication = False

    class OriginClient(caldav.DAVClient):
        dav_policy = policy

        @staticmethod
        def _follows_redirects(method):
            return False

        def _sync_request(self, url, method="GET", body="", headers=None, redirects=0):
            policy.validate(str(url))
            return super()._sync_request(url, method, body, headers, redirects)

        def _redirect_target(self, method, url_obj, status_code, headers):
            if (method not in ("GET", "PROPFIND", "REPORT")
                    or status_code not in (301, 302, 307, 308) or not headers.get("Location")):
                return None
            return URL.objectify(policy.resolve(str(url_obj), headers["Location"]))

    return OriginClient(url=endpoint, username=username.strip(), password=password,
                        timeout=20, require_tls=True, rate_limit_handle=False)
