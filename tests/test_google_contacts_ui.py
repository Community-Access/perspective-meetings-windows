import sys
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx dialog")
wx = pytest.importorskip("wx")

from perspective_meetings import google_contacts_ui as ui
from perspective_meetings.google_auth import GoogleAuthError, GooglePermissionsError
from perspective_meetings.google_contacts import (
    ContactsAuthError,
    ContactsWriteUncertain,
    FullContact,
    GroupCatalog,
)


@pytest.fixture
def app():
    return wx.GetApp() or wx.App(False)


class Service:
    def __init__(self):
        self.calls = []

    def connect(self, cancel):
        self.calls.append(("connect", threading.get_ident()))
        return object()

    def list(self, auth, cancel):
        self.calls.append(("list", threading.get_ident()))
        return ({"resourceName": "people/c1",
                 "metadata": {"sources": [{"type": "CONTACT", "id": "c1", "etag": "v1"}]},
                 "names": [{"displayName": "Test",
                 "givenName": "Test"}], "emailAddresses": [{"value": "test@example.invalid"}]},)

    def create(self, auth, fields, cancel):
        self.calls.append(("create", threading.get_ident(), fields))

    def get(self, auth, person, cancel):
        self.calls.append(("get", threading.get_ident(), person))
        return person

    def update(self, auth, person, changes, cancel):
        self.calls.append(("update", threading.get_ident(), person, changes))

    def delete(self, auth, person, cancel):
        self.calls.append(("delete", threading.get_ident(), person))

def finish(dialog):
    dialog._future.result(timeout=5)
    dialog._on_timer(None)


def test_contacts_uses_shared_contacts_grant(monkeypatch, tmp_path):
    seen = []
    class Auth:
        def account_subject(self):
            return "subject"
    auth = Auth()

    class Account:
        def __init__(self, path):
            assert path == tmp_path

        def restore(self, kind):
            seen.append(kind)
            return auth

    monkeypatch.setattr(ui, "SharedGoogleAccount", Account)
    assert ui.ContactsService(tmp_path).connect(threading.Event()) is auth
    assert seen == ["contacts"]


def test_service_rejects_account_switch_until_reconnected(monkeypatch, tmp_path):
    class Auth:
        subject = "first"
        def account_subject(self):
            return self.subject
    auth = Auth()
    class Account:
        def __init__(self, path):
            pass
        def restore(self, kind):
            return auth
    monkeypatch.setattr(ui, "SharedGoogleAccount", Account)
    service = ui.ContactsService(tmp_path)
    service.connect(threading.Event())
    auth.subject = "second"
    with pytest.raises(GoogleAuthError, match="account changed"):
        service.list(auth, threading.Event())
    service.connect(threading.Event())
    assert service.subject == "second"


