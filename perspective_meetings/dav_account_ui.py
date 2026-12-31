"""Account management for Fastmail and user-configured DAV servers."""

import wx
import wx.lib.scrolledpanel

from .context_help import bind_context_help, standard_buttons
from .dav_account import DAVAccountError, DAVAccountStore
from .dav_policy import FASTMAIL_CALDAV, FASTMAIL_CARDDAV


def account_label(account):
    return f"{account['display_name']} — {account['username']} ({account['id'][-6:]})"


class DAVAccountEditDialog(wx.Dialog):
    def __init__(self, parent, store, account=None):
        super().__init__(parent, title="Edit DAV Account" if account else "New DAV Account",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.store = store
        self.saved = account
        data = account or {}
        self.account_id = None
        root = wx.BoxSizer(wx.VERTICAL)
        note = wx.StaticText(
            self, label="Use an app password where supported. Saved passwords are protected "
                        "for this Windows user on this PC. Live server compatibility is unverified.")
        note.Wrap(self.FromDIP(480))
        root.Add(note, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Account &name:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.name = wx.TextCtrl(self, value=data.get("display_name", ""))
        root.Add(self.name, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="&Provider:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.provider = wx.Choice(self, choices=["Fastmail", "Custom DAV servers"])
        self.provider.SetSelection(1 if data.get("provider") == "custom" else 0)
        root.Add(self.provider, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="&Username:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.username = wx.TextCtrl(self, value=data.get("username", ""))
        root.Add(self.username, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Pass&word:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.password = wx.TextCtrl(self, style=wx.TE_PASSWORD)
        root.Add(self.password, 0, wx.ALL | wx.EXPAND, 10)
        self.remember = wx.CheckBox(self, label="&Remember password on this PC")
        self.remember.SetValue(bool(data.get("password")))
        root.Add(self.remember, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        note = wx.StaticText(self, label="Leave the password blank to keep the saved password "
                                         "only when the account and servers are unchanged.")
        note.Wrap(self.FromDIP(480))
        root.Add(note, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label="&CalDAV server URL:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.calendar = wx.TextCtrl(self, value=data.get("calendar_url", FASTMAIL_CALDAV))
        root.Add(self.calendar, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Car&dDAV server URL:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.contacts = wx.TextCtrl(self, value=data.get("contacts_url", FASTMAIL_CARDDAV))
        root.Add(self.contacts, 0, wx.ALL | wx.EXPAND, 10)
        buttons = wx.StdDialogButtonSizer()
        save = wx.Button(self, wx.ID_OK, "Save")
        save.SetDefault()
        buttons.AddButton(save)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(root)
        self.Bind(wx.EVT_CHOICE, self.on_provider, self.provider)
        self.Bind(wx.EVT_BUTTON, self.on_save, save)
        self.on_provider(None)
        bind_context_help(self, {
            self.name: "Enter a name to distinguish this account from others.",
            self.provider: "Choose Fastmail or your own DAV server URLs.",
            self.username: "Enter the username for this account.",
            self.password: "Enter an app password when the provider requires one.",
            self.remember: "Protect the password using Windows user-bound storage.",
            self.calendar: "Enter the HTTPS CalDAV server URL.",
            self.contacts: "Enter the HTTPS CardDAV server URL.",
            save: "Check and save the account. Nothing is sent to the server yet.",
            **standard_buttons(self, cancel="Close without saving changes to the account."),
        }, "Account changes are saved separately from other preferences.", title="DAV Account Help")
        self.name.SetFocus()

    def on_provider(self, _event):
        custom = self.provider.GetSelection() == 1
        self.calendar.Enable(custom)
        self.contacts.Enable(custom)
        if not custom:
            self.calendar.SetValue(FASTMAIL_CALDAV)
            self.contacts.SetValue(FASTMAIL_CARDDAV)

    def on_save(self, _event):
        data = {"display_name": self.name.GetValue().strip(),
                "provider": "custom" if self.provider.GetSelection() == 1 else "fastmail",
                "username": self.username.GetValue().strip(), "password": "",
                "calendar_url": self.calendar.GetValue().strip(),
                "contacts_url": self.contacts.GetValue().strip()}
        if self.saved:
            data["id"] = self.saved["id"]
        password = self.password.GetValue()
        if self.remember.GetValue():
            if not password and self.saved and all(
                    data[key] == self.saved[key]
                    for key in ("provider", "username", "calendar_url", "contacts_url")):
                password = self.saved["password"]
            if not password:
                wx.MessageBox("Enter a password to remember it.", "DAV Account",
                              wx.OK | wx.ICON_ERROR, self)
                self.password.SetFocus()
                return
            data["password"] = password
        try:
            self.account_id = self.store.save_account(data, expected=self.saved)
        except DAVAccountError as exc:
            wx.MessageBox(str(exc), "DAV Account", wx.OK | wx.ICON_ERROR, self)
            return
        finally:
            self.password.Clear()
        self.EndModal(wx.ID_OK)


class DAVAccountDialog(wx.Dialog):
    def __init__(self, parent, data_dir):
        super().__init__(parent, title="DAV Accounts",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.store = DAVAccountStore(data_dir)
        self.accounts = []
        self.defaults = {}
        panel = wx.lib.scrolledpanel.ScrolledPanel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        note = wx.StaticText(panel, label="Manage multiple DAV accounts. Changes save immediately. "
                                        "Default destinations are HTTPS collection URLs; they are "
                                        "not checked against the server here.")
        note.Wrap(self.FromDIP(540))
        root.Add(note, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(panel, label="DAV acc&ounts:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.list = wx.ListBox(panel, size=self.FromDIP((500, 100)))
        root.Add(self.list, 0, wx.ALL | wx.EXPAND, 10)
        actions = wx.BoxSizer(wx.HORIZONTAL)
        self.add = wx.Button(panel, label="&Add...")
        self.edit = wx.Button(panel, label="&Edit...")
        self.remove = wx.Button(panel, label="&Remove...")
        for button in (self.add, self.edit, self.remove):
            actions.Add(button, 0, wx.RIGHT, 5)
        root.Add(actions, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.default_choices = {}
        self.default_urls = {}
        self.default_saves = {}
        for kind, title in (("calendar", "new events"), ("contacts", "new contacts")):
            root.Add(wx.StaticText(panel, label=f"Default account for {title}:"),
                     0, wx.LEFT | wx.RIGHT, 10)
            choice = self.default_choices[kind] = wx.Choice(panel)
            root.Add(choice, 0, wx.ALL | wx.EXPAND, 8)
            root.Add(wx.StaticText(panel, label=f"Default collection URL for {title}:"),
                     0, wx.LEFT | wx.RIGHT, 10)
            url = self.default_urls[kind] = wx.TextCtrl(panel)
            root.Add(url, 0, wx.ALL | wx.EXPAND, 8)
            button = self.default_saves[kind] = wx.Button(panel, label=f"Save default for {title}")
            root.Add(button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
            self.Bind(wx.EVT_CHOICE, lambda _event, key=kind: self.on_default_choice(key), choice)
            self.Bind(wx.EVT_BUTTON, lambda _event, key=kind: self.on_default_save(key), button)
        self.status = wx.TextCtrl(panel, style=wx.TE_READONLY | wx.TE_MULTILINE,
                                  size=self.FromDIP((-1, 45)))
        root.Add(wx.StaticText(panel, label="Account status:"), 0, wx.LEFT | wx.RIGHT, 10)
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 8)
        panel.SetSizer(root)
        panel.SetupScrolling(scroll_x=False)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        outer.Add(self.CreateStdDialogButtonSizer(wx.CLOSE), 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizer(outer)
        display_index = wx.Display.GetFromWindow(self)
        if display_index == wx.NOT_FOUND:
            display_index = 0
        available = wx.Display(display_index).GetClientArea().GetSize()
        desired = self.FromDIP((560, 650))
        self.SetSize((min(desired.width, available.width), min(desired.height, available.height)))
        self.SetMinSize(self.FromDIP((360, 300)))
        self.Bind(wx.EVT_LISTBOX, self.on_select, self.list)
        self.Bind(wx.EVT_BUTTON, self.on_add, self.add)
        self.Bind(wx.EVT_BUTTON, self.on_edit, self.edit)
        self.Bind(wx.EVT_BUTTON, self.on_remove, self.remove)
        self.Bind(wx.EVT_BUTTON, lambda _event: self.EndModal(wx.ID_CLOSE), id=wx.ID_CLOSE)
        bind_context_help(self, {
            self.list: "Choose a DAV account to edit or remove.",
            self.add: "Add another account, including another account at the same provider.",
            self.edit: "Edit the selected account without displaying its saved password.",
            self.remove: "Remove the account, its saved password and any defaults using it.",
            self.default_choices["calendar"]: "Choose the default account for new events.",
            self.default_urls["calendar"]: "Enter that account's calendar collection URL.",
            self.default_saves["calendar"]: "Save or clear the default event destination.",
            self.default_choices["contacts"]: "Choose the default account for new contacts.",
            self.default_urls["contacts"]: "Enter that account's address book collection URL.",
            self.default_saves["contacts"]: "Save or clear the default contact destination.",
            self.status: "Read account management status.",
            **standard_buttons(self, close="Close the DAV accounts window. Account changes "
                                           "are already saved."),
        }, "Default URLs must be on the selected server origin and are not verified here. "
           "Some parts of the app may not use these defaults yet.", title="DAV Accounts Help")
        self._reload()
        (self.list if self.list.IsEnabled() else self.status).SetFocus()

    def _reload(self, selected_id=None):
        try:
            accounts = self.store.list_accounts()
            defaults = {kind: self.store.get_default(kind) for kind in ("calendar", "contacts")}
        except DAVAccountError as exc:
            self.status.SetValue(str(exc))
            for control in (self.list, self.add, self.edit, self.remove,
                            *self.default_choices.values(), *self.default_urls.values(),
                            *self.default_saves.values()):
                control.Enable(False)
            return
        self.accounts, self.defaults = accounts, defaults
        labels = [f"{i + 1}. {account_label(account)}" for i, account in enumerate(accounts)]
        self.list.Set(labels)
        index = next((i for i, item in enumerate(accounts) if item["id"] == selected_id), -1)
        if index < 0 and accounts:
            index = 0
        self.list.SetSelection(index)
        for kind in ("calendar", "contacts"):
            self.default_choices[kind].Set(["No default"] + labels)
            default = defaults[kind]
            default_index = next((i + 1 for i, item in enumerate(accounts)
                                  if default and item["id"] == default["account_id"]), 0)
            self.default_choices[kind].SetSelection(default_index)
            self.default_urls[kind].SetValue(default["url"] if default else "")
            self.default_urls[kind].Enable(default_index > 0)
        self.add.Enable()
        self.list.Enable()
        self.on_select(None)
        self.status.SetValue(f"{len(accounts)} DAV account(s). Changes save immediately.")

    def on_select(self, _event):
        selected = self.list.GetSelection() != wx.NOT_FOUND
        self.edit.Enable(selected)
        self.remove.Enable(selected)

    def _selected_id(self):
        index = self.list.GetSelection()
        return self.accounts[index]["id"] if 0 <= index < len(self.accounts) else None

    def on_add(self, _event):
        with DAVAccountEditDialog(self, self.store) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self._reload(dialog.account_id)

    def on_edit(self, _event):
        account_id = self._selected_id()
        if not account_id:
            return
        try:
            account = self.store.get_account(account_id)
        except DAVAccountError as exc:
            self.status.SetValue(str(exc))
            return
        with DAVAccountEditDialog(self, self.store, account) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self._reload(dialog.account_id)

    def on_remove(self, _event):
        account_id = self._selected_id()
        if not account_id:
            return
        if wx.MessageBox("Remove this account, its saved password and any defaults using it?",
                         "Remove DAV Account", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                         self) != wx.YES:
            return
        try:
            self.store.remove_account(account_id)
        except DAVAccountError as exc:
            self.status.SetValue(str(exc))
            return
        self._reload()

    def on_default_choice(self, kind):
        index = self.default_choices[kind].GetSelection()
        selected_id = self.accounts[index - 1]["id"] if index > 0 else None
        default = self.defaults[kind]
        self.default_urls[kind].SetValue(
            default["url"] if default and selected_id == default["account_id"] else "")
        self.default_urls[kind].Enable(index > 0)

    def on_default_save(self, kind):
        index = self.default_choices[kind].GetSelection()
        account_id = self.accounts[index - 1]["id"] if index > 0 else None
        url = self.default_urls[kind].GetValue().strip() if account_id else ""
        try:
            self.store.set_default(kind, account_id, url)
        except DAVAccountError as exc:
            self.status.SetValue(str(exc))
            self.status.SetFocus()
            return
        self.defaults[kind] = {"account_id": account_id, "url": url} if account_id else None
        self.default_urls[kind].SetValue(url)
        self.status.SetValue(f"Default {kind} destination saved.")
