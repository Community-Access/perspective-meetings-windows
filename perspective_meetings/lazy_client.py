"""Create an iCloud DAV client on first use, off the UI thread.

Importing the iCloud libraries and building a client took about a second on
the UI thread when the Contacts view opened (fix.md P1). The contacts view only
uses its client from its background worker, so the real client is created there
on first attribute access.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any


class LazyClient:
    def __init__(self, factory: Callable[[], Any], account_key: str = ""):
        # Casefolded account email, readable on the UI thread without creating
        # the client (keys the session's address-book cache, fix.md P4).
        self.account_key = account_key
        self._factory = factory
        self._client: Any = None
        self._closed = False
        self._lock = threading.Lock()

    def _real(self) -> Any:
        with self._lock:
            if self._closed:
                raise RuntimeError("The iCloud connection was closed.")
            if self._client is None:
                self._client = self._factory()
            return self._client

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._real(), name)

    @property
    def created(self) -> bool:
        return self._client is not None

    def close(self) -> None:
        with self._lock:
            client, self._client, self._closed = self._client, None, True
        if client is not None:
            client.close()


def lazy_icloud_client(email: str, password: str) -> LazyClient:
    """Validate cheap inputs now; import and connect later on the worker thread."""
    if not str(email).strip() or not password:
        raise ValueError("Enter your Apple Account email and app-specific password.")

    def create():
        from . import icloud_calendar, icloud_contacts

        try:
            return icloud_calendar.create_client(email, password)
        except icloud_calendar.ICloudError as exc:
            raise icloud_contacts.ContactsError(str(exc)) from None

    return LazyClient(create, str(email).strip().casefold())


def warm_icloud_libraries() -> None:
    """Import the iCloud libraries on a background thread, ahead of first use.

    Importing them took 1.3-1.7 seconds on a cold start, which was the first
    part of every wait for the Contacts view. Nothing touches the network.
    """
    def work():
        try:
            import vobject  # noqa: F401
            import caldav  # noqa: F401
            import requests  # noqa: F401
            from caldav import davclient  # noqa: F401
        except Exception:  # noqa: BLE001 - only a speed-up; real use reports errors
            pass

    threading.Thread(target=work, name="warm-icloud-libraries", daemon=True).start()
