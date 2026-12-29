"""Combined contact list; provider data is never merged."""

from concurrent.futures import ThreadPoolExecutor

import wx

from .context_help import bind_context_help, first_child, standard_buttons
from .unified_contacts import (
    Destination,
    DestinationError,
    UnifiedContacts,
    load_default,
    save_default,
)
from .unified_contacts_sources import GoogleSource, ICloudSource, discover_sources


def _wait_for_editor(futures):
    for future in futures:
        try:
            future.result()
        except Exception:  # noqa: BLE001, S110 - the closed editor already owns its errors
            pass


class NewContactDialog(wx.Dialog):
    def __init__(self, parent, destination):
        super().__init__(parent, title="New Contact",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label=f"Destination: {destination}"), 0, wx.ALL, 8)
        self.inputs = []
        for label in ("&Given name:", "&Family name:", "&Email:", "&Phone:"):
            root.Add(wx.StaticText(self, label=label), 0, wx.LEFT | wx.RIGHT, 8)
            control = wx.TextCtrl(self)
            self.inputs.append(control)
            root.Add(control, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.EXPAND, 8)
        self.SetSizerAndFit(root)
        bind_context_help(self, {
            self.inputs[0]: "Enter a given name, a family name, or both.",
            self.inputs[1]: "Enter a family name, a given name, or both.",
            self.inputs[2]: "Optionally enter an email address.",
            self.inputs[3]: "Optionally enter a phone number.",
            **standard_buttons(self, ok="Review the new contact before it is created.",
                               cancel="Create no contact."),
        }, f"Create a contact in {destination}. You are asked to confirm before it is sent.",
            title="New Contact Help")
        self.inputs[0].SetFocus()

    def values(self):
        return tuple(control.GetValue().strip() for control in self.inputs)


