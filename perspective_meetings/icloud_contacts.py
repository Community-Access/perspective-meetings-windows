"""Session-only CardDAV access. Never log credentials, cards or responses."""

import base64
import re
import struct
import threading
import zlib
import io
from dataclasses import dataclass, field
from datetime import date
from io import StringIO
from pathlib import Path
from urllib.parse import urljoin, urlparse
from uuid import uuid4
from xml.etree import ElementTree

from .icloud_calendar import ICloudError, _apple_url

ENDPOINT = "https://contacts.icloud.com/"
DAV = "{DAV:}"
CARD = "{urn:ietf:params:xml:ns:carddav}"
MAX_RESPONSE = 20 * 1024 * 1024
MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_PHOTO_DIMENSION = 4096
MAX_PHOTO_PIXELS = 16 * 1024 * 1024
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_ETAG = re.compile(r'"[\x21\x23-\x7e\x80-\xff]*"')
_EMAIL_LABEL_TYPES = {"HOME", "WORK", "SCHOOL", "CELL", "MOBILE", "OTHER", "IPHONE", "MAIN"}
_ADDRESS_PARTS = (
    ("Address PO box", "box"), ("Address extended", "extended"),
    ("Address street", "street"), ("Address city", "city"),
    ("Address region", "region"), ("Address postal code", "code"),
    ("Address country", "country"),
)
_NAME_PARTS = (
    ("Family name", "family"), ("Given name", "given"),
    ("Additional names", "additional"), ("Name prefix", "prefix"),
    ("Name suffix", "suffix"),
)
_ENTRY_NAMES = {"EMAIL", "TEL", "ADR", "URL", "IMPP", "X-ABDATE", "X-ABRELATEDNAMES"}
# Entry kinds that can be reordered, as ContactField/ContactEntry name them.
_ORDER_NAMES = {"Email": "EMAIL", "Phone": "TEL", "Address": "ADR", "URL": "URL",
                "Instant message": "IMPP", "Date": "X-ABDATE",
                "Related name": "X-ABRELATEDNAMES", "Social profile": "X-SOCIALPROFILE"}
