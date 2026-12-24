"""Settings for the optional iCloud account."""

from concurrent.futures import ThreadPoolExecutor
from zoneinfo import available_timezones

import wx

from . import icloud_calendar
from .context_help import bind_context_help
from .icloud_account import ICloudAccountError, ICloudAccountStore
from .icloud_setup import open_icloud_setup
from .timezone_picker import bind_timezone_filter


class ICloudAccountDialog(wx.Dialog):
    def __init__(self, parent, data_dir):
        super().__init__(parent, title="iCloud Account",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.store = ICloudAccountStore(data_dir)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="icloud-settings")
        self.future = None
        self.timer = wx.Timer(self)
        self._closed = False
        try:
            self.saved = self.store.load()
            self.storage_error = ""
        except ICloudAccountError as exc:
            self.saved = None
            self.storage_error = str(exc)
        root = wx.BoxSizer(wx.VERTICAL)
        note = wx.StaticText(
            self, label="Save your Apple Account email and optionally your app-specific password. "
                        "A saved password is protected for this Windows user on this PC. "
                        "Portable copies store it in their data folder."
        )
        note.Wrap(self.FromDIP(480))
        root.Add(note, 0, wx.ALL | wx.EXPAND, 10)
        self.error = None
        if self.storage_error:
            self.error = wx.TextCtrl(self, value=self.storage_error,
                                     style=wx.TE_READONLY | wx.TE_MULTILINE,
                                     size=self.FromDIP((480, 70)))
            root.Add(self.error, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Apple Account &email:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.email = wx.TextCtrl(self, value=self.saved["email"] if self.saved else "")
        root.Add(self.email, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="App-specific &password (optional):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.password = wx.TextCtrl(self, style=wx.TE_PASSWORD)
        root.Add(self.password, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Leave the password blank to keep an existing saved "
                                           "password for the same account."),
                 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.remember = wx.CheckBox(self, label="&Remember the app-specific password")
        self.remember.SetValue(bool(self.saved and self.saved["password"]))
        root.Add(self.remember, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label="Default iCloud &calendar:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.calendar_choice = wx.Choice(self)
        self.calendar_choices = [tuple(item) for item in (self.saved or {}).get("calendars", [])]
        self.calendar_account = self.saved["email"] if self.saved else ""
        default = self.saved.get("default_calendar", "") if self.saved else ""
        if default and all(url != default for url, _ in self.calendar_choices):
            self.calendar_choices.append((default, "Saved default calendar"))
        self._set_calendars(self.calendar_choices, default)
        root.Add(self.calendar_choice, 0, wx.ALL | wx.EXPAND, 10)
        self.find_calendars = wx.Button(self, label="Find iCloud calendars")
        root.Add(self.find_calendars, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(wx.StaticText(self, label="Calendar discovery status:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.calendar_status = wx.TextCtrl(self, value="Find calendars to choose a default.",
                                          style=wx.TE_READONLY | wx.TE_MULTILINE,
                                          size=self.FromDIP((-1, 50)))
        root.Add(self.calendar_status, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Default iCloud time &zone:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.timezone = wx.ComboBox(self, value=(self.saved or {}).get("default_timezone", "UTC"),
                                   choices=sorted(available_timezones()), style=wx.CB_DROPDOWN)
        bind_timezone_filter(self.timezone, available_timezones())
        root.Add(self.timezone, 0, wx.ALL | wx.EXPAND, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        setup = wx.Button(self, label="How to get an app-specific password...")
        forget = self.forget = wx.Button(self, label="Remove saved account...")
        row.Add(setup, 0, wx.RIGHT, 8)
        row.Add(forget)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        buttons = wx.StdDialogButtonSizer()
        self.save = wx.Button(self, wx.ID_OK, "Save")
        self.save.SetDefault()
        buttons.AddButton(self.save)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizerAndFit(root)
        self.Bind(wx.EVT_BUTTON, self.on_save, self.save)
        self.Bind(wx.EVT_BUTTON, self.on_forget, forget)
        self.Bind(wx.EVT_BUTTON, self.on_find_calendars, self.find_calendars)
        self.Bind(wx.EVT_BUTTON, lambda _event: open_icloud_setup(self), setup)
        self.Bind(wx.EVT_TIMER, self._finish_calendars, self.timer)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)
        bind_context_help(self, {
            self.email: "The Apple Account email used to connect to iCloud.",
            self.password: "An app-specific password, not your main Apple Account password.",
            self.remember: "Save the app-specific password using Windows user-bound protection. "
                           "Clear this option to remove a previously saved password.",
            self.calendar_choice: "Choose the default calendar for new iCloud events, "
                                  "or choose no default to select one each time.",
            self.find_calendars: "Connect using the entered or saved account credentials "
                                 "to list calendars without saving changes.",
            self.calendar_status: "Read the status of calendar discovery.",
            self.timezone: "Choose the default IANA time zone for new iCloud events.",
            self.error: "Why the saved account could not be read. Remove saved account "
                        "clears it so you can enter the details again.",
            setup: "Show the steps for creating an Apple app-specific password, with a "
                   "button that opens Apple's website. Nothing here changes.",
            forget: "Remove the saved email, password and calendar choices from this PC "
                    "after a confirmation. Your iCloud account itself is not changed.",
            self.save: "Save these account settings. The password is saved only if Remember "
                       "is checked.",
            self.FindWindow(wx.ID_CANCEL): "Close without saving changes made in this window.",
        }, "Configure the optional iCloud account. Saving a password is optional.",
            title="iCloud Account Help")
        self._set_storage_enabled(not self.storage_error)
        (forget if self.storage_error else self.email).SetFocus()

    def _set_storage_enabled(self, enabled):
        for control in (self.email, self.password, self.remember, self.save,
                        self.calendar_choice, self.find_calendars, self.timezone):
            control.Enable(enabled)

    def _set_calendars(self, calendars, selected):
        self.calendar_choices = list(calendars)
        counts = {}
        for _, name in self.calendar_choices:
            counts[name] = counts.get(name, 0) + 1
        seen = {}
        labels = ["No default; choose each time"]
        for _, name in self.calendar_choices:
            seen[name] = seen.get(name, 0) + 1
            labels.append(f"{name} ({seen[name]})" if counts[name] > 1 else name)
        self.calendar_choice.Set(labels)
        index = next((i + 1 for i, (url, _) in enumerate(self.calendar_choices)
                      if url == selected), 0)
        self.calendar_choice.SetSelection(index)

    def on_find_calendars(self, _event):
        email = self.email.GetValue().strip()
        password = self.password.GetValue()
        if not password and self.saved and email.casefold() == self.saved["email"].casefold():
            password = self.saved["password"]
        if not email or not password:
            wx.MessageBox("Enter an account email and app-specific password to find calendars.",
                          "iCloud Account", wx.OK | wx.ICON_INFORMATION, self)
            return

        def find():
            client, _, calendars = icloud_calendar.connect(email, password)
            try:
                return [(str(calendar.url), str(calendar.name or "(Unnamed calendar)"))
                        for calendar in calendars]
            finally:
                client.close()

        index = self.calendar_choice.GetSelection()
        self.finding_selected = (self.calendar_choices[index - 1][0]
                                 if index > 0 and email.casefold() == self.calendar_account.casefold()
                                 else "")
        self.finding_calendar_account = email
        self.future = self.executor.submit(find)
        self._set_storage_enabled(False)
        self.forget.Enable(False)
        self.calendar_status.SetValue("Finding iCloud calendars. Please wait.")
        self.calendar_status.SetFocus()
        self.timer.Start(100)

    def _finish_calendars(self, _event):
        if self.future is None or not self.future.done():
            return
        self.timer.Stop()
        future, self.future = self.future, None
        try:
            calendars = future.result()
        except icloud_calendar.ICloudError as exc:
            self.calendar_status.SetValue(str(exc))
        except Exception:
            self.calendar_status.SetValue("Could not find iCloud calendars. Check the connection.")
        else:
            selected = self.finding_selected
            self.calendar_account = self.finding_calendar_account
            missing = selected and all(url != selected for url, _ in calendars)
            if missing:
                calendars.append((selected, "Saved default calendar (unavailable)"))
            self._set_calendars(calendars, selected)
            if missing:
                self.calendar_status.SetValue("The saved default was not found. Choose a calendar.")
            else:
                self.calendar_status.SetValue(f"Found {len(calendars)} iCloud calendars.")
        self._set_storage_enabled(True)
        self.forget.Enable(True)
        self.calendar_status.SetFocus()

    def _on_destroy(self, event):
        if event.GetEventObject() is self:
            self._shutdown()
        event.Skip()

    def _shutdown(self):
        if not self._closed:
            self._closed = True
            self.timer.Stop()
            self.executor.shutdown(wait=False, cancel_futures=True)

    def Destroy(self):
        self._shutdown()
        return super().Destroy()

    def on_save(self, _event):
        email = self.email.GetValue().strip()
        password = self.password.GetValue()
        if self.remember.GetValue():
            if not password and self.saved and email == self.saved["email"]:
                password = self.saved["password"]
            if not password:
                wx.MessageBox("Enter an app-specific password to remember it.",
                              "iCloud Account", wx.OK | wx.ICON_ERROR, self)
                self.password.SetFocus()
                return
        else:
            password = ""
        index = self.calendar_choice.GetSelection()
        default = (self.calendar_choices[index - 1][0]
                   if index > 0 and email.casefold() == self.calendar_account.casefold() else "")
        calendars = ([[url, name] for url, name in self.calendar_choices]
                     if email.casefold() == self.calendar_account.casefold()
                     and self.calendar_choices else None)
        try:
            self.store.save(email, password, default, calendars, self.timezone.GetValue().strip())
        except ICloudAccountError as exc:
            wx.MessageBox(str(exc), "iCloud Account", wx.OK | wx.ICON_ERROR, self)
            return
        finally:
            self.password.Clear()
            password = ""
        self.EndModal(wx.ID_OK)

    def on_forget(self, _event):
        if wx.MessageBox("Remove the saved iCloud account from this computer?",
                         "Remove iCloud Account",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
            return
        try:
            self.store.clear()
        except ICloudAccountError as exc:
            wx.MessageBox(str(exc), "iCloud Account", wx.OK | wx.ICON_ERROR, self)
            return
        self.saved = None
        self.calendar_account = ""
        self._set_calendars([], "")
        self.storage_error = ""
        self._set_storage_enabled(True)
        if self.error is not None:
            self.error.SetValue("Saved account removed. Enter account details.")
        self.email.Clear()
        self.password.Clear()
        self.remember.SetValue(False)
        self.email.SetFocus()


def open_icloud_account_settings(parent, data_dir):
    with ICloudAccountDialog(parent, data_dir) as dialog:
        dialog.ShowModal()
