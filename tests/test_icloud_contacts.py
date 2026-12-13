from types import SimpleNamespace

import pytest

pytest.importorskip("vobject")
pytest.importorskip("caldav")

from perspective_meetings import icloud_contacts as contacts
from perspective_meetings import icloud_calendar


CARD = (
    b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Alex Example\r\n"
    b"N:Example;Alex;;;\r\nORG:Example Co;Research\r\n"
    b"item1.EMAIL;TYPE=INTERNET;TYPE=HOME:alex@example.test\r\n"
    b"item1.X-ABLabel:_$!<Home>!$_\r\n"
    b"TEL;TYPE=CELL:+15555550100\r\n"
    b"NOTE:Original note\r\n"
    b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n"
    b"X-PRIVATE-CUSTOM:untouched\\,value\r\nEND:VCARD\r\n"
)


class Response:
    def __init__(self, status, data=b"", headers=None):
        self.status_code = status
        self.data = data
        self.headers = headers or {}

    def iter_content(self, chunk_size):
        yield self.data

    def close(self):
        pass


class Session:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return next(self.responses)


def client(*responses):
    return SimpleNamespace(session=Session(responses), proxy=None, auth=object(), timeout=20,
                           ssl_verify_cert=True, ssl_cert=None)


def multistatus(href, props):
    return (f'<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
            f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop>"
            "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>").encode()


def test_discovery_uses_principal_and_carddav_home():
    c = client(
        Response(207, multistatus("/", "<d:current-user-principal><d:href>/principal/</d:href></d:current-user-principal>")),
        Response(207, multistatus("/principal/", "<c:addressbook-home-set><d:href>/books/</d:href></c:addressbook-home-set>")),
        Response(207, multistatus("/books/one/", "<d:displayname>Personal</d:displayname><d:resourcetype><d:collection/><c:addressbook/></d:resourcetype>")),
    )
    assert contacts.discover_books(c) == [
        contacts.AddressBook("Personal", "https://contacts.icloud.com/books/one/")
    ]
    assert [call[0] for call in c.session.calls] == ["PROPFIND"] * 3


def test_fresh_calendar_client_authenticates_first_contacts_request():
    c = icloud_calendar.create_client("example@example.test", "app-password")
    c.session.close()
    c.session = Session([
        Response(207, multistatus(
            "/", "<d:current-user-principal><d:href>/principal/</d:href>"
                 "</d:current-user-principal>"
        ))
    ])
    assert c.auth is None
    contacts._propfind(c, contacts.ENDPOINT, "<d:current-user-principal/>")
    assert c.session.calls[0][2]["auth"] == ("example@example.test", "app-password")


def test_unauthorized_contacts_request_explains_reconnection():
    c = client(Response(401))
    with pytest.raises(contacts.ContactsError, match="app-specific password.*reconnect"):
        contacts.discover_books(c)


def test_contact_listing_reads_vcards_without_writing_them():
    from xml.sax.saxutils import escape

    c = client(Response(207, multistatus(
        "/books/one/alex.vcf", f"<c:address-data>{escape(CARD.decode())}</c:address-data>")))
    result = contacts.list_contacts(c, contacts.AddressBook(
        "Personal", "https://contacts.icloud.com/books/one/"))
    assert result == [contacts.ContactSummary(
        "Alex Example", "https://contacts.icloud.com/books/one/alex.vcf",
        ("alex@example.test",))]
    assert c.session.calls[0][0] == "REPORT"


def test_backup_includes_all_books_and_preserves_unparsed_properties(monkeypatch, tmp_path):
    from xml.sax.saxutils import escape

    books = [contacts.AddressBook("First", contacts.ENDPOINT + "one/"),
             contacts.AddressBook("Second", contacts.ENDPOINT + "two/")]
    monkeypatch.setattr(contacts, "discover_books", lambda _client: books)
    second = b"BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Another\r\nX-UNKNOWN:kept\r\nEND:VCARD\r\n"
    c = client(*[Response(207, multistatus(
        f"/{index}/card.vcf", f"<c:address-data>{escape(card.decode())}</c:address-data>"))
        for index, card in enumerate((CARD, second))])
    target = tmp_path / "contacts.vcf"
    assert contacts.backup_contacts(c, target) == 2
    assert target.read_bytes() == CARD + second


