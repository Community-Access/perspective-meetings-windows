"""Google Contacts, separate from local and iCloud contacts."""

import copy
import os
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import wx

from .context_help import bind_context_help, standard_buttons
from .google_auth import (
    GoogleAuthError,
    GooglePermissionsError,
)
from .google_beta_ui import _confirm_write
from .google_contacts import (
    DATE_FIELDS,
    DATE_KEYS,
    EDITABLE,
    HIDDEN_WRITABLE,
    SINGLETONS,
    ContactsAuthError,
    ContactsError,
    ContactsWriteUncertain,
    GoogleContacts,
    _validate_entry,
    editable_values,
    membership_options,
    new_contact_fields,
    new_contact_memberships,
    plan_memberships,
    plan_primary,
    read_photo,
    validate_create_fields,
)
from .google_shared_account import SharedGoogleAccount
from .google_ui import _text


class ContactsService:
    def __init__(self, data_dir):
        self.account = SharedGoogleAccount(data_dir)
        self.subject = None

    def connect(self, cancel):
        auth = self.account.restore("contacts")
        self.subject = auth.account_subject()
        return auth

    def _client(self, auth, cancel):
        if self.subject is None:
            raise GoogleAuthError("Connect this Google account before synchronizing.")
        return GoogleContacts(auth, cancel_event=cancel, expected_subject=self.subject)

    def list(self, auth, cancel):
        return self._client(auth, cancel).list()

    def create(self, auth, fields, cancel):
        return self._client(auth, cancel).create_fields(fields, confirmed=True)

    def create_grouped(self, auth, fields, groups, selected, cancel):
        return self._client(auth, cancel).create_fields(
            fields, confirmed=True, groups=groups, selected=selected)

    def list_groups(self, auth, cancel):
        return self._client(auth, cancel).list_groups()

    def get(self, auth, person, cancel):
        return self._client(auth, cancel).get(person)

    def prepare_groups(self, auth, person, cancel):
        client = self._client(auth, cancel)
        return client.get(person), client.list_groups()

    def update_groups(self, auth, person, groups, selected, cancel):
        return self._client(auth, cancel).update_memberships(
            person, groups, selected, confirmed=True)

    def update_primary(self, auth, person, field, index, cancel):
        return self._client(auth, cancel).update_primary(
            person, field, index, confirmed=True)

    def prepare_photo(self, auth, person, path, cancel):
        data = read_photo(path) if path is not None else None
        return self._client(auth, cancel).get(person), data

    def update_photo(self, auth, person, data, cancel):
        client = self._client(auth, cancel)
        if data is None:
            return client.delete_photo(person, confirmed=True)
        return client.update_photo(person, data, confirmed=True)

    def update(self, auth, person, changes, cancel):
        return self._client(auth, cancel).update_fields(
            person, changes, confirmed=True)

    def delete(self, auth, person, cancel):
        return self._client(auth, cancel).delete(person, confirmed=True)

def _values(person, field, key):
    values = person.get(field, [])
    if not isinstance(values, list):
        return []
    return [_text(item.get(key), 500) for item in values if isinstance(item, dict)]


def _label(person):
    names = _values(person, "names", "displayName")
    emails = _values(person, "emailAddresses", "value")
    return (next((x for x in names if x), "") or next((x for x in emails if x), "")
            or "(Unnamed contact)")


def _human(value):
    return re.sub(r"(?<!^)(?=[A-Z])", " ", value).capitalize()


def _describe(values, field):
    if not values:
        return "(none)"
    def describe_item(item):
        parts = []
        for key in EDITABLE[field]:
            if key in DATE_KEYS and isinstance(item.get(key), dict):
                parts.extend(f"{_human(key)} {_human(part)}: {item[key][part]}"
                             for part in ("year", "month", "day") if part in item[key])
            elif key in item and item[key] != "":
                parts.append(f"{_human(key)}: {item[key]}")
        return "; ".join(parts) or "(empty entry)"
    return "\n".join(describe_item(item) for item in values)


