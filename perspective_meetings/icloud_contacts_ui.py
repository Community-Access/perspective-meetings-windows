"""Accessible, session-only iCloud contacts manager and email address picker.

All network work runs on a background worker; results are delivered to the GUI
thread with ``wx.CallAfter``. Nothing read from iCloud is written to disk.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import wx
import wx.lib.scrolledpanel

from .context_help import bind_context_help

# Field kinds the backend reports as editable (compared case-insensitively).
# Anything else is shown read-only and is never included in a save.
EDITABLE_KINDS = frozenset({
    "display name", "note", "email", "phone", "family name", "given name",
    "additional names", "name prefix", "name suffix", "organization",
    "organization unit", "job title", "role", "nickname", "birthday",
    "phonetic given name", "phonetic family name", "related name", "url",
    "address po box", "address extended", "address street", "address city",
    "address region", "address postal code", "address country",
})
ADDRESS_KINDS = frozenset(kind for kind in EDITABLE_KINDS if kind.startswith("address "))
NAME_KINDS = frozenset({"family name", "given name", "additional names",
                        "name prefix", "name suffix"})
LABEL_KINDS = frozenset({"email", "phone", "url", "related name"}) | ADDRESS_KINDS
REQUIRED_KINDS = frozenset({"display name", "email", "phone", "url", "related name", "job title",
                            "role", "nickname", "birthday", "phonetic given name",
                            "phonetic family name"})
FIELD_TYPES = {name.casefold(): name for name in (
    "Display name", "Family name", "Given name", "Additional names", "Name prefix",
    "Name suffix", "Phonetic given name", "Phonetic family name", "Nickname",
    "Organization", "Organization unit", "Job title", "Role", "Email", "Phone", "URL",
    "Address PO box", "Address extended", "Address street", "Address city",
    "Address region", "Address postal code", "Address country", "Related name",
    "Birthday", "Note", "Other (read only)",
)}
OTHER_KIND = "other (read only)"
ENTRY_KINDS = ("Name", "Organization", "Note", "Job title", "Role", "Nickname",
               "Birthday", "Phonetic given name", "Phonetic family name",
               "Email", "Phone", "Address", "URL", "Related name")
LABELED_ENTRIES = frozenset({"Email", "Phone", "Address", "URL", "Related name"})
STANDARD_LABELS = ("Home", "Work", "School", "Mobile", "iPhone", "Main", "Other",
                   "Spouse", "Partner", "Father",
                   "Mother", "Parent", "Brother", "Sister", "Child", "Friend",
                   "Assistant", "Manager")
ENTRY_COMPONENTS = {
    "Name": ("Family name", "Given name", "Additional names", "Name prefix", "Name suffix"),
    "Address": ("PO box", "Extended", "Street", "City", "Region", "Postal code", "Country"),
}
EMAIL_KIND = "email"
_PREVIEW_LIMIT = 200
COLUMNS = {"name": "Name", "emails": "Email addresses", "email_count": "Email count"}
DEFAULT_COLUMNS = list(COLUMNS)


def _preferences_path(parent: wx.Window | None) -> Path | None:
    """Find the application's data folder without inventing a fallback location."""
    window = parent
    while window is not None:
        database = getattr(window, "database_path", None)
        if database is not None:
            return Path(database).parent / "icloud-contacts-view.json"
        data_dir = getattr(window, "data_dir", None)
        if data_dir is not None:
            return Path(data_dir) / "icloud-contacts-view.json"
        window = window.GetParent()
    return None


def _read_preferences(path: Path | None) -> tuple[dict, str]:
    defaults = {"columns": DEFAULT_COLUMNS.copy(), "sort": "name", "descending": False}
    if path is None:
        return defaults, "View settings are session-only: app data folder unavailable."
    try:
        if not path.parent.is_dir():
            return defaults, "View settings are session-only: app data folder unavailable."
        if not path.exists():
            return defaults, "View settings will be saved in the app data folder."
        data = json.loads(path.read_text(encoding="utf-8"))
        columns = data["columns"]
        if (not isinstance(columns, list) or not columns
                or any(not isinstance(key, str) or key not in COLUMNS for key in columns)
                or len(set(columns)) != len(columns)
                or data["sort"] not in COLUMNS
                or type(data["descending"]) is not bool):
            raise ValueError("Invalid view settings")
        hidden = data.get("hidden_columns")
        if hidden is not None and (
                not isinstance(hidden, list)
                or any(not isinstance(key, str) or key not in COLUMNS for key in hidden)
                or len(set(hidden)) != len(hidden) or set(hidden) & set(columns)):
            raise ValueError("Invalid hidden columns")
        # Never retain arbitrary keys from disk.
        preferences = {key: data[key] for key in defaults}
        if hidden is not None:
            preferences["hidden_columns"] = hidden
        field_types = data.get("field_types")
        hidden_types = data.get("hidden_field_types")
        for value in (field_types, hidden_types):
            if value is not None and (
                    not isinstance(value, list)
                    or any(not isinstance(key, str) or key not in FIELD_TYPES for key in value)
                    or len(set(value)) != len(value)):
                raise ValueError("Invalid field layout")
        if field_types is not None and not field_types:
            raise ValueError("Invalid field layout")
        if field_types is None and hidden_types is not None:
            raise ValueError("Invalid field layout")
        if field_types is not None and hidden_types is not None and set(field_types) & set(hidden_types):
            raise ValueError("Invalid field layout")
        if field_types is not None:
            preferences["field_types"] = field_types
        if hidden_types is not None:
            preferences["hidden_field_types"] = hidden_types
        return preferences, "View settings loaded from the app data folder."
    except (OSError, ValueError, TypeError, KeyError):
        return defaults, "Could not read view settings; defaults are in use for this session."


def _write_preferences(path: Path | None, preferences: dict) -> bool:
    if path is None:
        return False
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False) as stream:
            temporary = stream.name
            keys = ("columns", "sort", "descending", "hidden_columns",
                    "field_types", "hidden_field_types")
            json.dump({key: preferences[key] for key in keys if key in preferences}, stream)
        os.replace(temporary, path)
        return True
    except OSError:
        return False
    finally:
        if temporary and os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