# Apple marks the default email, phone and address with TYPE=pref.
_PREF_NAMES = {"EMAIL", "TEL", "ADR"}
_SIMPLE_NAMES = {
    "TITLE": "Job title", "ROLE": "Role", "NICKNAME": "Nickname", "NOTE": "Note",
    "ORG": "Organization",
    "BDAY": "Birthday", "X-PHONETIC-FIRST-NAME": "Phonetic given name",
    "X-PHONETIC-LAST-NAME": "Phonetic family name",
    "X-PHONETIC-MIDDLE-NAME": "Phonetic middle name", "X-MAIDEN-NAME": "Maiden name",
}
# Apple writes a birthday or date without a year as this placeholder leap year
# plus X-APPLE-OMIT-YEAR=1604; ContactField values show it as MM-DD.
_OMIT_YEAR = "1604"
# Social profiles: service key (TYPE) -> display name and profile URL template.
SOCIAL_SERVICES = {
    "twitter": ("X (Twitter)", "https://twitter.com/{}"),
    "facebook": ("Facebook", "https://www.facebook.com/{}"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com/in/{}"),
    "instagram": ("Instagram", "https://www.instagram.com/{}"),
    "flickr": ("Flickr", "https://www.flickr.com/photos/{}"),
    "myspace": ("Myspace", "https://myspace.com/{}"),
    "sinaweibo": ("Sina Weibo", "https://weibo.com/n/{}"),
    "tencentweibo": ("Tencent Weibo", "https://t.qq.com/{}"),
    "yelp": ("Yelp", "https://www.yelp.com/user_details?userid={}"),
    "gamecenter": ("Game Center", "x-apple:{}"),
}
_SOCIAL_PARAMS = {"TYPE", "X-USER", "X-USERID", "X-DISPLAYNAME", "X-BUNDLEIDENTIFIERS",
                  "X-TEAMIDENTIFIER"}
# Properties that only carry bookkeeping for Apple or this vCard; never shown.
_TECHNICAL_NAMES = {"VERSION", "PRODID", "REV", "UID", "PHOTO", "LOGO", "SOUND", "KEY",
                    "X-IMAGETYPE", "X-IMAGEHASH", "X-ABLABEL", "X-ABUID", "X-ABSHOWAS",
                    "X-ABADR", "CLASS", "SORT-STRING", "MAILER", "NAME", "PROFILE", "SOURCE"}
_PHOTO_METADATA = ("X-IMAGETYPE", "X-IMAGEHASH")
_PHOTO_TYPES = (  # (magic prefix, file extension)
    (b"\xff\xd8\xff", "jpg"), (_PNG_SIGNATURE, "png"), (b"GIF87a", "gif"), (b"GIF89a", "gif"),
)


class ContactsError(Exception):
    """A message safe to display without provider response contents."""


class ContactsConflict(ContactsError):
    """A contact changed or disappeared after it was loaded."""


@dataclass(frozen=True)
class AddressBook:
    name: str
    url: str


@dataclass(frozen=True)
class ContactSummary:
    name: str
    url: str
    emails: tuple[str, ...]


@dataclass(frozen=True)
class ContactField:
    index: int
    kind: str
    label: str
    value: str
    ordinal: int = 1
    preferred: bool = False  # TYPE=pref on an email, phone or address entry

    @property
    def entry_index(self):
        """Identify the underlying entry; address components share this index."""
        return self.index // 10


@dataclass(frozen=True)
class ContactEntry:
    """New field or entry. Name and Address values are component tuples.

    Kinds: Name, Organization, Organization unit, Note, Job title, Role, Nickname, Birthday,
    Phonetic given name, Phonetic family name, Phonetic middle name, Maiden name,
    Email, Phone, Address, URL, Instant message, Date, Related name.
    Address parts are PO box, extended, street, city, region, postal code, country.
    Name parts are family, given, additional, prefix, suffix.
    Email, Phone, Address, URL, Instant message, Date and Related name labels can
    be standard or custom. Other kinds use an empty label; dates are YYYY-MM-DD.
    """
    kind: str
    value: str | tuple[str, ...]
    label: str = ""


@dataclass(frozen=True)
class ContactProperty:
    """An unsupported property exposed for inspection, not editing.

    ``value`` is its readable text ("" when it has none); ``technical`` marks
    bookkeeping (version, UID, labels, photo metadata...) not worth showing.
    """
    name: str
    group: str
    raw: str = field(repr=False)
    value: str = ""
    technical: bool = False


@dataclass(frozen=True)
class Contact:
    name: str
    url: str
    etag: str
    fields: tuple[ContactField, ...]
    _raw: bytes = field(repr=False, compare=False)
    read_only: tuple[ContactProperty, ...] = ()


def _client_url(client, url):
    """Keep iCloud's original host policy; other DAV clients supply their own."""
    policy = getattr(client, "dav_policy", None)
    if policy is None:
        return _apple_url(url)
    from .dav_policy import DAVAddressError

    try:
        policy.validate(str(url))
    except DAVAddressError:
        raise ICloudError("The server returned an unsupported DAV address.") from None


def _request(client, url, method, body=None, headers=None):
    """Send only to validated Apple hosts, without DAV library response logging."""
    auth = client.auth
    if auth is None:
        username = getattr(client, "username", None)
        password = getattr(client, "password", None)
        if not username or not password:
            raise ContactsError("An Apple Account and app-specific password are required.")
        auth = (username, password)
    for _ in range(6):
        _client_url(client, url)
        proxies = {url.split(":", 1)[0]: client.proxy} if client.proxy else None
        response = client.session.request(
            method, url, data=body, headers=headers, auth=auth,
            timeout=client.timeout, verify=client.ssl_verify_cert, cert=client.ssl_cert,
            proxies=proxies, allow_redirects=False, stream=True,
        )
        try:
            if response.status_code in (301, 302, 307, 308) and method in ("GET", "PROPFIND", "REPORT"):
                location = response.headers.get("Location")
                if not location:
                    raise ContactsError("iCloud returned an invalid redirect.")
                url = urljoin(url, location)
                continue
            data = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                data.extend(chunk)
                if len(data) > MAX_RESPONSE:
                    raise ContactsError("The iCloud contacts response is too large.")
            return response.status_code, response.headers, bytes(data), url
        finally:
            response.close()
    raise ContactsError("iCloud redirected too many times.")


def _multistatus(client, url, method, body, depth):
    status, _, data, final_url = _request(
        client, url, method, body.encode("utf-8"),
        {"Depth": str(depth), "Content-Type": "application/xml; charset=utf-8"},
    )
    if status == 401:
        raise ContactsError(
            "iCloud did not accept the sign-in. Check the Apple Account email and "
            "app-specific password, then reconnect."
        )
    if status != 207:
        raise ContactsError(f"iCloud contacts request failed (HTTP {status}).")
    try:
        xml = data.decode("utf-8-sig")
    except UnicodeError:
        raise ContactsError("iCloud returned contacts data with unsupported encoding.") from None
    if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
        raise ContactsError("iCloud returned unsupported contacts data.")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        raise ContactsError("iCloud returned invalid contacts data.") from None
    if root.tag != DAV + "multistatus":
        raise ContactsError("iCloud returned invalid contacts data.")
    result = []
    for response in root.findall(DAV + "response"):
        href = response.findtext(DAV + "href")
        if not href:
            raise ContactsError("iCloud returned a contact without an address.")
        address = urljoin(final_url, href)
        _client_url(client, address)
        properties = {}
        for propstat in response.findall(DAV + "propstat"):
            status_text = propstat.findtext(DAV + "status", "")
            if not re.match(r"^HTTP/\S+\s+2\d\d(?:\s|$)", status_text):
                continue
            prop = propstat.find(DAV + "prop")
            if prop is not None:
                properties.update((item.tag, item) for item in prop)
        result.append((address, properties))
    return result


def _propfind(client, url, properties, depth=0):
    return _multistatus(
        client, url, "PROPFIND",
        '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
        f"<d:prop>{properties}</d:prop></d:propfind>", depth,
    )


def _property_href(rows, name, client=None):
    for base, properties in rows:
        prop = properties.get(name)
        href = prop.findtext(DAV + "href") if prop is not None else None
        if href:
            url = urljoin(base, href)
            _client_url(client, url)
            return url
    raise ContactsError("iCloud did not provide the contacts address book location.")


# Address-book home URL per account for this app session (fix.md P4). Only the
# URL is kept: no credentials, contacts or responses. Reusing it turns the three
# dependent PROPFINDs (principal -> home set -> books) into one.
_HOMES: dict[str, str] = {}
_HOMES_LOCK = threading.Lock()


def _account_key(client):
    username = getattr(client, "username", None)
    key = str(username).strip().casefold() if username else ""
    policy = getattr(client, "dav_policy", None)
    return f"{policy.endpoint}\n{key}" if policy is not None and key else key


def _find_home(client):
    policy = getattr(client, "dav_policy", None)
    endpoint = policy.endpoint if policy is not None else ENDPOINT
    principal = _property_href(
        _propfind(client, endpoint, "<d:current-user-principal/>"),
        DAV + "current-user-principal", client,
    )
    return _property_href(
        _propfind(client, principal, "<c:addressbook-home-set/>"),
        CARD + "addressbook-home-set", client,
    )


def discover_books(client, fresh=False):
    """List address books. ``fresh`` repeats full discovery instead of reusing
    this session's address-book home for the account."""
    key = _account_key(client)
    with _HOMES_LOCK:
        home = None if fresh or not key else _HOMES.get(key)
    rows = None
    if home is not None:
        try:
            rows = _propfind(client, home, "<d:displayname/><d:resourcetype/>", depth=1)
        except ContactsError:
            # The home moved or the request failed: rediscover from the start once.
            with _HOMES_LOCK:
                _HOMES.pop(key, None)
    if rows is None:
        home = _find_home(client)
        rows = _propfind(client, home, "<d:displayname/><d:resourcetype/>", depth=1)
        if key:
            with _HOMES_LOCK:
                _HOMES[key] = home
    books = []
    for url, properties in rows:
        resource_type = properties.get(DAV + "resourcetype")
        if resource_type is not None and resource_type.find(CARD + "addressbook") is not None:
            name = properties.get(DAV + "displayname")
            books.append(AddressBook(name.text if name is not None and name.text else
                                     "(Unnamed address book)", url))
    return books


def _require_vobject():
    try:
        import vobject
    except ImportError:
        raise ContactsError("iCloud contacts support is missing. Install the iCloud optional dependencies.") from None
    return vobject


def _parse_card(data):
    vobject = _require_vobject()
    try:
        text = data.decode("utf-8")
        card = vobject.readOne(text, validate=False, ignoreUnreadable=False)
        if card.name != "VCARD":
            raise ValueError
        return card
    except (UnicodeError, ValueError, TypeError, AttributeError, IndexError,
            StopIteration, vobject.base.VObjectError):
        raise ContactsError("This contact could not be read safely; use Apple Contacts.") from None


def _summary(card):
    name = str(card.fn.value).strip() if hasattr(card, "fn") else "(Unnamed contact)"
    emails = tuple(str(item.value).strip() for item in card.contents.get("email", [])
                   if isinstance(item.value, str) and str(item.value).strip())
    return name or "(Unnamed contact)", emails


def list_contacts(client, book):
    _require_vobject()
    result = []
    for url, text in _book_cards(client, book):
        try:
            name, emails = _summary(_parse_card(text.encode("utf-8")))
        except ContactsError:
            name, emails = "(Unsupported contact; open in Apple Contacts)", ()
        result.append(ContactSummary(name, url, emails))
    return result


def _book_cards(client, book):
    rows = _multistatus(
        client, book.url, "REPORT",
        '<c:addressbook-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
        "<d:prop><c:address-data/></d:prop></c:addressbook-query>", 1,
    )
    result = []
    for url, props in rows:
        data = props.get(CARD + "address-data")
        if data is None or data.text is None:
            raise ContactsError("iCloud returned an incomplete contact list.")
        result.append((url, data.text))
    return result


def backup_contacts(client, destination, cancelled=lambda: False):
    """Export all address books as vCards without parsing or changing properties."""
    books = discover_books(client)
    if not books:
        raise ContactsError("No iCloud address books were found; no backup was saved.")
    cards = []
    for book in books:
        if cancelled():
            raise ContactsError("Backup cancelled; no file was saved.")
        for _, text in _book_cards(client, book):
            lines = text.strip("\r\n").split("\n")
            lines = [line.rstrip("\r") for line in lines]
            if not lines or lines[0].upper() != "BEGIN:VCARD" or lines[-1].upper() != "END:VCARD":
                raise ContactsError("iCloud returned invalid contact data; no backup was saved.")
            cards.append(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    if cancelled():
        raise ContactsError("Backup cancelled; no file was saved.")
    path = Path(destination)
    created = False
    try:
        with path.open("xb") as stream:
            created = True
            for card in cards:
                stream.write(card)
    except FileExistsError:
        raise ContactsError("Choose a new backup file; existing files are not overwritten.") from None
    except OSError:
        if created:
            try:
                path.unlink()
            except OSError:
                raise ContactsError(
                    "Could not save the backup. A partial file may remain at the chosen location."
                ) from None
        raise ContactsError("Could not save the backup; check the chosen location.") from None
    return len(cards)


def _blocks(raw):
    text = raw.decode("utf-8")
    lines = text.splitlines(keepends=True)
    if not lines or any(not line.endswith(("\n", "\r")) for line in lines):
        raise ContactsError("This contact uses unsupported line endings.")
    blocks = []
    for line in lines:
        if line.startswith((" ", "\t")):
            if not blocks:
                raise ContactsError("This contact contains an invalid folded line.")
            blocks[-1] += line
        else:
            blocks.append(line)
    return blocks


def _photo_dimensions(data, image_type):
    if not isinstance(data, bytes) or not data or len(data) > MAX_PHOTO_BYTES:
        raise ContactsError("Choose a non-empty JPEG or PNG image no larger than 5 MiB.")
    if image_type == "PNG":
        if not data.startswith(_PNG_SIGNATURE):
            raise ContactsError("The selected file is not a valid PNG image.")
        offset = len(_PNG_SIGNATURE)
        width = height = 0
        seen_idat = seen_iend = False
        first = True
        while offset < len(data):
            if offset + 12 > len(data):
                raise ContactsError("The selected PNG image is incomplete.")
            length = int.from_bytes(data[offset:offset + 4], "big")
            end = offset + 12 + length
            if end > len(data):
                raise ContactsError("The selected PNG image is incomplete.")
            name = data[offset + 4:offset + 8]
            payload = data[offset + 8:offset + 8 + length]
            expected_crc = int.from_bytes(data[offset + 8 + length:end], "big")
            if zlib.crc32(name + payload) & 0xFFFFFFFF != expected_crc:
                raise ContactsError("The selected PNG image is damaged.")
            if first:
                if name != b"IHDR" or length != 13:
                    raise ContactsError("The selected PNG image has an unsupported structure.")
                width, height, depth, color, compression, filtering, interlace = struct.unpack(
                    ">IIBBBBB", payload)
                valid_depths = {
                    0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8),
                    4: (8, 16), 6: (8, 16),
                }
                if (depth not in valid_depths.get(color, ()) or compression != 0
                        or filtering != 0 or interlace not in (0, 1)):
                    raise ContactsError("The selected PNG image has an unsupported encoding.")
                first = False
            elif name == b"IHDR":
                raise ContactsError("The selected PNG image has an unsupported structure.")
            if name == b"IDAT":
                seen_idat = True
            if name == b"IEND":
                if length != 0 or end != len(data):
                    raise ContactsError("The selected PNG image has an unsupported ending.")
                seen_iend = True
                break
            offset = end
        if first or not seen_idat or not seen_iend:
            raise ContactsError("The selected PNG image is incomplete.")
    else:
        if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
            raise ContactsError("The selected file is not a valid JPEG image.")
        offset = 2
        width = height = 0
        sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                       0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
        while offset < len(data) - 2:
            if data[offset] != 0xFF:
                raise ContactsError("The selected JPEG image has an unsupported structure.")
            while offset < len(data) and data[offset] == 0xFF:
                offset += 1
            if offset >= len(data):
                break
            marker = data[offset]
            offset += 1
            if marker == 0xDA:
                if not width or not height:
                    raise ContactsError("The selected JPEG image is incomplete.")
                break
            if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
                continue
            if offset + 2 > len(data):
                raise ContactsError("The selected JPEG image is incomplete.")
            length = int.from_bytes(data[offset:offset + 2], "big")
            end = offset + length
            if length < 2 or end > len(data):
                raise ContactsError("The selected JPEG image is incomplete.")
            if marker in sof_markers:
                if length < 8 or width or height:
                    raise ContactsError("The selected JPEG image has an unsupported structure.")
                height, width = struct.unpack(">HH", data[offset + 3:offset + 7])
            offset = end
        if not width or not height:
            raise ContactsError("The selected JPEG image is incomplete.")
    if (not width or not height or width > MAX_PHOTO_DIMENSION
            or height > MAX_PHOTO_DIMENSION or width * height > MAX_PHOTO_PIXELS):
        raise ContactsError(
            f"Choose an image no larger than {MAX_PHOTO_DIMENSION} by "
            f"{MAX_PHOTO_DIMENSION} pixels or {MAX_PHOTO_PIXELS:,} total pixels."
        )
    return width, height


def validate_photo_image(data):
    """Validate bounded JPEG/PNG bytes and return (type, width, height)."""
    if not isinstance(data, bytes) or not data or len(data) > MAX_PHOTO_BYTES:
        raise ContactsError("Choose a non-empty JPEG or PNG image no larger than 5 MiB.")
    if data.startswith(_PNG_SIGNATURE):
        image_type = "PNG"
    elif data.startswith(b"\xff\xd8"):
        image_type = "JPEG"
    else:
        raise ContactsError("Choose a JPEG or PNG image.")
    width, height = _photo_dimensions(data, image_type)
    return image_type, width, height


def prepare_photo_image(data, filename=""):
    """Return bounded JPEG/PNG bytes, converting supported source formats when needed."""
    if not isinstance(data, bytes) or not data:
        raise ContactsError("Choose a non-empty image.")
    if data.startswith(_PNG_SIGNATURE) or data.startswith(b"\xff\xd8"):
        image_type, width, height = validate_photo_image(data)
        return data, image_type, width, height
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raise ContactsError(
            "This image format is not supported. Choose a JPEG or PNG image."
        ) from None
    try:
        try:
            # pi-heif decodes HEIC with libheif and libde265 only; it carries no
            # HEVC encoder (x265 is GPL-2.0, and nothing here encodes HEIC).
            from pi_heif import register_heif_opener
            register_heif_opener()
        except ImportError:
            pass
        source = Image.open(io.BytesIO(data))
        source.load()
        source = ImageOps.exif_transpose(source)
        width, height = source.size
        if not width or not height:
            raise ContactsError("The selected image is empty or damaged.")
        scale = min(1.0,
                    MAX_PHOTO_DIMENSION / max(width, height),
                    (MAX_PHOTO_PIXELS / (width * height)) ** 0.5)
        if scale < 1.0:
            width = max(1, int(width * scale))
            height = max(1, int(height * scale))
            source = source.resize((width, height), Image.Resampling.LANCZOS)
        converted = io.BytesIO()
        if source.mode in ("RGBA", "LA") or "transparency" in source.info:
            output = source.convert("RGBA")
            image_type = "PNG"
            output.save(converted, format="PNG", optimize=True)
        else:
            output = source.convert("RGB")
            image_type = "JPEG"
            output.save(converted, format="JPEG", quality=92, optimize=True)
        result = converted.getvalue()
    except ContactsError:
        raise
    except (OSError, ValueError, TypeError, SyntaxError):
        raise ContactsError(
            f"{filename or 'The selected file'} could not be decoded as a supported image."
        ) from None
    image_type, width, height = validate_photo_image(result)
    return result, image_type, width, height


def _validate_photo_property(item):
    if item.group:
        raise ContactsError("This contact photo uses an unsupported group; use Apple Contacts.")
    params = item.params
    if set(params) - {"ENCODING", "TYPE", "VALUE", "X-ABCROP-RECTANGLE"}:
        raise ContactsError("This contact photo has unsupported parameters; use Apple Contacts.")
    if any(not isinstance(value, list) or len(value) != 1
           or not isinstance(value[0], str) for value in params.values()):
        raise ContactsError("This contact photo has ambiguous parameters; use Apple Contacts.")
    encoding = params.get("ENCODING", [""])[0].casefold()
    value_type = params.get("VALUE", [""])[0].casefold()
    media_type = params.get("TYPE", [""])[0]
    if media_type and not re.fullmatch(r"[A-Za-z0-9-]+", media_type):
        raise ContactsError("This contact photo has an unsupported media type; use Apple Contacts.")
    if encoding:
        if (encoding != "b" or value_type or not isinstance(item.value, bytes)
                or not media_type):
            raise ContactsError("This contact photo uses an unsupported vCard encoding.")
    elif value_type not in ("", "uri") or not isinstance(item.value, str) or not item.value.strip():
        raise ContactsError("This contact photo uses an unsupported vCard encoding.")
    if isinstance(item.value, str) and any(
            ord(char) < 32 or ord(char) == 127 for char in item.value):
        raise ContactsError("This contact photo contains unsupported characters.")


def photo_status(raw):
    """Return whether a card has one safely replaceable/removable vCard 3 photo."""
    _, _, parsed, _, _ = _editable(raw)
    photos = [(index, item) for index, item in parsed.items()
              if item.name.upper() == "PHOTO"]
    if len(photos) > 1:
        raise ContactsError("This contact has multiple photos; use Apple Contacts to edit them.")
    if not photos:
        return False
    _validate_photo_property(photos[0][1])
    return True


def photo_file_type(data):
    """File extension for image bytes ("jpg", "png", "gif", "heic"), or "" if unknown."""
    for magic, extension in _PHOTO_TYPES:
        if data.startswith(magic):
            return extension
    if data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"mif1", b"msf1", b"heim", b"heis"):
        return "heic"
    return ""