class UnifiedContactsDialog(wx.Dialog):
    def __init__(self, parent, data_dir, *, google_enabled=False):
        super().__init__(parent, title="All Contacts",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.data_dir = data_dir
        self.google_enabled = google_enabled
        self.default_path = data_dir / "default-contact-destination.json"
        self.model = None
        self.rows = []
        self.filters = []
        self.destinations = []
        self.session_passwords = {}
        self.future = None
        self.callback = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="all-contacts")
        self.timer = wx.Timer(self)
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            self, label="Contacts remain separate in their original accounts; none are merged. "
                        "DAV editing changes one existing field at a time.")
        notice.Wrap(self.FromDIP(650))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="&Filter by provider or account:"), 0, wx.LEFT, 8)
        self.filter = wx.Choice(self)
        root.Add(self.filter, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="&Search names:"), 0, wx.LEFT, 8)
        self.search = wx.TextCtrl(self)
        root.Add(self.search, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label="&Contacts:"), 0, wx.LEFT, 8)
        self.list = wx.ListBox(self)
        root.Add(self.list, 1, wx.ALL | wx.EXPAND, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.refresh = wx.Button(self, label="&Refresh")
        self.password = wx.Button(self, label="Enter account &password...")
        self.edit = wx.Button(self, label="&Edit selected...")
        buttons.Add(self.refresh, 0, wx.RIGHT, 8)
        buttons.Add(self.password, 0, wx.RIGHT, 8)
        buttons.Add(self.edit)
        root.Add(buttons, 0, wx.ALL, 8)
        root.Add(wx.StaticText(
            self, label="The All Contacts default is separate from the DAV browser's default."),
            0, wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(self, label="New contact des&tination:"), 0, wx.LEFT, 8)
        self.destination = wx.Choice(self)
        root.Add(self.destination, 0, wx.ALL | wx.EXPAND, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.new = wx.Button(self, label="&New contact...")
        self.set_default = wx.Button(self, label="Set as &default for All Contacts")
        buttons.Add(self.new, 0, wx.RIGHT, 8)
        buttons.Add(self.set_default)
        root.Add(buttons, 0, wx.ALL, 8)
        root.Add(wx.StaticText(self, label="Source status:"), 0, wx.LEFT, 8)
        self.status = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY,
                                  size=self.FromDIP((-1, 90)))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 8)
        close = wx.Button(self, wx.ID_CANCEL, "Close")
        root.Add(close, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((700, 650)))
        bind_context_help(self, {
            self.filter: "Show every provider and account, or only one provider or account.",
            self.search: "Type part of a name to narrow the list. Clear it to see everyone again.",
            self.list: "Contacts from every source, each named with its provider and account. "
                       "Contacts are never merged or copied between accounts.",
            self.refresh: "Read the contact sources again.",
            self.password: "Enter the password of an account that has none saved. It is kept "
                           "only while All Contacts is open.",
            self.edit: "Open the selected contact in its own provider's editor.",
            self.destination: "Choose the account a new contact goes to.",
            self.new: "Create a contact in the chosen destination, after review and "
                      "confirmation.",
            self.set_default: "Remember the chosen destination for new contacts in All "
                              "Contacts. This is separate from the DAV browser's default.",
            self.status: "Read which sources loaded, and any that could not.",
            close: "Close All Contacts. Escape does the same.",
        }, "All Contacts lists your contacts from every configured account in one place. "
           "Contacts stay in their own accounts and are edited there.",
            title="All Contacts Help")
        self.Bind(wx.EVT_TIMER, self._finish, self.timer)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_BUTTON, self.on_close, id=wx.ID_CANCEL)
        self.refresh.Bind(wx.EVT_BUTTON, self.on_refresh)
        self.password.Bind(wx.EVT_BUTTON, self.on_password)
        self.edit.Bind(wx.EVT_BUTTON, self.on_edit)
        self.new.Bind(wx.EVT_BUTTON, self.on_new)
        self.set_default.Bind(wx.EVT_BUTTON, self.on_set_default)
        self.filter.Bind(wx.EVT_CHOICE, self.on_filter)
        self.search.Bind(wx.EVT_TEXT, self.on_filter)
        self.list.Bind(wx.EVT_LISTBOX, self.on_selection)
        self.destination.Bind(wx.EVT_CHOICE, self.on_destination)
        self.on_refresh(None)

    def _busy(self, work, callback):
        if self.future is not None:
            return
        self.callback = callback
        self.future = self.executor.submit(work)
        self._enable()
        self.timer.Start(100)

    def _finish(self, _event):
        if self.future is None or not self.future.done():
            return
        self.timer.Stop()
        future, callback = self.future, self.callback
        self.future = self.callback = None
        try:
            result = future.result()
        except Exception:  # noqa: BLE001 - provider exceptions may contain private data
            self.status.SetValue("Operation failed or may not have completed. Refresh before retrying.")
        else:
            callback(result)
        self._enable()

    def _enable(self):
        ready = self.future is None and self.model is not None
        self.refresh.Enable(self.future is None)
        self.password.Enable(ready and any(
            hasattr(source.adapter, "credential_identity") for source in self.model.sources))
        self.edit.Enable(ready and self.list.GetSelection() != wx.NOT_FOUND)
        self.new.Enable(ready and self.destination.GetSelection() > 0)
        self.set_default.Enable(ready and self.destination.GetSelection() > 0)

    def on_destination(self, _event):
        ready = self.future is None and self.model is not None
        selected = self.destination.GetSelection() > 0
        self.new.Enable(ready and selected)
        self.set_default.Enable(ready and selected)

    def on_selection(self, _event):
        self._enable()

    def on_refresh(self, _event):
        if self.future is not None:
            return
        old = self.model
        passwords = dict(self.session_passwords)
        self.model = None
        self.status.SetValue("Reading configured contact sources. Please wait.")

        def work():
            if old:
                old.close()
            sources = discover_sources(self.data_dir, google_enabled=self.google_enabled)
            for source in sources:
                adapter = source.adapter
                if hasattr(adapter, "credential_identity"):
                    key = (source.id, adapter.credential_identity())
                    if key in passwords:
                        adapter.use_session_password(passwords[key])
            model = UnifiedContacts(sources)
            model.refresh()
            return model
        self._busy(work, self._refreshed)

    def on_password(self, _event):
        if self.future is not None or self.model is None:
            return
        sources = [source for source in self.model.sources
                   if hasattr(source.adapter, "credential_identity")]
        if not sources:
            return
        with wx.SingleChoiceDialog(self, "Choose the account to connect:",
                                   "Contact account", [source.name for source in sources]) as choice:
            bind_context_help(choice, {
                first_child(choice, wx.ListBox): "Use the arrow keys to choose the account to "
                                                 "connect.",
                **standard_buttons(choice, ok="Enter the password for the selected account next.",
                                   cancel="Connect no account."),
            }, "Choose which account to connect with a password for this session.",
                title="Contact Account Help")
            if choice.ShowModal() != wx.ID_OK:
                return
            index = choice.GetSelection()
        if not 0 <= index < len(sources):
            return
        source = sources[index]
        with wx.PasswordEntryDialog(
            self, f"Enter the password for {source.name}. It is not saved and is kept "
                  "only while All Contacts is open.", "Contact account password"
        ) as dialog:
            bind_context_help(dialog, {
                first_child(dialog, wx.TextCtrl): "Type or paste the account's password. "
                                                  "Characters are hidden.",
                **standard_buttons(dialog, ok="Connect the account and refresh the list.",
                                   cancel="Leave the account disconnected."),
            }, "The password is not saved and is kept only while All Contacts is open.",
                title="Contact Account Password Help")
            if dialog.ShowModal() != wx.ID_OK:
                return
            password = dialog.GetValue()
        if not password:
            self.status.SetValue("No password entered; the account was not connected.")
            return
        key = (source.id, source.adapter.credential_identity())
        self.session_passwords[key] = password
        self.on_refresh(None)

    def _refreshed(self, model):
        self.model = model
        providers = sorted({source.provider for source in model.sources})
        self.filters = [(None, None)] + [(provider, None) for provider in providers]
        self.filters += [(None, source.id) for source in model.sources]
        self.filter.Set(["All providers and accounts"]
                        + [f"Provider: {provider}" for provider in providers]
                        + [f"Account: {source.name}" for source in model.sources])
        self.filter.SetSelection(0)
        self.destinations = [(source, book) for source, book in model.collections]
        self.destination.Set(["Choose a destination"] + [
            f"{source.name} — {book.name}" for source, book in self.destinations])
        self.destination.SetSelection(0)
        messages = [f"{error.source.name}"
                    + (f" — {error.collection.name}" if error.collection else "")
                    + f": {error.message}" for error in model.errors]
        try:
            default = load_default(self.default_path)
            if default is not None:
                for index, (source, book) in enumerate(self.destinations, 1):
                    if (source.id, book.id) == (default.source_id, default.collection_id):
                        self.destination.SetSelection(index)
                        break
                else:
                    messages.append("The default destination is unavailable; choose another explicitly.")
        except DestinationError as error:
            messages.append(str(error))
        self.status.SetValue("\n".join(messages) if messages else "All configured sources loaded.")
        self.on_filter(None)

    def on_filter(self, _event):
        if self.model is None:
            return
        index = self.filter.GetSelection()
        provider, source = self.filters[max(index, 0)]
        self.rows = self.model.filtered(provider=provider, source_id=source,
                                        query=self.search.GetValue())
        self.list.Set([f"{row.name} — {row.source.name} — {row.collection.name}"
                       for row in self.rows])
        self._enable()

    def _destination(self):
        index = self.destination.GetSelection() - 1
        if not 0 <= index < len(self.destinations):
            raise DestinationError("Choose a destination.")
        source, book = self.destinations[index]
        return self.model.destination(Destination(source.id, book.id))

    def on_set_default(self, _event):
        try:
            source, book = self._destination()
            save_default(self.default_path, Destination(source.id, book.id))
        except (DestinationError, OSError):
            self.status.SetValue("Could not save the selected default destination.")
            return
        self.status.SetValue(f"Default destination: {source.name} — {book.name}.")

    def on_new(self, _event):
        try:
            source, book = self._destination()
        except DestinationError as error:
            self.status.SetValue(str(error))
            return
        with NewContactDialog(self, f"{source.name} — {book.name}") as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            values = dialog.values()
        if not (values[0] or values[1]):
            self.status.SetValue("Enter a given name or family name.")
            return
        message = (f"Create this contact in {source.name} — {book.name}?\n\n"
                   f"Given name: {values[0]}\nFamily name: {values[1]}\n"
                   f"Email: {values[2]}\nPhone: {values[3]}")
        if isinstance(source.adapter, GoogleSource):
            from .google_beta_ui import _confirm_write
            confirmed = _confirm_write(self, message, "contact creation")
        else:
            confirmed = (wx.MessageBox(message, "Confirm contact creation",
                                       wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                                       self) == wx.YES)
        if not confirmed:
            return
        self._busy(lambda: source.adapter.create(book, values), self._written)

    def on_edit(self, _event):
        index = self.list.GetSelection()
        if not 0 <= index < len(self.rows):
            return
        row = self.rows[index]
        if isinstance(row.source.adapter, ICloudSource):
            from .unified_contacts_icloud_ui import open_selected_icloud_contact

            pending = open_selected_icloud_contact(
                self, row.source.adapter.client, row.collection.native, row.native)
            if pending:
                self.status.SetValue("Waiting for the iCloud editor to finish.")
                self._busy(lambda: _wait_for_editor(pending), self._editor_closed)
            else:
                self._editor_closed(None)
            return
        self._busy(lambda: row.source.adapter.load(row.native),
                   lambda contact: self._edit_loaded(row, contact))

    def _editor_closed(self, _result):
        self.status.SetValue("iCloud editor closed. Refresh contacts to see any changes.")

    def _edit_loaded(self, row, contact):
        adapter = row.source.adapter
        if isinstance(adapter, GoogleSource):
            from .google_contacts import editable_values
            from .google_contacts_ui import ContactEditorDialog, _describe, _human
            with ContactEditorDialog(self, contact) as dialog:
                if dialog.ShowModal() != wx.ID_OK or not dialog.changes:
                    return
                changes = dialog.changes
            summary = "\n\n".join(f"{_human(field)}\nBefore:\n"
                                  f"{_describe(editable_values(contact, field), field)}\n"
                                  f"After:\n{_describe(values, field)}"
                                  for field, values in changes.items())
            from .google_beta_ui import _confirm_write
            if _confirm_write(self, f"Update {row.name} in {row.source.name}?\n\n{summary}",
                              "contact update"):
                self._busy(lambda: adapter.save(contact, changes), self._written)
        else:
            from .dav_contact_editor import DAVContactFieldDialog
            with DAVContactFieldDialog(self, contact) as dialog:
                if dialog.ShowModal() != wx.ID_OK:
                    return
                result = dialog.result()
                summary = dialog.summary()
            if result is None:
                return
            changes, additions, removals, order = result
            if not (changes or additions or removals or order):
                return
            if wx.MessageBox(
                f"Update {row.name} in {row.source.name}?\n\n{summary}\n\n"
                "Unsupported properties are preserved. If this contact changed "
                "since loading, the server rejects the entire update.",
                "Confirm DAV Contact Change",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
            ) == wx.YES:
                self._busy(
                    lambda: adapter.save(
                        contact, changes, additions=additions,
                        removals=tuple(sorted(removals)), order=order),
                    self._written,
                )

    def _written(self, _result):
        self.status.SetValue("Change sent. Refresh to see the current list.")

    def on_close(self, event):
        if self.future is not None:
            self.status.SetValue("Wait for the current contact operation to finish.")
            if hasattr(event, "Veto") and event.CanVeto():
                event.Veto()
            return
        self.timer.Stop()
        if self.model:
            self.model.close()
            self.model = None
        self.session_passwords.clear()
        self.executor.shutdown(wait=False)
        self.EndModal(wx.ID_CANCEL)


def open_unified_contacts(parent, data_dir, *, google_enabled=False):
    with UnifiedContactsDialog(parent, data_dir, google_enabled=google_enabled) as dialog:
        dialog.ShowModal()
