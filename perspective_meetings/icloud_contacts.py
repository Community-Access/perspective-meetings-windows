"""Session-only CardDAV access. Never log credentials, cards or responses."""

import re
from dataclasses import dataclass, field
from datetime import date
from io import StringIO
from pathlib import Path
from urllib.parse import urljoin
from xml.etree import ElementTree

from .icloud_calendar import _apple_url

ENDPOINT = "https://contacts.icloud.com/"
DAV = "{DAV:}"
CARD = "{urn:ietf:params:xml:ns:carddav}"
MAX_RESPONSE = 20 * 1024 * 1024
_ETAG = re.compile(r'"[\x21\x23-\x7e\x80-\xff]*"')
_EMAIL_LABEL_TYPES = {"HOME", "WORK", "SCHOOL", "CELL", "MOBILE", "OTHER", "IPHONE", "MAIN"}
_ADDRESS_PARTS = (
    ("Address PO box", "box"), ("Address extended", "extended"),
    ("Address street", "street"), ("Address city", "city"),
    ("Address region", "region"), ("Address postal code", "code"),
    ("Address country", "country"),
)
_ENTRY_NAMES = {"EMAIL", "TEL", "ADR", "URL", "X-ABRELATEDNAMES"}
_SIMPLE_NAMES = {
    "TITLE": "Job title", "ROLE": "Role", "NICKNAME": "Nickname", "NOTE": "Note",
    "ORG": "Organization",
    "BDAY": "Birthday", "X-PHONETIC-FIRST-NAME": "Phonetic given name",
    "X-PHONETIC-LAST-NAME": "Phonetic family name",
}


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

    @property
    def entry_index(self):
        """Identify the underlying entry; address components share this index."""
        return self.index // 10


@dataclass(frozen=True)
class ContactEntry:
    """New field or entry. Name and Address values are component tuples.

    Kinds: Name, Organization, Note, Job title, Role, Nickname, Birthday,
    Phonetic given name, Phonetic family name, Email, Phone, Address, URL,
    Related name.
    Address parts are PO box, extended, street, city, region, postal code, country.
    Name parts are family, given, additional, prefix, suffix.
    Email, Phone, Address, URL and Related name labels can be standard or custom.
    Other kinds use an empty label; Birthday is an ISO YYYY-MM-DD date.
    """
    kind: str
    value: str | tuple[str, ...]
    label: str = ""


@dataclass(frozen=True)
class ContactProperty:
    """An unsupported property exposed for inspection, not editing."""
    name: str
    group: str
    raw: str = field(repr=False)


@dataclass(frozen=True)
class Contact:
    name: str
    url: str
    etag: str
    fields: tuple[ContactField, ...]
    _raw: bytes = field(repr=False, compare=False)
    read_only: tuple[ContactProperty, ...] = ()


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
        _apple_url(url)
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
        _apple_url(address)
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


def _property_href(rows, name):
    for base, properties in rows:
        prop = properties.get(name)
        href = prop.findtext(DAV + "href") if prop is not None else None
        if href:
            url = urljoin(base, href)
            _apple_url(url)
            return url
    raise ContactsError("iCloud did not provide the contacts address book location.")


def discover_books(client):
    principal = _property_href(
        _propfind(client, ENDPOINT, "<d:current-user-principal/>"),
        DAV + "current-user-principal",
    )
    home = _property_href(
        _propfind(client, principal, "<c:addressbook-home-set/>"),
        CARD + "addressbook-home-set",
    )
    rows = _propfind(client, home, "<d:displayname/><d:resourcetype/>", depth=1)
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


def _validate_date(value):
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        date.fromisoformat(value)
    except ValueError:
        raise ContactsError("Enter a birthday as a valid YYYY-MM-DD date.") from None


def _serialize_nickname(item):
    value = (item.value.replace("\\", "\\\\").replace("\n", "\\n")
             .replace(";", "\\;").replace(",", "\\,"))
    output = StringIO()
    _require_vobject().base.foldOneLine(
        output, f"{item.group + '.' if item.group else ''}NICKNAME:{value}")
    return output.getvalue()