def fetch_photo(client, contact):
    """Return (bytes, extension) of the contact's photo as stored on iCloud.

    Embedded photos are decoded locally; linked ones are downloaded from the
    Apple (icloud.com) address in the card, never from any other host.
    """
    _, _, parsed, _, _ = _editable(contact._raw)
    photos = [item for item in parsed.values() if item.name.upper() == "PHOTO"]
    if not photos:
        raise ContactsError("This contact has no photo to save.")
    if len(photos) > 1:
        raise ContactsError("This contact has several photos; use Apple Contacts to save them.")
    item = photos[0]
    if isinstance(item.value, bytes):
        data = item.value
    elif isinstance(item.value, str) and item.value.strip():
        url = item.value.strip()
        if url.startswith("data:"):
            try:
                data = base64.b64decode(url.split(",", 1)[1], validate=True)
            except (IndexError, ValueError):
                raise ContactsError("The contact photo could not be read.") from None
        else:
            try:
                _client_url(client, url)
            except ICloudError:
                raise ContactsError("The contact photo is stored outside iCloud; "
                                    "use Apple Contacts to save it.") from None
            status, _, data, _ = _request(client, url, "GET")
            if status == 404:
                raise ContactsError("iCloud no longer has this photo. Reload the contact.")
            if status != 200:
                raise ContactsError(f"Could not download the photo (HTTP {status}).")
    else:
        raise ContactsError("The contact photo could not be read.")
    if not data or len(data) > MAX_RESPONSE:
        raise ContactsError("The contact photo is empty or too large.")
    extension = photo_file_type(data)
    if not extension:
        raise ContactsError("The contact photo is in an unrecognized image format.")
    return data, extension


