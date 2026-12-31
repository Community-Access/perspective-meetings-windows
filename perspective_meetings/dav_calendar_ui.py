"""DAV calendar and contacts browsers."""

from concurrent.futures import ThreadPoolExecutor

import wx

from . import dav_calendar, dav_contacts
from .context_help import bind_context_help, first_child, standard_buttons
from .dav_account import DAVAccountError, DAVAccountStore


class DAVCalendarDialog(wx.Dialog):
    def __init__(self, parent, account, password, *, contacts=False, default_url=""):
        self.contacts_mode = contacts
        self.collection = "address book" if contacts else "calendar"
        self.item = "contacts" if contacts else "events"
        self.connect_backend = dav_contacts.connect if contacts else dav_calendar.connect
        self.list_backend = dav_contacts.list_contacts if contacts else dav_calendar.list_events
        self.default_url = default_url
        super().__init__(parent, title="DAV Contacts" if contacts else "DAV Calendar",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.client = None
        self.calendars = []
        self.entries = []
        self.loaded_contact = None
        self.ready_write = False
        self.future = None
        self.result_kind = None
        self.closed = False
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dav-calendar")
        self.timer = wx.Timer(self)
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            self, label=("Contact changes are sent directly to the configured server. "
                         if contacts else "Read-only calendar access. Data is sent directly "
                         "between this app and the configured server. ")
                        + "Server compatibility has not been verified.")
        notice.Wrap(self.FromDIP(550))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="&Address book:" if contacts else "&Calendar:"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.choice = wx.Choice(self)
        root.Add(self.choice, 0, wx.ALL | wx.EXPAND, 10)
        self.refresh = wx.Button(self, label=f"&Refresh {self.item}")
        root.Add(self.refresh, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label="C&ontacts:" if contacts else "E&vents:"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.events = wx.ListBox(self, size=self.FromDIP((550, 220)))
        root.Add(self.events, 1, wx.ALL | wx.EXPAND, 10)
        if contacts:
            row = wx.FlexGridSizer(cols=2, vgap=5, hgap=5)
            row.AddGrowableCol(0, 1)
            row.AddGrowableCol(1, 1)
            self.new_contact = wx.Button(self, label="&New contact...")
            self.load_contact = wx.Button(self, label="&Load selected")
            self.edit_contact = wx.Button(self, label="&Edit loaded...")
            self.delete_contact = wx.Button(self, label="&Delete loaded...")
            for button in (self.new_contact, self.load_contact, self.edit_contact, self.delete_contact):
                row.Add(button, 0, wx.EXPAND)
            root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)
            root.Add(wx.StaticText(self, label="Loaded contact details:"),
                     0, wx.LEFT | wx.RIGHT, 10)
            self.contact_review = wx.TextCtrl(
                self, style=wx.TE_READONLY | wx.TE_MULTILINE, size=self.FromDIP((-1, 100)))
            root.Add(self.contact_review, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Status:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.status = wx.TextCtrl(self, style=wx.TE_READONLY | wx.TE_MULTILINE,
                                  size=self.FromDIP((-1, 50)))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 10)
        self.close_button = wx.Button(self, wx.ID_CANCEL, "Close")
        root.Add(self.close_button, 0, wx.ALL | wx.ALIGN_RIGHT, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((400, 350)))
        self.Bind(wx.EVT_TIMER, self._finish, self.timer)
        self.Bind(wx.EVT_BUTTON, self.on_refresh, self.refresh)
        self.Bind(wx.EVT_CHOICE, self.on_choice, self.choice)
        if contacts:
            self.Bind(wx.EVT_LISTBOX, self.on_selection, self.events)
            self.Bind(wx.EVT_BUTTON, self.on_new_contact, self.new_contact)
            self.Bind(wx.EVT_BUTTON, self.on_load_contact, self.load_contact)
            self.Bind(wx.EVT_BUTTON, self.on_edit_contact, self.edit_contact)
            self.Bind(wx.EVT_BUTTON, self.on_delete_contact, self.delete_contact)
        self.Bind(wx.EVT_BUTTON, self.on_close, self.close_button)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        bind_context_help(self, {
            self.choice: f"Choose a discovered {self.collection}.",
            self.refresh: f"Read {self.item} from the selected {self.collection}. "
                          "This does not change them.",
            self.events: f"Browse the {self.item} returned by the server.",
            self.status: "Read connection and loading status.",
            self.close_button: "Close this window. Escape does the same.",
            **({
                self.new_contact: "Create a contact after review and confirmation.",
                self.load_contact: "Load the selected contact and its version for editing.",
                self.edit_contact: "Stage changes to supported fields in the loaded contact, "
                                   "then review and confirm them together.",
                self.delete_contact: "Delete the loaded contact after confirmation.",
                self.contact_review: "Review the loaded contact before editing or deleting it. "
                                     "Deleting removes the whole contact, including unsupported fields.",
            } if contacts else {}),
        }, "DAV operations have not been verified with live servers. "
           + ("Changes are sent directly to the server." if contacts else
              "The calendar browser is read-only."),
            title="DAV Contacts Help" if contacts else "DAV Calendar Help")
        self._start(lambda: self.connect_backend(account, password), "connect",
                    f"Finding {self.collection}s. Please wait.")
        self.status.SetFocus()

    def _start(self, work, kind, message):
        self.result_kind = kind
        self.future = self.executor.submit(work)
        self._enable()
        self.status.SetValue(message)
        self.timer.Start(100)

    def _finish(self, _event):
        if self.future is None or not self.future.done():
            return
        self.timer.Stop()
        future, self.future = self.future, None
        try:
            result = future.result()
        except Exception as exc:  # noqa: BLE001 - provider errors may contain private data
            if self.result_kind in ("create", "save", "delete"):
                self._invalidate_contacts()
                if isinstance(exc, dav_contacts.DAVContactsConflict):
                    self.status.SetValue("The contact changed or was removed. Refresh and reload it.")
                else:
                    self.status.SetValue("The operation may have completed. Refresh contacts "
                                         "and check before trying again.")
            else:
                self.status.SetValue(f"Could not load {self.item}. Check account settings and connection.")
        else:
            if self.result_kind == "connect":
                self.client, self.calendars = result
                self.choice.Set([str(cal.name or f"(Unnamed {self.collection})")
                                 for cal in self.calendars])
                if self.calendars:
                    index = next((i for i, item in enumerate(self.calendars)
                                  if str(item.url) == self.default_url), wx.NOT_FOUND)
                    if not self.default_url:
                        index = 0
                    self.choice.SetSelection(index)
                    if index == wx.NOT_FOUND:
                        self.status.SetValue(f"The default {self.collection} was not found. "
                                             f"Choose a {self.collection} before continuing.")
                    else:
                        self.status.SetValue(f"Choose an {self.collection}, then refresh {self.item}."
                                             if self.contacts_mode else
                                             "Choose a calendar, then refresh events.")
                else:
                    self.status.SetValue(f"No {self.collection}s were found.")
            elif self.result_kind == "events":
                if self.contacts_mode:
                    self.entries = list(result)
                    self.events.Set([f"{entry.name} — {', '.join(entry.emails)}"
                                     if entry.emails else entry.name for entry in self.entries])
                    self.ready_write = True
                    self.loaded_contact = None
                else:
                    self.events.Set(result)
                self.status.SetValue(f"Loaded {len(result)} {self.item}.")
            elif self.result_kind == "load":
                self.loaded_contact = result
                fields = [f"{field.kind}: {field.value[:500]}" for field in result.fields[:100]]
                self.contact_review.SetValue(
                    f"Name: {result.name}\n" + "\n".join(fields)
                    + f"\nOther preserved properties: {len(result.read_only)}"
                    + ("\nSome fields are not shown in full."
                       if len(result.fields) > 100 or any(len(field.value) > 500
                                                          for field in result.fields) else ""))
                self.status.SetValue("Contact loaded. Review its details before editing or deleting.")
            else:
                self._invalidate_contacts()
                self.status.SetValue("Change sent. Refresh contacts to verify the result.")
        self._enable()
        self.status.SetFocus()

    def _enable(self):
        idle = self.future is None
        selected = self.client is not None and self.choice.GetSelection() != wx.NOT_FOUND
        self.choice.Enable(idle and bool(self.client and self.calendars))
        self.refresh.Enable(idle and selected)
        self.events.Enable(idle)
        if self.contacts_mode:
            index = self.events.GetSelection()
            self.new_contact.Enable(idle and selected and self.ready_write)
            self.load_contact.Enable(idle and self.ready_write and 0 <= index < len(self.entries))
            self.edit_contact.Enable(idle and self.loaded_contact is not None
                                     and bool(self.loaded_contact.fields))
            self.delete_contact.Enable(idle and self.loaded_contact is not None)

    def _invalidate_contacts(self):
        self.entries = []
        self.loaded_contact = None
        self.ready_write = False
        self.events.Clear()
        if self.contacts_mode:
            self.contact_review.Clear()

    def on_choice(self, _event):
        self._invalidate_contacts()
        self._enable()
        self.status.SetValue(f"{self.collection.capitalize()} selected. Choose Refresh {self.item}.")

    def on_selection(self, _event):
        self.loaded_contact = None
        self.contact_review.Clear()
        self._enable()

    def on_refresh(self, _event):
        index = self.choice.GetSelection()
        if self.future is not None or self.client is None or index == wx.NOT_FOUND:
            return
        self._invalidate_contacts()
        client, calendar = self.client, self.calendars[index]
        self._start(lambda: self.list_backend(client, calendar), "events",
                    f"Reading {self.item}. Please wait.")
        self.status.SetFocus()

    def on_new_contact(self, _event):
        if not self.ready_write or self.future is not None:
            return
        from .dav_contact_editor import NewDAVContactDialog

        with NewDAVContactDialog(self) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            values = dialog.values()
        if not (values[0] or values[1]):
            self.status.SetValue("Enter a given name or family name.")
            self.status.SetFocus()
            return
        if wx.MessageBox("Create this contact on the configured server?", "Create contact",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
            return
        client = self.client
        book = self.calendars[self.choice.GetSelection()]
        self._start(lambda: dav_contacts.create_contact(client, book, values), "create",
                    "Creating contact. Please wait.")

    def on_load_contact(self, _event):
        index = self.events.GetSelection()
        if not self.ready_write or self.future is not None or not 0 <= index < len(self.entries):
            return
        client, summary = self.client, self.entries[index]
        self.loaded_contact = None
        self._start(lambda: dav_contacts.load_contact(client, summary), "load",
                    "Loading contact. Please wait.")

    def on_edit_contact(self, _event):
        if self.future is not None or self.loaded_contact is None:
            return
        from .dav_contact_editor import DAVContactFieldDialog

        contact = self.loaded_contact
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
            f"Save these changes to {contact.name} on the configured server?\n\n{summary}\n\n"
            "Unsupported properties are preserved. If the contact changed since loading, "
            "the server rejects the entire update.",
            "Confirm DAV Contact Change", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        client = self.client
        self._start(
            lambda: dav_contacts.save_contact(
                client, contact, changes, additions=additions, removals=tuple(sorted(removals)),
                order=order, confirm_entry_changes=bool(additions or removals or order)),
            "save", "Saving contact. Please wait.")

    def on_delete_contact(self, _event):
        if self.future is not None or self.loaded_contact is None:
            return
        if wx.MessageBox("Delete the loaded contact and all its fields from the configured server?",
                         "Delete contact", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                         self) != wx.YES:
            return
        client, contact = self.client, self.loaded_contact
        self._start(lambda: dav_contacts.delete_contact(client, contact), "delete",
                    "Deleting contact. Please wait.")

    def on_close(self, event):
        if self.future is not None and not self.future.done():
            if isinstance(event, wx.CloseEvent) and not event.CanVeto():
                self._shutdown()
                event.Skip()
            else:
                self.status.SetValue("Please wait for the current request to finish.")
                self.status.SetFocus()
                if isinstance(event, wx.CloseEvent):
                    event.Veto()
            return
        self._shutdown()
        self.EndModal(wx.ID_CANCEL)

    def _shutdown(self):
        if self.closed:
            return
        self.closed = True
        self.timer.Stop()
        future, client, kind = self.future, self.client, self.result_kind
        if future is not None:
            def close_after(done):
                try:
                    connected = done.result()[0] if kind == "connect" else client
                    if connected is not None:
                        connected.close()
                except Exception:  # noqa: BLE001 - cleanup must not expose provider data
                    return
            future.add_done_callback(close_after)
        elif client is not None:
            client.close()
        self.executor.shutdown(wait=False, cancel_futures=False)

    def Destroy(self):
        self._shutdown()
        return super().Destroy()


def _open_dav(parent, data_dir, *, contacts=False):
    title = "DAV Contacts" if contacts else "DAV Calendar"
    try:
        store = DAVAccountStore(data_dir)
        accounts = store.list_accounts()
        default = store.get_default("contacts" if contacts else "calendar")
    except DAVAccountError as exc:
        wx.MessageBox(str(exc), title, wx.OK | wx.ICON_ERROR, parent)
        return
    if not accounts:
        wx.MessageBox("Set up a DAV account in Preferences first.", title,
                      wx.OK | wx.ICON_INFORMATION, parent)
        return
    index = 0
    if len(accounts) > 1:
        from .dav_account_ui import account_label

        with wx.SingleChoiceDialog(parent, "Choose the DAV account to open:", title,
                                   [f"{i + 1}. {account_label(item)}"
                                    for i, item in enumerate(accounts)]) as dialog:
            bind_context_help(
                dialog,
                {
                    first_child(dialog, wx.ListBox): (
                        "Use the arrow keys to choose the DAV account to open. The default "
                        "account, if one is set, is selected first."
                    ),
                    **standard_buttons(dialog, ok="Open the selected account.",
                                       cancel="Open nothing."),
                },
                f"Choose which DAV account to open in {title}. Accounts are set up in "
                "Preferences > Manage DAV account.",
                title=f"{title} Help",
            )
            if default:
                preferred = next((i for i, item in enumerate(accounts)
                                  if item["id"] == default["account_id"]), 0)
                dialog.SetSelection(preferred)
            if dialog.ShowModal() != wx.ID_OK:
                return
            index = dialog.GetSelection()
        if not 0 <= index < len(accounts):
            return
    try:
        account = store.get_account(accounts[index]["id"])
    except DAVAccountError as exc:
        wx.MessageBox(str(exc), title, wx.OK | wx.ICON_ERROR, parent)
        return
    password = account["password"]
    account = dict(account, password="")
    if not password:
        with wx.PasswordEntryDialog(parent, "Enter the password for the configured DAV account:",
                                    "DAV Password") as dialog:
            bind_context_help(
                dialog,
                {
                    first_child(dialog, wx.TextCtrl): (
                        "Type or paste the account's password. Characters are hidden, and it "
                        "is kept only while this window is open."
                    ),
                    **standard_buttons(dialog, ok="Connect to the DAV account.",
                                       cancel="Open nothing."),
                },
                "This account has no saved password. Enter it to connect this time; save it "
                "in Preferences > Manage DAV account if you want to.",
                title="DAV Password Help",
            )
            if dialog.ShowModal() != wx.ID_OK:
                return
            password = dialog.GetValue()
    if not password:
        return
    default_url = (default["url"] if default and default["account_id"] == account["id"] else "")
    with DAVCalendarDialog(parent, account, password, contacts=contacts,
                           default_url=default_url) as dialog:
        password = ""
        dialog.ShowModal()


def open_dav_calendar(parent, data_dir):
    _open_dav(parent, data_dir)


def open_dav_contacts(parent, data_dir):
    _open_dav(parent, data_dir, contacts=True)
