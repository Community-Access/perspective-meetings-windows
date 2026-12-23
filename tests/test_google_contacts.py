import copy
import io
import json
import threading
import time
import urllib.error

import pytest

from perspective_meetings import google_auth, google_contacts


class Cache:
    def __init__(self, value=None):
        self.value = value

    def load(self):
        return self.value

    def save(self, value):
        self.value = value.copy()

    def clear(self):
        self.value = None


class Auth:
    def account_subject(self):
        return "subject"

    def access_token(self, *, expected_subject):
        assert expected_subject == "subject"
        return "token"


PERSON = {
    "resourceName": "people/c123",
    "metadata": {"sources": [{"type": "CONTACT", "id": "c123", "etag": "version"}]},
    "names": [{"displayName": "Test Name", "givenName": "Test", "familyName": "Name",
               "middleName": "Middle"}],
    "emailAddresses": [{"value": "test@example.invalid", "type": "work"}],
}


def test_contacts_scope_separate_and_partial_grants_preserve_cache(monkeypatch):
    seen = []
    monkeypatch.setattr(google_auth, "_receive_authorization",
                        lambda client, scopes, *args: seen.append(scopes) or ("code", "verifier", "redirect"))
    cache = Cache({"old": "retained"})
    response = {"access_token": "a", "refresh_token": "r", "expires_in": 3600,
                "scope": "openid"}
    auth = google_auth.GoogleAuthorization("client", "secret", cache, contacts=True,
                                           post=lambda *args: response,
                                           verify_identity=lambda *args: "subject")
    with pytest.raises(ValueError):
        auth.connect(consent=False)
    assert not seen
    with pytest.raises(google_auth.GoogleAuthError, match="permissions"):
        auth.connect(consent=True)
    assert cache.value == {"old": "retained"}
    assert seen == [google_auth.CONTACTS_SCOPES]
    assert not set(google_auth.SCOPES) & set(google_auth.CONTACTS_SCOPES) - {"openid"}
    response["scope"] = " ".join(google_auth.CONTACTS_SCOPES)
    auth.connect(consent=True)
    assert auth.access_token() == "a"
    assert cache.value["scopes"] == list(google_auth.CONTACTS_SCOPES)


def test_missing_cached_and_refresh_scopes_are_visible():
    value = {"client_id": "client", "subject": "subject", "refresh_token": "r",
             "access_token": "a", "expires_at": time.time() + 10, "scopes": ["openid"]}
    auth = google_auth.GoogleAuthorization("client", "secret", Cache(value), contacts=True)
    with pytest.raises(google_auth.GoogleAuthError, match="permissions"):
        auth.access_token()
    value["scopes"] = list(google_auth.CONTACTS_SCOPES)
    value["expires_at"] = 0
    auth = google_auth.GoogleAuthorization(
        "client", "secret", Cache(value), contacts=True,
        post=lambda *args: {"access_token": "a", "expires_in": 3600, "scope": "openid"})
    with pytest.raises(google_auth.GoogleAuthError, match="permissions"):
        auth.access_token()


def test_list_paginates_and_writes_only_explicit_fields():
    calls = []

    def request(method, path, query, token, body=None):
        calls.append((method, path, query.copy(), token, body))
        if method == "GET" and "pageToken" not in query:
            return {"connections": [PERSON], "nextPageToken": "next"}
        if method == "GET":
            return {"connections": []}
        return {}

    client = google_contacts.GoogleContacts(Auth(), request=request)
    assert client.list() == (PERSON,)
    assert calls[1][2]["pageToken"] == "next"
    with pytest.raises(ValueError):
        client.create("A", "B", "", confirmed=False)
    client.create("A", "B", "a@example.invalid", confirmed=True)
    assert calls[-1][1] == "/people:createContact"
    assert calls[-1][-1]["emailAddresses"] == [{"value": "a@example.invalid"}]
    full = google_contacts.FullContact(PERSON)
    names = google_contacts.editable_values(full, "names")
    names[0]["givenName"] = "New"
    emails = google_contacts.editable_values(full, "emailAddresses")
    emails[0]["value"] = "new@example.invalid"
    client.update_fields(full, {"names": names, "emailAddresses": emails}, confirmed=True)
    method, path, query, _, body = calls[-1]
    assert (method, path, query["updatePersonFields"]) == (
        "PATCH", "/people/c123:updateContact", "names,emailAddresses")
    assert body["names"][0]["middleName"] == "Middle"
    assert body["emailAddresses"] == [{"value": "new@example.invalid", "type": "work"}]
    assert body["metadata"] == PERSON["metadata"]
    with pytest.raises(ValueError, match="No contact changes"):
        client.update_fields(full, {"names": full["names"]}, confirmed=True)
    client.update_fields(full, {"emailAddresses": []}, confirmed=True)
    assert calls[-1][2]["updatePersonFields"] == "emailAddresses"
    assert calls[-1][-1]["emailAddresses"] == []
    client.delete(PERSON, confirmed=True)
    assert calls[-1][:2] == ("DELETE", "/people/c123:deleteContact")