def _logical(block):
    lines = block.splitlines()
    return lines[0] + "".join(line[1:] for line in lines[1:])


def _unescaped_count(value, separator):
    escaped = False
    count = 0
    for char in value:
        if not escaped and char == separator:
            count += 1
        if not escaped and char == "\\":
            escaped = True
        else:
            escaped = False
    return count


def _validate_date(value, field="birthday"):
    """Accept YYYY-MM-DD, or MM-DD (also --MM-DD) for a date without a year."""
    try:
        if not isinstance(value, str):
            raise ValueError
        if re.fullmatch(r"(?:--)?\d{2}-\d{2}", value):
            # 1604 is a leap year, so February 29 is valid without a year.
            date.fromisoformat(f"{_OMIT_YEAR}-{value[-5:]}")
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            date.fromisoformat(value)
        else:
            raise ValueError
    except ValueError:
        raise ContactsError(
            f"Enter the {field} as YYYY-MM-DD, or MM-DD if the year is unknown.") from None


def _date_params_ok(item):
    """Dates may carry Apple's VALUE=date and X-APPLE-OMIT-YEAR; anything else is kept read-only."""
    for key, values in item.params.items():
        if key == "VALUE":
            if values != ["date"] and [str(v).casefold() for v in values] != ["date"]:
                return False
        elif key == "X-APPLE-OMIT-YEAR":
            if len(values) != 1 or not re.fullmatch(r"\d{4}", str(values[0])):
                return False
        elif key != "TYPE":
            return False
    return True


def _date_value(item):
    """The field value of a date: MM-DD when Apple marks the year as omitted."""
    value = item.value
    omit = item.params.get("X-APPLE-OMIT-YEAR")
    if isinstance(value, str) and omit and value[:4] == str(omit[0]) and len(value) == 10:
        return value[5:]
    return value


def _set_date(item, value):
    if len(value) in (5, 7):  # MM-DD or --MM-DD
        item.value = f"{_OMIT_YEAR}-{value[-5:]}"
        item.params["X-APPLE-OMIT-YEAR"] = [_OMIT_YEAR]
        if "VALUE" not in item.params:
            item.params["VALUE"] = ["date"]
    else:
        item.value = value
        item.params.pop("X-APPLE-OMIT-YEAR", None)


def social_service_name(key):
    """Display name for a social profile TYPE ("linkedin" -> "LinkedIn")."""
    key = str(key or "").strip()
    known = SOCIAL_SERVICES.get(key.casefold())
    return known[0] if known else key


def _social_key(service):
    service = " ".join(str(service or "").split())
    if service.casefold() in ("x", "twitter"):
        return "twitter"
    for key, (display, _template) in SOCIAL_SERVICES.items():
        if service.casefold() in (key, display.casefold()):
            return key
    return service


def _social_url(service_key, username, old_url="", old_username=""):
    from urllib.parse import quote

    if old_url and old_username and old_url.count(quote(old_username, safe="")) == 1:
        # Keep the address form Apple chose (http/https, host) when only the name changes.
        return old_url.replace(quote(old_username, safe=""), quote(username, safe=""))
    known = SOCIAL_SERVICES.get(service_key.casefold())
    template = known[1] if known else "x-apple:{}"
    return template.format(quote(username, safe=""))


def _social_problem(service, username):
    if not isinstance(service, str) or not service.strip() or not isinstance(username, str):
        return "Choose a social network for the profile."
    if any(c in service for c in ';:,"\\') or any(ord(c) < 32 or ord(c) == 127 for c in service):
        return "A social network name cannot contain ; : , quotes or control characters."
    name = username.strip()
    if not name:
        return "Enter the profile's user name."
    if any(c.isspace() or c in ';:,"\\' or ord(c) < 32 or ord(c) == 127 for c in name):
        return "A user name cannot contain spaces, ; : , quotes or control characters."
    return None


def _social_editable(item, labels):
    if item.name.upper() != "X-SOCIALPROFILE" or not isinstance(item.value, str):
        return False
    if set(item.params) - _SOCIAL_PARAMS:
        return False
    if any(not isinstance(v, list) or len(v) != 1 or not isinstance(v[0], str)
           for v in item.params.values()):
        return False  # a comma in a user name parses as several values: leave it alone
    return not (item.group and labels.get(item.group.lower()))


def _social_username(item):
    user = item.params.get("X-USER")
    return user[0] if user else item.value


def _set_social(item, service, username):
    """Point a social profile at ``username`` on ``service``; stale account IDs are dropped."""
    username = username.strip().lstrip("@") or username.strip()
    old_user = item.params.get("X-USER", [""])[0]
    old_key = item.params.get("TYPE", [""])[0]
    key = _social_key(service)
    same_service = key.casefold() == old_key.casefold()
    if not old_user and same_service and "X-USER" not in item.params and item.value == username:
        return  # unchanged URL-only profile
    url = _social_url(key, username, item.value if same_service else "",
                      old_user if same_service else "")
    if old_user != username or not same_service:
        for stale in ("X-USERID", "X-DISPLAYNAME"):
            item.params.pop(stale, None)
    item.params["TYPE"] = [key]
    item.params["X-USER"] = [username]
    item.value = url


def _serialize_nickname(item):
    value = (item.value.replace("\\", "\\\\").replace("\n", "\\n")
             .replace(";", "\\;").replace(",", "\\,"))
    output = StringIO()
    _require_vobject().base.foldOneLine(
        output, f"{item.group + '.' if item.group else ''}NICKNAME:{value}")
    return output.getvalue()


def _has_pref(item):
    if "PREF" in item.params:
        return True
    return any(str(value).upper() == "PREF" for value in item.params.get("TYPE", []))


def _set_pref(item, preferred):
    """Add or remove only the pref token; other TYPE values and params are kept."""
    types = [value for value in item.params.get("TYPE", []) if str(value).upper() != "PREF"]
    item.params.pop("PREF", None)
    if preferred:
        types.append("pref")
    if types:
        item.params["TYPE"] = types
    else:
        item.params.pop("TYPE", None)


def _label_value(label):
    standard = {name.lower(): name for name in (
        "Home", "Work", "School", "Other", "Spouse", "Partner", "Father",
        "Mother", "Parent", "Brother", "Sister", "Child", "Friend", "Assistant", "Manager",
    )}
    return f"_$!<{standard[label.lower()]}>!$_" if label.lower() in standard else label