@pytest.mark.parametrize("key", [wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER])
def test_enter_on_selected_contact_starts_edit_load(app, tmp_path, key):
    service = Service()
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=service)
    try:
        finish(dialog)
        finish(dialog)
        dialog.contacts.SetSelection(0)
        dialog.on_select(None)
        event = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        event.SetKeyCode(key)
        dialog.on_contacts_key(event)
        assert dialog._action == "edit_load"
        dialog._future.result(timeout=5)
        assert service.calls[-1][0] == "get"
        dialog._future = None
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_shared_account_drives_calendar_and_contacts_independently(monkeypatch, tmp_path):
    from perspective_meetings import google_beta_ui
    from perspective_meetings.google_auth import GoogleAuthError, GoogleAuthorization
    from perspective_meetings.google_shared_account import SharedGoogleAccount

    def authorize(auth, *, consent, expected_subject=None, cancel_event=None):
        assert consent and expected_subject in (None, "same-account")
        auth.cache.save({
            "client_id": auth.client_id, "subject": "same-account",
            "access_token": "test-token", "refresh_token": "test-refresh",
            "expires_at": time.time() + 3600, "scopes": list(auth.scopes),
        })
        return "same-account"

    class Calendar:
        def __init__(self, auth, calendar, **kwargs):
            self.auth = auth

        def list_calendars(self):
            assert self.auth.access_token() == "test-token"
            return ({"id": "test-calendar"},)

    class Contacts:
        def __init__(self, auth, **kwargs):
            self.auth = auth

        def list(self):
            assert self.auth.access_token() == "test-token"
            return ({"resourceName": "people/test"},)

    monkeypatch.setattr(GoogleAuthorization, "connect", authorize)
    monkeypatch.setattr(google_beta_ui, "GoogleCalendar", Calendar)
    monkeypatch.setattr(ui, "GoogleContacts", Contacts)
    account = SharedGoogleAccount(tmp_path)
    account.authorize("client", "secret", "calendar_write", consent=True)
    account.authorize(None, None, "contacts", consent=True)
    cancel = threading.Event()
    calendar_auth, calendars = google_beta_ui.GoogleBetaService(tmp_path).connect(cancel)
    contacts = ui.ContactsService(tmp_path)
    contacts_auth = contacts.connect(cancel)
    assert calendar_auth.account_subject() == contacts_auth.account_subject()
    assert calendars == ({"id": "test-calendar"},)
    assert contacts.list(contacts_auth, cancel) == ({"resourceName": "people/test"},)
    account.disconnect("calendar_write")
    with pytest.raises(GoogleAuthError):
        calendar_auth.access_token()
    assert contacts.list(contacts_auth, cancel) == ({"resourceName": "people/test"},)


def test_consent_browse_write_disconnect_off_thread(app, monkeypatch, tmp_path):
    prompts, answer = [], [wx.NO]
    monkeypatch.setattr(wx, "MessageBox", lambda text, *args: prompts.append(text) or answer[0])
    monkeypatch.setattr(ui, "_confirm_write", lambda parent, text, action: answer[0] == wx.YES)
    class Editor:
        def __init__(self, parent, person):
            self.changes = {"emailAddresses": [{"value": "new@example.invalid"}]}
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ShowModal(self):
            return wx.ID_OK
    monkeypatch.setattr(ui, "ContactEditorDialog", Editor)
    service = Service()
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=service)
    try:
        finish(dialog)
        finish(dialog)
        assert all(call[1] != threading.get_ident() for call in service.calls)
        dialog.search.ChangeValue("test@example.invalid")
        dialog.on_search(None)
        assert dialog.contacts.GetCount() == 1
        dialog.search.ChangeValue("not found")
        dialog.on_search(None)
        assert dialog.contacts.GetCount() == 0
        dialog.search.ChangeValue("")
        dialog.on_search(None)
        dialog.contacts.SetSelection(0)
        dialog.on_select(None)
        assert "test@example.invalid" in dialog.details.GetValue()
        assert dialog.email.GetValue() == ""
        dialog.given.SetValue("New")
        dialog.email.SetValue("new@example.invalid")
        answer[0] = wx.NO
        dialog.on_update(None)
        finish(dialog)
        assert service.calls[-1][0] == "get"
        answer[0] = wx.YES
        dialog.on_update(None)
        finish(dialog)
        finish(dialog)
        assert service.calls[-1][0] == "list"
        assert service.calls[-2][0] == "update"
        finish(dialog)
        dialog.given.SetValue("Created")
        dialog.email.SetValue("new@example.invalid")
        dialog.on_create(None)
        finish(dialog)
        assert service.calls[-2][0] == "create"
        finish(dialog)
        dialog.contacts.SetSelection(0)
        answer[0] = wx.NO
        dialog.on_delete(None)
        assert service.calls[-1][0] != "delete"
        answer[0] = wx.YES
        dialog.on_delete(None)
        finish(dialog)
        assert service.calls[-2][0] == "delete"
        finish(dialog)
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_entry_editor_preserves_unedited_properties_and_multiple_values(app):
    person = {
        "metadata": {"sources": [{"type": "CONTACT", "id": "c1", "etag": "v1"}]},
        "emailAddresses": [
            {"value": "one@example.invalid", "type": "custom", "displayName": "One"},
            {"value": "two@example.invalid", "type": "work"},
        ],
    }
    editor = ui.ContactEditorDialog(None, person)
    try:
        editor.field.SetSelection(editor.fields.index("emailAddresses"))
        editor.on_field(None)
        assert editor.entries.GetCount() == 2
        entry = ui.ContactEntryDialog(editor, "emailAddresses", editor.values[0])
        try:
            entry.controls["value"].SetValue("changed@example.invalid")
            editor.values[0] = entry.value()
        finally:
            entry.Destroy()
        editor.save_values()
        assert editor.changes["emailAddresses"] == [
            {"value": "changed@example.invalid", "type": "custom", "displayName": "One"},
            {"value": "two@example.invalid", "type": "work"},
        ]
        editor.entries.SetSelection(1)
        editor.on_remove(None)
        assert len(editor.changes["emailAddresses"]) == 1
        assert person["emailAddresses"][1]["type"] == "work"
    finally:
        editor.Destroy()
        app.ProcessPendingEvents()


