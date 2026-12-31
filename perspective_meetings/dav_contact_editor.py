"""Provider-limited, staged editor for a contact in a DAV address book."""

import wx
import wx.lib.scrolledpanel

from .contacts_editor import ContactEditor
from .context_help import bind_context_help, standard_buttons
from .speech import announce


class NewDAVContactDialog(wx.Dialog):
    def __init__(self, parent):
        super().__init__(parent, title="New DAV Contact",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        self.inputs = []
        for label in ("&Given name:", "&Family name:", "&Email (optional):", "&Phone (optional):"):
            root.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
            control = wx.TextCtrl(self)
            self.inputs.append(control)
            root.Add(control, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(root)
        bind_context_help(self, {
            self.inputs[0]: "Enter a given name, a family name, or both.",
            self.inputs[1]: "Enter a family name, a given name, or both.",
            self.inputs[2]: "Optionally enter an email address.",
            self.inputs[3]: "Optionally enter a phone number.",
            **standard_buttons(self, ok="Review the new contact before it is sent to the server.",
                               cancel="Create no contact."),
        }, "Enter contact details. You will be asked to confirm before sending them.",
            title="New DAV Contact Help")
        self.inputs[0].SetFocus()

    def values(self):
        return tuple(control.GetValue().strip() for control in self.inputs)


class DAVContactFieldDialog(wx.Dialog):
    """Stage all safely supported DAV vCard edits in one reviewable session."""

    def __init__(self, parent, contact):
        super().__init__(parent, title="Edit DAV Contact",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        from . import icloud_contacts
        from .icloud_contacts_ui import _label_choices

        self.contact = contact
        self._result = None
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            self, label="Edit the fields this app supports. Other contact data is preserved. "
                        "Changes are sent only after the final review and confirmation.")
        notice.Wrap(self.FromDIP(680))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)

        self.panel = wx.lib.scrolledpanel.ScrolledPanel(self)
        self.panel.SetSizer(wx.BoxSizer(wx.VERTICAL))
        self.editor = ContactEditor(
            self.panel, backend=icloud_contacts, label_choices=_label_choices,
            on_change=self._changed, announce=self._announce,
            on_save=self.on_save, on_cancel=self.on_cancel,
        )
        self.panel.GetSizer().Add(self.editor, 0, wx.ALL | wx.EXPAND, 6)
        self.editor.load(contact, {}, [], set())
        self.panel.SetupScrolling(scroll_x=False, scrollIntoView=True)
        root.Add(self.panel, 1, wx.ALL | wx.EXPAND, 4)

        self.add_button = wx.Button(self, label="Add another contact field...")
        root.Add(self.add_button, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        status_label = wx.StaticText(self, label="&Status:")
        root.Add(status_label, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)
        self.status = wx.TextCtrl(
            self, value="Edit fields, then review all changes before saving.",
            style=wx.TE_READONLY | wx.TE_MULTILINE | wx.TE_NO_VSCROLL,
            size=self.FromDIP((-1, 44)),
        )
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.save_button = wx.Button(self, label="Review and save changes (Ctrl+S)")
        self.cancel_button = wx.Button(self, label="Cancel editing (Esc)")
        buttons.Add(self.save_button, 0, wx.RIGHT, 8)
        buttons.Add(self.cancel_button, 0)
        root.Add(buttons, 0, wx.ALL, 10)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((760, 760)))
        self.SetMinSize(self.FromDIP((600, 520)))

        self.add_button.Bind(wx.EVT_BUTTON, self.on_add_field)
        self.save_button.Bind(wx.EVT_BUTTON, self.on_save)
        self.cancel_button.Bind(wx.EVT_BUTTON, self.on_cancel)
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)
        bind_context_help(self, {
            self.editor: "Edit supported fields. Each field has a visible caption; use its "
                         "Label and Remove buttons or the keyboard commands shown in help.",
            self.add_button: "Add a supported vCard field. It stays a draft until you review "
                            "and confirm the save.",
            self.save_button: "Review all changed, added, removed and reordered fields before "
                              "sending one conditional update to the DAV server.",
            self.cancel_button: "Discard the staged contact changes and return to All Contacts.",
            self.status: "Progress and validation messages for this contact edit.",
        }, "Edit the selected DAV contact. Tab through supported fields, add or remove entries, "
           "and review the complete change before confirming it. Unsupported fields are kept.",
            title="Edit DAV Contact Help")
        first = self.editor.first_control()
        (first or self.add_button).SetFocus()

    def _announce(self, text, *, delay_ms=0):
        self.status.ChangeValue(text)
        announce(text, self.status, delay_ms=delay_ms)

    def _changed(self):
        self.status.ChangeValue("Changes are staged locally. Review them before saving.")

    def on_key(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE and not event.HasAnyModifiers():
            self.on_cancel(None)
            return
        if event.GetKeyCode() in (ord("S"), ord("s")) and event.GetModifiers() == wx.MOD_CONTROL:
            self.on_save(None)
            return
        event.Skip()

    def on_add_field(self, _event):
        from . import icloud_contacts
        from .icloud_contacts_ui import ContactEntryDialog

        with ContactEntryDialog(self, icloud_contacts) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            entry = dialog.entry()
        drafts, additions, removals, order = self.editor.collect()
        additions.append(entry)
        self.editor.load(self.contact, drafts, additions, removals, order)
        self.panel.Layout()
        self.panel.FitInside()
        target = self.editor.last_new_control(entry.kind)
        if target is not None:
            self.panel.ScrollChildIntoView(target)
            target.SetFocus()
        self._announce(f"{entry.kind} staged. Review all changes before saving.", delay_ms=150)

    def on_save(self, _event):
        changes, additions, removals, order = self.editor.collect()
        if not (changes or additions or removals or order):
            self._announce("No contact changes to save.")
            return
        self._result = (changes, additions, removals, order)
        self.EndModal(wx.ID_OK)

    def on_cancel(self, _event):
        self._result = None
        self.EndModal(wx.ID_CANCEL)

    def result(self):
        return self._result

    def summary(self):
        """Return a review of every staged value, removal, addition and reorder."""
        if self._result is None:
            return ""
        changes, additions, removals, order = self._result
        fields = {field.index: field for field in self.contact.fields}
        lines = []
        for index, (value, label) in changes.items():
            field = fields.get(index)
            if field is None:
                continue
            caption = f"{label} {field.kind}".strip() if label else field.kind
            lines.append(f"{caption}:\nBefore: {field.value}\nAfter: {value}")
        for entry in additions:
            value = (", ".join(part for part in entry.value if part)
                     if isinstance(entry.value, tuple) else entry.value)
            caption = f"{entry.label} {entry.kind}".strip() if entry.label else entry.kind
            lines.append(f"Add {caption}: {value}")
        removed_blocks = {index // 10 for index in removals}
        for block in sorted(removed_blocks):
            removed_fields = [field for field in self.contact.fields
                              if field.index // 10 == block]
            lines.append("Remove entry: " + "; ".join(
                f"{field.kind}: {field.value}" for field in removed_fields))
        for kind, refs in order.items():
            ordered_entries = []
            for ref in refs:
                if isinstance(ref, tuple):
                    entry = additions[ref[1]]
                    value = (", ".join(part for part in entry.value if part)
                             if isinstance(entry.value, tuple) else entry.value)
                    label = entry.label
                elif kind == "Address":
                    parts = [field for field in self.contact.fields
                             if field.index // 10 == ref // 10
                             and field.kind.casefold().startswith("address ")]
                    value = ", ".join(
                        field.value for field in parts if field.value.strip())
                    label = parts[0].label if parts else ""
                else:
                    field = fields.get(ref)
                    if field is None:
                        continue
                    value, label = field.value, field.label
                caption = f"{label} {kind}".strip() if label else kind
                ordered_entries.append(f"{caption}: {value}")
            if ordered_entries:
                lines.append(f"New {kind.casefold()} order: "
                             + " -> ".join(ordered_entries))
        return "\n\n".join(lines)