def test_unsafe_rename_pagination_and_cancellation():
    calls = []
    client = google_contacts.GoogleContacts(Auth(), request=lambda *args, **kwargs: calls.append(args))
    for bad in (
        dict(PERSON, resourceName="people/c123/../../private"),
        dict(PERSON, metadata={}),
        dict(PERSON, names=[{}, {}]),
        dict(PERSON, names=[{"unknownProperty": "important"}]),
    ):
        with pytest.raises(google_contacts.ContactsError):
            client.update_fields(google_contacts.FullContact(bad),
                                 {"names": [{"givenName": "A"}]}, confirmed=True)
    assert not calls
    with pytest.raises(ValueError, match="Confirm deleting"):
        client.delete(PERSON, confirmed=False)
    profile = dict(PERSON, metadata={"sources": [{"type": "PROFILE"}]})
    with pytest.raises(google_contacts.ContactsError, match="not a Google contact"):
        client.delete(profile, confirmed=True)
    client = google_contacts.GoogleContacts(
        Auth(), request=lambda *args, **kwargs: {"nextPageToken": "duplicate"})
    with pytest.raises(google_contacts.ContactsError, match="pagination"):
        client.list()
    cancel = threading.Event()
    cancel.set()
    client = google_contacts.GoogleContacts(Auth(), request=lambda *args, **kwargs: None, cancel_event=cancel)
    with pytest.raises(google_contacts.ContactsError, match="cancelled"):
        client.list()


def test_add_name_to_contact_without_name():
    calls = []
    client = google_contacts.GoogleContacts(
        Auth(), request=lambda *args, **kwargs: calls.append((args, kwargs)))
    client.update_fields(google_contacts.FullContact(dict(PERSON, names=[])),
                         {"names": [{"givenName": "New", "familyName": "Name"}]},
                         confirmed=True)
    assert calls[-1][1]["body"]["names"] == [{"givenName": "New", "familyName": "Name"}]


