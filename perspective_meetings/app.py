"""Native, keyboard-first meeting library."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from pathlib import Path

import wx

from . import __version__, features
from .cloud_ui import CloudSync, SignInDialog, confirm_import
from .commands import Command
from .confirmations import confirm
from .context_help import (
    bind_context_help,
    first_child,
    handle_context_help_key,
    set_context_help,
    standard_buttons,
)
from .folder_sync_integration import FolderSyncIntegration
from .icons import icon_bundle
from .library import Library, validate_url
from .meeting_provider import detect_meeting_provider
from .runtime_paths import meeting_database_path
from .settings import (
    Preferences,
    get_startup_registration,
    load_preferences,
    restore_startup_registration,
    save_preferences,
    set_startup_registration,
    startup_registration_available,
)


def recognized_clipboard_invitation(text: str) -> bool:
    """Return whether clipboard text contains a supported Zoom or Teams invitation."""
    if not isinstance(text, str) or not text.strip():
        return False
    try:
        from .invitation import MAX_INVITATION_LENGTH, parse_invitation
        if len(text) > MAX_INVITATION_LENGTH:
            return False
        return bool(parse_invitation(text).links)
    except (ValueError, OverflowError):
        return False


def parse_menu_accelerator(shortcut: str) -> wx.AcceleratorEntry | None:
    if not shortcut:
        return None
    parts = [part.strip().casefold() for part in shortcut.split("+")]
    if not parts:
        return None
    flags = 0
    key_text = parts[-1]
    for modifier in parts[:-1]:
        if modifier == "ctrl":
            flags |= wx.ACCEL_CTRL
        elif modifier == "alt":
            flags |= wx.ACCEL_ALT
        elif modifier == "shift":
            flags |= wx.ACCEL_SHIFT
        else:
            return None
    if len(key_text) == 1:
        key = ord(key_text.upper())
    elif key_text.startswith("f") and key_text[1:].isdigit():
        key = getattr(wx, f"WXK_F{int(key_text[1:])}", wx.WXK_NONE)
    elif key_text == "left":
        key = wx.WXK_LEFT
    elif key_text == "right":
        key = wx.WXK_RIGHT
    elif key_text == "enter":
        key = wx.WXK_RETURN
    else:
        return None
    return wx.AcceleratorEntry(flags, key)


def reminder_notifications_available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        from wx.adv import NotificationMessage
    except (ImportError, RuntimeError):
        return False
    return NotificationMessage is not None


GUIDE = """Perspective Meetings

Perspective Meetings for Windows is a partnership with Techopolis, building on
the original Apple app by Michael Doise. We could not have done this without
Techopolis and its work and innovation. Help > About offers links to Techopolis,
the Apple source, Perspective Connect information, and related projects.
Perspective Meetings remains independent and may participate in the broader
QUILL ecosystem without requiring QUILL Tasks or sharing QUILL data.

Create a meeting with Ctrl+N, enter a name and a complete meeting link, and
choose a folder. Use the folder list and Search to find saved meetings.
Select a meeting and press Enter to view details. Nothing opens until you
choose Join Meeting (Ctrl+J). Links may contain passwords.

The editor and details identify common meeting providers offline; Other means
the provider was not recognized, not that the link is safe. When you return
to an in-progress new meeting with a supported clipboard link, choose whether
to paste it. Preferences can automatically paste into an empty link field.
F6 reads the clipboard suggestion status in the new-meeting window.
To paste a full Zoom or Teams invitation, choose Paste invitation, preview and
select its link and at most one occurrence, then apply. When the invitation
states its repeat plainly (for example "Every day, 365 occurrences"), Use the
invitation's repeat is offered for you to confirm; other repeats and end times
are not imported. Some repeats must be set by hand in the event form.
When a Teams or Outlook invitation gives its start only in its "Occurs ...
effective" line, that date is used only if it can be read one way; a date such
as 1/6/2027 (January 6 or June 1) is left for you to enter. After you save a
new meeting with a chosen occurrence, you are asked whether to create a local
Calendar event; it opens for review and nothing is saved until you choose Save.
Review missing or ambiguous information yourself.

Use Subfolders to open a child folder; press Alt+Left to go up one level. Edit a selected
subfolder from its context menu, or edit the current folder from the Edit menu.
Ctrl+Shift+N or Ctrl+Shift+E creates a folder without entering it. The selected
folder shows its count of directly contained active meetings.
Moving a folder keeps its meetings and subfolders together. Ctrl+1 focuses
Subfolders; Ctrl+2 focuses Meetings; Ctrl+E focuses Search. Press Escape in
Search to clear it. Each location remembers its selected meeting while the app runs.

Use File to create meetings, folders, or a sensitive backup. Edit provides
editing, moving, copying, deleting, and restoring. View switches between all
meetings, top-level meetings, and Trash. Deleted meetings are restored to
the top level. Deleting a folder promotes its contents to its parent.

File > Sign in to My Techopolis opens your separate cloud library for this
session. Edits sync automatically. Ctrl+R checks now and Ctrl+Shift+R reviews
competing changes. Copy Local Meetings to Cloud previews additions before
uploading full links. Sign out to return to your local library. That removes
the readable cloud copy from this device, unless edits are waiting to be sent.

File also imports and exports Perspective Meetings version 1 JSON files.
Import keeps meetings already saved, including those in Trash. Exported files
contain private links and are not encrypted.

Press Ctrl+Shift+P to search all commands by name or shortcut. Unavailable
commands show why they cannot run. Use the arrow keys to choose a command and
Enter to run it. F6 reads the current status.
Press F1 for help with the focused control, then the window. Help > User
Guide opens these instructions, and Help > What's New summarizes current
features and known limitations. The detailed guide is USER-GUIDE.md in a
source checkout or beside the executable in a packaged build.
Closing the application saves completed changes.

Help > Get Help from Support (Ctrl+Alt+F2) prepares an email in your own mail
program; you review and send it there. Copy message is available for webmail.

Open the local calendar with Ctrl+Shift+C and choose a day, week, month or
agenda view. Paste a link into a local event and optionally add a reminder.
Meeting > Create Local Calendar Event from Selected Meeting prefills an
unsaved local event draft; it does not send an invitation. Reminders work only while
the app runs and the device is awake. File > Back Up can include the library,
local and iCloud events, and iCloud contacts in an unencrypted ZIP. Combined
restore replaces selected local data only and never writes to iCloud.
In the calendar, Ctrl+G focuses the date field. Choose a day, week, month or
year jump and use Previous/Next or Alt+Left/Alt+Right. Select an event and press
Enter or choose Event details to inspect it without editing or opening its link.

Help > Privacy Policy opens the supplied policy link after confirmation.
Calendar > Open iCloud Calendar offers direct iCloud calendar
and contact access with an app-specific password. Meeting > Create iCloud
Calendar Event from Selected Meeting starts an unsaved draft with that meeting
link. Contact selection never sends invitations by itself; sending is optional
and requires separate confirmation. Some operations have limitations; back up
important calendar and contact data before use.

File > Preferences offers optional tray and sign-in startup, reminder delivery
modes, notice times, snooze and optional background iCloud calendar reminders.
Preferences > Meeting folder sync opens Windows folder-sync settings.
Sync Now or Ctrl+R requests a check; F5 also checks in Meetings view. The
shared folder contains private links. Use a separate backup, and remember that
provider upload and delivery to another device are outside the scope of a local check.
An off-by-default option opens an unsaved iCloud event draft after adding a
meeting, only while a previously verified calendar session is retained.
Refresh iCloud calendars to verify a connection; creating an event remains
a separate action.
Calendar > View Due Reminders opens the reminder window. Reminders are local
to this app and do not create Apple Reminders tasks. Tools > Test Notification
requests a Windows notification.
Help > Open Log Folder opens privacy-limited local diagnostic logs. Check for
Updates opens the release-checking workflow. Open Project Releases Page asks to
open the website instead.
See the detailed guide for cross-device and account limitations. Backups and
exports are not encrypted.
"""

WHATS_NEW = """What's New in Perspective Meetings for Windows

New in 2.2.0: more of your calendars and contacts, in one place.
• Fastmail and other DAV calendar and contact servers: add accounts in
  Preferences > Manage DAV account. Browse a DAV calendar from the Calendar
  menu, edit DAV contacts from the Tools menu, and add or change DAV events
  from the calendar's All or DAV source. Changes are sent only after you
  confirm. Not yet tested with live servers.
• The All calendar source shows local events with your iCloud and DAV
  calendars; a filter narrows it. Combined and All now show repeating iCloud
  and DAV events, read-only.
• Tools > All Contacts lists iCloud and DAV contacts together, without
  merging them.
• Optional: Perspective Meetings MCP lets an AI assistant you trust read your
  meetings and local calendar. Changes and links are off until you allow them.
  See the user guide first.
• QuillVille installs and updates the app quietly and reports its progress.

2.1.2: every program file in the download is now signed, so QuillVille can
install the portable edition; nothing changes in how the app works.

2.1.1 is build 2 of 2.1.0, with a new number so updates can offer it;
nothing changes in how the app works.

New in 2.1.0: arrow to look, press Enter to act.
• Paste a whole Zoom or Teams invitation into a new meeting, review its link,
  date and any clearly stated repeat, then optionally open a matching local
  calendar event.
• iCloud Contacts: Enter shows a contact's details one line at a time; F2
  edits it on one page of named sections. Reorder entries, choose the
  default, and change photos added on an iPhone.
• Calendar: fewer Tab stops, an event editor window (F2 edits), read-only
  details that keep links and passcodes private, and one Event actions menu.
  View and source choices apply when you press Enter.
• Meeting folder sync between your PCs, with a conflict review that explains
  each difference (Ctrl+Shift+R).
• Messages are spoken through your screen reader without moving focus. Try
  Help > Test Screen Reader Speech.

Also in Perspective Meetings:
• Developed in partnership with Techopolis, whose original work and innovation
  made this project possible. Visit Help > About for links.
• Keep meeting names, links, and nested folders in a local library. Browse,
  rename, and move folders; search meetings, view details, join explicitly,
  and edit, move, copy, delete, or restore meetings.
• Identify common meeting providers and offer to paste a clipboard link when
  returning to a new-meeting draft.
• Back up selected meetings, local or iCloud events, and iCloud contacts to
  one ZIP. Restore selected local data only; iCloud is export-only.
• Preview and import or export version 1 JSON files.
  Transfers and backups can contain private meeting links and are not encrypted.
• Use the command palette (Ctrl+Shift+P), keyboard shortcuts, and context-
  sensitive offline F1 help throughout the main window and app dialogs.
• Get Help from Support (Ctrl+Alt+F2) prepares an email in your mail app.
• Schedule saved meetings, paste links into local events, create finite daily
  or weekly repeats, and receive in-app reminders while the app runs.
• Choose a reminder window, Windows notifications, both or neither, and set
  notice and snooze intervals. Include supported iCloud calendar events by
  explicitly enabling background access with a saved app-specific password.
• Create iCloud calendars, manage supported events and contact fields, and
  invite contacts by choice with separate confirmation.
• Optionally open an iCloud event draft after saving a new meeting when an
  already verified calendar session is available. The option starts off.
• Use Windows meeting-folder sync in Preferences to share the meeting library
  through a selected local or cloud-synchronized folder.
• Choose and order calendar and contact columns to suit your workflow.

