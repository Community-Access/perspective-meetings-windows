from copy import deepcopy

import pytest

from perspective_meetings.unified_contacts import (
    Collection,
    Destination,
    DestinationError,
    Source,
    UnifiedContacts,
    load_default,
    save_default,
)


class Adapter:
    def __init__(self, books):
        self.books = books

    def collections(self):
        return [Collection(key, key, key) for key in self.books]

    def contacts(self, book):
        result = self.books[book.id]
        if isinstance(result, Exception):
            raise result
        return result

    def name(self, contact):
        return contact

    def close(self):
        pass


def test_aggregation_keeps_duplicates_sources_and_errors_separate():
    a = Source("icloud:1", "icloud", "iCloud", Adapter({"book": ["Alex"]}))
    b = Source("dav:1", "dav", "First DAV", Adapter({"ok": ["Alex"], "bad": ValueError()}))
    c = Source("dav:2", "dav", "Second DAV", Adapter({"ok": ["Pat"]}))
    view = UnifiedContacts([a, b, c])
    view.refresh()
    assert len(view.rows) == 3
    assert [row.name for row in view.filtered(provider="dav")] == ["Alex", "Pat"]
    assert [row.name for row in view.filtered(source_id="dav:1")] == ["Alex"]
    assert [row.name for row in view.filtered(query="alex")] == ["Alex", "Alex"]
    assert [(error.source.id, error.collection.id) for error in view.errors] == [("dav:1", "bad")]


def test_default_is_explicit_and_never_redirects(tmp_path):
    view = UnifiedContacts([Source("icloud:1", "icloud", "iCloud", Adapter({"i": []})),
                            Source("google:1", "google", "Google", Adapter({"g": []})),
                            Source("dav:1", "dav", "DAV", Adapter({"d": []}))])
    view.refresh()
    path = tmp_path / "default.json"
    assert load_default(path) is None
    for destination in (Destination("icloud:1", "i"), Destination("google:1", "g"),
                        Destination("dav:1", "d")):
        save_default(path, destination)
        assert load_default(path) == destination
        assert view.destination(destination)[0].id == destination.source_id
    with pytest.raises(DestinationError):
        view.destination(Destination("dav:missing", "d"))
    with pytest.raises(DestinationError):
        view.destination(None)
    path.write_text('{"source_id":"google:1"}', encoding="utf-8")
    with pytest.raises(DestinationError):
        load_default(path)


def test_failed_collection_cannot_be_a_write_destination():
    view = UnifiedContacts([Source("dav:1", "dav", "DAV", Adapter({
        "readable": [], "failed": ValueError("private server details"),
    }))])
    view.refresh()
    assert view.destination(Destination("dav:1", "readable"))
    with pytest.raises(DestinationError):
        view.destination(Destination("dav:1", "failed"))
    assert "private" not in view.errors[0].message


def test_multi_account_discovery_and_google_gate(monkeypatch, tmp_path):
    from perspective_meetings import (
        dav_account,
        icloud_account,
        unified_contacts_sources,
    )

    class ICloudStore:
        def __init__(self, path):
            pass

        def load(self):
            return {"email": "name@example.invalid", "password": ""}

    class DAVStore:
        def __init__(self, path):
            pass

        def list_accounts(self):
            return [
                {"id": "first", "provider": "fastmail", "display_name": "One",
                 "username": "one"},
                {"id": "second", "provider": "custom", "display_name": "Two",
                 "username": "two"},
            ]

        def get_account(self, account_id):
            if account_id == "second":
                raise ValueError("bad account")
            return {"id": account_id, "password": ""}

    monkeypatch.setattr(icloud_account, "ICloudAccountStore", ICloudStore)
    monkeypatch.setattr(dav_account, "DAVAccountStore", DAVStore)
    sources = unified_contacts_sources.discover_sources(tmp_path, google_enabled=False)
    assert [source.id for source in sources] == [
        "icloud:name@example.invalid", "dav:first", "dav:second"]
    assert isinstance(sources[-1].adapter, unified_contacts_sources.UnavailableSource)
    model = UnifiedContacts(sources)
    model.refresh()
    assert [error.source.id for error in model.errors] == [source.id for source in sources]