def test_full_fetch_and_multiple_value_round_trip():
    original = copy.deepcopy(PERSON)
    original["emailAddresses"] = [
        {"value": f"user{i}@example.invalid", "type": "custom label",
         "metadata": {"source": {"type": "CONTACT", "id": "c123"},
                      "sourcePrimary": i == 0}}
        for i in range(110)
    ]
    original["phoneNumbers"] = [
        {"value": str(i), "type": "mobile"} for i in range(110)
    ]
    original["organizations"] = [{"name": "Company", "title": "Engineer",
                                  "startDate": {"year": 2020}, "current": True}]
    calls = []

    def request(method, path, query, token, body=None):
        calls.append((method, path, query, body))
        return original if method == "GET" else {}

    client = google_contacts.GoogleContacts(Auth(), request=request)
    with pytest.raises(google_contacts.ContactsError, match="complete contact"):
        client.update_fields(PERSON, {"emailAddresses": []}, confirmed=True)
    full = client.get({"resourceName": "people/c123"})
    assert calls[-1][2]["personFields"] == google_contacts.EDIT_FIELDS
    assert "memberships" in calls[-1][2]["personFields"].split(",")
    emails = google_contacts.editable_values(full, "emailAddresses")
    emails[1]["value"] = "changed@example.invalid"
    emails.append({"value": "new@example.invalid", "type": "another label"})
    client.update_fields(full, {"emailAddresses": emails}, confirmed=True)
    body = calls[-1][3]
    assert calls[-1][2]["updatePersonFields"] == "emailAddresses"
    assert len(body["emailAddresses"]) == 111
    assert body["emailAddresses"][1]["type"] == "custom label"
    assert body["emailAddresses"][0] == original["emailAddresses"][0]
    assert body["metadata"] == PERSON["metadata"]
    assert "phoneNumbers" not in body and "organizations" not in body
    assert original["emailAddresses"][1]["value"] == "user1@example.invalid"

    phones = google_contacts.editable_values(full, "phoneNumbers")
    phones[0]["value"] = "changed"
    client.update_fields(full, {"phoneNumbers": phones}, confirmed=True)
    assert calls[-1][2]["updatePersonFields"] == "phoneNumbers"
    assert len(calls[-1][3]["phoneNumbers"]) == 110
    assert calls[-1][3]["phoneNumbers"][-1] == original["phoneNumbers"][-1]

    org = google_contacts.editable_values(full, "organizations")
    org[0]["title"] = "Director"
    client.update_fields(full, {"organizations": org}, confirmed=True)
    assert calls[-1][3]["organizations"][0]["startDate"] == {"year": 2020}
    client.update_fields(full, {"organizations": []}, confirmed=True)
    assert calls[-1][3]["organizations"] == []


def test_unsafe_field_sources_unknown_structure_and_confirmation():
    calls = []
    client = google_contacts.GoogleContacts(Auth(), request=lambda *args, **kwargs: calls.append(args))
    for bad in (
        {"value": "a", "metadata": {"source": {"type": "PROFILE", "id": "p"}}},
        {"value": "a", "futureProperty": {"important": True}},
        {"value": "a\0truncated"},
    ):
        full = google_contacts.FullContact(dict(PERSON, emailAddresses=[bad]))
        with pytest.raises(google_contacts.ContactsError):
            client.update_fields(full, {"emailAddresses": []}, confirmed=True)
    with pytest.raises(ValueError, match="Confirm"):
        client.update_fields(google_contacts.FullContact(PERSON),
                             {"emailAddresses": []}, confirmed=False)
    assert not calls


@pytest.mark.parametrize("date", [
    {"year": 2000, "month": 2, "day": 29},
    {"year": 2024}, {"year": 2024, "month": 2},
    {"month": 2, "day": 29}, {"year": 0, "month": 4, "day": 30},
])
def test_date_update_round_trips_partial_dates_and_other_events(date):
    source = {"type": "CONTACT", "id": "c123"}
    full = google_contacts.FullContact(dict(
        PERSON, birthdays=[{"date": date, "metadata": {"source": source}}],
        events=[{"date": {"month": 5, "day": 1}, "type": "custom",
                 "metadata": {"source": source}},
                {"date": {"year": 2020}, "type": "anniversary"}]))
    calls = []
    client = google_contacts.GoogleContacts(
        Auth(), request=lambda *args, **kwargs: calls.append((args, kwargs)))
    birthday = google_contacts.editable_values(full, "birthdays")
    birthday[0]["date"] = {"year": 2004, "month": 2, "day": 29}
    events = google_contacts.editable_values(full, "events")
    events[0]["type"] = "work anniversary"
    client.update_fields(full, {"birthdays": birthday, "events": events}, confirmed=True)
    body = calls[-1][1]["body"]
    assert body["events"][1] == full["events"][1]
    assert body["events"][0]["date"] == {"month": 5, "day": 1}
    assert body["events"][0]["metadata"] == full["events"][0]["metadata"]
    assert body["birthdays"][0]["metadata"] == full["birthdays"][0]["metadata"]
    assert full["birthdays"][0]["date"] == date
    assert calls[-1][0][2]["updatePersonFields"] == "birthdays,events"