def _structured_parts(item, parts):
    """Map all structured components into the ten available field slots.

    The first value of each component retains its historical slot. Additional
    values use spare slots; reject the entire property if any cannot be shown.
    """
    result = []
    extra = len(parts)
    for sub, (kind, attribute) in enumerate(parts):
        value = getattr(item.value, attribute, None)
        values = [value] if isinstance(value, str) else value
        if not isinstance(values, list) or not values or not all(
                isinstance(part, str) for part in values):
            return None
        for ordinal, part in enumerate(values, 1):
            slot = sub if ordinal == 1 else extra
            if ordinal > 1:
                extra += 1
            if slot >= 10:
                return None
            result.append((slot, kind, attribute, ordinal, part))
    return result


def _structured_values(item):
    def freeze(value):
        return tuple(value) if isinstance(value, list) else value

    if item.name.upper() == "ORG":
        return freeze(item.value)
    parts = _NAME_PARTS if item.name.upper() == "N" else _ADDRESS_PARTS
    return tuple(freeze(getattr(item.value, attr)) for _, attr in parts)


def _structured_roundtrip(name, expected, serialized):
    """Reject serialization that loses even empty structured list components."""
    card = _parse_card(("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:x\r\n" +
                        serialized + "END:VCARD\r\n").encode("utf-8"))
    other = card.contents[name.lower()][0]
    return expected == _structured_values(other)


def _editable(raw):
    vobject = _require_vobject()
    card = _parse_card(raw)
    versions = card.contents.get("version", [])
    if len(versions) != 1 or str(versions[0].value) != "3.0":
        raise ContactsError("This contact uses an unsupported vCard version; use Apple Contacts.")
    blocks = _blocks(raw)
    queues = {key: list(value) for key, value in card.contents.items()}
    parsed = {}
    raw_values = {}
    for block_index, block in enumerate(blocks):
        try:
            line = vobject.base.textLineToContentLine(_logical(block))
        except (ValueError, vobject.base.ParseError):
            raise ContactsError("This contact contains unsupported fields; use Apple Contacts.") from None
        key = line.name.lower()
        if key in ("begin", "end"):
            continue
        queue = queues.get(key, [])
        if not queue:
            raise ContactsError("This contact contains unsupported fields; use Apple Contacts.")
        item = queue.pop(0)
        if (item.group or "").lower() != (line.group or "").lower():
            raise ContactsError("This contact contains ambiguous grouped fields.")
        parsed[block_index] = item
        raw_values[block_index] = line.value
    if any(queues.values()):
        raise ContactsError("This contact contains unsupported fields; use Apple Contacts.")
    labels = {}
    for index, item in parsed.items():
        if item.name.upper() == "X-ABLABEL" and item.group:
            labels.setdefault(item.group.lower(), []).append((index, item))
    fields = []
    for index, item in parsed.items():
        name = item.name.upper()
        if name == "X-SOCIALPROFILE":
            if _social_editable(item, labels):
                fields.append(ContactField(
                    index * 10, "Social profile",
                    social_service_name(item.params.get("TYPE", [""])[0]),
                    _social_username(item)))
            continue
        dated = name in ("BDAY", "X-ABDATE") and _date_params_ok(item)
        if not dated and any(key in item.params for key in ("ENCODING", "CHARSET", "VALUE")):
            continue
        if name in ("BDAY", "X-ABDATE") and not dated:
            continue
        if ((name == "N" and _unescaped_count(raw_values[index], ";") > 4)
                or (name == "ADR" and _unescaped_count(raw_values[index], ";") > 6)
                or (name == "ORG" and _unescaped_count(raw_values[index], ",") > 0)):
            continue
        if name in ("FN", "EMAIL", "TEL", "ADR", "URL", "IMPP", "X-ABDATE",
                    "X-ABRELATEDNAMES") or (
                name in _SIMPLE_NAMES and name != "ORG"):
            if name == "NICKNAME" and (item.params or _unescaped_count(raw_values[index], ",") > 0):
                continue
            if name in ("BDAY", "X-ABDATE"):
                try:
                    _validate_date(_date_value(item), "date" if name == "X-ABDATE" else "birthday")
                except (ContactsError, TypeError):
                    continue
            label = ""
            if name in _ENTRY_NAMES:
                group_labels = labels.get((item.group or "").lower(), [])
                if len(group_labels) > 1:
                    continue
                if group_labels:
                    label = str(group_labels[0][1].value)
                    if label.startswith("_$!<") and label.endswith(">!$_"):
                        label = label[4:-4]
                else:
                    types = [x for x in item.params.get("TYPE", [])
                             if x.upper() not in ("INTERNET", "VOICE", "PREF")]
                    label = ", ".join(types)
            preferred = name in _PREF_NAMES and _has_pref(item)
            if name == "ADR":
                parts = _structured_parts(item, _ADDRESS_PARTS)
                # vobject discards a trailing empty list element. Do not edit
                # that property, even if another component appears usable.
                if (parts is not None and _unescaped_count(raw_values[index], ",")
                        == len(parts) - len(_ADDRESS_PARTS)):
                    for sub, kind, _, ordinal, value in parts:
                        fields.append(ContactField(index * 10 + sub, kind, label,
                                                   value, ordinal, preferred))
            elif isinstance(item.value, str):
                fields.append(ContactField(index * 10, {
                    "FN": "Display name", "EMAIL": "Email", "TEL": "Phone", "URL": "URL",
                    "IMPP": "Instant message", "X-ABDATE": "Date",
                    "X-ABRELATEDNAMES": "Related name", **_SIMPLE_NAMES,
                }[name], label, _date_value(item) if dated else item.value, 1, preferred))
        elif name == "N" and hasattr(item.value, "family"):
            parts = _structured_parts(item, _NAME_PARTS)
            if (parts is not None and _unescaped_count(raw_values[index], ",")
                    == len(parts) - len(_NAME_PARTS)):
                for sub, kind, _, ordinal, value in parts:
                    fields.append(ContactField(index * 10 + sub, kind, "", value, ordinal))
        elif name == "ORG" and isinstance(item.value, list):
            if len(item.value) <= 10 and all(isinstance(value, str) for value in item.value):
                for sub, value in enumerate(item.value):
                    fields.append(ContactField(index * 10 + sub,
                                               "Organization" if sub == 0 else "Organization unit",
                                               "", value, max(1, sub)))
    return card, blocks, parsed, labels, tuple(fields)


def load_contact(client, url):
    status, headers, raw, final_url = _request(client, url, "GET")
    if status != 200:
        raise ContactsError(f"Could not load the contact (HTTP {status}).")
    etag = headers.get("ETag", "")
    if not _ETAG.fullmatch(etag):
        raise ContactsError("iCloud did not provide a strong contact version; editing is blocked.")
    card, blocks, parsed, _, fields = _editable(raw)
    name, _ = _summary(card)
    editable_blocks = {item.entry_index for item in fields}
    def partially_editable(item):
        if item.name.upper() == "ORG":
            return (not isinstance(item.value, list) or len(item.value) > 10
                    or not all(isinstance(value, str) for value in item.value))
        return False

    read_only = tuple(_read_only_property(item, blocks[index], partially_editable(item))
                      for index, item in parsed.items()
                      if index not in editable_blocks or partially_editable(item))
    return Contact(name, final_url, etag, fields, raw, read_only)


def _read_only_property(item, raw, partial=False):
    name = item.name.upper()
    value = item.value
    if isinstance(value, list) and all(isinstance(part, str) for part in value):
        value = ", ".join(part for part in value if part.strip())
    elif not isinstance(value, str):
        # Structured values (an unusual name or address) read as their parts.
        value = " ".join(str(value).split()) if hasattr(value, "__dict__") else ""
    if name == "X-SOCIALPROFILE":
        user = item.params.get("X-USER")
        service = social_service_name(item.params.get("TYPE", [""])[0])
        value = (f"{service}: " if service else "") + (
            f"{', '.join(user)} ({value})" if user else value)
    technical = (partial or name in _TECHNICAL_NAMES or not value.strip()
                 or name.startswith(("X-ADDRESSBOOKSERVER-", "X-APPLE-", "X-ABCROP"))
                 or (name.startswith("X-AB") and name not in ("X-ABDATE", "X-ABRELATEDNAMES")))
    return ContactProperty(item.name, item.group or "", raw, value, technical)


