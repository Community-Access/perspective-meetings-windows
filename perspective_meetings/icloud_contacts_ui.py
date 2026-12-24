"""Accessible, session-only iCloud contacts manager and email address picker.

All network work runs on a background worker; results are delivered to the GUI
thread with ``wx.CallAfter``. Nothing read from iCloud is written to disk, except
the address books' names and locations, kept encrypted for the Windows user so
the next session can list contacts without three discovery round trips.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Event, Lock
from typing import Any
from urllib.parse import urlsplit

import wx
import wx.lib.scrolledpanel

from .choice_commit import bind_commit_choice
from .contacts_editor import PREF_KINDS, ContactEditor
from .context_help import bind_context_help, standard_buttons
from .speech import announce
from .timezone_picker import bind_choice_filter

# Field kinds the backend reports as editable (compared case-insensitively).
# Anything else is shown read-only and is never included in a save.
EDITABLE_KINDS = frozenset({
    "display name", "note", "email", "phone", "family name", "given name",
    "additional names", "name prefix", "name suffix", "organization",
    "organization unit", "job title", "role", "nickname", "birthday",
    "phonetic given name", "phonetic family name", "phonetic middle name", "maiden name",
    "related name", "url", "instant message", "date", "social profile",
    "address po box", "address extended", "address street", "address city",
    "address region", "address postal code", "address country",
})
ADDRESS_KINDS = frozenset(kind for kind in EDITABLE_KINDS if kind.startswith("address "))
NAME_KINDS = frozenset({"family name", "given name", "additional names",
                        "name prefix", "name suffix"})
LABEL_KINDS = frozenset({"email", "phone", "url", "instant message", "date", "related name",
                         "social profile"}) | ADDRESS_KINDS
REQUIRED_KINDS = frozenset({"display name", "email", "phone", "url", "related name", "job title",
                            "role", "nickname", "birthday", "phonetic given name",
                            "phonetic family name", "phonetic middle name", "maiden name",
                            "instant message", "date", "social profile"})
FIELD_TYPES = {name.casefold(): name for name in (
    "Display name", "Family name", "Given name", "Additional names", "Name prefix",
    "Name suffix", "Phonetic given name", "Phonetic family name", "Phonetic middle name",
    "Maiden name", "Nickname",
    "Organization", "Organization unit", "Job title", "Role", "Email", "Phone", "URL",
    "Address PO box", "Address extended", "Address street", "Address city",
    "Address region", "Address postal code", "Address country", "Related name",
    "Birthday", "Date", "Instant message", "Social profile", "Note", "Other (read only)",
)}
OTHER_KIND = "other (read only)"
FIELD_GROUPS = (
    ("All", "All"),
    ("Name", "Name"),
    ("Organization", "Organization"),
    ("Email", "Email"),
    ("Phone", "Phone"),
    ("Address", "Address"),
    ("URL", "URL"),
    ("Date", "Date"),
    ("Related name", "Related name"),
    ("Note", "Note"),
    ("Other", "Other"),
)
ENTRY_KINDS = ("Name", "Organization", "Organization unit", "Note", "Job title", "Role", "Nickname",
               "Birthday", "Phonetic given name", "Phonetic family name",
               "Phonetic middle name", "Maiden name",
               "Email", "Phone", "Address", "URL", "Social profile", "Instant message", "Date",
               "Related name")
LABELED_ENTRIES = frozenset({"Email", "Phone", "Address", "URL", "Instant message", "Date",
                             "Related name", "Social profile"})
# Nouns for reordered kinds in the save confirmation (fix.md Part 13).
ORDER_NOUNS = {"Email": "email", "Phone": "phone", "Address": "address", "URL": "website",
               "Instant message": "instant message", "Date": "date",
               "Related name": "related name", "Social profile": "social profile"}
ORDER_PLURALS = {"Email": "emails", "Phone": "phones", "Address": "addresses",
                 "URL": "websites", "Instant message": "instant messages", "Date": "dates",
                 "Related name": "related names", "Social profile": "social profiles"}
STANDARD_LABELS = ("Home", "Work", "School", "Mobile", "iPhone", "Main", "Other",
                   "Spouse", "Partner", "Father",
                   "Mother", "Parent", "Brother", "Sister", "Child", "Friend",
                   "Assistant", "Manager")
EMAIL_LABELS = ("Home", "Work", "School", "iCloud", "Other")
PHONE_LABELS = ("iPhone", "Mobile", "Main", "Home", "Work", "Home Fax", "Work Fax",
                "Pager", "Other")
ADDRESS_LABELS = ("Home", "Work", "School", "Other")
URL_LABELS = ("Homepage", "Work", "School", "Home", "Other")
INSTANT_MESSAGE_LABELS = ("AIM", "ICQ", "Jabber", "MSN", "Yahoo", "Facebook",
                          "WeChat", "QQ", "Skype", "Other")
DATE_LABELS = ("Anniversary", "Other")
# Social profile services, as icloud_contacts.SOCIAL_SERVICES names them.
SOCIAL_LABELS = ("X (Twitter)", "LinkedIn", "Facebook", "Instagram", "Flickr", "Myspace",
                 "Sina Weibo", "Tencent Weibo", "Yelp", "Game Center")
DATE_HINT = "YYYY-MM-DD, or MM-DD if the year is unknown"
RELATED_NAME_LABELS = ("Father", "Mother", "Parent", "Brother", "Sister", "Child",
                       "Spouse", "Partner", "Friend", "Assistant", "Manager", "Other")


def _label_choices(kind, *custom_labels):
    kind = str(kind).strip().casefold()
    choices = {
        "email": EMAIL_LABELS,
        "phone": PHONE_LABELS,
        "address": ADDRESS_LABELS,
        "url": URL_LABELS,
        "instant message": INSTANT_MESSAGE_LABELS,
        "date": DATE_LABELS,
        "birthday": ("Birthday", "Anniversary", "Other"),
        "related name": RELATED_NAME_LABELS,
        "social profile": SOCIAL_LABELS,
    }.get(kind, STANDARD_LABELS)
    result = list(choices)
    for label in custom_labels:
        label = str(label).strip()
        if label and label not in result:
            result.append(label)
    return tuple(result)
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
        bind_context_help(self, {
            self.visible_items: f"The {items} shown, in order. Arrow keys select one for Move "
                                f"up, Move down or Hide selected {item}.",
            self.up_button: f"Move the selected {item} one place earlier.",
            self.down_button: f"Move the selected {item} one place later.",
            self.hide_button: f"Move the selected {item} to Hidden {items}. The last visible "
                              f"{item} cannot be hidden.",
            self.hidden_items: f"{items.capitalize()} not shown. Select one, then choose Show "
                               f"selected {item}.",
            self.show_button: f"Move the selected hidden {item} to the end of Visible {items}.",
            **standard_buttons(self, ok=f"Use these {items} and this order.",
                               cancel=f"Close and keep the {items} as they were."),
        }, help_text, title=f"{title} Help")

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
        if re.fullmatch(r"\d{2}-\d{2}", value):
            date.fromisoformat("1604-" + value)  # a leap year: February 29 needs no year
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            date.fromisoformat(value)
        else:
            raise ValueError
    except ValueError:
        return ("Enter the date as YYYY-MM-DD, for example 1970-01-31, or MM-DD, "
                "for example 03-15, if the year is unknown.")
    return None


_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")


def _friendly_date(value):
    """"1970-01-31" -> "January 31, 1970"; "03-15" -> "March 15 (no year)"."""
    match = re.fullmatch(r"(?:(\d{4})-)?(\d{2})-(\d{2})", str(value))
    if not match or not 1 <= int(match.group(2)) <= 12:
        return str(value)
    year, month, day = match.groups()
    text = f"{_MONTHS[int(month) - 1]} {int(day)}"
    return f"{text}, {year}" if year else f"{text} (no year)"


def _format_social(value):
    """Accept "@name" or a pasted profile address and keep only the user name."""
    value = _clean_text(value)
    if "://" in value:
        path = urlsplit(value).path
        parts = [part for part in path.split("/") if part]
        value = parts[-1] if parts else value
    return value.lstrip("@") or value


def _social_problem(value):
    value = _format_social(value)
    if not value:
        return "Enter the user name."
    if any(char.isspace() or char in ';:,"\\' for char in value):
        return "A user name cannot contain spaces, semicolons, colons, commas or quotes."
    return None


def _clean_text(value):
    return " ".join(str(value).strip().split())


def _format_email(value):
    value = _clean_text(value)
    if "@" not in value:
        return value
    local, domain = value.rsplit("@", 1)
    return f"{local.strip()}@{domain.strip().lower()}"


def _email_problem(value):
    value = _format_email(value)
    if not re.fullmatch(r"[^@\s]+@(?:[^@\s]+\.)+[A-Za-z]{2,}", value):
        return "Enter a valid email address."
    return None


def _format_phone(value):
    value = _clean_text(value)
    leading_plus = value.startswith("+")
    digits = re.sub(r"\D", "", value)
    if leading_plus:
        if len(digits) == 11 and digits.startswith("1"):
            return f"+1 ({digits[1:4]}) {digits[4:7]}-{digits[7:]}"
        return "+" + digits
    if len(digits) == 10:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+1 ({digits[1:4]}) {digits[4:7]}-{digits[7:]}"
    if digits:
        return "+" + digits if leading_plus else digits
    return value


def _phone_problem(value):
    digits = re.sub(r"\D", "", value)
    if len(digits) < 7 or len(digits) > 15:
        return "Enter a valid phone number with 7 to 15 digits."
    if re.search(r"[A-Za-z]", value):
        return "Enter a phone number containing digits and common separators only."
    return None


def _format_url(value):
    value = _clean_text(value)
    if value and "://" not in value:
        value = "https://" + value
    return value


def _url_problem(value):
    value = _format_url(value)
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError
        if parsed.username or parsed.password or any(char.isspace() for char in value):
            raise ValueError
    except (ValueError, AttributeError):
        return "Enter a complete web URL, such as https://example.org."
    return None


def _format_date(value):
    value = _clean_text(value)
    compact = re.fullmatch(r"\d{8}", value)
    if compact:
        return f"{value[:4]}-{value[4:6]}-{value[6:]}"
    slash = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", value)
    if slash:
        month, day, year = slash.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    year_first = re.fullmatch(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", value)
    if year_first:
        year, month, day = year_first.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    no_year = re.fullmatch(r"(?:--)?(\d{1,2})[/-](\d{1,2})", value)
    if no_year:
        month, day = no_year.groups()
        return f"{int(month):02d}-{int(day):02d}"
    return value


def _format_field_value(kind, value):
    kind = str(kind).strip().casefold()
    if isinstance(value, tuple):
        return tuple(_clean_text(part) for part in value)
    if kind == "email":
        return _format_email(value)
    if kind == "phone":
        return _format_phone(value)
    if kind == "url":
        return _format_url(value)
    if kind in ("birthday", "date"):
        return _format_date(value)
    if kind == "social profile":
        return _format_social(value)
    return _clean_text(value)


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
    if kind == "Social profile":
        if not label.strip() or any(c in label for c in ';:,"\\') or any(
                ord(char) < 32 or ord(char) == 127 for char in label):
            return "Choose or type a service, without semicolons, colons, commas or quotes."
        return _social_problem(str(value))
    if kind in LABELED_ENTRIES and (
            not label.strip() or any(ord(char) < 32 or ord(char) == 127 for char in label)):
        return "Enter a single-line, non-empty label."
    if kind == "Email":
        return _email_problem(str(value))
    if kind == "Phone":
        return _phone_problem(str(value))
    if kind == "URL":
        return _url_problem(str(value))
    if kind in ("Birthday", "Date"):
        problem = _birthday_problem(value)
        if problem:
            return problem
    if kind not in LABELED_ENTRIES and label:
        return "This entry type does not accept a label."
    return None


def _new_contact_problem(given_name, family_name, email, phone):
    values = (given_name, family_name, email, phone)
    if not all(isinstance(value, str) for value in values):
        return "Enter valid contact values."
    if not (given_name.strip() or family_name.strip()):
        return "Enter a given name or family name."
    if any(ord(char) < 32 or ord(char) == 127 for value in values for char in value):
        return "Contact values cannot contain control characters."
    if email:
        problem = _email_problem(email)
        if problem:
            return problem
    if phone:
        problem = _phone_problem(phone)
        if problem:
            return problem
    return None


class ContactEntryDialog(wx.Dialog):
    """Collect a new backend entry, including structured name and address parts."""

    def __init__(self, parent, backend, entry=None):
        super().__init__(parent, title="Edit Staged Entry" if entry else "Add Contact Entry",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.backend = backend
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Entry &type:"), 0, wx.ALL, 8)
        self.kind = wx.Choice(self, choices=list(ENTRY_KINDS))
        self.kind.SetSelection(0)
        root.Add(self.kind, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        # The label (or service) comes before the value: "Work", then the address.
        self.entry_label = wx.StaticText(self, label="&Label (standard or custom):")
        root.Add(self.entry_label, 0, wx.ALL, 8)
        self.label = wx.ComboBox(self, choices=list(STANDARD_LABELS))
        root.Add(self.label, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.value_label = wx.StaticText(self, label="&Value:")
        root.Add(self.value_label, 0, wx.ALL, 8)
        # Notes are multi-line; every other value is one line, so Enter means OK.
        self.note_value = wx.TextCtrl(self, style=wx.TE_MULTILINE, size=self.FromDIP((-1, 60)))
        self.line_value = wx.TextCtrl(self)
        root.Add(self.note_value, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(self.line_value, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.value = self.line_value
        self.components = []
        for _ in range(7):
            label = wx.StaticText(self, label="")
            control = wx.TextCtrl(self)
            root.Add(label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
            root.Add(control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
            self.components.append((label, control))
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 8)
        self.SetSizer(root)
        self.kind.Bind(wx.EVT_CHOICE, self._kind_changed)
        self.Bind(wx.EVT_BUTTON, self._ok, id=wx.ID_OK)
        if entry is not None:
            self.kind.SetStringSelection(entry.kind)
            self.kind.Enable(False)
            if isinstance(entry.value, tuple):
                for (_, control), value in zip(self.components, entry.value):
                    control.ChangeValue(value)
            else:
                self.note_value.ChangeValue(entry.value)
                self.line_value.ChangeValue(entry.value)
            self.label.ChangeValue(entry.label)
        self._kind_changed(None)
        self.SetSize(self.FromDIP((480, 620)))
        self.SetMinSize(self.FromDIP((400, 420)))
        topics = {
            self.kind: "Choose what kind of entry to add, such as an email, phone, address or "
                       "birthday. The fields below change to match. When editing a staged "
                       "entry the type is fixed.",
            self.label: "Choose a standard label such as Work or Home, or type your own. For "
                        "a social profile this is the service, such as LinkedIn.",
            self.note_value: "Type the note. Enter starts a new line.",
            self.line_value: "Type the value. For a birthday or date use YYYY-MM-DD, or MM-DD "
                             "if the year is unknown. Enter chooses OK.",
            **standard_buttons(
                self,
                ok="Stage this entry on the contact. If something is missing or not valid, "
                   "a message says what and focus returns to that field.",
                cancel="Close without adding or changing the entry.",
            ),
        }
        for _label, control in self.components:
            topics[control] = ("One part of a structured entry, named by the label before "
                               "it, such as an address's street or city. Leave a part empty "
                               "to omit it.")
        bind_context_help(self, topics, "Choose an entry type, then enter its value or components. "
                          "For email, phone, address, URL, instant message, date and related name, select a standard label "
                          "or type a custom label. Enter birthdays and dates as YYYY-MM-DD, or "
                          "MM-DD if the year is unknown. For a social profile, choose or type the "
                          "service, then enter the user name; an @ sign or a pasted profile "
                          "address is accepted. Adding is staged until you confirm Save.",
                          title="Add Contact Entry Help")

    def _kind_changed(self, _event):
        kind = self.kind.GetStringSelection()
        parts = ENTRY_COMPONENTS.get(kind, ())
        current_label = self.label.GetValue()
        social = kind == "Social profile"
        if social != getattr(self, "_social_labels", False):
            current_label = ""  # "Work" is not a service, and a service is not a label
        self._social_labels = social
        choices = _label_choices(kind, current_label)
        self.label.Set(list(choices))
        bind_choice_filter(self.label, choices)
        self.label.ChangeValue(current_label)
        previous = self.value
        self.value = self.note_value if kind == "Note" else self.line_value
        if self.value is not previous:
            self.value.ChangeValue(previous.GetValue())
        self.entry_label.SetLabel("&Service (choose or type your own):" if social
                                  else "&Label (standard or custom):")
        self.value_label.SetLabel(
            "&User name:" if social
            else f"&{kind} ({DATE_HINT}):" if kind in ("Birthday", "Date") else "&Value:")
        self.value_label.Show(not parts)
        self.note_value.Show(not parts and kind == "Note")
        self.line_value.Show(not parts and kind != "Note")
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
        raw = (tuple(control.GetValue() for _, control in self.components[:len(parts)])
               if parts else self.value.GetValue())
        value = _format_field_value(kind, raw)
        return self.backend.ContactEntry(kind, value,
                                         self.label.GetValue() if kind in LABELED_ENTRIES else "")

    def _ok(self, _event):
        entry = self.entry()
        problem = _entry_problem(entry.kind, entry.value, entry.label)
        if problem:
            wx.MessageBox(problem, "Add Contact Entry", wx.OK | wx.ICON_WARNING, self)
            # Return to the field to fix, with its text selected.
            target = (self.label if entry.kind in LABELED_ENTRIES and not entry.label.strip()
                      else self.components[0][1] if ENTRY_COMPONENTS.get(entry.kind)
                      else self.value)
            target.SetFocus()
            if hasattr(target, "SelectAll"):
                target.SelectAll()
            return
        self.EndModal(wx.ID_OK)


class NewContactDialog(wx.Dialog):
    """Collect basic contact details before a separately confirmed create."""

    def __init__(self, parent):
        super().__init__(parent, title="New iCloud Contact",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        self.given_name = wx.TextCtrl(self)
        self.family_name = wx.TextCtrl(self)
        self.email = wx.TextCtrl(self)
        self.phone = wx.TextCtrl(self)
        for label, control in (
                ("&Given name:", self.given_name), ("&Family name:", self.family_name),
                ("&Email address (optional):", self.email), ("&Phone number (optional):", self.phone)):
            root.Add(wx.StaticText(self, label=label), 0, wx.ALL, 8)
            root.Add(control, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0,
                 wx.ALL | wx.EXPAND, 8)
        self.SetSizer(root)
        self.Bind(wx.EVT_BUTTON, self._ok, id=wx.ID_OK)
        self.SetSize(self.FromDIP((420, 360)))
        self.SetMinSize(self.FromDIP((360, 300)))
        bind_context_help(
            self, {
                self.given_name: "The contact's first or given name. Enter this, the family "
                                 "name, or both.",
                self.family_name: "The contact's last or family name. Enter this, the given "
                                  "name, or both.",
                self.email: "An email address for the contact, if you have one. You can add "
                            "more after it is created.",
                self.phone: "A phone number for the contact, if you have one. You can add "
                            "more after it is created.",
                **standard_buttons(
                    self,
                    ok="Check the details, then go on to confirm creating the contact. Nothing "
                       "is sent to iCloud before that confirmation.",
                    cancel="Close without creating a contact.",
                ),
            }, "Enter a given name or family name. Email and phone are optional. "
            "The contact is sent to the selected iCloud address book only after confirmation.",
            title="New iCloud Contact Help",
        )

    def values(self):
        given, family, email, phone = (
            control.GetValue() for control in
            (self.given_name, self.family_name, self.email, self.phone)
        )
        return (_clean_text(given), _clean_text(family),
                _format_email(email), _format_phone(phone))

    def _ok(self, _event):
        if problem := _new_contact_problem(*self.values()):
            wx.MessageBox(problem, "New iCloud Contact",
                          wx.OK | wx.ICON_WARNING, self)
            return
        self.EndModal(wx.ID_OK)


PRIVACY_NOTICE = (
    "Contact editing has not yet been fully verified with a live iCloud account. "
    "Contacts are read from iCloud when requested and kept in memory for this session; "
    "switching views may leave them in memory until the app closes. This view does not "
    "save contacts to a local database, though you can explicitly export them. "
    "Changes are sent to iCloud only after you confirm "
    "them, and a contact that changed on iCloud is never overwritten. Contact deletion is "
    "permanent after confirmation. Photos can be replaced with bounded JPEG/PNG images or "
    "removed after save confirmation. Other unsupported fields are preserved unchanged; "
    "deleting a contact removes all its data."
)
PICKER_NOTICE = (
    " Choosing addresses only fills in recipients; no invitations or messages are sent."
)



READ_KINDS = frozenset({"books", "list", "load", "photo"})

# Address books found this app session, per account (fix.md P4): only book names
# and URLs, never contacts, credentials or responses; kept in memory only. Views
# are recreated (dialogs, pickers), so this lives at module level.
_BOOKS_CACHE: dict[str, tuple[Any, ...]] = {}
_BOOKS_CACHE_LOCK = Lock()


def _account_key(client: Any) -> str:
    """Casefolded account email, without creating a lazy client on this thread."""
    key = getattr(client, "account_key", None)  # LazyClient: a plain attribute
    if key is None:
        key = getattr(client, "username", None)
    return str(key).strip().casefold() if isinstance(key, str) and key.strip() else ""


def _cached_books(key: str) -> list[Any]:
    with _BOOKS_CACHE_LOCK:
        return list(_BOOKS_CACHE.get(key, ())) if key else []


def _remember_books(key: str, books: list[Any]) -> None:
    if not key:
        return
    with _BOOKS_CACHE_LOCK:
        if books:
            _BOOKS_CACHE[key] = tuple(books)
        else:
            _BOOKS_CACHE.pop(key, None)


_BOOKS_FILE = "icloud-contacts-books.dpapi"


def _books_path(preferences_path: Path | None) -> Path | None:
    return None if preferences_path is None else preferences_path.with_name(_BOOKS_FILE)


def _account_digest(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _stored_books(path: Path | None, key: str, backend: Any) -> list[Any]:
    """Address books remembered from an earlier session (names and URLs only).

    Only iCloud HTTPS locations are accepted; anything unexpected is ignored and
    discovery runs as usual. The list is re-checked in the background anyway.
    """
    if path is None or not key or not path.exists():
        return []
    try:
        from .google_auth import WindowsTokenCache

        data = WindowsTokenCache(path).load()
        if not isinstance(data, dict) or data.get("account") != _account_digest(key):
            return []
        books = []
        for item in data.get("books", []):
            name, url = item
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
            if (not isinstance(name, str) or parts.scheme != "https"
                    or not (host == "icloud.com" or host.endswith(".icloud.com"))):
                return []
            books.append(backend.AddressBook(name, url))
        return books
    except Exception:  # noqa: BLE001 - a damaged cache only costs one discovery
        return []


def _store_books(path: Path | None, key: str, books: list[Any]) -> None:
    if path is None or not key:
        return
    try:
        from .google_auth import WindowsTokenCache

        cache = WindowsTokenCache(path)
        if books:
            cache.save({"account": _account_digest(key),
                        "books": [[str(book.name), str(book.url)] for book in books]})
        else:
            cache.clear()
    except Exception:  # noqa: BLE001 - remembering books is only a speed-up
        pass


def _book_signature(books: list[Any]) -> tuple[tuple[str, str], ...]:
    return tuple((str(book.name), str(book.url)) for book in books)


# Detail rows that are not an editable field (detail_targets values).
READ_ONLY_ROW = "read only"
PHOTO_ROW = "photo"
_PROPERTY_NAMES = {
    "X-SOCIALPROFILE": "Social profile", "X-ABDATE": "Date", "X-ABRELATEDNAMES": "Related person",
    "BDAY": "Birthday", "NOTE": "Note", "GEO": "Location", "TZ": "Time zone",
    "CATEGORIES": "Categories", "IMPP": "Instant message", "EMAIL": "Email", "TEL": "Phone",
    "URL": "Website", "ADR": "Address", "ORG": "Organization", "TITLE": "Job title",
    "NICKNAME": "Nickname", "N": "Name", "FN": "Display name", "ROLE": "Role",
    "LABEL": "Address label", "X-PHONETIC-ORG": "Phonetic organization",
    "X-ANNIVERSARY": "Anniversary", "X-SPOUSE": "Spouse", "X-ASSISTANT": "Assistant",
}


def _property_name(name: str) -> str:
    """A friendly name for a vCard property ("X-CUSTOM-THING" -> "Custom thing")."""
    key = str(name).upper()
    if key in _PROPERTY_NAMES:
        return _PROPERTY_NAMES[key]
    words = key.removeprefix("X-").replace("-", " ").replace("_", " ").strip().lower()
    printable = "".join(c if c.isprintable() else " " for c in words)
    return _one_line(printable, 60).capitalize() or "Other detail"


def _title(label: str) -> str:
    label = str(label or "").strip()
    return label[:1].upper() + label[1:] if label else ""


def _caption_escape(text: str) -> str:
    return str(text).replace("&", "&&")


class _VirtualContactList(wx.ListCtrl):
    """Report list that draws only visible rows (fast with thousands of contacts)."""

    def __init__(self, parent: wx.Window, view: Any, size=wx.DefaultSize):
        super().__init__(parent, size=size,
                         style=wx.LC_REPORT | wx.LC_VIRTUAL | wx.LC_SINGLE_SEL)
        self._view = view
        self._rows: list[Any] = []
        self._placeholder = ""

    def show(self, rows: list[Any]) -> None:
        selected = self.GetFirstSelected()
        while selected != wx.NOT_FOUND:
            self.Select(selected, False)
            selected = self.GetNextSelected(selected)
        self._rows = rows
        self.SetItemCount(len(rows) if rows or not self._placeholder else 1)
        self.Refresh()

    def set_placeholder(self, text: str) -> None:
        if text != self._placeholder:
            self._placeholder = text
            self.show(self._rows)

    def select_row(self, row: int) -> None:
        if 0 <= row < len(self._rows):
            self.Select(row)
            self.Focus(row)
            self.EnsureVisible(row)

    def OnGetItemText(self, item: int, column: int) -> str:
        if not self._rows:
            return self._placeholder if column == 0 else ""
        if not 0 <= item < len(self._rows):
            return ""
        columns = self._view.view_preferences["columns"]
        if not 0 <= column < len(columns):
            return ""
        return self._view._column_text(self._rows[item], columns[column])


class _LazyBackend:
    """Import the iCloud contacts backend on first use (normally on the worker)."""

    def __getattr__(self, name):
        from . import icloud_contacts

        return getattr(icloud_contacts, name)


def _load_backend():
    return _LazyBackend()


def _kind(field: Any) -> str:
    return str(field.kind).strip().casefold()


def is_editable(field: Any) -> bool:
    return _kind(field) in EDITABLE_KINDS


def _one_line(text: str, limit: int = _PREVIEW_LIMIT) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "\u2026"


def _join_and(words: list[str]) -> str:
    """ "email", "email and phone", "email, phone and address"."""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _describe(value: str, label: str) -> str:
    shown = _one_line(value) or "(empty)"
    return f"{shown} ({label})" if label else shown


def _announce_status(status: wx.Window) -> None:
    wx.Accessible.NotifyEvent(wx.ACC_EVENT_OBJECT_VALUECHANGE, status, wx.OBJID_CLIENT, wx.ACC_SELF)


def _safe_set_focus(control: wx.Window | None) -> bool:
    """Restore focus only while a live, enabled, visible control can accept it."""
    if control is None:
        return False
    try:
        if (control.IsBeingDeleted() or not control.IsEnabled()
                or not control.IsShown()):
            return False
        control.SetFocus()
        return True
    except (RuntimeError, wx.wxAssertionError):
        return False


def _is_within(window: wx.Window | None, ancestor: wx.Window | None) -> bool:
    """True when ``window`` is ``ancestor`` or one of its descendants."""
    while window is not None and ancestor is not None:
        if window == ancestor:
            return True
        if window.IsTopLevel():
            return False
        window = window.GetParent()
    return False


def _focusable(window: wx.Window | None) -> bool:
    """Live, enabled and shown, including every parent up to the top-level window.

    (IsShown() alone is true for a child of a hidden panel.)
    """
    try:
        if window is None or window.IsBeingDeleted():
            return False
        current = window
        while current is not None:
            if not current.IsShown() or not current.IsEnabled():
                return False
            if current.IsTopLevel():
                break
            current = current.GetParent()
        return True
    except RuntimeError:
        return False


_edit_hint_spoken = False


def _deliver_safely(dialog: ContactsDialog | ContactsPanel, future: Future) -> None:
    """GUI-thread entry point; ignores results for closed or destroyed views."""
    try:
        if not dialog or dialog.closing:
            return
    except RuntimeError:
        return
    dialog._deliver(future)


def _deliver_books_refresh_safely(dialog: ContactsDialog | ContactsPanel, future: Future) -> None:
    try:
        if not dialog or dialog.closing:
            return
    except RuntimeError:
        return
    dialog._books_refreshed(future)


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
        self.contact_load_timer: wx.Timer | None = None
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
        # Staged entry order {kind: [field index or ("new", n)]}, changed kinds only.
        self.order: dict[str, list] = {}
        self.field_rows: list[Any] = []
        self.active_field_group = "All"
        self.field_notebook: wx.Notebook | None = None
        self.field_search: wx.TextCtrl | None = None
        self.field_choice: wx.ComboBox | None = None
        self.repeat_kind_choice: wx.Choice | None = None
        self.repeat_entry_list: wx.ListBox | None = None
        self.repeat_label_ctrl: wx.ComboBox | None = None
        self.repeat_value_ctrl: wx.TextCtrl | None = None
        self.repeat_address_controls: dict[str, wx.TextCtrl] = {}
        self.repeat_entries: list[dict[str, Any]] = []
        self.needs_reload = False
        self.selected_row: int | None = None
        self.email_choices: list[tuple[str, str]] = []
        self.picked: list[tuple[str, str]] = []
        self.result: list[tuple[str, str]] = []
        self.photo_update: tuple[bytes, str, str, int, int] | None = None
        self.photo_removal = False
        self.photo_supported = False
        self.photo_present = False
        self.photo_problem = ""
        self.create_needs_reconcile = False
        self.account_key = _account_key(client)
        self.books_refresh: Future | None = None
        self._books_refresh_pending = False
        self._build()
        self._enable()
        self._open_books()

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

        self._label(root, "Address &book:")
        self.book_choice = wx.Choice(panel)
        root.Add(self.book_choice, 0, wx.ALL | wx.EXPAND, 6)

        self._label(root, "&Search contacts by name or email:")
        self.search_contacts = wx.TextCtrl(panel, style=wx.TE_PROCESS_ENTER)
        root.Add(self.search_contacts, 0, wx.ALL | wx.EXPAND, 6)
        # Kept for compatibility; Escape in the search box also clears it.
        self.clear_search_button = wx.Button(panel, label="Clear search")
        root.Add(self.clear_search_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
        self.contacts_label = self._label(root, "Contact &list:")
        self.contact_list = _VirtualContactList(panel, self, size=self.FromDIP((650, 160)))
        root.Add(self.contact_list, 1, wx.ALL | wx.EXPAND, 6)
        self.sort_notice = wx.StaticText(panel, label="")
        root.Add(self.sort_notice, 0, wx.LEFT | wx.RIGHT, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.load_button = wx.Button(panel, label="Open selected contact")
        self.new_contact_button = wx.Button(panel, label="New contact...")
        self.menu_button = wx.Button(panel, label="Contact &actions...")
        for control in (self.load_button, self.new_contact_button, self.menu_button):
            row.Add(control, 0, wx.RIGHT, 8)
        root.Add(row, 0, wx.LEFT | wx.RIGHT, 10)
        # Rare actions live in the Contact actions menu; these stay as hidden
        # command targets so existing handlers and shortcuts keep working.
        self.refresh_button = wx.Button(panel, label="Refresh contacts")
        self.find_books_button = wx.Button(panel, label="Find address books again")
        self.reload_button = wx.Button(panel, label="Reload loaded contact")
        self.columns_button = wx.Button(panel, label="Contact columns...")
        for control in (self.refresh_button, self.find_books_button, self.reload_button,
                        self.columns_button):
            control.Hide()

        self.loaded_text = wx.StaticText(panel, label="No contact loaded.")
        root.Add(self.loaded_text, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.contact_identity = wx.StaticText(panel, label="")
        self.contact_identity.SetFont(wx.Font(
            self.FromDIP(16), wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD
        ))
        root.Add(self.contact_identity, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.cancel_button = wx.Button(panel, label="Cancel iCloud operation")
        root.Add(self.cancel_button, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.cancel_button.Enable(False)
        self.cancel_button.Hide()

        self.details = self.details_label = self.editor = None
        self.edit_button = self.save_button = self.cancel_edit_button = None
        self.editing = False
        if not self.picker:
            self._build_review_and_editor(root, panel)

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
        panel.SetupScrolling(scrollToTop=False, scrollIntoView=True)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        if not self._embedded:
            self.SetEscapeId(wx.ID_CANCEL)
            self.SetSize(self.FromDIP((760, 860 if self.picker else 780)))
            self.SetMinSize(self.FromDIP((600, 520)))

        self._render_columns()
        bind = self.Bind
        self.book_commit = bind_commit_choice(self.book_choice, lambda: self.on_book(None),
                                              on_pending=self._pending_hint)
        bind(wx.EVT_TEXT, self.on_search_contacts, self.search_contacts)
        bind(wx.EVT_KEY_DOWN, self.on_search_key, self.search_contacts)
        # Char hook runs before the dialog's Escape (close) handling.
        self.search_contacts.Bind(wx.EVT_CHAR_HOOK, self.on_search_char_hook)
        bind(wx.EVT_TEXT_ENTER, lambda _e: self._search_to_results(), self.search_contacts)
        # Edit-mode Escape / Ctrl+S anywhere in the view (Save, Cancel editing...).
        panel.Bind(wx.EVT_CHAR_HOOK, self._on_view_char_hook)
        bind(wx.EVT_LIST_ITEM_SELECTED, self.on_contact_selected, self.contact_list)
        bind(wx.EVT_LIST_ITEM_DESELECTED, lambda _e: self._enable(), self.contact_list)
        bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_load, self.contact_list)
        bind(wx.EVT_LIST_COL_CLICK, self.on_column_click, self.contact_list)
        bind(wx.EVT_LIST_ITEM_RIGHT_CLICK, self.on_contact_right_click, self.contact_list)
        bind(wx.EVT_CONTEXT_MENU, self.on_context_menu, self.contact_list)
        self.contact_list.Bind(wx.EVT_KEY_DOWN, self.on_contact_list_key)
        bind(wx.EVT_BUTTON, self.on_cancel_operation, self.cancel_button)
        for control, handler in (
            (self.refresh_button, self.on_refresh), (self.find_books_button, self.on_find_books),
            (self.load_button, self.on_load), (self.reload_button, self.on_reload),
            (self.new_contact_button, self.on_new_contact),
            (self.columns_button, self.on_columns), (self.menu_button, self.on_context_menu),
            (self.clear_search_button, self.on_clear_search),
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

    def _bind_help(self) -> None:
        topics = {
            self.book_choice: "Choose an iCloud address book, then press Enter. Arrow keys "
                              "only preview the choice.",
            self.contact_list: "Arrow keys move through contacts without opening them. Press "
                               "Enter to open the selected contact and read its details. "
                               "F2 opens it for editing. Contact actions or the Applications "
                               "key offer sorting, copying, export and more.",
            self.menu_button: "Open contact actions: refresh, sort, columns, export, photo, "
                              "delete and more.",
            self.search_contacts: "Filter by contact name or email. Press Down Arrow or Enter "
                                  "to move to the results. Press Escape to clear the search.",
            self.clear_search_button: "Clear the contact search and show every contact.",
            self.load_button: "Open the selected contact and read its details.",
            # The next eight are hidden command targets for the Contact actions
            # menu and shortcuts; they still answer F1 if focus ever lands there.
            self.refresh_button: "Download the contact list of this address book again. "
                                 "Unsaved edits are discarded after confirmation.",
            self.find_books_button: "Look up your iCloud address books again instead of "
                                    "using the list found earlier in this session.",
            self.reload_button: "Download the open contact again to see changes made "
                                "elsewhere. Unsaved edits are discarded after confirmation.",
            self.columns_button: "Choose which columns the contact list shows and their order.",
            # Built only outside the picker, so looked up with getattr.
            getattr(self, "delete_contact_button", None): (
                "Permanently delete the open contact from iCloud after a confirmation. If it "
                "changed on iCloud since you opened it, nothing is deleted."),
            getattr(self, "export_contact_button", None): (
                "Save the open contact as a vCard (.vcf) file to share or import into Outlook "
                "and other apps. iCloud is not changed."),
            getattr(self, "choose_photo_button", None): (
                "Choose a picture file for the contact. The photo change is staged and sent "
                "only when you save and confirm."),
            getattr(self, "remove_photo_button", None): (
                "Stage removing the contact's photo. It is removed from iCloud only when you "
                "save and confirm."),
            getattr(self, "save_photo_button", None): (
                "Download the contact's photo and save it as a picture file. iCloud is not "
                "changed."),
            getattr(self, "revert_photo_button", None): (
                "Undo a staged photo change or removal. The iCloud photo stays as it is."),
            self.cancel_button: "Stop waiting for the current iCloud request. If it was a "
                                "change, whether iCloud applied it is unknown; refresh to "
                                "check.",
            self.new_contact_button: "Create a contact in the selected address book. Review "
                                     "the details and confirm before anything is sent.",
            self.details: "Details of the open contact, one per line. Arrow keys read them. "
                          "Press Enter or F2 to edit the selected detail. Ctrl+C copies it.",
            self.edit_button: "Edit the open contact. Ctrl+S saves after a review; Escape "
                              "cancels.",
            self.save_button: "Review and confirm all changes before they are sent to "
                              "iCloud. If the contact changed on iCloud, nothing is saved.",
            self.cancel_edit_button: "Stop editing. Unsaved changes are discarded after "
                                     "confirmation.",
            getattr(self, "add_field_button", None): "Add a field such as a nickname, "
                                                     "birthday or note.",
            self.status: "Progress, results and errors for the current operation.",
            self.close_button: "Close this window once no iCloud operation is running. "
                               "Unsaved edits are discarded after confirmation; contacts "
                               "are not stored locally.",
        }
        if self.picker:
            topics.update({
                self.email_list: "Email addresses of the loaded contact. Check the ones to use, "
                                 "then choose Add checked addresses. Open a contact first.",
                self.add_button: "Add the checked email addresses to the chosen recipients.",
                self.picked_list: "Recipients that will be returned. No invitation is sent.",
                self.remove_button: "Remove the selected recipient from the chosen list.",
                self.ok_button: "Return the chosen addresses. No invitation or message is sent.",
            })
        fallback = (("Choose individual email addresses from your iCloud contacts"
                     if self.picker else "Browse, review and carefully edit your iCloud contacts") +
                    ". " + PRIVACY_NOTICE + (PICKER_NOTICE if self.picker else ""))
        bind_context_help(self, {key: value for key, value in topics.items() if key is not None},
                          fallback, title="iCloud Contacts Help")

    # -------------------------------------------------------------- utilities
    def _build_review_and_editor(self, root, panel):
        self.details_label = self._label(root, "&Details:")
        self.details = wx.ListCtrl(panel, size=self.FromDIP((650, 180)),
                                   style=wx.LC_REPORT | wx.LC_NO_HEADER | wx.LC_SINGLE_SEL)
        self.details.InsertColumn(0, "Detail", width=self.FromDIP(620))
        root.Add(self.details, 1, wx.ALL | wx.EXPAND, 6)
        self.detail_targets: list[int | None] = []
        self.edit_button = wx.Button(panel, label="Edit contact (F2)")
        root.Add(self.edit_button, 0, wx.LEFT | wx.RIGHT, 10)
        self.editor = ContactEditor(
            panel, backend=self.backend, label_choices=_label_choices,
            on_change=self._editor_changed, announce=self._announce,
            on_save=lambda: self.on_save(None), on_cancel=self.cancel_edit)
        root.Add(self.editor, 0, wx.ALL | wx.EXPAND, 4)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.add_field_button = wx.Button(panel, label="Add other field...")
        self.save_button = wx.Button(panel, label="Save changes... (Ctrl+S)")
        self.cancel_edit_button = wx.Button(panel, label="Cancel editing (Esc)")
        for control in (self.add_field_button, self.save_button, self.cancel_edit_button):
            row.Add(control, 0, wx.RIGHT, 8)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.edit_row = row
        self.photo_notice = wx.StaticText(panel, label="No contact loaded.")
        self.photo_notice.Wrap(self.FromDIP(700))
        root.Add(self.photo_notice, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        # Rare contact actions are offered from the Contact actions menu.
        self.delete_contact_button = wx.Button(panel, label="Delete contact...")
        self.export_contact_button = wx.Button(panel, label="Export contact...")
        self.choose_photo_button = wx.Button(panel, label="Choose photo...")
        self.remove_photo_button = wx.Button(panel, label="Remove photo")
        self.save_photo_button = wx.Button(panel, label="Save photo to file...")
        self.revert_photo_button = wx.Button(panel, label="Revert photo change")
        for control in (self.delete_contact_button, self.export_contact_button,
                        self.choose_photo_button, self.remove_photo_button,
                        self.save_photo_button, self.revert_photo_button):
            control.Hide()
        bind = self.Bind
        bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_detail_activated, self.details)
        bind(wx.EVT_CONTEXT_MENU, self.on_detail_context, self.details)
        self.details.Bind(wx.EVT_KEY_DOWN, self.on_details_key)
        self.details.Bind(wx.EVT_SET_FOCUS, self._on_details_focus)
        for control, handler in (
            (self.edit_button, lambda _e: self.enter_edit()),
            (self.save_button, self.on_save),
            (self.cancel_edit_button, lambda _e: self.cancel_edit()),
            (self.add_field_button, self.on_add_entry),
            (self.delete_contact_button, self.on_delete_contact),
            (self.export_contact_button, self.on_export_contact),
            (self.choose_photo_button, self.on_choose_photo),
            (self.remove_photo_button, self.on_remove_photo),
            (self.save_photo_button, self.on_save_photo),
            (self.revert_photo_button, self.on_revert_photo),
        ):
            bind(wx.EVT_BUTTON, handler, control)
        self._show_mode()

    def _writing(self) -> bool:
        return self.future is not None and self.busy_kind not in READ_KINDS

    def _announce(self, text: str, *, delay_ms: int = 0) -> None:
        # Module-level fallback keeps the value-change path patchable in tests.
        announce(text, getattr(self, "status", None), delay_ms=delay_ms,
                 fallback=lambda window: _announce_status(window))

    def _park_focus(self, *leaving: wx.Window | None) -> None:
        """Move focus off controls about to be disabled or hidden.

        Goes to the editor's first field while editing, otherwise the contact list.
        """
        leaving = tuple(window for window in leaving if window is not None)
        focus = wx.Window.FindFocus()
        if focus is None or not leaving or not any(_is_within(focus, w) for w in leaving):
            return
        candidates = []
        if self.editing and self.editor is not None:
            candidates.append(self.editor.first_control())
        candidates.append(self.contact_list)
        for target in candidates:
            if (target is not None and not any(_is_within(target, w) for w in leaving)
                    and _focusable(target)):
                target.SetFocus()
                return

    def _pending_hint(self, text: str) -> None:
        self._set_status(text)

    def _announce_if_still_loading(self, future: Future, message: str) -> None:
        try:
            if not self.closing and self.future is future:
                self._announce(message)
        except RuntimeError:
            pass

    def on_contact_list_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_F2 and not event.HasAnyModifiers() and not self.picker:
            self.on_load(None, edit=True)
            return
        event.Skip()

    def _after_open(self, url: str, *, edit: bool) -> None:
        if self.contact is None or self.contact.url != url:
            return
        if self.picker:
            if wx.Window.FindFocus() is self.contact_list and self.email_list.IsEnabled():
                _safe_set_focus(self.email_list)
            return
        if edit:
            self.enter_edit()
            return
        focus = wx.Window.FindFocus()
        selected = self._selected_summary()
        name = self.contact.name or "Unnamed contact"
        # Focus lost (editor torn down by a reload, a control disabled or hidden).
        lost = focus is None or not _focusable(focus)
        if lost or (focus in (self.contact_list, self.load_button, self.status, self.details)
                    and selected is not None and selected.url == url):
            self._focus_details()
            self._announce(f"{name} opened.", delay_ms=150)
        else:
            self._announce(f"{name} opened. Tab to read details.")

    def _detail_lines(self) -> list[tuple[str, int | None]]:
        contact = self.contact
        if contact is None:
            return []
        lines: list[tuple[str, int | None]] = []
        fields = [field for field in contact.fields if is_editable(field)]
        addresses: dict[int, list[Any]] = {}
        # The first of several emails, phones or addresses is the default
        # (fix.md Part 13); other kinds only have an order.
        pref = {kind.casefold() for kind in PREF_KINDS}
        counts: dict[str, int] = {}
        for field in fields:
            if _kind(field) in LABEL_KINDS and _kind(field) not in ADDRESS_KINDS:
                counts[_kind(field)] = counts.get(_kind(field), 0) + 1
        seen: set[str] = set()
        for field in fields:
            kind = _kind(field)
            value, label = self.drafts.get(field.index, (field.value, field.label))
            if kind in ADDRESS_KINDS:
                addresses.setdefault(field.index // 10, []).append(field)
                continue
            label_text = _title(label)
            if kind in ("birthday", "date"):
                value = _friendly_date(value)
            if kind in LABEL_KINDS:
                noun = {"email": "email", "phone": "phone", "url": "website",
                        "instant message": "instant message", "date": "date",
                        "related name": "", "social profile": "profile"}.get(kind, kind)
                name = (f"{label_text} {noun}".strip() if label_text
                        else (noun or "Related person").capitalize())
                if kind in pref and counts.get(kind, 0) > 1 and kind not in seen:
                    name += " (default)"
                seen.add(kind)
            else:
                ordinal = getattr(field, "ordinal", 1)
                name = f"{field.kind} ({ordinal})" if ordinal > 1 else str(field.kind)
            lines.append((f"{name}: {_one_line(value) or '(empty)'}", field.index))
        for number, block in enumerate(sorted(addresses)):
            parts = sorted(addresses[block], key=lambda item: item.index)
            label = _title(self.drafts.get(parts[0].index, (parts[0].value, parts[0].label))[1])
            values = [_one_line(self.drafts.get(p.index, (p.value, p.label))[0]) for p in parts]
            text = ", ".join(value for value in values if value.strip())
            name = f"{label} address" if label else "Address"
            if number == 0 and len(addresses) > 1:
                name += " (default)"
            lines.append((f"{name}: {text or '(empty)'}", parts[0].index))
        order = {"name": 0, "email": 1, "phone": 2, "address": 3}
        lines.sort(key=lambda line: next((rank for key, rank in order.items()
                                          if key in line[0].split(":")[0].casefold()), 4))
        # Bookkeeping (version, UID, labels, photo hashes...) is never listed: it is
        # noise to a person and is kept unchanged on save.
        for prop in getattr(contact, "read_only", ()):
            value = str(getattr(prop, "value", "") or "")
            if getattr(prop, "technical", not value) or not value.strip():
                continue
            text = f"{_property_name(prop.name)}: {_one_line(value)} (read only)"
            lines.append((text, READ_ONLY_ROW))
        photo = self._photo_line()
        if photo:
            lines.append((photo, PHOTO_ROW))
        return lines

    def _photo_line(self) -> str:
        if self.photo_update is not None:
            name = self.photo_update[2]
            return (f"Photo: yes (replacement staged: {name})" if self.photo_present
                    else f"Photo: none yet ({name} staged)")
        if self.photo_removal:
            return "Photo: yes (removal staged)"
        if self.photo_present:
            return "Photo: yes" if self.photo_supported else "Photo: yes (change it in Apple Contacts)"
        return ""

    def _render_details(self) -> None:
        if self.details is None:
            return
        lines = self._detail_lines()
        selected = self.details.GetFirstSelected()
        self.details.DeleteAllItems()
        self.detail_targets = [target for _text, target in lines]
        if not lines:
            self.details.InsertItem(0, "No contact open. Press Enter on a contact to open it.")
            self.detail_targets = [None]
        for row, (text, _target) in enumerate(lines):
            self.details.InsertItem(row, text)
        if 0 <= selected < self.details.GetItemCount():
            # Keep the reader's place when the same contact is redrawn.
            self.details.Select(selected)
            self.details.Focus(selected)
        name = self.contact.name if self.contact is not None else ""
        self.details_label.SetLabel("&Details for " + _caption_escape(name) + ":" if name
                                    else "&Details:")

    def _focus_details(self, row: int = 0) -> None:
        if self.details is None or not self.details.IsShown():
            return
        row = max(0, min(row, self.details.GetItemCount() - 1))
        self.details.Select(row)
        self.details.Focus(row)
        self.details.EnsureVisible(row)
        _safe_set_focus(self.details)

    def _on_details_focus(self, event: wx.FocusEvent) -> None:
        if self.details.GetFirstSelected() == wx.NOT_FOUND and self.details.GetItemCount():
            self.details.Select(0)
            self.details.Focus(0)
        event.Skip()

    def on_detail_activated(self, event: wx.ListEvent) -> None:
        self._activate_detail(event.GetIndex())

    def _activate_detail(self, row: int) -> None:
        target = self._detail_target(row)
        if target == READ_ONLY_ROW:
            self._explain("This detail is read only. It is kept unchanged when you save.")
        elif target == PHOTO_ROW:
            self._popup_photo_menu(row)
        else:
            self.enter_edit(target if isinstance(target, int) else None)

    def _detail_target(self, row: int) -> int | str | None:
        return self.detail_targets[row] if 0 <= row < len(self.detail_targets) else None

    def _explain(self, text: str) -> None:
        """Show and speak why an action did nothing, after any menu closes."""
        self._set_status(text, announce=False)
        self._announce(text, delay_ms=150)

    def _popup_photo_menu(self, row: int) -> None:
        menu = self._photo_menu()
        try:
            rect = self.details.GetItemRect(max(row, 0))
            self.details.PopupMenu(menu, wx.Point(rect.x + 16, rect.y + rect.height))
        finally:
            menu.Destroy()

    def on_details_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        row = self.details.GetFirstSelected()
        if key == wx.WXK_F2 and not event.HasAnyModifiers():
            self._activate_detail(row)
            return
        if key == ord("C") and event.GetModifiers() == wx.MOD_CONTROL:
            self._copy_detail(row)
            return
        event.Skip()

    def _copy_detail(self, row: int, *, all_lines: bool = False) -> None:
        if all_lines:
            text = "\n".join(self.details.GetItemText(i) for i in range(self.details.GetItemCount()))
        elif row >= 0:
            line = self.details.GetItemText(row)
            text = line.split(": ", 1)[1] if ": " in line else line
        else:
            return
        ok = False
        if wx.TheClipboard.Open():
            try:
                ok = wx.TheClipboard.SetData(wx.TextDataObject(text))
            finally:
                wx.TheClipboard.Close()
        self._set_status("Copied." if ok else "Could not open the clipboard.")

    def on_detail_context(self, _event) -> None:
        row = self.details.GetFirstSelected()
        menu = wx.Menu()
        try:
            photo_row = self._detail_target(row) == PHOTO_ROW and not self.picker
            if photo_row:
                menu.AppendSubMenu(self._photo_menu(), "Photo")
            for label, handler, enabled in (
                # On the Photo line "Edit" would only reopen the Photo menu above.
                ("Edit this detail\tF2", lambda _e: self._activate_detail(row),
                 self.contact is not None and not photo_row),
                ("Copy value\tCtrl+C", lambda _e: self._copy_detail(row), row >= 0),
                ("Copy all details", lambda _e: self._copy_detail(row, all_lines=True),
                 self.contact is not None),
            ):
                item = menu.Append(wx.ID_ANY, label)
                item.Enable(enabled)
                menu.Bind(wx.EVT_MENU, handler, item)
            self.PopupMenu(menu)
        finally:
            menu.Destroy()

    # -------------------------------------------------------------- edit mode
    def _show_mode(self, focus_target: wx.Window | None = None) -> None:
        if self.editor is None:
            return
        editing = self.editing and self.contact is not None
        wanted = [(self.details_label, not editing), (self.details, not editing),
                  (self.edit_button, not editing and self.contact is not None),
                  (self.editor, editing)]
        wanted += [(control, editing) for control in
                   (self.add_field_button, self.save_button, self.cancel_edit_button)]
        # Show first, then move focus, then hide: focus never sits on a hidden control.
        for control, shown in wanted:
            if shown:
                control.Show()
        hiding = [control for control, shown in wanted if not shown and control.IsShown()]
        focus = wx.Window.FindFocus()
        if focus is not None and any(_is_within(focus, control) for control in hiding):
            target = focus_target or (self.editor.first_control() if editing else self.details)
            if not _safe_set_focus(target):
                self._park_focus(*hiding)
        for control in hiding:
            control.Hide()
        self.panel.Layout()
        self.panel.FitInside()

    def enter_edit(self, index: int | None = None) -> None:
        if self.picker or self.contact is None or self.needs_reload:
            if self.needs_reload:
                self._set_status("Reload the contact before editing it.")
            return
        global _edit_hint_spoken
        self.editor.load(self.contact, self.drafts, self.additions, self.removals,
                         self.order)
        self.editing = True
        target = self.editor.control_for(index) or self.editor.first_control()
        self._show_mode(focus_target=target)
        self._enable()
        _safe_set_focus(target)
        name = self.contact.name or "this contact"
        hint = "" if _edit_hint_spoken else " Ctrl+S saves, Escape cancels."
        _edit_hint_spoken = True
        self._announce(f"Editing {name}.{hint}", delay_ms=150)

    def _editor_changed(self) -> None:
        if not self.editing or self.editor is None:
            return
        self.drafts, self.additions, removals, order = self.editor.collect()
        self.removals = removals
        self.order = order
        self._enable()

    def cancel_edit(self) -> None:
        if not self.editing:
            return
        if self._writing():
            self._wait_message()
            return
        dirty = bool(self._changes() or self.additions or self.removals or self.order)
        if dirty and self._ask("Discard unsaved changes to this contact?", "Unsaved Changes",
                               wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) != wx.YES:
            return
        self.drafts, self.additions, self.removals, self.order = {}, [], set(), {}
        self._leave_edit("Changes discarded." if dirty else "Editing closed.")

    def _leave_edit(self, message: str, index: int | None = None) -> None:
        self.editing = False
        self._render_details()
        self._show_mode()
        self._enable()
        row = self.detail_targets.index(index) if index in self.detail_targets else 0
        self._focus_details(row)
        self._set_status(message, announce=False)
        self._announce(message, delay_ms=150)

    def on_cancel_operation(self, _event: Any) -> None:
        if self.future is None:
            return
        future = self.future
        future.cancel()
        self.future = self.callback = self.busy_kind = None
        self._enable()
        self._set_status("iCloud operation cancelled. The server action, if any, is unknown.")

    def _ask(self, message: str, title: str, style: int) -> int:
        return wx.MessageBox(message, title, style, self)

    def _set_status(self, text: str, *, announce: bool = True) -> None:
        self.status.ChangeValue(text)
        if announce:
            self._announce(text)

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

    def _order_entries(self, contact: Any, kind: str, changes: dict,
                       additions: Any = ()) -> tuple[dict, list]:
        """One kind's entries as {ref: (label, text)} plus their saved order.

        Refs match the editor's: an existing entry's first field index (an
        address's block * 10) and ("new", n) for ``additions[n]``.
        """
        entries: dict[Any, tuple[str, str]] = {}
        refs: list[Any] = []
        removed = (lambda _index: False) if contact is not self.contact else self._entry_removed
        if kind == "Address":
            blocks: dict[int, list[Any]] = {}
            for field in contact.fields:
                if _kind(field) in ADDRESS_KINDS and not removed(field.index):
                    blocks.setdefault(field.index // 10, []).append(field)
            for block in sorted(blocks):
                pairs = [changes.get(part.index, (part.value, part.label))
                         for part in sorted(blocks[block], key=lambda item: item.index)]
                entries[block * 10] = (pairs[0][1],
                                       ", ".join(value for value, _ in pairs if value.strip()))
                refs.append(block * 10)
        else:
            for field in contact.fields:
                if _kind(field) == kind.casefold() and not removed(field.index):
                    entries[field.index] = changes.get(field.index, (field.value, field.label))[::-1]
                    refs.append(field.index)
        for n, entry in enumerate(additions):
            if entry.kind == kind:
                value = (", ".join(part for part in entry.value if part)
                         if isinstance(entry.value, tuple) else entry.value)
                entries[("new", n)] = (entry.label, value)
                refs.append(("new", n))
        return entries, refs

    def _entry_texts(self, contact: Any, kind: str) -> list[str]:
        """Values of ``contact``'s entries of ``kind``, in saved order."""
        entries, refs = self._order_entries(contact, kind, {})
        return [entries[ref][1] for ref in refs]

    def _order_lines(self, changes: dict, additions: Any) -> list[str]:
        """Save-confirmation lines for each reordered kind and, for PREF_KINDS, its default."""
        lines = []
        for kind, wanted in self.order.items():
            noun = ORDER_NOUNS.get(kind, kind.casefold())
            entries, before = self._order_entries(self.contact, kind, changes, additions)
            items = []
            for number, ref in enumerate(wanted, start=1):
                label, text = entries.get(ref, ("", ""))
                notes = []
                if ref not in before or isinstance(ref, tuple):
                    notes.append("new")
                elif before.index(ref) + 1 != number:
                    notes.append(f"was {before.index(ref) + 1}")
                shown = _one_line(text) or "(empty)"
                item = f"{number}. {_title(label)}: {shown}" if label else f"{number}. {shown}"
                items.append(f"{item} ({', '.join(notes)})" if notes else item)
            lines.append(f"New {noun} order: {'; '.join(items)}.")
            marked = [field.index if kind != "Address" else field.index // 10 * 10
                      for field in self.contact.fields
                      if getattr(field, "preferred", False) and _kind(field) in (
                          ADDRESS_KINDS if kind == "Address" else {kind.casefold()})]
            marked = [ref for ref in dict.fromkeys(marked) if ref in before]
            old_default = marked[0] if len(marked) == 1 else (before[0] if before else None)
            if kind in PREF_KINDS and wanted and before and wanted[0] != old_default:
                old = _one_line(entries.get(old_default, ("", ""))[1]) or "(empty)"
                new = _one_line(entries.get(wanted[0], ("", ""))[1]) or "(empty)"
                lines.append(f"Default {noun} changes from {old} to {new}.")
        return lines

    def _photo_dirty(self) -> bool:
        return self.photo_update is not None or self.photo_removal

    def _update_photo_notice(self) -> None:
        notice = getattr(self, "photo_notice", None)
        if notice is None:
            return
        if self.photo_update is not None:
            _data, image_type, filename, width, height = self.photo_update
            text = (f"Photo replacement staged: {filename} ({image_type}, "
                    f"{width} by {height} pixels).")
        elif self.photo_removal:
            text = "Photo removal staged. Save and confirm to send it."
        elif not self.photo_supported:
            text = self.photo_problem or "Photo editing is unavailable for this contact."
        elif self.photo_present:
            text = "A photo is stored. Its image is not previewed in this editor."
        else:
            text = "No photo is currently stored."
        notice.SetLabel(text)
        notice.Wrap(self.FromDIP(700))
        if self.contact is not None and not self.picker and not self.editing:
            self._render_details()  # the Photo row shows staged changes

    def _check_photo_support(self) -> None:
        self.photo_supported = False
        self.photo_present = False
        self.photo_problem = ""
        if self.contact is None or self.picker:
            self.photo_problem = "Load a contact to inspect its photo."
        else:
            checker = getattr(self.backend, "photo_status", None)
            raw = getattr(self.contact, "_raw", None)
            if checker is None or raw is None:
                self.photo_problem = "Photo editing is unavailable for this contact."
            else:
                try:
                    self.photo_present = bool(checker(raw))
                    self.photo_supported = True
                except self.backend.ContactsError as exc:
                    # photo_status only objects to a photo that exists.
                    self.photo_present = True
                    self.photo_problem = str(exc)
        self._update_photo_notice()

    def _entry_removed(self, index):
        return any(index // 10 == removed // 10 for removed in self.removals)

    def _discard_ok(self) -> bool:
        if not (self._changes() or self.additions or self.removals or self.order
                or self._photo_dirty()):
            return True
        name = self.contact.name if self.contact is not None else "this contact"
        return self._ask(f"Discard unsaved changes to \u201c{name}\u201d?", "Unsaved Changes",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) == wx.YES

    def _enable(self) -> None:
        idle = self.future is None
        browse = not self._writing()
        loaded = self.contact is not None
        # Reading controls stay usable while iCloud reads run (fix.md 1.3).
        states: list[tuple[wx.Window, bool]] = [
            (self.cancel_button, not idle),
            (self.book_choice, browse and bool(self.books)),
            (self.find_books_button, browse),
            (self.refresh_button, browse and self.book is not None),
            (self.search_contacts, self.contacts_loaded or bool(self.all_summaries)),
            (self.clear_search_button, bool(self.search_contacts.GetValue())),
            (self.contact_list, True),
            (self.load_button, browse and self._selected_summary() is not None),
            (self.reload_button, browse and loaded),
            (self.new_contact_button, browse and self.book is not None and not self.picker
             and not self.create_needs_reconcile),
        ]
        if not self.picker:
            dirty = bool(self._changes() or self.additions or self.removals or self.order
                         or self._photo_dirty())
            states += [
                (self.edit_button, loaded and not self.needs_reload),
                # Save stays enabled while busy (on_save says to wait) so focus on
                # it is never dropped when a save starts.
                (self.save_button, loaded and not self.needs_reload and dirty),
                (self.add_field_button, loaded and not self.needs_reload),
                (self.delete_contact_button, idle and loaded and not self.needs_reload),
                (self.export_contact_button, idle and loaded),
                # Photo actions stay available while a contact is open; one that
                # cannot run says why instead of being dimmed without a reason.
                (self.choose_photo_button, loaded),
                (self.remove_photo_button, loaded),
                (self.save_photo_button, loaded),
                (self.revert_photo_button, loaded and self._photo_dirty()),
            ]
        if self.picker:
            states += [
                (self.email_list, bool(self.email_choices)),
                (self.add_button, bool(self.email_list.GetCheckedItems())),
                (self.picked_list, bool(self.picked)),
                (self.remove_button, self.picked_list.GetSelection() != wx.NOT_FOUND),
                (self.ok_button, idle and bool(self.picked)),
            ]
        leaving = [control for control, enabled in states
                   if not enabled and control.IsEnabled()]
        cancel_visibility_changed = self.cancel_button.IsShown() != (not idle)
        if idle and cancel_visibility_changed:
            leaving.append(self.cancel_button)
        self._park_focus(*leaving)
        if not self.picker:
            # Lock the card during a save so what is shown matches what was sent.
            self.editor.set_editable(not self._writing(), fallback=self.contact_list)
        for control, enabled in states:
            control.Enable(enabled)
        if cancel_visibility_changed:
            self.cancel_button.Show(not idle)
            self.panel.Layout()

    # ------------------------------------------------------------ async work
    def _start(self, kind: str, work: Callable[[], Any], callback: Callable[[Any], None],
               message: str) -> None:
        if self.closing:
            return
        if self.future is not None:
            if self.busy_kind in READ_KINDS and kind in READ_KINDS:
                # A newer read supersedes an older one; its late result is ignored.
                self.future.cancel()
            else:
                self._wait_message()
                return
        if self.books_refresh is not None and self.books_refresh.cancel():
            # Do not make the person wait behind a queued background check.
            self.books_refresh = None
            self._books_refresh_pending = True
        future = self.executor.submit(work)
        self.future, self.callback, self.busy_kind = future, callback, kind
        self._set_status(message + " Please wait.", announce=kind not in READ_KINDS)
        if kind == "list" and not self.summaries:
            self.contact_list.set_placeholder("Loading contacts…")
        self._enable()
        if kind in ("load", "photo"):
            # Only mention slow loads; fast ones speak for themselves.
            wx.CallLater(300, self._announce_if_still_loading, future, message)
        future.add_done_callback(lambda done: self._call_after(_deliver_safely, self, done))

    def _deliver(self, future: Future) -> None:
        if future is not self.future:
            return
        kind, callback = self.busy_kind, self.callback
        self.future = self.callback = self.busy_kind = None
        self.contact_list.set_placeholder(self._placeholder_text())
        failed = True
        try:
            result = future.result()
        except CancelledError:
            failed = False
            self._set_status("iCloud operation cancelled.")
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
        if failed and kind == "save" and self.editing and self.editor is not None:
            # Keep the person in the card (Save may have just been disabled).
            focus = wx.Window.FindFocus()
            if focus is None or not _focusable(focus) or not _is_within(focus, self.editor):
                _safe_set_focus(self.editor.first_control())
        if failed:
            wx.Bell()
        if self._books_refresh_pending and self.future is None:
            self._refresh_books()

    # --------------------------------------------------------------- list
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
        if kind == "create":
            self.create_needs_reconcile = True
            detail = message or "Could not reach iCloud."
            self._set_status(
                f"{detail} The new contact may or may not have been created. Refresh contacts "
                "and check Apple Contacts before trying again.")
            return
        if kind == "delete":
            self.needs_reload = True
            detail = message or "Could not reach iCloud."
            self._set_status(
                f"{detail} The contact may or may not have been deleted. Refresh contacts and "
                "reload or check Apple Contacts before trying again.")
            return
        detail = message or "Could not reach iCloud. Check your connection and try again."
        if kind == "photo":
            self._set_status(f"Could not download the photo. {detail}")
            return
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
            self._open_request = (self.contact.url, False)
            self._load_url(self.contact.url, "Reloading the iCloud version.")
        else:
            self._set_status("Conflict: nothing was saved. Reload the contact before saving; "
                             "your edits are shown for reference only.")

    # ----------------------------------------------------------- address book
    def on_find_books(self, _event: Any) -> None:
        """Find address books again, bypassing this session's cache."""
        if self._writing() or not self._discard_ok():
            return
        self._find_books(fresh=True)

    def _open_books(self) -> None:
        """Show this session's address books at once; otherwise discover them.

        A cached list is re-checked in the background once the first operation
        (normally listing contacts) finishes (fix.md P4).
        """
        cached = _cached_books(self.account_key)
        if not cached:
            # Books remembered from an earlier session skip the discovery round trips.
            cached = _stored_books(_books_path(self.preferences_path), self.account_key,
                                   self.backend)
            if cached:
                _remember_books(self.account_key, cached)
        if not cached:
            self._find_books(fresh=False)
            return
        self._books_refresh_pending = True
        self._books_found(cached)
        if self.future is None:  # nothing is being listed (several books): check now
            self._refresh_books()

    def _find_books(self, *, fresh: bool) -> None:
        self._books_refresh_pending = False
        if self.books_refresh is not None:
            self.books_refresh.cancel()
            self.books_refresh = None  # a running check's late result is ignored
        backend, client = self.backend, self.client
        work = ((lambda: backend.discover_books(client, fresh=True)) if fresh
                else (lambda: backend.discover_books(client)))
        self._start("books", work, self._books_discovered, "Finding iCloud address books.")

    def _books_discovered(self, books: list[Any]) -> None:
        _remember_books(self.account_key, list(books))
        _store_books(_books_path(self.preferences_path), self.account_key, list(books))
        self._books_found(books)

    def _refresh_books(self) -> None:
        """Re-read the address-book list without disabling or announcing anything."""
        self._books_refresh_pending = False
        if self.closing or self.books_refresh is not None:
            return
        backend, client = self.backend, self.client
        future = self.executor.submit(lambda: backend.discover_books(client))
        self.books_refresh = future
        future.add_done_callback(
            lambda done: self._call_after(_deliver_books_refresh_safely, self, done))

    def _books_refreshed(self, future: Future) -> None:
        if future is not self.books_refresh:
            return
        self.books_refresh = None
        try:
            books = list(future.result())
        except Exception:  # noqa: BLE001 - background check only; keep the shown list
            return
        _remember_books(self.account_key, books)
        if (_book_signature(books) != _book_signature(
                _stored_books(_books_path(self.preferences_path), self.account_key,
                              self.backend))):
            _store_books(_books_path(self.preferences_path), self.account_key, books)
        if _book_signature(books) == _book_signature(self.books):
            return
        old = self.book
        index = next((i for i, book in enumerate(books)
                      if old is not None and str(book.url) == str(old.url)), wx.NOT_FOUND)
        self.books = books
        self.book_choice.Set([str(book.name) for book in books])
        self.book_choice.SetSelection(index)
        self.book_commit.sync()
        if old is None or index != wx.NOT_FOUND:
            if index != wx.NOT_FOUND:
                self.book = books[index]
            self._set_status(f"The iCloud address book list changed; {len(books)} address "
                             f"book{'s' if len(books) != 1 else ''} available.", announce=False)
        else:
            self.book = None
            dirty = bool(self._changes() or self.additions or self.removals or self.order
                         or self._photo_dirty())
            if self.future is None and not dirty:
                self._set_contacts([])
                self._clear_contact()
            self._set_status(f"The “{old.name}” address book is no longer on iCloud. "
                             + ("Choose another address book." if books
                                else "No iCloud address books were found."))
        self._enable()

    def _set_books(self, books: list[Any]) -> None:
        self.books = list(books)
        self.book = None
        self.book_choice.Set([str(book.name) for book in self.books])
        if getattr(self, "book_commit", None) is not None:
            self.book_commit.sync()
        self._set_contacts([])
        self._clear_contact()

    def _books_found(self, books: list[Any]) -> None:
        self._set_books(books)
        if not self.books:
            self._set_status("No iCloud address books were found.")
        elif len(self.books) == 1:
            self.book_choice.SetSelection(0)
            self.book_commit.sync()
            self._choose_book(0)
        else:
            self._set_status(f"Found {len(self.books)} address books. Choose one.")

    def on_book(self, _event: Any) -> None:
        index = self.book_choice.GetSelection()
        if index == wx.NOT_FOUND or self._writing():
            self.book_commit.revert()
            return
        if self.book is not None and self.books[index] is self.book:
            return
        if not self._discard_ok():
            previous = self.books.index(self.book) if self.book in self.books else wx.NOT_FOUND
            self.book_choice.SetSelection(previous)
            self.book_commit.sync()
            return
        self._choose_book(index)

    def _choose_book(self, index: int) -> None:
        self.book = self.books[index]
        self._set_contacts([])
        self._clear_contact()
        self._list_contacts()

    def on_refresh(self, _event: Any) -> None:
        if not self._writing() and self.book is not None:
            self._list_contacts()

    def _list_contacts(self) -> None:
        backend, client, book = self.backend, self.client, self.book
        self._start("list", lambda: backend.list_contacts(client, book), self._contacts_listed,
                    f"Loading contacts from the \u201c{book.name}\u201d address book.")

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
        self.contact_list.set_placeholder(self._placeholder_text())
        self.contact_list.show(self.summaries)
        if selected_url is not None:
            for row, summary in enumerate(self.summaries):
                if summary.url == selected_url:
                    self.contact_list.select_row(row)
                    break
        if query:
            self._set_status(
                f"Showing {len(self.summaries)} of {len(self.all_summaries)} contacts.",
                announce=False,
            )

    def _placeholder_text(self) -> str:
        """Text for the single row shown when the contact list is empty."""
        if self.summaries:
            return ""
        if self.book is None:
            return "Choose an address book first."
        if self.future is not None and self.busy_kind == "list":
            return "Loading contacts\u2026"
        if self.all_summaries and self.search_contacts.GetValue().strip():
            return "No contacts match the search."
        if self.contacts_loaded:
            return "No contacts in this address book."
        return ""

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

    def on_contact_selected(self, _event):
        # Selection only browses: nothing is loaded and focus never moves.
        self._enable()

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
        self.contact_list.show(self.summaries)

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
                    self.contact_list.select_row(index)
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
            browse = not self._writing()
            idle = self.future is None
            add(menu, "Open selected contact\tEnter", self.on_load,
                selected is not None and browse)
            if not self.picker:
                add(menu, "Edit selected contact\tF2", lambda _e: self.on_load(None, edit=True),
                    selected is not None and browse)
                add(menu, "New contact...", self.on_new_contact,
                    self.book is not None and idle)
                menu.AppendSeparator()
                add(menu, "Export open contact (.vcf)...", self.on_export_contact,
                    self.contact is not None and idle)
                add(menu, "Reload open contact", self.on_reload,
                    self.contact is not None and browse)
                menu.AppendSubMenu(self._photo_menu(), "Photo")
                add(menu, "Delete open contact...", self.on_delete_contact,
                    self.contact is not None and idle and not self.needs_reload)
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
            add(menu, "Refresh contacts", self.on_refresh, self.book is not None and browse)
            add(menu, "Find address books again", self.on_find_books, browse)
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
        self._set_status(f"Showing {len(self.summaries)} of {len(self.all_summaries)} contacts.",
                         announce=False)
        self._enable()

    def on_clear_search(self, _event: Any) -> None:
        self.search_contacts.ChangeValue("")
        self._filter_contacts()
        self.search_contacts.SetFocus()
        self._set_status("Search cleared. Showing every contact.")

    def on_search_key(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key == wx.WXK_ESCAPE and self.search_contacts.GetValue():
            self.on_clear_search(None)
            return
        if (key not in (wx.WXK_DOWN, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                or event.GetModifiers() != wx.MOD_NONE):
            event.Skip()
            return
        self._search_to_results()

    def on_search_char_hook(self, event: wx.KeyEvent) -> None:
        if (event.GetKeyCode() == wx.WXK_ESCAPE and not event.HasAnyModifiers()
                and self.search_contacts.GetValue()):
            self.on_clear_search(None)
            return
        event.Skip()

    def _on_view_char_hook(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if self.editing and not self.picker:
            if key == wx.WXK_ESCAPE and not event.HasAnyModifiers():
                self.cancel_edit()  # never Skip: Escape must not close the dialog
                return
            if key == ord("S") and event.GetModifiers() == wx.MOD_CONTROL:
                self.on_save(None)
                return
        event.Skip()

    def _search_to_results(self) -> None:
        if self.summaries:
            index = self.contact_list.GetFirstSelected()
            self.contact_list.select_row(0 if index == wx.NOT_FOUND else index)
            self.contact_list.SetFocus()
            self._enable()

    def _contacts_listed(self, summaries: list[Any]) -> None:
        self.create_needs_reconcile = False
        self._set_contacts(summaries, loaded=True)
        hint = " Press Enter on a contact to open it" + (
            " and choose its addresses." if self.picker else ".")
        count = (f"Showing {len(self.summaries)} of {len(self.all_summaries)} contacts"
                 if self.search_contacts.GetValue().strip()
                 else f"{len(self.summaries)} contacts")
        self._set_status(f"{count} in “{self.book.name}”." +
                         (hint if self.summaries else ""))

    # ---------------------------------------------------------------- contact
    def on_new_contact(self, _event: Any) -> None:
        if self.future is not None or self.book is None or self.picker:
            return
        with NewContactDialog(self) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            given_name, family_name, email, phone = dialog.values()
        problem = _new_contact_problem(given_name, family_name, email, phone)
        if problem:
            self._set_status(f"Contact not created: {problem}")
            return
        display_name = " ".join(
            part.strip() for part in (given_name, family_name) if part.strip())
        details = [f"Name: {display_name}"]
        if email.strip():
            details.append(f"Email: {email.strip()}")
        if phone.strip():
            details.append(f"Phone: {phone.strip()}")
        message = (
            f"Create this contact in \u201c{self.book.name}\u201d?\n\n"
            + "\n".join(details)
            + "\n\nThis adds a new contact to iCloud. No existing contact will be replaced."
        )
        if self._ask(message, "Confirm New iCloud Contact",
                     wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) != wx.YES:
            self._set_status("Contact creation cancelled. Nothing was sent to iCloud.")
            return
        backend, client, book = self.backend, self.client, self.book
        self._start(
            "create",
            lambda: backend.create_contact(client, book, given_name, family_name,
                                           email.strip(), phone.strip()),
            lambda _url: self._created(display_name),
            f"Creating \u201c{display_name}\u201d in \u201c{book.name}\u201d.",
        )

    def _created(self, display_name: str) -> None:
        self._set_status(f"Created \u201c{display_name}\u201d in iCloud.")
        self._list_contacts()

    def on_export_contact(self, _event: Any) -> None:
        if self.future is not None or self.contact is None:
            return
        name = _one_line(self.contact.name or "contact", 120)
        safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name).strip(" .")
        if not safe_name:
            safe_name = "contact"
        with wx.FileDialog(
                self, "Export iCloud contact",
                wildcard="vCard files (*.vcf)|*.vcf",
                defaultFile=f"{safe_name}.vcf",
                style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            destination = Path(dialog.GetPath())
        raw = getattr(self.contact, "_raw", None)
        if not isinstance(raw, bytes):
            self._set_status("The contact could not be exported in vCard format.")
            return
        try:
            with destination.open("xb") as stream:
                lines = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")
                stream.write(b"\r\n".join(lines).rstrip(b"\r\n") + b"\r\n")
        except FileExistsError:
            self._set_status("The export was not saved because the file already exists.")
            return
        except OSError:
            self._set_status("The contact could not be exported. Check the destination.")
            return
        self._set_status(f"Exported “{name}” as a vCard file.")

    def on_delete_contact(self, _event: Any) -> None:
        if self.future is not None or self.contact is None or self.needs_reload:
            return
        contact = self.contact
        message = (
            f"Permanently delete \u201c{contact.name}\u201d and all of its fields, including "
            "photos and fields that this editor cannot show?\n\n"
            "This cannot be undone here. The delete is protected by the version loaded from "
            "iCloud; if that version changed, nothing will be deleted."
        )
        if self._changes() or self.additions or self.removals or self.order:
            message += "\n\nUnsaved edits and staged changes will be discarded if deletion succeeds."
        if self._ask(message, "Confirm Permanent Contact Deletion",
                     wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) != wx.YES:
            self._set_status("Deletion cancelled. The contact was not changed.")
            return
        backend, client = self.backend, self.client
        self._start(
            "delete", lambda: backend.delete_contact(client, contact),
            lambda _result: self._deleted(contact),
            f"Deleting \u201c{contact.name}\u201d from iCloud.",
        )

    def _deleted(self, contact: Any) -> None:
        self._clear_contact()
        self.all_summaries = [summary for summary in self.all_summaries
                              if summary.url != contact.url]
        self._filter_contacts()
        self._set_status(f"Deleted \u201c{contact.name}\u201d from iCloud.")
        self._list_contacts()

    def _photo_menu(self) -> wx.Menu:
        """Photo commands; each one that cannot run explains why when chosen."""
        menu = wx.Menu()
        for label, handler, enabled in (
            ("Choose photo...", self.on_choose_photo, self.choose_photo_button.IsEnabled()),
            ("Remove photo", self.on_remove_photo, self.remove_photo_button.IsEnabled()),
            ("Save photo to file...", self.on_save_photo, self.save_photo_button.IsEnabled()),
            ("Revert photo change", self.on_revert_photo, self.revert_photo_button.IsEnabled()),
        ):
            item = menu.Append(wx.ID_ANY, label)
            item.Enable(enabled)
            menu.Bind(wx.EVT_MENU, handler, item)
        return menu

    def _photo_blocked(self, *, change: bool) -> bool:
        """Explain and return True when a photo action cannot run now."""
        if self.contact is None:
            self._explain("Open a contact first.")
        elif self.future is not None:
            self._explain("Wait for the current iCloud operation to finish.")
        elif change and self.needs_reload:
            self._explain("Reload the contact before changing its photo.")
        elif change and not self.photo_supported:
            self._explain(self.photo_problem or "This contact's photo cannot be changed here; "
                          "use Apple Contacts.")
        else:
            return False
        return True

    def on_choose_photo(self, _event: Any) -> None:
        if self._photo_blocked(change=True):
            return
        with wx.FileDialog(
                self, "Choose a contact photo",
                wildcard=("Common image files (*.jpg;*.jpeg;*.png;*.heic;*.heif;"
                          "*.webp;*.bmp;*.gif;*.tif;*.tiff)"
                          "|*.jpg;*.jpeg;*.png;*.heic;*.heif;*.webp;*.bmp;"
                          "*.gif;*.tif;*.tiff"),
                style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = Path(dialog.GetPath())
        try:
            with path.open("rb") as stream:
                data = stream.read(self.backend.MAX_PHOTO_BYTES + 1)
            if len(data) > self.backend.MAX_PHOTO_BYTES:
                raise self.backend.ContactsError(
                    "Choose a non-empty image no larger than 5 MiB.")
            prepare = getattr(self.backend, "prepare_photo_image", None)
            if callable(prepare):
                data, image_type, width, height = prepare(data, path.name)
            else:
                image_type, width, height = self.backend.validate_photo_image(data)
            with path.open("rb") as stream:
                if stream.read(self.backend.MAX_PHOTO_BYTES + 1) != data:
                    raise self.backend.ContactsError(
                        "The selected image changed while it was being checked. Choose it again.")
        except self.backend.ContactsError as exc:
            self._set_status(f"Photo not staged: {exc}")
            return
        except (OSError, RuntimeError, TypeError):
            self._set_status("Photo not staged: the selected image could not be read safely.")
            return
        self.photo_update = (data, image_type, path.name, width, height)
        self.photo_removal = False
        self._update_photo_notice()
        self._enable()
        self._set_status(
            f"Photo replacement staged: {path.name}. Save and review the confirmation before upload.")

    def on_remove_photo(self, _event: Any) -> None:
        if self._photo_blocked(change=True):
            return
        if not self.photo_present:
            self._explain("This contact has no photo to remove.")
            return
        self.photo_update = None
        self.photo_removal = True
        self._update_photo_notice()
        self._enable()
        self._set_status("Photo removal staged. Save and confirm to remove it from iCloud.")

    def on_revert_photo(self, _event: Any) -> None:
        if self.future is not None:
            self._explain("Wait for the current iCloud operation to finish.")
            return
        if not self._photo_dirty():
            self._explain("No photo change is staged.")
            return
        self.photo_update = None
        self.photo_removal = False
        self._update_photo_notice()
        self._enable()
        self._set_status("Staged photo change reverted. The iCloud photo is unchanged.")

    def on_save_photo(self, _event: Any) -> None:
        """Download the iCloud photo, then ask where to save it."""
        if self._photo_blocked(change=False):
            return
        if not self.photo_present:
            self._explain("This contact has no photo to save.")
            return
        backend, client, contact = self.backend, self.client, self.contact
        self._photo_focus = wx.Window.FindFocus()
        self._start("photo", lambda: (contact.url, *backend.fetch_photo(client, contact)),
                    self._photo_fetched, "Downloading the photo.")

    def _photo_fetched(self, result: tuple[str, bytes, str]) -> None:
        url, data, extension = result
        focus, self._photo_focus = getattr(self, "_photo_focus", None), None
        if self.contact is None or self.contact.url != url:
            self._set_status("Photo download finished, but another contact is open; "
                             "nothing was saved.")
            return
        top = wx.GetTopLevelParent(self)
        if top is not None and not top.IsActive():
            # Never pop a dialog over another app; the person can ask again.
            self._set_status("Photo downloaded. Choose Save photo to file again to save it.")
            return
        name = _one_line(self.contact.name or "contact", 120)
        safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name).strip(" .") or "contact"
        kinds = {"jpg": "JPEG image", "png": "PNG image", "gif": "GIF image",
                 "heic": "HEIC image"}
        pictures = Path.home() / "Pictures"
        with wx.FileDialog(
                self, "Save contact photo",
                defaultDir=str(pictures) if pictures.is_dir() else "",
                defaultFile=f"{safe_name}.{extension}",
                wildcard=f"{kinds.get(extension, 'Image')} (*.{extension})|*.{extension}",
                style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            code = dialog.ShowModal()
            destination = Path(dialog.GetPath())
        _safe_set_focus(focus if focus is not None and _focusable(focus) else self.details)
        if code != wx.ID_OK:
            self._explain("Photo not saved.")
            return
        suffixes = {".jpg", ".jpeg"} if extension == "jpg" else {f".{extension}"}
        if destination.suffix.casefold() not in suffixes:
            destination = destination.with_name(destination.name + f".{extension}")
            # The dialog's overwrite prompt saw the name without this extension.
            if destination.exists() and self._ask(
                    f"{destination.name} already exists. Replace it?", "Save Contact Photo",
                    wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) != wx.YES:
                self._explain("Photo not saved.")
                return
        try:
            temporary = destination.with_name(destination.name + ".partial")
            temporary.write_bytes(data)
            os.replace(temporary, destination)
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            self._explain("The photo could not be saved. Check the folder and try again.")
            return
        staged = (" This is the photo currently on iCloud, not the staged replacement."
                  if self.photo_update is not None else "")
        self._set_status(f"Photo saved to {destination}.{staged}", announce=False)
        self._announce(f"Photo saved as {destination.name} in {destination.parent.name}.{staged}",
                       delay_ms=150)

    # ---------------------------------------------------------------- contact
    def on_load(self, _event: Any, *, edit: bool = False) -> None:
        if self._writing():
            self._wait_message()
            return
        summary = self._selected_summary()
        if summary is None:
            self._set_status("Select a contact first.")
            return
        if self.contact is not None and getattr(self.contact, "url", None) == summary.url:
            self._after_open(summary.url, edit=edit)
            return
        if not self._discard_ok():
            return
        self._open_request = (summary.url, edit)
        self._load_url(summary.url, f"Opening “{summary.name}”.")

    def on_reload(self, _event: Any) -> None:
        if not self._writing() and self.contact is not None and self._discard_ok():
            self._open_request = (self.contact.url, False)
            self._load_url(self.contact.url, f"Reloading “{self.contact.name}”.")

    def _load_url(self, url: str, message: str) -> None:
        backend, client = self.backend, self.client
        self._start("load", lambda: backend.load_contact(client, url), self._loaded, message)

    def _clear_contact(self) -> None:
        self.contact = None
        self.drafts = {}
        self.additions = []
        self.removals = set()
        self.order = {}
        self.photo_update = None
        self.photo_removal = False
        self.photo_supported = False
        self.photo_present = False
        self.photo_problem = "No contact loaded."
        self._update_photo_notice()
        self.needs_reload = False
        self.editing = False
        if not self.picker:
            self._render_details()
            self._show_mode()
        self.loaded_text.SetLabel("No contact loaded.")
        self.contact_identity.SetLabel("")
        self.email_choices = []
        if self.picker:
            self.email_list.Clear()

    def _loaded(self, contact: Any) -> None:
        self._clear_contact()
        self.contact = contact
        if not self.picker:
            self._check_photo_support()
            self._render_details()
            self._show_mode()  # _clear_contact hid "Edit contact" while nothing was open
        editable = sum(1 for field in contact.fields if is_editable(field))
        self.loaded_text.SetLabelText(f"Open contact: {contact.name}")
        self.contact_identity.SetLabelText(contact.name or "Unnamed contact")
        extra = ""
        if self.picker:
            emails = [field for field in contact.fields
                      if _kind(field) == EMAIL_KIND and field.value.strip()]
            self.email_choices = [(str(contact.name or field.value).strip(), field.value.strip())
                                  for field in emails]
            self.email_list.Set([_describe(field.value.strip(), field.label) for field in emails])
            extra = f" {len(emails)} email addresses can be chosen."
            self._set_status(f"Loaded “{contact.name}”.{extra}", announce=False)
        else:
            self._set_status(f"Loaded “{contact.name}”: {editable} editable fields.",
                             announce=False)
        request = getattr(self, "_open_request", None)
        self._open_request = None
        if request is not None and request[0] == contact.url:
            wx.CallAfter(self._after_open, contact.url, edit=request[1])

    # ------------------------------------------------------------ review mode
    def on_add_entry(self, _event):
        if self._writing() or self.contact is None or self.needs_reload:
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
        if entry.kind == "Organization unit":
            organizations = [field for field in self.contact.fields if _kind(field) == "organization"]
            if (len(organizations) != 1 or self._entry_removed(organizations[0].index)
                    or sum(1 for field in self.contact.fields
                           if field.index // 10 == organizations[0].index // 10)
                    + sum(1 for item in self.additions if item.kind == "Organization unit") >= 10):
                self._set_status("An existing editable organization with room for another unit is required.")
                return
        elif entry.kind not in LABELED_ENTRIES and (
                any(_kind(field) in kinds for field in self.contact.fields)
                or any(item.kind == entry.kind for item in self.additions)):
            self._set_status("That field already exists; edit it instead.")
            return
        self.additions.append(entry)
        target = None
        if self.editing:
            self.editor.load(self.contact, self.drafts, self.additions, self.removals,
                             self.order)
            # Re-collect so a staged order also names the new entry.
            self._editor_changed()
            self.panel.Layout()
            self.panel.FitInside()
            target = self.editor.last_new_control(entry.kind)
        else:
            self._render_details()
        self._enable()
        message = "Entry staged. Save and confirm to send it to iCloud."
        if target is not None and _safe_set_focus(target):
            self.panel.ScrollChildIntoView(target)
            self._set_status(message, announce=False)
            self._announce(message, delay_ms=150)
        else:
            self._set_status(message)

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
            elif kind == EMAIL_KIND:
                problem = _email_problem(value)
            elif kind == "phone":
                problem = _phone_problem(value)
            elif kind == "url":
                problem = _url_problem(value)
            elif kind in ("birthday", "date"):
                problem = _birthday_problem(value)
            elif kind == "social profile":
                problem = _social_problem(value) or (
                    "Choose or type a service, without semicolons, colons, commas or quotes."
                    if not label.strip() or any(c in label for c in ';:,"\\') else None)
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
                if self.editing and self.editor is not None:
                    self.editor.show_problem(field.index, problem)
                return problem
        return None

    def on_save(self, _event: Any) -> None:
        if self.future is not None:
            self._wait_message()
            return
        if self.contact is None:
            return
        changes = self._changes()
        if not (changes or self.additions or self.removals or self.order
                or self._photo_dirty()):
            self._set_status("No changes to save.")
            return
        if self.needs_reload:
            self._set_status("Reload the contact before saving.")
            return
        normalized_changes = {}
        for field in self.contact.fields:
            if field.index not in changes:
                continue
            value, label = changes[field.index]
            normalized_changes[field.index] = (
                _format_field_value(_kind(field), value),
                label,
            )
        normalized_additions = tuple(
            self.backend.ContactEntry(
                entry.kind,
                _format_field_value(entry.kind, entry.value),
                entry.label,
            )
            for entry in self.additions
        )
        changes = normalized_changes
        additions = normalized_additions
        problem = self._validate(normalized_changes)
        if not problem:
            for position, entry in enumerate(normalized_additions):
                problem = _entry_problem(entry.kind, entry.value, entry.label)
                if problem:
                    if self.editing and self.editor is not None:
                        self.editor.show_addition_problem(position, problem)
                    break
        if problem:
            # The problem field has focus now; speak after its focus announcement.
            self._set_status(f"Not saved: {problem}", announce=False)
            self._announce(f"Not saved: {problem}", delay_ms=150)
            wx.Bell()
            return
        lines = [f"Save these changes to \u201c{self.contact.name}\u201d on iCloud?", ""]
        for field in self.contact.fields:
            if field.index in changes:
                ordinal = getattr(field, "ordinal", 1)
                name = f"{field.kind} ({ordinal})" if ordinal > 1 else field.kind
                lines.append(f"{name}: {_describe(field.value, field.label)} \u2192 "
                             f"{_describe(*changes[field.index])}")
        for entry in additions:
            value = (", ".join(part for part in entry.value if part)
                     if isinstance(entry.value, tuple) else entry.value)
            lines.append(f"Add {entry.kind}: {_describe(value, entry.label)}")
        for index in sorted(self.removals):
            lines.append("Remove entire entry:")
            for field in self.contact.fields:
                if field.index // 10 == index // 10:
                    lines.append(f"  {field.kind}: {_describe(field.value, field.label)}")
        lines += self._order_lines(changes, additions)
        if self.photo_update is not None:
            data, image_type, filename, width, height = self.photo_update
            lines.append(
                f"Replace photo with {_one_line(filename)} ({image_type}, "
                f"{width} by {height} pixels, {len(data):,} bytes)")
        elif self.photo_removal:
            lines.append("Remove the existing contact photo")
        lines += ["", "Long values are shortened in this preview.",
                  ("Other unsupported fields are preserved. If the contact changed on "
                      "iCloud since you loaded it, nothing will be saved.")]
        if self._ask("\n".join(lines), "Confirm iCloud Contact Change",
                     wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING) != wx.YES:
            self._set_status("Save cancelled. Nothing was sent to iCloud.")
            return
        backend, client, contact = self.backend, self.client, self.contact
        removals = tuple(sorted(self.removals))
        save_options = {}
        if additions or removals or self.order:
            save_options.update(additions=additions, removals=removals,
                                confirm_entry_changes=True)
        expected_order = {}
        if self.order:
            order = {kind: list(refs) for kind, refs in self.order.items()}
            save_options["order"] = order
            # What the reloaded contact should list, to notice if iCloud kept another order.
            for kind, refs in order.items():
                entries, _before = self._order_entries(contact, kind, changes, additions)
                expected_order[kind] = [entries.get(ref, ("", ""))[1] for ref in refs]
        self._expected_order = expected_order
        if self.photo_update is not None:
            save_options.update(photo=self.photo_update[0], confirm_photo_change=True)
        elif self.photo_removal:
            save_options.update(remove_photo=True, confirm_photo_change=True)

        def work():
            backend.save_contact(client, contact, dict(changes), **save_options)
            try:
                return backend.load_contact(client, contact.url), None
            except Exception as exc:  # noqa: BLE001 - the save itself already succeeded
                return None, exc

        self._start("save", work, self._saved, f"Saving \u201c{contact.name}\u201d to iCloud.")

    def _saved(self, result: tuple[Any, Exception | None]) -> None:
        contact, _reload_error = result
        if contact is not None:
            was_editing = self.editing
            expected = getattr(self, "_expected_order", None) or {}
            self._expected_order = {}
            self._loaded(contact)
            message = f"Saved “{contact.name}” and reloaded it from iCloud."
            differs = [kind for kind, values in expected.items()
                       if self._entry_texts(contact, kind) != values]
            if differs:
                nouns = _join_and([ORDER_NOUNS.get(kind, kind.casefold()) for kind in differs])
                plurals = _join_and([ORDER_PLURALS.get(kind, kind.casefold() + "s")
                                     for kind in differs])
                message += f" iCloud kept a different {nouns} order; review the {plurals}."
            self._set_status(message, announce=False)
            if was_editing and not self.picker:
                self._focus_details()
            self._announce(message, delay_ms=150)
        else:
            self._clear_contact()
            self._set_status("Saved, but the contact could not be reloaded. Load it again "
                             "before making more changes.")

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
        if getattr(self, "books_refresh", None) is not None:
            self.books_refresh.cancel()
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
        self.file_menu = wx.Menu()
        close_item = self.file_menu.Append(wx.ID_CLOSE, "&Close")
        self.Bind(wx.EVT_MENU, self.on_close, close_item)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_dialog_char)

    def _on_dialog_char(self, event: wx.KeyEvent) -> None:
        if event.AltDown() and event.GetKeyCode() == ord("F"):
            self.PopupMenu(self.file_menu)
            return
        event.Skip()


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
        dirty = bool(self._changes() or self.additions or self.removals or self.order
                     or self._photo_dirty())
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
             self.password: "Enter your app-specific password, not your main Apple Account password.",
             **standard_buttons(
                 self,
                 ok="Sign in to iCloud with this email and password. If sign-in fails, a "
                    "message says why and this window stays open.",
                 cancel="Close without connecting to iCloud.",
             )},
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
        bind_context_help(self, {
            self.cancel: "Stop the backup after the current request. The button then reads "
                         "Cancelling; pressing it again does nothing.",
        }, "Saves your iCloud contacts to a vCard file. This window closes by itself when the "
           "backup is done and says how many contacts were saved.",
            title="Back Up iCloud Contacts Help")
        self.cancel.SetFocus()

    def on_cancel(self, _event):
        if self.cancelled.is_set():
            return
        self.cancelled.set()
        # Keep the focused button enabled; pressing it again does nothing.
        self.cancel.SetLabel("Cancelling...")
        self.status.SetLabel("Cancelling. Waiting for the current request to finish.")
        self.Layout()

    def Destroy(self):
        # Stop the timer before the window goes, so no tick reaches a deleted window.
        self.timer.Stop()
        self.cancelled.set()
        self.executor.shutdown(wait=False)
        return super().Destroy()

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