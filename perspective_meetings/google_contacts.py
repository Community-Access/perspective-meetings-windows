"""Bounded, explicit Google People API contact operations; never log contact data."""

import base64
import calendar
import copy
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from .google_auth import GoogleAuthError, _NoRedirect

BASE = "https://people.googleapis.com/v1"
FIELDS = "names,emailAddresses,phoneNumbers,metadata"
LIMIT = 4 * 1024 * 1024
PHOTO_LIMIT = 2 * 1024 * 1024

# The date properties use Google's structured Date; other editable properties are strings.
EDITABLE = {
    "names": ("givenName", "middleName", "familyName", "honorificPrefix",
              "honorificSuffix", "unstructuredName", "phoneticFullName",
              "phoneticGivenName", "phoneticMiddleName", "phoneticFamilyName",
              "phoneticHonorificPrefix", "phoneticHonorificSuffix"),
    "emailAddresses": ("value", "type", "displayName"),
    "phoneNumbers": ("value", "type"),
    "addresses": ("formattedValue", "type", "poBox", "streetAddress", "extendedAddress",
                  "city", "region", "postalCode", "country", "countryCode"),
    "organizations": ("name", "type", "phoneticName", "department", "title",
                      "jobDescription", "symbol", "domain", "location", "costCenter",
                      "startDate", "endDate", "current", "fullTimeEquivalentMillipercent"),
    "biographies": ("value", "contentType"),
    "birthdays": ("date", "text"),
    "calendarUrls": ("url", "type"),
    "clientData": ("key", "value"),
    "externalIds": ("value", "type"),
    "events": ("date", "type"),
    "genders": ("value", "addressMeAs"),
    "imClients": ("username", "type", "protocol"),
    "interests": ("value",),
    "locales": ("value",),
    "locations": ("value", "type", "buildingId", "floor", "floorSection", "deskCode", "current"),
    "miscKeywords": ("value", "type"),
    "nicknames": ("value", "type"),
    "occupations": ("value",),
    "relations": ("person", "type"),
    "sipAddresses": ("value", "type"),
    "urls": ("value", "type"),
    "userDefined": ("key", "value"),
}
EDIT_FIELDS = ",".join((*EDITABLE, "memberships", "photos", "metadata"))
SINGLETONS = {"names", "biographies", "birthdays", "genders"}
DATE_KEYS = {"date", "startDate", "endDate"}
DATE_FIELDS = {"birthdays", "events", "organizations"}
HIDDEN_WRITABLE = {}
EXTRA_KEYS = {
    "names": {"displayName", "displayNameLastFirst"},
    "emailAddresses": {"formattedType"}, "phoneNumbers": {"formattedType", "canonicalForm"},
    "addresses": {"formattedType"},
    "organizations": {"formattedType"},
    "genders": {"formattedValue"}, "imClients": {"formattedType", "formattedProtocol"},
    "events": {"formattedType"},
}
for _field in ("calendarUrls", "externalIds", "miscKeywords", "relations", "sipAddresses", "urls"):
    EXTRA_KEYS[_field] = {"formattedType"}


class ContactsError(Exception):
    """Safe-to-display error without server content."""


class ContactsAuthError(ContactsError):
    """Google rejected the current account's Contacts access."""


class ContactsWriteUncertain(ContactsError):
    """The server may have applied the write."""


class FullContact(dict):
    """A contact fetched with the complete edit field mask, not a list projection."""


class GroupCatalog(tuple):
    """A complete, validated contact group listing."""


def _contact_source(person):
    metadata = person.get("metadata")
    sources = metadata.get("sources") if isinstance(metadata, dict) else None
    if not isinstance(sources, list) or any(not isinstance(s, dict) for s in sources):
        raise ContactsError("This contact cannot be safely edited here. Reload or use Google Contacts.")
    contacts = [s for s in sources if s.get("type") == "CONTACT"]
    if (len(contacts) != 1 or not isinstance(contacts[0].get("id"), str)
            or not 0 < len(contacts[0]["id"]) <= 256
            or not isinstance(contacts[0].get("etag"), str)
            or not 0 < len(contacts[0]["etag"]) <= 1024):
        raise ContactsError("This contact cannot be safely edited here. Reload or use Google Contacts.")
    return {key: contacts[0][key] for key in ("type", "id", "etag")}


