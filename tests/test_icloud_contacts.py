import base64
import io
import struct
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("vobject")
pytest.importorskip("caldav")

from perspective_meetings import icloud_calendar
from perspective_meetings import icloud_contacts as contacts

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


def png_image(width=1, height=1):
    def chunk(name, value):
        return (struct.pack(">I", len(value)) + name + value
                + struct.pack(">I", zlib.crc32(name + value) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\xff"))
            + chunk(b"IEND", b""))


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


def test_configured_dav_discovery_rejects_cross_origin_redirect_and_href():
    from perspective_meetings.dav_policy import DAVOriginPolicy

    c = client(Response(302, headers={"Location": "https://evil.test/"}))
    c.dav_policy = DAVOriginPolicy("https://dav.example.test/")
    with pytest.raises(icloud_calendar.ICloudError):
        contacts.discover_books(c)
    assert len(c.session.calls) == 1

    c = client(Response(207, multistatus(
        "https://evil.test/principal/", "<d:current-user-principal/>")))
    c.dav_policy = DAVOriginPolicy("https://dav.example.test/")
    with pytest.raises(icloud_calendar.ICloudError):
        contacts.discover_books(c)
    assert len(c.session.calls) == 1


def test_configured_dav_discovery_uses_endpoint_and_conditional_deletion(no_cached_homes):
    from perspective_meetings.dav_policy import DAVOriginPolicy

    c = client(Response(207, PRINCIPAL), Response(207, HOME), Response(207, BOOKS),
               Response(204))
    c.username = "person@example.test"
    c.dav_policy = DAVOriginPolicy("https://dav.example.test:8443/dav/")
    books = contacts.discover_books(c)
    assert books == [contacts.AddressBook("Personal", "https://dav.example.test:8443/books/one/")]
    assert c.session.calls[0][1] == "https://dav.example.test:8443/dav/"
    contact = SimpleNamespace(url="https://dav.example.test:8443/books/one/a.vcf", etag='"1"')
    contacts.delete_contact(c, contact)
    assert c.session.calls[-1][2]["headers"]["If-Match"] == '"1"'


PRINCIPAL = multistatus("/", "<d:current-user-principal><d:href>/principal/</d:href>"
                             "</d:current-user-principal>")
HOME = multistatus("/principal/", "<c:addressbook-home-set><d:href>/books/</d:href>"
                                  "</c:addressbook-home-set>")
BOOKS = multistatus("/books/one/", "<d:displayname>Personal</d:displayname><d:resourcetype>"
                                   "<d:collection/><c:addressbook/></d:resourcetype>")


@pytest.fixture
def no_cached_homes(monkeypatch):
    monkeypatch.setattr(contacts, "_HOMES", {})


def test_discovery_reuses_session_home_per_account(no_cached_homes):
    """fix.md P4: one PROPFIND instead of three once the home set is known."""
    first = client(Response(207, PRINCIPAL), Response(207, HOME), Response(207, BOOKS))
    first.username = "Person@Example.test"
    books = contacts.discover_books(first)
    assert len(first.session.calls) == 3
    assert contacts._HOMES == {"person@example.test": "https://contacts.icloud.com/books/"}

    again = client(Response(207, BOOKS))
    again.username = " person@example.TEST "
    assert contacts.discover_books(again) == books
    assert [(call[0], call[1]) for call in again.session.calls] == [
        ("PROPFIND", "https://contacts.icloud.com/books/")]

    other = client(Response(207, PRINCIPAL), Response(207, HOME), Response(207, BOOKS))
    other.username = "someone.else@example.test"
    contacts.discover_books(other)
    assert len(other.session.calls) == 3

    fresh = client(Response(207, PRINCIPAL), Response(207, HOME), Response(207, BOOKS))
    fresh.username = "person@example.test"
    assert contacts.discover_books(fresh, fresh=True) == books
    assert len(fresh.session.calls) == 3


def test_stale_cached_home_falls_back_to_full_discovery(no_cached_homes):
    contacts._HOMES["person@example.test"] = "https://contacts.icloud.com/moved/"
    c = client(Response(404), Response(207, PRINCIPAL), Response(207, HOME),
               Response(207, BOOKS))
    c.username = "person@example.test"
    assert [book.name for book in contacts.discover_books(c)] == ["Personal"]
    assert [call[1] for call in c.session.calls][0] == "https://contacts.icloud.com/moved/"
    assert len(c.session.calls) == 4
    assert contacts._HOMES["person@example.test"] == "https://contacts.icloud.com/books/"


def test_discovery_without_account_name_caches_nothing(no_cached_homes):
    c = client(Response(207, PRINCIPAL), Response(207, HOME), Response(207, BOOKS))
    contacts.discover_books(c)
    assert contacts._HOMES == {}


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


def test_photo_validation_accepts_bounded_jpeg_and_png_only():
    assert contacts.validate_photo_image(png_image()) == ("PNG", 1, 1)
    jpeg = base64.b64decode(
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP//////////////////////////////////////"
        "////////////////////////////////////////////////wAALCAABAAEBAREA/8QAFAAB"
        "AAAAAAAAAAAAAAAAAAAAAf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEA"
        "AD8AH//Z"
    )
    assert contacts.validate_photo_image(jpeg) == ("JPEG", 1, 1)
    with pytest.raises(contacts.ContactsError, match="JPEG or PNG"):
        contacts.validate_photo_image(b"GIF89a")
    with pytest.raises(contacts.ContactsError, match="5 MiB"):
        contacts.validate_photo_image(b"x" * (contacts.MAX_PHOTO_BYTES + 1))
    with pytest.raises(contacts.ContactsError, match="pixels"):
        contacts.validate_photo_image(png_image(contacts.MAX_PHOTO_DIMENSION + 1, 1))


def test_prepare_photo_converts_supported_source_format():
    pytest.importorskip("PIL")
    from PIL import Image
    source = io.BytesIO()
    Image.new("RGB", (3, 2), (200, 100, 50)).save(source, format="BMP")
    data, image_type, width, height = contacts.prepare_photo_image(
        source.getvalue(), "headshot.bmp")
    assert image_type == "JPEG"
    assert (width, height) == (3, 2)
    assert data.startswith(b"\xff\xd8")
    damaged = bytearray(png_image())
    damaged[-5] ^= 1
    with pytest.raises(contacts.ContactsError, match="damaged"):
        contacts.validate_photo_image(bytes(damaged))


def test_prepare_photo_decodes_heic_with_the_decode_only_pi_heif():
    """HEIC photos (the iPhone default) still decode after the switch to pi-heif.

    pi-heif is pillow-heif without the x265 encoder (GPL-2.0); the fixture is a
    48 x 32 image, red on the left and blue on the right.
    """
    pytest.importorskip("PIL")
    pi_heif = pytest.importorskip("pi_heif")
    from PIL import Image
    info = pi_heif.libheif_info()
    assert "libde265" in info["decoders"]
    assert not any("x265" in name.lower() for name in (*info["encoders"],
                                                       *info["encoders"].values()))
    heic = (Path(__file__).parent / "fixtures" / "contact-photo.heic").read_bytes()
    data, image_type, width, height = contacts.prepare_photo_image(heic, "IMG_0001.HEIC")
    assert (image_type, width, height) == ("JPEG", 48, 32)
    decoded = Image.open(io.BytesIO(data)).convert("RGB")
    red, _, blue = decoded.getpixel((4, 16))
    assert red > 150 and blue < 100
    red, _, blue = decoded.getpixel((44, 16))
    assert blue > 150 and red < 100


@pytest.mark.parametrize("photo_line", [
    b"PHOTO;VALUE=URI;TYPE=JPEG:https://example.test/photo.jpg\r\n",
    b"PHOTO:https://example.test/photo.jpg\r\n",
    b"PHOTO;ENCODING=BASE64;TYPE=JPEG:YWJj\r\n",
    b"item1.PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n",
    b"PHOTO;ENCODING=b;TYPE=JPEG;X-PRIVATE=1:YWJj\r\n",
])
def test_photo_status_distinguishes_valid_uri_and_refuses_unsupported_structures(photo_line):
    raw = CARD.replace(b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n", photo_line)
    if b"BASE64" in photo_line or b"item1." in photo_line or b"X-PRIVATE" in photo_line:
        with pytest.raises(contacts.ContactsError, match="unsupported"):
            contacts.photo_status(raw)
    else:
        assert contacts.photo_status(raw)
    assert not contacts.photo_status(CARD.replace(
        b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n", b""))


def test_photo_replace_and_remove_preserve_other_contact_data_and_use_if_match():
    url = "https://contacts.icloud.com/book/one.vcf"
    image = png_image()
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, url)
    with pytest.raises(contacts.ContactsError, match="Confirm"):
        contacts.save_contact(c, contact, photo=image)
    contacts.save_contact(c, contact, photo=image, confirm_photo_change=True)
    data = c.session.calls[-1][2]["data"]
    assert c.session.calls[-1][2]["headers"]["If-Match"] == '"v1"'
    assert data.count(b"PHOTO;") == 1
    photo = contacts._parse_card(data).photo
    assert photo.value == image
    assert photo.params == {"ENCODING": ["b"], "TYPE": ["PNG"]}
    assert b"X-PRIVATE-CUSTOM:untouched\\,value\r\n" in data

    c2 = client(Response(200, data, {"ETag": '"v2"'}), Response(204))
    contact = contacts.load_contact(c2, url)
    contacts.save_contact(c2, contact, remove_photo=True, confirm_photo_change=True)
    data = c2.session.calls[-1][2]["data"]
    assert b"PHOTO;" not in data
    assert b"X-PRIVATE-CUSTOM:untouched\\,value\r\n" in data
    assert c2.session.calls[-1][2]["headers"]["If-Match"] == '"v2"'


def test_photo_replace_accepts_vcard_uri_and_rejects_multiple_photos():
    url = "https://contacts.icloud.com/book/one.vcf"
    uri_card = CARD.replace(
        b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n",
        b"PHOTO;VALUE=URI;TYPE=JPEG:https://example.test/old.jpg\r\n",
    )
    c = client(Response(200, uri_card, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, url)
    contacts.save_contact(c, contact, photo=png_image(), confirm_photo_change=True)
    data = c.session.calls[-1][2]["data"]
    assert b"https://example.test/old.jpg" not in data
    assert data.count(b"PHOTO;") == 1
    multiple = uri_card.replace(b"END:VCARD", b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\nEND:VCARD")
    c = client(Response(200, multiple, {"ETag": '"v1"'}))
    contact = contacts.load_contact(c, url)
    with pytest.raises(contacts.ContactsError, match="multiple photos"):
        contacts.save_contact(c, contact, photo=png_image(), confirm_photo_change=True)
    assert len(c.session.calls) == 1


def test_photo_remove_requires_existing_supported_photo_and_conflict_is_safe():
    url = "https://contacts.icloud.com/book/one.vcf"
    no_photo = CARD.replace(b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n", b"")
    c = client(Response(200, no_photo, {"ETag": '"v1"'}))
    contact = contacts.load_contact(c, url)
    with pytest.raises(contacts.ContactsError, match="does not have"):
        contacts.save_contact(c, contact, remove_photo=True, confirm_photo_change=True)
    with pytest.raises(contacts.ContactsError, match="Confirm"):
        contacts.save_contact(c, contact, photo=png_image())
    assert len(c.session.calls) == 1
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(412))
    contact = contacts.load_contact(c, url)
    with pytest.raises(contacts.ContactsConflict):
        contacts.save_contact(c, contact, remove_photo=True, confirm_photo_change=True)
    assert c.session.calls[-1][2]["headers"]["If-Match"] == '"v1"'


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


def test_create_contact_uses_new_resource_precondition_and_valid_card():
    book = contacts.AddressBook("Contacts", "https://contacts.icloud.com/book/")
    c = client(Response(201))
    url = contacts.create_contact(c, book, "Ada", "Lovelace", "ada@example.test", "+1 555 0100")
    method, requested_url, request = c.session.calls[0]
    assert method == "PUT"
    assert requested_url == url
    assert requested_url.startswith(book.url)
    assert request["headers"]["If-None-Match"] == "*"
    assert "If-Match" not in request["headers"]
    card = contacts._parse_card(request["data"])
    assert card.fn.value == "Ada Lovelace"
    assert card.n.value.given == "Ada"
    assert card.n.value.family == "Lovelace"
    assert card.email.value == "ada@example.test"
    assert card.tel.value == "+1 555 0100"
    assert card.uid.value == requested_url.rsplit("/", 1)[-1][:-4]


@pytest.mark.parametrize("given,family,email,phone", [
    ("", " ", "", ""), ("Ada\r\nFN:Forged", "Lovelace", "", ""),
    ("Ada", "Lovelace", "not-an-address", ""),
])
def test_invalid_contact_creation_does_not_send_request(given, family, email, phone):
    c = client()
    book = contacts.AddressBook("Contacts", "https://contacts.icloud.com/book/")
    with pytest.raises(contacts.ContactsError):
        contacts.create_contact(c, book, given, family, email, phone)
    assert c.session.calls == []


def test_create_conflict_and_redirect_never_overwrite_or_replay():
    book = contacts.AddressBook("Contacts", "https://contacts.icloud.com/book/")
    c = client(Response(412))
    with pytest.raises(contacts.ContactsError, match="without replacing"):
        contacts.create_contact(c, book, "Ada", "Lovelace")
    assert c.session.calls[0][2]["headers"]["If-None-Match"] == "*"
    c = client(Response(307, headers={"Location": "https://attacker.example/contact.vcf"}))
    with pytest.raises(contacts.ContactsError, match="HTTP 307"):
        contacts.create_contact(c, book, "Ada", "Lovelace")
    assert len(c.session.calls) == 1


def test_delete_contact_uses_loaded_version_and_detects_conflicts():
    url = "https://contacts.icloud.com/book/one.vcf"
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, url)
    contacts.delete_contact(c, contact)
    method, requested_url, request = c.session.calls[-1]
    assert method == "DELETE"
    assert requested_url == url
    assert request["headers"] == {"If-Match": '"v1"'}
    for status in (404, 412):
        c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(status))
        contact = contacts.load_contact(c, url)
        with pytest.raises(contacts.ContactsConflict):
            contacts.delete_contact(c, contact)
        assert c.session.calls[-1][2]["headers"]["If-Match"] == '"v1"'


def test_delete_contact_requires_strong_version_and_does_not_follow_redirect():
    c = client(Response(200, CARD, {"ETag": 'W/"v1"'}))
    with pytest.raises(contacts.ContactsError, match="strong contact version"):
        contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    contact = contacts.Contact("Alex", "https://contacts.icloud.com/book/one.vcf",
                               'W/"v1"', (), b"")
    with pytest.raises(contacts.ContactsError, match="version is invalid"):
        contacts.delete_contact(c, contact)
    assert len(c.session.calls) == 1
    c = client(Response(200, CARD, {"ETag": '"v1"'}),
               Response(302, headers={"Location": "https://attacker.example/contact.vcf"}))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    with pytest.raises(contacts.ContactsError, match="HTTP 302"):
        contacts.delete_contact(c, contact)
    assert len(c.session.calls) == 2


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


def test_multiple_structured_values_are_individually_editable_and_preserved():
    raw = CARD.replace(b"N:Example;Alex;;;\r\n",
                       b"N:Example,Other;Alex,Lex;Middle;;\r\n").replace(
        b"NOTE:Original note",
        b"item2.ADR;TYPE=HOME:;;First,Second;Town;CA;123;US\r\n"
        b"item2.X-ABLabel:_$!<Home>!$_\r\nNOTE:Original note")
    c = client(Response(200, raw, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    names = [f for f in contact.fields if f.kind == "Family name"]
    streets = [f for f in contact.fields if f.kind == "Address street"]
    assert [(f.ordinal, f.value) for f in names] == [(1, "Example"), (2, "Other")]
    assert [(f.ordinal, f.value) for f in streets] == [(1, "First"), (2, "Second")]
    contacts.save_contact(c, contact, {
        names[1].index: ("Other, Name", ""),
        streets[0].index: ("New Street", "Home"),
        streets[1].index: ("Second; Suite", "Home"),
    })
    data = c.session.calls[-1][2]["data"]
    updated = contacts._parse_card(data)
    assert updated.n.value.family == ["Example", "Other, Name"]
    assert updated.n.value.given == ["Alex", "Lex"]
    assert updated.adr.value.street == ["New Street", "Second; Suite"]
    assert updated.adr.value.city == "Town"
    assert b"item2.X-ABLabel:_$!<Home>!$_\r\n" in data
    assert b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n" in data
    assert b"X-PRIVATE-CUSTOM:untouched\\,value\r\n" in data
    assert c.session.calls[-1][2]["headers"]["If-Match"] == '"v1"'


def test_too_many_structured_values_are_read_only_not_partially_shown():
    line = b"N:A,B,C,D,E,F,G;Given;;;\r\n"
    raw = CARD.replace(b"N:Example;Alex;;;\r\n", line)
    c = client(Response(200, raw, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    assert not any(f.kind == "Family name" for f in contact.fields)
    assert any(p.raw.encode() == line for p in contact.read_only)
    note = next(f for f in contact.fields if f.kind == "Note")
    contacts.save_contact(c, contact, {note.index: ("Updated", "")})
    assert line in c.session.calls[-1][2]["data"]


@pytest.mark.parametrize(("line", "kind"), [
    (b"N:Family,;Given;;;\r\n", "Family name"),
    (b"ADR:;;Street,;Town;CA;123;US\r\n", "Address street"),
])
def test_trailing_empty_structured_value_is_not_silently_discarded(line, kind):
    raw = CARD.replace(b"N:Example;Alex;;;\r\n", b"").replace(
        b"NOTE:Original note", line + b"NOTE:Original note")
    c = client(Response(200, raw, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    assert not any(f.kind == kind for f in contact.fields)
    assert any(p.raw.encode() == line for p in contact.read_only)
    note = next(f for f in contact.fields if f.kind == "Note")
    contacts.save_contact(c, contact, {note.index: ("Updated", "")})
    assert line in c.session.calls[-1][2]["data"]


def test_edit_cannot_erase_a_structured_list_element_silently():
    raw = CARD.replace(b"N:Example;Alex;;;\r\n", b"N:Example,Other;Alex;;;\r\n")
    c = client(Response(200, raw, {"ETag": '"v1"'}))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    second = next(f for f in contact.fields if f.kind == "Family name" and f.ordinal == 2)
    with pytest.raises(contacts.ContactsError, match="without losing values"):
        contacts.save_contact(c, contact, {second.index: ("", "")})
    assert len(c.session.calls) == 1


def test_extended_contact_fields_add_edit_remove_roundtrip():
    url = "https://contacts.icloud.com/book/one.vcf"
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, url)
    entries = [
        contacts.ContactEntry("Date", "2000-02-29", "Anniversary"),
        contacts.ContactEntry("Instant message", "xmpp:alex@example.test", "Work"),
        contacts.ContactEntry("Phonetic middle name", "Lee"),
        contacts.ContactEntry("Maiden name", "Former"),
    ]
    with pytest.raises(contacts.ContactsError, match="Confirm"):
        contacts.save_contact(c, contact, additions=entries)
    contacts.save_contact(c, contact, additions=entries, confirm_entry_changes=True)
    data = c.session.calls[-1][2]["data"]
    c2 = client(Response(200, data, {"ETag": '"v2"'}), Response(204))
    contact = contacts.load_contact(c2, url)
    fields = {f.kind: f for f in contact.fields}
    assert (fields["Date"].value, fields["Date"].label) == ("2000-02-29", "Anniversary")
    assert (fields["Instant message"].value, fields["Instant message"].label) == (
        "xmpp:alex@example.test", "Work")
    assert fields["Phonetic middle name"].value == "Lee"
    assert fields["Maiden name"].value == "Former"
    with pytest.raises(contacts.ContactsError, match="date"):
        contacts.save_contact(c2, contact, {fields["Date"].index: ("2001-02-29", "Anniversary")})
    contacts.save_contact(c2, contact, {
        fields["Date"].index: ("2004-02-29", "Personal"),
        fields["Instant message"].index: ("xmpp:new@example.test", "Personal"),
        fields["Phonetic middle name"].index: ("Li", ""),
        fields["Maiden name"].index: ("Old, Name", ""),
    })
    data = c2.session.calls[-1][2]["data"]
    assert b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n" in data
    assert b"X-PRIVATE-CUSTOM:untouched\\,value\r\n" in data
    c3 = client(Response(200, data, {"ETag": '"v3"'}), Response(204))
    contact = contacts.load_contact(c3, url)
    fields = {f.kind: f for f in contact.fields}
    assert (fields["Date"].value, fields["Date"].label) == ("2004-02-29", "Personal")
    assert (fields["Instant message"].value, fields["Instant message"].label) == (
        "xmpp:new@example.test", "Personal")
    assert fields["Phonetic middle name"].value == "Li"
    assert fields["Maiden name"].value == "Old, Name"
    contacts.save_contact(c3, contact, removals=[fields["Date"].index],
                          confirm_entry_changes=True)
    assert b"X-ABDATE" not in c3.session.calls[-1][2]["data"]


def test_add_organization_units_preserves_existing_structure_and_requires_confirmation():
    c = client(Response(200, CARD, {"ETag": '"v1"'}), Response(204))
    contact = contacts.load_contact(c, "https://contacts.icloud.com/book/one.vcf")
    organization = next(f for f in contact.fields if f.kind == "Organization")
    entries = [contacts.ContactEntry("Organization unit", "Engineering"),
               contacts.ContactEntry("Organization unit", "Accessibility")]
    with pytest.raises(contacts.ContactsError, match="Confirm"):
        contacts.save_contact(c, contact, additions=entries)
    contacts.save_contact(c, contact, {organization.index: ("New Co", "")},
                          additions=entries, confirm_entry_changes=True)
    data = c.session.calls[-1][2]["data"]
    assert contacts._parse_card(data).org.value == [
        "New Co", "Research", "Engineering", "Accessibility"]
    assert b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n" in data
    assert c.session.calls[-1][2]["headers"]["If-Match"] == '"v1"'


def test_organization_unit_addition_rejects_missing_or_unsupported_organization():
    url = "https://contacts.icloud.com/book/one.vcf"
    for replacement in (b"", b"ORG:Company;Unit1,Unit2\r\n",
                        b"ORG:Company;1;2;3;4;5;6;7;8;9\r\n"):
        raw = CARD.replace(b"ORG:Example Co;Research\r\n", replacement)
        c = client(Response(200, raw, {"ETag": '"v1"'}))
        contact = contacts.load_contact(c, url)
        with pytest.raises(contacts.ContactsError, match="organization"):
            contacts.save_contact(c, contact,
                                  additions=[contacts.ContactEntry("Organization unit", "New")],
                                  confirm_entry_changes=True)
        assert len(c.session.calls) == 1


# ------------------------------------------------ entry reordering (fix.md Part 13)
URL = "https://contacts.icloud.com/book/one.vcf"
ORDER_CARD = (
    b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Alex Example\r\nN:Example;Alex;;;\r\n"
    b"item1.EMAIL;type=INTERNET;type=WORK;type=pref:a@work.test\r\n"
    b"item1.X-ABLabel:_$!<Work>!$_\r\n"
    b"EMAIL;TYPE=INTERNET,HOME;X-FOO=bar:b@home.test\r\n"
    b"EMAIL;ENCODING=b:YUBiLnRlc3Q=\r\n"
    b"item3.EMAIL;type=INTERNET:c@other.test\r\n"
    b"NOTE:between\r\n"
    b"item3.X-ABLabel:custom\r\n"
    b"TEL;TYPE=WORK,pref:+15555550100\r\n"
    b"TEL;TYPE=CELL;X-SERVICE=sms:+15555550101\r\n"
    b"X-PRIVATE;X-PARAM=Keep:keep\\,me\r\nEND:VCARD\r\n"
)


def _order_contact(*responses, raw=ORDER_CARD):
    c = client(Response(200, raw, {"ETag": '"v1"'}), *responses)
    contact = contacts.load_contact(c, URL)
    emails = {f.value: f for f in contact.fields if f.kind == "Email"}
    phones = {f.value: f for f in contact.fields if f.kind == "Phone"}
    return c, contact, emails, phones


def _put(c):
    method, _url, kwargs = c.session.calls[-1]
    assert method == "PUT" and kwargs["headers"]["If-Match"] == '"v1"'
    return kwargs["data"]


def test_contact_fields_report_the_preferred_entry():
    _c, _contact, emails, phones = _order_contact()
    assert set(emails) == {"a@work.test", "b@home.test", "c@other.test"}  # ENCODING one hidden
    assert [emails[v].preferred for v in ("a@work.test", "b@home.test", "c@other.test")] == [
        True, False, False]
    assert phones["+15555550100"].preferred and not phones["+15555550101"].preferred
    assert phones["+15555550100"].label == "WORK"  # pref is not part of the label


def test_reorder_moves_label_pairs_and_pref_and_keeps_every_other_line():
    c, contact, emails, _ = _order_contact(Response(204))
    a, b, cc = (emails[v].index for v in ("a@work.test", "b@home.test", "c@other.test"))
    with pytest.raises(contacts.ContactsError, match="Confirm"):
        contacts.save_contact(c, contact, order={"Email": [cc, a, b]})
    assert len(c.session.calls) == 1
    contacts.save_contact(c, contact, order={"Email": [cc, a, b]}, confirm_entry_changes=True)
    assert _put(c) == (
        b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Alex Example\r\nN:Example;Alex;;;\r\n"
        # c takes a's slot and becomes the default; its label is not adjacent, so it stays.
        b"item3.EMAIL;TYPE=INTERNET,pref:c@other.test\r\n"
        # a moves together with its label line and loses only the pref token.
        b"item1.EMAIL;TYPE=INTERNET,WORK:a@work.test\r\n"
        b"item1.X-ABLabel:_$!<Work>!$_\r\n"
        # The entry this app cannot edit keeps its place.
        b"EMAIL;ENCODING=b:YUBiLnRlc3Q=\r\n"
        # b is untouched apart from its position: unknown params byte for byte.
        b"EMAIL;TYPE=INTERNET,HOME;X-FOO=bar:b@home.test\r\n"
        b"NOTE:between\r\n"
        b"item3.X-ABLabel:custom\r\n"
        b"TEL;TYPE=WORK,pref:+15555550100\r\n"
        b"TEL;TYPE=CELL;X-SERVICE=sms:+15555550101\r\n"
        b"X-PRIVATE;X-PARAM=Keep:keep\\,me\r\nEND:VCARD\r\n")
    c2 = client(Response(200, _put(c), {"ETag": '"v2"'}))
    reloaded = contacts.load_contact(c2, URL)
    assert [(f.value, f.label, f.preferred) for f in reloaded.fields if f.kind == "Email"] == [
        ("c@other.test", "custom", True), ("a@work.test", "Work", False),
        ("b@home.test", "HOME", False)]


def test_reorder_ungrouped_pref_entry_keeps_its_other_types_and_params():
    c, contact, _, phones = _order_contact(Response(204))
    work, cell = phones["+15555550100"].index, phones["+15555550101"].index
    contacts.save_contact(c, contact, order={"Phone": [cell, work]}, confirm_entry_changes=True)
    data = _put(c)
    assert data.count(b"\r\nTEL") == 2
    card = contacts._parse_card(data)
    first, second = card.contents["tel"]
    assert first.value == "+15555550101" and second.value == "+15555550100"
    assert first.params["TYPE"] == ["CELL", "pref"] and first.params["X-SERVICE"] == ["sms"]
    assert second.params["TYPE"] == ["WORK"]
    assert b"item1.EMAIL;type=INTERNET;type=WORK;type=pref:a@work.test\r\n" in data  # emails untouched
    assert data.index(b"TEL") > data.index(b"item3.X-ABLabel:custom")  # phones keep their slots


def test_reorder_applies_value_edits_by_old_index_then_moves():
    c, contact, emails, _ = _order_contact(Response(204))
    a, b, cc = (emails[v].index for v in ("a@work.test", "b@home.test", "c@other.test"))
    contacts.save_contact(c, contact, {a: ("a2@work.test", "Work")},
                          order={"Email": [a, cc, b]}, confirm_entry_changes=True)
    data = _put(c)
    card = contacts._parse_card(data)
    assert [x.value for x in card.contents["email"] if isinstance(x.value, str)] == [
        "a2@work.test", "c@other.test", "b@home.test"]
    # Default unchanged: pref stays where it was, nothing else rewritten.
    assert b"item1.EMAIL;TYPE=INTERNET,WORK,pref:a2@work.test\r\n" in data
    assert b"item3.EMAIL;type=INTERNET:c@other.test\r\n" in data


def test_reorder_places_additions_and_removals():
    c, contact, emails, _ = _order_contact(Response(204))
    a, b, cc = (emails[v].index for v in ("a@work.test", "b@home.test", "c@other.test"))
    additions = [contacts.ContactEntry("Phone", "+15555550199", "Other"),
                 contacts.ContactEntry("Email", "d@new.test", "Home"),
                 contacts.ContactEntry("Email", "e@new.test", "Other")]
    contacts.save_contact(c, contact, additions=additions, removals=[b],
                          order={"Email": [("new", 2), cc, a, ("new", 1)]},
                          confirm_entry_changes=True)
    data = _put(c)
    card = contacts._parse_card(data)
    emails_saved = [x for x in card.contents["email"] if isinstance(x.value, str)]
    assert [x.value for x in emails_saved] == [
        "e@new.test", "c@other.test", "a@work.test", "d@new.test"]
    assert "pref" in emails_saved[0].params["TYPE"]
    assert not any("PREF" in str(x.params).upper() for x in emails_saved[1:])
    assert b"b@home.test" not in data and b"EMAIL;ENCODING=b:YUBiLnRlc3Q=\r\n" in data
    # Each addition keeps its own end slot; the phone stays where it was added.
    tail = data[data.index(b"X-PRIVATE"):]
    assert tail.index(b"+15555550199") < tail.index(b"d@new.test")
    reloaded = contacts.load_contact(client(Response(200, data, {"ETag": '"v2"'})), URL)
    assert [(f.value, f.label) for f in reloaded.fields if f.kind == "Email"] == [
        ("e@new.test", "Other"), ("c@other.test", "custom"), ("a@work.test", "Work"),
        ("d@new.test", "Home")]


def test_reorder_conflict_saves_nothing():
    c, contact, emails, _ = _order_contact(Response(412))
    a, b, cc = (emails[v].index for v in ("a@work.test", "b@home.test", "c@other.test"))
    with pytest.raises(contacts.ContactsConflict):
        contacts.save_contact(c, contact, order={"Email": [b, a, cc]}, confirm_entry_changes=True)
    assert [call[0] for call in c.session.calls] == ["GET", "PUT"]
    assert c.session.calls[-1][2]["headers"]["If-Match"] == '"v1"'


@pytest.mark.parametrize("make_order", [
    lambda a, b, cc, tel, hidden: {"Email": [a, b]},                       # one missing
    lambda a, b, cc, tel, hidden: {"Email": [a, b, cc, cc]},               # duplicate
    lambda a, b, cc, tel, hidden: {"Email": [a, b, cc, ("new", 0)]},       # no such addition
    lambda a, b, cc, tel, hidden: {"Email": [a, b, tel]},                  # wrong kind
    lambda a, b, cc, tel, hidden: {"Email": [a, b, hidden]},               # not editable
    lambda a, b, cc, tel, hidden: {"Email": [a, b, cc + 1]},               # not an entry
    lambda a, b, cc, tel, hidden: {"Email": [a, b, ["new", 0]]},           # bad ref shape
    lambda a, b, cc, tel, hidden: {"Email": [a, b, True]},
    lambda a, b, cc, tel, hidden: {"Note": [a]},                           # unknown kind
    lambda a, b, cc, tel, hidden: {"Email": "a,b,c"},
])
def test_reorder_with_invalid_refs_is_refused_without_put(make_order):
    c, contact, emails, phones = _order_contact()
    a, b, cc = (emails[v].index for v in ("a@work.test", "b@home.test", "c@other.test"))
    hidden = 70  # the ENCODING=b email block
    assert hidden not in {f.index for f in contact.fields}
    order = make_order(a, b, cc, phones["+15555550100"].index, hidden)
    with pytest.raises(contacts.ContactsError, match="Reload the contact and try again"):
        contacts.save_contact(c, contact, order=order, confirm_entry_changes=True)
    assert len(c.session.calls) == 1


def test_reorder_refuses_removed_entry_and_shared_groups_and_hidden_pref():
    c, contact, emails, _ = _order_contact()
    a, b, cc = (emails[v].index for v in ("a@work.test", "b@home.test", "c@other.test"))
    with pytest.raises(contacts.ContactsError, match="Reload"):
        contacts.save_contact(c, contact, removals=[b], order={"Email": [cc, a, b]},
                              confirm_entry_changes=True)
    shared = ORDER_CARD.replace(b"item1.X-ABLabel", b"item1.X-OTHER:private\r\nitem1.X-ABLabel")
    c2, contact2, emails2, _ = _order_contact(raw=shared)
    a2, b2, c3 = (emails2[v].index for v in ("a@work.test", "b@home.test", "c@other.test"))
    with pytest.raises(contacts.ContactsError, match="shared"):
        contacts.save_contact(c2, contact2, order={"Email": [b2, a2, c3]},
                              confirm_entry_changes=True)
    hidden_pref = ORDER_CARD.replace(b"EMAIL;ENCODING=b:", b"EMAIL;ENCODING=b;TYPE=pref:")
    c4, contact4, emails4, _ = _order_contact(raw=hidden_pref)
    a4, b4, c5 = (emails4[v].index for v in ("a@work.test", "b@home.test", "c@other.test"))
    with pytest.raises(contacts.ContactsError, match="is the default in a way"):
        contacts.save_contact(c4, contact4, order={"Email": [b4, a4, c5]},
                              confirm_entry_changes=True)
    for session in (c, c2, c4):
        assert len(session.session.calls) == 1


# ---------------------------------------------------------------- Apple formats
# iCloud cards as Apple devices write them: a linked photo with a crop
# rectangle, VALUE=date birthdays and social profiles (December 2026).
APPLE_URL = "https://contacts.icloud.com/book/apple.vcf"
APPLE_CARD = (
    b"BEGIN:VCARD\r\nVERSION:3.0\r\nPRODID:-//Apple Inc.//iOS 18//EN\r\n"
    b"N:Example;Alex;;;\r\nFN:Alex Example\r\n"
    b"BDAY;value=date:1970-01-31\r\n"
    b"item1.X-ABDATE;X-APPLE-OMIT-YEAR=1604;VALUE=date:1604-02-29\r\n"
    b"item1.X-ABLabel:_$!<Anniversary>!$_\r\n"
    b"PHOTO;X-ABCROP-RECTANGLE=ABClipRect_1&0&0&320&320&FNZS4V==;"
    b"VALUE=uri:https://gateway.icloud.com/contacts/photo/1\r\n"
    b"X-SOCIALPROFILE;type=twitter;x-user=alexe:http://twitter.com/alexe\r\n"
    b"X-SOCIALPROFILE;type=linkedin;x-user=alex-e;x-userid=42;x-displayname=Alex E:"
    b"http://www.linkedin.com/in/alex-e\r\n"
    b"X-SOCIALPROFILE;type=facebook:http://facebook.com/alex.e\r\n"
    b"REV:2026-01-01T00:00:00Z\r\nUID:abc-123\r\n"
    b"X-IMAGETYPE:PHOTO\r\nX-IMAGEHASH:FNZS4V==\r\nX-PRIVATE-CUSTOM:kept\r\nEND:VCARD\r\n"
)


def _apple(*responses, raw=APPLE_CARD):
    c = client(Response(200, raw, {"ETag": '"v1"'}), *responses)
    contact = contacts.load_contact(c, APPLE_URL)
    return c, contact, {f.kind: f for f in contact.fields}


def _unfold(data):
    return data.replace(b"\r\n ", b"")


def _socials(contact):
    return [f for f in contact.fields if f.kind == "Social profile"]


def test_apple_photo_with_crop_rectangle_is_editable_and_replaced_cleanly():
    assert contacts.photo_status(APPLE_CARD)
    c, contact, _ = _apple(Response(204))
    contacts.save_contact(c, contact, photo=png_image(), confirm_photo_change=True)
    data = _put(c)
    assert data.count(b"PHOTO;") == 1 and b"X-ABCROP-RECTANGLE" not in data
    # Apple's hash described the old image; iCloud writes a fresh one.
    assert b"X-IMAGEHASH" not in data and b"X-IMAGETYPE" not in data
    assert b"X-PRIVATE-CUSTOM:kept\r\n" in data and b"BDAY;value=date:1970-01-31\r\n" in data


def test_apple_photo_removal_drops_photo_and_its_metadata_only():
    c, contact, _ = _apple(Response(204))
    contacts.save_contact(c, contact, remove_photo=True, confirm_photo_change=True)
    data = _put(c)
    assert b"PHOTO" not in data and b"X-IMAGEHASH" not in data
    assert b"X-SOCIALPROFILE;type=twitter;x-user=alexe:http://twitter.com/alexe\r\n" in data


def test_fetch_photo_downloads_linked_photo_from_icloud_only():
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 32 + b"\xff\xd9"
    c, contact, _ = _apple(Response(200, jpeg))
    assert contacts.fetch_photo(c, contact) == (jpeg, "jpg")
    method, url, _kwargs = c.session.calls[-1]
    assert (method, url) == ("GET", "https://gateway.icloud.com/contacts/photo/1")
    outside = APPLE_CARD.replace(b"gateway.icloud.com", b"photos.example.test")
    c, contact, _ = _apple(raw=outside)
    with pytest.raises(contacts.ContactsError, match="outside iCloud"):
        contacts.fetch_photo(c, contact)
    assert len(c.session.calls) == 1  # nothing was sent to the other host


def test_fetch_photo_decodes_embedded_photo_and_reports_missing_or_unknown():
    png = png_image()
    embedded = CARD.replace(b"YWJj", base64.b64encode(png)).replace(b"TYPE=JPEG", b"TYPE=PNG")
    c = client(Response(200, embedded, {"ETag": '"v1"'}))
    contact = contacts.load_contact(c, APPLE_URL)
    assert contacts.fetch_photo(c, contact) == (png, "png")
    assert len(c.session.calls) == 1
    c = client(Response(200, CARD, {"ETag": '"v1"'}))  # "abc" is no image
    with pytest.raises(contacts.ContactsError, match="unrecognized"):
        contacts.fetch_photo(c, contacts.load_contact(c, APPLE_URL))
    none = CARD.replace(b"PHOTO;ENCODING=b;TYPE=JPEG:YWJj\r\n", b"")
    c = client(Response(200, none, {"ETag": '"v1"'}))
    with pytest.raises(contacts.ContactsError, match="no photo"):
        contacts.fetch_photo(c, contacts.load_contact(c, APPLE_URL))


def test_apple_birthday_and_no_year_date_are_editable():
    c, contact, fields = _apple(Response(204))
    assert fields["Birthday"].value == "1970-01-31"
    assert fields["Date"].value == "02-29"  # no year: Apple's 1604 placeholder hidden
    contacts.save_contact(c, contact, {fields["Birthday"].index: ("03-15", ""),
                                       fields["Date"].index: ("2001-06-01", "Anniversary")})
    data = _put(c)
    assert b"BDAY;VALUE=date;X-APPLE-OMIT-YEAR=1604:1604-03-15\r\n" in data
    assert b"item1.X-ABDATE;VALUE=date:2001-06-01\r\n" in data
    c, contact, fields = _apple(Response(204), raw=data)
    assert fields["Birthday"].value == "03-15"
    contacts.save_contact(c, contact, {fields["Birthday"].index: ("1980-12-24", "")})
    assert b"BDAY;VALUE=date:1980-12-24\r\n" in _put(c)


@pytest.mark.parametrize("value", ["1970-02-30", "13-01", "1970/01/31", "Jan 31"])
def test_invalid_birthdays_are_refused(value):
    c, contact, fields = _apple()
    with pytest.raises(contacts.ContactsError, match="MM-DD"):
        contacts.save_contact(c, contact, {fields["Birthday"].index: (value, "")})
    assert len(c.session.calls) == 1


def test_social_profiles_load_with_service_and_user_name():
    _c, contact, _ = _apple()
    assert [(f.label, f.value) for f in _socials(contact)] == [
        ("X (Twitter)", "alexe"), ("LinkedIn", "alex-e"),
        ("Facebook", "http://facebook.com/alex.e")]
    assert not any(p.name.upper() == "X-SOCIALPROFILE" for p in contact.read_only)


def test_social_profile_edit_updates_user_url_and_drops_stale_account_ids():
    c, contact, _ = _apple(Response(204))
    twitter, linkedin, _facebook = _socials(contact)
    contacts.save_contact(c, contact, {twitter.index: ("alex_new", "X (Twitter)"),
                                       linkedin.index: ("alexander", "LinkedIn")})
    data = _unfold(_put(c))
    # Apple's own address form (http, host) is kept when only the name changes.
    assert b"X-SOCIALPROFILE;TYPE=twitter;X-USER=alex_new:http://twitter.com/alex_new\r\n" in data
    assert (b"X-SOCIALPROFILE;TYPE=linkedin;X-USER=alexander:"
            b"http://www.linkedin.com/in/alexander\r\n") in data
    assert b"x-userid" not in data.lower() and b"x-displayname" not in data.lower()


def test_social_profile_service_change_builds_new_address():
    c, contact, _ = _apple(Response(204))
    twitter = _socials(contact)[0]
    contacts.save_contact(c, contact, {twitter.index: ("alexe", "Instagram")})
    assert (b"X-SOCIALPROFILE;TYPE=instagram;X-USER=alexe:https://www.instagram.com/alexe\r\n"
            in _put(c))


def test_social_profile_known_only_by_address_needs_a_user_name_to_change_service():
    c, contact, _ = _apple()
    facebook = _socials(contact)[2]
    with pytest.raises(contacts.ContactsError, match="Instagram user name"):
        contacts.save_contact(c, contact, {facebook.index: (facebook.value, "Instagram")})
    assert len(c.session.calls) == 1


def test_social_profiles_can_be_added_removed_and_reordered():
    c, contact, _ = _apple(Response(204))
    twitter, linkedin, facebook = _socials(contact)
    contacts.save_contact(
        c, contact,
        additions=[contacts.ContactEntry("Social profile", "alex", "Mastodon"),
                   contacts.ContactEntry("Social profile", "@alexy", "Yelp")],
        removals=[facebook.index], confirm_entry_changes=True,
        order={"Social profile": [linkedin.index, ("new", 0), twitter.index, ("new", 1)]})
    data = _unfold(_put(c))
    assert b"facebook" not in data
    lines = [line for line in data.split(b"\r\n") if line.startswith(b"X-SOCIALPROFILE")]
    assert lines == [
        b"X-SOCIALPROFILE;type=linkedin;x-user=alex-e;x-userid=42;x-displayname=Alex E:"
        b"http://www.linkedin.com/in/alex-e",
        b"X-SOCIALPROFILE;TYPE=Mastodon;X-USER=alex:x-apple:alex",
        b"X-SOCIALPROFILE;type=twitter;x-user=alexe:http://twitter.com/alexe",
        b"X-SOCIALPROFILE;TYPE=yelp;X-USER=alexy:https://www.yelp.com/user_details?userid=alexy",
    ]


@pytest.mark.parametrize("name", ["two words", "a;b", "a:b", "", "a,b"])
def test_social_profile_user_names_with_vcard_separators_are_refused(name):
    c, contact, _ = _apple()
    with pytest.raises(contacts.ContactsError):
        contacts.save_contact(c, contact, {_socials(contact)[0].index: (name, "X (Twitter)")})
    assert len(c.session.calls) == 1


def test_social_profile_with_several_user_names_stays_read_only():
    raw = APPLE_CARD.replace(b"x-user=alexe:", b"x-user=alexe,other:")
    _c, contact, _ = _apple(raw=raw)
    assert len(_socials(contact)) == 2
    (prop,) = [p for p in contact.read_only if p.name.upper() == "X-SOCIALPROFILE"]
    assert not prop.technical and prop.value.startswith("X (Twitter): alexe, other")


def test_read_only_properties_are_described_and_bookkeeping_is_marked_technical():
    _c, contact, _ = _apple()
    described = {p.name.upper(): (p.value, p.technical) for p in contact.read_only}
    for name in ("VERSION", "PRODID", "REV", "UID", "PHOTO", "X-IMAGETYPE", "X-IMAGEHASH",
                 "X-ABLABEL"):
        assert described[name][1], name
    assert described["X-PRIVATE-CUSTOM"] == ("kept", False)


# ------------------------------------------- 2.1.0 review: Apple companions and pref
APPLE_ADDRESS_CARD = (
    b"BEGIN:VCARD\r\nVERSION:3.0\r\nN:Doe;Jane;;;\r\nFN:Jane Doe\r\n"
    b"item1.ADR;type=HOME;type=pref:;;1 Main St;Town;CA;95014;USA\r\nitem1.X-ABADR:us\r\n"
    b"item2.ADR;type=WORK:;;2 Work St;City;CA;95014;USA\r\nitem2.X-ABADR:us\r\n"
    b"item3.EMAIL;type=INTERNET:a@x.test\r\nitem4.EMAIL;type=INTERNET;type=pref:b@x.test\r\n"
    b"END:VCARD\r\n"
)


def test_reorder_apple_addresses_moves_their_x_abadr_line_with_them():
    # Apple writes every address with an item<n>.X-ABADR companion; reordering
    # such addresses used to fail as "shared or unsupported grouped data".
    c, contact, _, _ = _order_contact(Response(204), raw=APPLE_ADDRESS_CARD)
    blocks = sorted({f.index // 10 * 10 for f in contact.fields if f.kind.startswith("Address")})
    contacts.save_contact(c, contact, order={"Address": blocks[::-1]},
                          confirm_entry_changes=True)
    data = _put(c)
    work = data.index(b"item2.ADR")
    home = data.index(b"item1.ADR")
    assert work < home
    assert data.index(b"item2.X-ABADR:us") == data.index(b"\r\n", work) + 2
    assert data.index(b"item1.X-ABADR:us") == data.index(b"\r\n", home) + 2
    assert b"item2.ADR;TYPE=WORK,pref:" in data and b"item1.ADR;TYPE=HOME:" in data


def test_make_first_entry_default_moves_pref_from_a_later_entry():
    # TYPE=pref sits on the second email; keeping the order but asking for the
    # first to be the default must move pref (it used to be skipped).
    c, contact, emails, _ = _order_contact(Response(204), raw=APPLE_ADDRESS_CARD)
    a, b = emails["a@x.test"].index, emails["b@x.test"].index
    assert emails["b@x.test"].preferred and not emails["a@x.test"].preferred
    contacts.save_contact(c, contact, order={"Email": [a, b]}, confirm_entry_changes=True)
    data = _put(c)
    assert b"item3.EMAIL;TYPE=INTERNET,pref:a@x.test\r\n" in data
    assert b"item4.EMAIL;TYPE=INTERNET:b@x.test\r\n" in data


def test_order_ending_with_the_current_pref_entry_first_changes_nothing():
    c, contact, emails, _ = _order_contact(Response(204), raw=APPLE_ADDRESS_CARD)
    a, b = emails["a@x.test"].index, emails["b@x.test"].index
    contacts.save_contact(c, contact, order={"Email": [b, a]}, confirm_entry_changes=True)
    data = _put(c)
    assert b"item4.EMAIL;type=INTERNET;type=pref:b@x.test\r\n" in data
    assert b"item3.EMAIL;type=INTERNET:a@x.test\r\n" in data
    assert data.index(b"b@x.test") < data.index(b"a@x.test")