def _label_value(label):
    standard = {name.lower(): name for name in (
        "Home", "Work", "School", "Other", "Spouse", "Partner", "Father",
        "Mother", "Parent", "Brother", "Sister", "Child", "Friend", "Assistant", "Manager",
    )}
    return f"_$!<{standard[label.lower()]}>!$_" if label.lower() in standard else label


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
        if any(key in item.params for key in ("ENCODING", "CHARSET", "VALUE")):
            continue
        if ((name == "N" and _unescaped_count(raw_values[index], ";") > 4)
                or (name == "ADR" and _unescaped_count(raw_values[index], ";") > 6)
                or (name == "ORG" and _unescaped_count(raw_values[index], ",") > 0)):
            continue
        if name in ("FN", "EMAIL", "TEL", "ADR", "URL", "X-ABRELATEDNAMES") or (
                name in _SIMPLE_NAMES and name != "ORG"):
            if name == "NICKNAME" and (item.params or _unescaped_count(raw_values[index], ",") > 0):
                continue
            if name == "BDAY":
                try:
                    _validate_date(item.value)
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
            if name == "ADR":
                if all(isinstance(getattr(item.value, attr, None), str)
                       for _, attr in _ADDRESS_PARTS):
                    for sub, (kind, attr) in enumerate(_ADDRESS_PARTS):
                        fields.append(ContactField(index * 10 + sub, kind, label,
                                                   getattr(item.value, attr)))
            elif isinstance(item.value, str):
                fields.append(ContactField(index * 10, {
                    "FN": "Display name", "EMAIL": "Email", "TEL": "Phone", "URL": "URL",
                    "X-ABRELATEDNAMES": "Related name", **_SIMPLE_NAMES,
                }[name], label, item.value))
        elif name == "N" and hasattr(item.value, "family"):
            for sub, (kind, attribute) in enumerate((
                ("Family name", "family"), ("Given name", "given"),
                ("Additional names", "additional"), ("Name prefix", "prefix"),
                ("Name suffix", "suffix"),
            )):
                value = getattr(item.value, attribute)
                if isinstance(value, str):
                    fields.append(ContactField(index * 10 + sub, kind, "", value))
        elif name == "ORG" and isinstance(item.value, list):
            for sub, value in enumerate(item.value[:10]):
                if isinstance(value, str):
                    fields.append(ContactField(index * 10 + sub,
                                               "Organization" if sub == 0 else "Organization unit",
                                               "", value))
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
        if item.name.upper() == "N":
            return not all(isinstance(getattr(item.value, attr, None), str)
                           for attr in ("family", "given", "additional", "prefix", "suffix"))
        return False

    read_only = tuple(ContactProperty(item.name, item.group or "", blocks[index])
                      for index, item in parsed.items()
                      if index not in editable_blocks or partially_editable(item))
    return Contact(name, final_url, etag, fields, raw, read_only)