@pytest.mark.parametrize("date", [
    {}, {"year": 0}, {"month": 2}, {"day": 2}, {"year": 2023, "month": 2, "day": 29},
    {"month": 4, "day": 31}, {"year": 10000}, {"month": 13},
    {"year": True}, {"year": "2024"}, {"year": 2024, "future": 1},
])
def test_invalid_or_unknown_dates_are_rejected_without_writing(date):
    calls = []
    client = google_contacts.GoogleContacts(
        Auth(), request=lambda *args, **kwargs: calls.append(args))
    full = google_contacts.FullContact(PERSON)
    with pytest.raises(ValueError):
        client.update_fields(full, {"birthdays": [{"date": date}]}, confirmed=True)
    assert not calls


def test_legacy_birthday_and_unsafe_existing_dates_are_not_edited():
    for birthday in (
        {"text": "unknown"},
        {"date": {"year": 2020, "extra": 1}},
        {"date": {"year": 2020}, "text": None},
        {"date": {"year": 2020}, "text": "invalid\0value"},
    ):
        full = google_contacts.FullContact(dict(PERSON, birthdays=[birthday]))
        with pytest.raises(google_contacts.ContactsError):
            google_contacts.editable_values(full, "birthdays")


def test_birthday_text_and_date_edit_independently_and_round_trip():
    birthday = {"date": {"year": 2000, "month": 2, "day": 29},
                "text": "A different free-form birthday",
                "metadata": {"source": {"type": "CONTACT", "id": "c123"}}}
    person = google_contacts.FullContact(dict(PERSON, birthdays=[birthday]))
    calls = []
    client = google_contacts.GoogleContacts(
        Auth(), request=lambda *args, **kwargs: calls.append((args, kwargs)))
    changes = google_contacts.editable_values(person, "birthdays")
    changes[0]["date"] = {"year": 2024}
    client.update_fields(person, {"birthdays": changes}, confirmed=True)
    assert calls[-1][1]["body"]["birthdays"] == [dict(birthday, date={"year": 2024})]
    assert calls[-1][0][2]["updatePersonFields"] == "birthdays"
    assert calls[-1][1]["body"]["metadata"] == PERSON["metadata"]
    assert person["birthdays"][0] == birthday

    changes = google_contacts.editable_values(person, "birthdays")
    changes[0]["text"] = "Text only changed"
    client.update_fields(person, {"birthdays": changes}, confirmed=True)
    assert calls[-1][1]["body"]["birthdays"] == [dict(birthday, text="Text only changed")]
    changes[0].pop("text")
    client.update_fields(person, {"birthdays": changes}, confirmed=True)
    assert calls[-1][1]["body"]["birthdays"][0] == {
        "date": birthday["date"], "metadata": birthday["metadata"]}
    with pytest.raises(ValueError):
        client.update_fields(person, {"birthdays": [{"text": "No date"}]}, confirmed=True)
    text_only = google_contacts.FullContact(dict(PERSON, birthdays=[{"text": "No date"}]))
    with pytest.raises(google_contacts.ContactsError, match="text but no structured date"):
        client.update_fields(text_only, {"birthdays": []}, confirmed=True)
    assert len(calls) == 3


def test_create_broader_fields_validates_and_requires_confirmation():
    calls = []
    client = google_contacts.GoogleContacts(
        Auth(), request=lambda *args, **kwargs: calls.append((args, kwargs)))
    body = {"names": [{"givenName": "New", "familyName": ""}],
            "phoneNumbers": [{"value": "123", "type": "home"}],
            "birthdays": [{"date": {"month": 2, "day": 29}, "text": "No year provided"}],
            "events": [{"date": {"year": 2022}, "type": "custom"}]}
    with pytest.raises(ValueError, match="Confirm"):
        client.create_fields(body)
    client.create_fields(body, confirmed=True)
    assert calls[-1][0][0:2] == ("POST", "/people:createContact")
    assert calls[-1][1]["body"] == body
    for invalid in (
        dict(body, birthdays=[{"date": {"month": 2, "day": 30}}]),
        dict(body, birthdays=[{"text": "No date"}]),
        dict(body, birthdays=body["birthdays"] * 2),
        dict(body, phoneNumbers=[{"value": "123", "metadata": {"source": "foreign"}}]),
    ):
        with pytest.raises(ValueError):
            client.create_fields(invalid, confirmed=True)
    assert len(calls) == 1