class ContactEntryDialog(wx.Dialog):
    def __init__(self, parent, field, entry):
        super().__init__(parent, title=f"Edit {_human(field)} entry",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.entry = copy.deepcopy(entry)
        self.field = field
        self.controls = {}
        self.initial = {}
        self.unsafe = False
        root = wx.BoxSizer(wx.VERTICAL)
        scroll = wx.ScrolledWindow(self, style=wx.VSCROLL)
        scroll.SetScrollRate(0, 10)
        form = wx.BoxSizer(wx.VERTICAL)
        keys = [part for key in EDITABLE[field] for part in
                (tuple(f"{key}.{part}" for part in ("year", "month", "day"))
                 if key in DATE_KEYS else (key,))]
        if field in DATE_FIELDS:
            form.Add(wx.StaticText(scroll, label="Enter a year, year and month, month and day, "
                                   "or complete date. Leave unknown parts blank or enter 0."),
                     0, wx.ALL, 8)
        if field == "birthdays":
            form.Add(wx.StaticText(scroll, label="Birthday text is independent of the structured date "
                                   "and may differ. The structured date is required."),
                     0, wx.ALL, 8)
        for key in keys:
            label = " ".join(_human(part) for part in key.split("."))
            if field == "birthdays" and key == "text":
                label = "Birthday text (legacy)"
            form.Add(wx.StaticText(scroll, label=label + ":"), 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
            if key == "current":
                control = wx.Choice(scroll, choices=["Not specified", "Yes", "No"])
                control.SetSelection(1 if entry.get(key) is True else
                                     2 if entry.get(key) is False else 0)
                self.initial[key] = control.GetSelection()
                form.Add(control, 0, wx.ALL | wx.EXPAND, 8)
                self.controls[key] = control
                continue
            control = wx.TextCtrl(scroll,
                                  style=wx.TE_MULTILINE if key in ("value", "text", "jobDescription", "formattedValue") else 0)
            control.SetMaxLength(0)
            if "." in key:
                date_key, component = key.split(".")
                date_value = entry.get(date_key, {}).get(component)
                initial = "" if date_value is None else str(date_value)
            elif key == "fullTimeEquivalentMillipercent":
                initial = str(entry[key]) if key in entry else ""
            else:
                initial = entry.get(key, "")
            control.ChangeValue(initial)
            self.initial[key] = control.GetValue()
            if self.initial[key].replace("\r\n", "\n") != initial.replace("\r\n", "\n"):
                self.unsafe = True
            form.Add(control, 0, wx.ALL | wx.EXPAND, 8)
            self.controls[key] = control
        scroll.SetSizer(form)
        root.Add(scroll, 1, wx.EXPAND)
        if self.unsafe:
            root.Add(wx.StaticText(self, label="This entry cannot be displayed safely. "
                                   "Use Google Contacts to edit it."), 0, wx.ALL, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((600, 600)))
        if self.unsafe:
            self.FindWindow(wx.ID_OK).Enable(False)
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        topics = {}
        for key, control in self.controls.items():
            if key == "current":
                topics[control] = ("Whether this is a current organization: Yes, No, or Not "
                                   "specified to leave it unset.")
            elif "." in key:
                date_key, component = key.split(".")
                topics[control] = (f"The {component} of the {_human(date_key).lower()}, as a "
                                   "whole number. Leave it blank or enter 0 if unknown.")
            elif key == "fullTimeEquivalentMillipercent":
                topics[control] = ("How much of full time this role is, in thousandths of a "
                                   "percent: 100000 is full time. Leave it blank if unknown.")
            else:
                label = ("birthday text" if field == "birthdays" and key == "text"
                         else _human(key).lower())
                topics[control] = (f"Edit this entry's {label}. Leave it blank to remove it"
                                   + (". Enter starts a new line." if control.IsMultiLine()
                                      else "."))
        topics.update(standard_buttons(
            self,
            ok="Keep these changes in the contact draft. If a value is not valid, a message "
               "says why and the window stays open.",
            cancel="Close and leave the entry as it was.",
        ))
        bind_context_help(self, topics, "Edit this entry and choose OK to keep the draft. "
                          "No changes are sent to Google until the final confirmation.",
                          title="Contact Entry Help")

    def on_ok(self, _event):
        try:
            self.value()
        except ValueError as error:
            wx.MessageBox(str(error), "Invalid contact entry", wx.OK | wx.ICON_WARNING, self)
            return
        self.EndModal(wx.ID_OK)

    def value(self):
        result = copy.deepcopy(self.entry)
        for key, control in self.controls.items():
            if key == "current":
                selection = control.GetSelection()
                if selection != self.initial[key]:
                    if selection == 0:
                        result.pop(key, None)
                    else:
                        result[key] = selection == 1
                continue
            value = control.GetValue()
            if value != self.initial[key]:
                if "." in key:
                    date_key, component = key.split(".")
                    date = result.setdefault(date_key, {})
                    if value:
                        if not re.fullmatch(r"[0-9]{1,4}", value):
                            raise ValueError("Date components must be whole numbers.")
                        date[component] = int(value)
                    else:
                        date.pop(component, None)
                        if not date and date_key != "date":
                            result.pop(date_key, None)
                elif key == "fullTimeEquivalentMillipercent":
                    if value:
                        if not re.fullmatch(r"[0-9]{1,10}", value):
                            raise ValueError("Enter a nonnegative full-time equivalent in millipercent.")
                        result[key] = int(value)
                    else:
                        result.pop(key, None)
                elif value:
                    result[key] = value
                else:
                    result.pop(key, None)
        _validate_entry(self.field, result)
        return result


class ContactEditorDialog(wx.Dialog):
    """Edit complete collections locally; no write occurs until the final confirmation."""

    def __init__(self, parent, person):
        super().__init__(parent, title="Edit Google contact",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.person = person
        self.changes = {}
        self.fields = list(EDITABLE)
        self.current = None
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Choose a field, then add, edit or remove its entries. "
                               "Other contact fields are not changed."), 0, wx.ALL, 8)
        root.Add(wx.StaticText(self, label="Contact &field:"), 0, wx.LEFT, 8)
        self.field = wx.Choice(self, choices=[_human(key) for key in self.fields])
        root.Add(self.field, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="E&ntries:"), 0, wx.LEFT, 8)
        self.entries = wx.ListBox(self)
        root.Add(self.entries, 1, wx.ALL | wx.EXPAND, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.add = wx.Button(self, label="&Add...")
        self.edit = wx.Button(self, label="&Edit...")
        self.remove = wx.Button(self, label="&Remove")
        for button in (self.add, self.edit, self.remove):
            row.Add(button, 0, wx.RIGHT, 8)
        root.Add(row, 0, wx.ALL, 8)
        self.status = wx.StaticText(self, label="")
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((650, 500)))
        self.field.Bind(wx.EVT_CHOICE, self.on_field)
        self.entries.Bind(wx.EVT_LISTBOX_DCLICK, self.on_edit)
        self.entries.Bind(wx.EVT_KEY_DOWN, self.on_entry_key)
        self.add.Bind(wx.EVT_BUTTON, self.on_add)
        self.edit.Bind(wx.EVT_BUTTON, self.on_edit)
        self.remove.Bind(wx.EVT_BUTTON, self.on_remove)
        self.field.SetSelection(0)
        self.on_field(None)
        bind_context_help(self, {
            self.field: "Choose the contact field to edit.",
            self.entries: "Select an entry, then choose Edit or Remove.",
            self.add: "Add an entry to the selected field.",
            self.edit: "Edit the selected entry.",
            self.remove: "Remove the selected entry from the draft.",
            **standard_buttons(
                self,
                ok="Keep these edits. Nothing is sent to Google until you review and confirm "
                   "the contact.",
                cancel="Close and discard the edits made in this window.",
            ),
        }, "Choose a field and manage its entries. Changes are not sent until "
           "you review and confirm the contact.",
            title="Google Contact Editor Help")

    def on_entry_key(self, event):
        if (event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                and event.GetModifiers() == wx.MOD_NONE):
            self.on_edit(event)
        else:
            event.Skip()

    def on_field(self, _event):
        self.current = self.fields[self.field.GetSelection()]
        try:
            values = self.changes.get(self.current)
            if values is None:
                values = editable_values(self.person, self.current)
            self.values = copy.deepcopy(values)
            self.status.SetLabel("")
            self.add.Enable(not (self.current in SINGLETONS and self.values))
            self.edit.Enable(True)
            self.remove.Enable(True)
        except ContactsError as error:
            self.values = []
            self.status.SetLabel(str(error))
            for button in (self.add, self.edit, self.remove):
                button.Enable(False)
        self.render()

    def render(self):
        self.entries.Clear()
        for value in self.values:
            self.entries.Append(_describe([value], self.current).replace("\n", " "))

    def save_values(self):
        if self.values == editable_values(self.person, self.current):
            self.changes.pop(self.current, None)
        else:
            self.changes[self.current] = copy.deepcopy(self.values)
        self.render()
        self.add.Enable(not (self.current in SINGLETONS and self.values))

    def on_add(self, _event):
        with ContactEntryDialog(self, self.current, {}) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                value = dialog.value()
                if value:
                    self.values.append(value)
                    self.save_values()

    def on_edit(self, _event):
        index = self.entries.GetSelection()
        if index != wx.NOT_FOUND:
            with ContactEntryDialog(self, self.current, self.values[index]) as dialog:
                if dialog.ShowModal() == wx.ID_OK:
                    self.values[index] = dialog.value()
                    self.save_values()

    def on_remove(self, _event):
        index = self.entries.GetSelection()
        if index != wx.NOT_FOUND:
            if set(self.values[index]) & HIDDEN_WRITABLE.get(self.current, set()):
                self.status.SetLabel("This entry has additional details. Remove it in Google Contacts.")
                return
            del self.values[index]
            self.save_values()