def save_contact(client, contact, changes=None, *, additions=(), removals=(),
                 confirm_entry_changes=False):
    """Save edits with If-Match, preserving untouched raw properties.

    changes maps ContactField.index to (value, label). Address components share
    a label. additions contains ContactEntry objects; removals contains any
    ContactField.index belonging to each entry; removing Organization removes
    its units too. Name and display name cannot be removed. A UI must obtain confirmation
    before passing confirm_entry_changes=True for additions or removals.
    Unsupported or shared groups are rejected instead of partially deleted.
    """
    vobject = _require_vobject()
    if not _ETAG.fullmatch(contact.etag):
        raise ContactsError("The contact version is invalid; reload it first.")
    _, blocks, parsed, labels, fields = _editable(contact._raw)
    by_id = {item.index: item for item in fields}
    if changes is None:
        changes = {}
    if not isinstance(changes, dict) or not isinstance(additions, (tuple, list)) or not isinstance(removals, (tuple, list)):
        raise ContactsError("Enter valid contact changes.")
    if (additions or removals) and confirm_entry_changes is not True:
        raise ContactsError("Confirm adding or removing contact entries before saving.")
    if (not changes and not additions and not removals) or any(index not in by_id for index in changes):
        raise ContactsError("Select an editable contact field to change.")
    changed_blocks = set()
    label_changes = {}
    used_groups = {(item.group or "").lower() for item in parsed.values()}
    removed_blocks = set()
    for index in removals:
        if not isinstance(index, int) or index not in by_id:
            raise ContactsError("Select an editable entry to remove.")
        block_index = index // 10
        item = parsed[block_index]
        if item.name.upper() not in _ENTRY_NAMES | set(_SIMPLE_NAMES) or block_index in removed_blocks:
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
        if not value.strip() and original.kind in ("Display name", "Email", "Phone", "URL", "Related name"):
            raise ContactsError("Display names, email addresses, phone numbers, URLs and related names cannot be empty.")
        if item.name.upper() in set(_SIMPLE_NAMES) - {"NOTE", "ORG"} and not value.strip():
            raise ContactsError("A field cannot be empty; confirm its removal instead.")
        if item.name.upper() == "BDAY":
            _validate_date(value)
        if item.name.upper() not in _ENTRY_NAMES and label != original.label:
            raise ContactsError("Labels can only be changed on email, phone, address, URL and related name entries.")
        if item.name.upper() == "N":
            setattr(item.value, ("family", "given", "additional", "prefix", "suffix")[sub], value)
        elif item.name.upper() == "ORG":
            item.value[sub] = value
        elif item.name.upper() == "ADR":
            setattr(item.value, _ADDRESS_PARTS[sub][1], value)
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
    for index in changed_blocks:
        item = parsed[index]
        if item.name.upper() == "ADR" and not any(
                getattr(item.value, attr).strip() for _, attr in _ADDRESS_PARTS):
            raise ContactsError("An address cannot be empty; confirm its removal instead.")
    added_blocks = []
    added_simple = set()
    for entry in additions:
        simple_kinds = {kind: name for name, kind in _SIMPLE_NAMES.items()}
        simple_kinds["Name"] = "N"
        if not isinstance(entry, ContactEntry) or entry.kind not in ("Email", "Phone", "Address", "URL", "Related name", *simple_kinds):
            raise ContactsError("Enter a supported contact field.")
        labeled = entry.kind in ("Email", "Phone", "Address", "URL", "Related name")
        if (not isinstance(entry.label, str) or
                (labeled and (not entry.label.strip() or any(
                    ord(c) < 32 or ord(c) == 127 for c in entry.label))) or
                (not labeled and entry.label)):
            raise ContactsError("Enter a valid label for the new field.")
        if not labeled and (entry.kind in added_simple or any(
                item.name.upper() == simple_kinds[entry.kind] for item in parsed.values())):
            raise ContactsError("This contact already has that field; edit it instead.")
        if not labeled:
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
        if entry.kind == "Birthday":
            _validate_date(entry.value)
        if any(any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in value)
               for value in values):
            raise ContactsError("The contact field contains unsupported control characters.")
        group = ""
        if labeled:
            n = 1
            while f"item{n}" in used_groups:
                n += 1
            group = f"item{n}"
            used_groups.add(group)
        name = {"Email": "EMAIL", "Phone": "TEL", "Address": "ADR", "URL": "URL",
                "Related name": "X-ABRELATEDNAMES", **simple_kinds}[entry.kind]
        template = vobject.readOne(
            f"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:x\r\n{name}:"
            f"{';;;;;;' if name == 'ADR' else ';;;;' if name == 'N' else 'x'}\r\n"
            "X-ABLABEL:x\r\nEND:VCARD\r\n")
        new_item = template.contents[name.lower()][0]
        new_item.group = group or None
        if name == "ADR":
            for (_, attr), value in zip(_ADDRESS_PARTS, values):
                setattr(new_item.value, attr, value)
        elif name == "N":
            for attr, value in zip(("family", "given", "additional", "prefix", "suffix"), values):
                setattr(new_item.value, attr, value)
        elif name == "ORG":
            new_item.value = [values[0]]
        else:
            new_item.value = values[0]
        serialized = _serialize_nickname(new_item) if name == "NICKNAME" else new_item.serialize()
        if labeled:
            new_label = template.contents["x-ablabel"][0]
            new_label.group = group
            new_label.value = _label_value(entry.label)
            serialized += new_label.serialize()
        added_blocks.append(serialized)
    for index in sorted(changed_blocks):
        newline = "\r\n" if blocks[index].endswith("\r\n") else "\n"
        item = parsed[index]
        serialized = _serialize_nickname(item) if item.name.upper() == "NICKNAME" else item.serialize()
        blocks[index] = serialized.replace("\r\n", newline)
        if label_changes.get(index) is not None:
            blocks[index] += label_changes[index].serialize().replace("\r\n", newline)
    end_indices = [i for i, block in enumerate(blocks) if _logical(block).upper() == "END:VCARD"]
    if len(end_indices) != 1:
        raise ContactsError("This contact has an invalid ending.")
    end_index = end_indices[0]
    newline = "\r\n" if blocks[end_index].endswith("\r\n") else "\n"
    blocks[end_index] = "".join(block.replace("\r\n", newline) for block in added_blocks) + blocks[end_index]
    updated = "".join(block for index, block in enumerate(blocks) if index not in removed_blocks).encode("utf-8")
    _editable(updated)
    status, _, _, _ = _request(
        client, contact.url, "PUT", updated,
        {"Content-Type": "text/vcard; charset=utf-8", "If-Match": contact.etag},
    )
    if status in (404, 412):
        raise ContactsConflict("This contact changed or was removed on iCloud. Reload it before saving.")
    if status not in (200, 201, 204):
        raise ContactsError(f"Could not save the contact (HTTP {status}). Check Apple Contacts before retrying.")