def test_backup_rejects_existing_file_and_does_not_save_partial_data(monkeypatch, tmp_path):
    books = [contacts.AddressBook("First", contacts.ENDPOINT + "one/"),
             contacts.AddressBook("Second", contacts.ENDPOINT + "two/")]
    monkeypatch.setattr(contacts, "discover_books", lambda _client: books)
    monkeypatch.setattr(contacts, "_book_cards", lambda _client, book: [
        ("url", CARD.decode())] if book == books[0] else [("url", "invalid")])
    target = tmp_path / "contacts.vcf"
    with pytest.raises(contacts.ContactsError, match="invalid contact data"):
        contacts.backup_contacts(object(), target)
    assert not target.exists()
    monkeypatch.setattr(contacts, "_book_cards", lambda *_args: [("url", CARD.decode())])
    target.write_bytes(b"existing")
    with pytest.raises(contacts.ContactsError, match="not overwritten"):
        contacts.backup_contacts(object(), target)
    assert target.read_bytes() == b"existing"


def test_backup_cancellation_and_no_books_leave_no_file(monkeypatch, tmp_path):
    target = tmp_path / "contacts.vcf"
    monkeypatch.setattr(contacts, "discover_books", lambda _client: [])
    with pytest.raises(contacts.ContactsError, match="No iCloud address books"):
        contacts.backup_contacts(object(), target)
    monkeypatch.setattr(contacts, "discover_books", lambda _client: [
        contacts.AddressBook("First", contacts.ENDPOINT)])
    with pytest.raises(contacts.ContactsError, match="cancelled"):
        contacts.backup_contacts(object(), target, lambda: True)
    assert not target.exists()


def test_missing_vcard_dependency_is_reported_before_listing(monkeypatch):
    import builtins

    original_import = builtins.__import__

    def missing(name, *args, **kwargs):
        if name == "vobject":
            raise ImportError("missing")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    c = client()
    with pytest.raises(contacts.ContactsError, match="optional dependencies"):
        contacts.list_contacts(c, contacts.AddressBook("Personal", contacts.ENDPOINT))
    assert not c.session.calls


def test_redirect_outside_apple_never_receives_credentials():
    c = client(Response(302, headers={"Location": "https://example.test/contacts"}))
    with pytest.raises(icloud_calendar.ICloudError):
        contacts.discover_books(c)
    assert len(c.session.calls) == 1
    assert c.session.calls[0][2]["allow_redirects"] is False


def test_contact_write_redirect_is_not_replayed():
    c = client(Response(200, CARD, {"ETag": '"v1"'}),
               Response(307, headers={"Location": "https://contacts.icloud.com/elsewhere"}))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    field = contact.fields[0]
    with pytest.raises(contacts.ContactsError, match="Check Apple Contacts"):
        contacts.save_contact(c, contact, {field.index: ("Updated", field.label)})
    assert len(c.session.calls) == 2


def test_load_edit_preserves_photo_unknown_fields_and_conditionally_saves():
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    email = next(item for item in contact.fields if item.kind == "Email")
    given = next(item for item in contact.fields if item.kind == "Given name")
    assert email.label == "Home"
    contacts.save_contact(c, contact, {
        email.index: ("new@example.test", "Personal"),
        given.index: ("Alicia", ""),
    })
    method, _, request = c.session.calls[-1]
    assert method == "PUT"
    assert request["headers"]["If-Match"] == '"v1"'
    assert b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n" in request["data"]
    assert b"X-PRIVATE-CUSTOM:untouched\\,value\r\n" in request["data"]
    updated = contacts._parse_card(request["data"])
    assert updated.email.value == "new@example.test"
    assert updated.n.value.given == "Alicia"
    assert updated.contents["x-ablabel"][0].value == "Personal"


def test_label_added_without_changing_other_properties():
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    phone = next(item for item in contact.fields if item.kind == "Phone")
    contacts.save_contact(c, contact, {phone.index: (phone.value, "Emergency, office")})
    card = contacts._parse_card(c.session.calls[-1][2]["data"])
    labels = [line.value for line in card.contents["x-ablabel"]]
    assert "Emergency, office" in labels
    assert card.tel.value == phone.value


