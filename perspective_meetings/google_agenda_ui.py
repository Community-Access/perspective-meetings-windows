"""Explicit Google combined-agenda connection management.

Call open_google_agenda_settings(parent, data_dir). Account authorization is
managed separately. Calendar discovery only starts on explicit request.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import wx

from .context_help import bind_context_help
from .google_agenda import (
    GoogleAgenda,
    GoogleAgendaError,
    enroll_shared_google,
)
from .google_auth import GoogleAuthError
from .google_calendar import GoogleCalendarError
from .google_privacy import PRIVACY_URL

_WRITABLE = frozenset({"owner", "writer", "writerWithoutPrivateAccess"})
_NOTICE = (
    "Use the selected shared Google account for the combined agenda. Manage the "
    "account and grant calendar permissions in Google account settings first. "
    "Choose an access mode, then list and confirm a calendar. Nothing is saved "
    "until you confirm. Windows protects saved credentials, including the desktop "
    "client secret. A pending write's event identifier and version may be saved "
    "to prevent unsafe retries. Google permissions apply across calendars; changes "
    "can affect guests and send notifications. Disconnecting here does not revoke Google permission. "
    "Privacy Policy: " + PRIVACY_URL + " F1 provides help."
)
_PENDING_ERRORS = frozenset({
    "Review the pending Google write before replacing this connection.",
    "Review the pending Google write before disconnecting.",
    "This connection already exists. Confirm replacing it.",
    "Choose a writable calendar or connect with read-only access.",
    "The shared Google account or permission changed. Choose a calendar again.",
    "The shared Google account or permission changed. Select the calendar again.",
    "Select the shared Google account and calendar again to use this legacy connection.",
})


def _calendar_text(value):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())[:200]


class GoogleAgendaDialog(wx.Dialog):
    """Manage a single saved account without running blocking work on the UI thread."""

    def __init__(self, parent, data_dir, *, enabled=None):
        super().__init__(parent, title="Google combined agenda",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.path = Path(data_dir) / "google-agenda-account.dat"
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="google-agenda")
        self._cancel = Event()
        self._timer = wx.Timer(self)
        self._future = self._action = None
        self._closed = False
        self._enrollment = None
        self._calendars = ()
        self._write_access = False
        self._enabled = enabled or (lambda: True)

        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(self, label=_NOTICE)
        notice.Wrap(self.FromDIP(680))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Account: selected shared Google account"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.mode = wx.RadioBox(self, label="Google access", choices=[
            "Read-only", "Read and change events"], majorDimension=1, style=wx.RA_SPECIFY_COLS)
        root.Add(self.mode, 0, wx.ALL | wx.EXPAND, 8)
        self.connect_button = wx.Button(self, label="&List calendars")
        root.Add(self.connect_button, 0, wx.ALL, 8)
        root.Add(wx.StaticText(self, label="&Calendar (access level shown):"),
                 0, wx.LEFT | wx.RIGHT, 10)
        self.calendar_choice = wx.Choice(self)
        root.Add(self.calendar_choice, 0, wx.ALL | wx.EXPAND, 8)
        self.save_button = wx.Button(self, label="&Save selected calendar...")
        root.Add(self.save_button, 0, wx.ALL, 8)
        self.view_button = wx.Button(self, label="&View saved connection")
        root.Add(self.view_button, 0, wx.ALL, 8)
        self.disconnect_button = wx.Button(self, label="&Disconnect...")
        root.Add(self.disconnect_button, 0, wx.ALL, 8)
        self.status = wx.StaticText(self, label="No operation started.")
        self.status.SetMinSize(self.FromDIP((600, 48)))
        self.status.Wrap(self.FromDIP(680))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 10)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.cancel_button = wx.Button(self, label="Cancel calendar listing")
        self.close_button = wx.Button(self, wx.ID_CANCEL, label="&Close")
        buttons.Add(self.cancel_button, 0, wx.RIGHT, 8)
        buttons.Add(self.close_button)
        root.Add(buttons, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((650, 650)))
        self.Bind(wx.EVT_TIMER, self._on_timer, self._timer)
        self.Bind(wx.EVT_BUTTON, self.on_connect, self.connect_button)
        self.Bind(wx.EVT_BUTTON, self.on_save, self.save_button)
        self.Bind(wx.EVT_BUTTON, self.on_view, self.view_button)
        self.Bind(wx.EVT_BUTTON, self.on_disconnect, self.disconnect_button)
        self.Bind(wx.EVT_BUTTON, self.on_cancel, self.cancel_button)
        self.Bind(wx.EVT_BUTTON, self.on_close, self.close_button)
        self.Bind(wx.EVT_CHOICE, self.on_choice, self.calendar_choice)
        self.Bind(wx.EVT_RADIOBOX, self.on_mode, self.mode)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        bind_context_help(self, {
            self.mode: "Choose whether this agenda can only read events or can also change them. "
                       "This does not change the permissions granted to Google.",
            self.connect_button: "List calendars for the selected shared Google account.",
            self.calendar_choice: "Choose a calendar. Write access requires a writable calendar.",
            self.save_button: "Confirm the selected calendar and access mode before saving.",
            self.view_button: "View the saved calendar and access mode without contacting Google.",
            self.disconnect_button: "Remove the saved agenda connection. This does not remove shared permissions.",
            self.cancel_button: "Request cancellation of listing. An in-flight request may take time to finish.",
            self.close_button: "Close and cancel listing. Saving and disconnecting must finish before closing.",
        }, "Manage the Google combined-agenda connection. F1 does not connect or change data.",
            title="Google combined agenda help")
        self._enable()

    def _enable(self):
        idle = self._future is None
        enabled = self._enabled()
        for control in (self.view_button, self.disconnect_button):
            control.Enable(idle)
        self.mode.Enable(idle and enabled)
        self.connect_button.Enable(idle and enabled)
        self.calendar_choice.Enable(idle and enabled and bool(self._calendars))
        self.save_button.Enable(idle and enabled and self._enrollment is not None
                                and self.calendar_choice.GetSelection() != wx.NOT_FOUND)
        self.cancel_button.Enable(not idle and self._action == "connect" and not self._cancel.is_set())
        self.close_button.Enable(idle or self._action == "connect")

    def _start(self, action, function, *args):
        if self._closed or self._future is not None:
            return
        if action in ("connect", "save") and not self._check_enabled():
            return
        self._cancel.clear()
        try:
            self._future = self._executor.submit(function, *args)
        except RuntimeError:
            self.status.SetLabel("Could not start the operation.")
            return
        self._action = action
        self.status.SetLabel("Working in the background. " + (
            "Cancel calendar listing to request cancellation." if action == "connect"
            else "Please wait; this operation cannot be cancelled."))
        self._enable()
        self._timer.Start(100)

    def _clear_enrollment(self):
        self._enrollment = None
        self._calendars = ()
        self.calendar_choice.Clear()

    def _check_enabled(self):
        if self._enabled():
            return True
        self._clear_enrollment()
        self.status.SetLabel("Google calendar is disabled. Enable Google integrations and restart to use it.")
        self._enable()
        return False

    def on_connect(self, _event):
        if not self._check_enabled():
            return
        write_access = self.mode.GetSelection() == 1
        self._clear_enrollment()
        self._write_access = write_access
        self._start("connect", lambda: enroll_shared_google(
            self.path, write_access=write_access, cancel_event=self._cancel))

    def on_mode(self, _event):
        self._clear_enrollment()
        self.status.SetLabel("List calendars for the selected access mode.")
        self._enable()

    def on_choice(self, _event):
        self._enable()

    def on_save(self, _event):
        if not self._check_enabled():
            return
        index = self.calendar_choice.GetSelection()
        if self._enrollment is None or not 0 <= index < len(self._calendars):
            return
        item = self._calendars[index]
        if self._write_access and item.get("accessRole") not in _WRITABLE:
            self.status.SetLabel("Choose a writable calendar or reconnect read-only.")
            return
        name = _calendar_text(item.get("summary")) or "(Unnamed calendar)"
        calendar_id = _calendar_text(item["id"]) or "(Unprintable ID)"
        mode = "read and change events" if self._write_access else "read-only"
        if wx.MessageBox(
            f"Save calendar {index + 1}: {name} (ID: {calendar_id}) with {mode} access "
            "for the selected shared Google account?",
            "Confirm calendar", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            return
        # Always ask before allowing replacement, even if a record appears concurrently.
        replace = wx.MessageBox(
            "If a Google combined-agenda connection already exists, replace it? "
            "Its saved agenda selection will be replaced, but Google permission is not revoked. "
            "Choose No to save only if no connection exists.",
            "Replace existing connection?", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
            self) == wx.YES
        enrollment = self._enrollment
        calendar_id = item["id"]
        self._start("save", lambda: enrollment.select(
            calendar_id, confirmed=True, replace_existing=replace))

    def on_view(self, _event):
        self._start("view", GoogleAgenda.restore, self.path)

    def on_disconnect(self, _event):
        if wx.MessageBox(
            "Remove the saved Google combined-agenda connection? "
            "This does not revoke Google permission or delete Google events. "
            "Review any pending Google write before disconnecting.",
            "Disconnect Google", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self,
        ) != wx.YES:
            return

        def disconnect():
            GoogleAgenda.restore(self.path).disconnect()

        self._start("disconnect", disconnect)

    def on_cancel(self, _event):
        if self._action == "connect":
            self._cancel.set()
            self.status.SetLabel("Cancellation requested. Waiting for calendar listing to finish.")
            self._enable()

    def _on_timer(self, _event):
        if self._closed or self._future is None or not self._future.done():
            return
        self._timer.Stop()
        future, action = self._future, self._action
        self._future = self._action = None
        if action == "connect" and not self._enabled():
            self._check_enabled()
        elif action == "connect" and self._cancel.is_set():
            self._clear_enrollment()
            self.status.SetLabel("Calendar listing cancelled. Nothing was saved.")
        else:
            try:
                result = future.result()
            except (GoogleAgendaError, GoogleAuthError, GoogleCalendarError,
                    OSError, RuntimeError, ValueError) as error:
                if isinstance(error, GoogleAuthError):
                    message = ("The shared Google account or selected calendar permission is "
                               "unavailable or changed. Check Google account settings.")
                elif type(error) is GoogleAgendaError and str(error) in _PENDING_ERRORS:
                    message = str(error)
                else:
                    message = ("The Google operation failed. Check your connection, permissions "
                               "and saved account, then try again.")
                self.status.SetLabel(message)
            else:
                if action == "connect":
                    self._enrollment = result
                    self._calendars = tuple(item for item in result.calendars
                                            if isinstance(item.get("id"), str) and item["id"])
                    for index, item in enumerate(self._calendars):
                        name = _calendar_text(item.get("summary")) or "(Unnamed calendar)"
                        role = _calendar_text(item.get("accessRole")) or "unknown access"
                        calendar_id = _calendar_text(item["id"]) or "(Unprintable ID)"
                        self.calendar_choice.Append(f"{index + 1}. {name} — {role} — ID: {calendar_id}")
                    self.status.SetLabel("Choose a calendar and save it." if self._calendars else
                                         "No accessible calendars found. Nothing was saved.")
                elif action == "view":
                    name = _calendar_text(result.calendar_name) or "(Unnamed calendar)"
                    mode = "read and change events" if result.write_access else "read-only"
                    legacy = (" This legacy connection must be replaced with a shared "
                              "account selection before use." if
                              getattr(result, "connection_format", 2) == 1 else "")
                    self.status.SetLabel(f"Saved calendar: {name}. Access: {mode}." + legacy)
                elif action == "save":
                    self._clear_enrollment()
                    self.status.SetLabel("Google connection saved with Windows user protection.")
                else:
                    self._clear_enrollment()
                    self.status.SetLabel("Local Google connection removed. Google permission remains.")
        self._enable()

    def on_close(self, event):
        if self._closed:
            return
        if self._future is not None and self._action != "connect":
            if event is not None and hasattr(event, "Veto") and event.CanVeto():
                event.Veto()
            return
        self._closed = True
        self._cancel.set()
        self._timer.Stop()
        self._future = self._action = None
        self._clear_enrollment()
        self._executor.shutdown(wait=False, cancel_futures=True)
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Destroy()


def open_google_agenda_settings(parent, data_dir, *, enabled=None):
    """Open the connection dialog; this function does not itself contact Google."""
    with GoogleAgendaDialog(parent, data_dir, enabled=enabled) as dialog:
        dialog.ShowModal()