def validate_date(date):
    """Validate Google's full date or its supported partial-date forms."""
    if not isinstance(date, dict) or set(date) - {"year", "month", "day"}:
        raise ValueError("Enter a supported date.")
    if any(type(value) is not int for value in date.values()):
        raise ValueError("Date components must be whole numbers.")
    year, month, day = (date.get(key, 0) for key in ("year", "month", "day"))
    if (not 0 <= year <= 9999 or not 0 <= month <= 12 or not 0 <= day <= 31
            or not (year or month or day) or (not month and day)
            or (not year and month and not day)):
        raise ValueError("Enter a year, year and month, month and day, or complete date.")
    if day and day > calendar.monthrange(year or 2000, month)[1]:
        raise ValueError("Enter a valid calendar date.")


def _validate_entry(field, item):
    for key in EDITABLE[field]:
        if key in DATE_KEYS:
            if key == "date" or key in item:
                validate_date(item.get(key))
        elif key == "current" and key in item:
            if type(item[key]) is not bool:
                raise ValueError(f"{field} contains an invalid current status.")
        elif key == "fullTimeEquivalentMillipercent" and key in item:
            if type(item[key]) is not int or not 0 <= item[key] <= 2147483647:
                raise ValueError("Enter a nonnegative full-time equivalent in millipercent.")
        elif key in item and (not isinstance(item[key], str) or "\x00" in item[key]):
            raise ValueError(f"{field} contains an invalid value.")


def editable_values(person, field):
    """Return a safe copy of a complete field, or refuse to risk losing provider data."""
    if field not in EDITABLE:
        raise ContactsError("This field cannot be edited here.")
    source = _contact_source(person)
    values = person.get(field, [])
    if not isinstance(values, list) or (field in SINGLETONS and len(values) > 1):
        raise ContactsError(f"{field} has an unsupported structure. Use Google Contacts.")
    allowed = set(EDITABLE[field]) | EXTRA_KEYS.get(field, set()) | {"metadata"}
    for item in values:
        if not isinstance(item, dict) or set(item) - allowed:
            raise ContactsError(f"{field} has an unsupported structure. Use Google Contacts.")
        if field == "birthdays" and "text" in item and "date" not in item:
            raise ContactsError("This birthday has text but no structured date. Use Google Contacts.")
        try:
            _validate_entry(field, item)
        except ValueError:
            raise ContactsError(f"{field} has an unsupported value. Use Google Contacts.")
        metadata = item.get("metadata")
        if metadata is not None:
            origin = metadata.get("source") if isinstance(metadata, dict) else None
            if (not isinstance(origin, dict) or origin.get("type") != "CONTACT"
                    or origin.get("id") != source["id"]):
                raise ContactsError(f"{field} has a different or unknown source. Use Google Contacts.")
    return copy.deepcopy(values)


def plan_primary(person, field, index):
    if not isinstance(person, FullContact):
        raise ContactsError("Load the complete contact before changing its primary value.")
    values = editable_values(person, field)
    if type(index) is not int or not 0 <= index < len(values):
        raise ValueError("Select an entry to make primary.")
    primary = []
    for item in values:
        metadata = item.get("metadata")
        if (not isinstance(metadata, dict)
                or set(metadata) - {"source", "sourcePrimary", "primary", "verified"}
                or not isinstance(metadata.get("source"), dict)
                or set(metadata["source"]) - {"type", "id"}
                or any(type(metadata[key]) is not bool for key in ("primary", "verified")
                       if key in metadata)):
            raise ContactsError("Primary status cannot be safely edited for this field.")
        if "sourcePrimary" in metadata and type(metadata["sourcePrimary"]) is not bool:
            raise ContactsError("Primary status cannot be safely edited for this field.")
        primary.append(metadata.get("sourcePrimary") is True)
    if sum(primary) > 1:
        raise ContactsError("This field has conflicting primary values. Use Google Contacts.")
    if primary[index]:
        raise ValueError("This entry is already primary.")
    for position, item in enumerate(values):
        if position == index or primary[position]:
            item["metadata"]["sourcePrimary"] = position == index
    return values