def test_conflict_prevents_overwrite_and_weak_version_cannot_be_loaded():
    url = "https://contacts.icloud.com/book/one.vcf"
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(412))
    contact = contacts.load_contact(c, url)
    field = contact.fields[0]
    with pytest.raises(contacts.ContactsConflict):
        contacts.save_contact(c, contact, {field.index: ("Updated", field.label)})
    assert len(c.session.calls) == 2
    c = client(Response(200, CARD, {"ETag": 'W/"v1"'}))
    with pytest.raises(contacts.ContactsError, match="strong contact version"):
        contacts.load_contact(c, url)


def test_unsupported_vcard_version_is_not_editable():
    c = client(Response(200, CARD.replace(b"VERSION:3.0", b"VERSION:4.0"), {"ETag": '"v1"'}))
    with pytest.raises(contacts.ContactsError, match="unsupported vCard version"):
        contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    assert len(c.session.calls) == 1


def test_shared_label_cannot_modify_an_unsupported_grouped_field():
    shared = CARD.replace(b"item1.X-ABLabel:", b"item1.X-OTHER:private\r\nitem1.X-ABLabel:")
    c = client(Response(200, shared, {"ETag": '"v1"'}))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    email = next(item for item in contact.fields if item.kind == "Email")
    with pytest.raises(contacts.ContactsError, match="shared"):
        contacts.save_contact(c, contact, {email.index: (email.value, "Work")})
    assert len(c.session.calls) == 1


def test_multiple_structured_name_components_are_saved_together():
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    given = next(item for item in contact.fields if item.kind == "Given name")
    family = next(item for item in contact.fields if item.kind == "Family name")
    contacts.save_contact(c, contact, {given.index: ("New", ""), family.index: ("Name", "")})
    card = contacts._parse_card(c.session.calls[-1][2]["data"])
    assert card.n.value.given == "New"
    assert card.n.value.family == "Name"


