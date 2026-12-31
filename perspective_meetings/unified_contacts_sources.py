"""Adapters for the existing contact providers.

The DAV account store is deliberately accessed only through its public
multi-account API, so account management remains independent of this view.
"""

from threading import Event

from .unified_contacts import Collection, PasswordRequired, Source


class ICloudSource:
    def __init__(self, account):
        self.account = account
        self.client = None

    def collections(self):
        from . import icloud_contacts
        from .lazy_client import lazy_icloud_client

        if not self.account["password"]:
            raise PasswordRequired()
        if self.client is None:
            self.client = lazy_icloud_client(self.account["email"], self.account["password"])
        return [Collection(str(book.url), book.name, book)
                for book in icloud_contacts.discover_books(self.client, fresh=True)]

    def contacts(self, collection):
        from .icloud_contacts import list_contacts
        return list_contacts(self.client, collection.native)

    def name(self, contact):
        return contact.name or "(Unnamed contact)"

    def load(self, contact):
        from .icloud_contacts import load_contact
        return load_contact(self.client, contact.url)

    def save_field(self, contact, field, value):
        from .icloud_contacts import save_contact
        return save_contact(self.client, contact, {field.index: (value, field.label)})

    def create(self, collection, values):
        from .icloud_contacts import create_contact
        return create_contact(self.client, collection.native, *values)

    def close(self):
        if self.client is not None:
            self.client.close()
            self.client = None

    def credential_identity(self):
        return (self.account["email"].strip().casefold(),)

    def use_session_password(self, password):
        self.account = dict(self.account, password=password)


class DAVSource:
    def __init__(self, account):
        self.account = account
        self.client = None

    def collections(self):
        from .dav_contacts import connect
        if not self.account["password"]:
            raise PasswordRequired()
        self.close()
        self.client, books = connect(self.account, self.account["password"])
        return [Collection(str(book.url), book.name, book) for book in books]

    def contacts(self, collection):
        from .dav_contacts import list_contacts
        return list_contacts(self.client, collection.native)

    def name(self, contact):
        return contact.name or "(Unnamed contact)"

    def load(self, contact):
        from .dav_contacts import load_contact
        return load_contact(self.client, contact)

    def save_field(self, contact, field, value):
        from .dav_contacts import save_contact
        return save_contact(self.client, contact, field, value)

    def save(self, contact, changes, *, additions=(), removals=(), order=None):
        from .dav_contacts import save_contact
        entry_changes = bool(additions or removals or order)
        return save_contact(
            self.client, contact, changes,
            additions=tuple(additions), removals=tuple(removals), order=order or {},
            confirm_entry_changes=entry_changes,
        )

    def create(self, collection, values):
        from .dav_contacts import create_contact
        return create_contact(self.client, collection.native, values)

    def close(self):
        if self.client is not None:
            self.client.close()
            self.client = None

    def credential_identity(self):
        return (self.account["username"], self.account["contacts_url"])

    def use_session_password(self, password):
        self.account = dict(self.account, password=password)


class GoogleSource:
    def __init__(self, data_dir, auth, subject):
        from .google_contacts import GoogleContacts
        self.auth = auth
        self.client = GoogleContacts(auth, cancel_event=Event(), expected_subject=subject)

    def collections(self):
        return [Collection("contacts", "Google Contacts", None)]

    def contacts(self, _collection):
        return self.client.list()

    def name(self, contact):
        from .google_contacts_ui import _label
        return _label(contact)

    def load(self, contact):
        return self.client.get(contact)

    def create(self, _collection, values):
        from .google_contacts import new_contact_fields
        given, family, email, phone = values
        fields = new_contact_fields(given, family, email)
        if phone:
            fields["phoneNumbers"] = [{"value": phone}]
        return self.client.create_fields(fields, confirmed=True)

    def save(self, contact, changes):
        return self.client.update_fields(contact, changes, confirmed=True)

    def close(self):
        pass


class UnavailableSource:
    def collections(self):
        raise ValueError("Account unavailable.")

    def close(self):
        pass


def discover_sources(data_dir, *, google_enabled):
    """Read already-saved accounts; never authorize or prompt for credentials."""
    from .icloud_account import ICloudAccountStore

    sources = []
    try:
        account = ICloudAccountStore(data_dir).load()
        if account:
            sources.append(Source("icloud:" + account["email"].casefold(), "icloud",
                                  "iCloud (" + account["email"] + ")", ICloudSource(account)))
    except Exception:  # noqa: BLE001 - report the source without exposing protected data
        sources.append(Source("icloud:unavailable", "icloud", "iCloud", UnavailableSource()))

    try:
        from .dav_account import DAVAccountStore
        store = DAVAccountStore(data_dir)
        for metadata in store.list_accounts():
            account_id = metadata["id"]
            try:
                adapter = DAVSource(store.get_account(account_id))
            except Exception:  # noqa: BLE001 - one broken account must not hide others
                adapter = UnavailableSource()
            sources.append(Source("dav:" + account_id, metadata["provider"],
                                  f'{metadata["display_name"]} ({metadata["username"]}, '
                                  f'{metadata["provider"]}, {account_id[-6:]})', adapter))
    except Exception:  # noqa: BLE001 - explicit adapter seam for unavailable account API
        sources.append(Source("dav:unavailable", "dav", "DAV accounts", UnavailableSource()))

    if google_enabled:
        try:
            from .google_shared_account import SharedGoogleAccount
            shared = SharedGoogleAccount(data_dir)
            status = shared.status()
            if status["grants"]["contacts"]:
                auth = shared.restore("contacts")
                subject = auth.account_subject()
                sources.append(Source("google:" + subject, "google", "Google",
                                      GoogleSource(data_dir, auth, subject)))
        except Exception:  # noqa: BLE001 - do not expose account data or tokens
            sources.append(Source("google:unavailable", "google", "Google", UnavailableSource()))
    return sources