def _group_labels(groups):
    names = [group["displayName"] for group in groups]
    counts = Counter(name.casefold() for name in names)
    seen, labels = {}, []
    for name in names:
        key = name.casefold()
        seen[key] = seen.get(key, 0) + 1
        labels.append(f"{name} ({seen[key]} of {counts[key]})" if counts[key] > 1 else name)
    return labels


class ContactGroupsDialog(wx.Dialog):
    def __init__(self, parent, person, groups):
        super().__init__(parent, title="Edit contact groups",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.person, self.groups = person, groups
        self.selectable, self.existing, protected = membership_options(person, groups)
        self.labels = _group_labels(self.selectable)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Select user-created groups. At least one contact group "
                               "must remain. System and unavailable groups are retained."),
                 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="&User-created groups (Space toggles):"), 0, wx.LEFT, 8)
        self.choices = wx.CheckListBox(self, choices=self.labels)
        for index, group in enumerate(self.selectable):
            self.choices.Check(index, group["resourceName"] in self.existing)
        root.Add(self.choices, 1, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="&Protected memberships (read only):"), 0, wx.LEFT, 8)
        self.protected = wx.ListBox(self, choices=list(protected) or ["(None)"])
        root.Add(self.protected, 1, wx.ALL | wx.EXPAND, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((650, 500)))
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        bind_context_help(self, {
            self.choices: "Use arrows and Space to select or clear user-created groups.",
            self.protected: "System, unavailable, duplicate, or otherwise unsafe memberships "
                            "are retained and cannot be changed here.",
            **standard_buttons(
                self,
                ok="Check that at least one group remains, then go on to review the change. "
                   "Nothing is sent to Google before you confirm it.",
                cancel="Close and keep the contact's groups as they are.",
            ),
        }, "Edit user-created contact group memberships. Review and confirm before saving.",
            title="Contact Groups Help")

    def selected(self):
        return frozenset(group["resourceName"] for index, group in enumerate(self.selectable)
                         if self.choices.IsChecked(index))

    def on_ok(self, _event):
        try:
            plan_memberships(self.person, self.groups, self.selected())
        except (ContactsError, ValueError) as error:
            wx.MessageBox(str(error), "Contact groups", wx.OK | wx.ICON_WARNING, self)
            return
        self.EndModal(wx.ID_OK)


