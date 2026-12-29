"""Read-only contact access for an origin-bound CardDAV account."""

from . import icloud_contacts
from .dav_policy import DAVAddressError, create_dav_client


class DAVContactsError(Exception):
    """A safe-to-display contact access error."""


class DAVContactsConflict(DAVContactsError):
    """A contact changed after it was loaded."""


def connect(account, password):
    try:
        client = create_dav_client(account["contacts_url"], account["username"], password)
    except (DAVAddressError, KeyError, TypeError):
        raise DAVContactsError("Check the DAV account settings and password.") from None
    try:
        books = icloud_contacts.discover_books(client, fresh=True)
        return client, books
    except Exception:  # noqa: BLE001 - never expose server responses or credentials
        client.close()
        raise DAVContactsError(
            "Could not find DAV address books. Check the server, account, password and connection."
        ) from None


def list_contacts(client, book):
    try:
        client.dav_policy.validate(str(book.url))
        return icloud_contacts.list_contacts(client, book)
    except Exception:  # noqa: BLE001 - provider errors may contain private data
        raise DAVContactsError(
            "Could not read the selected address book. Check the connection and permissions."
        ) from None


def load_contact(client, summary):
    try:
        client.dav_policy.validate(str(summary.url))
        return icloud_contacts.load_contact(client, summary.url)
    except Exception:  # noqa: BLE001 - do not expose server responses or contact data
        raise DAVContactsError("Could not load this contact safely. Refresh and try again.") from None


def create_contact(client, book, values):
    try:
        client.dav_policy.validate(str(book.url))
        return icloud_contacts.create_contact(client, book, *values)
    except Exception:  # noqa: BLE001 - failure may follow a completed request
        raise DAVContactsError(
            "The contact may not have been created. Refresh the list before trying again."
        ) from None


_MISSING = object()


def save_contact(client, contact, changes, value=_MISSING, **options):
    """Conditionally save field edits and staged entry changes to one DAV vCard.

    The legacy ``(field, value)`` call remains supported. New editor callers pass
    the full change map and the confirmation options required by the vCard writer.
    """
    try:
        client.dav_policy.validate(str(contact.url))
        if isinstance(changes, icloud_contacts.ContactField):
            if value is _MISSING or options:
                raise DAVContactsError("Enter valid contact changes.")
            changes = {changes.index: (value, changes.label)}
        elif value is not _MISSING:
            raise DAVContactsError("Enter valid contact changes.")
        return icloud_contacts.save_contact(client, contact, changes, **options)
    except icloud_contacts.ContactsConflict:
        raise DAVContactsConflict("The contact changed or was removed. Refresh and reload it.") from None
    except Exception:  # noqa: BLE001 - failure may follow a completed request
        raise DAVContactsError(
            "The change may not have been saved. Refresh the list before trying again."
        ) from None


def delete_contact(client, contact):
    try:
        client.dav_policy.validate(str(contact.url))
        return icloud_contacts.delete_contact(client, contact)
    except icloud_contacts.ContactsConflict:
        raise DAVContactsConflict("The contact changed or was removed. Refresh and reload it.") from None
    except Exception:  # noqa: BLE001 - failure may follow a completed request
        raise DAVContactsError(
            "The contact may not have been deleted. Refresh the list before trying again."
        ) from None
