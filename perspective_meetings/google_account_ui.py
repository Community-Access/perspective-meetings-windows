"""Settings for a shared Google account and its local permissions."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import wx
import wx.lib.scrolledpanel

from .context_help import bind_context_help
from .google_auth import SCOPE_NOTICE, GoogleAuthError
from .google_privacy import COMMON, CONTACTS

_CALENDAR_SHARED = (
    "The standalone Calendar feature holds event details in memory and does not sync a local "
    "calendar. The combined agenda can save pending write identifiers and versions with "
    "Windows user protection. Other pairing and sync features, when available, "
    "can cache Google event details, including private links, unencrypted on this device. "
    "Calendar writes require separate review and confirmation."
)
_GRANTS = (
    ("calendar_read", "Calendar read", _CALENDAR_SHARED),
    ("calendar_write", "Calendar write", SCOPE_NOTICE + "\n\n" + _CALENDAR_SHARED
     + " Google event changes can affect shared calendars and guests; Google may send "
       "notifications even when disabled."),
    ("contacts", "Contacts", CONTACTS),
)
_COMBINED_NOTICE = (
    SCOPE_NOTICE + "\n\n" + _CALENDAR_SHARED
    + " Google event changes can affect shared calendars and guests; Google may send "
      "notifications even when disabled.\n\n" + CONTACTS
    + "\n\nOne Google sign-in requests all Calendar and Contacts permissions together. "
      "Disconnecting an individual feature removes its local grant, but other features "
      "may retain a shared token that still has all of these Google permissions."
)
_LEGACY_TOKEN_FILES = (
    "google-beta-tokens.dat",
    "google-contacts-tokens.dat",
)


def _remove_legacy_tokens(data_dir):
    failed = []
    for name in _LEGACY_TOKEN_FILES:
        try:
            (data_dir / name).unlink(missing_ok=True)
        except OSError:
            failed.append(name)
    return failed


class GoogleConsentDialog(wx.Dialog):
    """Present the complete disclosure before requesting Google authorization."""

    def __init__(self, parent):
        super().__init__(parent, title="Google data-use and permission consent",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Review the Google privacy and permission details:"),
                 0, wx.ALL | wx.EXPAND, 8)
        self.details = wx.TextCtrl(self, value=_COMBINED_NOTICE + COMMON,
                                   style=wx.TE_READONLY | wx.TE_MULTILINE)
        root.Add(self.details, 1, wx.ALL | wx.EXPAND, 8)
        buttons = wx.StdDialogButtonSizer()
        self.yes_button = wx.Button(self, wx.ID_ANY, "&Yes")
        self.no_button = wx.Button(self, wx.ID_NO, "&No")
        buttons.SetAffirmativeButton(self.yes_button)
        buttons.SetNegativeButton(self.no_button)
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((680, 460)))
        self.SetMinSize(self.FromDIP((400, 250)))
        self.SetAffirmativeId(wx.ID_NO)
        self.SetEscapeId(wx.ID_NO)
        self.no_button.SetDefault()
        self.Bind(wx.EVT_INIT_DIALOG, self._on_init)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.Bind(wx.EVT_BUTTON, lambda _event: self.EndModal(wx.ID_YES), self.yes_button)
        self.Bind(wx.EVT_BUTTON, lambda _event: self.EndModal(wx.ID_NO), self.no_button)
        bind_context_help(self, {
            self.details: "The full disclosure: what Google will let Perspective Meetings "
                          "read and change, and what is stored on this PC. Read it line by "
                          "line before answering.",
            self.yes_button: "Agree to this data use and these permissions, and continue to "
                             "Google sign-in in your browser.",
            self.no_button: "Do not agree. Nothing is requested from Google. This is the "
                            "default button, and Escape does the same.",
        }, "Asks whether you agree to Google's permissions and this app's data use before "
           "signing in.", title="Google Consent Help")
        self.details.SetFocus()

    def _on_init(self, event):
        event.Skip()
        self.no_button.SetDefault()
        self.details.SetFocus()

    def _on_close(self, event):
        if self.IsModal():
            self.EndModal(wx.ID_NO)
        else:
            event.Skip()


def _confirm_google_consent(parent):
    with GoogleConsentDialog(parent) as dialog:
        return dialog.ShowModal() == wx.ID_YES


class GoogleAccountDialog(wx.Dialog):
    def __init__(self, parent, data_dir, *, account=None, allow_authorize=True):
        super().__init__(parent, title="Google Account",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        if account is None:
            from .google_shared_account import SharedGoogleAccount

            account = SharedGoogleAccount(data_dir)
        self.account = account
        self.allow_authorize = allow_authorize
        self.data_dir = Path(data_dir)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="google-account")
        self._cancel = Event()
        self._future = self._action = None
        self._closed = False
        self._timer = wx.Timer(self)
        self._grants = None
        self._connected = False
        self._pending_message = ""
        self._initial_refresh = True

        panel = wx.lib.scrolledpanel.ScrolledPanel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        notice_text = ("Connect or reconnect a Google account to authorize Calendar read and "
                       "write and Contacts together. Choose the same Google identity in your "
                       "browser. Saved desktop credentials are reused when reconnecting. "
                       "Account changes are saved immediately.")
        if not allow_authorize:
            notice_text += (" Select 'Enable Google integrations' in Preferences and restart to authorize "
                            "Google access. You can still remove saved access here.")
        notice = wx.StaticText(panel, label=notice_text)
        notice.Wrap(self.FromDIP(480))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(panel, label="Desktop OAuth client &ID:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.client_id = wx.TextCtrl(panel)
        root.Add(self.client_id, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(panel, label="Desktop OAuth client &secret:"), 0,
                 wx.LEFT | wx.RIGHT, 8)
        self.client_secret = wx.TextCtrl(panel, style=wx.TE_PASSWORD)
        root.Add(self.client_secret, 0, wx.ALL | wx.EXPAND, 8)
        self.grant_labels = {}
        self.disconnect_buttons = {}
        self.authorize_button = wx.Button(panel, label="Connect Google account...")
        root.Add(self.authorize_button, 0, wx.ALL, 8)
        for kind, label, _notice in _GRANTS:
            self.grant_labels[kind] = wx.StaticText(panel, label=f"{label}: status unavailable")
            root.Add(self.grant_labels[kind], 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
            row = wx.BoxSizer(wx.HORIZONTAL)
            disconnect = wx.Button(panel, label=f"Disconnect {label}...")
            self.disconnect_buttons[kind] = disconnect
            row.Add(disconnect)
            root.Add(row, 0, wx.ALL, 8)
            disconnect.Bind(wx.EVT_BUTTON, lambda event, k=kind: self.on_disconnect(k))
        self.cancel_button = wx.Button(panel, label="Cancel sign-in")
        self.refresh_button = wx.Button(panel, label="Refresh account status")
        self.remove_button = wx.Button(panel, label="Remove Google account...")
        self.legacy_button = wx.Button(panel, label="Remove legacy Calendar and Contacts tokens...")
        root.Add(self.cancel_button, 0, wx.ALL, 8)
        root.Add(self.refresh_button, 0, wx.ALL, 8)
        root.Add(self.remove_button, 0, wx.ALL, 8)
        root.Add(self.legacy_button, 0, wx.ALL, 8)
        root.Add(wx.StaticText(panel, label="Account status:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.status = wx.TextCtrl(panel, style=wx.TE_READONLY | wx.TE_MULTILINE,
                                  size=self.FromDIP((-1, 140)))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 8)
        self.close_button = wx.Button(panel, wx.ID_CANCEL, "Close")
        root.Add(self.close_button, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        panel.SetSizer(root)
        panel.SetupScrolling(scroll_x=False)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(outer)
        self.SetSize(self.FromDIP((600, 700)))
        self.SetMinSize(self.FromDIP((420, 350)))
        self.Bind(wx.EVT_TIMER, self._on_timer, self._timer)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self._window_id = self.GetId()
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)
        self.cancel_button.Bind(wx.EVT_BUTTON, self.on_cancel)
        self.authorize_button.Bind(wx.EVT_BUTTON, self.on_authorize)
        self.refresh_button.Bind(wx.EVT_BUTTON, self.on_refresh)
        self.remove_button.Bind(wx.EVT_BUTTON, self.on_remove)
        self.legacy_button.Bind(wx.EVT_BUTTON, self.on_remove_legacy)
        self.close_button.Bind(wx.EVT_BUTTON, self.on_close)
        bind_context_help(self, {
            self.client_id: "Enter the Google Desktop OAuth client ID.",
            self.client_secret: "Enter the client secret. It is masked and saved with the "
                                "account using Windows user-bound protection.",
            self.cancel_button: "Request cancellation of the current sign-in.",
            self.refresh_button: "Reload account and permission status without contacting Google.",
            self.remove_button: "Remove the locally saved Google account and all its grants.",
            self.legacy_button: "Remove only the old Calendar and Contacts token files after confirmation.",
            self.status: "Read the result of the last account operation.",
            self.close_button: "Close account settings.",
            self.authorize_button: "Review and authorize Calendar and Contacts together. "
                                   "Sign-in opens your browser.",
            **{self.disconnect_buttons[kind]: f"Remove the local {label} grant without "
               "revoking permission at Google." for kind, label, _ in _GRANTS},
        }, "Manage Google account permissions. Sign-in opens your browser.",
            title="Google Account Help")
        self._start("refresh", self.account.status)

    def _refresh_status(self, state):
        try:
            grants = state["grants"]
            if not isinstance(state["connected"], bool) or any(
                not isinstance(grants[kind], bool) for kind, _, _ in _GRANTS
            ):
                raise ValueError("Invalid account status")
            self._grants = {kind: grants[kind] for kind, _, _ in _GRANTS}
        except (ValueError, KeyError, TypeError):
            self._grants = None
            self._connected = False
            self.status.SetValue("Could not read the Google account status. "
                                 "Check access to the app data folder.")
        else:
            self._connected = state["connected"]
            summary = "\n".join(
                f"{label}: {'authorized' if self._grants[kind] else 'not authorized'}"
                for kind, label, _ in _GRANTS
            )
            self.status.SetValue(("A Google account is saved." if state["connected"]
                                  else "No Google account is saved.") + "\n" + summary)
        for kind, label, _ in _GRANTS:
            state_text = ("unavailable" if self._grants is None else
                          "authorized" if self._grants[kind] else "not authorized")
            self.grant_labels[kind].SetLabel(f"{label}: {state_text}")
        self._enable()

    def _enable(self):
        idle = self._future is None
        self.client_id.Enable(idle and self.allow_authorize and self._grants is not None
                              and not self._connected)
        self.client_secret.Enable(idle and self.allow_authorize and self._grants is not None
                                  and not self._connected)
        self.authorize_button.Enable(idle and self.allow_authorize and self._grants is not None)
        for kind, _, _ in _GRANTS:
            self.disconnect_buttons[kind].Enable(
                idle and self._grants is not None and self._grants[kind])
        self.remove_button.Enable(idle)
        self.legacy_button.Enable(idle)
        self.refresh_button.Enable(idle)
        self.cancel_button.Enable(not idle and self._action == "authorize"
                                  and not self._cancel.is_set())
        self.close_button.Enable(idle)

    def _start(self, action, function, *args, **kwargs):
        if self._closed or self._future is not None:
            return
        self._cancel.clear()
        try:
            self._future = self._executor.submit(function, *args, **kwargs)
        except RuntimeError:
            self.status.SetValue("Could not start the account operation.")
            return
        self._action = action
        self.status.SetValue("Working. Please wait before closing.")
        self._enable()
        self._timer.Start(100)

    def on_authorize(self, _event):
        if self._future is not None or self._grants is None or not self.allow_authorize:
            return
        client_id = None if self._connected else self.client_id.GetValue().strip()
        secret = None if self._connected else self.client_secret.GetValue().strip()
        if not self._connected and (not client_id or not secret):
            self.status.SetValue("Enter your desktop OAuth client ID and secret.")
            return
        if not _confirm_google_consent(self):
            return
        self.client_secret.ChangeValue("")
        self._start("authorize", self.account.authorize_all, client_id, secret,
                    consent=True, cancel_event=self._cancel)

    def on_cancel(self, _event):
        if self._action == "authorize" and self._future is not None:
            self._cancel.set()
            self.status.SetValue("Cancellation requested. Waiting for sign-in to finish.")
            self._enable()

    def on_refresh(self, _event):
        self._start("refresh", self.account.status)

    def on_disconnect(self, kind):
        if self._future is not None or self._grants is None or not self._grants[kind]:
            return
        label = next(label for key, label, _ in _GRANTS if key == kind)
        if wx.MessageBox(f"Remove the local {label} grant? Other features may retain a shared "
                         "token with this permission. This does not revoke permission "
                         "in your Google account or delete Google data.",
                         "Disconnect Google permission",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) == wx.YES:
            self._start("disconnect", self.account.disconnect, kind)

    def on_remove(self, _event):
        if self._future is not None:
            return
        if wx.MessageBox("Remove the saved Google account and all its local permission grants? "
                         "This does not delete Google data or revoke permissions at Google. "
                         "Legacy token files remain unless removed separately. Pending calendar "
                         "writes must be resolved first.",
                         "Remove Google account",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) == wx.YES:
            self._start("remove", self.account.remove)

    def on_remove_legacy(self, _event):
        if self._future is not None:
            return
        if wx.MessageBox(
            "Remove these legacy Calendar and Contacts token files from the app data folder?\n\n"
            + "\n".join(_LEGACY_TOKEN_FILES)
            + "\n\nThis does not revoke permissions at Google. The agenda account, pending "
              "writes, old sync files, google-browser-tokens.dat, and the "
              "google-browser.sqlite3 database remain unchanged.",
            "Remove legacy Google tokens",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) == wx.YES:
            self._start("legacy", _remove_legacy_tokens, self.data_dir)

    def _on_timer(self, _event):
        if self._future is None or not self._future.done():
            return
        self._timer.Stop()
        future, action = self._future, self._action
        self._future = self._action = None
        error = future.exception() if not future.cancelled() else RuntimeError("cancelled")
        if action == "refresh":
            self._refresh_status(None if error else future.result())
            if isinstance(error, GoogleAuthError):
                self.status.SetValue(str(error) or "Could not read the Google account status.")
            elif error and not isinstance(error, (OSError, ValueError, KeyError, TypeError)):
                self.status.SetValue("An unexpected error occurred while reading account status.")
            if self._pending_message:
                self.status.SetValue(self._pending_message + "\n" + self.status.GetValue())
                self._pending_message = ""
            if self._connected:
                self.client_id.ChangeValue("")
                self.client_secret.ChangeValue("")
            if self._initial_refresh and self._grants is not None and self.allow_authorize:
                focus = (self.authorize_button if self._connected
                         else self.client_id)
                focus.SetFocus()
            else:
                self.status.SetFocus()
            self._initial_refresh = False
            return
        if error:
            if isinstance(error, GoogleAuthError):
                message = str(error) or "Google account operation failed."
                if action == "remove":
                    message += " Resolve any pending calendar write before removing the account."
            elif not isinstance(error, (OSError, ValueError, KeyError, TypeError)):
                message = "An unexpected error occurred during the Google account operation."
            elif action == "remove":
                message = ("Could not remove the Google account. Resolve any pending calendar "
                           "write first and check access to the app data folder.")
            else:
                message = ("Google account operation failed or was cancelled. Check your "
                           "connection, permissions, and access to the app data folder.")
        else:
            result = future.result()
            if action == "legacy":
                if result:
                    message = ("Could not remove these legacy token files: "
                               + ", ".join(result) + ". Check access to the app data folder.")
                else:
                    message = ("Legacy token files removed or already absent. "
                               "Other Google files were not changed.")
            elif action == "authorize":
                message = "Authorization completed. Current permission status:"
            else:
                message = ("Account operation completed. Google permissions are not revoked by "
                           "removing local grants.")
        self._pending_message = message
        self._start("refresh", self.account.status)
        if self._future is None:
            self._refresh_status(None)
            self.status.SetValue(message + "\n" + self.status.GetValue())
            self._pending_message = ""

    def _shutdown(self):
        if not self._closed:
            self._closed = True
            self._cancel.set()
            self._timer.Stop()
            self.client_secret.ChangeValue("")
            self._executor.shutdown(wait=False, cancel_futures=True)

    def _on_destroy(self, event):
        # Destroy() of a top-level window is deferred to idle time; wx then sends the
        # destroy event with a new wrapper object, so "is self" alone misses it.
        if event.GetEventObject() is self or event.GetId() == getattr(self, "_window_id", None):
            self._shutdown()
        event.Skip()

    def Destroy(self):
        # Stop the timer and the background work before wx deletes the window later.
        self._shutdown()
        return super().Destroy()

    def on_close(self, event):
        if self._future is not None:
            if event is not None and hasattr(event, "CanVeto") and event.CanVeto():
                event.Veto()
            return
        self._shutdown()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Destroy()


def open_google_account_settings(parent, data_dir, *, allow_authorize=True):
    with GoogleAccountDialog(parent, data_dir, allow_authorize=allow_authorize) as dialog:
        dialog.ShowModal()