def create_contact(client, book, given_name, family_name, email="", phone=""):
    """Create a basic vCard without risking replacement of an existing resource."""
    vobject = _require_vobject()
    values = (given_name, family_name, email, phone)
    if not all(isinstance(value, str) for value in values):
        raise ContactsError("Enter valid contact values.")
    if not (given_name.strip() or family_name.strip()):
        raise ContactsError("Enter a given name or family name.")
    if any(ord(char) < 32 or ord(char) == 127 for value in values for char in value):
        raise ContactsError("Contact values cannot contain control characters.")
    if email and ("@" not in email or any(char.isspace() for char in email)):
        raise ContactsError("Enter a valid email address.")
    if not isinstance(getattr(book, "url", None), str):
        raise ContactsError("Choose a valid iCloud address book.")

    book_url = book.url.rstrip("/") + "/"
    parts = urlparse(book_url)
    if parts.query or parts.fragment:
        raise ContactsError("The iCloud address book location is invalid.")
    uid = str(uuid4())
    target = urljoin(book_url, f"{uid}.vcf")
    target_parts = urlparse(target)
    if (target_parts.scheme != parts.scheme or target_parts.netloc != parts.netloc
            or target_parts.path.rsplit("/", 1)[0] + "/" != parts.path):
        raise ContactsError("Could not safely create a contact address.")
    try:
        _client_url(client, target)
    except ICloudError:
        raise ContactsError("The iCloud address book location is invalid.") from None

    full_name = " ".join(part.strip() for part in (given_name, family_name) if part.strip())
    card = vobject.readOne(
        "BEGIN:VCARD\r\nVERSION:3.0\r\nN:;;;;\r\nFN:New contact\r\nEND:VCARD\r\n"
    )
    card.n.value.given = given_name.strip()
    card.n.value.family = family_name.strip()
    card.fn.value = full_name
    card.add("uid").value = uid
    if email:
        card.add("email").value = email.strip()
    if phone:
        card.add("tel").value = phone.strip()
    raw = card.serialize().encode("utf-8")
    _editable(raw)
    status, _, _, _ = _request(
        client, target, "PUT", raw,
        {"Content-Type": "text/vcard; charset=utf-8", "If-None-Match": "*"},
    )
    if status in (409, 412):
        raise ContactsError("iCloud could not create the contact without replacing existing data.")
    if status not in (200, 201, 204):
        raise ContactsError(
            f"Could not create the contact (HTTP {status}). Check Apple Contacts before retrying."
        )
    return target


def delete_contact(client, contact):
    """Delete only the exact contact version reviewed by the user."""
    if not _ETAG.fullmatch(contact.etag):
        raise ContactsError("The contact version is invalid; reload it before deleting.")
    try:
        _client_url(client, contact.url)
    except ICloudError:
        raise ContactsError("The contact address is invalid; reload it before deleting.") from None
    status, _, _, _ = _request(
        client, contact.url, "DELETE", headers={"If-Match": contact.etag},
    )
    if status in (404, 412):
        raise ContactsConflict("This contact changed or was removed on iCloud. Reload it first.")
    if status not in (200, 204):
        raise ContactsError(
            f"Could not delete the contact (HTTP {status}). Check Apple Contacts before retrying."
        )


_RELOAD = "Reload the contact and try again."


