"""Explicitly confirmed meeting-folder sync settings."""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path

import wx

from . import folder_sync_group_conflicts, folder_sync_setup
from .choice_commit import bind_commit_choice
from .context_help import bind_context_help, standard_buttons
from .folder_sync_config import FolderSyncConfig, load_config, save_config
from .folder_sync_group_conflicts import ConflictGroup
from .folder_sync_preview import SetupPreview
from .speech import announce

_ERRORS = (OSError, ValueError, RuntimeError, sqlite3.Error)
_URL = re.compile(r"(?i)(?:\b[a-z][a-z0-9+.-]*://|\bwww\.)\S+")
# Links without a scheme, such as "zoom.us/j/123".
_BARE_LINK = re.compile(r"(?i)\b(?:[a-z0-9-]+\.)+[a-z]{2,}/\S*")
# "Passcode: 123456", "pwd=abc", "Meeting ID 812 3456 7890": the label stays, the value goes.
_SECRET = re.compile(
    r"(?i)\b(pass\s?codes?|passwords?|passwd|pwd|pins?|"
    r"(?:meeting|conference|access|participant|host|attendee|webinar)\s+"
    r"(?:codes?|ids?|numbers?|passwords?|pins?))\b"
    r"(?:(\s*(?:is\b|[:=#])\s*)([^\s,;\[]+)|(\s*)(\d[\d -]*\d))")
_LOG = logging.getLogger(__name__)


def redact(text: object) -> str:
    """Hide links, passcodes and meeting IDs in any text this module shows or speaks.

    Line breaks are kept. Meeting and folder names come from the shared folder and
    can contain anything a person typed, so every name passes through here too.
    """
    text = _URL.sub("[address hidden]", str(text))
    text = _BARE_LINK.sub("[address hidden]", text)
    return _SECRET.sub(
        lambda match: match.group(1) + (match.group(2) if match.group(2) is not None
                                        else match.group(4)) + "[hidden]",
        text)


def _safe_message(error: BaseException) -> str:
    return redact(error)[:600]


def _preview_text(preview: SetupPreview) -> str:
    return (
        ("Existing sync collection found.\n" if preview.collection_id
         else "No sync collection found; connecting will create one.\n")
        +
        f"Local folders: {preview.local_folders}\n"
        f"Local meetings: {preview.local_meetings}\n"
        f"Local Trash items: {preview.local_trash}\n"
        f"Shared folders: {preview.shared_folders}\n"
        f"Shared meetings: {preview.shared_meetings}\n"
        f"Shared Trash items: {preview.shared_trash}\n"
        f"Exact matches: {preview.matching_records}\n"
        f"Conflicts: {preview.conflicting_records}\n"
        f"Possible duplicates: {preview.possible_duplicates}\n"
        f"Incomplete operations: {preview.incomplete_operations}"
    )