class DraftGroupsDialog(wx.Dialog):
    def __init__(self, parent, groups, selected):
        super().__init__(parent, title="Groups for new contact",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.groups = tuple(group for group in groups if group["groupType"] == "USER_CONTACT_GROUP")
        self.labels = _group_labels(self.groups)
        available = {group["resourceName"] for group in self.groups}
        missing = selected - available
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Choose user-created groups for the new contact. "
                               "Leave all unchecked to use Google's default groups."),
                 0, wx.ALL | wx.EXPAND, 8)
        if missing:
            root.Add(wx.StaticText(self, label="Some previously selected groups are unavailable. "
                                   "Choosing OK removes them from the draft."),
                     0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="&Groups (Space toggles):"), 0, wx.LEFT, 8)
        self.choices = wx.CheckListBox(self, choices=self.labels)
        for index, group in enumerate(self.groups):
            self.choices.Check(index, group["resourceName"] in selected)
        root.Add(self.choices, 1, wx.ALL | wx.EXPAND, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((600, 450)))
        bind_context_help(self, {
            self.choices: "Use arrows and Space to select groups.",
            **standard_buttons(
                self,
                ok="Use the checked groups for the new contact. It is created only after you "
                   "confirm.",
                cancel="Close and keep the groups chosen before.",
            ),
        },
                          "Choose user-created groups for the new contact; creation requires confirmation.",
                          title="New Contact Groups Help")

    def selected(self):
        return frozenset(group["resourceName"] for index, group in enumerate(self.groups)
                         if self.choices.IsChecked(index))


class ContactPrimaryDialog(wx.Dialog):
    def __init__(self, parent, person):
        super().__init__(parent, title="Choose primary contact value",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.person = person
        self.fields = list(EDITABLE)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Choose a field and the entry to make primary for "
                               "this contact. A linked profile may have a different primary."),
                 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="Contact &field:"), 0, wx.LEFT, 8)
        self.field = wx.Choice(self, choices=[_human(key) for key in self.fields])
        root.Add(self.field, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="E&ntries:"), 0, wx.LEFT, 8)
        self.entries = wx.ListBox(self)
        root.Add(self.entries, 1, wx.ALL | wx.EXPAND, 8)
        self.status = wx.StaticText(self, label="")
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((650, 500)))
        self.field.Bind(wx.EVT_CHOICE, self.on_field)
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)
        self.field.SetSelection(0)
        self.on_field(None)
        bind_context_help(self, {
            self.field: "Choose the contact field whose primary entry you want to change.",
            self.entries: "Choose an entry, then choose OK to review the change.",
            **standard_buttons(
                self,
                ok="Go on to review making the selected entry primary. Nothing is sent to "
                   "Google before you confirm.",
                cancel="Close and keep the current primary entry.",
            ),
        }, "Choose a contact-source primary value. The change requires confirmation.",
            title="Primary Contact Value Help")

    def on_field(self, _event):
        self.entries.Clear()
        self.status.SetLabel("")
        field = self.fields[self.field.GetSelection()]
        try:
            values = editable_values(self.person, field)
            for index, value in enumerate(values):
                primary = isinstance(value.get("metadata"), dict) and value["metadata"].get("sourcePrimary") is True
                self.entries.Append(f"{index + 1}. {_describe([value], field)}"
                                    + (" (primary)" if primary else ""))
        except ContactsError as error:
            self.status.SetLabel(str(error))

    def on_ok(self, _event):
        try:
            plan_primary(self.person, self.fields[self.field.GetSelection()], self.entries.GetSelection())
        except (ContactsError, ValueError) as error:
            self.status.SetLabel(str(error))
            return
        self.EndModal(wx.ID_OK)