def validate_photo(data):
    if not isinstance(data, bytes) or not 0 < len(data) <= PHOTO_LIMIT:
        raise ValueError("Choose a JPEG or PNG photo no larger than 2 MiB.")
    if not data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
        raise ValueError("Choose a JPEG or PNG photo.")


def read_photo(path):
    try:
        with open(path, "rb") as stream:
            data = stream.read(PHOTO_LIMIT + 1)
    except (OSError, ValueError):
        raise ContactsError("The photo file could not be read.") from None
    validate_photo(data)
    return data


def _group_resource(value):
    return isinstance(value, str) and bool(re.fullmatch(r"contactGroups/[A-Za-z0-9_-]{1,256}", value))


def _membership_is_contact(item, source):
    if "metadata" not in item:
        return True
    metadata = item["metadata"]
    origin = metadata.get("source") if isinstance(metadata, dict) else None
    return (isinstance(origin, dict) and origin.get("type") == "CONTACT"
            and origin.get("id") == source["id"])


def membership_options(person, groups):
    """Return selectable user groups and protected memberships without dropping provider data."""
    if not isinstance(person, FullContact) or not isinstance(groups, GroupCatalog):
        raise ContactsError("Load the complete contact and groups before editing memberships.")
    source = _contact_source(person)
    memberships = person.get("memberships", [])
    if not isinstance(memberships, list):
        raise ContactsError("This contact has unsupported memberships. Use Google Contacts.")
    catalog = {group["resourceName"]: group for group in groups}
    existing, locked, protected = {}, set(), []
    for item in memberships:
        if not isinstance(item, dict):
            raise ContactsError("This contact has unsupported memberships. Use Google Contacts.")
        if "domainMembership" in item and "contactGroupMembership" not in item:
            if not isinstance(item["domainMembership"], dict):
                raise ContactsError("This contact has unsupported memberships. Use Google Contacts.")
            protected.append("Domain membership (retained)")
            continue
        member = item.get("contactGroupMembership")
        resource = member.get("contactGroupResourceName") if isinstance(member, dict) else None
        if not _group_resource(resource) or "domainMembership" in item:
            raise ContactsError("This contact has unsupported memberships. Use Google Contacts.")
        existing.setdefault(resource, []).append(item)
        if (set(item) - {"metadata", "contactGroupMembership"}
                or set(member) - {"contactGroupResourceName", "contactGroupId"}
                or not _membership_is_contact(item, source)):
            locked.add(resource)
    for resource, items in existing.items():
        group = catalog.get(resource)
        if (len(items) != 1 or group is None or group["groupType"] != "USER_CONTACT_GROUP"
                or resource in locked):
            locked.add(resource)
            name = group["displayName"] if group else "Unavailable group"
            protected.append(f"{name} (retained)")
    selectable = tuple(group for group in groups
                       if group["groupType"] == "USER_CONTACT_GROUP"
                       and group["resourceName"] not in locked)
    return selectable, frozenset(existing), tuple(protected)


def plan_memberships(person, groups, selected):
    selectable, existing, _ = membership_options(person, groups)
    allowed = {group["resourceName"] for group in selectable}
    if not isinstance(selected, (set, frozenset)) or not selected <= allowed:
        raise ContactsError("The chosen groups cannot be safely edited here.")
    result = []
    for item in person.get("memberships", []):
        member = item.get("contactGroupMembership")
        resource = member.get("contactGroupResourceName") if isinstance(member, dict) else None
        if resource not in allowed or resource in selected:
            result.append(copy.deepcopy(item))
    for group in selectable:
        resource = group["resourceName"]
        if resource in selected and resource not in existing:
            result.append({"contactGroupMembership": {"contactGroupResourceName": resource}})
    source = _contact_source(person)
    if not any("contactGroupMembership" in item and _membership_is_contact(item, source)
               for item in result):
        raise ValueError("Keep at least one contact group membership.")
    return result