def test_organization_and_location_structured_values_round_trip():
    org = {"name": "Company", "startDate": {"year": 2020}, "endDate": {"year": 2024, "month": 2},
           "current": False, "fullTimeEquivalentMillipercent": 100000}
    location = {"value": "Office", "current": True}
    person = google_contacts.FullContact(dict(PERSON, organizations=[org], locations=[location]))
    calls = []
    client = google_contacts.GoogleContacts(
        Auth(), request=lambda *args, **kwargs: calls.append((args, kwargs)))
    changes = google_contacts.editable_values(person, "organizations")
    changes[0]["endDate"]["month"] = 3
    changes[0]["current"] = True
    client.update_fields(person, {"organizations": changes}, confirmed=True)
    assert calls[-1][1]["body"]["organizations"][0] == dict(
        org, endDate={"year": 2024, "month": 3}, current=True)
    assert person["organizations"][0] == org
    for bad in ({"current": "true"}, {"fullTimeEquivalentMillipercent": -1},
                {"startDate": {"month": 2, "day": 30}}):
        with pytest.raises(ValueError):
            client.update_fields(person, {"organizations": [bad]}, confirmed=True)


def test_primary_update_preserves_other_metadata_and_requires_source_etag():
    source = {"type": "CONTACT", "id": "c123"}
    emails = [{"value": "a", "metadata": {"source": source, "sourcePrimary": True, "verified": True}},
              {"value": "b", "type": "custom", "metadata": {"source": source, "primary": False}}]
    person = google_contacts.FullContact(dict(PERSON, emailAddresses=emails))
    calls = []
    client = google_contacts.GoogleContacts(
        Auth(), request=lambda *args, **kwargs: calls.append((args, kwargs)))
    with pytest.raises(ValueError, match="Confirm"):
        client.update_primary(person, "emailAddresses", 1)
    client.update_primary(person, "emailAddresses", 1, confirmed=True)
    args, kwargs = calls[-1]
    assert args[2]["updatePersonFields"] == "emailAddresses"
    assert kwargs["body"]["metadata"] == PERSON["metadata"]
    assert kwargs["body"]["emailAddresses"] == [
        dict(emails[0], metadata=dict(emails[0]["metadata"], sourcePrimary=False)),
        dict(emails[1], metadata=dict(emails[1]["metadata"], sourcePrimary=True)),
    ]
    assert emails[0]["metadata"]["sourcePrimary"] is True
    with pytest.raises(ValueError, match="already primary"):
        client.update_primary(person, "emailAddresses", 0, confirmed=True)
    with pytest.raises(google_contacts.ContactsError, match="Primary status"):
        client.update_primary(google_contacts.FullContact(dict(PERSON, emailAddresses=[{"value": "a"}])),
                              "emailAddresses", 0, confirmed=True)
    unknown = copy.deepcopy(emails)
    unknown[1]["metadata"]["future"] = {"important": True}
    with pytest.raises(google_contacts.ContactsError, match="Primary status"):
        client.update_primary(google_contacts.FullContact(dict(PERSON, emailAddresses=unknown)),
                              "emailAddresses", 1, confirmed=True)
    conflict = copy.deepcopy(emails)
    conflict[1]["metadata"]["sourcePrimary"] = True
    with pytest.raises(google_contacts.ContactsError, match="conflicting"):
        client.update_primary(google_contacts.FullContact(dict(PERSON, emailAddresses=conflict)),
                              "emailAddresses", 1, confirmed=True)
    assert len(calls) == 1