def test_organization_editor_changes_dates_status_and_fraction(app):
    entry = {"name": "Company", "startDate": {"year": 2020}, "current": False,
             "fullTimeEquivalentMillipercent": 0}
    dialog = ui.ContactEntryDialog(None, "organizations", entry)
    try:
        assert dialog.value() == entry
        dialog.controls["startDate.month"].SetValue("2")
        dialog.controls["current"].SetSelection(1)
        dialog.controls["fullTimeEquivalentMillipercent"].SetValue("50000")
        assert dialog.value() == {
            "name": "Company", "startDate": {"year": 2020, "month": 2},
            "current": True, "fullTimeEquivalentMillipercent": 50000,
        }
        dialog.controls["startDate.month"].SetValue("13")
        with pytest.raises(ValueError):
            dialog.value()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_birthday_editor_preserves_and_edits_text_and_date_independently(app):
    entry = {"date": {"month": 2, "day": 29}, "text": "No matching date required"}
    dialog = ui.ContactEntryDialog(None, "birthdays", entry)
    try:
        assert dialog.value() == entry
        dialog.controls["date.day"].SetValue("28")
        assert dialog.value() == {
            "date": {"month": 2, "day": 28}, "text": "No matching date required"}
        dialog.controls["text"].SetValue("Other birthday text")
        assert dialog.value() == {
            "date": {"month": 2, "day": 28}, "text": "Other birthday text"}
        dialog.controls["date.month"].SetValue("")
        with pytest.raises(ValueError):
            dialog.value()
        assert "Text: No matching date required" in ui._describe([entry], "birthdays")
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_birthday_confirmation_shows_old_and_new_text(app, monkeypatch, tmp_path):
    person = FullContact({
        "resourceName": "people/c1",
        "metadata": {"sources": [{"type": "CONTACT", "id": "c1", "etag": "v1"}]},
        "birthdays": [{"date": {"month": 2, "day": 29}, "text": "Old text"}],
    })
    class Editor:
        def __init__(self, *args):
            self.changes = {"birthdays": [{"date": {"month": 2, "day": 29}, "text": "New text"}]}
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ShowModal(self):
            return wx.ID_OK
    prompts = []
    monkeypatch.setattr(ui, "ContactEditorDialog", Editor)
    monkeypatch.setattr(ui, "_confirm_write",
                        lambda parent, text, action: prompts.append(text) or False)
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=Service())
    try:
        finish(dialog)
        finish(dialog)
        dialog._edit_loaded(person)
        assert "Text: Old text" in prompts[-1] and "Text: New text" in prompts[-1]
        assert dialog._future is None
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_primary_dialog_lists_primary_and_rejects_missing_source(app):
    source = {"type": "CONTACT", "id": "c1"}
    person = FullContact({
        "metadata": {"sources": [{"type": "CONTACT", "id": "c1", "etag": "v1"}]},
        "emailAddresses": [
            {"value": "a", "metadata": {"source": source, "sourcePrimary": True}},
            {"value": "b", "metadata": {"source": source}},
        ],
    })
    dialog = ui.ContactPrimaryDialog(None, person)
    try:
        dialog.field.SetSelection(dialog.fields.index("emailAddresses"))
        dialog.on_field(None)
        assert "(primary)" in dialog.entries.GetString(0)
        dialog.entries.SetSelection(0)
        dialog.on_ok(None)
        assert "already primary" in dialog.status.GetLabel()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_photo_remove_confirms_unprotected_write_off_thread(app, monkeypatch, tmp_path):
    class PhotosService(Service):
        def prepare_photo(self, auth, person, path, cancel):
            self.calls.append(("prepare_photo", threading.get_ident(), path))
            return FullContact(person), None
        def update_photo(self, auth, person, data, cancel):
            self.calls.append(("update_photo", threading.get_ident(), data))

    prompts, confirmed = [], [False]
    monkeypatch.setattr(ui, "_confirm_write",
                        lambda parent, text, action: prompts.append(text) or confirmed[0])
    service = PhotosService()
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=service)
    try:
        finish(dialog)
        finish(dialog)
        dialog.contacts.SetSelection(0)
        dialog.on_select(None)
        dialog.on_photo_remove(None)
        finish(dialog)
        assert "does not provide a photo version check" in prompts[-1]
        assert not any(call[0] == "update_photo" for call in service.calls)
        confirmed[0] = True
        dialog.on_photo_remove(None)
        finish(dialog)
        finish(dialog)
        assert service.calls[-2][0] == "update_photo"
        assert service.calls[-2][1] != threading.get_ident()
        assert service.calls[-2][-1] is None
        finish(dialog)
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_photo_replace_uses_selected_bytes_and_warns(app, monkeypatch, tmp_path):
    photo = b"\xff\xd8\xfftest"
    class PhotosService(Service):
        def prepare_photo(self, auth, person, path, cancel):
            self.calls.append(("prepare_photo", threading.get_ident(), path))
            return FullContact(person), photo
        def update_photo(self, auth, person, data, cancel):
            self.calls.append(("update_photo", threading.get_ident(), data))
    class FileDialog:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ShowModal(self):
            return wx.ID_OK
        def GetPath(self):
            return str(tmp_path / "chosen.jpg")
    prompts = []
    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    monkeypatch.setattr(ui, "_confirm_write",
                        lambda parent, text, action: prompts.append(text) or True)
    service = PhotosService()
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=service)
    try:
        finish(dialog)
        finish(dialog)
        dialog.contacts.SetSelection(0)
        dialog.on_select(None)
        dialog.on_photo_replace(None)
        finish(dialog)
        assert "chosen.jpg" in prompts[-1] and "version check" in prompts[-1]
        finish(dialog)
        assert service.calls[-2][0] == "update_photo" and service.calls[-2][-1] == photo
        finish(dialog)
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_draft_group_dialog_selects_named_groups(app):
    groups = GroupCatalog((
        {"resourceName": "contactGroups/a", "displayName": "Friends", "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/b", "displayName": "Friends", "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/starred", "displayName": "Starred",
         "groupType": "SYSTEM_CONTACT_GROUP"},
    ))
    dialog = ui.DraftGroupsDialog(None, groups, frozenset({"contactGroups/a"}))
    try:
        assert dialog.labels == ["Friends (1 of 2)", "Friends (2 of 2)"]
        dialog.choices.Check(1, True)
        assert dialog.selected() == frozenset({"contactGroups/a", "contactGroups/b"})
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_grouped_create_uses_draft_and_confirms_names(app, monkeypatch, tmp_path):
    groups = GroupCatalog((
        {"resourceName": "contactGroups/a", "displayName": "Friends", "groupType": "USER_CONTACT_GROUP"},
    ))
    class GroupsService(Service):
        def list_groups(self, auth, cancel):
            return groups
        def create_grouped(self, auth, fields, catalog, selected, cancel):
            self.calls.append(("create_grouped", threading.get_ident(), fields, catalog, selected))
    class GroupsEditor:
        def __init__(self, *args):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ShowModal(self):
            return wx.ID_OK
        def selected(self):
            return frozenset({"contactGroups/a"})
    class Editor:
        def __init__(self, *args):
            self.changes = {}
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ShowModal(self):
            return wx.ID_OK
    prompts = []
    monkeypatch.setattr(ui, "DraftGroupsDialog", GroupsEditor)
    monkeypatch.setattr(ui, "ContactEditorDialog", Editor)
    monkeypatch.setattr(ui, "_confirm_write",
                        lambda parent, text, action: prompts.append(text) or True)
    service = GroupsService()
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=service)
    try:
        finish(dialog)
        finish(dialog)
        dialog.given.SetValue("New")
        dialog.on_new_groups(None)
        finish(dialog)
        dialog.on_create(None)
        assert "Groups: Friends" in prompts[-1]
        assert "contactGroups/" not in prompts[-1]
        finish(dialog)
        call = next(call for call in service.calls if call[0] == "create_grouped")
        assert call[2]["names"][0]["givenName"] == "New"
        assert call[-1] == frozenset({"contactGroups/a"})
        finish(dialog)
        assert not dialog._draft_group_selection
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_primary_update_confirmed_and_off_thread(app, monkeypatch, tmp_path):
    source = {"type": "CONTACT", "id": "c1"}
    class PrimaryService(Service):
        def get(self, auth, person, cancel):
            return FullContact(dict(person, emailAddresses=[
                {"value": "a", "metadata": {"source": source, "sourcePrimary": True}},
                {"value": "b", "metadata": {"source": source}}]))
        def update_primary(self, auth, person, field, index, cancel):
            self.calls.append(("update_primary", threading.get_ident(), field, index))
    class Selection:
        def __init__(self, value):
            self.value = value
        def GetSelection(self):
            return self.value
    class Editor:
        def __init__(self, *args):
            self.fields = ["emailAddresses"]
            self.field, self.entries = Selection(0), Selection(1)
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ShowModal(self):
            return wx.ID_OK
    prompts = []
    monkeypatch.setattr(ui, "ContactPrimaryDialog", Editor)
    monkeypatch.setattr(ui, "_confirm_write",
                        lambda parent, text, action: prompts.append(text) or True)
    service = PrimaryService()
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=service)
    try:
        finish(dialog)
        finish(dialog)
        dialog.contacts.SetSelection(0)
        dialog.on_select(None)
        dialog.on_primary(None)
        finish(dialog)
        assert "Previous: Value: a" in prompts[-1] and "New: Value: b" in prompts[-1]
        finish(dialog)
        call = next(call for call in service.calls if call[0] == "update_primary")
        assert call[1] != threading.get_ident() and call[2:] == ("emailAddresses", 1)
        finish(dialog)
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_group_dialog_displays_names_and_protects_unknown_and_system_groups(app):
    person = FullContact({
        "metadata": {"sources": [{"type": "CONTACT", "id": "c1", "etag": "v1"}]},
        "memberships": [
            {"contactGroupMembership": {"contactGroupResourceName": "contactGroups/a"}},
            {"contactGroupMembership": {"contactGroupResourceName": "contactGroups/myContacts"}},
            {"contactGroupMembership": {"contactGroupResourceName": "contactGroups/missing"}},
        ],
    })
    catalog = GroupCatalog((
        {"resourceName": "contactGroups/a", "displayName": "Friends", "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/b", "displayName": "Friends", "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/myContacts", "displayName": "My contacts",
         "groupType": "SYSTEM_CONTACT_GROUP"},
    ))
    dialog = ui.ContactGroupsDialog(None, person, catalog)
    try:
        assert dialog.labels == ["Friends (1 of 2)", "Friends (2 of 2)"]
        assert dialog.choices.IsChecked(0) and not dialog.choices.IsChecked(1)
        assert dialog.protected.GetStrings() == ["My contacts (retained)", "Unavailable group (retained)"]
        dialog.choices.Check(0, False)
        dialog.choices.Check(1, True)
        assert dialog.selected() == frozenset({"contactGroups/b"})
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_group_edit_fetches_off_thread_and_confirms_names(app, monkeypatch, tmp_path):
    catalog = GroupCatalog((
        {"resourceName": "contactGroups/a", "displayName": "Work", "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/b", "displayName": "Friends", "groupType": "USER_CONTACT_GROUP"},
    ))
    class GroupsService(Service):
        def prepare_groups(self, auth, person, cancel):
            self.calls.append(("prepare_groups", threading.get_ident()))
            return FullContact(dict(person, memberships=[
                {"contactGroupMembership": {"contactGroupResourceName": "contactGroups/a"}}
            ])), catalog
        def update_groups(self, auth, person, groups, selected, cancel):
            self.calls.append(("update_groups", threading.get_ident(), person, groups, selected))

    class Editor:
        def __init__(self, *args):
            self.labels = ["Work", "Friends"]
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ShowModal(self):
            return wx.ID_OK
        def selected(self):
            return frozenset({"contactGroups/b"})

    prompts, confirmed = [], [False]
    monkeypatch.setattr(ui, "ContactGroupsDialog", Editor)
    monkeypatch.setattr(ui, "_confirm_write",
                        lambda parent, text, action: prompts.append(text) or confirmed[0])
    service = GroupsService()
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=service)
    try:
        finish(dialog)
        finish(dialog)
        dialog.contacts.SetSelection(0)
        dialog.on_select(None)
        dialog.on_groups(None)
        finish(dialog)
        assert "Add: Friends" in prompts[-1] and "Remove: Work" in prompts[-1]
        assert "contactGroups/" not in prompts[-1]
        assert not any(call[0] == "update_groups" for call in service.calls)
        confirmed[0] = True
        dialog.on_groups(None)
        finish(dialog)
        finish(dialog)
        assert service.calls[-2][0] == "update_groups"
        assert service.calls[-2][-1] == frozenset({"contactGroups/b"})
        assert service.calls[-2][1] != threading.get_ident()
        finish(dialog)
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_enter_on_entry_opens_editor(app, monkeypatch):
    person = {
        "metadata": {"sources": [{"type": "CONTACT", "id": "c1", "etag": "v1"}]},
        "emailAddresses": [{"value": "one@example.invalid"}],
    }
    editor = ui.ContactEditorDialog(None, person)
    calls = []

    class Entry:
        def __init__(self, _parent, field, entry):
            calls.append((field, entry))
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ShowModal(self):
            return wx.ID_CANCEL

    monkeypatch.setattr(ui, "ContactEntryDialog", Entry)
    try:
        editor.field.SetSelection(editor.fields.index("emailAddresses"))
        editor.on_field(None)
        editor.entries.SetSelection(0)
        event = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        event.SetKeyCode(wx.WXK_RETURN)
        editor.on_entry_key(event)
        assert calls == [("emailAddresses", {"value": "one@example.invalid"})]
    finally:
        editor.Destroy()
        app.ProcessPendingEvents()