class _AsyncDialog(wx.Dialog):
    """Keep write operations alive and discard results after window destruction."""

    def __init__(self, parent: wx.Window | None, title: str):
        super().__init__(
            parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER
        )
        self._generation = 0
        self._closed = False
        self._writing = False
        self._future: Future | None = None
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)
        self.Bind(wx.EVT_BUTTON, self._on_cancel, id=wx.ID_CANCEL)
        self.SetEscapeId(wx.ID_CANCEL)

    def _submit(self, operation: Callable, done: Callable, *, writing: bool = False) -> None:
        self._generation += 1
        generation = self._generation
        self._writing = writing
        future = Future()
        self._future = future
        future.add_done_callback(
            lambda future: wx.CallAfter(self._deliver, generation, done, future)
        )

        def run():
            if not future.set_running_or_notify_cancel():
                return
            try:
                result = operation()
            except Exception as error:  # noqa: BLE001 - report worker failures to the dialog.
                future.set_exception(error)
            else:
                future.set_result(result)

        threading.Thread(target=run, daemon=True, name="meeting-sync-ui").start()

    def _deliver(self, generation: int, done: Callable, future: Future) -> None:
        if self._closed or generation != self._generation:
            return
        self._future = None
        self._writing = False
        try:
            done(future)
        except Exception as error:  # noqa: BLE001 - surface unexpected worker failures.
            _LOG.error("Meeting sync dialog operation failed (%s).", type(error).__name__)
            wx.MessageBox(
                "The meeting sync operation failed unexpectedly. Reopen settings and "
                "check the folder and sync status before continuing.",
                "Meeting sync", wx.OK | wx.ICON_ERROR, self,
            )
            self._invalidate()
            if self.IsModal():
                self.EndModal(wx.ID_CANCEL)
            else:
                self.Close()

    def _invalidate(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._generation += 1
        if self._future is not None:
            self._future.cancel()

    def Destroy(self) -> bool:
        self._invalidate()
        return super().Destroy()

    def _on_destroy(self, event: wx.WindowDestroyEvent) -> None:
        if event.GetEventObject() is self and not self._closed:
            self._invalidate()
        event.Skip()

    def _on_cancel(self, event: wx.CommandEvent) -> None:
        if self._writing:
            return
        if self.IsModal():
            self._invalidate()
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()

    def _on_close(self, event: wx.CloseEvent) -> None:
        if self._writing and event.CanVeto():
            event.Veto()
            return
        if not self._closed:
            self._invalidate()
        event.Skip()


#: "When sync finds conflicts:" choices, in order; the first is the default.
REVIEW_MODES = ("Open review automatically", "Just tell me")


class FolderSyncDialog(_AsyncDialog):
    def __init__(
        self,
        parent: wx.Window | None,
        database_path: str | Path,
        config_path: str | Path,
        on_change: Callable[[], None],
        status_text: str = "",
    ):
        super().__init__(parent, "Meeting folder sync settings")
        self.database_path = Path(database_path)
        self.config_path = Path(config_path)
        self.on_change = on_change
        self.config: FolderSyncConfig | None = None
        self.preview: SetupPreview | None = None
        self.preview_folder: str | None = None
        self._busy = False
        self._load_failed = False
        self.conflict_count = 0

        root = wx.BoxSizer(wx.VERTICAL)
        warning = wx.StaticText(self, label=(
            "Meeting folder sync. The folder contains private meeting data. "
            "Choose a provider you trust; a local folder alone does not transfer data."
        ))
        warning.Wrap(self.FromDIP(650))
        root.Add(warning, 0, wx.ALL | wx.EXPAND, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(wx.StaticText(self, label="Shared &folder:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        self.folder = wx.TextCtrl(self, style=wx.TE_READONLY)
        row.Add(self.folder, 1, wx.EXPAND | wx.RIGHT, 5)
        self.choose = wx.Button(self, label="Choose folder…")
        row.Add(self.choose)
        root.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(wx.StaticText(self, label="&Interval in minutes (1–1440):"), 0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        self.interval = wx.SpinCtrl(self, min=1, max=1440, initial=5)
        row.Add(self.interval, 0, wx.RIGHT, 5)
        self.save_interval = wx.Button(self, label="Save interval")
        row.Add(self.save_interval)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(wx.StaticText(self, label="&When sync finds conflicts:"), 0,
                wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        self.review_mode = wx.Choice(self, choices=list(REVIEW_MODES))
        self.review_mode.SetSelection(0)
        row.Add(self.review_mode, 0)
        root.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        root.Add(wx.StaticText(self, label="Setup preview (read only):"), 0, wx.LEFT | wx.RIGHT, 10)
        self.preview_text = wx.TextCtrl(
            self, style=wx.TE_MULTILINE | wx.TE_READONLY,
            size=self.FromDIP((-1, 150))
        )
        root.Add(self.preview_text, 1, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Status (read only):"), 0, wx.LEFT | wx.RIGHT, 10)
        self.status = wx.TextCtrl(self, value=redact(status_text),
                                  style=wx.TE_MULTILINE | wx.TE_READONLY,
                                  size=self.FromDIP((-1, 60)))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 10)

        actions = wx.WrapSizer(wx.HORIZONTAL)
        self.inspect_button = wx.Button(self, label="Preview folder")
        self.connect_button = wx.Button(self, label="Connect…")
        self.pause_button = wx.CheckBox(self, label="Pause automatic checks")
        self.disconnect_button = wx.Button(self, label="Disconnect…")
        self.review_button = wx.Button(self, label="Review conflicts…")
        for button in (self.inspect_button, self.connect_button,
                       self.disconnect_button, self.review_button):
            actions.Add(button, 0, wx.RIGHT | wx.BOTTOM, 5)
        actions.Add(self.pause_button, 0, wx.RIGHT | wx.BOTTOM, 5)
        root.Add(actions, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)
        buttons = wx.StdDialogButtonSizer()
        close = wx.Button(self, wx.ID_CANCEL, "Close")
        close.SetDefault()
        buttons.AddButton(close)
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((700, 600)))
        self.SetMinSize(self.FromDIP((500, 450)))
        self.choose.Bind(wx.EVT_BUTTON, self.on_choose)
        self.inspect_button.Bind(wx.EVT_BUTTON, self.on_inspect)
        self.connect_button.Bind(wx.EVT_BUTTON, self.on_connect)
        self.save_interval.Bind(wx.EVT_BUTTON, self.on_save_interval)
        self.pause_button.Bind(wx.EVT_CHECKBOX, self.on_pause)
        self.disconnect_button.Bind(wx.EVT_BUTTON, self.on_disconnect)
        self.review_button.Bind(wx.EVT_BUTTON, self.on_review)
        self.review_mode_commit = bind_commit_choice(self.review_mode, self.on_review_mode)
        try:
            self.config = load_config(self.config_path)
        except _ERRORS as error:
            self._load_failed = True
            self._status("Settings could not be loaded. No changes were made. " + _safe_message(error))
        if self.config:
            self.folder.ChangeValue(self.config.folder)
            self.interval.SetValue(self.config.interval_minutes)
            self.review_mode.SetSelection(0 if self.config.open_review else 1)
            self.review_mode_commit.sync()
        self._refresh()
        if self.config and self.config.connected:
            self._load_conflict_count()
        bind_context_help(
            self,
            {
                self.folder: "The shared folder in use or chosen for setup, read only. Choose "
                             "folder changes it.",
                self.choose: "Choose an existing folder on this device. A cloud provider "
                             "must transfer it between devices.",
                self.inspect_button: "Look at the chosen folder and show, below, what "
                                     "connecting would merge. Nothing is changed or written.",
                self.save_interval: "Save the interval in the box before it. It takes effect "
                                    "for the next automatic check.",
                self.status: "The result of the last action, or why one could not run. "
                             "Shared folder paths and links are not shown here.",
                self.preview_text: "Review local and currently visible shared counts before "
                                   "connecting. The provider may not have downloaded all files.",
                self.connect_button: "After preview, explicitly confirm the initial merge.",
                self.interval: "Choose an automatic check interval from 1 to 1440 minutes.",
                self.review_mode: "Open review automatically opens the conflict review when "
                                  "the app is idle. Just tell me only announces it; press "
                                  "Control+Shift+R to review.",
                self.pause_button: "Pause or resume automatic checks without deleting queued changes.",
                self.disconnect_button: "Disconnect without deleting meetings or shared files.",
                self.review_button: "Review conflicting changes and folder changes that need "
                                    "review, and choose a version for each related record.",
                **standard_buttons(self, cancel=(
                    "Close this window. Each setting saved as you made it; an interval you "
                    "typed but did not save is dropped. Unavailable while a change is being "
                    "written.")),
            },
            "Meeting folder sync. Use a separate backup. "
            "Shared files can contain private links and are not encrypted.",
            title="Meeting Folder Sync Help",
        )
        self.choose.SetFocus()

    def _status(self, message: str) -> None:
        self.status.ChangeValue(redact(message))

    def _refresh(self) -> None:
        connected = self.config is not None and self.config.connected
        enabled = not self._busy and not self._load_failed
        self.choose.Enable(enabled and not connected)
        self.inspect_button.Enable(enabled and not connected and bool(self.folder.GetValue()))
        self.connect_button.Enable(
            enabled and not connected and self.preview is not None
            and self.preview_folder == self.folder.GetValue()
            and self.preview.incomplete_operations == 0
        )
        self.interval.Enable(enabled)
        # Not disabled while busy, so focus is never stranded on it; changes wait.
        self.review_mode.Enable(not self._load_failed and self.config is not None)
        self.save_interval.Enable(enabled and self.config is not None)
        self.pause_button.Enable(enabled and connected)
        self.pause_button.SetLabel("Resume" if self.config and self.config.paused else "Pause")
        self.disconnect_button.Enable(enabled and connected)
        self.review_button.Enable(enabled and connected and self.conflict_count > 0)
        self.FindWindow(wx.ID_CANCEL).Enable(not self._writing)

    def _notify(self) -> None:
        try:
            self.on_change()
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
            self._status(
                "The change was saved, but runtime reload failed. Retry or restart. "
                + _safe_message(error)
            )
        if self.config is not None and self.config.connected:
            self._load_conflict_count()

    def _load_conflict_count(self) -> None:
        if self._busy or self._load_failed or self._closed:
            return
        self._submit(
            lambda: folder_sync_group_conflicts.read_groups(self.database_path),
            self._conflict_count_done,
        )

    def _conflict_count_done(self, future: Future) -> None:
        try:
            groups = future.result()
        except _ERRORS:
            self.conflict_count = 0
        else:
            self.conflict_count = len(groups)
            if self.conflict_count:
                self._status(review_summary(groups) + " Choose Review conflicts.")
        self._refresh()

    def on_choose(self, event: wx.CommandEvent | None) -> None:
        if self._busy or self._load_failed or (self.config and self.config.connected):
            return
        with wx.DirDialog(self, "Choose a meeting sync folder",
                          defaultPath=self.folder.GetValue(),
                          style=wx.DD_DIR_MUST_EXIST) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            folder = dialog.GetPath()
        if self._closed:
            return
        self.folder.ChangeValue(folder)
        self.preview = None
        self.preview_folder = None
        self.preview_text.ChangeValue("")
        self._refresh()
        self.on_inspect(None)

    def on_inspect(self, event: wx.CommandEvent | None) -> None:
        if self._busy or self._load_failed or (self.config and self.config.connected):
            return
        folder = self.folder.GetValue()
        if not folder:
            self._status("Choose a folder first.")
            return
        self.preview = None
        self.preview_folder = None
        self._busy = True
        self._status("Reading the setup preview without making changes…")
        self._refresh()
        self._submit(
            lambda: folder_sync_setup.inspect(self.database_path, folder),
            lambda future: self._inspect_done(folder, future),
        )

    def _inspect_done(self, folder: str, future: Future) -> None:
        self._busy = False
        try:
            self.preview = future.result()
        except _ERRORS as error:
            self._status("Preview failed. Check folder access and try again. " + _safe_message(error))
            self._refresh()
            return
        self.preview_folder = folder
        self.preview_text.ChangeValue(_preview_text(self.preview))
        if self.preview.incomplete_operations:
            self._status(
                "Preview complete for currently available files, but shared history is "
                "incomplete. Wait for the provider to download all files, then preview again "
                "before connecting."
            )
        else:
            self._status(
                "Preview complete for currently available files. Review all counts before "
                "connecting."
            )
        self._refresh()

    def on_connect(self, event: wx.CommandEvent | None) -> None:
        if self._busy or self._load_failed or (self.config and self.config.connected):
            return
        preview = self.preview
        folder = self.folder.GetValue()
        if preview is None or self.preview_folder != folder or preview.incomplete_operations:
            self._status("Preview this folder again; incomplete history must finish downloading.")
            return
        interval = int(self.interval.GetValue())
        if not 1 <= interval <= 1440:
            self._status("Enter an interval from 1 to 1440 minutes.")
            return
        message = (
            "Connect this folder and merge the visible data?\n\n" + _preview_text(preview)
            + "\n\nProvider downloads can add more shared changes later. "
            "Folder sync does not replace a backup. "
            "Restoring a backup replaces the local library; its changes can propagate "
            "to other devices. Backup links are private and unencrypted. "
            "No changes are made if you choose No."
        )
        if wx.MessageBox(message, "Confirm folder setup",
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) != wx.YES:
            return
        if self._closed:
            return
        self._busy = True
        self._submit(
            lambda: folder_sync_setup.connect(
                self.database_path, self.config_path, folder, preview, interval_minutes=interval
            ),
            self._connect_done, writing=True,
        )
        self._status("Connecting; please wait…")
        self._refresh()

    def _connect_done(self, future: Future) -> None:
        self._busy = False
        self.preview = None
        self.preview_folder = None
        try:
            self.config = future.result()
        except _ERRORS as error:
            self._status(
                "Setup did not finish. " + _safe_message(error)
                + " Setup may have initialized the library; preview the same folder again."
            )
            self._refresh()
            return
        self._status(
            "Folder sync setup saved. This app cannot confirm provider upload or delivery "
            "to another device."
        )
        self._refresh()
        self._notify()

    def _save(self, config: FolderSyncConfig, message: str) -> None:
        self._busy = True
        self._submit(
            lambda: save_config(self.config_path, config),
            lambda future: self._save_done(config, message, future),
            writing=True,
        )
        self._status("Saving meeting sync settings…")
        self._refresh()

    def _save_done(self, config: FolderSyncConfig, message: str, future: Future) -> None:
        self._busy = False
        try:
            future.result()
        except _ERRORS as error:
            self._status("Settings were not saved. Check file permissions. " + _safe_message(error))
            self._show_review_mode()
            self._refresh()
            return
        self.config = config
        self._status(message)
        self._refresh()
        self._notify()

    def on_save_interval(self, event: wx.CommandEvent | None) -> None:
        if self._busy or self.config is None:
            return
        interval = int(self.interval.GetValue())
        if not 1 <= interval <= 1440:
            self._status("Enter an interval from 1 to 1440 minutes.")
            return
        self._save(replace(self.config, interval_minutes=interval), "Sync interval saved.")

    def _show_review_mode(self) -> None:
        self.review_mode.SetSelection(
            0 if self.config is None or self.config.open_review else 1)
        self.review_mode_commit.sync()

    def on_review_mode(self) -> None:
        if self._busy or self.config is None:
            self._show_review_mode()
            if self._busy:
                self._status("Wait for the current operation to finish, then choose again.")
            return
        open_review = self.review_mode.GetSelection() != 1
        if open_review == self.config.open_review:
            return
        self._save(replace(self.config, open_review=open_review),
                   "Sync conflicts will open for review automatically when the app is idle."
                   if open_review else
                   "Sync conflicts will only be announced. Press Control+Shift+R to review.")

    def on_pause(self, event: wx.CommandEvent | None) -> None:
        if self._busy or self.config is None or not self.config.connected:
            return
        paused = (event.IsChecked() if isinstance(event, wx.CommandEvent)
                  else not self.config.paused)
        self.pause_button.SetValue(paused)
        self._save(replace(self.config, paused=paused),
                   "Automatic sync checks paused. Queued changes are retained."
                   if paused else "Automatic sync checks resumed.")

    def on_disconnect(self, event: wx.CommandEvent | None) -> None:
        if self._busy or self.config is None or not self.config.connected:
            return
        if wx.MessageBox(
            "Disconnect sync? Local meetings and shared files will not be deleted.",
            "Disconnect folder sync", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self
        ) != wx.YES:
            return
        if self._closed:
            return
        self.conflict_count = 0
        self._save(replace(self.config, connected=False), "Sync disconnected; data was retained.")

    def on_review(self, event: wx.CommandEvent | None) -> None:
        if (self._busy or self.config is None or not self.config.connected
                or self.conflict_count <= 0):
            return
        self._busy = True
        self._status("Reading conflict groups…")
        self._refresh()
        self._submit(
            lambda: folder_sync_group_conflicts.read_groups(self.database_path),
            self._groups_done,
        )

    def _groups_done(self, future: Future) -> None:
        self._busy = False
        self._refresh()
        try:
            groups = future.result()
        except _ERRORS:
            self._status("Could not read conflict groups. Check library access and retry.")
            return
        if not groups:
            self._status(
                "No conflicting revisions to review. Other pending operations may need recovery."
            )
            return
        self._status("Select a conflict group to review.")
        with ConflictGroupsDialog(self, self.database_path, groups, self._notify) as dialog:
            dialog.ShowModal()
            closing = dialog.closing_message
        if closing and not self._closed:
            # Spoken once the review has closed and focus is back in this dialog.
            self._status(closing)
            announce(closing, self.status, delay_ms=300)


def _count(number: int, singular: str, plural: str) -> str:
    return f"{number} {singular if number == 1 else plural}"


def review_summary(groups: tuple[ConflictGroup, ...]) -> str:
    """Announce-friendly count of conflict and folder-review groups (no links)."""
    notices = sum(group.notice for group in groups)
    repairs = sum(group.repair for group in groups) - notices
    conflicts = len(groups) - repairs - notices
    parts = []
    if conflicts:
        parts.append(_count(conflicts, "conflict group needs", "conflict groups need") + " review.")
    if repairs:
        parts.append(_count(repairs, "folder change needs", "folder changes need") + " review.")
    if notices:
        parts.append(_count(notices, "sync notice needs", "sync notices need") + " review.")
    return " ".join(parts)


def _group_label(index: int, total: int, group: ConflictGroup) -> str:
    title = group.title or ("Folder change" if group.repair else "Conflict group")
    return redact(f"{title} ({index + 1} of {total})")


def _group_summary(index: int, total: int, group: ConflictGroup) -> str:
    records = _count(len(group.records), "record", "records")
    if group.blocked_reason:
        tail = "blocked"
    elif group.recommendation:
        tail = "recommendation available"
    else:
        tail = "no recommendation"
    return f"Group {index + 1} of {total}, {records}, {tail}."


class ConflictGroupsDialog(_AsyncDialog):
    """Review every record in a causal group and resolve the group atomically.

    Versions are described by name, folder and state; a meeting link is never
    shown, only whether it is the same or different. A recommendation is
    preselected but nothing is applied until the person confirms. A background
    sync never refreshes this dialog; a stale group fails safely on Resolve.
    """

    def __init__(self, parent: wx.Window, database_path: Path,
                 groups: tuple[ConflictGroup, ...], on_change: Callable[[], None]):
        super().__init__(parent, "Review Sync Conflicts")
        self.database_path = database_path
        self.groups = groups
        self.on_change = on_change
        self.group: ConflictGroup | None = None
        self.selections: dict[tuple[str, str], int] = {}
        # Chosen versions per group, so browsing groups never loses choices.
        self._group_selections: dict[int, dict[tuple[str, str], int]] = {}
        self._record_index = -1
        #: Review items left after this dialog resolved some, or None if unknown.
        self.remaining: int | None = None
        #: Spoken by the opener after the dialog closes ("" for nothing to say).
        self.closing_message = ""

        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(self, label="Conflict &group:"), 0, wx.ALL, 5)
        self.group_choice = wx.Choice(self, choices=self._group_labels())
        root.Add(self.group_choice, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 5)
        # Read-only text box (not a static label) so the reason is in tab order.
        root.Add(wx.StaticText(self, label="Group detai&ls (read only):"), 0,
                 wx.LEFT | wx.RIGHT, 5)
        self.blocked = wx.TextCtrl(
            self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_NO_VSCROLL,
            size=self.FromDIP((-1, 44)))
        root.Add(self.blocked, 0, wx.ALL | wx.EXPAND, 5)
        root.Add(wx.StaticText(self, label="Related &record:"), 0, wx.LEFT | wx.RIGHT, 5)
        self.records = wx.ListBox(self)
        root.Add(self.records, 0, wx.ALL | wx.EXPAND, 5)
        root.Add(wx.StaticText(self, label="&Differences (read only):"), 0,
                 wx.LEFT | wx.RIGHT, 5)
        self.differences = wx.ListCtrl(
            self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.LC_NO_HEADER,
            size=self.FromDIP((-1, 110)))
        self.differences.InsertColumn(0, "Difference", width=self.FromDIP(640))
        root.Add(self.differences, 1, wx.ALL | wx.EXPAND, 5)
        root.Add(wx.StaticText(self, label="&Version:"), 0, wx.LEFT | wx.RIGHT, 5)
        self.options = wx.Choice(self)
        root.Add(self.options, 0, wx.ALL | wx.EXPAND, 5)
        root.Add(wx.StaticText(self, label="Rec&ommendation (read only):"), 0,
                 wx.LEFT | wx.RIGHT, 5)
        self.recommendation = wx.TextCtrl(
            self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_NO_VSCROLL,
            size=self.FromDIP((-1, 44)))
        root.Add(self.recommendation, 0, wx.ALL | wx.EXPAND, 5)
        root.Add(wx.StaticText(self, label="Status (read only):"), 0, wx.LEFT | wx.RIGHT, 5)
        self.status = wx.TextCtrl(
            self, value="Select a group and choose a version for every record.",
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_NO_VSCROLL,
            size=self.FromDIP((-1, 44)))
        root.Add(self.status, 0, wx.ALL | wx.EXPAND, 5)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.resolve = wx.Button(self, label="Re&solve group…")
        self.next_group = wx.Button(self, label="&Next group")
        close = wx.Button(self, wx.ID_CANCEL, "Close")
        for button in (self.resolve, self.next_group, close):
            buttons.Add(button, 0, wx.RIGHT, 5)
        root.Add(buttons, 0, wx.ALL, 5)
        self.SetSizer(root)
        self.SetSize(self.FromDIP((720, 640)))
        self.SetMinSize(self.FromDIP((500, 460)))
        # Arrowing through groups only previews; Enter, Tab or a mouse pick applies.
        self.group_commit = bind_commit_choice(
            self.group_choice, lambda: self.on_group(None, speak=True),
            on_pending=lambda text: self._set_status(text, speak=True))
        self.records.Bind(wx.EVT_LISTBOX, self.on_record)
        self.options.Bind(wx.EVT_CHOICE, self.on_option)
        self.resolve.Bind(wx.EVT_BUTTON, self.on_resolve)
        self.next_group.Bind(wx.EVT_BUTTON, self.on_next_group)
        # Char hook runs before the list control's own key handling (and screen readers).
        self.differences.Bind(wx.EVT_CHAR_HOOK, self._on_differences_key)
        self.differences.Bind(wx.EVT_SIZE, self._on_differences_size)
        self.resolve.Enable(False)
        bind_context_help(
            self,
            {
                self.group_choice: "Choose the set of related conflicting records to review.",
                self.records: "Choose each related record and then review its versions.",
                self.differences: "One line per field, changed fields first. Links are "
                                  "never shown, only whether they are the same. Press "
                                  "Control+C to copy a line.",
                self.options: "Choose the version to keep for this record. The recommended "
                              "version is preselected but nothing changes until you resolve.",
                self.recommendation: "Why a version is recommended, or why there is none.",
                self.resolve: "Confirm the selected versions for every record as one group.",
                self.next_group: "Go to the next group without resolving; your choices are kept.",
                self.blocked: "What this group is about, and why it cannot be resolved yet "
                              "if something is missing.",
                self.status: "What still needs a choice, and the result of resolving.",
                **standard_buttons(self, cancel=(
                    "Close without resolving the groups you have not resolved. They stay "
                    "waiting for review; File, Review Sync Conflicts reopens them.")),
            },
            "Review all related records before choosing a resolution. A chosen deletion "
            "can remove data. Meeting links are never shown here.",
            title="Meeting Sync Conflict Help",
        )
        self.next_group.Enable(len(groups) > 1)
        if groups:
            self.group_choice.SetSelection(0)
            self.group_commit.sync()
            self.on_group(None, speak=True, delay_ms=300)
            self.group_choice.SetFocus()

    def _group_labels(self) -> list[str]:
        total = len(self.groups)
        return [_group_label(i, total, group) for i, group in enumerate(self.groups)]

    def _set_status(self, text: str, *, speak: bool = False, delay_ms: int = 0,
                    spoken: str = "") -> None:
        self.status.ChangeValue(redact(text))
        if speak:
            announce(redact(spoken) if spoken else self.status.GetValue(),
                     self.status, delay_ms=delay_ms)

    def _recommended(self, record) -> int:
        if self.group is None:
            return wx.NOT_FOUND
        return dict(self.group.recommendation).get((record.kind, record.identifier),
                                                   wx.NOT_FOUND)

    def _version_text(self, record, index: int) -> str:
        text = record.options[index].label
        if index == self._recommended(record):
            text += " (Recommended)"
        return redact(text)

    @staticmethod
    def _record_label(record) -> str:
        return redact(record.label or ("Meeting" if record.kind == "meeting" else "Folder"))

    def _progress(self) -> str:
        assert self.group is not None
        total = len(self.group.records)
        if self.group.blocked_reason:
            return "Blocked; this group cannot be resolved."
        if self.selections:
            return f"Selected {len(self.selections)} of {total} records."
        return "Select a version for every related record."

    def on_group(self, event: wx.CommandEvent | None, *, speak: bool = False,
                 delay_ms: int = 0) -> None:
        index = self.group_choice.GetSelection()
        if index == wx.NOT_FOUND:
            return
        self.group = self.groups[index]
        initial = {} if self.group.blocked_reason else dict(self.group.recommendation)
        self.selections = self._group_selections.setdefault(index, initial)
        self._record_index = -1
        self.records.Set([self._record_label(record) for record in self.group.records])
        self.options.Clear()
        self.differences.DeleteAllItems()
        self.blocked.ChangeValue(redact(
            " ".join(part for part in (self.group.blocked_reason, self.group.description) if part)
            or "None."
        ))
        self.recommendation.ChangeValue(redact(
            self.group.recommendation_reason
            or folder_sync_group_conflicts.NO_RECOMMENDATION
        ))
        total = len(self.group.records)
        summary = _group_summary(index, len(self.groups), self.group)
        self._set_status(f"{summary} {self._progress()}", speak=speak, delay_ms=delay_ms,
                         spoken=summary)
        self.resolve.Enable(not self.group.blocked_reason and total > 0
                            and len(self.selections) == total)
        if total:
            self.records.SetSelection(0)
            self.on_record(None)
        self.Layout()

    def on_record(self, event: wx.CommandEvent | None) -> None:
        if self.group is None:
            return
        index = self.records.GetSelection()
        if index == wx.NOT_FOUND:
            return
        self._record_index = index
        record = self.group.records[index]
        self.differences.DeleteAllItems()
        for line in record.differences or ("No field differences are available.",):
            self.differences.InsertItem(self.differences.GetItemCount(), redact(line))
        if self.differences.GetItemCount():
            self.differences.SetItemState(
                0, wx.LIST_STATE_FOCUSED | wx.LIST_STATE_SELECTED,
                wx.LIST_STATE_FOCUSED | wx.LIST_STATE_SELECTED)
        self.options.Set([self._version_text(record, i) for i in range(len(record.options))])
        chosen = self.selections.get((record.kind, record.identifier), wx.NOT_FOUND)
        self.options.SetSelection(chosen)
        self.options.Enable(True)

    def on_option(self, event: wx.CommandEvent | None) -> None:
        if self.group is None or self._record_index < 0:
            return
        index = self.options.GetSelection()
        record = self.group.records[self._record_index]
        if not 0 <= index < len(record.options):
            return
        if self.group.blocked_reason:
            # Nothing can be chosen in a blocked group: undo the pick and say why,
            # rather than silently ignoring it (the choice keeps focus).
            self.options.SetSelection(
                self.selections.get((record.kind, record.identifier), wx.NOT_FOUND))
            self._set_status("This group is blocked; it can't be resolved.", speak=True)
            return
        before = len(self.selections)
        self.selections[(record.kind, record.identifier)] = index
        self.resolve.Enable(len(self.selections) == len(self.group.records))
        # Speak only when the count changes, not on every version arrowed past.
        self._set_status(f"Selected {len(self.selections)} of {len(self.group.records)} records.",
                         speak=len(self.selections) != before)

    def on_next_group(self, event: wx.CommandEvent | None) -> None:
        if not self.groups or self._writing:
            return
        if len(self.groups) == 1:
            self._set_status("This is the only group.", speak=True)
            return
        index = self.group_choice.GetSelection()
        self.group_choice.SetSelection((index + 1) % len(self.groups))
        self.group_commit.sync()
        self.on_group(None, speak=True)

    def _on_differences_key(self, event: wx.KeyEvent) -> None:
        if (event.GetKeyCode() == ord("C") and event.ControlDown()
                and not event.AltDown() and not event.ShiftDown()):
            self.copy_difference()
            return
        event.Skip()

    def _on_differences_size(self, event: wx.SizeEvent) -> None:
        width = self.differences.GetClientSize().width
        if width > 0:
            self.differences.SetColumnWidth(0, width)
        event.Skip()

    def copy_difference(self) -> bool:
        index = self.differences.GetFirstSelected()
        if index == wx.NOT_FOUND:
            index = self.differences.GetFocusedItem()
        if index == wx.NOT_FOUND:
            return False
        text = self.differences.GetItemText(index)
        if not wx.TheClipboard.Open():
            self._set_status("The clipboard is busy. Try again.", speak=True)
            return False
        try:
            wx.TheClipboard.SetData(wx.TextDataObject(text))
        finally:
            wx.TheClipboard.Close()
        announce("Copied.", self.status)
        return True

    def on_resolve(self, event: wx.CommandEvent | None) -> None:
        group = self.group
        if group is None or group.blocked_reason or self._writing:
            return
        keys = {(record.kind, record.identifier) for record in group.records}
        if not keys or set(self.selections) != keys:
            self._set_status("Choose a version for every related record first.", speak=True)
            return
        lines = [
            f"{self._record_label(record)}: "
            f"{self._version_text(record, self.selections[(record.kind, record.identifier)])}"
            for record in group.records
        ]
        if wx.MessageBox(
            "Resolve this group with these versions?\n\n" + "\n".join(lines)
            + "\n\nThe chosen versions are shared with your other devices.",
            "Confirm group resolution", wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self
        ) != wx.YES:
            return
        if self._closed:
            return
        selections = dict(self.selections)
        self._submit(
            lambda: folder_sync_group_conflicts.resolve_group(
                self.database_path, group, selections
            ),
            self._resolve_done, writing=True,
        )
        # Focus the status box before disabling the focused Resolve button.
        self._set_status("Resolving the entire group…")
        self.status.SetFocus()
        self._enable_controls(False)

    def _enable_controls(self, enable: bool) -> None:
        for control in (self.group_choice, self.records, self.options, self.resolve,
                        self.next_group, self.FindWindow(wx.ID_CANCEL)):
            control.Enable(enable)

    def _resolve_done(self, future: Future) -> None:
        try:
            future.result()
        except _ERRORS as error:
            summary = ("Resolution failed. No partial resolution was committed. "
                       "Reopen review to refresh the group and try again.")
            self._set_status(summary + " " + _safe_message(error))
            # Resolve stays disabled: the group must be refreshed before a retry.
            cancel = self.FindWindow(wx.ID_CANCEL)
            for control in (self.group_choice, self.records, self.options, cancel):
                control.Enable(True)
            self.next_group.Enable(len(self.groups) > 1)
            cancel.SetFocus()
            # Error details stay in the status box; only the summary is spoken.
            announce(summary, self.status, delay_ms=150)
            return
        self.on_change()
        if self._closed:
            return
        # Re-read after this person's own resolution only; never on a background sync.
        # Close stays available (not writing now), so Escape works during the re-read.
        self.FindWindow(wx.ID_CANCEL).Enable(True)
        self._set_status("Group resolved. Checking what is left to review…")
        self._submit(
            lambda: folder_sync_group_conflicts.read_groups(self.database_path),
            self._refreshed,
        )

    def _refreshed(self, future: Future) -> None:
        try:
            groups = future.result()
        except _ERRORS:
            groups = None
        if not groups:
            self.remaining = 0 if groups is not None else None
            # The opener speaks this after ShowModal returns, so closing the dialog
            # (and the focus change it causes) does not cut it off.
            self.closing_message = ("Group resolved. No more sync items need review."
                                    if groups is not None else "Group resolved.")
            self._invalidate()
            self.EndModal(wx.ID_OK)
            return
        self.remaining = len(groups)
        self.groups = groups
        self._group_selections = {}
        self.group_choice.Set(self._group_labels())
        self.group_choice.SetSelection(0)
        self.group_commit.sync()
        self._enable_controls(True)
        self.next_group.Enable(len(groups) > 1)
        self.group_choice.SetFocus()
        left = _count(len(groups), "group remains", "groups remain")
        self.on_group(None)
        summary = _group_summary(0, len(groups), self.group)
        self._set_status(f"Group resolved. {left}. {summary} {self._progress()}",
                         speak=True, delay_ms=150,
                         spoken=f"Group resolved. {left}. {summary}")