def test_photo_requests_and_bounded_photo_validation(monkeypatch):
    photo = b"\x89PNG\r\n\x1a\nphoto"
    person = google_contacts.FullContact(PERSON)
    calls = []
    client = google_contacts.GoogleContacts(
        Auth(), request=lambda *args, **kwargs: calls.append((args, kwargs)))
    with pytest.raises(ValueError, match="Confirm"):
        client.update_photo(person, photo)
    client.update_photo(person, photo, confirmed=True)
    args, kwargs = calls[-1]
    assert args[:2] == ("PATCH", "/people/c123:updateContactPhoto")
    assert kwargs["body"]["photoBytes"] == "iVBORw0KGgpwaG90bw=="
    assert "metadata" not in kwargs["body"]
    client.delete_photo(person, confirmed=True)
    assert calls[-1][0][:2] == ("DELETE", "/people/c123:deleteContactPhoto")
    with pytest.raises(google_contacts.ContactsError, match="Load the contact"):
        client.delete_photo(PERSON, confirmed=True)
    for invalid in (b"", b"not an image", b"\xff\xd8\xff" + b"x" * google_contacts.PHOTO_LIMIT):
        with pytest.raises(ValueError):
            client.update_photo(person, invalid, confirmed=True)
    monkeypatch.setattr("builtins.open", lambda *args: io.BytesIO(photo))
    assert google_contacts.read_photo("unused.png") == photo
    assert len(calls) == 2


def test_photo_transport_matches_google_endpoint_shapes(monkeypatch):
    seen = []
    class Opener:
        def open(self, request, timeout):
            seen.append(request)
            return io.BytesIO(b'{"person": {}}')
    monkeypatch.setattr(google_contacts.urllib.request, "build_opener",
                        lambda handler: Opener() if isinstance(handler, google_auth._NoRedirect) else None)
    client = google_contacts.GoogleContacts(Auth(), request=google_contacts._request)
    person = google_contacts.FullContact(PERSON)
    client.update_photo(person, b"\x89PNG\r\n\x1a\nphoto", confirmed=True)
    client.delete_photo(person, confirmed=True)
    assert seen[0].get_method() == "PATCH"
    assert seen[0].full_url == "https://people.googleapis.com/v1/people/c123:updateContactPhoto"
    assert json.loads(seen[0].data) == {
        "photoBytes": "iVBORw0KGgpwaG90bw==", "personFields": "photos,metadata"}
    assert seen[1].get_method() == "DELETE"
    assert seen[1].full_url == (
        "https://people.googleapis.com/v1/people/c123:deleteContactPhoto?personFields=photos%2Cmetadata")
    assert seen[1].data is None


def test_creation_group_assignment_validated_and_omitted_when_empty():
    groups = google_contacts.GroupCatalog((
        {"resourceName": "contactGroups/a", "displayName": "A", "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/starred", "displayName": "Starred",
         "groupType": "SYSTEM_CONTACT_GROUP"},
    ))
    fields = {"names": [{"givenName": "A"}]}
    calls = []
    client = google_contacts.GoogleContacts(
        Auth(), request=lambda *args, **kwargs: calls.append((args, kwargs)))
    client.create_fields(fields, groups=groups, selected={"contactGroups/a"}, confirmed=True)
    assert calls[-1][1]["body"]["memberships"] == [
        {"contactGroupMembership": {"contactGroupResourceName": "contactGroups/a"}}]
    assert "memberships" not in fields
    client.create_fields(fields, groups=groups, selected=set(), confirmed=True)
    assert "memberships" not in calls[-1][1]["body"]
    with pytest.raises(google_contacts.ContactsError):
        client.create_fields(fields, groups=groups, selected={"contactGroups/starred"}, confirmed=True)
    assert len(calls) == 2