def test_real_dav_store_and_contact_models_route_by_account(monkeypatch, tmp_path):
    from perspective_meetings import (
        dav_account,
        dav_contacts,
        icloud_account,
        icloud_contacts,
    )
    from perspective_meetings.dav_policy import DAVOriginPolicy
    from perspective_meetings.unified_contacts_sources import discover_sources

    class MemoryCache:
        def __init__(self):
            self.value = None

        def load(self):
            return deepcopy(self.value)

        def save(self, data):
            self.value = deepcopy(data)

    store = dav_account.DAVAccountStore(tmp_path)
    store.cache = MemoryCache()
    accounts = []
    for name in ("first", "second"):
        accounts.append(store.save_account({
            "display_name": name, "provider": "custom", "username": name,
            "password": "" if name == "second" else "saved",
            "calendar_url": f"https://{name}.example.test/calendar/",
            "contacts_url": f"https://{name}.example.test/contacts/",
        }))
    store.set_default("contacts", accounts[1], "https://second.example.test/contacts/book/")
    global_default = Destination("dav:" + accounts[0], "https://first.example.test/contacts/book/")
    save_default(tmp_path / "default-contact-destination.json", global_default)
    assert load_default(tmp_path / "default-contact-destination.json") == global_default
    assert store.get_default("contacts")["account_id"] == accounts[1]
    monkeypatch.setattr(dav_account, "DAVAccountStore", lambda _path: store)
    monkeypatch.setattr(icloud_account.ICloudAccountStore, "load", lambda _self: None)
    connections, writes = [], []

    class Client:
        def __init__(self, endpoint, username, password):
            self.dav_policy = DAVOriginPolicy(endpoint)
            self.username = username
            connections.append((username, password))

        def close(self):
            pass

    monkeypatch.setattr(dav_contacts, "create_dav_client", Client)
    monkeypatch.setattr(icloud_contacts, "discover_books",
                        lambda client, fresh: [icloud_contacts.AddressBook(
                            "Book", client.dav_policy.endpoint + "book/")])
    monkeypatch.setattr(icloud_contacts, "list_contacts",
                        lambda client, book: [icloud_contacts.ContactSummary(
                            "Alex", book.url + "alex.vcf", ())])
    field = icloud_contacts.ContactField(10, "Email", "work", "old@example.test")
    monkeypatch.setattr(icloud_contacts, "load_contact",
                        lambda client, url: icloud_contacts.Contact(
                            "Alex", url, '"etag"', (field,), b"card"))
    monkeypatch.setattr(icloud_contacts, "save_contact",
                        lambda client, contact, changes: writes.append((client.username, changes)))
    model = UnifiedContacts(discover_sources(tmp_path, google_enabled=False))
    model.refresh()
    assert [row.source.id for row in model.rows] == ["dav:" + accounts[0]]
    assert model.errors[0].source.id == "dav:" + accounts[1]
    assert "Password not saved" in model.errors[0].message
    assert connections == [("first", "saved")]
    second = model.sources[1].adapter
    second.use_session_password("session-only")
    model.refresh()
    assert len(model.rows) == 2
    row = model.rows[1]
    contact = second.load(row.native)
    second.save_field(contact, field, "new@example.test")
    assert writes == [("second", {10: ("new@example.test", "work")})]
    assert ("second", "session-only") in connections
    assert store.get_account(accounts[1])["password"] == ""

    def conflict(_client, _contact, _changes):
        raise icloud_contacts.ContactsConflict("changed")

    monkeypatch.setattr(icloud_contacts, "save_contact", conflict)
    with pytest.raises(dav_contacts.DAVContactsConflict):
        second.save_field(contact, field, "other@example.test")
    foreign = icloud_contacts.ContactSummary("Foreign", "https://other.example.test/a.vcf", ())
    with pytest.raises(dav_contacts.DAVContactsError):
        second.load(foreign)
    model.close()