def new_contact_memberships(groups, selected):
    if not isinstance(groups, GroupCatalog) or not isinstance(selected, (set, frozenset)):
        raise ContactsError("Load the contact groups before choosing memberships.")
    allowed = {group["resourceName"] for group in groups
               if group["groupType"] == "USER_CONTACT_GROUP"}
    if not selected <= allowed:
        raise ContactsError("The chosen groups are no longer available. Reload the groups.")
    return [{"contactGroupMembership": {"contactGroupResourceName": group["resourceName"]}}
            for group in groups if group["resourceName"] in selected]


def _request(method, path, query, token, body=None):
    url = BASE + path + ("?" + urllib.parse.urlencode(query) if query else "")
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    if payload is not None and len(payload) > LIMIT:
        raise ContactsError("The contact is too large to send.")
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, payload, headers, method=method)
    try:
        with urllib.request.build_opener(_NoRedirect()).open(request, timeout=15) as response:
            data = response.read(LIMIT + 1)
            if len(data) > LIMIT:
                raise ValueError()
            result = json.loads(data) if data else {}
            if not isinstance(result, dict):
                raise TypeError()
            return result
    except urllib.error.HTTPError as error:
        if error.code in (409, 412):
            raise ContactsError("The contact changed on Google. Reload before editing.") from None
        if method != "GET" and (error.code >= 500 or error.code in (408, 429)):
            raise ContactsWriteUncertain("The change may have reached Google. Reload and check before retrying.") from None
        if error.code in (401, 403):
            raise ContactsAuthError("Google rejected access. Check the Contacts permission and sign in again.") from None
        raise ContactsError("Google rejected the contact request. Reload and check access.") from None
    except (OSError, ValueError, UnicodeError, TypeError):
        if method != "GET":
            raise ContactsWriteUncertain("The change may have reached Google. Reload and check before retrying.") from None
        raise ContactsError("Google Contacts could not be reached or returned invalid data.") from None


def _path(resource):
    if not isinstance(resource, str) or not re.fullmatch(r"people/[A-Za-z0-9_-]{1,256}", resource):
        raise ContactsError("Google returned an invalid contact identifier.")
    return "/" + resource


def _name(given, family):
    if not all(isinstance(v, str) and len(v) <= 500 and
               all(ord(c) >= 32 for c in v) for v in (given, family)):
        raise ValueError("Enter valid names of at most 500 characters.")
    if not (given.strip() or family.strip()):
        raise ValueError("Enter a given or family name.")
    return {"givenName": given.strip(), "familyName": family.strip()}


def new_contact_fields(given, family, email):
    name = _name(given, family)
    if not isinstance(email, str) or len(email) > 500 or any(ord(c) < 32 for c in email):
        raise ValueError("Enter a valid email address.")
    body = {"names": [name]}
    if email.strip():
        body["emailAddresses"] = [{"value": email.strip()}]
    return body


def validate_create_fields(fields):
    if not isinstance(fields, dict) or not fields:
        raise ValueError("Enter contact details.")
    names = fields.get("names")
    if not isinstance(names, list) or len(names) != 1 or not isinstance(names[0], dict):
        raise ValueError("Enter a given or family name.")
    _name(names[0].get("givenName", ""), names[0].get("familyName", ""))
    for field, values in fields.items():
        if field not in EDITABLE or not isinstance(values, list):
            raise ValueError("This field cannot be created here.")
        if field in SINGLETONS and len(values) > 1:
            raise ValueError(f"Only one {field} entry is allowed.")
        for item in values:
            if not isinstance(item, dict) or set(item) - set(EDITABLE[field]):
                raise ValueError(f"{field} has an unsupported structure.")
            _validate_entry(field, item)
            if field == "emailAddresses":
                email = item.get("value", "")
                if len(email) > 500 or any(ord(c) < 32 for c in email):
                    raise ValueError("Enter a valid email address.")