def test_group_pagination_and_membership_update_preserves_protected_values():
    groups = [
        {"resourceName": "contactGroups/work", "name": "Work",
         "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/friends", "name": "Friends",
         "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/myContacts", "name": "My contacts",
         "groupType": "SYSTEM_CONTACT_GROUP"},
    ]
    calls = []

    def request(method, path, query, token, body=None):
        calls.append((method, path, query.copy(), body))
        if method == "GET" and "pageToken" not in query:
            return {"contactGroups": groups[:2], "nextPageToken": "next"}
        if method == "GET":
            return {"contactGroups": groups[2:]}
        return {}

    client = google_contacts.GoogleContacts(Auth(), request=request)
    catalog = client.list_groups()
    assert calls[1][2]["pageToken"] == "next"
    membership = lambda resource: {"contactGroupMembership": {"contactGroupResourceName": resource}}
    system = membership("contactGroups/myContacts")
    unknown = membership("contactGroups/noLongerListed")
    domain = {"domainMembership": {"inViewerDomain": True}}
    work = membership("contactGroups/work")
    work["metadata"] = {"source": {"type": "CONTACT", "id": "c123"}, "sourcePrimary": True}
    person = google_contacts.FullContact(dict(PERSON, memberships=[system, unknown, domain, work]))
    choices, existing, protected = google_contacts.membership_options(person, catalog)
    assert [group["displayName"] for group in choices] == ["Work", "Friends"]
    assert len(protected) == 3 and "contactGroups/" not in str(protected)
    assert "contactGroups/work" in existing
    with pytest.raises(ValueError, match="Confirm"):
        client.update_memberships(person, catalog, {"contactGroups/friends"})
    client.update_memberships(person, catalog, {"contactGroups/friends"}, confirmed=True)
    method, path, query, body = calls[-1]
    assert (method, path, query["updatePersonFields"]) == (
        "PATCH", "/people/c123:updateContact", "memberships")
    assert body["metadata"]["sources"] == PERSON["metadata"]["sources"]
    assert body["memberships"] == [system, unknown, domain, membership("contactGroups/friends")]
    assert person["memberships"][-1] == work
    assert "emailAddresses" not in body
    client.update_memberships(person, catalog, {"contactGroups/work", "contactGroups/friends"},
                              confirmed=True)
    assert calls[-1][3]["memberships"] == [
        system, unknown, domain, work, membership("contactGroups/friends")]
    with pytest.raises(ValueError, match="No contact group changes"):
        client.update_memberships(person, catalog, {"contactGroups/work"}, confirmed=True)
    with pytest.raises(google_contacts.ContactsError):
        client.update_memberships(
            google_contacts.FullContact(dict(person, metadata={})), catalog,
            {"contactGroups/friends"}, confirmed=True)


def test_group_membership_guards_and_unknown_entries_are_retained():
    catalog = google_contacts.GroupCatalog((
        {"resourceName": "contactGroups/a", "displayName": "A", "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/b", "displayName": "B", "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/c", "displayName": "C", "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/starred", "displayName": "Starred",
         "groupType": "SYSTEM_CONTACT_GROUP"},
    ))
    def member(resource, **extra):
        return {"contactGroupMembership": {"contactGroupResourceName": resource}, **extra}
    # Duplicate, foreign, and future structures cannot be toggled but must survive.
    original = [member("contactGroups/a"), member("contactGroups/a"),
                member("contactGroups/b", futureProperty={"keep": True}),
                member("contactGroups/c", metadata={"source": {"type": "PROFILE", "id": "p"}}),
                member("contactGroups/starred")]
    person = google_contacts.FullContact(dict(PERSON, memberships=original))
    selectable, _, protected = google_contacts.membership_options(person, catalog)
    assert not selectable and len(protected) == 4
    assert google_contacts.plan_memberships(person, catalog, set()) == original
    with pytest.raises(google_contacts.ContactsError, match="chosen groups"):
        google_contacts.plan_memberships(person, catalog, {"contactGroups/a"})
    single = google_contacts.FullContact(dict(PERSON, memberships=[member("contactGroups/a")]))
    with pytest.raises(ValueError, match="at least one"):
        google_contacts.plan_memberships(single, catalog, set())
    foreign = member("contactGroups/c", metadata={"source": {"type": "PROFILE", "id": "p"}})
    mixed = google_contacts.FullContact(dict(PERSON, memberships=[member("contactGroups/a"), foreign]))
    with pytest.raises(ValueError, match="at least one"):
        google_contacts.plan_memberships(mixed, catalog, set())
    with pytest.raises(google_contacts.ContactsError, match="unsupported"):
        google_contacts.plan_memberships(
            google_contacts.FullContact(dict(PERSON, memberships=[{"unknownUnion": {}}])), catalog, set())
    with pytest.raises(google_contacts.ContactsError, match="complete contact"):
        google_contacts.plan_memberships(PERSON, catalog, set())