def test_structured_address_and_label_roundtrip_without_touching_other_data():
    raw = CARD.replace(
        b"NOTE:Original note",
        b"item2.ADR;TYPE=HOME:Box 1;Suite 2;123 Main\\, Apt 4;Town;CA;90001;US\r\n"
        b"item2.X-ABLabel:_$!<Home>!$_\r\nNOTE:Original note",
    )
    c = client(Response(200, raw, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    street = next(f for f in contact.fields if f.kind == "Address street")
    city = next(f for f in contact.fields if f.kind == "Address city")
    assert street.entry_index == city.entry_index
    contacts.save_contact(c, contact, {
        street.index: ("45 Oak; floor 3", "School"),
        city.index: ("New Town", "School"),
    })
    data = c.session.calls[-1][2]["data"]
    card = contacts._parse_card(data)
    assert (card.adr.value.box, card.adr.value.extended, card.adr.value.street,
            card.adr.value.city, card.adr.value.region, card.adr.value.code,
            card.adr.value.country) == (
                "Box 1", "Suite 2", "45 Oak; floor 3", "New Town", "CA", "90001", "US")
    assert next(item.value for item in card.contents["x-ablabel"]
                if item.group.lower() == "item2") == "_$!<School>!$_"
    assert b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n" in data
    assert b"X-PRIVATE-CUSTOM:untouched\\,value\r\n" in data
    assert any(p.name == "X-PRIVATE-CUSTOM" for p in contact.read_only)


def test_add_and_remove_entries_require_confirmation_and_preserve_unrelated_fields():
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    email = next(f for f in contact.fields if f.kind == "Email")
    additions = [
        contacts.ContactEntry("Email", "new@example.test", "Work"),
        contacts.ContactEntry("Phone", "+15555550199", "Private, line"),
        contacts.ContactEntry("Address", ("", "Unit 5", "1 Main", "City", "ST", "123", "US"), "Home"),
    ]
    with pytest.raises(contacts.ContactsError, match="Confirm"):
        contacts.save_contact(c, contact, additions=additions, removals=[email.index])
    assert len(c.session.calls) == 1
    contacts.save_contact(c, contact, additions=additions, removals=[email.index],
                          confirm_entry_changes=True)
    data = c.session.calls[-1][2]["data"]
    card = contacts._parse_card(data)
    assert [x.value for x in card.contents["email"]] == ["new@example.test"]
    assert len(card.contents["tel"]) == 2
    assert card.adr.value.extended == "Unit 5"
    assert b"item1.X-ABLabel:" not in data
    assert b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n" in data
    assert c.session.calls[-1][2]["headers"]["If-Match"] == '"v1"'


@pytest.mark.parametrize("extra", [
    b"item1.X-OTHER:private\r\n",
    b"item1.TEL:+15555550188\r\n",
    b"item1.X-ABLabel:another\r\n",
])
def test_removing_shared_group_is_rejected_without_put(extra):
    raw = CARD.replace(b"item1.X-ABLabel:", extra + b"item1.X-ABLabel:")
    c = client(Response(200, raw, {"ETag": '"v1"'}))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    emails = [f for f in contact.fields if f.kind == "Email"]
    if emails:
        with pytest.raises(contacts.ContactsError, match="shared|unsupported"):
            contacts.save_contact(c, contact, removals=[emails[0].index], confirm_entry_changes=True)
    else:
        assert any(p.name == "EMAIL" for p in contact.read_only)
    assert len(c.session.calls) == 1


def test_add_common_fields_and_edit_nickname_safely():
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    contacts.save_contact(c, contact, additions=[
        contacts.ContactEntry("Nickname", "Al, the Great"),
        contacts.ContactEntry("Birthday", "2000-02-29"),
        contacts.ContactEntry("Job title", "Researcher"),
        contacts.ContactEntry("Phonetic given name", "Ah-leks"),
        contacts.ContactEntry("Phonetic family name", "Eg-zam-pul"),
    ], confirm_entry_changes=True)
    data = c.session.calls[-1][2]["data"]
    assert b"NICKNAME:Al\\, the Great\r\n" in data
    c2 = client(Response(200, data, {"ETag": '"v2"'}), Response(204))
    reloaded = contacts.load_contact(c2, "https://contacts.icloud.com/book/one.vcf")
    nickname = next(f for f in reloaded.fields if f.kind == "Nickname")
    assert nickname.value == "Al, the Great"
    contacts.save_contact(c2, reloaded, {nickname.index: ("New, nickname", "")})
    assert b"NICKNAME:New\\, nickname\r\n" in c2.session.calls[-1][2]["data"]


def test_invalid_or_ambiguous_edits_do_not_write():
    raw = CARD.replace(b"NOTE:Original note", b"BDAY:2000-01-01\r\nNOTE:Original note")
    c = client(Response(200, raw, {"ETag": '"v1"'}))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    birthday = next(f for f in contact.fields if f.kind == "Birthday")
    with pytest.raises(contacts.ContactsError, match="birthday"):
        contacts.save_contact(c, contact, {birthday.index: ("2023-02-29", "")})
    with pytest.raises(contacts.ContactsError, match="already"):
        contacts.save_contact(c, contact, additions=[contacts.ContactEntry("Birthday", "2024-01-01")],
                              confirm_entry_changes=True)
    with pytest.raises(contacts.ContactsError, match="already"):
        contacts.save_contact(c, contact, additions=[
            contacts.ContactEntry("Nickname", "A"), contacts.ContactEntry("Nickname", "B")],
            confirm_entry_changes=True)
    assert len(c.session.calls) == 1


def test_entry_changes_keep_conflict_protection():
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(412))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    with pytest.raises(contacts.ContactsConflict):
        contacts.save_contact(c, contact, additions=[contacts.ContactEntry("Phone", "123", "Other")],
                              confirm_entry_changes=True)


def test_add_edit_and_remove_related_name():
    url = "https://contacts.icloud.com/book/one.vcf"
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, url)
    contacts.save_contact(c, contact, additions=[
        contacts.ContactEntry("Related name", "Sam, Example", "Spouse")],
        confirm_entry_changes=True)
    data = c.session.calls[-1][2]["data"]
    c2 = client(Response(200, data, {"ETag": '"v2"'}), Response(204))
    contact = contacts.load_contact(c2, url)
    related = next(f for f in contact.fields if f.kind == "Related name")
    assert (related.value, related.label) == ("Sam, Example", "Spouse")
    contacts.save_contact(c2, contact, {related.index: ("Sam Example", "Partner")})
    data = c2.session.calls[-1][2]["data"]
    c3 = client(Response(200, data, {"ETag": '"v3"'}), Response(204))
    contact = contacts.load_contact(c3, url)
    related = next(f for f in contact.fields if f.kind == "Related name")
    assert (related.value, related.label) == ("Sam Example", "Partner")
    contacts.save_contact(c3, contact, removals=[related.index], confirm_entry_changes=True)
    assert b"X-ABRELATEDNAMES" not in c3.session.calls[-1][2]["data"]