class GoogleContacts:
    def __init__(self, authorization, *, request=_request, cancel_event=None, expected_subject=None):
        self.auth = authorization
        self.subject = authorization.account_subject()
        if expected_subject is not None and self.subject != expected_subject:
            raise GoogleAuthError("The Google account changed. Select the intended account again.")
        self.request = request
        self.cancel = cancel_event

    def _call(self, method, path, query=None, body=None):
        if self.cancel and self.cancel.is_set():
            raise ContactsError("The operation was cancelled.")
        token = self.auth.access_token(expected_subject=self.subject)
        if self.cancel and self.cancel.is_set():
            raise ContactsError("The operation was cancelled.")
        return self.request(method, path, query or {}, token, body=body)

    def list(self):
        result, seen = [], set()
        query = {"personFields": FIELDS, "pageSize": 1000, "sources": "READ_SOURCE_TYPE_CONTACT"}
        for _ in range(100):
            page = self._call("GET", "/people/me/connections", query)
            connections = page.get("connections", [])
            if not isinstance(connections, list) or any(not isinstance(p, dict) for p in connections):
                raise ContactsError("Google returned an invalid contacts list.")
            result.extend(connections)
            if len(result) > 25000:
                raise ContactsError("Too many contacts to display safely.")
            token = page.get("nextPageToken")
            if not token:
                return tuple(result)
            if not isinstance(token, str) or len(token) > 8192 or token in seen:
                raise ContactsError("Google returned invalid contact pagination.")
            seen.add(token)
            query = dict(query, pageToken=token)
        raise ContactsError("Google returned too many contact pages.")

    def get(self, person):
        """Fetch the full contact; list responses can truncate emails and phones."""
        path = _path(person.get("resourceName"))
        result = self._call("GET", path, {"personFields": EDIT_FIELDS,
                                         "sources": "READ_SOURCE_TYPE_CONTACT"})
        if result.get("resourceName") != person.get("resourceName"):
            raise ContactsError("Google returned a different contact. Reload and try again.")
        _contact_source(result)
        return FullContact(result)

    def list_groups(self):
        groups, seen_tokens, seen_groups = [], set(), set()
        query = {"groupFields": "name,groupType,metadata", "pageSize": 1000}
        for _ in range(100):
            page = self._call("GET", "/contactGroups", query)
            items = page.get("contactGroups", [])
            if not isinstance(items, list):
                raise ContactsError("Google returned an invalid contact groups list.")
            for item in items:
                if not isinstance(item, dict):
                    raise ContactsError("Google returned an invalid contact group.")
                resource, kind = item.get("resourceName"), item.get("groupType")
                name = item.get("formattedName") or item.get("name")
                metadata = item.get("metadata", {})
                if (not _group_resource(resource) or resource in seen_groups
                        or not isinstance(metadata, dict)
                        or ("deleted" in metadata and type(metadata["deleted"]) is not bool)):
                    raise ContactsError("Google returned an invalid contact group.")
                seen_groups.add(resource)
                if metadata.get("deleted"):
                    continue
                if (not isinstance(kind, str) or not kind
                        or not isinstance(name, str) or not name.strip()
                        or any(ord(char) < 32 for char in name)):
                    raise ContactsError("Google returned an invalid contact group.")
                groups.append({"resourceName": resource, "groupType": kind, "displayName": name})
                if len(groups) > 25000:
                    raise ContactsError("Too many contact groups to display safely.")
            token = page.get("nextPageToken")
            if not token:
                return GroupCatalog(groups)
            if not isinstance(token, str) or len(token) > 8192 or token in seen_tokens:
                raise ContactsError("Google returned invalid contact group pagination.")
            seen_tokens.add(token)
            query = dict(query, pageToken=token)
        raise ContactsError("Google returned too many contact group pages.")

    def update_memberships(self, person, groups, selected, *, confirmed=False):
        if confirmed is not True:
            raise ValueError("Confirm the contact group changes first.")
        path = _path(person.get("resourceName"))
        source = _contact_source(person)
        values = plan_memberships(person, groups, selected)
        if values == person.get("memberships", []):
            raise ValueError("No contact group changes to save.")
        body = {"metadata": {"sources": [source]}, "memberships": values}
        return self._call("PATCH", path + ":updateContact",
                          {"updatePersonFields": "memberships", "personFields": EDIT_FIELDS}, body)

    def update_primary(self, person, field, index, *, confirmed=False):
        if confirmed is not True:
            raise ValueError("Confirm the primary value change first.")
        path = _path(person.get("resourceName"))
        source = _contact_source(person)
        values = plan_primary(person, field, index)
        return self._call("PATCH", path + ":updateContact",
                          {"updatePersonFields": field, "personFields": EDIT_FIELDS},
                          {"metadata": {"sources": [source]}, field: values})

    def update_photo(self, person, data, *, confirmed=False):
        if confirmed is not True:
            raise ValueError("Confirm the photo change first.")
        if not isinstance(person, FullContact):
            raise ContactsError("Load the contact before changing its photo.")
        path = _path(person.get("resourceName"))
        _contact_source(person)
        validate_photo(data)
        return self._call("PATCH", path + ":updateContactPhoto", {},
                          {"photoBytes": base64.b64encode(data).decode("ascii"),
                           "personFields": "photos,metadata"})

    def delete_photo(self, person, *, confirmed=False):
        if confirmed is not True:
            raise ValueError("Confirm removing the photo first.")
        if not isinstance(person, FullContact):
            raise ContactsError("Load the contact before removing its photo.")
        path = _path(person.get("resourceName"))
        _contact_source(person)
        return self._call("DELETE", path + ":deleteContactPhoto", {"personFields": "photos,metadata"})

    def update_fields(self, person, changes, *, confirmed=False):
        if confirmed is not True:
            raise ValueError("Confirm the contact change first.")
        if not isinstance(person, FullContact):
            raise ContactsError("Load the complete contact before editing it.")
        path = _path(person.get("resourceName"))
        source = _contact_source(person)
        if not isinstance(changes, dict) or not changes:
            raise ValueError("No contact changes to save.")
        body = {"metadata": {"sources": [source]}}
        for field, values in changes.items():
            original = editable_values(person, field)
            if not isinstance(values, list) or (field in SINGLETONS and len(values) > 1):
                raise ContactsError(f"{field} has an unsupported structure.")
            # Each retained row must originate from the fetched record, with only
            # editable properties changed. This protects opaque provider data.
            remaining = list(original)
            for item in values:
                if not isinstance(item, dict):
                    raise ContactsError(f"{field} has an unsupported structure.")
                fixed = {k: v for k, v in item.items() if k not in EDITABLE[field]}
                match = next((old for old in remaining if
                              {k: v for k, v in old.items() if k not in EDITABLE[field]} == fixed), None)
                if match is not None:
                    remaining.remove(match)
                elif fixed:
                    raise ContactsError(f"{field} contains unsupported provider data.")
                _validate_entry(field, item)
            if any(set(old) & HIDDEN_WRITABLE.get(field, set()) for old in remaining):
                raise ContactsError(f"{field} contains details that cannot be removed here. "
                                    "Use Google Contacts.")
            if values != original:
                body[field] = copy.deepcopy(values)
        fields = [field for field in changes if field in body]
        if not fields:
            raise ValueError("No contact changes to save.")
        return self._call("PATCH", path + ":updateContact",
                          {"updatePersonFields": ",".join(fields), "personFields": EDIT_FIELDS}, body)

    def create(self, given, family, email, *, confirmed=False):
        if confirmed is not True:
            raise ValueError("Confirm the new contact first.")
        body = new_contact_fields(given, family, email)
        return self._call("POST", "/people:createContact", {"personFields": FIELDS}, body)

    def create_fields(self, fields, *, confirmed=False, groups=None, selected=None):
        if confirmed is not True:
            raise ValueError("Confirm the new contact first.")
        validate_create_fields(fields)
        body = copy.deepcopy(fields)
        if groups is not None or selected is not None:
            memberships = new_contact_memberships(groups, selected)
            if memberships:
                body["memberships"] = memberships
        return self._call("POST", "/people:createContact",
                          {"personFields": EDIT_FIELDS}, body)

    def delete(self, person, *, confirmed=False):
        if confirmed is not True:
            raise ValueError("Confirm deleting the contact first.")
        path = _path(person.get("resourceName"))
        metadata = person.get("metadata")
        sources = metadata.get("sources") if isinstance(metadata, dict) else None
        if (not isinstance(sources, list)
                or not any(isinstance(source, dict) and source.get("type") == "CONTACT"
                           for source in sources)):
            raise ContactsError("This is not a Google contact that can be deleted here.")
        return self._call("DELETE", path + ":deleteContact")
