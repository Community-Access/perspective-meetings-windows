"""The update configuration this build ships with: where to look and whom to trust.

Versions 2.0.0 and the first 2.1.0 build shipped without these, so their
Check for Updates dialog said "Updates are not configured for this build" and
can never be told about a release; they have to hear about it from QuillVille,
the website or the release notes.

* :data:`FEED_URL` is QUILL's signed v2 release list for this app. QUILL
  publishes Perspective Meetings there as the app ``perspectivemeetings``.
* :data:`FEED_PUBLIC_KEYS` is the family's feed-signing public key, the same
  bytes as ``quill/core/feed-pub.key`` in Community-Access/quill (key id
  ``quill-feed-2026``). A key rotation adds the new key here for one release,
  while the publisher signs with both.

``PERSPECTIVE_MEETINGS_UPDATE_FEED_URL`` changes only *where to look*, for a
rehearsal against another list on the same trusted hosts: HTTPS, the host
allowlist, the app name and the pinned-key signature all still apply.
"""

from __future__ import annotations

import base64
import os

APP_KEY = "perspectivemeetings"
CHANNEL = "stable"
FEED_URL = "https://community-access.github.io/quill/updates/v2/perspectivemeetings.json"
FEED_PUBLIC_KEYS = (
    # quill-feed-2026 (Community-Access/quill quill/core/feed-pub.key)
    "qg3CgfxIDONxMjjPz4d/kZK44zFBf2t/BoyzYv2ywLY=",
)
_OVERRIDE = "PERSPECTIVE_MEETINGS_UPDATE_FEED_URL"


def feed_url() -> str:
    return os.environ.get(_OVERRIDE, "").strip() or FEED_URL


def pinned_keys() -> tuple[bytes, ...]:
    return tuple(base64.b64decode(key, validate=True) for key in FEED_PUBLIC_KEYS)