class OrderedVisibilityDialog(wx.Dialog):
    """Choose and order visible items from a key-to-label mapping."""

    def __init__(self, parent, visible, hidden, *, labels, title, item, items):
        super().__init__(parent, title=title,
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.labels = labels
        self.item = item
        self.title = title
        self.visible_keys = list(visible)
        self.hidden_keys = list(hidden or [])
        self.hidden_keys.extend(key for key in labels
                                if key not in self.visible_keys and key not in self.hidden_keys)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label=f"&Visible {items}:"), 0, wx.ALL, 10)
        self.visible_items = wx.ListBox(self, choices=[labels[key] for key in self.visible_keys])
        root.Add(self.visible_items, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.up_button = wx.Button(self, label="Move &up")
        self.down_button = wx.Button(self, label="Move &down")
        self.hide_button = wx.Button(self, label=f"&Hide selected {item}")
        row.Add(self.up_button, 0, wx.RIGHT, 8)
        row.Add(self.down_button, 0, wx.RIGHT, 8)
        row.Add(self.hide_button)
        root.Add(row, 0, wx.ALL, 10)
        root.Add(wx.StaticText(self, label=f"Hidde&n {items}:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.hidden_items = wx.ListBox(self, choices=[labels[key] for key in self.hidden_keys])
        root.Add(self.hidden_items, 1, wx.EXPAND | wx.ALL, 10)
        self.show_button = wx.Button(self, label=f"&Show selected {item}")
        root.Add(self.show_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label=f"At least one {item} must remain visible."),
                 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((450, 400)))
        self.up_button.Bind(wx.EVT_BUTTON, lambda event: self._move(-1))
        self.down_button.Bind(wx.EVT_BUTTON, lambda event: self._move(1))
        self.hide_button.Bind(wx.EVT_BUTTON, lambda event: self._hide())
        self.show_button.Bind(wx.EVT_BUTTON, lambda event: self._show())
        self.visible_items.Bind(wx.EVT_LISTBOX, lambda event: self._enable_buttons())
        self.hidden_items.Bind(wx.EVT_LISTBOX, lambda event: self._enable_buttons())
        self.Bind(wx.EVT_BUTTON, self._ok, id=wx.ID_OK)
        if self.visible_keys:
            self.visible_items.SetSelection(0)
        self.visible_items.SetFocus()
        self._enable_buttons()
        help_text = (f"Select a visible {item} and use Move up or Move down to change its order. "
                     f"Use Hide selected {item} to move it to Hidden {items}. Select a hidden "
                     f"{item} and use Show selected {item} to move it back. At least one {item} "
                     "must remain visible. Choose OK to save or Cancel to discard changes.")
        bind_context_help(self, {}, help_text, title=f"{title} Help")

    def _enable_buttons(self):
        index = self.visible_items.GetSelection()
        hidden = self.hidden_items.GetSelection()
        self.up_button.Enable(index != wx.NOT_FOUND and index > 0)
        self.down_button.Enable(index != wx.NOT_FOUND and index < len(self.visible_keys) - 1)
        self.hide_button.Enable(index != wx.NOT_FOUND and len(self.visible_keys) > 1)
        self.show_button.Enable(hidden != wx.NOT_FOUND)

    def _move(self, direction):
        index = self.visible_items.GetSelection()
        other = index + direction
        if index == wx.NOT_FOUND or not 0 <= other < len(self.visible_keys):
            return
        self.visible_keys[index], self.visible_keys[other] = (
            self.visible_keys[other], self.visible_keys[index])
        self.visible_items.Set([self.labels[key] for key in self.visible_keys])
        self.visible_items.SetSelection(other)
        self.visible_items.SetFocus()
        self._enable_buttons()

    def _transfer(self, source, source_keys, target, target_keys):
        index = source.GetSelection()
        if index == wx.NOT_FOUND:
            return
        target_keys.append(source_keys.pop(index))
        source.Set([self.labels[key] for key in source_keys])
        if source_keys:
            source.SetSelection(min(index, len(source_keys) - 1))
        target.Set([self.labels[key] for key in target_keys])
        target.SetSelection(len(target_keys) - 1)
        target.SetFocus()
        self._enable_buttons()

    def _hide(self):
        if len(self.visible_keys) > 1:
            self._transfer(self.visible_items, self.visible_keys,
                           self.hidden_items, self.hidden_keys)

    def _show(self):
        self._transfer(self.hidden_items, self.hidden_keys,
                       self.visible_items, self.visible_keys)

    def selected_items(self):
        return list(self.visible_keys)

    def hidden_item_order(self):
        return list(self.hidden_keys)

    def _ok(self, _event):
        if not self.selected_items():
            wx.MessageBox(f"Show at least one {self.item}.", self.title,
                          wx.OK | wx.ICON_WARNING, self)
            self.visible_items.SetFocus()
            return
        self.EndModal(wx.ID_OK)


class ColumnsDialog(OrderedVisibilityDialog):
    """Choose contact-list columns and their order."""

    def __init__(self, parent, visible, hidden=None):
        super().__init__(parent, visible, hidden, labels=COLUMNS, title="Contact Columns",
                         item="column", items="columns")
        self.visible_columns = self.visible_items
        self.hidden_columns = self.hidden_items

    def selected_columns(self):
        return self.selected_items()

    def hidden_column_order(self):
        return self.hidden_item_order()


def _invalid_text(value):
    return any((ord(char) < 32 and char not in "\n\t") or ord(char) == 127 for char in value)


def _birthday_problem(value):
    try:
        if len(value) != 10 or value[4] != "-" or value[7] != "-":
            raise ValueError
        date.fromisoformat(value)
    except ValueError:
        return "Enter a valid birthday as YYYY-MM-DD."
    return None


def _entry_problem(kind, value, label):
    if kind not in ENTRY_KINDS or not isinstance(label, str):
        return "Choose a supported entry type and label."
    parts = ENTRY_COMPONENTS.get(kind)
    if parts:
        if not isinstance(value, tuple) or len(value) != len(parts):
            return f"Enter the {kind.lower()} components."
        values = value
    elif isinstance(value, str):
        values = (value,)
    else:
        return "Enter a valid field value."
    if not all(isinstance(part, str) for part in values):
        return "Enter valid field values."
    if not values or not any(part.strip() for part in values):
        return "Enter at least one value."
    if any(_invalid_text(part) for part in values):
        return "The value contains unsupported control characters."
    if kind == "Email" and ("@" not in value or any(char.isspace() for char in value)):
        return "Enter a valid email address."
    if kind == "Birthday":
        problem = _birthday_problem(value)
        if problem:
            return problem
    if kind in LABELED_ENTRIES and (
            not label.strip() or any(ord(char) < 32 or ord(char) == 127 for char in label)):
        return "Enter a single-line, non-empty label."
    if kind not in LABELED_ENTRIES and label:
        return "This entry type does not accept a label."
    return None


class ContactEntryDialog(wx.Dialog):
    """Collect a new backend entry, including structured name and address parts."""

    def __init__(self, parent, backend):
        super().__init__(parent, title="Add Contact Entry",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.backend = backend
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Entry &type:"), 0, wx.ALL, 8)
        self.kind = wx.Choice(self, choices=list(ENTRY_KINDS))
        self.kind.SetSelection(0)
        root.Add(self.kind, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.value_label = wx.StaticText(self, label="&Value:")
        root.Add(self.value_label, 0, wx.ALL, 8)
        self.value = wx.TextCtrl(self, style=wx.TE_MULTILINE, size=self.FromDIP((-1, 60)))
        root.Add(self.value, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.components = []
        for _ in range(7):
            label = wx.StaticText(self, label="")
            control = wx.TextCtrl(self)
            root.Add(label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
            root.Add(control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
            self.components.append((label, control))
        self.entry_label = wx.StaticText(self, label="&Label (standard or custom):")
        root.Add(self.entry_label, 0, wx.ALL, 8)
        self.label = wx.ComboBox(self, choices=list(STANDARD_LABELS))
        root.Add(self.label, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 8)
        self.SetSizer(root)
        self.kind.Bind(wx.EVT_CHOICE, self._kind_changed)
        self.Bind(wx.EVT_BUTTON, self._ok, id=wx.ID_OK)
        self._kind_changed(None)
        self.SetSize(self.FromDIP((480, 620)))
        self.SetMinSize(self.FromDIP((400, 420)))
        bind_context_help(self, {}, "Choose an entry type, then enter its value or components. "
                          "For email, phone, address, URL and related name, select a standard label "
                          "or type a custom label. Adding is staged until you confirm Save.",
                          title="Add Contact Entry Help")

    def _kind_changed(self, _event):
        kind = self.kind.GetStringSelection()
        parts = ENTRY_COMPONENTS.get(kind, ())
        self.value_label.Show(not parts)
        self.value.Show(not parts)
        for index, (label, control) in enumerate(self.components):
            label.Show(index < len(parts))
            control.Show(index < len(parts))
            if index < len(parts):
                label.SetLabel(parts[index] + ":")
        self.entry_label.Show(kind in LABELED_ENTRIES)
        self.label.Show(kind in LABELED_ENTRIES)
        self.Layout()

    def entry(self):
        kind = self.kind.GetStringSelection()
        parts = ENTRY_COMPONENTS.get(kind)
        value = (tuple(control.GetValue() for _, control in self.components[:len(parts)])
                 if parts else self.value.GetValue())
        return self.backend.ContactEntry(kind, value,
                                         self.label.GetValue() if kind in LABELED_ENTRIES else "")

    def _ok(self, _event):
        entry = self.entry()
        problem = _entry_problem(entry.kind, entry.value, entry.label)
        if problem:
            wx.MessageBox(problem, "Add Contact Entry", wx.OK | wx.ICON_WARNING, self)
            return
        self.EndModal(wx.ID_OK)


PRIVACY_NOTICE = (
    "Contact editing has not yet been fully verified with a live iCloud account. "
    "Contacts are read from "
    "iCloud only while this window is open, are kept in memory for this session only and "
    "are never saved on this computer. Changes are sent to iCloud only after you confirm "
    "them, and a contact that changed on iCloud is never overwritten. Photos and other "
    "unsupported fields are not shown for editing and are never changed."
)
PICKER_NOTICE = (
    " Choosing addresses only fills in recipients; no invitations or messages are sent."
)


def _load_backend():
    from . import icloud_contacts
    return icloud_contacts


def _kind(field: Any) -> str:
    return str(field.kind).strip().casefold()


def is_editable(field: Any) -> bool:
    return _kind(field) in EDITABLE_KINDS


def _one_line(text: str, limit: int = _PREVIEW_LIMIT) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "\u2026"


def _describe(value: str, label: str) -> str:
    shown = _one_line(value) or "(empty)"
    return f"{shown} ({label})" if label else shown


def _deliver_safely(dialog: ContactsDialog | ContactsPanel, future: Future) -> None:
    """GUI-thread entry point; ignores results for closed or destroyed views."""
    try:
        if not dialog or dialog.closing:
            return
    except RuntimeError:
        return
    dialog._deliver(future)


class _ContactsView:
    def _init_view(self, parent: wx.Window | None, client: Any, *, picker: bool = False,
                   backend: Any = None, executor: Any = None,
                   call_after: Callable[..., Any] | None = None) -> None:
        self.backend = backend if backend is not None else _load_backend()
        self.client = client
        self.picker = picker
        self.preferences_path = _preferences_path(parent)
        self.view_preferences, self.preferences_message = _read_preferences(self.preferences_path)
        self._owns_executor = executor is None
        self.executor = executor or ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="icloud-contacts")
        self._call_after = call_after or wx.CallAfter
        self.future: Future | None = None
        self.callback: Callable[[Any], None] | None = None
        self.busy_kind: str | None = None
        self._refocus = False
        self.closing = False
        self.books: list[Any] = []
        self.book: Any = None
        self.summaries: list[Any] = []
        self.all_summaries: list[Any] = []
        self.contacts_loaded = False
        self.contact: Any = None
        self.drafts: dict[int, tuple[str, str]] = {}
        self.additions: list[Any] = []
        self.removals: set[int] = set()
        self.field_rows: list[Any] = []
        self.needs_reload = False
        self.selected_row: int | None = None
        self.email_choices: list[tuple[str, str]] = []
        self.picked: list[tuple[str, str]] = []
        self.result: list[tuple[str, str]] = []
        self._build()
        self._enable()
        self.on_find_books(None)

    # ----------------------------------------------------------------- layout
    def _label(self, sizer: wx.Sizer, text: str) -> wx.StaticText:
        label = wx.StaticText(self.panel, label=text)
        sizer.Add(label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        return label

    def _build(self) -> None:
        self.panel = panel = wx.lib.scrolledpanel.ScrolledPanel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        notice = PRIVACY_NOTICE + (PICKER_NOTICE if self.picker else "")
        self.notice = wx.StaticText(panel, label=notice)
        self.notice.Wrap(self.FromDIP(700))
        root.Add(self.notice, 0, wx.ALL | wx.EXPAND, 10)

        self._label(root, "&Address book:")
        self.book_choice = wx.Choice(panel)
        root.Add(self.book_choice, 0, wx.ALL | wx.EXPAND, 6)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.refresh_button = wx.Button(panel, label="&Refresh contacts")
        self.find_books_button = wx.Button(panel, label="Find address &books again")
        row.Add(self.refresh_button, 0, wx.RIGHT, 8)
        row.Add(self.find_books_button)
        root.Add(row, 0, wx.LEFT | wx.RIGHT, 10)

        self._label(root, "Search contacts by name or email:")
        self.search_contacts = wx.TextCtrl(panel)
        root.Add(self.search_contacts, 0, wx.ALL | wx.EXPAND, 6)
        self._label(root, "&Contacts:")
        self.contact_list = wx.ListCtrl(panel, size=self.FromDIP((650, 140)),
                                        style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        root.Add(self.contact_list, 1, wx.ALL | wx.EXPAND, 6)
        self.sort_notice = wx.StaticText(panel, label="")
        root.Add(self.sort_notice, 0, wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.load_button = wx.Button(panel, label="Load selected co&ntact")
        self.reload_button = wx.Button(panel, label="Rel&oad loaded contact")
        self.columns_button = wx.Button(panel, label="Contact &columns...")
        self.menu_button = wx.Button(panel, label="Contact &actions...")
        row.Add(self.load_button, 0, wx.RIGHT, 8)
        row.Add(self.reload_button)
        root.Add(row, 0, wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self.columns_button, 0, wx.RIGHT, 8)
        row.Add(self.menu_button)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

        self.loaded_text = wx.StaticText(panel, label="No contact loaded.")
        root.Add(self.loaded_text, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        # Editor controls are created only in the manager, never in the picker.
        self.field_list = self.type_ctrl = self.label_ctrl = self.value_ctrl = None
        self.revert_button = self.save_button = None
        if not self.picker:
            self._build_editor(root, panel)

        self.email_list = self.add_button = self.picked_list = self.remove_button = None
        if self.picker:
            self._label(root, "&Email addresses of the loaded contact (check to choose):")
            self.email_list = wx.CheckListBox(panel, size=self.FromDIP((650, 80)))
            root.Add(self.email_list, 0, wx.ALL | wx.EXPAND, 6)
            self.add_button = wx.Button(panel, label="A&dd checked addresses")
            root.Add(self.add_button, 0, wx.LEFT | wx.RIGHT, 10)
            self._label(root, "Chosen reci&pients:")
            self.picked_list = wx.ListBox(panel, size=self.FromDIP((650, 80)))
            root.Add(self.picked_list, 0, wx.ALL | wx.EXPAND, 6)
            self.remove_button = wx.Button(panel, label="Re&move selected recipient")
            root.Add(self.remove_button, 0, wx.LEFT | wx.RIGHT, 10)

        self.preferences_notice = wx.StaticText(panel, label=self.preferences_message)
        root.Add(self.preferences_notice, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self._label(root, "Status:")
        self.status = wx.TextCtrl(panel, value="Not started.",
                                  style=wx.TE_READONLY | wx.TE_MULTILINE | wx.TE_NO_VSCROLL,
                                  size=self.FromDIP((-1, 44)))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 6)

        self.ok_button = None
        self.close_button = None
        if not self._embedded:
            buttons = wx.StdDialogButtonSizer()
            if self.picker:
                self.ok_button = wx.Button(panel, wx.ID_OK, label="&Use chosen addresses")
                buttons.AddButton(self.ok_button)
            self.close_button = wx.Button(panel, wx.ID_CANCEL,
                                          label="Cancel" if self.picker else "Close")
            buttons.AddButton(self.close_button)
            buttons.Realize()
            root.Add(buttons, 0, wx.ALL | wx.EXPAND, 10)
        panel.SetSizer(root)
        panel.SetupScrolling()
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        if not self._embedded:
            self.SetEscapeId(wx.ID_CANCEL)
            self.SetSize(self.FromDIP((760, 860 if self.picker else 740)))
            self.SetMinSize(self.FromDIP((600, 520)))

        self._render_columns()
        bind = self.Bind
        bind(wx.EVT_CHOICE, self.on_book, self.book_choice)
        bind(wx.EVT_TEXT, self.on_search_contacts, self.search_contacts)
        bind(wx.EVT_KEY_DOWN, self.on_search_key, self.search_contacts)
        bind(wx.EVT_LIST_ITEM_SELECTED, lambda _e: self._enable(), self.contact_list)
        bind(wx.EVT_LIST_ITEM_DESELECTED, lambda _e: self._enable(), self.contact_list)
        bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_load, self.contact_list)
        bind(wx.EVT_LIST_COL_CLICK, self.on_column_click, self.contact_list)
        bind(wx.EVT_LIST_ITEM_RIGHT_CLICK, self.on_contact_right_click, self.contact_list)
        bind(wx.EVT_CONTEXT_MENU, self.on_context_menu, self.contact_list)
        if not self.picker:
            bind(wx.EVT_LIST_ITEM_SELECTED, self.on_field_selected, self.field_list)
            bind(wx.EVT_TEXT, self.on_field_edit, self.label_ctrl)
            bind(wx.EVT_COMBOBOX, self.on_field_edit, self.label_ctrl)
            bind(wx.EVT_TEXT, self.on_field_edit, self.value_ctrl)
            bind(wx.EVT_BUTTON, self.on_revert, self.revert_button)
            bind(wx.EVT_BUTTON, self.on_save, self.save_button)
            bind(wx.EVT_BUTTON, self.on_field_layout, self.field_layout_button)
            bind(wx.EVT_BUTTON, self.on_add_entry, self.add_entry_button)
            bind(wx.EVT_BUTTON, self.on_remove_entry, self.remove_entry_button)
        for control, handler in (
            (self.refresh_button, self.on_refresh), (self.find_books_button, self.on_find_books),
            (self.load_button, self.on_load), (self.reload_button, self.on_reload),
            (self.columns_button, self.on_columns), (self.menu_button, self.on_context_menu),
        ):
            bind(wx.EVT_BUTTON, handler, control)
        if self.close_button is not None:
            bind(wx.EVT_BUTTON, self.on_close, self.close_button)
        if self.picker:
            bind(wx.EVT_CHECKLISTBOX, lambda _e: self._enable(), self.email_list)
            bind(wx.EVT_LISTBOX, lambda _e: self._enable(), self.picked_list)
            bind(wx.EVT_BUTTON, self.on_add_checked, self.add_button)
            bind(wx.EVT_BUTTON, self.on_remove_picked, self.remove_button)
            bind(wx.EVT_BUTTON, self.on_ok, self.ok_button)
        if not self._embedded:
            bind(wx.EVT_CLOSE, self.on_close)
        self._bind_help()

    def _build_editor(self, root, panel):
        self._label(root, "Contact &fields:")
        self.field_list = wx.ListCtrl(panel, size=self.FromDIP((650, 140)),
                                      style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        for column, (title, width) in enumerate((("Type", 140), ("Label", 110),
                                                 ("Value", 300), ("State", 90))):
            self.field_list.InsertColumn(column, title, width=self.FromDIP(width))
        root.Add(self.field_list, 1, wx.ALL | wx.EXPAND, 6)

        self._label(root, "Field type:")
        self.type_ctrl = wx.TextCtrl(panel, style=wx.TE_READONLY)
        root.Add(self.type_ctrl, 0, wx.ALL | wx.EXPAND, 6)
        self._label(root, "Field &label (email, phone, address, URL or related name; select or type):")
        self.label_ctrl = wx.ComboBox(panel, choices=list(STANDARD_LABELS))
        root.Add(self.label_ctrl, 0, wx.ALL | wx.EXPAND, 6)
        self._label(root, "Field &value:")
        self.value_ctrl = wx.TextCtrl(panel, style=wx.TE_MULTILINE,
                                      size=self.FromDIP((-1, 60)))
        root.Add(self.value_ctrl, 0, wx.ALL | wx.EXPAND, 6)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.revert_button = wx.Button(panel, label="Rever&t field")
        self.save_button = wx.Button(panel, label="&Save changes...")
        row.Add(self.revert_button, 0, wx.RIGHT, 8)
        row.Add(self.save_button)
        root.Add(row, 0, wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.field_layout_button = wx.Button(panel, label="Field &types...")
        self.add_entry_button = wx.Button(panel, label="A&dd entry...")
        self.remove_entry_button = wx.Button(panel, label="Remo&ve entry...")
        for control in (self.field_layout_button, self.add_entry_button, self.remove_entry_button):
            row.Add(control, 0, wx.RIGHT, 8)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

    def _bind_help(self) -> None:
        topics = {
            self.book_choice: "Choose an iCloud address book. Its contacts are listed automatically.",
            self.refresh_button: "Read the contact list of the chosen address book again.",
            self.find_books_button: "Look up your iCloud address books again.",
            self.contact_list: "Select a contact, then press Enter or Load selected contact "
                               "to read its fields from iCloud. Column headings show the sort "
                               "direction. Use arrow keys to navigate all matching contacts. "
                               "Use Contact actions or the context menu to sort.",
            self.columns_button: "Choose visible and hidden contact columns and their order.",
            self.menu_button: "Open contact actions, including sorting and copying.",
            self.search_contacts: "Filter the current address book by contact name or email. "
                                  "Press Down Arrow or Enter to select a result and move to "
                                  "the contacts list. Clear the search to show all contacts.",
            self.load_button: "Load the selected contact's current fields and version from iCloud.",
            self.reload_button: "Read the loaded contact from iCloud again, discarding unsaved "
                                "edits after confirmation. Required after a conflict.",
            self.field_list: "Select a field to review or edit. Unsupported properties are "
                             "listed by name and group only; their contents are not displayed.",
            self.type_ctrl: "The kind of the selected field. The kind cannot be changed.",
            self.label_ctrl: "Select a standard label or type a custom one for email, phone, "
                             "address, URL or related name. Address components share one label.",
            self.value_ctrl: "The value of the selected field. Required values cannot be empty. "
                             "Birthdays use YYYY-MM-DD.",
            self.revert_button: "Undo your unsaved edits to the selected field.",
            self.save_button: "Review and confirm all changed fields before they are sent to "
                              "iCloud. If the contact changed on iCloud, nothing is saved.",
            getattr(self, "field_layout_button", None): "Choose the visible field types and "
                             "their order for all opened contacts.",
            getattr(self, "add_entry_button", None): "Stage a new entry; save and confirm it "
                             "before it is sent to iCloud.",
            getattr(self, "remove_entry_button", None): "Stage removal of the entire selected "
                             "entry, including shared address components or organization units.",
            self.status: "Progress, results and errors for the current operation.",
            self.close_button: "Close this window once no iCloud operation is running. "
                               "Unsaved edits are discarded after confirmation; contacts "
                               "are not stored locally.",
        }
        if self.picker:
            topics.update({
                self.email_list: "Email addresses of the loaded contact. Check the ones to use, "
                                 "then choose Add checked addresses. Load a contact first.",
                self.add_button: "Add the checked email addresses to the chosen recipients.",
                self.picked_list: "Recipients that will be returned. No invitation is sent.",
                self.remove_button: "Remove the selected recipient from the chosen list.",
                self.ok_button: "Return the chosen addresses. No invitation or message is sent.",
            })
        fallback = (("Choose individual email addresses from your iCloud contacts"
                     if self.picker else "Browse and carefully edit your iCloud contacts") +
                    ". " + PRIVACY_NOTICE + (PICKER_NOTICE if self.picker else ""))
        bind_context_help(self, {key: value for key, value in topics.items() if key is not None},
                          fallback, title="iCloud Contacts Help")
    # -------------------------------------------------------------- utilities
    def _ask(self, message: str, title: str, style: int) -> int:
        return wx.MessageBox(message, title, style, self)

    def _set_status(self, text: str) -> None:
        self.status.ChangeValue(text)

    def _changes(self) -> dict[int, tuple[str, str]]:
        if self.contact is None:
            return {}
        result = {}
        for field in self.contact.fields:
            pair = self.drafts.get(field.index)
            if (is_editable(field) and not self._entry_removed(field.index)
                    and pair is not None and pair != (field.value, field.label)):
                result[field.index] = pair
        return result

    def _entry_removed(self, index):
        return any(index // 10 == removed // 10 for removed in self.removals)

    def _discard_ok(self) -> bool:
        if not (self._changes() or self.additions or self.removals):
            return True
        name = self.contact.name if self.contact is not None else "this contact"
        return self._ask(f"Discard unsaved changes to \u201c{name}\u201d?", "Unsaved Changes",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) == wx.YES

    def _selected_field(self) -> Any:
        if self.contact is None or self.selected_row is None:
            return None
        return self.field_rows[self.selected_row] if self.selected_row < len(self.field_rows) else None

    def _enable(self) -> None:
        idle = self.future is None
        loaded = self.contact is not None
        field = self._selected_field()
        self.book_choice.Enable(idle and bool(self.books))
        self.find_books_button.Enable(idle)
        self.refresh_button.Enable(idle and self.book is not None)
        self.search_contacts.Enable(idle and self.contacts_loaded)
        self.contact_list.Enable(bool(self.summaries))
        self.load_button.Enable(idle and self.contact_list.GetFirstSelected() != wx.NOT_FOUND)
        self.reload_button.Enable(idle and loaded)
        if not self.picker:
            self.field_list.Enable(loaded and bool(self.field_rows))
            pending = field is not None and getattr(field, "pending", False)
            removed = (field is not None and getattr(field, "index", None) is not None
                       and field.index >= 0 and self._entry_removed(field.index))
            readonly = field is not None and getattr(field, "read_only", False)
            editable = (idle and field is not None and is_editable(field)
                        and not pending and not removed and not readonly)
            # Read-only text stays enabled so screen readers can still read it.
            self.type_ctrl.Enable(field is not None)
            self.value_ctrl.Enable(field is not None)
            self.value_ctrl.SetEditable(editable)
            self.label_ctrl.Enable(field is not None)
            self.label_ctrl.SetEditable(editable and _kind(field) in LABEL_KINDS)
            self.revert_button.Enable(idle and field is not None
                                      and (removed or (editable and field.index in self.drafts)))
            self.field_layout_button.Enable(idle)
            self.add_entry_button.Enable(idle and loaded and not self.needs_reload)
            removable = (pending or (field is not None and is_editable(field) and not readonly
                         and _kind(field) not in NAME_KINDS | {"display name"} and not removed))
            self.remove_entry_button.Enable(idle and loaded and removable and not self.needs_reload)
            self.save_button.Enable(idle and loaded and not self.needs_reload
                                    and bool(self._changes() or self.additions or self.removals))
        if self.picker:
            self.email_list.Enable(bool(self.email_choices))
            self.add_button.Enable(bool(self.email_list.GetCheckedItems()))
            self.picked_list.Enable(bool(self.picked))
            self.remove_button.Enable(self.picked_list.GetSelection() != wx.NOT_FOUND)
            self.ok_button.Enable(idle and bool(self.picked))

    # ------------------------------------------------------------ async work
    def _start(self, kind: str, work: Callable[[], Any], callback: Callable[[Any], None],
               message: str) -> None:
        if self.closing:
            return
        focus = wx.Window.FindFocus()
        future = self.executor.submit(work)
        self.future, self.callback, self.busy_kind = future, callback, kind
        self._set_status(message + " Please wait.")
        self._enable()
        # Keep keyboard focus on something readable instead of a disabled button.
        self._refocus = focus is not None and not focus.IsEnabled()
        if self._refocus:
            self.status.SetFocus()
        future.add_done_callback(lambda done: self._call_after(_deliver_safely, self, done))

    def _deliver(self, future: Future) -> None:
        if future is not self.future:
            return
        kind, callback = self.busy_kind, self.callback
        self.future = self.callback = self.busy_kind = None
        failed = True
        try:
            result = future.result()
        except self.backend.ContactsConflict as exc:
            self._on_conflict(exc)
        except self.backend.ContactsError as exc:
            self._on_error(kind, str(exc), uncertain=False)
        except Exception:  # noqa: BLE001 - network/library failures; never show internals
            self._on_error(kind, "", uncertain=True)
        else:
            failed = False
            callback(result)
        self._enable()
        self.panel.Layout()
        if failed:
            wx.Bell()
        refocus, self._refocus = self._refocus, False
        if refocus and self.future is None and not failed:
            target = {"books": self.book_choice, "list": self.contact_list,
                      "load": self.email_list if self.picker else self.field_list,
                      "save": self.field_list}.get(kind)
            if target is not None and target.IsEnabled():
                target.SetFocus()

    def _on_error(self, kind: str | None, message: str, *, uncertain: bool) -> None:
        if kind == "save":
            # Any save failure (HTTP errors, redirects, lost connections) may hide a
            # change that reached iCloud, so never allow a blind retry of the draft.
            self.needs_reload = True
            reason = message if (message and not uncertain) else "Saving failed."
            self._set_status(
                f"{reason} The change may or may not have reached iCloud. Check the contact "
                "in Apple Contacts, then reload it here before saving again. Your edits are "
                "still shown for reference.")
            return
        detail = message or "Could not reach iCloud. Check your connection and try again."
        if kind == "books":
            self._set_books([])
            self._set_status(f"Could not read address books. {detail}")
        elif kind == "list":
            self._set_contacts([])
            self._set_status(f"Could not read contacts. {detail}")
        else:
            self._clear_contact()
            self._set_status(f"Could not load the contact. {detail}")

    def _on_conflict(self, error: Exception) -> None:
        self.needs_reload = True
        choice = self._ask(
            f"{error}\n\nNothing was saved. Choose Yes to reload the current iCloud version "
            "and discard your edits. Choose No to keep your edits on screen for reference; "
            "saving stays blocked until you reload the contact.",
            "Contact Changed on iCloud", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING)
        if choice == wx.YES and self.contact is not None:
            self._load_url(self.contact.url, "Reloading the iCloud version.")
        else:
            self._set_status("Conflict: nothing was saved. Reload the contact before saving; "
                             "your edits are shown for reference only.")

    # ----------------------------------------------------------- address book
    def on_find_books(self, _event: Any) -> None:
        if self.future is not None or not self._discard_ok():
            return
        backend, client = self.backend, self.client
        self._start("books", lambda: backend.discover_books(client), self._books_found,
                    "Finding iCloud address books.")

    def _set_books(self, books: list[Any]) -> None:
        self.books = list(books)
        self.book = None
        self.book_choice.Set([str(book.name) for book in self.books])
        self._set_contacts([])
        self._clear_contact()

    def _books_found(self, books: list[Any]) -> None:
        self._set_books(books)
        if not self.books:
            self._set_status("No iCloud address books were found.")
        elif len(self.books) == 1:
            self.book_choice.SetSelection(0)
            self._choose_book(0)
        else:
            self._set_status(f"Found {len(self.books)} address books. Choose one.")

    def on_book(self, _event: Any) -> None:
        index = self.book_choice.GetSelection()
        if index == wx.NOT_FOUND or self.future is not None:
            return
        if self.book is not None and self.books[index] is self.book:
            return
        if not self._discard_ok():
            previous = self.books.index(self.book) if self.book in self.books else wx.NOT_FOUND
            self.book_choice.SetSelection(previous)
            return
        self._choose_book(index)

    def _choose_book(self, index: int) -> None:
        self.book = self.books[index]
        self._set_contacts([])
        self._clear_contact()
        self._list_contacts()

    def on_refresh(self, _event: Any) -> None:
        if self.future is None and self.book is not None:
            self._list_contacts()

    def _list_contacts(self) -> None:
        backend, client, book = self.backend, self.client, self.book
        self._start("list", lambda: backend.list_contacts(client, book), self._contacts_listed,
                    f"Reading contacts from \u201c{book.name}\u201d.")

    def _set_contacts(self, summaries: list[Any], *, loaded: bool = False) -> None:
        self.contacts_loaded = loaded
        self.all_summaries = list(summaries)
        self._filter_contacts()

    def _filter_contacts(self) -> None:
        selected = self._selected_summary()
        selected_url = selected.url if selected is not None else None
        query = self.search_contacts.GetValue().strip().casefold()
        matching = [
            summary for summary in self.all_summaries
            if query in str(summary.name).casefold()
            or any(query in str(email).casefold() for email in summary.emails)
        ]
        key = self.view_preferences["sort"]
        matching.sort(key=lambda s: (str(s.name).casefold(), str(s.url)))
        # Empty names/addresses remain last in either direction.
        present = [s for s in matching if self._sort_value(s, key) != ""]
        missing = [s for s in matching if self._sort_value(s, key) == ""]
        present.sort(key=lambda s: self._sort_value(s, key),
                     reverse=self.view_preferences["descending"])
        self.summaries = present + missing
        self.contact_list.DeleteAllItems()
        for row, summary in enumerate(self.summaries):
            for col, column in enumerate(self.view_preferences["columns"]):
                text = self._column_text(summary, column)
                if col == 0:
                    self.contact_list.InsertItem(row, text)
                else:
                    self.contact_list.SetItem(row, col, text)
            if selected_url is not None and summary.url == selected_url:
                self.contact_list.Select(row)
                self.contact_list.Focus(row)

    @staticmethod
    def _column_text(summary, column):
        if column == "name":
            return str(summary.name) or "(no name)"
        if column == "emails":
            return ", ".join(str(email) for email in summary.emails) or "(no email address)"
        return str(len(summary.emails))

    @staticmethod
    def _sort_value(summary, column):
        if column == "name":
            return str(summary.name).strip().casefold()
        if column == "emails":
            return ", ".join(str(email) for email in summary.emails).strip().casefold()
        return len(summary.emails)

    def _selected_summary(self):
        index = self.contact_list.GetFirstSelected()
        return self.summaries[index] if 0 <= index < len(self.summaries) else None

    def _render_columns(self):
        self.contact_list.ClearAll()
        sort = self.view_preferences["sort"]
        direction = "descending" if self.view_preferences["descending"] else "ascending"
        self.sort_notice.SetLabel(f"Sorted by {COLUMNS[sort]}, {direction}.")
        for index, key in enumerate(self.view_preferences["columns"]):
            title = COLUMNS[key]
            if key == self.view_preferences["sort"]:
                title += " (descending)" if self.view_preferences["descending"] else " (ascending)"
            self.contact_list.InsertColumn(index, title, width=self.FromDIP(
                300 if key == "emails" else 180))

    def _save_view(self):
        saved = _write_preferences(self.preferences_path, self.view_preferences)
        self.preferences_message = ("View settings saved in the app data folder." if saved else
                                    "Could not save view settings; changes are session-only.")
        self.preferences_notice.SetLabel(self.preferences_message)
        self.panel.Layout()

    def _sort_by(self, key, descending):
        self.view_preferences["sort"] = key
        self.view_preferences["descending"] = descending
        # Preserve selection before ClearAll removes the native selection.
        selected = self._selected_summary()
        self._render_columns()
        self._filter_contacts()
        self._restore_selection(selected)
        self._save_view()
        self._set_status(f"Sorted by {COLUMNS[key]}, "
                         f"{'descending' if descending else 'ascending'}.")
        self._enable()

    def _restore_selection(self, selected):
        if selected is not None:
            for index, summary in enumerate(self.summaries):
                if summary.url == selected.url:
                    self.contact_list.Select(index)
                    self.contact_list.Focus(index)
                    break

    def on_column_click(self, event):
        key = self.view_preferences["columns"][event.GetColumn()]
        descending = (not self.view_preferences["descending"]
                      if self.view_preferences["sort"] == key else False)
        self._sort_by(key, descending)

    def on_columns(self, _event):
        with ColumnsDialog(self, self.view_preferences["columns"],
                           self.view_preferences.get("hidden_columns")) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            selected = self._selected_summary()
            self.view_preferences["columns"] = dialog.selected_columns()
            self.view_preferences["hidden_columns"] = dialog.hidden_column_order()
            self._render_columns()
            self._filter_contacts()
            self._restore_selection(selected)
            self._save_view()
            self._enable()

    def on_context_menu(self, _event):
        menu = wx.Menu()
        try:
            def add(target, label, handler, enabled=True):
                item = target.Append(wx.ID_ANY, label)
                item.Enable(enabled)
                target.Bind(wx.EVT_MENU, handler, item)

            selected = self._selected_summary()
            add(menu, "Load selected contact", self.on_load,
                selected is not None and self.future is None)
            add(menu, "Reload loaded contact", self.on_reload,
                self.contact is not None and self.future is None)
            menu.AppendSeparator()
            for descending in (False, True):
                submenu = wx.Menu()
                for key, label in COLUMNS.items():
                    add(submenu, label, lambda event, k=key, d=descending: self._sort_by(k, d))
                menu.AppendSubMenu(submenu, "Sort descending" if descending else "Sort ascending")
            add(menu, "Choose columns...", self.on_columns)
            menu.AppendSeparator()
            add(menu, "Copy name", lambda event: self._copy_selected("name"), selected is not None)
            add(menu, "Copy email addresses", lambda event: self._copy_selected("emails"),
                selected is not None and bool(selected.emails))
            add(menu, "Refresh contacts", self.on_refresh,
                self.book is not None and self.future is None)
            self.PopupMenu(menu)
        finally:
            menu.Destroy()

    def on_contact_right_click(self, event):
        index = event.GetIndex()
        if 0 <= index < len(self.summaries):
            self.contact_list.Select(index)
            self.contact_list.Focus(index)
        self.on_context_menu(event)

    def _copy_selected(self, column):
        summary = self._selected_summary()
        if summary is None:
            return
        text = str(summary.name) if column == "name" else ", ".join(summary.emails)
        if wx.TheClipboard.Open():
            try:
                success = wx.TheClipboard.SetData(wx.TextDataObject(text))
            finally:
                wx.TheClipboard.Close()
        else:
            success = False
        self._set_status("Copied to the clipboard." if success else "Could not open the clipboard.")

    def on_search_contacts(self, _event: Any) -> None:
        if not self.contacts_loaded:
            return
        self._filter_contacts()
        self._set_status(f"Showing {len(self.summaries)} of {len(self.all_summaries)} contacts.")
        self._enable()

    def on_search_key(self, event: wx.KeyEvent) -> None:
        if (event.GetKeyCode() not in (wx.WXK_DOWN, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                or event.GetModifiers() != wx.MOD_NONE):
            event.Skip()
            return
        if self.contacts_loaded and self.summaries and self.contact_list.IsEnabled():
            index = self.contact_list.GetFirstSelected()
            if index == wx.NOT_FOUND:
                index = 0
                self.contact_list.Select(index)
            self.contact_list.Focus(index)
            self.contact_list.EnsureVisible(index)
            self.contact_list.SetFocus()
            self._enable()

    def _contacts_listed(self, summaries: list[Any]) -> None:
        self._set_contacts(summaries, loaded=True)
        hint = " Load a contact to see its fields" + (
            " and choose its addresses." if self.picker else ".")
        count = (f"Showing {len(self.summaries)} of {len(self.all_summaries)} contacts"
                 if self.search_contacts.GetValue().strip()
                 else f"{len(self.summaries)} contacts")
        self._set_status(f"{count} in \u201c{self.book.name}\u201d." +
                         (hint if self.summaries else ""))
    # ---------------------------------------------------------------- contact
    def on_load(self, _event: Any) -> None:
        if self.future is not None:
            return
        index = self.contact_list.GetFirstSelected()
        if index == wx.NOT_FOUND:
            self._set_status("Select a contact first.")
            return
        if not self._discard_ok():
            return
        summary = self.summaries[index]
        self._load_url(summary.url, f"Loading \u201c{summary.name}\u201d.")

    def on_reload(self, _event: Any) -> None:
        if self.future is None and self.contact is not None and self._discard_ok():
            self._load_url(self.contact.url, f"Reloading \u201c{self.contact.name}\u201d.")

    def _load_url(self, url: str, message: str) -> None:
        backend, client = self.backend, self.client
        self._start("load", lambda: backend.load_contact(client, url), self._loaded, message)

    def _clear_contact(self) -> None:
        self.contact = None
        self.drafts = {}
        self.additions = []
        self.removals = set()
        self.field_rows = []
        self.needs_reload = False
        self.selected_row = None
        if not self.picker:
            self.field_list.DeleteAllItems()
            for control in (self.type_ctrl, self.label_ctrl, self.value_ctrl):
                control.ChangeValue("")
        self.loaded_text.SetLabel("No contact loaded.")
        self.email_choices = []
        if self.picker:
            self.email_list.Clear()

    def _loaded(self, contact: Any) -> None:
        self._clear_contact()
        self.contact = contact
        if not self.picker:
            self._render_fields()
        editable = sum(1 for field in contact.fields if is_editable(field))
        self.loaded_text.SetLabel(f"Loaded contact: {contact.name}")
        extra = ""
        if self.picker:
            emails = [field for field in contact.fields
                      if _kind(field) == EMAIL_KIND and field.value.strip()]
            self.email_choices = [(str(contact.name or field.value).strip(), field.value.strip())
                                  for field in emails]
            self.email_list.Set([_describe(field.value.strip(), field.label) for field in emails])
            extra = f" {len(emails)} email addresses can be chosen."
        if self.picker:
            self._set_status(f"Loaded \u201c{contact.name}\u201d.{extra}")
        else:
            self._set_status(f"Loaded \u201c{contact.name}\u201d: {editable} editable fields.")
        if self.field_rows and not self.picker:
            self._select_field(0)

    def _field_type(self, field):
        kind = _kind(field)
        if getattr(field, "pending", False):
            kind = {"name": "family name", "address": "address street"}.get(kind, kind)
        return kind if kind in FIELD_TYPES else OTHER_KIND

    def _visible_field_types(self):
        visible = list(self.view_preferences.get("field_types", FIELD_TYPES))
        hidden = self.view_preferences.get("hidden_field_types", ())
        visible.extend(key for key in FIELD_TYPES if key not in visible and key not in hidden)
        return visible

    def _render_fields(self, selected=None):
        if self.contact is None:
            return
        fields = list(self.contact.fields)
        for prop in getattr(self.contact, "read_only", ()):
            name = _one_line("".join(c if c.isprintable() else " " for c in str(prop.name)), 100)
            group = _one_line("".join(c if c.isprintable() else " " for c in str(prop.group)), 100)
            fields.append(SimpleNamespace(index=None, kind=name or "Unknown property",
                                          label=group, value="", read_only=True))
        for index, entry in enumerate(self.additions):
            value = (", ".join(part for part in entry.value if part)
                     if isinstance(entry.value, tuple) else entry.value)
            fields.append(SimpleNamespace(index=-index - 1, kind=entry.kind, label=entry.label,
                                          value=value, pending=True))
        order = self._visible_field_types()
        ranks = {kind: index for index, kind in enumerate(order)}
        self.field_rows = sorted((field for field in fields if self._field_type(field) in ranks),
                                 key=lambda field: ranks[self._field_type(field)])
        self.selected_row = None
        self.field_list.DeleteAllItems()
        for row, field in enumerate(self.field_rows):
            self.field_list.InsertItem(row, _one_line(field.kind))
            self._show_row(row)
        if selected is not None:
            for row, field in enumerate(self.field_rows):
                if field.index == selected:
                    self._select_field(row)
                    break
        if self.selected_row is None:
            for control in (self.type_ctrl, self.label_ctrl, self.value_ctrl):
                control.ChangeValue("")
        self._enable()

    def _show_row(self, row: int) -> None:
        field = self.field_rows[row]
        value, label = self.drafts.get(field.index, (field.value, field.label))
        if getattr(field, "pending", False):
            state = "Added"
        elif not is_editable(field) or getattr(field, "read_only", False):
            state = "Read only"
            value = "(Unsupported property; contents not displayed.)"
        elif self._entry_removed(field.index):
            state = "Removed"
        elif field.index in self._changes():
            state = "Changed"
        else:
            state = "Editable"
        self.field_list.SetItem(row, 1, _one_line(label))
        self.field_list.SetItem(row, 2, _one_line(value))
        self.field_list.SetItem(row, 3, state)

    def on_field_selected(self, event: wx.ListEvent) -> None:
        self._select_field(event.GetIndex())

    def _select_field(self, row: int) -> None:
        if self.contact is None or not 0 <= row < len(self.field_rows):
            return
        self.selected_row = row
        if self.field_list.GetFirstSelected() != row:
            self.field_list.Select(row)
            self.field_list.Focus(row)
        field = self.field_rows[row]
        value, label = self.drafts.get(field.index, (field.value, field.label))
        pending = getattr(field, "pending", False)
        readonly = not is_editable(field) or getattr(field, "read_only", False)
        if readonly and not pending:
            value = "(Unsupported property; contents not displayed.)"
        kind = str(field.kind) + (" (new)" if pending else " (read only)" if readonly else "")
        self.type_ctrl.ChangeValue(kind)
        self.label_ctrl.ChangeValue(label)
        self.value_ctrl.ChangeValue(value)
        self._enable()

    def on_field_edit(self, _event: Any) -> None:
        field = self._selected_field()
        if (field is None or not is_editable(field) or self.future is not None
                or getattr(field, "pending", False) or getattr(field, "read_only", False)
                or self._entry_removed(field.index)):
            return
        label = self.label_ctrl.GetValue() if _kind(field) in LABEL_KINDS else field.label
        pair = (self.value_ctrl.GetValue(), label)
        peers = ([item for item in self.contact.fields
                  if _kind(item) in ADDRESS_KINDS and item.index // 10 == field.index // 10]
                 if _kind(field) in ADDRESS_KINDS else [field])
        for item in peers:
            value = pair[0] if item.index == field.index else self.drafts.get(
                item.index, (item.value, item.label))[0]
            updated = (value, label)
            if updated == (item.value, item.label):
                self.drafts.pop(item.index, None)
            else:
                self.drafts[item.index] = updated
        for row, item in enumerate(self.field_rows):
            if item in peers:
                self._show_row(row)
        self._enable()

    def on_revert(self, _event: Any) -> None:
        field = self._selected_field()
        if field is not None and getattr(field, "index", None) is not None and field.index >= 0:
            if self._entry_removed(field.index):
                self.removals = {index for index in self.removals
                                 if index // 10 != field.index // 10}
                self._render_fields(field.index)
                self._set_status(f"Restored the {field.kind} entry.")
                return
            self.drafts.pop(field.index, None)
            if _kind(field) in ADDRESS_KINDS:
                for item in self.contact.fields:
                    if _kind(item) in ADDRESS_KINDS and item.index // 10 == field.index // 10:
                        value = self.drafts.get(item.index, (item.value, item.label))[0]
                        if value == item.value:
                            self.drafts.pop(item.index, None)
                        else:
                            self.drafts[item.index] = (value, item.label)
            self._render_fields(field.index)
            self._set_status(f"Reverted the {field.kind} field.")

    def on_field_layout(self, _event):
        visible = self._visible_field_types()
        hidden = self.view_preferences.get("hidden_field_types")
        with OrderedVisibilityDialog(self, visible, hidden, labels=FIELD_TYPES,
                                     title="Contact Field Types", item="field type",
                                     items="field types") as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            selected = self._selected_field()
            self.view_preferences["field_types"] = dialog.selected_items()
            self.view_preferences["hidden_field_types"] = dialog.hidden_item_order()
            self._render_fields(getattr(selected, "index", None))
            self._save_view()
            self._set_status("Field layout updated. Hidden fields and their unsaved changes "
                             "are still included when saving the contact.")

    def on_add_entry(self, _event):
        if self.future is not None or self.contact is None or self.needs_reload:
            return
        with ContactEntryDialog(self, self.backend) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            entry = dialog.entry()
        problem = _entry_problem(entry.kind, entry.value, entry.label)
        if problem:
            self._set_status(f"Entry not added: {problem}")
            return
        singleton_types = {
            "Name": NAME_KINDS, "Organization": {"organization", "organization unit"},
        }
        kinds = singleton_types.get(entry.kind, {entry.kind.casefold()})
        if entry.kind not in LABELED_ENTRIES and (
                any(_kind(field) in kinds for field in self.contact.fields)
                or any(item.kind == entry.kind for item in self.additions)):
            self._set_status("That field already exists; edit it instead.")
            return
        self.additions.append(entry)
        self._render_fields(-len(self.additions))
        self._set_status("Entry staged. Save and confirm to send it to iCloud.")

    def on_remove_entry(self, _event):
        field = self._selected_field()
        if field is None or self.future is not None or self.needs_reload:
            return
        if getattr(field, "pending", False):
            self.additions.pop(-field.index - 1)
            self._render_fields()
            self._set_status("Staged addition removed.")
            return
        if (getattr(field, "read_only", False) or not is_editable(field)
                or _kind(field) in NAME_KINDS | {"display name"}
                or self._entry_removed(field.index)):
            return
        message = (f"Stage removal of the entire {field.kind} entry? Address components and "
                   "organization units belonging to the entry will also be removed. "
                   "Unsaved edits to that entry will be discarded. Nothing is sent until "
                   "you confirm Save.")
        if self._ask(message, "Remove Contact Entry",
                     wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) != wx.YES:
            return
        self.removals.add(field.index)
        self.drafts = {index: pair for index, pair in self.drafts.items()
                       if index // 10 != field.index // 10}
        self._render_fields(field.index)
        self._set_status("Entry removal staged. Revert to restore it, or save and confirm.")

    def _validate(self, changes: dict[int, tuple[str, str]]) -> str | None:
        address_labels = {}
        for field in self.contact.fields:
            if field.index not in changes:
                continue
            value, label = changes[field.index]
            kind = _kind(field)
            problem = None
            if kind in REQUIRED_KINDS and not value.strip():
                problem = f"{field.kind} cannot be empty."
            elif _invalid_text(value):
                problem = f"{field.kind} contains unsupported control characters."
            elif kind == EMAIL_KIND and ("@" not in value or any(c.isspace() for c in value)):
                problem = "Enter a valid email address."
            elif kind == "birthday":
                problem = _birthday_problem(value)
            if not problem and label != field.label and (
                    not label.strip() or any(ord(c) < 32 or ord(c) == 127 for c in label)):
                problem = "A changed label must be a single, non-empty line."
            if kind in ADDRESS_KINDS:
                block = field.index // 10
                previous = address_labels.setdefault(block, label)
                if label != previous:
                    problem = "Address components must have the same label."
                if not any(changes.get(item.index, (item.value, item.label))[0].strip()
                           for item in self.contact.fields if _kind(item) in ADDRESS_KINDS
                           and item.index // 10 == block):
                    problem = "An address cannot be empty; remove the entry instead."
            if problem:
                for row, item in enumerate(self.field_rows):
                    if item.index == field.index:
                        self._select_field(row)
                        break
                return problem
        return None

    def on_save(self, _event: Any) -> None:
        changes = self._changes()
        if (self.future is not None or self.contact is None
                or not (changes or self.additions or self.removals)):
            return
        if self.needs_reload:
            self._set_status("Reload the contact before saving.")
            return
        problem = self._validate(changes)
        if not problem:
            for entry in self.additions:
                problem = _entry_problem(entry.kind, entry.value, entry.label)
                if problem:
                    break
        if problem:
            self._set_status(f"Not saved: {problem}")
            wx.Bell()
            return
        lines = [f"Save these changes to \u201c{self.contact.name}\u201d on iCloud?", ""]
        for field in self.contact.fields:
            if field.index in changes:
                lines.append(f"{field.kind}: {_describe(field.value, field.label)} \u2192 "
                             f"{_describe(*changes[field.index])}")
        for entry in self.additions:
            value = (", ".join(part for part in entry.value if part)
                     if isinstance(entry.value, tuple) else entry.value)
            lines.append(f"Add {entry.kind}: {_describe(value, entry.label)}")
        for index in sorted(self.removals):
            lines.append("Remove entire entry:")
            for field in self.contact.fields:
                if field.index // 10 == index // 10:
                    lines.append(f"  {field.kind}: {_describe(field.value, field.label)}")
        lines += ["", "Long values are shortened in this preview.",
                  ("Photos and other fields are not changed. If the contact changed on "
                      "iCloud since you loaded it, nothing will be saved.")]
        if self._ask("\n".join(lines), "Confirm iCloud Contact Change",
                     wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) != wx.YES:
            self._set_status("Save cancelled. Nothing was sent to iCloud.")
            return
        backend, client, contact = self.backend, self.client, self.contact
        additions, removals = tuple(self.additions), tuple(sorted(self.removals))

        def work():
            if additions or removals:
                backend.save_contact(client, contact, dict(changes), additions=additions,
                                     removals=removals, confirm_entry_changes=True)
            else:
                backend.save_contact(client, contact, dict(changes))
            try:
                return backend.load_contact(client, contact.url), None
            except Exception as exc:  # noqa: BLE001 - the save itself already succeeded
                return None, exc

        self._start("save", work, self._saved, f"Saving \u201c{contact.name}\u201d to iCloud.")

    def _saved(self, result: tuple[Any, Exception | None]) -> None:
        contact, _reload_error = result
        if contact is not None:
            self._loaded(contact)
            self._set_status(f"Saved \u201c{contact.name}\u201d and reloaded it from iCloud.")
        else:
            self._clear_contact()
            self._set_status("Saved, but the contact could not be reloaded. Load it again "
                             "before making more changes.")

    # ----------------------------------------------------------------- picker
    def _show_picked(self) -> None:
        self.picked_list.Set([f"{name} <{email}>" for name, email in self.picked])

    def on_add_checked(self, _event: Any) -> None:
        known = {email.casefold() for _, email in self.picked}
        added = 0
        for index in self.email_list.GetCheckedItems():
            name, email = self.email_choices[index]
            if email.casefold() not in known:
                self.picked.append((name, email))
                known.add(email.casefold())
                added += 1
            self.email_list.Check(index, False)
        self._show_picked()
        self._set_status(f"Added {added} addresses; {len(self.picked)} recipients chosen.")
        self._enable()

    def on_remove_picked(self, _event: Any) -> None:
        index = self.picked_list.GetSelection()
        if index == wx.NOT_FOUND:
            return
        _name, email = self.picked.pop(index)
        self._show_picked()
        if self.picked:
            self.picked_list.SetSelection(min(index, len(self.picked) - 1))
        self._set_status(f"Removed {email}; {len(self.picked)} recipients chosen.")
        self._enable()

    def on_ok(self, _event: Any) -> None:
        if self.future is not None:
            self._wait_message()
            return
        if not self.picked or not self._discard_ok():
            return
        self.result = list(self.picked)
        self._finish_dialog(wx.ID_OK)

    # ------------------------------------------------------------------ close
    def on_close(self, event: Any) -> None:
        veto = isinstance(event, wx.CloseEvent) and event.CanVeto()
        # The parent shares this client; it must not regain it while a worker uses it.
        # Only a non-vetoable close (for example Windows shutdown) skips this.
        if self.future is not None and (veto or not isinstance(event, wx.CloseEvent)):
            self._wait_message()
            if veto:
                event.Veto()
            return
        if (veto or not isinstance(event, wx.CloseEvent)) and not self._discard_ok():
            if veto:
                event.Veto()
            return
        self.result = []
        self._finish_dialog(wx.ID_CANCEL)

    def _wait_message(self) -> None:
        if self.busy_kind == "save":
            text = "Saving to iCloud. Wait until it finishes so the outcome is known."
        else:
            text = ("Working with iCloud. Wait until it finishes before "
                    + ("switching views." if self._embedded else "closing."))
        self._set_status(text)
        wx.Bell()

    def shutdown(self) -> None:
        """Ignore pending results and release the worker without waiting on the network."""
        if self.closing:
            return
        self.closing = True
        if self.future is not None:
            self.future.cancel()
        if self._owns_executor:
            self.executor.shutdown(wait=False, cancel_futures=True)

    def _finish_dialog(self, code: int) -> None:
        self.shutdown()
        if self.IsModal():
            self.EndModal(code)
        else:
            self.SetReturnCode(code)
            self.Hide()


class ContactsDialog(_ContactsView, wx.Dialog):
    """Browse, review and carefully edit iCloud contacts; optionally pick emails."""

    def __init__(self, parent: wx.Window | None, client: Any, *, picker: bool = False,
                 backend: Any = None, executor: Any = None,
                 call_after: Callable[..., Any] | None = None):
        wx.Dialog.__init__(
            self, parent, title="Choose Contacts from iCloud" if picker else "iCloud Contacts",
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self._embedded = False
        self._init_view(parent, client, picker=picker, backend=backend, executor=executor,
                        call_after=call_after)


class ContactsPanel(_ContactsView, wx.Panel):
    """Embeddable manager; the caller owns the client and view switching.

    Call can_leave() before switching away, then shutdown() before destruction.
    Accepting the discard prompt clears the loaded contact and its pending edits.
    shutdown() never waits for a running network request: if called while busy,
    retain the panel and do not reuse or close the client until can_leave() returns
    True. Shutdown discards edits without prompting. Destroying the panel also
    initiates this non-blocking shutdown.
    """

    def __init__(self, parent: wx.Window, client: Any, backend: Any = None):
        wx.Panel.__init__(self, parent)
        self._embedded = True
        self._init_view(parent, client, backend=backend)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)

    def can_leave(self) -> bool:
        """Check client idleness and confirm discarding any unsaved edits."""
        if self.closing:
            return self.future is None or self.future.done()
        if self.future is not None:
            self._wait_message()
            return False
        dirty = bool(self._changes() or self.additions or self.removals)
        if dirty:
            if not self._discard_ok():
                return False
            self._clear_contact()
            self._enable()
            self._set_status("Unsaved changes discarded.")
        return True

    def _on_destroy(self, event: Any) -> None:
        if event.GetEventObject() is self:
            self.shutdown()
        event.Skip()


def open_contacts(parent: wx.Window | None, client: Any, *, picker: bool = False,
                  backend: Any = None) -> list[tuple[str, str]]:
    """Show the modal contacts window.

    Returns ``[(name, email), ...]`` when ``picker`` is true and the user confirms,
    otherwise ``[]``. No invitation or message is sent. The caller keeps ownership
    of ``client``; Close, Escape and OK are refused while a worker is using it, so
    the client is idle when this returns (except after a non-vetoable close).
    """
    dialog = ContactsDialog(parent, client, picker=picker, backend=backend)
    try:
        code = dialog.ShowModal()
        return list(dialog.result) if picker and code == wx.ID_OK else []
    finally:
        dialog.shutdown()
        dialog.Destroy()


class ContactsSignInDialog(wx.Dialog):
    def __init__(self, parent: wx.Window | None, account=None):
        super().__init__(parent, title="Connect to iCloud Contacts")
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            self, label="Enter your Apple Account email and app-specific password. "
                        "Account storage is configured in Preferences."
        )
        notice.Wrap(self.FromDIP(460))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Apple Account &email:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.email = wx.TextCtrl(self, value=account["email"] if account else "")
        root.Add(self.email, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="App-specific &password:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.password = wx.TextCtrl(self, value=account["password"] if account else "",
                                    style=wx.TE_PASSWORD)
        root.Add(self.password, 0, wx.ALL | wx.EXPAND, 10)
        buttons = wx.StdDialogButtonSizer()
        connect = wx.Button(self, wx.ID_OK, "Connect")
        connect.SetDefault()
        buttons.AddButton(connect)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(root)
        bind_context_help(
            self,
            {self.email: "Enter your Apple Account email address.",
             self.password: "Enter your app-specific password, not your main Apple Account password."},
            "Connect to iCloud contacts. Account storage is configured in Preferences.",
            title="iCloud Contacts Help",
        )
        self.email.SetFocus()


def open_icloud_contacts(parent: wx.Window | None) -> None:
    """Open a standalone contacts session without requiring a calendar session."""
    from . import icloud_calendar
    from .icloud_account import account_for_window

    account = account_for_window(parent)
    if account and account["password"]:
        try:
            client = icloud_calendar.create_client(account["email"], account["password"])
        except icloud_calendar.ICloudError as exc:
            wx.MessageBox(str(exc), "iCloud Contacts", wx.OK | wx.ICON_ERROR, parent)
            return
        try:
            open_contacts(parent, client)
        finally:
            client.close()
        return

    with ContactsSignInDialog(parent, account) as dialog:
        while dialog.ShowModal() == wx.ID_OK:
            email = dialog.email.GetValue()
            password = dialog.password.GetValue()
            dialog.password.Clear()
            try:
                client = icloud_calendar.create_client(email, password)
            except icloud_calendar.ICloudError as exc:
                wx.MessageBox(str(exc), "iCloud Contacts", wx.OK | wx.ICON_ERROR, parent)
                continue
            finally:
                password = ""
            try:
                open_contacts(parent, client)
            finally:
                client.close()
            break


class ContactsBackupDialog(wx.Dialog):
    def __init__(self, parent, client, destination):
        super().__init__(parent, title="Back Up iCloud Contacts")
        from . import icloud_contacts

        self.cancelled = Event()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="contacts-backup")
        self.timer = wx.Timer(self)
        root = wx.BoxSizer(wx.VERTICAL)
        self.status = wx.StaticText(self, label="Reading iCloud contacts. Please wait.")
        root.Add(self.status, 0, wx.ALL, 12)
        self.cancel = wx.Button(self, wx.ID_CANCEL, "Cancel backup")
        root.Add(self.cancel, 0, wx.ALL | wx.ALIGN_RIGHT, 12)
        self.SetSizerAndFit(root)
        self.Bind(wx.EVT_BUTTON, self.on_cancel, self.cancel)
        self.Bind(wx.EVT_CLOSE, self.on_cancel)
        self.Bind(wx.EVT_TIMER, self.on_finish, self.timer)

        def run():
            try:
                return icloud_contacts.backup_contacts(client, destination, self.cancelled.is_set)
            finally:
                client.close()

        self.future = self.executor.submit(run)
        self.timer.Start(100)
        self.cancel.SetFocus()

    def on_cancel(self, _event):
        self.cancelled.set()
        self.cancel.Disable()
        self.status.SetLabel("Cancelling. Waiting for the current request to finish.")
        self.Layout()

    def on_finish(self, _event):
        if not self.future.done():
            return
        from . import icloud_calendar, icloud_contacts

        self.timer.Stop()
        self.executor.shutdown(wait=False)
        try:
            count = self.future.result()
        except (icloud_contacts.ContactsError, icloud_calendar.ICloudError) as exc:
            wx.MessageBox(str(exc), "Back Up iCloud Contacts", wx.OK | wx.ICON_INFORMATION, self)
        except Exception:  # noqa: BLE001 - never expose network details or contact data
            wx.MessageBox("The backup did not complete normally. Check your connection and the "
                          "chosen location before retrying; a backup file may already exist.",
                          "Back Up iCloud Contacts", wx.OK | wx.ICON_ERROR, self)
        else:
            wx.MessageBox(f"Saved {count} contact card(s). Keep the backup private.",
                          "Back Up iCloud Contacts", wx.OK | wx.ICON_INFORMATION, self)
        self.EndModal(wx.ID_OK)


def backup_icloud_contacts(parent: wx.Window) -> None:
    """Choose a private destination and export the saved iCloud account's contacts."""
    from . import icloud_calendar
    from .confirmations import confirm
    from .icloud_account import ICloudAccountError, account_for_window

    if not confirm(parent, "backup-icloud-contacts",
        "This backup contains private contact details and is not encrypted. "
        "It combines all iCloud address books into one vCard file. Continue?",
        "Back Up iCloud Contacts",
    ):
        return
    try:
        account = account_for_window(parent)
    except ICloudAccountError as exc:
        wx.MessageBox(str(exc), "Back Up iCloud Contacts", wx.OK | wx.ICON_ERROR, parent)
        return
    if account and account["password"]:
        email, password = account["email"], account["password"]
    else:
        with ContactsSignInDialog(parent, account) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            email, password = dialog.email.GetValue(), dialog.password.GetValue()
            dialog.password.Clear()
    with wx.FileDialog(parent, "Save iCloud contacts backup",
                       wildcard="vCard files (*.vcf)|*.vcf",
                       defaultFile="icloud-contacts.vcf", style=wx.FD_SAVE) as dialog:
        if dialog.ShowModal() != wx.ID_OK:
            return
        destination = Path(dialog.GetPath())
    try:
        client = icloud_calendar.create_client(email, password)
    except icloud_calendar.ICloudError as exc:
        wx.MessageBox(str(exc), "Back Up iCloud Contacts", wx.OK | wx.ICON_ERROR, parent)
        return
    finally:
        password = ""
    with ContactsBackupDialog(parent, client, destination) as dialog:
        dialog.ShowModal()