@pytest.mark.parametrize("response", [
    {"contactGroups": [{"resourceName": "contactGroups/a", "name": "A",
                        "groupType": "USER_CONTACT_GROUP"},
                       {"resourceName": "contactGroups/a", "name": "A",
                        "groupType": "USER_CONTACT_GROUP"}]},
    {"contactGroups": [{"resourceName": "contactGroups/../../bad", "name": "Bad",
                        "groupType": "USER_CONTACT_GROUP"}]},
    {"contactGroups": [{"resourceName": "contactGroups/a", "name": "",
                        "groupType": "USER_CONTACT_GROUP"}]},
    {"nextPageToken": "repeat"},
])
def test_invalid_group_lists_are_rejected(response):
    client = google_contacts.GoogleContacts(Auth(), request=lambda *args, **kwargs: response)
    with pytest.raises(google_contacts.ContactsError):
        client.list_groups()



def test_transport_does_not_follow_redirects_and_write_failure_is_uncertain(monkeypatch):
    calls = []

    class Opener:
        def open(self, request, timeout):
            calls.append(request)
            raise OSError("private server response")

    monkeypatch.setattr(google_contacts.urllib.request, "build_opener",
                        lambda handler: Opener() if isinstance(handler, google_auth._NoRedirect) else None)
    with pytest.raises(google_contacts.ContactsWriteUncertain, match="may have reached"):
        google_contacts._request("POST", "/people:createContact", {}, "sensitive", {"names": []})
    assert calls[0].full_url.startswith("https://people.googleapis.com/v1/")
    assert json.loads(calls[0].data) == {"names": []}
    with pytest.raises(google_contacts.ContactsError) as error:
        google_contacts._request("GET", "/people/me/connections", {}, "sensitive")
    assert "private" not in str(error.value)


@pytest.mark.parametrize("status", [401, 403])
def test_transport_distinguishes_permission_failures(monkeypatch, status):
    class Opener:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(request.full_url, status, "private", {}, None)

    monkeypatch.setattr(google_contacts.urllib.request, "build_opener", lambda handler: Opener())
    with pytest.raises(google_contacts.ContactsAuthError):
        google_contacts._request("GET", "/people/me/connections", {}, "token")


def test_authorize_then_read_and_write_with_bound_token(monkeypatch):
    monkeypatch.setattr(google_auth, "_receive_authorization",
                        lambda *args: ("code", "verifier", "redirect"))
    cache = Cache()
    auth = google_auth.GoogleAuthorization(
        "client", "secret", cache, contacts=True,
        post=lambda *args: {"access_token": "access", "refresh_token": "refresh",
                            "expires_in": 3600, "scope": " ".join(google_auth.CONTACTS_SCOPES)},
        verify_identity=lambda *args: "verified-account",
    )
    auth.connect(consent=True)
    calls = []

    def request(method, path, query, token, body=None):
        assert token == "access"
        calls.append((method, path))
        return {"connections": [PERSON]} if method == "GET" else {}

    client = google_contacts.GoogleContacts(auth, request=request)
    person = client.list()[0]
    client.update_fields(google_contacts.FullContact(person),
                         {"emailAddresses": [{"value": "changed@example.invalid", "type": "work"}]},
                         confirmed=True)
    client.create("New", "Contact", "", confirmed=True)
    client.delete(person, confirmed=True)
    assert calls == [("GET", "/people/me/connections"),
                     ("PATCH", "/people/c123:updateContact"),
                     ("POST", "/people:createContact"),
                     ("DELETE", "/people/c123:deleteContact")]
    cache.value["subject"] = "different-account"
    with pytest.raises(google_auth.GoogleAuthError, match="account changed"):
        client.list()