class GoogleContactsDialog(wx.Dialog):
    def __init__(self, parent, data_dir, *, service=None):
        super().__init__(parent, title="Google Contacts",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.service = service or ContactsService(data_dir)
        self.auth = None
        self.people = ()
        self.filtered_people = ()
        self._create_draft = None
        self._draft_groups = None
        self._draft_group_selection = frozenset()
        self._closed = False
        self._future = self._action = None
        self._cancel = Event()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="google-contacts")
        self._timer = wx.Timer(self)
        root = wx.BoxSizer(wx.VERTICAL)
        intro = wx.StaticText(self, label="Contacts are not synced with local or iCloud contacts. "
                              "Configure Contacts access in Preferences Accounts. "
                              "Changes require confirmation.")
        intro.Wrap(self.FromDIP(600))
        root.Add(intro, 0, wx.ALL | wx.EXPAND, 8)

        def field(label, style=0):
            root.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT, 8)
            control = wx.TextCtrl(self, style=style)
            root.Add(control, 0, wx.ALL | wx.EXPAND, 8)
            return control

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.load_button = wx.Button(self, label="&Refresh contacts")
        row.Add(self.load_button, 0, wx.RIGHT, 8)
        root.Add(row, 0, wx.ALL, 8)
        self.search = field("&Search contacts:")
        self.search.SetMaxLength(500)
        root.Add(wx.StaticText(self, label="Google co&ntacts:"), 0, wx.LEFT, 8)
        self.contacts = wx.ListBox(self)
        root.Add(self.contacts, 1, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="Contact deta&ils (read only):"), 0, wx.LEFT, 8)
        self.details = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY)
        root.Add(self.details, 1, wx.ALL | wx.EXPAND, 8)
        self.given = field("&Given name (new contact):")
        self.family = field("&Family name (new contact):")
        self.email = field("&Email (new contact):")
        self.new_groups_button = wx.Button(self, label="Choose groups for new contact...")
        root.Add(self.new_groups_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.create_button = wx.Button(self, label="Cre&ate contact...")
        self.update_button = wx.Button(self, label="&Update selected contact...")
        self.delete_button = wx.Button(self, label="&Delete selected contact...")
        row.Add(self.create_button, 0, wx.RIGHT, 8)
        row.Add(self.update_button, 0, wx.RIGHT, 8)
        row.Add(self.delete_button)
        root.Add(row, 0, wx.ALL, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.groups_button = wx.Button(self, label="Edit contact gr&oups...")
        self.primary_button = wx.Button(self, label="Set &primary...")
        self.photo_button = wx.Button(self, label="Replace p&hoto...")
        self.remove_photo_button = wx.Button(self, label="Remove photo...")
        for button in (self.groups_button, self.primary_button):
            row.Add(button, 0, wx.RIGHT, 8)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for button in (self.photo_button, self.remove_photo_button):
            row.Add(button, 0, wx.RIGHT, 8)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        root.Add(wx.StaticText(self, label="Status:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.status = wx.TextCtrl(self, value="Connecting to Google Contacts.",
                                  style=wx.TE_READONLY)
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 8)
        self.close_button = wx.Button(self, wx.ID_CANCEL, "Close")
        root.Add(self.close_button, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((700, 780)))
        self.SetMinSize(self.FromDIP((500, 500)))
        for button, handler in ((self.load_button, self.on_load),
                                (self.create_button, self.on_create),
                                (self.new_groups_button, self.on_new_groups),
                                (self.update_button, self.on_update),
                                (self.groups_button, self.on_groups),
                                (self.primary_button, self.on_primary),
                                (self.photo_button, self.on_photo_replace),
                                (self.remove_photo_button, self.on_photo_remove),
                                (self.delete_button, self.on_delete),
                                (self.close_button, self.on_close)):
            button.Bind(wx.EVT_BUTTON, handler)
        self.contacts.Bind(wx.EVT_LISTBOX, self.on_select)
        self.contacts.Bind(wx.EVT_LISTBOX_DCLICK, self.on_update)
        self.contacts.Bind(wx.EVT_KEY_DOWN, self.on_contacts_key)
        self.search.Bind(wx.EVT_TEXT, self.on_search)
        self.Bind(wx.EVT_TIMER, self._on_timer, self._timer)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        bind_context_help(self, {
            self.load_button: "Reconnect if necessary and refresh Google contacts. This does not sync local contacts.",
            self.search: "Filter the contacts already loaded in memory by name, email or phone. No new Google request is made.",
            self.contacts: "Select a contact with the arrow keys to view its details. "
                           "Press Enter to edit it.",
            self.details: "Read selected names, email addresses and telephone numbers.",
            self.given: "Given name for a new contact.",
            self.family: "Family name for a new contact.",
            self.email: "Email for a new contact.",
            self.create_button: "Review and confirm creating a Google contact.",
            self.new_groups_button: "Choose user-created groups for the new contact draft.",
            self.update_button: "Load the full selected contact and edit supported fields.",
            self.groups_button: "Load the selected contact and its available groups for editing.",
            self.primary_button: "Choose the primary value for a contact field.",
            self.photo_button: "Choose a JPEG or PNG and confirm replacing the contact photo. "
                               "Google photo changes do not have version protection.",
            self.remove_photo_button: "Confirm removing the contact photo. "
                                      "Google photo changes do not have version protection.",
            self.delete_button: "Review and separately confirm permanently deleting the selected Google contact.",
            self.status: "What is happening now, and the result or error of the last action. "
                         "F6 reads it from anywhere in this window.",
            self.close_button: "Close Google Contacts. While a request is running, the first "
                               "press asks it to stop and the window stays open until it "
                               "finishes.",
        }, "Google Contacts. Press F6 to hear status. F1 does not access Google.",
            title="Google Contacts Help")
        self._enable()
        self.search.SetFocus()
        self.on_connect(None)

    def _set_status(self, message):
        self.status.SetValue(message)
        wx.Accessible.NotifyEvent(wx.ACC_EVENT_OBJECT_VALUECHANGE, self.status, wx.OBJID_CLIENT, wx.ACC_SELF)

    def _on_key(self, event):
        if event.GetKeyCode() == wx.WXK_F6:
            wx.MessageBox(self.status.GetValue(), "Google Contacts status", wx.OK, self)
        else:
            event.Skip()

    def _enable(self):
        idle = self._future is None
        connected = self.auth is not None
        self.load_button.Enable(idle)
        self.create_button.Enable(idle and connected)
        self.new_groups_button.Enable(idle and connected)
        selected = self.contacts.GetSelection() != wx.NOT_FOUND
        self.update_button.Enable(idle and connected and selected)
        self.groups_button.Enable(idle and connected and selected)
        self.primary_button.Enable(idle and connected and selected)
        self.photo_button.Enable(idle and connected and selected)
        self.remove_photo_button.Enable(idle and connected and selected)
        self.delete_button.Enable(idle and connected and selected)
        self.contacts.Enable(idle)

    def _start(self, action, function, *args):
        if self._closed or self._future is not None:
            return
        self._cancel.clear()
        self._action = action
        self._future = self._executor.submit(function, *args, self._cancel)
        self._set_status("Working in the background. Close to request cancellation.")
        self._enable()
        self._timer.Start(100)

    def on_connect(self, _event):
        self._start("connect", self.service.connect)

    def on_contacts_key(self, event):
        if (event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                and event.GetModifiers() == wx.MOD_NONE):
            if self.update_button.IsEnabled():
                self.on_update(event)
        else:
            event.Skip()

    def on_load(self, _event):
        if self.auth:
            self._start("load", self.service.list, self.auth)
        else:
            self.on_connect(_event)

    def on_select(self, _event):
        index = self.contacts.GetSelection()
        if 0 <= index < len(self.filtered_people):
            person = self.filtered_people[index]
            self.details.SetValue("Name: " + _label(person) + "\nEmails: " +
                                  ", ".join(_values(person, "emailAddresses", "value")) +
                                  "\nPhones: " + ", ".join(_values(person, "phoneNumbers", "value")) +
                                  "\nThe contact list may omit additional emails and phones; "
                                  "editing loads the complete contact.")
        self._enable()

    def on_search(self, _event):
        self._clear_selection()
        self._render_contacts()

    def _render_contacts(self):
        query = self.search.GetValue().strip().casefold()
        if query:
            self.filtered_people = tuple(
                person for person in self.people
                if query in " ".join(
                    [_label(person)]
                    + _values(person, "emailAddresses", "value")
                    + _values(person, "phoneNumbers", "value")
                ).casefold()
            )
        else:
            self.filtered_people = self.people
        self.contacts.Clear()
        for person in self.filtered_people:
            self.contacts.Append(_label(person))
        self._set_status(
            f"Showing {len(self.filtered_people)} of {len(self.people)} loaded contacts.")
        self._enable()

    def _clear_selection(self):
        self.contacts.SetSelection(wx.NOT_FOUND)
        self.details.Clear()

    def _selected_person(self):
        index = self.contacts.GetSelection()
        return self.filtered_people[index] if 0 <= index < len(self.filtered_people) else None

    def on_create(self, _event):
        given, family, email = self.given.GetValue(), self.family.GetValue(), self.email.GetValue()
        try:
            baseline = new_contact_fields(given, family, email)
        except ValueError as error:
            self._set_status(str(error))
            return
        if self._create_draft is not None:
            baseline = copy.deepcopy(self._create_draft)
            if not baseline.get("names"):
                baseline["names"] = [{}]
            name = baseline["names"][0]
            name.update(new_contact_fields(given, family, email)["names"][0])
            emails = baseline.setdefault("emailAddresses", [])
            if email.strip():
                if emails:
                    emails[0]["value"] = email.strip()
                else:
                    emails.append({"value": email.strip()})
            elif emails:
                emails.pop(0)
        person = copy.deepcopy(baseline)
        person["metadata"] = {"sources": [{"type": "CONTACT", "id": "draft", "etag": "draft"}]}
        with ContactEditorDialog(self, person) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                self._set_status("Contact creation cancelled.")
                return
            for field, values in dialog.changes.items():
                baseline[field] = copy.deepcopy(values)
        self._create_draft = copy.deepcopy(baseline)
        names = baseline.get("names", [])
        name = names[0] if names else {}
        self.given.ChangeValue(name.get("givenName", ""))
        self.family.ChangeValue(name.get("familyName", ""))
        emails = baseline.get("emailAddresses", [])
        self.email.ChangeValue(emails[0].get("value", "") if emails else "")
        try:
            validate_create_fields(baseline)
        except ValueError as error:
            self._set_status(str(error))
            return
        summary = "\n\n".join(f"{_human(field)}:\n{_describe(values, field)}"
                              for field, values in baseline.items() if values)
        if self._draft_groups is not None:
            try:
                new_contact_memberships(self._draft_groups, self._draft_group_selection)
            except ContactsError as error:
                self._set_status(str(error))
                return
            groups = tuple(g for g in self._draft_groups if g["groupType"] == "USER_CONTACT_GROUP")
            labels = _group_labels(groups)
            chosen = [label for label, group in zip(labels, groups, strict=True)
                      if group["resourceName"] in self._draft_group_selection]
            summary += "\n\nGroups: " + (", ".join(chosen) if chosen else "Google defaults")
        if _confirm_write(self, "Create Google contact?\n\n" + summary, "contact creation"):
            if self._draft_group_selection:
                self._start("create", self.service.create_grouped, self.auth, baseline,
                            self._draft_groups, self._draft_group_selection)
            else:
                self._start("create", self.service.create, self.auth, baseline)
        else:
            self._set_status("Contact creation cancelled; draft retained.")

    def on_new_groups(self, _event):
        self._start("draft_groups_load", self.service.list_groups, self.auth)

    def _draft_groups_loaded(self, groups):
        with DraftGroupsDialog(self, groups, self._draft_group_selection) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                self._set_status("New contact groups unchanged.")
                return
            selected = dialog.selected()
        try:
            new_contact_memberships(groups, selected)
        except ContactsError as error:
            self._set_status(str(error))
            return
        self._draft_groups = groups
        self._draft_group_selection = selected
        self._set_status(f"{len(selected)} new contact groups selected.")

    def on_update(self, _event):
        person = self._selected_person()
        if person is not None:
            self._start("edit_load", self.service.get, self.auth, person)

    def on_groups(self, _event):
        person = self._selected_person()
        if person is not None:
            self._start("groups_load", self.service.prepare_groups, self.auth, person)

    def on_primary(self, _event):
        person = self._selected_person()
        if person is not None:
            self._start("primary_load", self.service.get, self.auth, person)

    def _primary_loaded(self, person):
        with ContactPrimaryDialog(self, person) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                self._set_status("Primary value change cancelled.")
                return
            field = dialog.fields[dialog.field.GetSelection()]
            index = dialog.entries.GetSelection()
        try:
            original = editable_values(person, field)
            values = plan_primary(person, field, index)
        except (ContactsError, ValueError) as error:
            self._set_status(str(error))
            return
        previous = [entry for entry in original if isinstance(entry.get("metadata"), dict)
                    and entry["metadata"].get("sourcePrimary") is True]
        message = (f"Change primary {_human(field)} for {_label(person)}?\n\n"
                   f"Previous: {_describe(previous, field)}\n"
                   f"New: {_describe([values[index]], field)}\n\n"
                   "This changes the primary value for the contact source.")
        if _confirm_write(self, message, "primary contact value"):
            self._start("primary_update", self.service.update_primary,
                        self.auth, person, field, index)
        else:
            self._set_status("Primary value change cancelled.")

    def on_photo_replace(self, _event):
        person = self._selected_person()
        if person is None:
            return
        with wx.FileDialog(self, "Choose contact photo", wildcard="JPEG or PNG files (*.jpg;*.jpeg;*.png)|"
                           "*.jpg;*.jpeg;*.png", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = dialog.GetPath()
        self._photo_name = os.path.basename(path)
        self._start("photo_load", self.service.prepare_photo, self.auth, person, path)

    def on_photo_remove(self, _event):
        person = self._selected_person()
        if person is not None:
            self._photo_name = None
            self._start("photo_load", self.service.prepare_photo, self.auth, person, None)

    def _photo_loaded(self, person, data):
        action = ("Remove the photo" if data is None else
                  f"Replace the photo with {self._photo_name}")
        message = (f"{action} for {_label(person)}?\n\n"
                   "Google does not provide a photo version check. A photo changed since loading "
                   "could be overwritten or removed. Check the current photo in Google Contacts first.")
        if _confirm_write(self, message, "contact photo change"):
            self._start("photo_update", self.service.update_photo, self.auth, person, data)
        else:
            self._set_status("Contact photo change cancelled.")

    def _groups_loaded(self, person, groups):
        try:
            with ContactGroupsDialog(self, person, groups) as dialog:
                if dialog.ShowModal() != wx.ID_OK:
                    self._set_status("Contact group editing cancelled.")
                    return
                selected = dialog.selected()
                selectable, existing, _ = membership_options(person, groups)
                labels = dialog.labels
            values = plan_memberships(person, groups, selected)
        except (ContactsError, ValueError) as error:
            self._set_status(str(error))
            return
        if values == person.get("memberships", []):
            self._set_status("No contact group changes to save.")
            return
        added, removed = [], []
        for label, group in zip(labels, selectable, strict=True):
            resource = group["resourceName"]
            if resource in selected and resource not in existing:
                added.append(label)
            elif resource in existing and resource not in selected:
                removed.append(label)
        message = (f"Update groups for {_label(person)}?\n\n"
                   f"Add: {', '.join(added) or '(none)'}\n"
                   f"Remove: {', '.join(removed) or '(none)'}\n\n"
                   "System and unavailable memberships will be retained.")
        if _confirm_write(self, message, "contact group update"):
            self._start("groups_update", self.service.update_groups,
                        self.auth, person, groups, selected)
        else:
            self._set_status("Contact group update cancelled.")

    def _edit_loaded(self, person):
        with ContactEditorDialog(self, person) as dialog:
            if dialog.ShowModal() != wx.ID_OK or not dialog.changes:
                self._set_status("No contact changes saved.")
                return
            changes = copy.deepcopy(dialog.changes)
        sections = []
        for field, values in changes.items():
            sections.append(f"{_human(field)}\nBefore:\n{_describe(editable_values(person, field), field)}"
                            f"\nAfter:\n{_describe(values, field)}")
        if _confirm_write(self, f"Update Google contact {_label(person)}?\n\n"
                          + "\n\n".join(sections)
                          + "\n\nOnly these fields will be replaced.",
                          "contact update"):
            self._start("update", self.service.update, self.auth, person, changes)
        else:
            self._set_status("Contact update cancelled.")

    def on_delete(self, _event):
        person = self._selected_person()
        if person is None:
            return
        if _confirm_write(
            self, f"Permanently delete Google contact {_label(person)}?\n"
            "This cannot be undone here and does not delete any other contact with the same details.",
            "contact deletion",
        ):
            self._start("delete", self.service.delete, self.auth, person)

    def _clear(self):
        self.people = ()
        self.filtered_people = ()
        self.contacts.Clear()
        self.details.Clear()

    def _on_timer(self, _event):
        if self._closed or self._future is None or not self._future.done():
            return
        self._timer.Stop()
        future, action = self._future, self._action
        self._future = self._action = None
        error = future.exception()
        if error:
            groups_cleared = False
            if isinstance(error, (GooglePermissionsError, GoogleAuthError, ContactsAuthError)):
                self.auth = None
                self._clear()
                groups_cleared = bool(self._draft_group_selection)
                self._draft_groups = None
                self._draft_group_selection = frozenset()
            if isinstance(error, GooglePermissionsError):
                message = "Contacts permission is unavailable. Configure it in Preferences Accounts."
            elif isinstance(error, GoogleAuthError):
                message = "Google account unavailable. Check Preferences Accounts and your connection."
            elif isinstance(error, ContactsWriteUncertain):
                message = "The change may have reached Google. Reload and check before retrying."
            elif isinstance(error, (ContactsError, ValueError)):
                message = str(error)
            else:
                message = "Google Contacts failed. Check sign-in, permissions and connectivity."
            if groups_cleared:
                message += " New contact group selections were cleared; choose them again."
            self._set_status(message)
            if action in ("create", "update", "groups_update", "primary_update", "photo_update", "delete"):
                self._clear()
                wx.MessageBox(message, "Google Contacts", wx.OK | wx.ICON_WARNING, self)
        elif action == "connect":
            self.auth = future.result()
            self._start("load", self.service.list, self.auth)
        elif action == "load":
            self._clear()
            self.people = future.result()
            self._render_contacts()
        elif action == "edit_load":
            self._edit_loaded(future.result())
        elif action == "groups_load":
            self._groups_loaded(*future.result())
        elif action == "draft_groups_load":
            self._draft_groups_loaded(future.result())
        elif action == "primary_load":
            self._primary_loaded(future.result())
        elif action == "photo_load":
            self._photo_loaded(*future.result())
        elif action in ("create", "update", "groups_update", "primary_update", "photo_update", "delete"):
            self._clear()
            if action == "create":
                self._create_draft = None
                self._draft_groups = None
                self._draft_group_selection = frozenset()
                self.given.ChangeValue("")
                self.family.ChangeValue("")
                self.email.ChangeValue("")
            label = {"create": "Contact created", "update": "Contact updated",
                     "groups_update": "Contact groups updated",
                     "primary_update": "Primary value updated", "photo_update": "Contact photo updated",
                     "delete": "Contact deleted"}[action]
            self._start("load", self.service.list, self.auth)
            self._set_status(f"{label}. Refreshing contacts.")
        self._enable()

    def on_close(self, _event):
        if self._closed:
            return
        if self._future is not None:
            self._cancel.set()
            self._set_status("Cancellation requested. Wait for the operation to finish; "
                                 "a write may already have reached Google.")
            if _event is not None and hasattr(_event, "CanVeto") and _event.CanVeto():
                _event.Veto()
            return
        self._closed = True
        self._cancel.set()
        self._timer.Stop()
        self._executor.shutdown(wait=False, cancel_futures=True)
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Destroy()


def open_google_contacts(parent, data_dir):
    with GoogleContactsDialog(parent, data_dir) as dialog:
        dialog.ShowModal()