Key limitations: reminders require an awake device and the running app.
Meeting-folder sync is not a backup. Native OS file dialogs and message boxes
cannot reliably be customized with this app's F1 help.
"""


def data_path() -> Path:
    return meeting_database_path()


def _record_diagnostic_event(event: str, *, status: str) -> None:
    from .diagnostics import log_event

    log_event(event, status=status)


class MeetingDialog(wx.Dialog):
    def __init__(self, parent: MainFrame, meeting: dict | None = None):
        super().__init__(parent, title="Edit Meeting" if meeting else "New Meeting",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.parent_frame = parent
        self.meeting = meeting
        self.saved_id = None
        self.invitation_used = False
        self.invitation_occurrence = None
        self.invitation_repeat = None
        self.invitation_link = None
        self._clipboard_away = False
        self._clipboard_generation = 0
        self._clipboard_prompting = False
        self._clipboard_last_offered = None
        self._clipboard_disposed = False
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="&Name:"), 0, wx.ALL, 8)
        self.name = wx.TextCtrl(self, value=meeting["name"] if meeting else "")
        root.Add(self.name, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(self, label="Meeting &link:"), 0, wx.ALL, 8)
        self.url = wx.TextCtrl(self, value=meeting["url"] if meeting else "")
        root.Add(self.url, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(self, label="Detected meeting &type:"), 0, wx.ALL, 8)
        self.provider = wx.TextCtrl(self, style=wx.TE_READONLY)
        root.Add(self.provider, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.url.Bind(wx.EVT_TEXT, self._on_link_changed)
        self._on_link_changed(None)
        root.Add(wx.StaticText(self, label="&Folder:"), 0, wx.ALL, 8)
        self.folder_ids = [None] + [folder["id"] for folder in parent.folders]
        self.folder = wx.Choice(self, choices=["Top level"] + [
            parent.folder_path(folder["id"]) for folder in parent.folders
        ])
        folder_id = meeting["folder_id"] if meeting else parent.current_folder()
        self.folder.SetSelection(self.folder_ids.index(folder_id) if folder_id in self.folder_ids else 0)
        root.Add(self.folder, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        if meeting is None:
            self.invitation_button = wx.Button(self, label="Paste &invitation...")
            root.Add(self.invitation_button, 0, wx.ALL, 8)
            self.Bind(wx.EVT_BUTTON, self.on_invitation, self.invitation_button)
            root.Add(wx.StaticText(self, label="Clipboard suggestion &status:"), 0, wx.ALL, 8)
            self.clipboard_status = wx.TextCtrl(
                self, value="Clipboard suggestions are available after returning. "
                            "Press F6 to read this status.",
                style=wx.TE_READONLY,
            )
            root.Add(self.clipboard_status, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((480, 260)))
        self.Bind(wx.EVT_BUTTON, self.on_save, id=wx.ID_OK)
        self.name.SetFocus()
        bind_context_help(
            self,
            {
                self.name: "Enter the meeting name. This is the label shown in your library.",
                self.url: "Enter the complete meeting link. Links can contain passwords; "
                          "help does not display or inspect the current value.",
                self.provider: "The meeting type is detected from the link without contacting "
                               "a server. Other means the provider was not recognized; "
                               "detection does not verify that a link is safe.",
                self.folder: "Choose where this meeting appears. Top level keeps it outside "
                             "a folder.",
                **standard_buttons(
                    self,
                    ok="Save this meeting to your library and close the window. If the name "
                       "or link is not valid, the window stays open and says why.",
                    cancel="Close without saving. The library keeps the meeting as it was; "
                           "nothing you typed here is kept.",
                ),
            },
            "This window creates or edits one meeting. Choose OK to save or Cancel to leave "
            "the library unchanged. F1 never saves or clears your current entries."
            + (" Choose Paste invitation to preview a full invitation and apply a link and "
               "at most a single occurrence. A repeat is offered only when the invitation "
               "states it clearly, and only for review in an unsaved draft. Some repeats "
               "must be set by hand in the event form. After saving with a chosen "
               "occurrence, you are asked whether to open a local Calendar event to review."
               if meeting is None else ""),
            title="Meeting Help",
        )
        if meeting is None:
            self._context_help_topics[self.invitation_button] = (
                "Paste a full invitation, preview candidates, and choose what to apply. "
                "Choose at most a single occurrence, and its stated repeat if one is offered. "
                "Some repeats must be set by hand in the event form. "
                "Nothing is sent or saved by previewing."
            )
            self._context_help_topics[self.clipboard_status] = (
                "Read the clipboard suggestion status here. You can always type or paste "
                "a link manually. Press F6 to focus this status."
            )
            self.Bind(wx.EVT_CHAR_HOOK, self._on_clipboard_key)
            self.Bind(wx.EVT_WINDOW_DESTROY, self._on_clipboard_destroy)
            wx.GetApp().Bind(wx.EVT_ACTIVATE_APP, self._on_clipboard_app_activation)

    def on_invitation(self, _event):
        from .invitation_ui import InvitationDialog

        with InvitationDialog(self) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            title, link, occurrence = dialog.selection
            repeat = getattr(dialog, "selected_repeat", None)
        if title:
            self.name.SetValue(title)
        if link:
            self.url.SetValue(link)
        self.invitation_used = True
        self.invitation_link = self.url.GetValue().strip()
        self.invitation_occurrence = occurrence
        self.invitation_repeat = repeat if occurrence is not None else None

    def _on_link_changed(self, _event: wx.CommandEvent | None) -> None:
        link = self.url.GetValue()
        self.provider.SetValue(detect_meeting_provider(link) if validate_url(link)
                               else "Not detected")

    def _on_clipboard_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_F6 and event.GetModifiers() == wx.MOD_NONE:
            self.clipboard_status.SetFocus()
        else:
            event.Skip()

    def _on_clipboard_destroy(self, event: wx.WindowDestroyEvent) -> None:
        if event.GetEventObject() == self:
            self._dispose_clipboard_events()
        event.Skip()

    def _dispose_clipboard_events(self) -> None:
        if self.meeting is None and not self._clipboard_disposed:
            self._clipboard_disposed = True
            self._clipboard_generation += 1
            wx.GetApp().Unbind(wx.EVT_ACTIVATE_APP, handler=self._on_clipboard_app_activation)

    def Destroy(self) -> bool:
        # Top-level destruction is deferred by wx; invalidate queued work now.
        self._dispose_clipboard_events()
        return super().Destroy()

    def _clipboard_dialog_ready(self) -> bool:
        return (bool(self) and not self._clipboard_disposed and not self.IsBeingDeleted()
                and self.IsShown() and self.IsModal() and self.IsEnabled()
                and not self._clipboard_prompting)

    def _on_clipboard_app_activation(self, event: wx.ActivateEvent) -> None:
        self._clipboard_generation += 1
        if not event.GetActive():
            # A disabled dialog has another modal on top, including F1 help.
            self._clipboard_away = self._clipboard_dialog_ready()
        else:
            away, self._clipboard_away = self._clipboard_away, False
            if away and self._clipboard_dialog_ready():
                wx.CallAfter(self._check_clipboard_on_return, self._clipboard_generation)
        event.Skip()

    def _check_clipboard_on_return(self, generation: int) -> None:
        if (generation != self._clipboard_generation or not self._clipboard_dialog_ready()
                or wx.GetActiveWindow() != self):
            return
        try:
            clipboard = wx.TheClipboard
            if not clipboard or not clipboard.Open():
                raise RuntimeError("Clipboard unavailable")
            try:
                text = ""
                if clipboard.IsSupported(wx.DataFormat(wx.DF_TEXT)):
                    data = wx.TextDataObject()
                    if not clipboard.GetData(data):
                        raise RuntimeError("Clipboard read failed")
                    text = data.GetText()
            finally:
                clipboard.Close()
        except (wx.wxAssertionError, RuntimeError, OSError):
            # Never include platform errors: they can contain sensitive data.
            self.clipboard_status.SetValue(
                "Clipboard unavailable. You can still type or paste the link manually. "
                "Press F6 to read this status."
            )
            return
        self.clipboard_status.SetValue(
            "Clipboard checked. You can also type or paste the link manually. "
            "Press F6 to read this status."
        )
        if (generation != self._clipboard_generation
                or not self._clipboard_dialog_ready() or wx.GetActiveWindow() != self):
            return
        digest = hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).digest()
        if digest == self._clipboard_last_offered:
            return
        self._clipboard_last_offered = digest
        if not validate_url(text):
            if not recognized_clipboard_invitation(text):
                return
            focus = wx.Window.FindFocus()
            self._clipboard_prompting = True
            try:
                answer = wx.MessageBox(
                    "A Zoom or Microsoft Teams invitation is on the clipboard. "
                    "Open it in the invitation preview?",
                    "Preview meeting invitation?",
                    wx.YES_NO | wx.ICON_QUESTION,
                    self,
                )
            finally:
                self._clipboard_prompting = False
            if (answer != wx.YES or not self._clipboard_dialog_ready()
                    or wx.GetActiveWindow() != self):
                if focus and not focus.IsBeingDeleted() and focus.IsEnabled():
                    focus.SetFocus()
                return
            from .invitation_ui import InvitationDialog
            self._clipboard_prompting = True
            try:
                with InvitationDialog(self) as dialog:
                    dialog.text.SetValue(text)
                    dialog.on_preview(None)
                    if dialog.ShowModal() == wx.ID_OK:
                        title, link, occurrence = dialog.selection
                        repeat = getattr(dialog, "selected_repeat", None)
                        if title:
                            self.name.SetValue(title)
                        if link:
                            self.url.SetValue(link)
                        self.invitation_used = True
                        self.invitation_link = self.url.GetValue().strip()
                        self.invitation_occurrence = occurrence
                        self.invitation_repeat = repeat if occurrence is not None else None
                        self.clipboard_status.SetValue(
                            "Clipboard invitation preview applied. "
                            "Press F6 to read this status."
                        )
            finally:
                self._clipboard_prompting = False
            if (self._clipboard_dialog_ready() and focus
                    and not focus.IsBeingDeleted() and focus.IsEnabled()):
                focus.SetFocus()
            return
        previous = self.url.GetValue()
        if self.parent_frame.preferences.auto_paste_clipboard_links and not previous:
            if (generation == self._clipboard_generation and self._clipboard_dialog_ready()
                    and wx.GetActiveWindow() == self and not self.url.GetValue()):
                self.url.SetValue(text.strip())
                self.clipboard_status.SetValue(
                    "Clipboard link pasted automatically. Press F6 to read this status."
                )
            return
        message = "A supported link is on the clipboard. Paste it into the meeting link field?"
        if previous:
            message += "\n\nThis will replace the existing text in that field."
        focus = wx.Window.FindFocus()
        self._clipboard_prompting = True
        try:
            answer = wx.MessageBox(
                message, "Paste meeting link?", wx.YES_NO | wx.ICON_QUESTION, self
            )
        finally:
            self._clipboard_prompting = False
        if (self._clipboard_dialog_ready() and wx.GetActiveWindow() == self
                and answer == wx.YES and self.url.GetValue() == previous):
            self.url.SetValue(text.strip())
        if (self._clipboard_dialog_ready() and wx.GetActiveWindow() == self and focus
                and not focus.IsBeingDeleted() and focus.IsEnabled()):
            focus.SetFocus()

    def on_save(self, _event: wx.CommandEvent) -> None:
        name, url = self.name.GetValue(), self.url.GetValue()
        folder_id = self.folder_ids[self.folder.GetSelection()]
        try:
            if self.meeting:
                self.parent_frame.library.edit_meeting(self.meeting["id"], name, url, folder_id)
            else:
                self.saved_id = self.parent_frame.library.add_meeting(name, url, folder_id)
        except (ValueError, sqlite3.Error, OSError) as exc:
            wx.MessageBox(str(exc), "Could not save meeting", wx.OK | wx.ICON_ERROR, self)
            return
        self.EndModal(wx.ID_OK)


class FolderDialog(wx.Dialog):
    def __init__(self, parent: MainFrame, folder: dict):
        super().__init__(parent, title="Edit Folder",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.parent_frame = parent
        self.folder = folder
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Folder &name:"), 0, wx.ALL, 8)
        self.name = wx.TextCtrl(self, value=folder["name"])
        root.Add(self.name, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(self, label="&Parent folder:"), 0, wx.ALL, 8)
        candidates = [f for f in parent.folders if parent.can_parent_folder(folder["id"], f["id"])]
        self.folder_ids = [None] + [f["id"] for f in candidates]
        self.parent_choice = wx.Choice(
            self, choices=["Top level"] + [parent.folder_path(f["id"]) for f in candidates]
        )
        index = (self.folder_ids.index(folder["parent_id"])
                 if folder["parent_id"] in self.folder_ids else wx.NOT_FOUND)
        self.parent_choice.SetSelection(index)
        root.Add(self.parent_choice, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((480, 210)))
        self.Bind(wx.EVT_BUTTON, self.on_save, id=wx.ID_OK)
        bind_context_help(
            self,
            {
                self.name: "Enter the folder name. Names must be unique within the parent folder.",
                self.parent_choice: "Choose the parent folder, or Top level. A folder cannot be "
                                    "placed inside itself or one of its subfolders.",
                **standard_buttons(
                    self,
                    ok="Save the new name and parent folder. If the name is already used in "
                       "that folder, the window stays open and says so.",
                    cancel="Close without renaming or moving the folder.",
                ),
            },
            "Rename or move this folder. Its meetings and subfolders stay inside it. "
            "Choose OK to save or Cancel to leave it unchanged.",
            title="Edit Folder Help",
        )
        self.name.SetFocus()

    def on_save(self, _event: wx.CommandEvent) -> None:
        try:
            if self.parent_choice.GetSelection() == wx.NOT_FOUND:
                raise ValueError("Choose an available parent folder before saving.")
            self.parent_frame.library.edit_folder(
                self.folder["id"], self.name.GetValue(),
                self.folder_ids[self.parent_choice.GetSelection()],
            )
        except (ValueError, sqlite3.Error, OSError) as exc:
            wx.MessageBox(str(exc), "Could not save folder", wx.OK | wx.ICON_ERROR, self)
            return
        self.EndModal(wx.ID_OK)


class PreferencesDialog(wx.Dialog):
    def __init__(self, parent: MainFrame):
        from wx.lib.scrolledpanel import ScrolledPanel

        super().__init__(parent, title="Preferences",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.parent_frame = parent
        current = parent.preferences
        self.fields = ScrolledPanel(self, style=wx.TAB_TRAVERSAL)
        panel = self.fields
        root = wx.BoxSizer(wx.VERTICAL)
        description = wx.StaticText(
            panel, label="Minimize to the system tray to keep the app running."
        )
        root.Add(description, 0, wx.ALL, 10)
        self.minimize_to_tray = wx.CheckBox(panel, label="&Minimize to system tray")
        self.start_at_sign_in = wx.CheckBox(panel, label="Start Perspective Meetings at sign-in")
        self.start_at_sign_in.Enable(startup_registration_available())
        self.reminder_mode_keys = ["window", "windows", "both", "none"]
        mode_label = wx.StaticText(panel, label="&Reminder delivery:")
        self.reminder_mode = wx.Choice(
            panel,
            choices=[
                "Modeless reminder window",
                "Windows notifications",
                "Both",
                "Neither",
            ],
        )
        self.reminder_mode.SetSelection(self.reminder_mode_keys.index(current.reminder_mode))
        self.reminder_scope_keys = ["all", "selected"]
        scope_label = wx.StaticText(panel, label="Reminder event &scope:")
        self.reminder_scope = wx.Choice(
            panel, choices=["All events", "Selected local reminders only"]
        )
        self.reminder_scope.SetSelection(self.reminder_scope_keys.index(current.reminder_scope))
        lead_label = wx.StaticText(
            panel, label="Reminder lead times in minutes (&comma-separated):"
        )
        self.reminder_notice_minutes = wx.TextCtrl(
            panel, value=", ".join(str(value) for value in current.reminder_lead_minutes)
        )
        snooze_label = wx.StaticText(panel, label="Snooze interval in minutes:")
        self.reminder_snooze_minutes = wx.TextCtrl(
            panel, value=str(current.reminder_snooze_minutes)
        )
        self.icloud_reminders_enabled = wx.CheckBox(
            panel, label="Enable background iCloud calendar event reminders"
        )
        self.icloud_reminders_enabled.SetValue(current.icloud_reminders_enabled)
        self.auto_paste_clipboard_links = wx.CheckBox(
            panel, label="Automatically paste clipboard links into an empty new meeting"
        )
        self.auto_paste_clipboard_links.SetValue(current.auto_paste_clipboard_links)
        self.icloud_draft_after_meeting = wx.CheckBox(
            panel, label="Open an iCloud event draft after adding a meeting"
        )
        self.icloud_draft_after_meeting.SetValue(current.icloud_draft_after_meeting)
        icloud_draft_note = wx.StaticText(
            panel, label="Requires an existing verified iCloud calendar session. "
                         "When enabled, a verified session remains open after closing "
                         "the calendar window until you turn this off, change account "
                         "settings or exit. Creating an event is a separate action."
        )
        icloud_draft_note.Wrap(self.FromDIP(440))
        self.beta_features_enabled = wx.CheckBox(
            panel, label="Enable &Google integrations (restart required)"
        )
        self.beta_features_enabled.SetValue(current.beta_features_enabled)
        beta_description = wx.StaticText(
            panel,
            label=(
                "Google Calendar can access and change calendar events after authorization. "
                "Google Contacts can read and change contacts after authorization. Use a test "
                "account, and restart the app after changing this setting."
            ),
        )
        beta_description.Wrap(self.FromDIP(440))
        startup_description = wx.StaticText(
            panel,
            label=(
                "This optional per-user Windows Run entry can be removed here. "
                "The app must be running for in-app reminders; portable startup uses "
                "the current executable location, so moving the folder can break it."
            ),
        )
        startup_description.Wrap(self.FromDIP(440))
        notification_description = wx.StaticText(
            panel,
            label=(
                "Choose a modeless window, a generic Windows notification, both, or neither. "
                "Windows controls notification delivery; it is not guaranteed."
            ),
        )
        notification_description.Wrap(self.FromDIP(440))
        self.minimize_to_tray.SetValue(current.minimize_to_tray)
        self.start_at_sign_in.SetValue(current.start_at_sign_in)
        scope_description = wx.StaticText(
            panel,
            label=(
                "Selected events means only local events with an explicit reminder. "
                "iCloud events are excluded because they have no per-event selection here."
            ),
        )
        scope_description.Wrap(self.FromDIP(440))
        timing_description = wx.StaticText(
            panel,
            label=(
                "Enter one or more distinct positive whole numbers, separated by commas. "
                "Each must be from 1 to 525600 minutes; for example, 15, 5 gives two notices."
            ),
        )
        timing_description.Wrap(self.FromDIP(440))
        icloud_description = wx.StaticText(
            panel,
            label=(
                "Enable this only when you intentionally want background access to iCloud "
                "calendar event reminders, not tasks in the Apple Reminders app. "
                "It requires an app-specific password already saved in iCloud account "
                "settings. This preference does not collect or save credentials."
            ),
        )
        icloud_description.Wrap(self.FromDIP(440))
        for control in (self.minimize_to_tray, self.start_at_sign_in):
            root.Add(control, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(startup_description, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(mode_label, 0,
                 wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.reminder_mode, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(notification_description, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(scope_label, 0,
                 wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.reminder_scope, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(scope_description, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(lead_label, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.reminder_notice_minutes, 0,
                 wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(snooze_label, 0,
                 wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.reminder_snooze_minutes, 0,
                 wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(timing_description, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.icloud_reminders_enabled, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(icloud_description, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.auto_paste_clipboard_links, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.icloud_draft_after_meeting, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(icloud_draft_note, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(self.beta_features_enabled, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        root.Add(beta_description, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        if not features.SHOW_GOOGLE_INTEGRATIONS:
            self.beta_features_enabled.Hide()
            beta_description.Hide()
        from .date_format import FORMATS, DateFormat

        self.date_format_keys = list(FORMATS)
        root.Add(wx.StaticText(panel, label="Calendar date &format:"), 0,
                 wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.date_format = wx.Choice(panel, choices=list(FORMATS.values()))
        self.date_format.SetSelection(self.date_format_keys.index(current.date_format))
        root.Add(self.date_format, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        regional = DateFormat("windows")
        regional_note = ("Windows regional short date: " + regional.label
                         + ". Changes apply when calendar windows are reopened.")
        note = wx.StaticText(panel, label=regional_note)
        note.Wrap(self.FromDIP(440))
        root.Add(note, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        accounts = wx.StaticBoxSizer(wx.VERTICAL, panel, "Accounts")
        accounts_box = accounts.GetStaticBox()
        self.dav_account_button = wx.Button(accounts_box, label="Manage &DAV account...")
        self.dav_account_button.Enable(parent.preferences_path is not None)
        accounts.Add(self.dav_account_button, 0, wx.ALL, 5)
        self.icloud_account_button = wx.Button(accounts_box, label="Manage iCloud &account...")
        self.icloud_account_button.Enable(parent.preferences_path is not None)
        accounts.Add(self.icloud_account_button, 0, wx.ALL, 5)
        self.google_account_button = wx.Button(accounts_box, label="Manage Goog&le account...")
        self.google_account_button.Enable(parent.preferences_path is not None)
        accounts.Add(self.google_account_button, 0, wx.ALL, 5)
        self.google_account_button.Show(features.SHOW_GOOGLE_INTEGRATIONS)
        accounts_note = wx.StaticText(
            accounts_box, label=(
                "Account changes are saved separately. Google authorization requires "
                "Google integrations; restart after changing that setting. You can remove "
                "saved Google access even when integrations are disabled."
                if features.SHOW_GOOGLE_INTEGRATIONS else "Account changes are saved separately."
            )
        )
        accounts_note.Wrap(self.FromDIP(440))
        accounts.Add(accounts_note, 0, wx.ALL, 5)
        root.Add(accounts, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.folder_sync_button = wx.Button(panel, label="Meeting folder sync...")
        self.folder_sync_button.Enable(parent.database_path is not None and parent.cloud is None)
        root.Add(self.folder_sync_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        sync_note = wx.StaticText(
            panel, label="Meeting sync changes are saved separately; Cancel does not undo them."
        )
        sync_note.Wrap(self.FromDIP(440))
        root.Add(sync_note, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.reset_confirmations = wx.Button(panel, label="Restore confirmation prompts")
        self.reset_confirmations.Enable(parent.preferences_path is not None)
        root.Add(self.reset_confirmations, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        panel.SetSizer(root)
        panel.SetupScrolling(scroll_x=False)
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(panel, 1, wx.EXPAND)
        outer.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0,
                  wx.EXPAND | wx.ALL, 10)
        self.SetSizer(outer)
        display_index = wx.Display.GetFromWindow(parent)
        if display_index == wx.NOT_FOUND:
            display_index = 0
        available = wx.Display(display_index).GetClientArea().GetSize()
        preferred = self.FromDIP((560, 620))
        size = wx.Size(min(preferred.width, available.width),
                       min(preferred.height, available.height))
        minimum = self.FromDIP((360, 240))
        self.SetMinSize(wx.Size(min(minimum.width, size.width),
                               min(minimum.height, size.height)))
        self.SetSize(size)
        self.Layout()
        self.icloud_account_button.Bind(wx.EVT_BUTTON, self.on_icloud_account)
        self.dav_account_button.Bind(wx.EVT_BUTTON, self.on_dav_account)
        self.google_account_button.Bind(wx.EVT_BUTTON, self.on_google_account)
        self.folder_sync_button.Bind(
            wx.EVT_BUTTON,
            lambda _event: self.parent_frame.run_handler(
                lambda: self.parent_frame.folder_sync.open_settings(self)
            ),
        )
        self.reset_confirmations.Bind(wx.EVT_BUTTON, self.on_reset_confirmations)
        self.Bind(wx.EVT_BUTTON, self.on_save, id=wx.ID_OK)
        bind_context_help(
            self,
            {
                self.minimize_to_tray: "When enabled, minimizing hides the window in the "
                                       "system tray. Closing the window exits the app.",
                self.start_at_sign_in: (
                    "Explicitly create or remove a per-user Windows Run entry. This launches "
                    "the app at sign-in and may make in-app reminders available after sign-in; "
                    "delivery is not guaranteed. Portable entries use the current executable "
                    "path and can stop working if the portable folder is moved."
                ),
                self.reminder_mode: (
                    "Choose whether reminders use a modeless reminder window, Windows "
                    "notifications, both, or neither. Windows settings control notification "
                    "delivery, and it is not guaranteed."
                ),
                self.reminder_scope: (
                    "All events includes all supported event sources. Selected local reminders "
                    "includes only local events with an explicit reminder; iCloud events are "
                    "excluded until per-event selection is available."
                ),
                self.reminder_notice_minutes: (
                    "Enter distinct positive whole minutes separated by commas. Each number "
                    "is a separate lead time from 1 to 525600 minutes before the event."
                ),
                self.reminder_snooze_minutes: (
                    "Enter 1 to 1440 whole minutes to wait before showing a snoozed reminder again."
                ),
                self.icloud_reminders_enabled: (
                    "Allows background access to iCloud calendar event reminders, not Apple "
                    "Reminders tasks, only when intentionally enabled. It requires an "
                    "app-specific password already saved in iCloud "
                    "account settings. This checkbox does not save credentials."
                ),
                self.auto_paste_clipboard_links: (
                    "When returning to a new meeting, automatically paste a supported clipboard "
                    "link into an empty link field. Existing text still requires confirmation."
                ),
                self.icloud_draft_after_meeting: (
                    "After adding a meeting, open an unsaved iCloud event draft only "
                    "if a verified calendar session is already connected. A verified "
                    "session remains open after closing the calendar window. The event "
                    "and any invitations are separate actions."
                ),
                self.beta_features_enabled: (
                    "Show Google integrations after restarting. Google Calendar "
                    "requires authorization and can change calendar events; use a "
                    "test calendar and review each action."
                ),
                self.date_format: (
                    "Choose the date format for calendar entry and display. "
                    + regional_note
                ),
                self.icloud_account_button: "Configure the optional iCloud account and "
                                            "choose whether to save its app-specific password.",
                self.dav_account_button: "Configure a Fastmail or custom DAV account. "
                                         "Password storage is optional.",
                self.folder_sync_button: "Configure, pause or disconnect meeting folder sync. "
                                         "These changes save separately.",
                **({self.google_account_button: "Manage Google "
                    "permissions and the saved Google account."}
                   if self.google_account_button is not None else {}),
                self.reset_confirmations: "Show confirmations again for actions you chose to skip.",
                **standard_buttons(
                    self,
                    ok="Save these preferences. A change to Google integrations takes effect "
                       "after you restart the app.",
                    cancel="Close without saving any preference changed here. Account and "
                           "folder sync settings opened from this window save on their own.",
                ),
            },
            "Choose optional tray behavior and whether to register this app to start at "
            "sign-in for your Windows user. Configure reminder delivery, event scope, and "
            "timing. Background iCloud access is off unless you intentionally enable it. "
            "No startup registration is created unless you select the option and choose OK. "
            "Preference changes apply only after choosing OK. Account operations save "
            "immediately and Cancel does not undo them.",
            title="Preferences Help",
        )
        self.minimize_to_tray.SetFocus()

    def on_icloud_account(self, _event) -> None:
        from .icloud_account_ui import open_icloud_account_settings

        self.parent_frame.close_icloud_session()
        self.parent_frame.run_handler(
            lambda: open_icloud_account_settings(self, self.parent_frame.preferences_path.parent)
        )

    def on_dav_account(self, _event) -> None:
        from .dav_account_ui import DAVAccountDialog

        with DAVAccountDialog(self, self.parent_frame.preferences_path.parent) as dialog:
            dialog.ShowModal()

    def on_google_account(self, _event) -> None:
        if not features.SHOW_GOOGLE_INTEGRATIONS:
            raise ValueError("Google integrations are unavailable in this release.")
        from .google_account_ui import open_google_account_settings

        self.parent_frame.run_handler(
            lambda: open_google_account_settings(
                self, self.parent_frame.preferences_path.parent,
                allow_authorize=(features.SHOW_REMOTE_CALENDARS
                                 or (self.parent_frame.preferences.beta_features_enabled
                                     and self.parent_frame.beta_enabled_at_start)),
            )
        )

    def on_reset_confirmations(self, _event) -> None:
        from .confirmations import reset

        try:
            reset(self)
        except OSError:
            wx.MessageBox("Could not restore confirmation prompts.", "Preferences",
                          wx.OK | wx.ICON_ERROR, self)
        else:
            wx.MessageBox("Confirmation prompts will be shown again.", "Preferences", wx.OK, self)

    def on_save(self, _event) -> None:
        try:
            mode_index = self.reminder_mode.GetSelection()
            scope_index = self.reminder_scope.GetSelection()
            if not 0 <= mode_index < len(self.reminder_mode_keys):
                self.reminder_mode.SetFocus()
                raise ValueError("Choose a reminder delivery mode.")
            if not 0 <= scope_index < len(self.reminder_scope_keys):
                self.reminder_scope.SetFocus()
                raise ValueError("Choose which events can receive reminders.")
            notice_text = self.reminder_notice_minutes.GetValue().strip()
            notice_parts = [part.strip() for part in notice_text.split(",")]
            if not notice_text or any(not part.isdecimal() for part in notice_parts):
                self.reminder_notice_minutes.SetFocus()
                raise ValueError(
                    "Enter one or more comma-separated positive whole-number lead times, "
                    "such as 15, 5."
                )
            try:
                notice_minutes = tuple(int(part) for part in notice_parts)
            except ValueError as exc:
                self.reminder_notice_minutes.SetFocus()
                raise ValueError(
                    "Reminder lead times must be whole numbers from 1 to 525600."
                ) from exc
            if any(not 1 <= value <= 525600 for value in notice_minutes):
                self.reminder_notice_minutes.SetFocus()
                raise ValueError("Reminder lead times must be from 1 to 525600 minutes.")
            if len(set(notice_minutes)) != len(notice_minutes):
                self.reminder_notice_minutes.SetFocus()
                raise ValueError("Reminder lead times must not contain duplicates.")
            snooze_text = self.reminder_snooze_minutes.GetValue().strip()
            if not snooze_text.isdecimal():
                self.reminder_snooze_minutes.SetFocus()
                raise ValueError("The snooze interval must be from 1 to 1440 minutes.")
            try:
                snooze_minutes = int(snooze_text)
            except ValueError as exc:
                self.reminder_snooze_minutes.SetFocus()
                raise ValueError(
                    "The snooze interval must be from 1 to 1440 minutes."
                ) from exc
            if not 1 <= snooze_minutes <= 1440:
                self.reminder_snooze_minutes.SetFocus()
                raise ValueError("The snooze interval must be from 1 to 1440 minutes.")
            self.parent_frame.apply_preferences(Preferences(
                minimize_to_tray=self.minimize_to_tray.GetValue(),
                start_at_sign_in=self.start_at_sign_in.GetValue(),
                reminder_mode=self.reminder_mode_keys[mode_index],
                reminder_scope=self.reminder_scope_keys[scope_index],
                reminder_lead_minutes=notice_minutes,
                reminder_snooze_minutes=snooze_minutes,
                icloud_reminders_enabled=self.icloud_reminders_enabled.GetValue(),
                date_format=self.date_format_keys[self.date_format.GetSelection()],
                auto_paste_clipboard_links=self.auto_paste_clipboard_links.GetValue(),
                beta_features_enabled=self.beta_features_enabled.GetValue(),
                icloud_draft_after_meeting=self.icloud_draft_after_meeting.GetValue(),
            ))
        except (ValueError, OSError) as exc:
            wx.MessageBox(str(exc), "Could not save preferences", wx.OK | wx.ICON_ERROR, self)
            return
        self.EndModal(wx.ID_OK)


class Palette(wx.Dialog):
    def __init__(self, parent: MainFrame):
        super().__init__(parent, title="Command Palette",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.commands = parent.commands
        self.filtered: list[Command] = []
        self.chosen: Command | None = None
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="&Search commands:"), 0, wx.ALL, 8)
        self.search = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        root.Add(self.search, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.status = wx.StaticText(self, label="")
        root.Add(self.status, 0, wx.EXPAND | wx.ALL, 8)
        root.Add(wx.StaticText(self, label="&Commands:"), 0, wx.LEFT | wx.RIGHT, 8)
        self.results = wx.ListBox(self)
        root.Add(self.results, 1, wx.EXPAND | wx.ALL, 8)
        buttons = self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
        root.Add(buttons, 0, wx.EXPAND | wx.ALL, 8)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((650, 450)))
        self.search.Bind(wx.EVT_TEXT, self.refresh)
        self.search.Bind(wx.EVT_TEXT_ENTER, self.accept)
        self.results.Bind(wx.EVT_LISTBOX_DCLICK, self.accept)
        self.Bind(wx.EVT_BUTTON, self.accept, id=wx.ID_OK)
        self.Bind(wx.EVT_CHAR_HOOK, self.on_key)
        set_context_help(
            self,
            {
                self.search: "Search command names, aliases, or keyboard shortcuts. "
                             "Use Down to move to the results.",
                self.results: "Choose a command with the arrow keys, then press Enter. "
                              "Unavailable commands explain what is needed.",
                **standard_buttons(
                    self,
                    ok="Run the selected command and close the palette. An unavailable "
                       "command says what it needs instead of running.",
                    cancel="Close the palette without running a command.",
                ),
            },
            "The command palette filters available actions. Choose OK or press Enter to run "
            "the selected command; Cancel returns without running one.",
            title="Command Palette Help",
        )
        self.refresh()
        self.search.SetFocus()

    def refresh(self, _event: wx.Event | None = None) -> None:
        self.filtered = [c for c in self.commands if c.matches(self.search.GetValue())]
        labels = []
        for command in self.filtered:
            reason = command.reason()
            label = command.title + (f" — {command.shortcut}" if command.shortcut else "")
            labels.append(label + (f" — unavailable: {reason}" if reason else ""))
        self.results.Set(labels)
        if labels:
            self.results.SetSelection(0)
        self.status.SetLabel(f"{len(labels)} commands. Use arrows to select, Enter to run.")
        self.Layout()

    def on_key(self, event: wx.KeyEvent) -> None:
        if handle_context_help_key(self, event):
            return
        if event.GetKeyCode() == wx.WXK_DOWN and self.search.HasFocus() and self.filtered:
            self.results.SetFocus()
        elif event.GetKeyCode() == wx.WXK_RETURN and self.results.HasFocus():
            self.accept(event)
        else:
            event.Skip()

    def accept(self, _event: wx.Event) -> None:
        index = self.results.GetSelection()
        if index == wx.NOT_FOUND:
            return
        command = self.filtered[index]
        reason = command.reason()
        if reason:
            wx.MessageBox(reason, "Command unavailable", wx.OK | wx.ICON_INFORMATION, self)
            return
        self.chosen = command
        self.EndModal(wx.ID_OK)


class MainFrame(wx.Frame):
    def __init__(
        self, library: Library, database_path: Path | None = None, log_path: Path | None = None
    ):
        super().__init__(None, title="Perspective Meetings", size=(850, 580))
        self.SetIcons(icon_bundle())
        self.local_library = self.library = library
        self.cloud = None
        self.database_path = database_path
        self.folder_sync = FolderSyncIntegration(self)
        self.log_path = Path(log_path) if log_path is not None else None
        self.preferences_path = database_path.parent / "preferences.json" if database_path else None
        self.preferences = Preferences()
        self.preferences_error = ""
        self.tray = None
        self.test_notification = None
        self.reminder_notification = None
        self.reminder_scheduler = None
        self._focus_before_tray = None
        if self.preferences_path:
            try:
                self.preferences = load_preferences(self.preferences_path)
            except (OSError, ValueError) as exc:
                self.preferences_error = str(exc)
                wx.MessageBox(
                    "Preferences could not be loaded and were not changed. "
                    "Fix or move the preferences file before changing settings.\n" + str(exc),
                    "Preferences unavailable", wx.OK | wx.ICON_ERROR, self,
                )
        self.beta_enabled_at_start = self.preferences.beta_features_enabled
        self.folders: list[dict] = []
        self.records: list[dict] = []
        self.folder_keys: list[str] = []
        self.child_folder_ids: list[str] = []
        self._meeting_selections: dict[str, str] = {}
        self._announced_location: tuple[str, str] | None = None
        self.commands: list[Command] = []
        self.menu_items: list[tuple[wx.MenuItem, Command]] = []
        self.accelerators: list[tuple[int, str]] = []
        panel = wx.Panel(self)
        self.meetings_panel = panel
        self.current_view = "meetings"
        self.view_panels = {"meetings": panel}
        self.calendar_view_store = None
        self.contacts_view_client = None
        self.icloud_calendar_session = None
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(panel, label="&Location:"), 0, wx.ALL, 8)
        self.location = wx.Choice(panel)
        root.Add(self.location, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        root.Add(wx.StaticText(panel, label="&Search meetings and folders:"), 0, wx.ALL, 8)
        self.search = wx.TextCtrl(panel)
        root.Add(self.search, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        self.location_summary = wx.StaticText(panel, label="")
        root.Add(self.location_summary, 0, wx.ALL, 8)
        root.Add(wx.StaticText(panel, label="Subfolde&rs (Enter to open):"), 0, wx.ALL, 8)
        self.child_folders = wx.ListBox(panel)
        root.Add(self.child_folders, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        folder_buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.open_folder_button = wx.Button(panel, label="&Open Folder")
        self.up_folder_button = wx.Button(panel, label="Go &Up One Level")
        self.open_folder_button.Bind(wx.EVT_BUTTON, lambda _e: self.run_handler(self.open_child_folder))
        self.up_folder_button.Bind(wx.EVT_BUTTON, lambda _e: self.run_handler(self.parent_folder))
        folder_buttons.Add(self.open_folder_button, 0, wx.RIGHT, 8)
        folder_buttons.Add(self.up_folder_button)
        root.Add(folder_buttons, 0, wx.ALL, 8)
        root.Add(wx.StaticText(panel, label="Meet&ings (Enter for details):"), 0, wx.ALL, 8)
        self.list = wx.ListBox(panel)
        root.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.action_buttons = {}
        for label, handler in [("&New Meeting", self.new_meeting), ("&Details", self.details),
                               ("&Join Meeting", self.join)]:
            button = wx.Button(panel, label=label)
            button.Bind(wx.EVT_BUTTON, lambda _e, h=handler: self.run_handler(h))
            self.action_buttons[handler.__name__] = button
            buttons.Add(button, 0, wx.RIGHT, 8)
        root.Add(buttons, 0, wx.ALL, 8)
        self.folder_sync.add_controls(panel, root)
        panel.SetSizer(root)
        self.view_sizer = wx.BoxSizer(wx.VERTICAL)
        self.view_sizer.Add(panel, 1, wx.EXPAND)
        self.SetSizer(self.view_sizer)
        self.CreateStatusBar()
        self.make_menus()
        self.Bind(wx.EVT_CHAR_HOOK, self.on_menu_alt_key)
        self.location.Bind(wx.EVT_CHOICE, lambda _e: self.refresh())
        self.search.Bind(wx.EVT_TEXT, lambda _e: self.refresh())
        self.search.Bind(wx.EVT_CHAR_HOOK, self.on_search_key)
        self.list.Bind(wx.EVT_LISTBOX, self.on_meeting_selected)
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self.run_handler(self.details))
        self.list.Bind(wx.EVT_CHAR_HOOK, self.on_list_key)
        self.list.Bind(wx.EVT_CONTEXT_MENU, self.context_menu)
        self.child_folders.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self.run_handler(self.open_child_folder))
        self.child_folders.Bind(wx.EVT_CHAR_HOOK, self.on_folder_key)
        self.child_folders.Bind(wx.EVT_CONTEXT_MENU, self.folder_context_menu)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.Bind(wx.EVT_ICONIZE, self.on_iconize)
        self.refresh_locations()
        self.refresh()
        self.list.SetFocus()
        self.folder_sync.start()
        if self.preferences.minimize_to_tray:
            try:
                from .tray import AppTray
                self.tray = AppTray(self)
            except (OSError, RuntimeError) as exc:
                wx.MessageBox(
                    f"The tray icon is unavailable. The window will remain accessible.\n{exc}",
                    "Tray unavailable", wx.OK | wx.ICON_WARNING, self,
                )
        bind_context_help(
            self,
            {
                self.location: "Choose All Meetings, Top level, Trash, or a folder to filter "
                               "the meeting list.",
                self.search: "Filter meetings by meeting name or folder path. Clear the field "
                             "to remove the search filter. Press Ctrl+E to focus this field "
                             "and Escape to clear it.",
                self.list: "Use the arrow keys to select a meeting. Enter or Details opens "
                           "its information; Join Meeting explicitly opens its link. "
                           "Press Ctrl+2 to focus this list.",
                self.child_folders: "Choose a direct subfolder and press Enter to open it. "
                                    "Each count includes active meetings directly in that folder. "
                                    "Use the context menu to edit or delete it. "
                                    "The Location list also shows full folder paths. "
                                    "Press Ctrl+1 to focus this list.",
                self.open_folder_button: "Open the selected subfolder.",
                self.up_folder_button: "Go to the current folder's parent, or the top level. "
                                       "You can also press Alt+Left.",
                self.action_buttons["new_meeting"]: "Create a meeting by entering its name, "
                                                    "complete link, and optional folder.",
                self.action_buttons["details"]: "Show the selected meeting's details. This "
                                                "does not open its link.",
                self.action_buttons["join"]: "Open the selected meeting link with its "
                                             "registered Windows handler. Links may contain passwords.",
                self.folder_sync.button: "Sync the active cloud or local library. Open Preferences "
                                         "to configure local folder sync.",
                self.folder_sync.read_status_button: (
                    "Show the active library sync status in a message. It does not "
                    "start a sync."
                ),
                self.folder_sync.review_button: (
                    "Review meetings and folders that changed on two devices and choose which "
                    "version to keep. It is available only when there are conflicts; "
                    "Ctrl+Shift+R does the same."
                ),
            },
            "Perspective Meetings main window. Use Location and Search to find meetings, "
            "then select one for Details or Join Meeting. Open Help > User Guide for the full "
            "offline guide and keyboard shortcuts, or Help > What's New for current features "
            "and limitations.",
            title="Perspective Meetings Help",
        )

    def on_menu_alt_key(self, event: wx.KeyEvent) -> None:
        if not event.AltDown() or event.ControlDown():
            event.Skip()
            return
        key = event.GetUnicodeKey()
        if key == wx.WXK_NONE:
            key = event.GetKeyCode()
        key = chr(key).casefold() if isinstance(key, int) and 65 <= key <= 90 else (
            chr(key).casefold() if isinstance(key, int) and 97 <= key <= 122 else ""
        )
        bar = self.GetMenuBar()
        if bar is None or not key:
            event.Skip()
            return
        letters = {"f": 0, "e": 1, "v": 2, "m": 3, "a": 4, "t": 5, "h": 6}
        index = letters.get(key)
        if index is not None and index < bar.GetMenuCount():
            menu = bar.GetMenu(index)
            if menu is not None:
                self.PopupMenu(menu, wx.Point(10 + index * 70, 24))
                return
        event.Skip()

    def add_accelerator(self, item: wx.MenuItem, entry: wx.AcceleratorEntry) -> None:
        """Bind *entry* to *item*, and remember it (tests/test_keyboard_reference.py)."""
        item.AddExtraAccel(entry)
        self.accelerators.append((item.GetId(), entry.ToString()))

    def register(self, menu: wx.Menu, title: str, label: str, handler,
                 shortcut: str = "", aliases: str = "", reason=lambda: "",
                 checked=None) -> wx.MenuItem:
        command = Command(title, label, handler, shortcut, aliases, reason)
        self.commands.append(command)
        item = menu.Append(wx.ID_ANY, label + (f"\t{shortcut}" if shortcut else ""),
                           kind=wx.ITEM_CHECK if checked is not None else wx.ITEM_NORMAL)
        entry = parse_menu_accelerator(shortcut)
        if entry is not None:
            self.add_accelerator(item, entry)
        self.menu_items.append((item, command))
        self.Bind(wx.EVT_MENU, lambda _e, c=command: self.execute(c), item)

        def update(event):
            event.Enable(not command.reason())
            if checked is not None:
                event.Check(checked())

        self.Bind(wx.EVT_UPDATE_UI, update, item)
        return item

    def make_menus(self) -> None:
        bar = wx.MenuBar()
        file = wx.Menu()
        self.register(file, "New Meeting", "&New Meeting", self.new_meeting, "Ctrl+N", "add")
        new_folder = self.register(file, "New Folder", "New &Folder", self.new_folder,
                                   "Ctrl+Shift+E", "add")
        self.add_accelerator(new_folder,
                             wx.AcceleratorEntry(wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("N")))
        self.register(file, "Import Meetings", "&Import Meetings", self.import_meetings,
                      aliases="transfer json")
        self.register(file, "Export Meetings", "&Export Meetings", self.export_meetings,
                      aliases="share transfer json iphone")
        self.register(file, "Back Up", "&Back Up...", self.backup_combined,
                      aliases="backup library contacts calendar events", reason=self.local_only)
        self.register(file, "Back Up iCloud Contacts", "Back Up i&Cloud Contacts...",
                      self.backup_icloud_contacts, aliases="export contacts vcard")
        self.register(file, "Restore Backup", "&Restore Backup", self.restore_backup,
                      aliases="recover database", reason=self.local_only)
        self.register(file, "Restore Combined Backup", "Restore Combined Back&up...",
                      self.restore_combined, aliases="recover zip calendar meetings", reason=self.local_only)
        self.register(file, "Preferences", "&Preferences", self.show_preferences, "Ctrl+,",
                      aliases="settings options", reason=self.preferences_reason)
        self.register(file, "Sign in to My Techopolis", "&Sign in to My Techopolis...",
                      self.sign_in, aliases="account cloud login sync", reason=self.sign_in_reason)
        self.register(file, "Copy Local Meetings to Cloud", "Copy Local &Meetings to Cloud...",
                      self.copy_local, aliases="import my techopolis", reason=self.cloud_only)
        self.register(file, "Sign out of My Techopolis", "Sign &out of My Techopolis",
                      self.sign_out, aliases="account cloud logout", reason=self.cloud_only)
        self.register(file, "Sync Now", "S&ync Now", lambda: self.folder_sync.active.sync_now(),
                      "Ctrl+R", aliases="meeting folder cloud sync",
                      reason=lambda: self.folder_sync.active.reason())
        self.register(file, "Review Sync Conflicts", "Re&view Sync Conflicts...",
                      lambda: self.folder_sync.active.review_conflicts(), "Ctrl+Shift+R",
                      aliases="meeting folder sync conflicts review",
                      reason=lambda: self.folder_sync.active.review_reason())
        file.AppendSeparator()
        self.register(file, "Exit", "E&xit", self.exit_app, "Ctrl+Q", "quit")
        bar.Append(file, "&File")
        edit = wx.Menu()
        self.register(edit, "Edit Meeting", "&Edit Meeting", self.edit_meeting, "Ctrl+Shift+M",
                      reason=self.active_reason)
        self.register(edit, "Move Meeting", "&Move Meeting", self.move_meeting,
                      reason=self.active_reason)
        self.register(edit, "Copy Meeting Link", "&Copy Meeting Link", self.copy_link,
                      reason=self.active_reason)
        self.register(edit, "Delete Meeting", "&Delete Meeting", self.delete_meeting,
                      reason=self.active_reason)
        self.register(edit, "Restore Meeting", "&Restore Meeting", self.restore_meeting,
                      reason=self.trashed_reason)
        self.register(edit, "Edit Current Folder", "Edit Current F&older", self.edit_folder,
                      aliases="rename move parent subfolder", reason=self.folder_reason)
        self.register(edit, "Delete Current Folder", "Delete Current &Folder", self.delete_folder,
                      reason=self.folder_reason)
        self.register(edit, "Edit Selected Subfolder", "Edit Selected S&ubfolder",
                      self.edit_child_folder, aliases="rename move folder",
                      reason=self.child_folder_reason)
        self.register(edit, "Delete Selected Subfolder", "De&lete Selected Subfolder",
                      self.delete_child_folder, reason=self.child_folder_reason)
        bar.Append(edit, "&Edit")
        view = wx.Menu()
        for title, label, key, shortcut in (
            ("Meetings View", "&Meetings", "meetings", "Ctrl+Alt+1"),
            ("Events View", "&Events", "events", "Ctrl+Alt+2"),
            ("iCloud Contacts View", "iCloud &Contacts", "contacts", "Ctrl+Alt+3"),
        ):
            self.register(view, title, label, lambda selected=key: self.switch_view(selected),
                          shortcut, checked=lambda selected=key: self.current_view == selected)
        view.AppendSeparator()
        self.register(view, "All Meetings", "&All Meetings", lambda: self.show_location("all"),
                      checked=lambda: self.current_view == "meetings" and self.current_key() == "all")
        self.register(view, "Top-level Meetings", "Top-&level Meetings",
                      lambda: self.show_location("root"),
                      checked=lambda: self.current_view == "meetings" and self.current_key() == "root")
        self.register(view, "Trash", "&Trash", lambda: self.show_location("trash"),
                      checked=lambda: self.current_view == "meetings" and self.current_key() == "trash")
        self.register(view, "Open Selected Subfolder", "Open Sub&folder", self.open_child_folder,
                      aliases="navigate child", reason=self.child_folder_reason)
        self.register(view, "Go Up One Level", "Go &Up One Level", self.parent_folder,
                      "Alt+Left", aliases="parent folder", reason=self.folder_reason)
        self.register(view, "Focus Search", "Focus Searc&h",
                      lambda: self.search.SetFocus(), "Ctrl+E", reason=self.meeting_view_reason)
        self.register(view, "Focus Subfolders", "Focus Subfol&ders",
                      lambda: self.child_folders.SetFocus(), "Ctrl+1", reason=self.meeting_view_reason)
        self.register(view, "Focus Meetings", "Focus Meetin&gs",
                      lambda: self.list.SetFocus(), "Ctrl+2", reason=self.meeting_view_reason)
        self.register(view, "Refresh", "&Refresh", self.refresh_current_view, "F5")
        self.register(view, "Read Status", "Read &Status", self.read_status, "F6")
        for title, label, source in (
            ("Show Local Calendar", "Show Local Cale&ndar", "Local"),
            ("Show iCloud Calendar", "Show &iCloud Calendar", "iCloud"),
            ("Show Combined Calendar", "Show Com&bined Calendar", "Combined"),
        ):
            self.register(view, title, label,
                          lambda selected=source: self.open_calendar_source(selected),
                          reason=lambda: "" if self.database_path else "Calendar storage is unavailable.",
                          checked=lambda selected=source: (
                              self.current_view == "events"
                              and self.view_panels["events"].source_choice.GetStringSelection() == selected))
        bar.Append(view, "&View")
        meeting = wx.Menu()
        self.register(meeting, "Meeting Details", "Meeting &Details", self.details,
                      reason=self.selected_reason)
        self.register(meeting, "Join Meeting", "&Join Meeting", self.join, "Ctrl+J",
                      aliases="open launch", reason=self.join_reason)
        self.register(
            meeting, "Export Calendar Event (.ics)", "Export Calendar &Event (.ics)",
            self.export_calendar_event, aliases="ics calendar export event",
            reason=self.active_reason,
        )
        self.register(
            meeting, "Export Selected Meeting", "Export Selected &Meeting",
            self.export_selected_meeting, aliases="export meeting json",
            reason=self.active_reason,
        )
        self.register(
            meeting, "Create Local Calendar Event from Selected Meeting",
            "Create &Local Calendar Event from Selected Meeting...",
            self.schedule_selected_meeting, "Ctrl+Shift+L",
            aliases="schedule selected meeting reminder calendar",
            reason=self.schedule_selected_reason,
        )
        self.register(
            meeting, "Create iCloud Calendar Event from Selected Meeting",
            "Create &iCloud Calendar Event from Selected Meeting...",
            self.schedule_selected_icloud_meeting, "Ctrl+Shift+I",
            aliases="apple icloud schedule selected meeting invite",
            reason=self.active_reason,
        )
        bar.Append(meeting, "&Meeting")
        calendar = wx.Menu()
        self.register(calendar, "Open Calendar", "&Open Local Calendar",
                      self.open_calendar, "Ctrl+Shift+C", "agenda events local calendar",
                      reason=lambda: "" if self.database_path else "Calendar storage is unavailable.")
        self.register(calendar, "Local Reminders", "&Manage Local Reminders", self.open_reminders,
                      aliases="snooze dismiss",
                      reason=lambda: "" if self.database_path else "Calendar storage is unavailable.")
        self.register(calendar, "View Due Reminders", "&View Due Reminders",
                      self.view_due_reminders, aliases="alerts snooze dismiss join",
                      reason=lambda: "" if self.reminder_scheduler else "Reminders are unavailable.")
        self.register(calendar, "iCloud Calendar", "Open iCloud &Calendar...",
                      self.open_icloud, aliases="apple caldav connect events")
        self.register(calendar, "DAV Calendar", "Open &DAV Calendar...",
                      self.open_dav_calendar, aliases="fastmail caldav custom server",
                      reason=lambda: "" if self.preferences_path else "Account storage is unavailable.")
        if features.SHOW_REMOTE_CALENDARS:
            self.register(calendar, "Outlook Calendar", "&Outlook Calendar", self.open_outlook,
                          aliases="microsoft graph account",
                          reason=lambda: "" if self.database_path else "Account storage is unavailable.")
        if features.SHOW_GOOGLE_INTEGRATIONS and features.SHOW_REMOTE_CALENDARS:
            self.register(calendar, "Google Calendar", "&Google Calendar", self.open_google,
                          aliases="google read only events",
                          reason=lambda: "" if self.database_path else "Account storage is unavailable.")
        if features.SHOW_GOOGLE_INTEGRATIONS and self.preferences.beta_features_enabled:
            self.register(calendar, "Google Calendar Editor", "Google Calendar &Editor...",
                          self.open_google_beta, aliases="google test account events",
                          reason=self.google_beta_reason)
        bar.Append(calendar, "&Calendar")
        tools = wx.Menu()
        self.register(tools, "Command Palette", "&Command Palette", self.palette, "Ctrl+Shift+P",
                      "find commands")
        self.register(tools, "Test Notification", "&Test Notification", self.notify_test,
                      aliases="windows alerts")
        self.register(tools, "All Contacts", "&All Contacts...",
                      self.open_unified_contacts, aliases="combined contacts address books",
                      reason=lambda: "" if self.database_path else "Account storage is unavailable.")
        self.register(tools, "DAV Contacts", "Open &DAV Contacts...",
                      self.open_dav_contacts, aliases="fastmail carddav address book",
                      reason=lambda: "" if self.preferences_path else "Account storage is unavailable.")
        if features.SHOW_GOOGLE_INTEGRATIONS and self.preferences.beta_features_enabled:
            self.register(tools, "Google Contacts", "&Google Contacts...",
                          self.open_google_contacts, aliases="google people address book",
                          reason=self.google_beta_reason)
        bar.Append(tools, "&Tools")
        help_menu = wx.Menu()
        # No F1 here: F1 is context help for the focused control (bind_context_help
        # consumes it in the char hook, before any menu accelerator), so a menu row
        # advertising F1 would promise a key that never opens the guide.
        self.register(help_menu, "User Guide and Keyboard Shortcuts", "&User Guide",
                      self.help, aliases="help shortcuts F1")
        self.register(help_menu, "What's New", "What's &New", self.whats_new,
                      aliases="changes features")
        self.register(help_menu, "Open Project Releases Page", "Open Project &Releases Page...",
                      self.check_releases, "Ctrl+Alt+U",
                      "GitHub changelog website")
        self.register(help_menu, "Check for Updates", "&Check for Updates...",
                      self.check_for_updates, aliases="update updater signed metadata")
        self.register(help_menu, "Get Help from Support", "&Get Help from Support...",
                      self.get_support, "Ctrl+Alt+F2", "email help feedback")
        self.register(help_menu, "Privacy Policy", "Privacy Polic&y...", self.privacy_policy,
                      aliases="privacy data use website")
        self.register(help_menu, "Test Screen Reader Speech", "&Test Screen Reader Speech",
                      self.test_speech, aliases="nvda jaws narrator braille announce voice")
        self.register(help_menu, "About", "&About", self.about)
        self.register(
            help_menu, "Open Log Folder", "Open Log &Folder", self.open_log_folder,
            aliases="diagnostics logs", reason=self.log_folder_reason,
        )
        bar.Append(help_menu, "&Help")
        self.SetMenuBar(bar)

    def execute(self, command: Command) -> None:
        reason = command.reason()
        if reason:
            wx.MessageBox(reason, "Command unavailable", wx.OK | wx.ICON_INFORMATION, self)
            return
        self.run_handler(command.handler)

    def run_handler(self, handler) -> None:
        try:
            handler()
        except (ValueError, sqlite3.Error, OSError) as exc:
            wx.MessageBox(str(exc), "Perspective Meetings", wx.OK | wx.ICON_ERROR, self)

    def folder_path(self, folder_id: str | None) -> str:
        folders = {f["id"]: f for f in self.folders}
        names, seen = [], set()
        while folder_id:
            if folder_id in seen:
                names.append("[cycle]")
                break
            seen.add(folder_id)
            folder = folders.get(folder_id)
            if folder is None:
                names.append("[missing folder]")
                break
            names.append(folder["name"])
            folder_id = folder["parent_id"]
        return " / ".join(reversed(names)) or "Top level"

    def can_parent_folder(self, folder_id: str, candidate_id: str | None) -> bool:
        parents = {folder["id"]: folder["parent_id"] for folder in self.folders}
        seen = set()
        while candidate_id is not None:
            if candidate_id == folder_id or candidate_id in seen or candidate_id not in parents:
                return False
            seen.add(candidate_id)
            candidate_id = parents[candidate_id]
        return True

    def refresh_locations(self, selected: str | None = None) -> None:
        if selected is None and self.location.GetSelection() != wx.NOT_FOUND:
            selected = self.folder_keys[self.location.GetSelection()]
        self.folders = self.library.list_folders()
        self.folder_keys = ["all", "root", "trash"] + [f["id"] for f in self.folders]
        self._meeting_selections = {
            key: value for key, value in self._meeting_selections.items()
            if key in self.folder_keys
        }
        self.location.Set(["All Meetings", "Top level", "Trash"] +
                          [self.folder_path(f["id"]) for f in self.folders])
        self.location.SetSelection(self.folder_keys.index(selected) if selected in self.folder_keys else 0)

    def current_key(self) -> str:
        return self.folder_keys[self.location.GetSelection()]

    def current_folder(self) -> str | None:
        key = self.current_key()
        return None if key in ("all", "root", "trash") else key

    def select_location(self, key: str) -> None:
        self.location.SetSelection(self.folder_keys.index(key))
        self.refresh()
        self.list.SetFocus()

    def show_location(self, key: str) -> None:
        if self.switch_view("meetings"):
            self.select_location(key)

    def refresh(self, selected_id: str | None = None) -> None:
        key = self.current_key()
        explicit_selection = selected_id is not None
        if selected_id is None:
            current = self.selected()
            selected_id = self._meeting_selections.get(key, current["id"] if current else None)
        query = self.search.GetValue()
        selected_folder = self.child_folders.GetSelection()
        selected_folder_id = (self.child_folder_ids[selected_folder]
                              if selected_folder != wx.NOT_FOUND
                              and selected_folder < len(self.child_folder_ids) else None)
        if key == "trash":
            children = []
        else:
            parent_id = None if key in ("all", "root") else key
            folder_ids = {folder["id"] for folder in self.folders}
            children = [
                folder for folder in self.folders
                if folder["parent_id"] == parent_id
                or (parent_id is None and folder["parent_id"] not in folder_ids)
            ]
        self.child_folder_ids = [folder["id"] for folder in children]
        counts = self.library.folder_meeting_counts() if children else {}
        self.child_folders.Set([
            f'{folder["name"]} - {counts.get(folder["id"], 0)} '
            f'{"meeting" if counts.get(folder["id"], 0) == 1 else "meetings"}'
            for folder in children
        ])
        if children:
            index = (self.child_folder_ids.index(selected_folder_id)
                     if selected_folder_id in self.child_folder_ids else 0)
            self.child_folders.SetSelection(index)
        self.open_folder_button.Enable(bool(children))
        self.up_folder_button.Enable(self.current_folder() is not None)
        if key == "trash":
            records = [r for r in self.library.list_meetings(include_deleted=True) if r["deleted"]]
            if query:
                needle = query.casefold()
                records = [r for r in records if needle in r["name"].casefold()]
        else:
            records = self.library.search(query)
            if key == "root":
                records = [r for r in records if r["folder_id"] is None]
            elif key != "all":
                records = [r for r in records if r["folder_id"] == key]
        self.records = records
        self.list.Set([f'{r["name"]} — {self.folder_path(r["folder_id"])}' for r in records])
        index = next((i for i, r in enumerate(records) if r["id"] == selected_id), None)
        if records:
            self.list.SetSelection(index if index is not None else 0)
            if explicit_selection or key not in self._meeting_selections or (index is None and not query):
                self._meeting_selections[key] = self.selected()["id"]
        elif not query:
            self._meeting_selections.pop(key, None)
        self.update_meeting_actions()
        location = self.location.GetStringSelection()
        if self.current_view == "meetings":
            account = " - My Techopolis" if self.cloud else ""
            self.SetTitle(f"{location}{account} - Perspective Meetings")
        summary = (f"{location}: {len(records)} {'meeting' if len(records) == 1 else 'meetings'}, "
                   f"{len(children)} {'subfolder' if len(children) == 1 else 'subfolders'}")
        self.SetStatusText(summary)
        self.location_summary.SetLabelText(summary)
        self.location_summary.GetParent().Layout()
        previous = self._announced_location
        self._announced_location = (key, location)
        if previous is not None and previous != self._announced_location:
            wx.CallAfter(self.announce_location, self._announced_location)

    def announce_location(self, location: tuple[str, str]) -> None:
        if (self and not self.IsBeingDeleted() and self._announced_location == location
                and self.IsShownOnScreen()):
            wx.Accessible.NotifyEvent(
                wx.ACC_EVENT_SYSTEM_ALERT, self.location_summary, wx.OBJID_CLIENT, wx.ACC_SELF
            )

    def update_meeting_actions(self) -> None:
        self.action_buttons["details"].Enable(not self.selected_reason())
        self.action_buttons["join"].Enable(not self.join_reason())

    def on_meeting_selected(self, _event: wx.CommandEvent) -> None:
        record = self.selected()
        if record:
            self._meeting_selections[self.current_key()] = record["id"]
        self.update_meeting_actions()

    def reload(self) -> None:
        self.refresh_locations()
        self.refresh()

    def refresh_current_view(self) -> None:
        if self.current_view == "meetings":
            self.reload()
            sync = getattr(self, "cloud", None) or self.folder_sync
            if not sync.reason():
                sync.sync_now()
        elif self.current_view == "events":
            self.view_panels["events"].on_refresh(None)
        else:
            panel = self.view_panels["contacts"]
            if panel.book is None:
                panel.on_find_books(None)
            else:
                panel.on_refresh(None)

    def selected(self) -> dict | None:
        index = self.list.GetSelection()
        return self.records[index] if index != wx.NOT_FOUND and index < len(self.records) else None

    def meeting_view_reason(self) -> str:
        return "" if self.current_view == "meetings" else "Switch to the Meetings view first."

    def selected_reason(self) -> str:
        return self.meeting_view_reason() or ("" if self.selected() else "Select a meeting first.")

    def active_reason(self) -> str:
        reason = self.meeting_view_reason()
        if reason:
            return reason
        record = self.selected()
        if not record:
            return "Select a meeting first."
        return "Restore this meeting from Trash first." if record["deleted"] else ""

    def schedule_selected_reason(self) -> str:
        reason = self.active_reason()
        if reason:
            return reason
        if self.database_path is None:
            return "Local calendar storage is unavailable."
        return ""

    def trashed_reason(self) -> str:
        reason = self.meeting_view_reason()
        if reason:
            return reason
        record = self.selected()
        return "" if record and record["deleted"] else "Select a meeting in Trash."

    def join_reason(self) -> str:
        reason = self.active_reason()
        if reason:
            return reason
        return "" if validate_url(self.selected()["url"]) else "Edit the invalid meeting link first."

    def folder_reason(self) -> str:
        return self.meeting_view_reason() or (
            "" if self.current_folder() else "Select a folder in Location first.")

    def preferences_reason(self) -> str:
        if not self.preferences_path:
            return "Preferences storage is unavailable."
        return "Preferences could not be loaded; fix the preferences file first." if self.preferences_error else ""

    def child_folder_reason(self) -> str:
        reason = self.meeting_view_reason()
        if reason:
            return reason
        index = self.child_folders.GetSelection()
        return "" if 0 <= index < len(self.child_folder_ids) else "Select a subfolder first."

    def new_meeting(self) -> None:
        with MeetingDialog(self) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.refresh()
                meeting_id = dialog.saved_id
                invitation_used = getattr(dialog, "invitation_used", False)
                occurrence = getattr(dialog, "invitation_occurrence", None)
                repeat = getattr(dialog, "invitation_repeat", None)
                invitation_link = getattr(dialog, "invitation_link", None)
            else:
                return
        if invitation_used and occurrence is not None and meeting_id is not None:
            self._offer_local_event(meeting_id, occurrence, repeat, invitation_link)
        if self.preferences.icloud_draft_after_meeting and self.icloud_calendar_session is None:
            self.SetStatusText(
                "Meeting saved. No verified iCloud calendar session is connected."
            )
        elif meeting_id is not None and self.preferences.icloud_draft_after_meeting:
            from .icloud_ui import open_icloud

            try:
                record = self._current_active_meeting(meeting_id)
                draft = {"name": record["name"], "url": record["url"]}
                if invitation_used:
                    if wx.MessageBox(
                        "Open an unsaved iCloud event draft? You will need to review it "
                        "and enter an end time. No event or invitation is created now.",
                        "Open iCloud draft?", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                        self,
                    ) != wx.YES:
                        return
                    if occurrence is not None and record["url"] == invitation_link:
                        draft["occurrence"] = occurrence
                        if repeat is not None:
                            draft["repeat"] = repeat
                    if (not self.preferences.icloud_draft_after_meeting
                            or self.icloud_calendar_session is None):
                        self.SetStatusText("Meeting saved. No verified iCloud calendar session is connected.")
                        return
                    open_icloud(self, meeting=draft, require_session=True)
                else:
                    open_icloud(self, meeting=draft)
            except (OSError, ValueError, RuntimeError, sqlite3.Error):
                wx.MessageBox(
                    "The meeting was saved, but its iCloud event draft could not be opened.",
                    "iCloud event draft", wx.OK | wx.ICON_ERROR, self,
                )

    @staticmethod
    def _local_occurrence(occurrence):
        """Return (occurrence for the local editor, its local start, zone known)."""
        start, zone = occurrence.start, getattr(occurrence, "zone", None)
        if zone and start.tzinfo is None:
            from zoneinfo import ZoneInfo

            start = start.replace(tzinfo=ZoneInfo(zone))
            occurrence = type(occurrence)(start, zone)
        local = start.astimezone() if start.tzinfo is not None else start
        return occurrence, local, start.tzinfo is not None

    def _offer_local_event(self, meeting_id, occurrence, repeat, invitation_link) -> None:
        """Ask whether to open an unsaved local Calendar event for a pasted invitation."""
        if self.database_path is None:
            return
        asked = False
        try:
            record = self._current_active_meeting(meeting_id)
            if record["url"] != invitation_link:
                return
            occurrence, local, zone_known = self._local_occurrence(occurrence)
            when = (f"{local:%A}, {local:%B} {local.day}, {local.year} at "
                    + local.strftime("%I:%M %p").lstrip("0"))
            when += (" your time" if zone_known
                     else " (the invitation's time zone is unknown)")
            repeat_text = ""
            if repeat is not None:
                try:
                    repeat_text = ", repeating " + repeat.describe()
                except (AttributeError, TypeError, ValueError):
                    repeat_text = ""
            asked = True
            answer = wx.MessageBox(
                f"Create a local Calendar event for {record['name']} on {when}{repeat_text}? "
                "You can review it before saving.",
                "Create local Calendar event?", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
                self,
            )
            if answer == wx.YES:
                from .calendar_ui import open_calendar

                meeting = {"name": record["name"], "url": record["url"],
                           "occurrence": occurrence}
                if repeat is not None:
                    meeting["repeat"] = repeat
                open_calendar(self, self.database_path, meeting=meeting, quick=True)
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            asked = True
            wx.MessageBox(
                "The meeting was saved, but its local Calendar event could not be opened.",
                "Local Calendar event", wx.OK | wx.ICON_ERROR, self,
            )
        finally:
            if asked and self.current_view == "meetings" and not self.IsBeingDeleted():
                self.list.SetFocus()

    def edit_meeting(self) -> None:
        if self.active_reason():
            return
        record = self.selected()
        with MeetingDialog(self, record) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.refresh(record["id"])

    def new_folder(self) -> None:
        folder_id = None
        with wx.TextEntryDialog(self, "Folder name:", "New Folder") as dialog:
            bind_context_help(
                dialog, {
                    first_child(dialog, wx.TextCtrl): (
                        "Type the new folder's name. It must not match another folder in the "
                        "same place."
                    ),
                    **standard_buttons(
                        dialog,
                        ok="Create the folder. If the name cannot be used, a message says why "
                           "and this window stays open so you can change it.",
                        cancel="Close without creating a folder.",
                    ),
                },
                "Enter a folder name and choose OK to create it in the selected folder, "
                "or at the top level if no folder is selected. Cancel leaves it unchanged.",
                title="New Folder Help",
            )
            while dialog.ShowModal() == wx.ID_OK:
                try:
                    folder_id = self.library.add_folder(dialog.GetValue(), self.current_folder())
                except (ValueError, sqlite3.Error, OSError) as exc:
                    wx.MessageBox(str(exc), "Could not create folder", wx.OK | wx.ICON_ERROR, dialog)
                    continue
                break
        if folder_id is not None:
            self.refresh_locations("root" if self.current_key() == "trash" else None)
            self.refresh()
            self.child_folders.SetSelection(self.child_folder_ids.index(folder_id))
            self.child_folders.SetFocus()

    def edit_folder(self) -> None:
        folder_id = self.current_folder()
        if folder_id is None:
            return
        self.edit_folder_id(folder_id)

    def edit_child_folder(self) -> None:
        if self.child_folder_reason():
            return
        self.edit_folder_id(self.child_folder_ids[self.child_folders.GetSelection()])

    def edit_folder_id(self, folder_id: str) -> None:
        folder = next((f for f in self.folders if f["id"] == folder_id), None)
        if folder is None:
            raise ValueError("The selected folder no longer exists. Refresh and try again.")
        with FolderDialog(self, folder) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                self.refresh_locations()
                self.refresh()

    def open_child_folder(self) -> None:
        index = self.child_folders.GetSelection()
        if index == wx.NOT_FOUND or index >= len(self.child_folder_ids):
            raise ValueError("Select a subfolder first.")
        self.select_location(self.child_folder_ids[index])
        if self.child_folder_ids:
            self.child_folders.SetFocus()

    def parent_folder(self) -> None:
        folder_id = self.current_folder()
        if folder_id is None:
            return
        folder = next((f for f in self.folders if f["id"] == folder_id), None)
        parent_id = folder["parent_id"] if folder else None
        self.select_location(parent_id if parent_id in self.folder_keys else "root")
        if folder_id in self.child_folder_ids:
            self.child_folders.SetSelection(self.child_folder_ids.index(folder_id))
        self.child_folders.SetFocus()

    def delete_folder(self) -> None:
        folder_id = self.current_folder()
        if folder_id is None:
            return
        self.delete_folder_id(folder_id)

    def delete_child_folder(self) -> None:
        if self.child_folder_reason():
            return
        self.delete_folder_id(self.child_folder_ids[self.child_folders.GetSelection()])

    def delete_folder_id(self, folder_id: str) -> None:
        folder = next((f for f in self.folders if f["id"] == folder_id), None)
        if folder is None:
            raise ValueError("The selected folder no longer exists. Refresh and try again.")
        if wx.MessageBox(f'Delete "{folder["name"]}"? Its meetings and child folders move '
                         "to its parent.",
                         "Delete Folder", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) == wx.YES:
            current = self.current_key()
            self.library.delete_folder(folder_id)
            if current == folder_id:
                current = folder["parent_id"] or "root"
            self.refresh_locations(current)
            self.refresh()

    def move_meeting(self) -> None:
        if self.active_reason():
            return
        record = self.selected()
        ids = [None] + [f["id"] for f in self.folders]
        choices = ["Top level"] + [self.folder_path(f["id"]) for f in self.folders]
        with wx.SingleChoiceDialog(self, "Choose a destination:", "Move Meeting", choices) as dialog:
            bind_context_help(
                dialog, {
                    first_child(dialog, wx.ListBox): (
                        "Use the arrow keys to choose where the meeting goes. Top level keeps "
                        "it outside every folder."
                    ),
                    **standard_buttons(
                        dialog,
                        ok="Move the meeting to the selected folder.",
                        cancel="Close without moving the meeting.",
                    ),
                },
                "Choose the destination folder and select OK to move the meeting. "
                "Choose Cancel to leave it where it is.",
                title="Move Meeting Help",
            )
            if dialog.ShowModal() == wx.ID_OK:
                self.library.edit_meeting(record["id"], record["name"], record["url"],
                                          ids[dialog.GetSelection()])
                self.refresh(record["id"])

    def delete_meeting(self) -> None:
        if self.active_reason():
            return
        record = self.selected()
        if wx.MessageBox(f'Move "{record["name"]}" to Trash?', "Delete Meeting",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) == wx.YES:
            self.library.delete_meeting(record["id"])
            self.refresh()

    def restore_meeting(self) -> None:
        if self.trashed_reason():
            return
        self.library.restore_meeting(self.selected()["id"])
        self.refresh()

    def details(self) -> None:
        record = self.selected()
        if not record:
            wx.MessageBox("Select a meeting first.", "Meeting Details", wx.OK, self)
            return
        provider = detect_meeting_provider(record["url"])
        wx.MessageBox(f'{record["name"]}\nFolder: {self.folder_path(record["folder_id"])}\n'
                      f'Meeting type: {provider}\n'
                      f'Link: {record["url"]}\n\nLinks may contain passwords.',
                      "Meeting Details", wx.OK | wx.ICON_INFORMATION, self)

    def join(self) -> None:
        reason = self.join_reason()
        if reason:
            wx.MessageBox(reason, "Cannot join", wx.OK | wx.ICON_INFORMATION, self)
            return
        selected_id = self.selected()["id"]
        record = next((r for r in self.library.list_meetings() if r["id"] == selected_id), None)
        if not record or not validate_url(record["url"]):
            self.reload()
            wx.MessageBox("The meeting was deleted or its link is no longer valid.",
                          "Cannot join", wx.OK | wx.ICON_INFORMATION, self)
            return
        os.startfile(record["url"].strip())

    def copy_link(self) -> None:
        if self.active_reason():
            return
        if not confirm(self, "copy-meeting-link",
                       "The link may contain a password. Copy it to the clipboard?",
                       "Copy Meeting Link"):
            return
        if not wx.TheClipboard.Open():
            raise OSError("Could not open the clipboard. Please try again.")
        try:
            if not wx.TheClipboard.SetData(wx.TextDataObject(self.selected()["url"])):
                raise OSError("Could not copy the meeting link.")
        finally:
            wx.TheClipboard.Close()
        self.SetStatusText("Meeting link copied. It may contain a password.")

    def backup(self) -> None:
        if not confirm(self, "backup-library",
                       "This backup contains private meeting links and is not encrypted. "
                       "Local calendar events are not included. Continue?", "Back Up Library"):
            return
        with wx.FileDialog(self, "Save backup", wildcard="SQLite database (*.sqlite3)|*.sqlite3",
                           defaultFile="perspective-backup.sqlite3",
                           style=wx.FD_SAVE) as dialog:
            if dialog.ShowModal() == wx.ID_OK:
                destination = Path(dialog.GetPath())
                if destination.exists():
                    raise ValueError("Choose a new backup file; existing files are not overwritten.")
                self.library.backup(destination)
                self.SetStatusText("Backup saved. Keep it private.")

    def backup_combined(self) -> None:
        from .combined_backup_ui import open_backup

        open_backup(self)

    def restore_combined(self) -> None:
        from .combined_backup_ui import open_restore

        open_restore(self)

    def backup_icloud_contacts(self) -> None:
        from .icloud_contacts_ui import backup_icloud_contacts

        backup_icloud_contacts(self)

    def restore_backup(self) -> None:
        with wx.FileDialog(self, "Choose meeting-library backup",
                           wildcard="SQLite database (*.sqlite3)|*.sqlite3",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            source = Path(dialog.GetPath())
        from . import folder_sync_journal

        sync_warning = (
            " These changes will be queued for the shared meeting folder and can "
            "replace or remove meetings on other connected devices."
            if folder_sync_journal.configured(self.library._db) else ""
        )
        if wx.MessageBox(
            "Restore this meeting-library backup? This replaces all current meetings and "
            "folders, including Trash. Local calendar events are not affected. "
            "Create a current backup first if you need to keep them." + sync_warning,
            "Restore Backup", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        self.library.restore_backup(source)
        self.reload()
        self.SetStatusText("Meeting library restored from backup.")
        wx.MessageBox("Meeting library restored.", "Restore complete",
                      wx.OK | wx.ICON_INFORMATION, self)

    def local_only(self):
        return "Sign out of My Techopolis to use your local library." if self.cloud else ""

    def cloud_only(self):
        return "" if self.cloud else "Sign in to My Techopolis first."

    def sign_in_reason(self):
        if self.database_path is None:
            return "Cloud sync requires persistent storage."
        return self.meeting_view_reason() or self.local_only()

    def _switch_library(self, cloud):
        self.cloud = cloud
        self.library = cloud.library if cloud else self.local_library
        self.folder_sync._drop_queued()
        self._meeting_selections.clear()
        self.records.clear()
        self.search.ChangeValue("")
        self.refresh_locations("all")
        self.refresh()
        self.folder_sync._update_controls()
        if self.current_view == "meetings":
            self.list.SetFocus()

    def sign_in(self):
        with SignInDialog(self) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            cloud = CloudSync(self, *dialog.result)
        self._switch_library(cloud)
        cloud.start()
        from . import speech
        speech.announce("Signed in. My Techopolis cloud library open.",
                        self.folder_sync.label, delay_ms=200)

    def sign_out(self, *, expired=False):
        if not self.cloud:
            return
        if not expired and self.library.pending and wx.MessageBox(
            "Pending changes, and a readable copy of your cloud library, will stay "
            "on this PC until you sign in again and they are sent. "
            "An upload already sent may finish. Sign out?",
            "My Techopolis", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self,
        ) != wx.YES:
            return
        removed = self.cloud.close()
        self._switch_library(None)
        from . import speech
        speech.announce("Signed out. Local library open.", self.folder_sync.label, delay_ms=200)
        if not removed:
            wx.MessageBox(
                "You are signed out, but the readable copy of your cloud library could not be "
                "removed from this PC. Delete the my-techopolis folder in the app data folder.",
                "My Techopolis", wx.OK | wx.ICON_WARNING, self)

    def copy_local(self):
        self.cloud.copy_local()

    def import_meetings(self) -> None:
        from .transfer import import_archive, prepare_import, preview_import

        with wx.FileDialog(self, "Import Perspective Meetings JSON",
                           wildcard="JSON files (*.json)|*.json",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = Path(dialog.GetPath())
        archive = prepare_import(path)
        preview = preview_import(self.library, archive)
        if self.cloud:
            if not confirm_import(self, preview):
                return
        elif not confirm(self, "import-meetings",
            f'Meetings to add: {preview["meetings_added"]}.\n'
            f'Already saved or in Trash: {preview["meetings_skipped"]}.\n'
            f'Folders to add: {preview["folders_added"]}.\n\n'
            "Existing meetings and folders will be kept. Import this file?",
            "Import Meetings",
        ):
            return
        result = import_archive(self.library, archive)
        self.reload()
        message = (f'Meetings added: {result["meetings_added"]}. '
                   f'Already saved or in Trash: {result["meetings_skipped"]}. '
                   f'Folders added: {result["folders_added"]}.')
        self.SetStatusText(message)
        wx.MessageBox(message, "Import complete", wx.OK | wx.ICON_INFORMATION, self)

    def export_meetings(self) -> None:
        from .transfer import export_file

        if not confirm(self, "export-meetings",
            "Export all active meetings and folders? Links may contain passwords. "
            "The JSON file is not encrypted; keep it private.",
            "Export Meetings",
        ):
            return
        with wx.FileDialog(self, "Export Perspective Meetings JSON",
                           wildcard="JSON files (*.json)|*.json",
                           defaultFile="perspective-meetings.json", style=wx.FD_SAVE) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            destination = Path(dialog.GetPath())
        export_file(self.library, destination)
        self.SetStatusText("Meetings exported. Keep the file private.")
        wx.MessageBox("Meetings exported. Keep the file private.",
                      "Export complete", wx.OK | wx.ICON_INFORMATION, self)

    def export_selected_meeting(self) -> None:
        _record_diagnostic_event("meeting_export", status="started")
        try:
            selected = self.selected()
            if selected is None or self.active_reason():
                raise ValueError(self.active_reason() or "Select a meeting first.")
            meeting_id = selected["id"]
            self._current_active_meeting(meeting_id)
            if not confirm(self, "export-selected-meeting",
                "Export the selected meeting? Its full link may contain a password. "
                "The JSON file is not encrypted; keep it private.",
                "Export Selected Meeting",
            ):
                _record_diagnostic_event("meeting_export", status="cancelled")
                return
            with wx.FileDialog(
                self, "Export Selected Perspective Meeting",
                wildcard="JSON files (*.json)|*.json",
                defaultFile="perspective-meeting.json", style=wx.FD_SAVE,
            ) as dialog:
                if dialog.ShowModal() != wx.ID_OK:
                    _record_diagnostic_event("meeting_export", status="cancelled")
                    return
                destination = Path(dialog.GetPath())
            self._current_active_meeting(meeting_id)
            from .transfer import export_file

            export_file(self.library, destination, meeting_ids=[meeting_id])
            self.SetStatusText("Selected meeting exported. Keep the file private.")
            wx.MessageBox(
                "Selected meeting exported. Keep the file private.",
                "Export complete", wx.OK | wx.ICON_INFORMATION, self,
            )
        except (OSError, ValueError, sqlite3.Error):
            _record_diagnostic_event("meeting_export", status="failed")
            raise
        _record_diagnostic_event("meeting_export", status="success")

    def _current_active_meeting(self, meeting_id: str) -> dict:
        record = next(
            (row for row in self.library.list_meetings(include_deleted=True)
             if row["id"] == meeting_id),
            None,
        )
        if record is None or record["deleted"]:
            raise ValueError("The selected meeting is no longer available. Refresh and select it again.")
        return record

    def palette(self) -> None:
        focus = wx.Window.FindFocus()
        with Palette(self) as dialog:
            dialog.ShowModal()
            command = dialog.chosen
        if focus:
            focus.SetFocus()
        if command:
            self.execute(command)

    def show_preferences(self) -> None:
        reason = self.preferences_reason()
        if reason:
            raise ValueError(reason)
        with PreferencesDialog(self) as dialog:
            dialog.ShowModal()

    def notify_test(self) -> None:
        if not confirm(self, "test-notification",
            "Request a Windows test notification? Delivery depends on Windows notification settings.",
            "Test Notification",
        ):
            return
        from wx.adv import NotificationMessage

        notification = NotificationMessage(
            "Perspective Meetings", "This is a test notification.", parent=self
        )
        if not notification.Show():
            raise OSError("Windows could not request the test notification.")
        self.test_notification = notification
        wx.MessageBox(
            "The notification was requested. Windows settings determine whether it is displayed.",
            "Test Notification", wx.OK | wx.ICON_INFORMATION, self,
        )

    def notify_due_reminder(self) -> None:
        if not self.preferences.reminder_notifications:
            return
        try:
            from wx.adv import NotificationMessage

            notification = NotificationMessage(
                "Perspective Meetings",
                "A reminder is due. Open Perspective Meetings to review it.",
                parent=self,
            )
            if not notification.Show():
                raise OSError("The Windows notification request was declined.")
        except (ImportError, AttributeError, OSError, RuntimeError) as exc:
            raise OSError(
                "The Windows reminder notification could not be requested."
            ) from exc
        self.reminder_notification = notification

    def apply_preferences(self, preferences: Preferences) -> None:
        reason = self.preferences_reason()
        if reason:
            raise ValueError(reason)
        candidate = None
        if preferences.minimize_to_tray and self.tray is None:
            from .tray import AppTray
            candidate = AppTray(self)
        startup_changed = preferences.start_at_sign_in != self.preferences.start_at_sign_in
        startup_snapshot = None
        startup_updated = False
        try:
            if startup_changed:
                startup_snapshot = get_startup_registration()
                set_startup_registration(preferences.start_at_sign_in)
                startup_updated = True
            save_preferences(self.preferences_path, preferences)
        except (OSError, ValueError):
            if candidate is not None:
                candidate.Destroy()
            if startup_updated:
                try:
                    restore_startup_registration(startup_snapshot)
                except OSError as rollback_error:
                    raise OSError(
                        "Could not save preferences, and the previous sign-in startup "
                        "registration could not be restored. Review Preferences before "
                        "changing startup again."
                    ) from rollback_error
            raise
        if not preferences.minimize_to_tray and self.tray is not None:
            self.tray.Destroy()
            self.tray = None
        elif candidate is not None:
            self.tray = candidate
        beta_changed = self.preferences.beta_features_enabled != preferences.beta_features_enabled
        if not preferences.icloud_draft_after_meeting:
            self.close_icloud_session()
        self.preferences = preferences
        if self.reminder_scheduler is not None:
            self.reminder_scheduler.preferences_changed()
        self.SetStatusText(
            "Preferences saved. Restart to update the Google integrations menu."
            if beta_changed and features.SHOW_GOOGLE_INTEGRATIONS else "Preferences saved."
        )

    def restore_from_tray(self) -> None:
        self.Show()
        self.Iconize(False)
        self.Raise()
        focus = self._focus_before_tray
        self._focus_before_tray = None
        if focus is not None and not focus.IsBeingDeleted() and focus.IsEnabled():
            focus.SetFocus()
        else:
            self.list.SetFocus()

    def _remember_tray_focus(self) -> None:
        focus = wx.Window.FindFocus()
        if focus is not None and focus is not self:
            self._focus_before_tray = focus

    def open_calendar_from_tray(self) -> None:
        self.restore_from_tray()
        self.run_handler(self.open_calendar)

    def preferences_from_tray(self) -> None:
        self.restore_from_tray()
        self.run_handler(self.show_preferences)

    def reminders_from_tray(self) -> None:
        self.restore_from_tray()
        self.run_handler(self.open_reminders)

    def exit_app(self) -> None:
        self.Close()

    def open_calendar(self) -> None:
        if self.database_path is None:
            raise ValueError("Calendar storage is unavailable.")
        self.switch_view("events")

    def open_calendar_source(self, source: str) -> None:
        if self.database_path is None:
            raise ValueError("Calendar storage is unavailable.")
        if self.switch_view("events"):
            panel = self.view_panels["events"]
            panel.source_choice.SetStringSelection(source)
            panel.on_source_choice(None)

    def _contacts_view_account(self):
        from .icloud_account import account_for_window
        from .icloud_contacts_ui import ContactsSignInDialog

        account = account_for_window(self)
        if account and account["password"]:
            return account
        with ContactsSignInDialog(self, account) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return None
            email = dialog.email.GetValue()
            password = dialog.password.GetValue()
            dialog.password.Clear()
            return {"email": email, "password": password}

    def _create_view(self, view, account=None):
        if view == "events":
            if self.database_path is None:
                raise ValueError("Calendar storage is unavailable.")
            from .calendar_store import CalendarStore
            from .calendar_ui import CalendarPanel

            store = CalendarStore(self.database_path)
            try:
                panel = CalendarPanel(self, store, data_dir=self.database_path.parent,
                                      meeting_database=self.database_path)
            except BaseException:
                store.close()
                raise
            self.calendar_view_store = store
            return panel
        if view == "contacts":
            from .icloud_contacts_ui import ContactsPanel
            from .lazy_client import lazy_icloud_client

            # The iCloud libraries are imported and the client is built on the
            # contacts worker thread, so the window never freezes here.
            client = lazy_icloud_client(account["email"], account["password"])
            try:
                panel = ContactsPanel(self, client)
            except BaseException:
                client.close()
                raise
            self.contacts_view_client = client
            return panel
        raise ValueError("Choose a supported view.")

    def switch_view(self, view):
        if view not in ("meetings", "events", "contacts"):
            raise ValueError("Choose a supported view.")
        if view == self.current_view:
            return True
        account = None
        if view == "contacts" and view not in self.view_panels:
            account = self._contacts_view_account()
            if account is None:
                return False
        current = self.view_panels[self.current_view]
        if self.current_view != "meetings" and not current.can_leave():
            return False
        if view not in self.view_panels:
            panel = self._create_view(view, account)
            self.view_panels[view] = panel
            self.view_sizer.Add(panel, 1, wx.EXPAND)
        target = self.view_panels[view]
        current.Hide()
        target.Show()
        self.current_view = view
        self.Layout()
        if view == "meetings":
            self.refresh()
            self.list.SetFocus()
        elif view == "events":
            self.SetTitle("Events - Perspective Meetings")
            target.agenda_date.SetFocus()
        else:
            self.SetTitle("iCloud Contacts - Perspective Meetings")
            focus = (target.search_contacts if target.search_contacts.IsEnabled() else
                     target.book_choice if target.book_choice.IsEnabled() else target.status)
            focus.SetFocus()
        return True

    def schedule_selected_meeting(self) -> None:
        reason = self.active_reason()
        if reason:
            raise ValueError(reason)
        if self.database_path is None:
            raise ValueError("Calendar storage is unavailable.")
        selected = self.selected()
        if selected is None:
            raise ValueError("Select a meeting first.")
        record = self._current_active_meeting(selected["id"])
        from .calendar_ui import open_calendar

        open_calendar(
            self,
            self.database_path,
            meeting={"name": record["name"], "url": record["url"]},
            quick=True,
        )

    def open_reminders(self) -> None:
        if self.database_path is None:
            raise ValueError("Calendar storage is unavailable.")
        from .reminder_ui import open_reminders

        open_reminders(self, self.database_path)

    def view_due_reminders(self) -> None:
        if self.reminder_scheduler is None:
            raise ValueError("Reminders are unavailable.")
        self.reminder_scheduler.show_current()

    def open_icloud_setup(self) -> None:
        from .icloud_setup import open_icloud_setup

        open_icloud_setup(self)

    def open_icloud(self) -> None:
        from .icloud_ui import open_icloud

        open_icloud(self)

    def open_dav_calendar(self) -> None:
        from .dav_calendar_ui import open_dav_calendar

        open_dav_calendar(self, self.preferences_path.parent)

    def open_dav_contacts(self) -> None:
        from .dav_calendar_ui import open_dav_contacts

        open_dav_contacts(self, self.preferences_path.parent)

    def open_unified_contacts(self) -> None:
        from .unified_contacts_ui import open_unified_contacts

        open_unified_contacts(
            self, self.database_path.parent,
            google_enabled=(features.SHOW_GOOGLE_INTEGRATIONS
                            and self.preferences.beta_features_enabled),
        )

    def close_icloud_session(self) -> None:
        if self.icloud_calendar_session is not None:
            self.icloud_calendar_session.close()
            self.icloud_calendar_session = None

    def open_icloud_contacts(self) -> None:
        self.switch_view("contacts")

    def schedule_selected_icloud_meeting(self) -> None:
        reason = self.active_reason()
        if reason:
            raise ValueError(reason)
        selected = self.selected()
        if selected is None:
            raise ValueError("Select a meeting first.")
        record = self._current_active_meeting(selected["id"])
        from .icloud_ui import open_icloud

        open_icloud(self, meeting={"name": record["name"], "url": record["url"]})

    def export_calendar_event(self) -> None:
        reason = self.active_reason()
        if reason:
            raise ValueError(reason)
        from .ics_ui import export_meeting_event

        selected = self.selected()
        if selected is None:
            raise ValueError("Select a meeting first.")
        export_meeting_event(self, self._current_active_meeting(selected["id"]))

    def log_folder_reason(self) -> str:
        return "" if self.log_path else (
            "The diagnostics log folder is unavailable because log creation failed."
        )

    def open_log_folder(self) -> None:
        if self.log_folder_reason():
            raise ValueError(self.log_folder_reason())
        folder = self.log_path.parent
        open_folder = getattr(os, "startfile", None)
        if open_folder is None:
            raise OSError("Opening the diagnostics log folder is unavailable on this system.")
        try:
            open_folder(str(folder))
        except OSError as exc:
            raise OSError("Could not open the diagnostics log folder.") from exc

    def open_outlook(self) -> None:
        if self.database_path is None:
            raise ValueError("Account storage is unavailable.")
        from .outlook_ui import open_outlook

        open_outlook(self, self.database_path.parent, meetings_provider=self.library.list_meetings)

    def open_google(self) -> None:
        if not features.SHOW_GOOGLE_INTEGRATIONS:
            raise ValueError("Google integrations are unavailable in this release.")
        if self.database_path is None:
            raise ValueError("Account storage is unavailable.")
        from .google_ui import open_google

        open_google(self, self.database_path.parent)

    def google_beta_reason(self) -> str:
        if not features.SHOW_GOOGLE_INTEGRATIONS:
            return "Google integrations are unavailable in this release."
        if not self.preferences.beta_features_enabled:
            return "Enable Google integrations in Preferences and restart the app."
        if self.database_path is None:
            return "Account storage is unavailable."
        return ""

    def open_google_beta(self) -> None:
        reason = self.google_beta_reason()
        if reason:
            raise ValueError(reason)
        from .google_beta_ui import open_google_beta

        open_google_beta(self, self.database_path.parent)

    def open_google_contacts(self) -> None:
        reason = self.google_beta_reason()
        if reason:
            raise ValueError(reason)
        from .google_contacts_ui import open_google_contacts

        open_google_contacts(self, self.database_path.parent)

    def privacy_policy(self) -> None:
        from .google_privacy import PRIVACY_URL

        self.open_site("Open the Privacy Policy in your browser?", PRIVACY_URL)

    def start_reminders(self) -> None:
        if self.database_path is None or self.preferences_error:
            return
        from .reminder_coordinator import ReminderCoordinator

        try:
            self.reminder_scheduler = ReminderCoordinator(self, self.database_path)
            self.reminder_scheduler.start()
        except (ValueError, sqlite3.Error, OSError, RuntimeError) as exc:
            if self.reminder_scheduler is not None:
                self.reminder_scheduler.stop()
                self.reminder_scheduler = None
            wx.MessageBox(
                f"Reminders could not start: {exc}",
                "Reminders", wx.OK | wx.ICON_ERROR, self,
            )

    def read_status(self) -> None:
        text = (self.GetStatusBar().GetStatusText() if self.current_view == "meetings" else
                self.view_panels[self.current_view].status.GetValue())
        wx.MessageBox(text, "Status", wx.OK, self)

    def test_speech(self) -> None:
        """Speak a fixed phrase through the same route as status messages, then explain."""
        # Speak after the Help menu has closed, so the focus change doesn't cut it off.
        wx.CallLater(400, self._run_speech_test)

    def _run_speech_test(self) -> None:
        from . import speech

        if not self:
            return
        route = speech.self_test(self.GetStatusBar())
        reader, _, detail = route.partition(":")
        phrase = f"“{speech.SELF_TEST_PHRASE}”"
        if reader in ("prism", "accessible_output2", "uia_notification"):
            how = (f"your screen reader ({detail})" if detail
                   else "a Windows accessibility notification (used by Narrator)")
            message = (f"You should have heard {phrase} once, through {how}.\n\n"
                       "If you heard nothing, or heard it twice, please report a problem "
                       "from the Help menu.")
            status = f"Speech test sent through {how}."
        elif reader == "value_change":
            message = ("No direct speech route to your screen reader was found, so the test "
                       f"phrase {phrase} was only sent as a status change. Your screen "
                       "reader may not have said it. Status messages can still be read "
                       "with View > Read Status (F6).")
            status = "Speech test: no direct speech route found."
        else:
            message = ("No screen reader was detected, so nothing was spoken. Status "
                       "messages can still be read with View > Read Status (F6).")
            status = "Speech test: no screen reader detected."
        self.SetStatusText(status)
        wx.CallLater(2500, lambda: self and wx.MessageBox(
            message, "Screen Reader Speech Test", wx.OK | wx.ICON_INFORMATION, self))

    def help(self) -> None:
        with wx.Dialog(self, title="Perspective Meetings Guide",
                       style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER) as dialog:
            root = wx.BoxSizer(wx.VERTICAL)
            text = wx.TextCtrl(dialog, value=GUIDE, style=wx.TE_MULTILINE | wx.TE_READONLY)
            text.SetName("User guide")
            root.Add(text, 1, wx.EXPAND | wx.ALL, 8)
            root.Add(dialog.CreateStdDialogButtonSizer(wx.OK), 0, wx.EXPAND | wx.ALL, 8)
            dialog.SetSizer(root)
            dialog.SetSize(self.FromDIP((680, 500)))
            bind_context_help(
                dialog,
                {
                    text: "This read-only guide contains offline instructions and keyboard "
                          "shortcuts. F1 does not close the guide.",
                    **standard_buttons(dialog, ok="Close the guide and return to the main "
                                                  "window. Escape does the same."),
                },
                "This is the offline user guide. Read the instructions, then choose OK or "
                "press Escape to return to the application.",
                title="User Guide Help",
            )
            text.SetFocus()
            dialog.ShowModal()

    def whats_new(self) -> None:
        with wx.Dialog(self, title="What's New",
                       style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER) as dialog:
            root = wx.BoxSizer(wx.VERTICAL)
            text = wx.TextCtrl(dialog, value=WHATS_NEW,
                               style=wx.TE_MULTILINE | wx.TE_READONLY)
            root.Add(text, 1, wx.EXPAND | wx.ALL, 8)
            root.Add(dialog.CreateStdDialogButtonSizer(wx.OK), 0, wx.EXPAND | wx.ALL, 8)
            dialog.SetSizer(root)
            dialog.SetSize(self.FromDIP((680, 500)))
            bind_context_help(
                dialog,
                {
                    text: "This offline summary lists implemented features and known "
                          "limitations. It does not check for or install updates.",
                    **standard_buttons(dialog, ok="Close What's New and return to the main "
                                                  "window. Escape does the same."),
                },
                "This is the offline What's New summary. Choose OK or press Escape to return.",
                title="What's New Help",
            )
            text.SetFocus()
            dialog.ShowModal()

    def about(self) -> None:
        with wx.Dialog(self, title="About Perspective Meetings",
                       style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER) as dialog:
            root = wx.BoxSizer(wx.VERTICAL)
            root.Add(wx.StaticText(dialog, label="About Perspective &Meetings (read only):"),
                     0, wx.ALL, 10)
            text = wx.TextCtrl(
                dialog,
                value=(
                    f"Perspective Meetings for Windows {__version__}\n\n"
                    "Copyright (c) 2026 Community Access and Techopolis. "
                    "All rights reserved. Licensed under the MIT License.\n\n"
                    "Bundled components include recurring-ical-events and x-wr-timezone, "
                    "licensed under the GNU LGPL version 3 or later. Their license texts "
                    "and other third-party notices are in the licenses folder included "
                    "with the downloads.\n\n"
                    "Developed in partnership with Techopolis, building on the original "
                    "Apple app created by Michael Doise. We could not have done this without "
                    "Techopolis and its work and innovation. Thank you to Michael Doise, "
                    "Taylor Arndt and the Techopolis team! Special thanks to Michael Babcock "
                    "for his tremendous and valued feedback.\n\n"
                    "Perspective Meetings participates in the broader Perspective and "
                    "QUILL ecosystem family. It remains independent and does not require "
                    "QUILL Tasks or share QUILL data."
                ),
                style=wx.TE_MULTILINE | wx.TE_READONLY,
            )
            root.Add(text, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
            links = (
                ("Open Privacy Polic&y...", "the Privacy Policy",
                 "https://quillforall.org/docs/perspective-meetings/PRIVACY.html"),
                ("Open Perspective Meetings &homepage...", "the Perspective Meetings homepage",
                 "https://quillforall.org/meetings/"),
                ("Open &Techopolis website...", "the Techopolis website", "https://techopolis.app/"),
                ("Open Apple source &repository...", "the Apple source repository",
                 "https://github.com/Techopolis/perspective-meetings/tree/main/apple"),
                ("Open Perspective &Connect information...",
                 "the Perspective Connect website", "https://www.perspectiveconnect.com/"),
                ("Open Perspective &apps...", "the Perspective apps collection",
                 "https://perspectiveapps.net/"),
                ("Open &QUILL project...", "the QUILL project",
                 "https://github.com/Community-Access/quill"),
            )
            help_topics = {text: "Read about the partnership and ecosystem projects."}
            for label, name, url in links:
                button = wx.Button(dialog, label=label)
                root.Add(button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

                def open_link(_event, destination=url, description=name):
                    try:
                        self.open_site(f"Open {description} in your browser?", destination, dialog)
                    except OSError as exc:
                        wx.MessageBox(str(exc), "Could not open website", wx.OK | wx.ICON_ERROR, dialog)

                button.Bind(wx.EVT_BUTTON, open_link)
                help_topics[button] = f"Ask to open {name} in your browser."
            root.Add(dialog.CreateStdDialogButtonSizer(wx.CLOSE), 0, wx.EXPAND | wx.ALL, 10)
            dialog.SetSizer(root)
            dialog.SetSize(self.FromDIP((680, 550)))
            help_topics.update(standard_buttons(
                dialog, close="Close About and return to the main window. Escape does the same."))
            bind_context_help(
                dialog, help_topics,
                "Read the partnership attribution and choose a link to learn more. "
                "Links ask before opening a browser.",
                title="About Help",
            )
            text.SetFocus()
            dialog.ShowModal()

    def open_site(self, message: str, url: str, parent: wx.Window | None = None) -> None:
        key = "open-browser-" + hashlib.sha256(url.encode("utf-8")).hexdigest()
        if not confirm(parent if parent is not None else self, key, message, "Open Web Browser"):
            return
        if not wx.LaunchDefaultBrowser(url):
            raise OSError("Could not open the web browser.")

    def check_releases(self) -> None:
        self.open_site(
            "Open the project's releases page in your web browser?",
            "https://github.com/Community-Access/perspective-meetings-windows/releases",
        )

    def check_for_updates(self) -> None:
        from .updater import build_checker
        from .updater_ui import open_update_check

        state_dir = self.database_path.parent if self.database_path else None
        open_update_check(self, build_checker(state_dir))

    def get_support(self) -> None:
        from .support_ui import open_support

        open_support(self)

    def on_search_key(self, event: wx.KeyEvent) -> None:
        if (event.GetKeyCode() == wx.WXK_ESCAPE and event.GetModifiers() == wx.MOD_NONE
                and self.search.GetValue()):
            self.search.Clear()
        else:
            event.Skip()

    def on_list_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if self.selected():
                self.run_handler(self.details)
        else:
            event.Skip()

    def on_folder_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.run_handler(self.open_child_folder)
        else:
            event.Skip()

    def context_menu(self, event: wx.ContextMenuEvent) -> None:
        if event is not None and event.GetPosition() != wx.DefaultPosition:
            point = self.list.ScreenToClient(event.GetPosition())
            self.list.SetSelection(self.list.HitTest(point))
            self.on_meeting_selected(None)
        menu = wx.Menu()
        titles = {
            "New Meeting", "Meeting Details", "Join Meeting", "Edit Meeting", "Move Meeting",
            "Copy Meeting Link", "Delete Meeting", "Restore Meeting",
            "Export Calendar Event (.ics)", "Export Selected Meeting",
            "Create Local Calendar Event from Selected Meeting",
            "Create iCloud Calendar Event from Selected Meeting",
        }
        for command in self.commands:
            if command.title in titles:
                item = menu.Append(wx.ID_ANY, command.title)
                item.Enable(not command.reason())
                menu.Bind(wx.EVT_MENU, lambda _e, c=command: self.execute(c), item)
        self.PopupMenu(menu)
        menu.Destroy()

    def folder_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        menu = wx.Menu()
        titles = {"Open Selected Subfolder", "Edit Selected Subfolder", "Delete Selected Subfolder"}
        for command in self.commands:
            if command.title in titles:
                item = menu.Append(wx.ID_ANY, command.title)
                item.Enable(not command.reason())
                menu.Bind(wx.EVT_MENU, lambda _e, c=command: self.execute(c), item)
        self.PopupMenu(menu)
        menu.Destroy()

    def on_close(self, event: wx.CloseEvent) -> None:
        if event.CanVeto():
            for name in ("events", "contacts"):
                panel = self.view_panels.get(name)
                if panel is not None and not panel.can_leave():
                    event.Veto()
                    return
        if getattr(self, "cloud", None):
            self.cloud.close()
            self.library = self.local_library
            self.cloud = None
        self.folder_sync.close()
        self.close_icloud_session()
        for name in ("events", "contacts"):
            panel = self.view_panels.get(name)
            if panel is not None:
                panel.shutdown()
        if self.calendar_view_store is not None:
            self.calendar_view_store.close()
            self.calendar_view_store = None
        if self.contacts_view_client is not None:
            client = self.contacts_view_client
            future = self.view_panels["contacts"].future
            if future is not None and not future.done():
                future.add_done_callback(lambda _future: client.close())
            else:
                client.close()
            self.contacts_view_client = None
        if self.tray is not None:
            self.tray.Destroy()
            self.tray = None
        if self.reminder_scheduler is not None:
            self.reminder_scheduler.stop()
            self.reminder_scheduler = None
        self.library.close()
        event.Skip()

    def on_iconize(self, event: wx.IconizeEvent) -> None:
        if event.IsIconized() and self.preferences.minimize_to_tray and self.tray is not None:
            self._remember_tray_focus()
            self.Hide()
        event.Skip()


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "--update-check-report":
        # Support aid: one update check, its outcome written to a file, no window.
        from .updater import write_check_report

        sys.exit(write_check_report(Path(sys.argv[2])))
    if len(sys.argv) in (3, 4) and sys.argv[1] == "--self-check-report" and (
            len(sys.argv) == 3 or sys.argv[3] == "--speak"):
        # Support aid: what this build carries, checked without a window.
        from .self_check import write_self_check_report

        sys.exit(write_self_check_report(Path(sys.argv[2]), speak=len(sys.argv) == 4))
    app = wx.App(False)
    from .single_instance import SingleInstance

    try:
        instance = SingleInstance()
        if instance.is_another_running():
            instance.activate_existing()
            return
    except (OSError, RuntimeError) as exc:
        wx.MessageBox(f"Could not open Perspective Meetings:\n{exc}", "Perspective Meetings",
                      wx.OK | wx.ICON_ERROR)
        return
    log_path = None
    try:
        path = data_path()
        features.SHOW_GOOGLE_INTEGRATIONS = features.load_developer_features(path.parent)
        try:
            from .diagnostics import setup_logging

            log_path = setup_logging(path.parent)
            _record_diagnostic_event("app_start", status="started")
        except (OSError, RuntimeError, ValueError):
            wx.MessageBox(
                "The local diagnostics log could not be created. "
                "Live diagnostic logging is unavailable; the application can still run.",
                "Diagnostics unavailable", wx.OK | wx.ICON_WARNING,
            )
        library = Library(path)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        _record_diagnostic_event("app_start", status="failed")
        wx.MessageBox(f"Could not open the meeting library:\n{exc}", "Perspective Meetings",
                      wx.OK | wx.ICON_ERROR)
        sys.exit(1)
    frame = None
    try:
        frame = MainFrame(library, path, log_path)
        instance.start(frame)
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
        _record_diagnostic_event("app_start", status="failed")
        instance.close()
        if frame is not None:
            frame.Destroy()
        library.close()
        wx.MessageBox(f"Could not start Perspective Meetings:\n{exc}", "Perspective Meetings",
                      wx.OK | wx.ICON_ERROR)
        sys.exit(1)
    frame.Show()
    _record_diagnostic_event("app_start", status="success")
    frame.start_reminders()
    if (path.parent / "icloud-account.dpapi").exists():
        from .lazy_client import warm_icloud_libraries

        # Load the iCloud libraries while the person reads the meeting list, so
        # opening Contacts does not wait for them (no network is used).
        wx.CallLater(1000, warm_icloud_libraries)
    try:
        app.MainLoop()
    finally:
        instance.close()
        _record_diagnostic_event("app_exit", status="success")