def test_add_edit_and_remove_url():
    url = "https://contacts.icloud.com/book/one.vcf"
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, url)
    contacts.save_contact(c, contact, additions=[
        contacts.ContactEntry("URL", "https://example.test/one", "Work")],
        confirm_entry_changes=True)
    data = c.session.calls[-1][2]["data"]
    c2 = client(Response(200, data, {"ETag": '"v2"'}), Response(204))
    contact = contacts.load_contact(c2, url)
    website = next(f for f in contact.fields if f.kind == "URL")
    assert (website.value, website.label) == ("https://example.test/one", "Work")
    contacts.save_contact(c2, contact, {website.index: ("https://example.test/two", "Personal")})
    data = c2.session.calls[-1][2]["data"]
    c3 = client(Response(200, data, {"ETag": '"v3"'}), Response(204))
    contact = contacts.load_contact(c3, url)
    website = next(f for f in contact.fields if f.kind == "URL")
    assert (website.value, website.label) == ("https://example.test/two", "Personal")
    contacts.save_contact(c3, contact, removals=[website.index], confirm_entry_changes=True)
    assert b"URL:" not in c3.session.calls[-1][2]["data"]


def test_address_unchanged_escaped_component_survives_another_edit():
    raw = CARD.replace(b"NOTE:Original note",
                       b"ADR:;;123 Main\\, Apt 4;Town;CA;90001;US\r\nNOTE:Original note")
    c = client(Response(200, raw, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    city = next(f for f in contact.fields if f.kind == "Address city")
    contacts.save_contact(c, contact, {city.index: ("Elsewhere", city.label)})
    card = contacts._parse_card(c.session.calls[-1][2]["data"])
    assert card.adr.value.street == "123 Main, Apt 4"
    assert card.adr.value.city == "Elsewhere"


@pytest.mark.parametrize(("line", "hidden_kind"), [
    (b"N:Family;Given;;;;extra\r\n", "Family name"),
    (b"ADR:one;two;three;four;five;six;seven;extra\r\n", "Address city"),
    (b"ORG:Company;Unit1,Unit2\r\n", "Organization"),
    (b"NICKNAME:First,Second\r\n", "Nickname"),
])
def test_ambiguous_structured_fields_are_read_only_and_preserved(line, hidden_kind):
    raw = CARD.replace(b"N:Example;Alex;;;\r\n", b"").replace(
        b"ORG:Example Co;Research\r\n", b"").replace(
        b"NOTE:Original note\r\n", line + b"NOTE:Original note\r\n")
    c = client(Response(200, raw, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    assert not any(f.kind == hidden_kind for f in contact.fields)
    assert any(p.raw.encode() == line for p in contact.read_only)
    note = next(f for f in contact.fields if f.kind == "Note")
    contacts.save_contact(c, contact, {note.index: ("Updated", "")})
    assert line in c.session.calls[-1][2]["data"]


def test_add_missing_structured_name_and_organization():
    raw = CARD.replace(b"N:Example;Alex;;;\r\n", b"").replace(
        b"ORG:Example Co;Research\r\n", b"")
    c = client(Response(200, raw, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    contacts.save_contact(c, contact, additions=[
        contacts.ContactEntry("Name", ("Family", "Given", "Middle", "", "")),
        contacts.ContactEntry("Organization", "New Company"),
    ], confirm_entry_changes=True)
    card = contacts._parse_card(c.session.calls[-1][2]["data"])
    assert (card.n.value.family, card.n.value.given, card.n.value.additional) == (
        "Family", "Given", "Middle")
    assert card.org.value == ["New Company"]
