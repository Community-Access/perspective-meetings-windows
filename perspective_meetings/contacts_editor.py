"""Single, sectioned contact editor (edit mode of the iCloud contacts view).

Design (fix.md Part 5, reviewed for NVDA/JAWS/Narrator):

* One card, fixed section order, no tabs. Each section is a ``wx.StaticBox``
  whose controls are its children, so screen readers announce the group.
* Every value box is preceded by a ``wx.StaticText`` caption with the same
  parent. Windows derives the accessible name from it, so changing the caption
  (for example "Work email 1 of 2" -> "Home email 1 of 2") renames the field.
* The label is a button named "Label: Work, email 1". It opens a menu of
  standard labels plus "Custom label..."; Alt+Down in the value opens it too.
* Remove is a button "Remove email 1" and Ctrl+Shift+Delete in the value.
  Ctrl+Delete and Ctrl+Z keep their normal text-editing meaning.
* New rows are inserted before the section's Add button in tab order.
* Reordering (fix.md Part 13): Alt+Shift+Up/Down move an entry, Alt+Shift+Home
  moves it to the top; the Label menu has the same commands. For emails, phones
  and addresses (``PREF_KINDS``, TYPE=pref on iCloud) the first entry of a
  section with more than one is the default: "Work email 1 of 3, default", and
  Alt+Shift+Home is "Make default". Other kinds have no default.
  A move re-inserts the row's existing controls, so focus never leaves them.

The editor never talks to iCloud. It reports changes through ``on_change`` as
the view's existing staging model: drafts ``{field index: (value, label)}``,
additions (``backend.ContactEntry``), removals (entry field indexes) and order
``{kind: [existing row index or ("new", additions index), ...]}`` for kinds
whose order changed.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import wx

from .context_help import (
    bind_context_help,
    first_child,
    set_context_help,
    standard_buttons,
)

ADDRESS_PARTS = ("PO box", "extended", "street", "city", "region", "postal code", "country")
ADDRESS_CAPTIONS = {"PO box": "PO box", "extended": "extended address", "street": "street",
                    "city": "city", "region": "region", "postal code": "postal code",
                    "country": "country"}
# (section title, entry kind as the backend names it, noun used in captions)
MULTI_SECTIONS = (
    ("Emails", "Email", "email"),
    ("Phones", "Phone", "phone"),
    ("Addresses", "Address", "address"),
    ("Websites", "URL", "website"),
    ("Social profiles", "Social profile", "social profile"),
    ("Dates", "Date", "date"),
    ("Related people", "Related name", "related name"),
    ("Instant messages", "Instant message", "instant message"),
)
SINGLE_SECTIONS = (
    ("Name", ("display name", "name prefix", "given name", "additional names", "family name",
              "name suffix", "nickname", "maiden name", "phonetic given name",
              "phonetic middle name", "phonetic family name")),
    ("Organization", ("organization", "organization unit", "job title", "role")),
    ("Birthday", ("birthday",)),
)
NOTE_KIND = "note"
ADD_KEYS = {"Email": "Add ema&il", "Phone": "Add &phone", "Address": "Add add&ress",
            "URL": "Add &website", "Social profile": "Add social profile", "Date": "Add date", "Related name": "Add related person",
            "Instant message": "Add instant message"}
DEFAULT_LABELS = {"Email": ("Work", "Home", "Other"), "Phone": ("Mobile", "Work", "Home"),
                  "Address": ("Home", "Work", "Other"), "URL": ("Homepage", "Work", "Other"),
                  "Social profile": ("LinkedIn", "X (Twitter)", "Facebook", "Instagram"),
                  "Date": ("Anniversary", "Other"), "Related name": ("Spouse", "Friend", "Other"),
                  "Instant message": ("Skype", "Other")}
# Kinds whose first entry is the default (TYPE=pref). Others only have an order.
PREF_KINDS = frozenset({"Email", "Phone", "Address"})
# A social profile's "label" is its service (LinkedIn, X...), and its value a user name.
SERVICE_KINDS = frozenset({"Social profile"})
# Formats spoken as part of a field's name, since hints are read unreliably.
FORMAT_HINTS = {"birthday": "YYYY-MM-DD, or MM-DD if the year is unknown"}
# Announcement delays: a menu command waits for the menu to close and focus to
# be re-announced; a keystroke only for the caption change.
MENU_DELAY_MS = 350
KEY_DELAY_MS = 150
# F1 help: every value box, label, remove and add button gets its own topic.
SAVE_NOTE = "Nothing is sent to iCloud until you save with Ctrl+S and confirm the review."


def _kind(field: Any) -> str:
    return str(field.kind).strip().casefold()


def _display_label(label: str) -> str:
    label = str(label or "").strip()
    return label[:1].upper() + label[1:] if label else ""


def _caption_escape(text: str) -> str:
    return text.replace("&", "&&")


class _Row:
    """One email, phone, address... entry (existing or newly added)."""

    def __init__(self, kind: str, noun: str, label: str, *, index: int | None,
                 values: dict[str, str], fields: dict[str, Any]):
        self.kind = kind
        self.noun = noun
        self.label = label
        self.original_label = label
        self.index = index          # first field index of an existing entry; None = new
        self.original = dict(values)
        self.fields = fields        # component -> backend field (existing entries)
        # The card marks this entry as the default (TYPE=pref on iCloud).
        self.preferred = any(getattr(field, "preferred", False) for field in fields.values())
        self.controls: dict[str, wx.TextCtrl] = {}
        self.captions: dict[str, wx.StaticText] = {}
        self.label_button: wx.Button | None = None
        self.remove_button: wx.Button | None = None
        self.problem = ""

    def values(self) -> dict[str, str]:
        return {key: control.GetValue() for key, control in self.controls.items()}

    def windows(self) -> list[wx.Window]:
        result: list[wx.Window] = []
        for key in self.controls:
            result += [self.captions[key], self.controls[key]]
        return result + [self.label_button, self.remove_button]


class ContactEditor(wx.Panel):
    def __init__(self, parent: wx.Window, *, backend: Any, label_choices: Callable[..., tuple],
                 on_change: Callable[[], None], announce: Callable[..., None],
                 on_save: Callable[[], None], on_cancel: Callable[[], None]):
        super().__init__(parent)
        self.backend = backend
        self._label_choices = label_choices
        self._on_change = on_change
        self._announce = announce
        self._on_save = on_save
        self._on_cancel = on_cancel
        self.contact: Any = None
        self.single_controls: dict[int, wx.TextCtrl] = {}
        self.single_fields: dict[int, Any] = {}
        self.single_captions: dict[int, wx.StaticText] = {}
        self.single_caption_text: dict[int, str] = {}
        self.single_problems: dict[int, str] = {}
        self._other_additions: list[Any] = []
        self.rows: dict[str, list[_Row]] = {}
        self.removed: list[_Row] = []
        self.boxes: dict[str, wx.StaticBox] = {}
        self.box_sizers: dict[str, wx.StaticBoxSizer] = {}
        self.add_buttons: dict[str, wx.Button] = {}
        self.sizer = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(self.sizer)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        # The rows are rebuilt for every contact, so their F1 topics live here,
        # on the editor; the window's F1 finds them by walking up from focus.
        self._help_topics: dict[wx.Window, str] = {}
        set_context_help(self, self._help_topics, "Edit the open contact.",
                         title="Contact Editor Help")

    # ---------------------------------------------------------------- build
    def load(self, contact: Any, drafts: dict, additions: list, removals: set,
             order: dict | None = None) -> None:
        self.Freeze()
        try:
            self.DestroyChildren()
            self.sizer.Clear()
            self._help_topics.clear()
            self.contact = contact
            self.single_controls, self.single_fields, self.single_captions = {}, {}, {}
            self.single_caption_text, self.single_problems = {}, {}
            multi_kinds = {kind.casefold() for _t, kind, _n in MULTI_SECTIONS}
            # Additions without an editor row (nickname, note...) are kept as staged.
            self._other_additions = [item for item in additions
                                     if str(item.kind).casefold() not in multi_kinds]
            self.rows, self.removed, self.boxes, self.box_sizers = {}, [], {}, {}
            self.add_buttons = {}
            # Kinds whose first entry was explicitly made the default; a staged
            # order also makes the first entry the default when saved.
            self._default_requested = set(order or {})
            editable = [field for field in contact.fields if getattr(field, "index", None) is not None]
            removed_blocks = {index // 10 for index in removals}
            for title, kinds in SINGLE_SECTIONS:
                fields = [field for kind in kinds for field in editable
                          if _kind(field) == kind and field.index // 10 not in removed_blocks]
                if fields:
                    box = self._box(title)
                    grid = wx.FlexGridSizer(cols=2, vgap=6, hgap=8)
                    grid.AddGrowableCol(1, 1)
                    for field in fields:
                        # Repeated name parts ("Family name (2)") need distinct names.
                        ordinal = getattr(field, "ordinal", 1)
                        kind = f"{field.kind} ({ordinal})" if ordinal > 1 else str(field.kind)
                        if _kind(field) in FORMAT_HINTS:
                            kind += f" ({FORMAT_HINTS[_kind(field)]})"
                        caption = wx.StaticText(box, label=_caption_escape(f"{kind}:"))
                        value = drafts.get(field.index, (field.value, field.label))[0]
                        control = wx.TextCtrl(box, value=str(value))
                        control.Bind(wx.EVT_TEXT,
                                     lambda _e, i=field.index: self._single_changed(i))
                        self.single_caption_text[field.index] = kind
                        grid.Add(caption, 0, wx.ALIGN_CENTER_VERTICAL)
                        grid.Add(control, 1, wx.EXPAND)
                        self.single_controls[field.index] = control
                        self.single_fields[field.index] = field
                        self.single_captions[field.index] = caption
                        self._help_topics[control] = (
                            f"Edit the contact's {kind}. {SAVE_NOTE}")
                    self.box_sizers[title].Add(grid, 0, wx.ALL | wx.EXPAND, 6)
            for title, kind, noun in MULTI_SECTIONS:
                box = self._box(title)
                self.rows[kind] = []
                pending = [(row.index, row) for row in
                           self._existing_rows(kind, noun, editable, drafts, removed_blocks)]
                pending += [(("new", n), self._new_row(kind, noun, addition.label,
                                                       addition.value))
                            for n, addition in enumerate(additions)
                            if str(addition.kind).casefold() == kind.casefold()]
                refs = list((order or {}).get(kind, ()))
                if refs:
                    # Staged order first; anything it does not name keeps its place after.
                    rank = {ref: position for position, ref in enumerate(refs)}
                    pending.sort(key=lambda pair: rank.get(pair[0], len(refs)))
                for _ref, row in pending:
                    self._build_row(box, row)
                add = wx.Button(box, label=ADD_KEYS[kind])
                add.Bind(wx.EVT_BUTTON, lambda _e, k=kind: self.add_row(k))
                self.box_sizers[title].Add(add, 0, wx.ALL, 6)
                self.add_buttons[kind] = add
                self._help_topics[add] = (
                    f"Add a new {noun} at the end of this section and move to it, with the "
                    f"next unused label. {SAVE_NOTE}")
                self._renumber(kind)
            notes = [field for field in editable if _kind(field) == NOTE_KIND
                     and field.index // 10 not in removed_blocks]
            if notes:
                box = self._box("Notes")
                for field in notes:
                    caption = wx.StaticText(box, label="&Notes:")
                    value = drafts.get(field.index, (field.value, field.label))[0]
                    control = wx.TextCtrl(box, value=str(value), style=wx.TE_MULTILINE,
                                          size=self.FromDIP((-1, 70)))
                    control.Bind(wx.EVT_TEXT,
                                 lambda _e, i=field.index: self._single_changed(i))
                    self.single_caption_text[field.index] = "&Notes"
                    self.box_sizers["Notes"].Add(caption, 0, wx.LEFT | wx.TOP, 6)
                    self.box_sizers["Notes"].Add(control, 0, wx.ALL | wx.EXPAND, 6)
                    self.single_controls[field.index] = control
                    self.single_fields[field.index] = field
                    self.single_captions[field.index] = caption
                    self._help_topics[control] = (
                        f"Edit the contact's notes. Enter starts a new line. {SAVE_NOTE}")
            # Track existing entries already staged for removal so they are kept.
            self._staged_removals = set(removals)
            self.Layout()
        finally:
            self.Thaw()

    def _box(self, title: str) -> wx.StaticBox:
        box = wx.StaticBox(self, label=title)
        sizer = wx.StaticBoxSizer(box, wx.VERTICAL)
        self.sizer.Add(sizer, 0, wx.ALL | wx.EXPAND, 6)
        self.boxes[title] = box
        self.box_sizers[title] = sizer
        return box

    def _existing_rows(self, kind, noun, fields, drafts, removed_blocks):
        if kind == "Address":
            blocks: dict[int, dict[str, Any]] = {}
            for field in fields:
                name = _kind(field)
                if name.startswith("address ") and field.index // 10 not in removed_blocks:
                    blocks.setdefault(field.index // 10, {})[name[len("address "):]] = field
            for block, parts in blocks.items():
                first = min(parts.values(), key=lambda item: item.index)
                label = drafts.get(first.index, (first.value, first.label))[1]
                values = {}
                for part in ADDRESS_PARTS:
                    field = next((item for key, item in parts.items() if key == part.casefold()),
                                 None)
                    if field is not None:
                        values[part] = drafts.get(field.index, (field.value, field.label))[0]
                fields_by_part = {part: next((item for key, item in parts.items()
                                              if key == part.casefold()), None)
                                  for part in ADDRESS_PARTS}
                yield _Row(kind, noun, label, index=block * 10, values=values,
                           fields={k: v for k, v in fields_by_part.items() if v is not None})
            return
        for field in fields:
            if _kind(field) == kind.casefold() and field.index // 10 not in removed_blocks:
                value, label = drafts.get(field.index, (field.value, field.label))
                yield _Row(kind, noun, label, index=field.index, values={"value": value},
                           fields={"value": field})

    def _new_row(self, kind, noun, label="", value=None) -> _Row:
        if kind == "Address":
            parts = tuple(value) if isinstance(value, tuple) else ("",) * 7
            values = {part: parts[i] if i < len(parts) else "" for i, part in enumerate(ADDRESS_PARTS)
                      if part not in ("PO box", "extended") or (i < len(parts) and parts[i])}
        else:
            values = {"value": "" if value is None else str(value)}
        return _Row(kind, noun, label, index=None, values=values, fields={})

    def _build_row(self, box: wx.StaticBox, row: _Row, *, before: wx.Window | None = None) -> None:
        sizer = self.box_sizers[next(t for t, k, _n in MULTI_SECTIONS if k == row.kind)]
        grid = wx.FlexGridSizer(cols=2, vgap=4, hgap=8)
        grid.AddGrowableCol(1, 1)
        keys = [part for part in ADDRESS_PARTS if part in row.original] if row.kind == "Address" \
            else ["value"]
        for key in keys:
            caption = wx.StaticText(box, label="")
            control = wx.TextCtrl(box, value=str(row.original.get(key, "")))
            control.Bind(wx.EVT_TEXT, lambda _e, r=row: self._row_changed(r))
            control.Bind(wx.EVT_KEY_DOWN, lambda e, r=row: self._row_key(e, r))
            grid.Add(caption, 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(control, 1, wx.EXPAND)
            row.captions[key], row.controls[key] = caption, control
            what = row.noun if key == "value" else f"{row.noun}'s {ADDRESS_CAPTIONS[key]}"
            top = "makes it the default" if row.kind in PREF_KINDS else "moves it to the top"
            self._help_topics[control] = (
                f"Edit this {what}. Alt+Down opens its label menu, Alt+Shift+Up or Down moves "
                f"the entry, Alt+Shift+Home {top} and Ctrl+Shift+Delete removes it. "
                f"{SAVE_NOTE}")
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        row.label_button = wx.Button(box, label="")
        row.label_button.Bind(wx.EVT_BUTTON, lambda _e, r=row: self.choose_label(r))
        row.remove_button = wx.Button(box, label="")
        row.remove_button.Bind(wx.EVT_BUTTON, lambda _e, r=row: self.remove_row(r))
        for button in (row.label_button, row.remove_button):
            # The entry's keys (move, label menu, remove) work from its buttons too.
            button.Bind(wx.EVT_KEY_DOWN, lambda e, r=row: self._row_key(e, r))
        buttons.Add(row.label_button, 0, wx.RIGHT, 8)
        buttons.Add(row.remove_button, 0)
        if row.kind in SERVICE_KINDS:
            label_help = ("Choose the service this profile is on, such as LinkedIn, or type "
                          "another.")
        else:
            label_help = f"Choose this {row.noun}'s label, such as Work or Home, or type your own."
        self._help_topics[row.label_button] = (
            f"{label_help} The same menu moves the entry up, down or to the top; Alt+Down in "
            "the value opens it too.")
        self._help_topics[row.remove_button] = (
            f"Remove this {row.noun} from the contact and move to the next entry. {SAVE_NOTE}")
        index = len(self.rows[row.kind])
        sizer.Insert(index * 2, grid, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 6)
        sizer.Insert(index * 2 + 1, buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
        row.grid, row.buttons = grid, buttons
        if before is not None:
            # Keep tab order (and caption-before-field z-order) ahead of the Add button.
            for window in row.windows():
                window.MoveBeforeInTabOrder(before)
        self.rows[row.kind].append(row)

    # --------------------------------------------------------------- naming
    def _default_row(self, kind: str) -> _Row | None:
        """The entry that is (or, once saved, will be) the default of ``kind``.

        Saving a new order makes the first entry the default. Until then the
        card's own TYPE=pref entry is the default, which on iCloud need not be
        the first; with no single marked entry, the first is.
        """
        rows = self.rows.get(kind, [])
        if not rows or kind not in PREF_KINDS:
            return None
        refs = [row.index for row in rows]
        existing = [ref for ref in refs if ref is not None]
        natural = existing == sorted(existing) and refs == existing + [None] * (len(refs) - len(existing))
        if kind in getattr(self, "_default_requested", set()) or not natural:
            return rows[0]
        marked = [row for row in rows if row.preferred]
        return marked[0] if len(marked) == 1 else rows[0]

    def _renumber(self, kind: str) -> None:
        rows = self.rows.get(kind, [])
        default_row = self._default_row(kind)
        for number, row in enumerate(rows, start=1):
            label = _display_label(row.label)
            base = f"{label} {row.noun}" if label else row.noun.capitalize()
            position = f"{number} of {len(rows)}" if len(rows) > 1 else ""
            default = ", default" if row is default_row and len(rows) > 1 else ""
            name = f"{base} {position}".strip() + default
            for key, caption in row.captions.items():
                part = "" if key == "value" else f", {ADDRESS_CAPTIONS[key]}"
                suffix = f", invalid: {row.problem}" if row.problem and key == next(iter(row.captions)) else ""
                caption.SetLabel(_caption_escape(f"{name}{part}{suffix}:"))
            short = f"{row.noun} {number}"
            word = "Service" if kind in SERVICE_KINDS else "Label"
            row.label_button.SetLabel(_caption_escape(f"{word}: {label or 'none'}, {short}{default}"))
            row.remove_button.SetLabel(_caption_escape(f"Remove {short}"))
            row.name = name
        self.Layout()

    def _set_single_caption(self, index: int) -> None:
        caption = self.single_captions.get(index)
        if caption is None:
            return
        text = self.single_caption_text.get(index, "")
        if text.startswith("&"):
            base = "&" + _caption_escape(text[1:])
        else:
            base = _caption_escape(text)
        problem = self.single_problems.get(index)
        suffix = _caption_escape(f", invalid: {problem}") if problem else ""
        caption.SetLabel(f"{base}{suffix}:")

    def _single_changed(self, index: int) -> None:
        if self.single_problems.pop(index, None):
            self._set_single_caption(index)
        self._on_change()

    def _fit_and_show(self, control: wx.Window | None) -> None:
        """Re-layout the scrolled parent and scroll ``control`` into view."""
        self.Layout()
        parent = self.GetParent()
        parent.Layout()
        if hasattr(parent, "FitInside"):
            parent.FitInside()
        if control is not None and hasattr(parent, "ScrollChildIntoView"):
            try:
                parent.ScrollChildIntoView(control)
            except (RuntimeError, wx.wxAssertionError):
                pass

    # -------------------------------------------------------------- actions
    def add_row(self, kind: str) -> None:
        noun = next(n for _t, k, n in MULTI_SECTIONS if k == kind)
        used = {row.label.casefold() for row in self.rows[kind]}
        label = next((item for item in DEFAULT_LABELS[kind] if item.casefold() not in used),
                     DEFAULT_LABELS[kind][-1])
        row = self._new_row(kind, noun, label)
        box = self.boxes[next(t for t, k, _n in MULTI_SECTIONS if k == kind)]
        self.Freeze()
        try:
            self._build_row(box, row, before=self.add_buttons[kind])
            self._renumber(kind)
        finally:
            self.Thaw()
        first = next(iter(row.controls.values()))
        self._fit_and_show(first)
        first.SetFocus()
        self._on_change()
        self._announce(f"{row.name} added.", delay_ms=150)

    def remove_row(self, row: _Row) -> None:
        rows = self.rows[row.kind]
        position = rows.index(row)
        name = row.name
        target = (next(iter(rows[position + 1].controls.values())) if position + 1 < len(rows)
                  else self.add_buttons[row.kind])
        rows.remove(row)
        if row.index is not None:
            self.removed.append(row)
        # Renumber the survivors first so the focus announcement reads the new
        # caption, then move focus off the row before destroying it.
        self._renumber(row.kind)
        target.SetFocus()
        self.Freeze()
        try:
            # Sizers have no GetContainingSizer(); rows live in their section's sizer.
            sizer = self.box_sizers[next(t for t, k, _n in MULTI_SECTIONS if k == row.kind)]
            for item in (row.grid, row.buttons):
                sizer.Detach(item)
            for window in row.windows():
                window.Destroy()
        finally:
            self.Thaw()
        self._fit_and_show(target)
        self._on_change()
        self._announce(f"{name} removed. It is deleted only when you save; "
                       "Escape discards all edits.", delay_ms=150)

    def label_menu(self, row: _Row) -> wx.Menu:
        """The Label menu: standard labels, Custom label..., then the move commands."""
        menu = wx.Menu()
        choices = self._label_choices(row.kind, row.label)
        for choice in choices:
            item = menu.AppendRadioItem(wx.ID_ANY, _caption_escape(choice))
            item.Check(choice.casefold() == row.label.casefold())
            menu.Bind(wx.EVT_MENU, lambda _e, c=choice: self.set_label(row, c), item)
        menu.AppendSeparator()
        custom = menu.Append(wx.ID_ANY, "Other service..." if row.kind in SERVICE_KINDS
                             else "Custom label...")
        menu.Bind(wx.EVT_MENU, lambda _e: self._custom_label(row), custom)
        menu.AppendSeparator()
        rows = self.rows.get(row.kind, [])
        position = rows.index(row) if row in rows else 0
        unlocked = not getattr(self, "_locked", False)
        top = "Make default" if row.kind in PREF_KINDS else "Move to top"
        delay = MENU_DELAY_MS
        for text, handler, enabled in (
            ("Move up\tAlt+Shift+Up", lambda _e: self.move_up(row, delay), position > 0),
            ("Move down\tAlt+Shift+Down", lambda _e: self.move_down(row, delay),
             position < len(rows) - 1),
            (f"{top}\tAlt+Shift+Home", lambda _e: self.make_default(row, delay),
             position > 0 or self._default_row(row.kind) not in (None, row)),
        ):
            item = menu.Append(wx.ID_ANY, text)
            item.Enable(enabled and unlocked)
            menu.Bind(wx.EVT_MENU, handler, item)
        return menu

    def choose_label(self, row: _Row, anchor: wx.Window | None = None) -> None:
        menu = self.label_menu(row)
        try:
            window = anchor or row.label_button
            position = self.ScreenToClient(window.GetScreenPosition())
            self.PopupMenu(menu, position + wx.Point(0, window.GetSize().height))
        finally:
            menu.Destroy()

    # ------------------------------------------------------------ reorder
    def move_up(self, row: _Row, delay_ms: int = KEY_DELAY_MS) -> None:
        rows = self.rows.get(row.kind, [])
        if row in rows:
            self.move_row(row, rows.index(row) - 1, delay_ms)

    def move_down(self, row: _Row, delay_ms: int = KEY_DELAY_MS) -> None:
        rows = self.rows.get(row.kind, [])
        if row in rows:
            self.move_row(row, rows.index(row) + 1, delay_ms)

    def make_default(self, row: _Row, delay_ms: int = KEY_DELAY_MS) -> None:
        """Move ``row`` to the top ("Make default" for PREF_KINDS, else "Move to top")."""
        rows = self.rows.get(row.kind, [])
        if rows and rows[0] is row and not getattr(self, "_locked", False):
            if row.kind in PREF_KINDS and self._default_row(row.kind) is not row:
                # First, but the card marks another entry as the default: say so on save.
                self._default_requested.add(row.kind)
                self._renumber(row.kind)
                self._on_change()
                self._announce(f"Now the default {row.noun}.", delay_ms=delay_ms)
                return
            message = (f"Already the default {row.noun}." if row.kind in PREF_KINDS
                       else "Already at the top.")
            self._announce(message, delay_ms=delay_ms)
            return
        self.move_row(row, 0, delay_ms)

    def move_row(self, row: _Row, target: int, delay_ms: int = KEY_DELAY_MS) -> None:
        """Move ``row`` to ``target`` within its section, keeping its controls and focus.

        The row's sizers are re-inserted and its windows moved in tab order; no
        control is destroyed, so focus (and the screen reader's place) stays.
        The announcement is delayed (``delay_ms``: longer from the Label menu)
        so it follows the menu closing and the focus re-announcement.
        """
        rows = self.rows.get(row.kind, [])
        if getattr(self, "_locked", False) or row not in rows:
            return
        position = rows.index(row)
        if not 0 <= target < len(rows) or target == position:
            edge = "first" if target <= position else "last"
            self._announce(f"Already the {edge} {row.noun}.", delay_ms=delay_ms)
            return
        focus = wx.Window.FindFocus()
        own = row.windows()
        keep = focus if focus is not None and focus in own else None
        sizer = self.box_sizers[next(t for t, k, _n in MULTI_SECTIONS if k == row.kind)]
        self.Freeze()
        try:
            rows.pop(position)
            rows.insert(target, row)
            sizer.Detach(row.grid)
            sizer.Detach(row.buttons)
            sizer.Insert(target * 2, row.grid, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, 6)
            sizer.Insert(target * 2 + 1, row.buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
            before = (rows[target + 1].windows()[0] if target + 1 < len(rows)
                      else self.add_buttons[row.kind])
            for window in own:
                window.MoveBeforeInTabOrder(before)
            self._renumber(row.kind)
        finally:
            self.Thaw()
        if keep is not None and wx.Window.FindFocus() is not keep:
            keep.SetFocus()
        self._fit_and_show(keep or next(iter(row.controls.values())))
        self._on_change()
        message = f"Moved to {target + 1} of {len(rows)}."
        if target == 0 and row.kind in PREF_KINDS:
            message += f" Now the default {row.noun}."
        self._announce(message, delay_ms=delay_ms)

    def _custom_label(self, row: _Row) -> None:
        service = row.kind in SERVICE_KINDS
        with wx.TextEntryDialog(self, f"{'Service' if service else 'Label'} for {row.name}:",
                                "Other service" if service else "Custom label",
                                value=row.label) as dialog:
            bind_context_help(dialog, {
                first_child(dialog, wx.TextCtrl): (
                    f"Type the {'service' if service else 'label'} to use for {row.name}, in "
                    "your own words. Leaving it empty keeps the current one."),
                **standard_buttons(dialog,
                                   ok=f"Use this {'service' if service else 'label'}. {SAVE_NOTE}",
                                   cancel="Keep the current one."),
            }, f"Give {row.name} a {'service' if service else 'label'} that is not in the "
               "menu.", title="Custom Label Help")
            if dialog.ShowModal() == wx.ID_OK:
                text = " ".join(dialog.GetValue().split())
                if text:
                    self.set_label(row, text)

    def set_label(self, row: _Row, label: str) -> None:
        row.label = label
        self._renumber(row.kind)
        self._on_change()
        self._announce(f"{'Service' if row.kind in SERVICE_KINDS else 'Label'} changed. {row.name}.")

    def _row_changed(self, row: _Row) -> None:
        if row.problem:
            row.problem = ""
            self._renumber(row.kind)
        self._on_change()

    def _row_key(self, event: wx.KeyEvent, row: _Row) -> None:
        key = event.GetKeyCode()
        if getattr(self, "_locked", False):
            event.Skip()
            return
        if key in (wx.WXK_DELETE, wx.WXK_NUMPAD_DELETE) and event.ControlDown() and event.ShiftDown():
            self.remove_row(row)
            return
        # Alt+Shift before the plain Alt+Down (label menu) check below.
        if event.GetModifiers() == wx.MOD_ALT | wx.MOD_SHIFT:
            if key in (wx.WXK_UP, wx.WXK_NUMPAD_UP):
                self.move_up(row)
                return
            if key in (wx.WXK_DOWN, wx.WXK_NUMPAD_DOWN):
                self.move_down(row)
                return
            if key in (wx.WXK_HOME, wx.WXK_NUMPAD_HOME):
                self.make_default(row)
                return
        if key in (wx.WXK_DOWN, wx.WXK_NUMPAD_DOWN) and event.AltDown():
            self.choose_label(row, event.GetEventObject())
            return
        event.Skip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        key = event.GetKeyCode()
        if key == wx.WXK_ESCAPE and not event.HasAnyModifiers():
            self._on_cancel()  # never Skip: Escape must not close the dialog
            return
        if key == ord("S") and event.GetModifiers() == wx.MOD_CONTROL:
            self._on_save()
            return
        event.Skip()

    def _park_focus(self, fallback: wx.Window | None = None) -> None:
        """Move focus off a button that is about to be disabled.

        Label/Remove go to the row's value box, which stays focusable read-only;
        an Add button goes to that section's last value box (or any value box).
        """
        focus = wx.Window.FindFocus()
        if focus is None:
            return
        target = None
        for rows in self.rows.values():
            for row in rows:
                if focus in (row.label_button, row.remove_button):
                    target = next(iter(row.controls.values()), None)
        for kind, button in self.add_buttons.items():
            if focus == button:
                rows = self.rows.get(kind) or []
                target = (next(iter(rows[-1].controls.values()), None) if rows
                          else self._any_value_box() or fallback)
        if target is not None:
            target.SetFocus()

    def _any_value_box(self) -> wx.Window | None:
        if self.single_controls:
            return next(iter(self.single_controls.values()))
        for rows in self.rows.values():
            for row in rows:
                return next(iter(row.controls.values()), None)
        return None

    def set_editable(self, editable: bool, fallback: wx.Window | None = None) -> None:
        """Lock the card (no typing, adding, removing or relabeling) while a save runs.

        Focus never stays on a button being disabled (see ``_park_focus``).
        """
        if not editable:
            self._park_focus(fallback)
        self._locked = not editable
        for control in self.single_controls.values():
            control.SetEditable(editable)
        for rows in self.rows.values():
            for row in rows:
                for control in row.controls.values():
                    control.SetEditable(editable)
                for button in (row.label_button, row.remove_button):
                    button.Enable(editable)
        for button in self.add_buttons.values():
            button.Enable(editable)

    # ------------------------------------------------------------- results
    def collect(self) -> tuple[dict[int, tuple[str, str]], list[Any], set[int], dict[str, list]]:
        drafts: dict[int, tuple[str, str]] = {}
        for index, control in self.single_controls.items():
            field = self.single_fields[index]
            value = control.GetValue()
            if value != field.value:
                drafts[index] = (value, field.label)
        pairs = self._addition_rows()
        additions = [entry for entry, _row in pairs]
        new_refs = {id(row): ("new", n) for n, (_entry, row) in enumerate(pairs)
                    if row is not None}
        order: dict[str, list] = {}
        for kind, rows in self.rows.items():
            # Empty new rows are not staged, so they have no place in the order.
            refs = [row.index if row.index is not None else new_refs.get(id(row))
                    for row in rows]
            refs = [ref for ref in refs if ref is not None]
            existing = sorted(ref for ref in refs if not isinstance(ref, tuple))
            if (refs != existing + [ref for ref in refs if isinstance(ref, tuple)]
                    or (kind in getattr(self, "_default_requested", set()) and refs)):
                order[kind] = refs
        for rows in self.rows.values():
            for row in rows:
                if row.index is None:
                    continue
                values = row.values()
                for key, field in row.fields.items():
                    value = values.get(key, field.value)
                    if (value, row.label) != (field.value, field.label):
                        drafts[field.index] = (value, row.label)
        removals = set(getattr(self, "_staged_removals", set()))
        removals.update(row.index for row in self.removed)
        for index in list(drafts):
            if any(index // 10 == removed // 10 for removed in removals):
                drafts.pop(index)
        return drafts, additions, removals, order

    def _addition_rows(self) -> list[tuple[Any, _Row | None]]:
        """Staged additions in ``collect`` order, each with its editor row (or None)."""
        result: list[tuple[Any, _Row | None]] = [(item, None) for item in self._other_additions]
        for kind, rows in self.rows.items():
            for row in rows:
                if row.index is not None:
                    continue
                values = row.values()
                if kind == "Address":
                    parts = tuple(values.get(part, "") for part in ADDRESS_PARTS)
                    if any(part.strip() for part in parts):
                        result.append((self.backend.ContactEntry(kind, parts, row.label), row))
                elif values["value"].strip():
                    result.append((self.backend.ContactEntry(kind, values["value"], row.label),
                                   row))
        return result

    def show_addition_problem(self, position: int, message: str) -> wx.Window | None:
        """Mark and focus the new row holding staged addition ``position``."""
        pairs = self._addition_rows()
        if not 0 <= position < len(pairs) or pairs[position][1] is None:
            return None
        row = pairs[position][1]
        row.problem = message
        self._renumber(row.kind)
        control = next(iter(row.controls.values()))
        self._fit_and_show(control)
        control.SetFocus()
        return control

    def last_new_control(self, kind: str) -> wx.Window | None:
        """Value box of the most recently added (unsaved) row of ``kind``."""
        for row in reversed(self.rows.get(kind, [])):
            if row.index is None:
                return next(iter(row.controls.values()), None)
        return None

    def control_for(self, index: int | None) -> wx.Window | None:
        if index is None:
            return None
        if index in self.single_controls:
            return self.single_controls[index]
        for rows in self.rows.values():
            for row in rows:
                if row.index is not None and any(field.index == index
                                                 for field in row.fields.values()):
                    key = next(key for key, field in row.fields.items() if field.index == index)
                    return row.controls.get(key) or next(iter(row.controls.values()))
        return None

    def show_problem(self, index: int | None, message: str) -> wx.Window | None:
        if index in self.single_captions:
            self.single_problems[index] = message
            self._set_single_caption(index)
        for rows in self.rows.values():
            for row in rows:
                if row.index is not None and any(f.index == index for f in row.fields.values()):
                    row.problem = message
                    self._renumber(row.kind)
        control = self.control_for(index)
        if control is not None:
            self._fit_and_show(control)
            control.SetFocus()
        return control

    def first_control(self) -> wx.Window | None:
        if self.single_controls:
            return next(iter(self.single_controls.values()))
        for kind in ("Email", "Phone", "Address"):
            if self.rows.get(kind):
                return next(iter(self.rows[kind][0].controls.values()))
        return self.add_buttons.get("Email")