def _order_plan(order, parsed, by_id, additions, removed_blocks):
    """Validate ``order``; return (plan, pref_blocks, pref_additions).

    plan maps kind -> refs, with existing entries as block indexes and
    additions as ("new", n). pref_blocks maps each editable block of a kind
    whose default changes to whether it should carry pref; pref_additions
    holds the additions index of a new default.
    """
    plan, pref_blocks, pref_additions = {}, {}, set()
    for kind, refs in order.items():
        name = _ORDER_NAMES.get(kind) if isinstance(kind, str) else None
        if name is None or not isinstance(refs, (list, tuple)):
            raise ContactsError(_RELOAD)
        existing = [index for index, item in sorted(parsed.items())
                    if item.name.upper() == name and index * 10 in by_id
                    and index not in removed_blocks]
        added = [("new", n) for n, entry in enumerate(additions)
                 if getattr(entry, "kind", None) == kind]
        wanted = []
        for ref in refs:
            if isinstance(ref, int) and not isinstance(ref, bool):
                if ref % 10:
                    raise ContactsError(_RELOAD)
                wanted.append(ref // 10)
            elif (isinstance(ref, tuple) and len(ref) == 2 and ref[0] == "new"
                  and isinstance(ref[1], int) and not isinstance(ref[1], bool)):
                wanted.append(("new", ref[1]))
            else:
                raise ContactsError(_RELOAD)
        expected = existing + added
        if len(wanted) != len(expected) or set(wanted) != set(expected):
            raise ContactsError(_RELOAD)
        plan[kind] = wanted
        if name not in _PREF_NAMES or not wanted:
            continue
        # The default only changes when the new first entry is not already the
        # card's sole TYPE=pref entry (with none marked, the first entry was it).
        marked = [index for index in existing if _has_pref(parsed[index])]
        if marked == [wanted[0]] or (not marked and wanted[0] == expected[0]):
            continue
        if any(item.name.upper() == name and index not in existing
               and index not in removed_blocks and _has_pref(item)
               for index, item in parsed.items()):
            raise ContactsError("Another entry of this kind is the default in a way this app "
                                "cannot change; use Apple Contacts to change the default.")
        for index in existing:
            pref_blocks[index] = index == wanted[0]
        if isinstance(wanted[0], tuple):
            pref_additions.add(wanted[0][1])
    return plan, pref_blocks, pref_additions


# Grouped lines that belong to one entry and move with it when it is reordered:
# its custom label and Apple's address-format companion.
_ENTRY_COMPANIONS = frozenset({"X-ABLABEL", "X-ABADR"})


def _place_order(plan, parsed, labels, blocks, removed_blocks, added_texts, added_positions):
    """Assign each reordered entry's text to a slot.

    Returns (placed, skipped): placed maps ("block", index) or ("added", n)
    to text; skipped holds label blocks that travel with their entry.
    """
    placed, skipped = {}, set()
    for wanted in plan.values():
        existing = sorted(ref for ref in wanted if not isinstance(ref, tuple))
        units = {}
        for index in existing:
            group = (parsed[index].group or "").lower()
            members = [index]
            following = index + 1
            while (group and following in parsed and following not in removed_blocks
                   and (parsed[following].group or "").lower() == group
                   and parsed[following].name.upper() in _ENTRY_COMPANIONS):
                members.append(following)
                following += 1
            units[index] = members
        additions = sorted(ref[1] for ref in wanted if isinstance(ref, tuple))
        slots = ([("block", index) for index in existing]
                 + [("added", added_positions[n]) for n in additions])
        for slot, ref in zip(slots, wanted):
            if isinstance(ref, tuple):
                placed[slot] = added_texts[added_positions[ref[1]]]
                continue
            if slot != ("block", ref):
                group = (parsed[ref].group or "").lower()
                if group:
                    # The group may hold only the entry, one label and Apple's
                    # companion lines (X-ABADR on addresses); anything else is shared.
                    others = [i for i, x in parsed.items()
                              if (x.group or "").lower() == group and i != ref
                              and x.name.upper() not in _ENTRY_COMPANIONS]
                    group_labels = labels.get(group, [])
                    if len(group_labels) > 1 or others:
                        raise ContactsError("This entry has shared or unsupported grouped data; "
                                            "use Apple Contacts.")
            placed[slot] = "".join(blocks[i] for i in units[ref])
        for members in units.values():
            skipped.update(members[1:])
    return placed, skipped


def save_contact(client, contact, changes=None, *, additions=(), removals=(),
                 confirm_entry_changes=False, photo=None, remove_photo=False,
                 confirm_photo_change=False, order=None):
    """Save edits with If-Match, preserving untouched raw properties.

    changes maps ContactField.index to (value, label). Address components share
    a label. additions contains ContactEntry objects; removals contains any
    ContactField.index belonging to each entry; removing Organization removes
    its units too. photo is bounded JPEG/PNG bytes; remove_photo removes the
    single existing PHOTO property. A UI must obtain confirmation before
    passing either confirmation flag.
    order maps an entry kind ("Email", "Phone", "Address", "URL", "Instant
    message", "Date", "Related name") to the new sequence of that kind's
    entries: the ContactField.index of each existing entry (an address's
    first component) or ("new", n) for additions[n]. It must list exactly the
    kind's editable, non-removed entries and additions. Each entry moves with
    the label lines that immediately follow it in its group; the kind's slots
    are the entries' original positions, then the additions' positions. Every
    other line keeps its text and position. For email, phone and address a
    new first entry gets TYPE=pref and the others of that kind lose it.
    Unsupported or shared groups are rejected instead of partially deleted.
    """
    vobject = _require_vobject()
    if not _ETAG.fullmatch(contact.etag):
        raise ContactsError("The contact version is invalid; reload it first.")
    _, blocks, parsed, labels, fields = _editable(contact._raw)
    by_id = {item.index: item for item in fields}
    if changes is None:
        changes = {}
    if order is None:
        order = {}
    if (not isinstance(changes, dict) or not isinstance(additions, (tuple, list))
            or not isinstance(removals, (tuple, list)) or not isinstance(order, dict)):
        raise ContactsError("Enter valid contact changes.")
    if (additions or removals or order) and confirm_entry_changes is not True:
        raise ContactsError("Confirm adding, removing or reordering contact entries before saving.")
    if not isinstance(remove_photo, bool):
        raise ContactsError("Enter a valid contact photo change.")
    if photo is not None and remove_photo:
        raise ContactsError("Choose either a replacement photo or photo removal.")
    photo_requested = photo is not None or remove_photo
    if photo_requested and confirm_photo_change is not True:
        raise ContactsError("Confirm replacing or removing the contact photo before saving.")
    if not photo_requested and confirm_photo_change:
        raise ContactsError("Choose a contact photo change before confirming it.")
    photo_type = None
    photo_index = None
    if photo is not None:
        photo_type, _, _ = validate_photo_image(photo)
    if photo_requested:
        photos = [(index, item) for index, item in parsed.items()
                  if item.name.upper() == "PHOTO"]
        if len(photos) > 1:
            raise ContactsError("This contact has multiple photos; use Apple Contacts to edit them.")
        if photos:
            photo_index, photo_item = photos[0]
            _validate_photo_property(photo_item)
        if remove_photo and photo_index is None:
            raise ContactsError("This contact does not have a removable photo.")
    if (not changes and not additions and not removals and not order
            and not photo_requested) or any(index not in by_id for index in changes):
        raise ContactsError("Select an editable contact field to change.")
    changed_blocks = set()
    label_changes = {}
    used_groups = {(item.group or "").lower() for item in parsed.values()}
    removed_blocks = set()
    if photo_requested and photo_index is not None:
        removed_blocks.add(photo_index)
    if photo_requested:
        # Apple's hash and type describe the old image; iCloud writes fresh ones.
        removed_blocks.update(index for index, item in parsed.items()
                              if item.name.upper() in _PHOTO_METADATA and not item.group)
    for index in removals:
        if not isinstance(index, int) or index not in by_id:
            raise ContactsError("Select an editable entry to remove.")
        block_index = index // 10
        item = parsed[block_index]
        if (item.name.upper() not in _ENTRY_NAMES | set(_SIMPLE_NAMES) | {"X-SOCIALPROFILE"}
                or block_index in removed_blocks):
            raise ContactsError("Select each removable field only once.")
        if item.name.upper() == "ORG" and (len(item.value) > 10 or
                not all(isinstance(value, str) for value in item.value)):
            raise ContactsError("This organization contains unsupported components.")
        if any(change_index // 10 == block_index for change_index in changes):
            raise ContactsError("An entry cannot be edited and removed together.")
        group = (item.group or "").lower()
        if group:
            members = [(i, x) for i, x in parsed.items() if (x.group or "").lower() == group]
            group_labels = labels.get(group, [])
            if (len(group_labels) > 1 or len(members) != 1 + len(group_labels)
                    or any(label_item.params for _, label_item in group_labels)):
                raise ContactsError("This entry has shared or unsupported grouped data; use Apple Contacts.")
            removed_blocks.update(i for i, _ in group_labels)
        removed_blocks.add(block_index)
    order_plan, pref_blocks, pref_additions = _order_plan(
        order, parsed, by_id, additions, removed_blocks)
    requested_labels = {}
    for index, pair in changes.items():
        if not isinstance(pair, tuple) or len(pair) != 2 or not all(isinstance(x, str) for x in pair):
            raise ContactsError("Enter a valid contact field and label.")
        original = by_id[index]
        if pair[1] != original.label:
            block_index = index // 10
            if block_index in requested_labels and requested_labels[block_index] != pair[1]:
                raise ContactsError("An entry cannot have conflicting labels.")
            requested_labels[block_index] = pair[1]
    for index, pair in changes.items():
        if not isinstance(pair, tuple) or len(pair) != 2 or not all(isinstance(x, str) for x in pair):
            raise ContactsError("Enter a valid contact field and label.")
        value, label = pair
        if any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in value + label):
            raise ContactsError("The contact field contains unsupported control characters.")
        original = by_id[index]
        block_index, sub = divmod(index, 10)
        item = parsed[block_index]
        if not value.strip() and original.kind in ("Display name", "Email", "Phone", "URL",
                                                   "Instant message", "Date", "Related name"):
            raise ContactsError("Display names, email addresses, phone numbers, URLs and related names cannot be empty.")
        if item.name.upper() in set(_SIMPLE_NAMES) - {"NOTE", "ORG"} and not value.strip():
            raise ContactsError("A field cannot be empty; confirm its removal instead.")
        if item.name.upper() == "X-SOCIALPROFILE":
            url_only = "X-USER" not in item.params and value == original.value
            # A profile known only by its address can still change service.
            problem = _social_problem(label, "x" if url_only else value)
            if problem:
                raise ContactsError(problem)
            if url_only:
                if _social_key(label).casefold() != item.params.get("TYPE", [""])[0].casefold():
                    raise ContactsError(f"Enter the {social_service_name(_social_key(label))} "
                                        "user name to move this profile to that service.")
            else:
                _set_social(item, label, value)
            changed_blocks.add(block_index)
            continue
        if item.name.upper() in ("BDAY", "X-ABDATE"):
            _validate_date(value, "date" if item.name.upper() == "X-ABDATE" else "birthday")
        if item.name.upper() not in _ENTRY_NAMES and label != original.label:
            raise ContactsError("Labels can only be changed on email, phone, address, URL and related name entries.")
        if item.name.upper() in ("N", "ADR"):
            parts = _structured_parts(item, _NAME_PARTS if item.name.upper() == "N" else _ADDRESS_PARTS)
            part = next((part for part in parts if part[0] == sub), None) if parts else None
            if part is None:
                raise ContactsError("This structured field cannot be edited safely.")
            _, _, attr, ordinal, _ = part
            existing = getattr(item.value, attr)
            if isinstance(existing, list):
                existing[ordinal - 1] = value
            else:
                setattr(item.value, attr, value)
        elif item.name.upper() == "ORG":
            item.value[sub] = value
        elif item.name.upper() in ("BDAY", "X-ABDATE"):
            _set_date(item, value)
        else:
            item.value = value
        changed_blocks.add(block_index)
        if label != original.label and block_index not in label_changes:
            if "\n" in label or "\t" in label or not label.strip():
                raise ContactsError("Enter a single-line label for the email or phone number.")
            group = (item.group or "").lower()
            if group:
                members = [x for x in parsed.values() if (x.group or "").lower() == group
                           and x.name.upper() != "X-ABLABEL"]
                if len(members) != 1 or len(labels.get(group, [])) > 1:
                    raise ContactsError("This label is shared by multiple fields; use Apple Contacts.")
            else:
                n = 1
                while f"item{n}" in used_groups:
                    n += 1
                item.group = f"item{n}"
                group = item.group.lower()
                used_groups.add(group)
            types = [x for x in item.params.get("TYPE", []) if x.upper() not in _EMAIL_LABEL_TYPES]
            if types:
                item.params["TYPE"] = types
            else:
                item.params.pop("TYPE", None)
            existing = labels.get(group, [])
            if existing:
                label_index, label_item = existing[0]
                if label_item.params or not isinstance(label_item.value, str):
                    raise ContactsError("This label contains unsupported data; use Apple Contacts.")
                label_item.value = _label_value(label)
                changed_blocks.add(label_index)
                label_changes[block_index] = None
            else:
                label_item = vobject.base.ContentLine("X-ABLABEL", {}, "", group=item.group)
                # Use vCard's text behavior to escape label values.
                template = vobject.readOne("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:x\r\n"
                                           "X-ABLABEL:x\r\nEND:VCARD\r\n")
                label_item.behavior = template.contents["x-ablabel"][0].behavior
                label_item.value = _label_value(label)
                label_changes[block_index] = label_item
    # Default changes only touch the pref token, after value and label edits.
    for index, preferred in pref_blocks.items():
        if _has_pref(parsed[index]) != preferred:
            _set_pref(parsed[index], preferred)
            changed_blocks.add(index)
    for index in changed_blocks:
        item = parsed[index]
        if item.name.upper() == "ADR" and not any(
                part[4].strip() for part in _structured_parts(item, _ADDRESS_PARTS)):
            raise ContactsError("An address cannot be empty; confirm its removal instead.")
    added_blocks = []
    added_positions = {}  # additions index -> added_blocks index
    added_simple = set()
    for position, entry in enumerate(additions):
        simple_kinds = {kind: name for name, kind in _SIMPLE_NAMES.items()}
        simple_kinds["Name"] = "N"
        if not isinstance(entry, ContactEntry) or entry.kind not in ("Email", "Phone", "Address", "URL",
                "Instant message", "Date", "Related name", "Organization unit", "Social profile",
                *simple_kinds):
            raise ContactsError("Enter a supported contact field.")
        if entry.kind == "Social profile":
            problem = _social_problem(entry.label, entry.value)
            if problem:
                raise ContactsError(problem)
            template = vobject.readOne("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:x\r\n"
                                       "X-SOCIALPROFILE;TYPE=x;X-USER=x:x\r\nEND:VCARD\r\n")
            new_item = template.contents["x-socialprofile"][0]
            new_item.params.pop("X-USER")
            new_item.params["TYPE"] = [""]
            _set_social(new_item, entry.label, entry.value)
            added_positions[position] = len(added_blocks)
            added_blocks.append(new_item.serialize())
            continue
        labeled = entry.kind in ("Email", "Phone", "Address", "URL", "Instant message", "Date", "Related name")
        if (not isinstance(entry.label, str) or
                (labeled and (not entry.label.strip() or any(
                    ord(c) < 32 or ord(c) == 127 for c in entry.label))) or
                (not labeled and entry.label)):
            raise ContactsError("Enter a valid label for the new field.")
        if not labeled and entry.kind != "Organization unit" and (entry.kind in added_simple or any(
                item.name.upper() == simple_kinds[entry.kind] for item in parsed.values())):
            raise ContactsError("This contact already has that field; edit it instead.")
        if not labeled and entry.kind != "Organization unit":
            added_simple.add(entry.kind)
        if entry.kind in ("Address", "Name"):
            expected = 7 if entry.kind == "Address" else 5
            if (not isinstance(entry.value, tuple) or len(entry.value) != expected
                    or not all(isinstance(value, str) for value in entry.value)
                    or not any(value.strip() for value in entry.value)):
                raise ContactsError(f"Enter {expected} name or address components, including at least one value.")
            values = entry.value
        else:
            if not isinstance(entry.value, str) or not entry.value.strip():
                raise ContactsError("Enter a nonempty field value.")
            values = (entry.value,)
        if entry.kind in ("Birthday", "Date"):
            _validate_date(entry.value, entry.kind.lower())
        if any(any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in value)
               for value in values):
            raise ContactsError("The contact field contains unsupported control characters.")
        if entry.kind == "Organization unit":
            organizations = [(index, item) for index, item in parsed.items()
                             if item.name.upper() == "ORG"]
            if len(organizations) != 1:
                raise ContactsError("Add an organization before adding a unit; only one organization is supported.")
            index, organization = organizations[0]
            if (index in removed_blocks or index * 10 not in by_id
                    or not isinstance(organization.value, list) or len(organization.value) >= 10):
                raise ContactsError("This organization cannot safely accept another unit.")
            organization.value.append(entry.value)
            changed_blocks.add(index)
            continue
        group = ""
        if labeled:
            n = 1
            while f"item{n}" in used_groups:
                n += 1
            group = f"item{n}"
            used_groups.add(group)
        name = {"Email": "EMAIL", "Phone": "TEL", "Address": "ADR", "URL": "URL",
                "Instant message": "IMPP", "Date": "X-ABDATE",
                "Related name": "X-ABRELATEDNAMES", **simple_kinds}[entry.kind]
        template = vobject.readOne(
            f"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:x\r\n{name}:"
            f"{';;;;;;' if name == 'ADR' else ';;;;' if name == 'N' else 'x'}\r\n"
            "X-ABLABEL:x\r\nEND:VCARD\r\n")
        new_item = template.contents[name.lower()][0]
        new_item.group = group or None
        if position in pref_additions:
            _set_pref(new_item, True)
        if name == "ADR":
            for (_, attr), value in zip(_ADDRESS_PARTS, values):
                setattr(new_item.value, attr, value)
        elif name == "N":
            for attr, value in zip(("family", "given", "additional", "prefix", "suffix"), values):
                setattr(new_item.value, attr, value)
        elif name == "ORG":
            new_item.value = [values[0]]
        elif name in ("BDAY", "X-ABDATE"):
            _set_date(new_item, values[0])
        else:
            new_item.value = values[0]
        serialized = _serialize_nickname(new_item) if name == "NICKNAME" else new_item.serialize()
        if labeled:
            new_label = template.contents["x-ablabel"][0]
            new_label.group = group
            new_label.value = _label_value(entry.label)
            serialized += new_label.serialize()
        added_positions[position] = len(added_blocks)
        added_blocks.append(serialized)
    if photo is not None:
        encoded = base64.b64encode(photo).decode("ascii")
        output = StringIO()
        vobject.base.foldOneLine(
            output, f"PHOTO;ENCODING=b;TYPE={photo_type}:{encoded}")
        added_blocks.append(output.getvalue())
    for index in sorted(changed_blocks):
        newline = "\r\n" if blocks[index].endswith("\r\n") else "\n"
        item = parsed[index]
        expected = (_structured_values(item) if item.name.upper() in ("N", "ADR", "ORG") else None)
        serialized = _serialize_nickname(item) if item.name.upper() == "NICKNAME" else item.serialize()
        if expected is not None and not _structured_roundtrip(item.name, expected, serialized):
            raise ContactsError("This structured change cannot be saved without losing values; use Apple Contacts.")
        blocks[index] = serialized.replace("\r\n", newline)
        if label_changes.get(index) is not None:
            blocks[index] += label_changes[index].serialize().replace("\r\n", newline)
    end_indices = [i for i, block in enumerate(blocks) if _logical(block).upper() == "END:VCARD"]
    if len(end_indices) != 1:
        raise ContactsError("This contact has an invalid ending.")
    end_index = end_indices[0]
    newline = "\r\n" if blocks[end_index].endswith("\r\n") else "\n"
    # Each added block stays separate so reordering can give it its own slot.
    added_texts = [block.replace("\r\n", newline) for block in added_blocks]
    placed, skipped = _place_order(order_plan, parsed, labels, blocks, removed_blocks,
                                   added_texts, added_positions)
    pieces = []
    for index, block in enumerate(blocks):
        if index in removed_blocks or index in skipped:
            continue
        if index == end_index:
            pieces += [placed.get(("added", position), text)
                       for position, text in enumerate(added_texts)]
        pieces.append(placed.get(("block", index), block))
    updated = "".join(pieces).encode("utf-8")
    _editable(updated)
    status, _, _, _ = _request(
        client, contact.url, "PUT", updated,
        {"Content-Type": "text/vcard; charset=utf-8", "If-Match": contact.etag},
    )
    if status in (404, 412):
        raise ContactsConflict("This contact changed or was removed on iCloud. Reload it before saving.")
    if status not in (200, 201, 204):
        raise ContactsError(f"Could not save the contact (HTTP {status}). Check Apple Contacts before retrying.")
