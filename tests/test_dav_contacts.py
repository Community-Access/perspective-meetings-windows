from types import SimpleNamespace

import pytest
from perspective_meetings import dav_contacts, icloud_contacts
from perspective_meetings.dav_policy import DAVOriginPolicy


def test_contacts_use_configured_endpoint_and_safe_error(monkeypatch):
    endpoint = "https://contacts.example.test/dav/"
    client = SimpleNamespace(dav_policy=DAVOriginPolicy(endpoint), close=lambda: None)
    calls = []
    monkeypatch.setattr(dav_contacts, "create_dav_client",
                        lambda url, username, password: calls.append((url, username)) or client)
    book = SimpleNamespace(url="https://contacts.example.test/books/")
    monkeypatch.setattr(icloud_contacts, "discover_books", lambda obj, fresh: [book])
    assert dav_contacts.connect({"contacts_url": endpoint, "username": "u"}, "secret") == (
        client, [book]
    )
    assert calls == [(endpoint, "u")]
    monkeypatch.setattr(icloud_contacts, "list_contacts", lambda *_args: [
        SimpleNamespace(name="Example", emails=("e@example.test",))
    ])
    assert dav_contacts.list_contacts(client, book)[0].name == "Example"
    book.url = "https://evil.test/books/"
    with pytest.raises(dav_contacts.DAVContactsError):
        dav_contacts.list_contacts(client, book)


def test_contact_mutations_use_conditional_requests_and_preserve_other_fields():
    class Response:
        def __init__(self, status, data=b"", headers=None):
            self.status_code, self.data, self.headers = status, data, headers or {}

        def iter_content(self, chunk_size):
            yield self.data

        def close(self):
            pass

    class Session:
        def __init__(self):
            self.calls = []
            self.responses = iter([
                Response(200, card, {"ETag": '"v1"'}), Response(204),
                Response(412), Response(201),
            ])

        def request(self, method, url, **kwargs):
            self.calls.append((method, url, kwargs))
            return next(self.responses)

    card = (b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Example\r\nN:Example;;;;\r\n"
            b"EMAIL:old@example.test\r\nX-PRIVATE-CUSTOM:untouched\r\nEND:VCARD\r\n")
    endpoint = "https://contacts.example.test/"
    client = SimpleNamespace(dav_policy=DAVOriginPolicy(endpoint), session=Session(),
                             auth=object(), proxy=None, timeout=20,
                             ssl_verify_cert=True, ssl_cert=None)
    summary = SimpleNamespace(url=endpoint + "books/one.vcf")
    contact = dav_contacts.load_contact(client, summary)
    field = next(field for field in contact.fields if field.kind == "Email")
    dav_contacts.save_contact(client, contact, field, "new@example.test")
    sent = client.session.calls[1][2]
    assert sent["headers"]["If-Match"] == '"v1"'
    assert b"X-PRIVATE-CUSTOM:untouched" in sent["data"]
    assert b"new@example.test" in sent["data"]
    with pytest.raises(dav_contacts.DAVContactsConflict):
        dav_contacts.delete_contact(client, contact)
    assert client.session.calls[2][2]["headers"]["If-Match"] == '"v1"'
    book = SimpleNamespace(url=endpoint + "books/")
    dav_contacts.create_contact(client, book, ("New", "Person", "", ""))
    assert client.session.calls[3][2]["headers"]["If-None-Match"] == "*"


def test_staged_multi_field_save_is_conditional_and_preserves_unknown_data():
    class Response:
        def __init__(self, status, data=b"", headers=None):
            self.status_code, self.data, self.headers = status, data, headers or {}

        def iter_content(self, chunk_size):
            yield self.data

        def close(self):
            pass

    class Session:
        def __init__(self):
            self.calls = []
            self.responses = iter([
                Response(200, card, {"ETag": '"v1"'}), Response(204),
            ])

        def request(self, method, url, **kwargs):
            self.calls.append((method, url, kwargs))
            return next(self.responses)

    card = (b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Example\r\nN:Example;;;;\r\n"
            b"EMAIL:old@example.test\r\nX-PRIVATE-CUSTOM:untouched\r\nEND:VCARD\r\n")
    endpoint = "https://contacts.example.test/"
    client = SimpleNamespace(dav_policy=DAVOriginPolicy(endpoint), session=Session(),
                             auth=object(), proxy=None, timeout=20,
                             ssl_verify_cert=True, ssl_cert=None)
    summary = SimpleNamespace(url=endpoint + "books/one.vcf")
    contact = dav_contacts.load_contact(client, summary)
    email = next(field for field in contact.fields if field.kind == "Email")
    changes = {email.index: ("new@example.test", email.label)}
    addition = icloud_contacts.ContactEntry("Phone", "+15550100100", "Mobile")
    dav_contacts.save_contact(
        client, contact, changes, additions=(addition,), confirm_entry_changes=True)

    assert len(client.session.calls) == 2
    method, _url, request = client.session.calls[1]
    assert method == "PUT"
    assert request["headers"]["If-Match"] == '"v1"'
    assert b"new@example.test" in request["data"]
    assert b"15550100100" in request["data"]
    assert b"X-PRIVATE-CUSTOM:untouched" in request["data"]