def test_date_editor_preserves_partial_dates_and_validates(app):
    entry = {"date": {"year": 0, "month": 2, "day": 29},
             "type": "custom", "formattedType": "Custom"}
    dialog = ui.ContactEntryDialog(None, "events", entry)
    try:
        assert dialog.value() == entry
        dialog.controls["type"].SetValue("anniversary")
        assert dialog.value()["date"] == entry["date"]
        dialog.controls["date.day"].SetValue("30")
        with pytest.raises(ValueError, match="calendar date"):
            dialog.value()
        dialog.controls["date.month"].SetValue("")
        dialog.controls["date.day"].SetValue("")
        dialog.controls["date.year"].SetValue("2024")
        assert dialog.value()["date"] == {"year": 2024}
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_search_preserves_create_draft_and_broader_create(app, monkeypatch, tmp_path):
    confirms = []
    answer = [False]
    monkeypatch.setattr(ui, "_confirm_write",
                        lambda parent, text, action: confirms.append(text) or answer[0])

    class Editor:
        def __init__(self, parent, person):
            self.changes = {
                "phoneNumbers": [{"value": "555", "type": "home"}],
                "events": [{"date": {"month": 2, "day": 29}, "type": "anniversary"}],
            }
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ShowModal(self):
            return wx.ID_OK

    monkeypatch.setattr(ui, "ContactEditorDialog", Editor)
    service = Service()
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=service)
    try:
        finish(dialog)
        finish(dialog)
        dialog.given.SetValue("Draft")
        dialog.family.SetValue("Person")
        dialog.email.SetValue("draft@example.invalid")
        dialog.search.SetValue("none")
        assert (dialog.given.GetValue(), dialog.family.GetValue(), dialog.email.GetValue()) == (
            "Draft", "Person", "draft@example.invalid")
        dialog.on_create(None)
        assert "Phone numbers" in confirms[-1]
        assert dialog._create_draft["events"][0]["date"] == {"month": 2, "day": 29}
        assert dialog._future is None
        answer[0] = True
        dialog.on_create(None)
        finish(dialog)
        created = next(call[2] for call in service.calls if call[0] == "create")
        assert created["phoneNumbers"] == [{"value": "555", "type": "home"}]
        assert created["events"][0]["date"] == {"month": 2, "day": 29}
        finish(dialog)
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_partial_grant_is_visible(app, monkeypatch, tmp_path):
    class Denied(Service):
        def connect(self, *args):
            raise GooglePermissionsError("Google did not grant all required permissions.")

    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=Denied())
    try:
        with pytest.raises(GooglePermissionsError):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        assert "Preferences Accounts" in dialog.status.GetValue()
        assert dialog.auth is None
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


