"""Dialogs for combined backups and local restoration."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
from threading import Event

import wx

from .context_help import bind_context_help, standard_buttons
from .date_format import for_window


class BackupOptionsDialog(wx.Dialog):
    def __init__(self, parent):
        super().__init__(parent, title="Back Up Perspective Meetings",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.date_format = for_window(parent)
        root = wx.BoxSizer(wx.VERTICAL)
        intro = wx.StaticText(
            self, label="Choose what to include. The ZIP is not encrypted and can contain "
                        "private meeting links, event details and contacts.")
        intro.Wrap(self.FromDIP(520))
        root.Add(intro, 0, wx.ALL | wx.EXPAND, 12)
        self.meetings = wx.CheckBox(self, label="Meeting library, including Trash and folders")
        self.meetings.SetValue(True)
        self.local_events = wx.CheckBox(self, label="Local calendar events and reminders")
        self.icloud_events = wx.CheckBox(self, label="iCloud calendar events")
        self.contacts = wx.CheckBox(self, label="iCloud contacts")
        for control in (self.meetings, self.local_events, self.icloud_events, self.contacts):
            root.Add(control, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)
        note = wx.StaticText(self, label="Event date range (both dates included):")
        root.Add(note, 0, wx.LEFT | wx.RIGHT, 12)
        root.Add(wx.StaticText(self, label=f"From date ({self.date_format.label}):"),
                 0, wx.LEFT | wx.RIGHT | wx.TOP, 12)
        self.first = wx.TextCtrl(self)
        root.Add(self.first, 0, wx.ALL | wx.EXPAND, 8)
        root.Add(wx.StaticText(self, label=f"Through date ({self.date_format.label}):"),
                 0, wx.LEFT | wx.RIGHT, 12)
        self.last = wx.TextCtrl(self)
        root.Add(self.last, 0, wx.ALL | wx.EXPAND, 8)
        explanation = wx.StaticText(
            self, label="The range applies only to events. iCloud dates use the saved default "
                        "iCloud time zone; local events use local dates.")
        explanation.Wrap(self.FromDIP(520))
        root.Add(explanation, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)
        buttons = wx.StdDialogButtonSizer()
        save = wx.Button(self, wx.ID_OK, "Choose backup location...")
        buttons.AddButton(save)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 12)
        self.SetSizerAndFit(root)
        self.Bind(wx.EVT_BUTTON, self.on_continue, save)
        self.Bind(wx.EVT_CHECKBOX, self.on_event_option, self.local_events)
        self.Bind(wx.EVT_CHECKBOX, self.on_event_option, self.icloud_events)
        self.on_event_option(None)
        bind_context_help(self, {
            self.meetings: "Include all meetings, folders, and Trash.",
            self.local_events: "Include local events and reminders within the date range.",
            self.icloud_events: "Include iCloud calendar events within the date range.",
            self.contacts: "Include iCloud contacts in an unencrypted vCard file.",
            self.first: "The first event date to include, in the displayed date format.",
            self.last: "The last event date to include, in the displayed date format.",
            **standard_buttons(
                self,
                ok="Check your choices, then choose where to save the ZIP file. If iCloud "
                   "items are included and no password is saved, you are asked to sign in "
                   "first.",
                cancel="Close without making a backup.",
            ),
        }, "Choose which data to back up. Event dates are inclusive. The backup is not encrypted.",
            title="Back Up Help")
        self.meetings.SetFocus()
        self.options = None

    def on_event_option(self, _event):
        enabled = self.local_events.GetValue() or self.icloud_events.GetValue()
        self.first.Enable(enabled)
        self.last.Enable(enabled)

    def on_continue(self, _event):
        meetings = self.meetings.GetValue()
        local = self.local_events.GetValue()
        cloud = self.icloud_events.GetValue()
        contacts = self.contacts.GetValue()
        if not any((meetings, local, cloud, contacts)):
            wx.MessageBox("Choose at least one item to back up.", "Back Up",
                          wx.OK | wx.ICON_INFORMATION, self)
            self.meetings.SetFocus()
            return
        first = last = None
        if local or cloud:
            try:
                first = self.date_format.parse(self.first.GetValue())
                last = self.date_format.parse(self.last.GetValue())
                if last < first:
                    raise ValueError
            except ValueError:
                wx.MessageBox("Enter a valid event date range with the end on or after the start.",
                              "Back Up", wx.OK | wx.ICON_INFORMATION, self)
                self.first.SetFocus()
                return
        self.options = {
            "meetings": meetings, "local_events": local, "icloud_events": cloud,
            "contacts": contacts, "first": first, "last": last,
        }
        self.EndModal(wx.ID_OK)


class RestoreOptionsDialog(wx.Dialog):
    def __init__(self, parent, *, meetings, local_events, meetings_sync_configured=False):
        super().__init__(parent, title="Restore Combined Backup")
        root = wx.BoxSizer(wx.VERTICAL)
        sync_warning = (
            " Restoring the meeting library may queue changes that later propagate to the "
            "shared folder."
            if meetings and meetings_sync_configured else ""
        )
        warning = wx.StaticText(
            self, label="Choose the local data to restore. Restoring replaces the entire selected "
                        "library or local calendar. A date-limited calendar backup does not contain "
                        "events outside its range. iCloud events and contacts are never restored."
                        + sync_warning)
        warning.Wrap(self.FromDIP(520))
        root.Add(warning, 0, wx.ALL | wx.EXPAND, 12)
        self.meetings = wx.CheckBox(self, label="Replace the meeting library")
        self.meetings.Enable(meetings)
        self.local_events = wx.CheckBox(self, label="Replace the local calendar")
        self.local_events.Enable(local_events)
        root.Add(self.meetings, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)
        root.Add(self.local_events, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)
        buttons = wx.StdDialogButtonSizer()
        restore = wx.Button(self, wx.ID_OK, "Review restore...")
        buttons.AddButton(restore)
        buttons.AddButton(wx.Button(self, wx.ID_CANCEL, "Cancel"))
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 12)
        self.SetSizerAndFit(root)
        self.Bind(wx.EVT_BUTTON, self.on_continue, restore)
        bind_context_help(self, {
            self.meetings: (
                "Replace all meetings and folders, including Trash, from this backup."
                + sync_warning
            ),
            self.local_events: "Replace the entire local calendar with the backed-up date range.",
            **standard_buttons(
                self,
                ok="Go on to review what will be replaced. Nothing is replaced until you "
                   "confirm that review.",
                cancel="Close without restoring anything. Your current data stays as it is.",
            ),
        }, "Choose local data to replace. This does not restore or change iCloud.",
            title="Restore Backup Help")
        (self.meetings if meetings else self.local_events if local_events else restore).SetFocus()
        self.options = None

    def on_continue(self, _event):
        meetings = self.meetings.GetValue()
        local = self.local_events.GetValue()
        if not meetings and not local:
            wx.MessageBox("Choose local data to restore.", "Restore Combined Backup",
                          wx.OK | wx.ICON_INFORMATION, self)
            return
        self.options = {"meetings": meetings, "local_events": local}
        self.EndModal(wx.ID_OK)


class BackupProgressDialog(wx.Dialog):
    def __init__(self, parent, operation, *, title="Creating Backup",
                 message="Creating the backup. Please wait.", cancel_label="Cancel backup"):
        super().__init__(parent, title=title)
        self.cancelled = Event()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="combined-backup")
        self.timer = wx.Timer(self)
        self.error = None
        self.result = None
        root = wx.BoxSizer(wx.VERTICAL)
        self.status = wx.StaticText(self, label=message)
        root.Add(self.status, 0, wx.ALL, 12)
        self.cancel = wx.Button(self, wx.ID_CANCEL, cancel_label)
        root.Add(self.cancel, 0, wx.ALL | wx.ALIGN_RIGHT, 12)
        self.SetSizerAndFit(root)
        self.Bind(wx.EVT_BUTTON, self.on_cancel, self.cancel)
        self.Bind(wx.EVT_CLOSE, self.on_cancel)
        self.Bind(wx.EVT_TIMER, self.on_finish, self.timer)
        self.future = self.executor.submit(operation, self.cancelled.is_set)
        self.timer.Start(100)
        bind_context_help(self, {
            self.cancel: "Ask the work to stop. It finishes the step it is on first, so this "
                         "window can stay open briefly afterwards. The button turns off once "
                         "you have chosen it.",
        }, "Shows that a backup or restore is running. It closes by itself when the work is "
           "done, and then says what happened.", title="Progress Help")
        self.cancel.SetFocus()

    def on_cancel(self, event):
        if isinstance(event, wx.CloseEvent) and event.CanVeto():
            event.Veto()
        if not self.cancel.IsEnabled():
            return
        self.cancelled.set()
        self.cancel.Disable()
        self.status.SetLabel("Cancelling. Waiting for the current operation to finish.")
        self.Layout()

    def on_finish(self, _event):
        if not self.future.done():
            return
        self.timer.Stop()
        self.executor.shutdown(wait=False)
        try:
            self.result = self.future.result()
        except Exception as exc:  # noqa: BLE001 - delivered to UI, never expose provider internals
            self.error = exc
            self.EndModal(wx.ID_CANCEL)
        else:
            self.EndModal(wx.ID_OK)


def _credentials(parent):
    from .icloud_account import account_for_window
    from .icloud_contacts_ui import ContactsSignInDialog

    account = account_for_window(parent)
    if account and account["password"]:
        return account["email"], account["password"], account.get("default_timezone", "UTC")
    with ContactsSignInDialog(parent, account) as dialog:
        if dialog.ShowModal() != wx.ID_OK:
            return None
        email, password = dialog.email.GetValue().strip(), dialog.password.GetValue()
        dialog.password.Clear()
    if account and email.casefold() != account["email"].casefold():
        raise ValueError("Enter the saved iCloud account, or change it in Preferences.")
    if not email or not password:
        raise ValueError("Enter an Apple Account email and app-specific password.")
    return email, password, (account or {}).get("default_timezone", "UTC")


def open_backup(parent):
    from . import combined_backup
    from .calendar_store import CalendarStore
    from .icloud_account import ICloudAccountError

    with BackupOptionsDialog(parent) as dialog:
        if dialog.ShowModal() != wx.ID_OK:
            return
        options = dialog.options
    credentials = None
    if options["icloud_events"] or options["contacts"]:
        try:
            credentials = _credentials(parent)
        except (ICloudAccountError, ValueError) as exc:
            wx.MessageBox(str(exc), "Back Up", wx.OK | wx.ICON_ERROR, parent)
            return
        if credentials is None:
            return
    with wx.FileDialog(parent, "Save combined backup",
                       wildcard="ZIP archives (*.zip)|*.zip",
                       defaultFile="perspective-backup.zip", style=wx.FD_SAVE) as dialog:
        if dialog.ShowModal() != wx.ID_OK:
            return
        destination = Path(dialog.GetPath())
    try:
        library = combined_backup.snapshot_library(parent.library) if options["meetings"] else None
        calendar = None
        if options["local_events"]:
            if parent.database_path is None:
                raise ValueError("Local calendar storage is unavailable.")
            store = CalendarStore(parent.database_path)
            try:
                calendar = combined_backup.snapshot_local_calendar(
                    store, options["first"], options["last"])
            finally:
                store.close()
    except (ValueError, OSError, sqlite3.Error) as exc:
        wx.MessageBox(f"Could not prepare the backup: {exc}", "Back Up",
                      wx.OK | wx.ICON_ERROR, parent)
        return

    def create(cancelled):
        return combined_backup.create_backup(
            destination, library_snapshot=library, calendar_snapshot=calendar,
            icloud_credentials=credentials[:2] if credentials else None,
            icloud_range=(options["first"], options["last"]) if options["icloud_events"] else None,
            icloud_timezone=credentials[2] if options["icloud_events"] else None,
            include_icloud_contacts=options["contacts"], cancelled=cancelled)

    with BackupProgressDialog(parent, create) as progress:
        result = progress.ShowModal()
        error = progress.error
    if result == wx.ID_OK:
        parent.SetStatusText("Combined backup saved. Keep it private.")
        wx.MessageBox("Backup saved. It is not encrypted; keep it private.", "Back Up",
                      wx.OK | wx.ICON_INFORMATION, parent)
    elif isinstance(error, combined_backup.CombinedBackupError):
        wx.MessageBox(str(error), "Back Up", wx.OK | wx.ICON_INFORMATION, parent)
    elif isinstance(error, FileExistsError):
        wx.MessageBox("Choose a new file; existing files are not overwritten.", "Back Up",
                      wx.OK | wx.ICON_ERROR, parent)
    else:
        wx.MessageBox("Could not save the backup. Check the chosen location and try again.",
                      "Back Up", wx.OK | wx.ICON_ERROR, parent)


def _read_backup_copy(source, destination, cancelled):
    from . import combined_backup

    limit = combined_backup.MAX_TOTAL + 16 * 1024 * 1024
    copied = 0
    with Path(source).open("rb") as source_file, Path(destination).open("xb") as target:
        while chunk := source_file.read(1024 * 1024):
            if cancelled():
                raise combined_backup.CombinedBackupError("Restore cancelled.")
            copied += len(chunk)
            if copied > limit:
                raise combined_backup.CombinedBackupError("The backup ZIP is too large.")
            target.write(chunk)
    return combined_backup.inspect_backup(destination)


def open_restore(parent):
    from . import combined_backup, folder_sync_journal
    from .calendar_store import CalendarStore

    with wx.FileDialog(parent, "Choose combined backup",
                       wildcard="ZIP archives (*.zip)|*.zip",
                       style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
        if dialog.ShowModal() != wx.ID_OK:
            return
        source = Path(dialog.GetPath())
    try:
        with tempfile.TemporaryDirectory(prefix="perspective-restore-") as directory:
            directory = Path(directory)
            archive = directory / "backup.zip"
            with BackupProgressDialog(
                parent, lambda cancelled: _read_backup_copy(source, archive, cancelled),
                title="Checking Backup", message="Checking the backup. Please wait.",
                cancel_label="Cancel restore",
            ) as progress:
                result = progress.ShowModal()
                error, meta = progress.error, progress.result
            if result != wx.ID_OK:
                if isinstance(error, combined_backup.CombinedBackupError):
                    raise ValueError(str(error))
                raise ValueError("The backup could not be read safely.")
            files = meta["files"]
            meetings = "local/library.sqlite3" in files
            local = "local/calendar.sqlite3" in files
            meetings_sync_configured = (
                meetings and folder_sync_journal.configured(parent.library._db)
            )
            if not meetings and not local:
                raise ValueError("This backup contains no local data to restore. "
                                 "iCloud data is export-only.")
            with RestoreOptionsDialog(
                parent, meetings=meetings, local_events=local,
                meetings_sync_configured=meetings_sync_configured,
            ) as dialog:
                if dialog.ShowModal() != wx.ID_OK:
                    return
                options = dialog.options
            if options["local_events"] and parent.database_path is None:
                raise ValueError("Local calendar storage is unavailable.")
            panel = parent.view_panels.get("events")
            selected = []
            if options["meetings"]:
                selected.append("the entire meeting library")
            if options["local_events"]:
                selected.append("the entire local calendar")
            warning = ("Replace " + " and ".join(selected) + " with data from this backup? "
                       "Current data will be lost, including events outside a date-limited backup. "
                       "Back up current data first. iCloud will not be changed. "
                       "If one of multiple restores fails, the other may already be applied.")
            if options["meetings"] and meetings_sync_configured:
                warning += (
                    " Meeting changes will be queued and may later propagate to the shared folder."
                )
            if wx.MessageBox(warning, "Confirm Local Restore",
                             wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, parent) != wx.YES:
                return
            library_file, calendar_file = directory / "library.sqlite3", directory / "calendar.sqlite3"
            def extract(cancelled):
                if options["meetings"]:
                    combined_backup.extract_local_component(archive, "library", library_file)
                if cancelled():
                    raise combined_backup.CombinedBackupError("Restore cancelled.")
                if options["local_events"]:
                    combined_backup.extract_local_component(archive, "calendar", calendar_file)
                if cancelled():
                    raise combined_backup.CombinedBackupError("Restore cancelled.")

            with BackupProgressDialog(
                parent, extract, title="Preparing Restore",
                message="Validating local backup data. Please wait.", cancel_label="Cancel restore",
            ) as progress:
                result = progress.ShowModal()
                error = progress.error
            if result != wx.ID_OK:
                if isinstance(error, combined_backup.CombinedBackupError):
                    raise ValueError(str(error))
                raise ValueError("The local backup data could not be prepared safely.")
            if options["local_events"] and panel is not None and not panel.can_leave():
                return
            applied = []
            try:
                if options["meetings"]:
                    parent.library.restore_backup(library_file)
                    applied.append("meeting library")
                if options["local_events"]:
                    store = CalendarStore(parent.database_path)
                    try:
                        store.restore_from(calendar_file)
                    finally:
                        store.close()
                    applied.append("local calendar")
            except (ValueError, OSError, sqlite3.Error) as exc:
                partial = (" Already restored: " + ", ".join(applied) + ".") if applied else ""
                raise ValueError(f"Restore failed.{partial} {exc}") from None
            finally:
                if "meeting library" in applied:
                    parent.reload()
                if "local calendar" in applied and panel is not None:
                    panel._clear_form()
                    panel.refresh_agenda()
            parent.SetStatusText("Selected local data restored.")
            wx.MessageBox("Selected local data restored. iCloud was not changed.",
                          "Restore Complete", wx.OK | wx.ICON_INFORMATION, parent)
    except (ValueError, OSError, sqlite3.Error) as exc:
        wx.MessageBox(str(exc), "Restore Combined Backup", wx.OK | wx.ICON_ERROR, parent)