@pytest.mark.parametrize("error_type", [GoogleAuthError, GooglePermissionsError, ContactsAuthError])
def test_refresh_reacquires_account_after_auth_failure(app, tmp_path, error_type):
    class Reauthorized(Service):
        def __init__(self):
            super().__init__()
            self.accounts = [object(), object()]
            self.fail = True

        def connect(self, cancel):
            auth = self.accounts.pop(0)
            self.calls.append(("connect", threading.get_ident(), auth))
            return auth

        def list(self, auth, cancel):
            self.calls.append(("list", threading.get_ident(), auth))
            if self.fail:
                self.fail = False
                raise error_type("Access changed")
            return ()

    service = Reauthorized()
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=service)
    try:
        finish(dialog)
        with pytest.raises(error_type):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        assert dialog.auth is None
        dialog.on_load(None)
        finish(dialog)
        finish(dialog)
        assert [call[0] for call in service.calls] == ["connect", "list", "connect", "list"]
        assert service.calls[2][2] is service.calls[3][2]
        assert service.calls[0][2] is not service.calls[2][2]
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_uncertain_write_requires_check_and_hides_provider_details(app, monkeypatch, tmp_path):
    class Failed(Service):
        def create(self, *args):
            raise ContactsWriteUncertain("sensitive contact data")

    messages = []
    class Editor:
        def __init__(self, *args):
            self.changes = {}
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ShowModal(self):
            return wx.ID_OK

    monkeypatch.setattr(wx, "MessageBox", lambda text, *args: messages.append(text) or wx.YES)
    monkeypatch.setattr(ui, "_confirm_write", lambda *args: True)
    monkeypatch.setattr(ui, "ContactEditorDialog", Editor)
    dialog = ui.GoogleContactsDialog(None, tmp_path, service=Failed())
    try:
        finish(dialog)
        finish(dialog)
        dialog.given.SetValue("Test")
        dialog.on_create(None)
        with pytest.raises(ContactsWriteUncertain):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        assert "may have reached Google" in messages[-1]
        assert "sensitive" not in messages[-1]
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()
