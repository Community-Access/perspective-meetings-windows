"""Connect the meeting window to per-device folder synchronization."""

import sqlite3
import threading
import time
from datetime import datetime

import wx

from . import speech
from .folder_sync_runtime import FolderSyncRuntime

#: No key pressed for this long (and no dialog open) counts as idle.
IDLE_SECONDS = 3.0
#: How often a queued review retries while the app is busy.
RETRY_MS = 5000
#: Lets the spoken notice finish before the review dialog takes focus.
OPEN_DELAY_MS = 1200
REVIEW_SHORTCUT = "Ctrl+Shift+R"


def review_text(result):
    """Lead the status with what needs the person, in announce-friendly words.

    Both counts are review groups, as Preferences and Review conflicts count
    them: ``conflicts`` is conflict groups and ``blocked`` folder-change groups.
    """
    blocked = result.get("blocked", 0)
    conflicts = result.get("conflicts", 0)
    notices = result.get("notices", 0)
    parts = []
    if blocked:
        parts.append(
            f'{blocked} folder change{"" if blocked == 1 else "s"} '
            f'need{"s" if blocked == 1 else ""} review'
        )
    if conflicts:
        parts.append(
            f'{conflicts} conflict group{"" if conflicts == 1 else "s"} '
            f'need{"s" if conflicts == 1 else ""} review'
        )
    if notices:
        parts.append(
            f'{notices} sync notice{"" if notices == 1 else "s"} '
            f'need{"s" if notices == 1 else ""} review'
        )
    if not parts:
        return ""
    return (" and ".join(parts)
            + f". Press {REVIEW_SHORTCUT} or choose File, Review Sync Conflicts. ")


def review_count(result):
    """Everything the review dialog lists: conflicts, folder changes and notices."""
    return (result.get("conflicts", 0) + result.get("blocked", 0)
            + result.get("notices", 0))


def _items_text(count):
    return f'{count} meeting sync item{"" if count == 1 else "s"} need{"s" if count == 1 else ""} review.'


class FolderSyncIntegration:
    def __init__(self, frame):
        self.frame = frame
        self._closed = False
        self._retry = None
        self.status = "Meeting sync is not configured. Open Preferences to set it up."
        self.runtime = None
        self.label = None
        self.button = None
        self.review_button = None
        self.read_status_button = None
        # Review state: count from the last check, and a queued automatic opening.
        self.review_count = 0
        self._last_key = float("-inf")
        self._user_sync = False
        self._queued = 0
        self._queued_direct = False
        self._open_timer = None
        self._review_open = False
        # When Sync Now was last chosen, and whether a menu is open (not idle).
        self._sync_started = float("-inf")
        self._menu_open = False
        if frame.database_path is not None:
            config_path = frame.database_path.parent / "folder-sync.json"
            self.runtime = FolderSyncRuntime(
                frame.library, frame.database_path, config_path, self._worker_result
            )

    @property
    def active(self):
        """The two libraries share controls but never share a worker or a database."""
        return getattr(self.frame, "cloud", None) or self

    def add_controls(self, panel, root):
        self.label = wx.StaticText(panel, label=self.status)
        root.Add(self.label, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.button = wx.Button(panel, label="S&ync Now")
        self.button.Bind(wx.EVT_BUTTON, lambda _event: self.frame.run_handler(self.active.sync_now))
        read_status = wx.Button(panel, label="Read Sync Status")
        read_status.Bind(
            wx.EVT_BUTTON,
            lambda _event: wx.MessageBox(self.active.status, "Meeting Sync Status", wx.OK, self.frame),
        )
        self.read_status_button = read_status
        # Alt+V opens the View menu in the main window, so the access key is W.
        self.review_button = wx.Button(panel, label="Revie&w Sync Conflicts…")
        self.review_button.Bind(
            wx.EVT_BUTTON, lambda _event: self.frame.run_handler(self.active.review_conflicts)
        )
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        buttons.Add(self.button, 0, wx.RIGHT, 8)
        buttons.Add(read_status, 0, wx.RIGHT, 8)
        buttons.Add(self.review_button)
        root.Add(buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self._update_controls()

    def start(self):
        # Bound last, so it runs before the window's own key handlers; it always skips.
        self.frame.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.frame.Bind(wx.EVT_MENU_OPEN, self._on_menu_open)
        self.frame.Bind(wx.EVT_MENU_CLOSE, self._on_menu_close)
        if self.runtime is not None:
            self.reload()

    def _on_key(self, event):
        self._last_key = time.monotonic()
        event.Skip()

    def _on_menu_open(self, event):
        self._menu_open = True
        event.Skip()

    def _on_menu_close(self, event):
        menu = event.GetMenu()
        # A submenu closing leaves its parent menu open.
        if menu is None or menu.GetParent() is None:
            self._menu_open = False
            # Keys pressed inside a menu never reach the char hook; count the menu as typing.
            self._last_key = time.monotonic()
        event.Skip()

    def reason(self):
        if self.runtime is None:
            return "Meeting sync requires a persistent library."
        config = self.runtime.config
        if config is None or not config.connected:
            return "Configure meeting folder sync in Preferences first."
        if config.paused:
            return "Resume meeting folder sync in Preferences first."
        if self.runtime._stopping:
            return "The previous meeting sync check is still stopping."
        return ""

    def review_reason(self):
        if self.runtime is None:
            return "Meeting sync requires a persistent library."
        config = self.runtime.config
        if config is None or not config.connected:
            return "Configure meeting folder sync in Preferences first."
        if self.review_count <= 0:
            return "No meeting sync conflicts need review."
        return ""

    def _update_controls(self):
        if self.label is not None:
            self.label.SetLabelText(self.active.status)
            self.label.GetParent().Layout()
        if self.button is not None:
            enable = not self.active.reason()
            if not enable and self.button.HasFocus() and self.read_status_button:
                self.read_status_button.SetFocus()
            self.button.Enable(enable)
        if self.review_button is not None:
            enable = not self.active.review_reason()
            if not enable and self.review_button.HasFocus():
                # Never leave focus on a control that is about to be disabled.
                target = self.read_status_button or self.button
                if target is not None:
                    target.SetFocus()
            self.review_button.Enable(enable)

    def _set_status(self, text):
        self.status = text
        self._update_controls()

    def reload(self):
        if self._closed or self.runtime is None:
            return
        if self._retry is not None:
            self._retry.Stop()
            self._retry = None
        try:
            self.runtime.reload()
        except RuntimeError as exc:
            self._set_status("Meeting sync: " + str(exc))
            self._retry = wx.CallLater(1000, self.reload)
            return
        except (OSError, ValueError, sqlite3.Error) as exc:
            self.runtime.close()
            self.runtime.config = None
            self._set_status("Meeting sync settings need attention: " + str(exc))
            return
        self.frame.reload()
        config = self.runtime.config
        if config is None or not config.connected:
            self.review_count = 0
            self._drop_queued()
            self._set_status("Meeting sync is disconnected. Open Preferences to configure it.")
        elif config.paused:
            self._set_status("Meeting sync is paused. Open Preferences to resume.")
        else:
            self._set_status("Meeting sync is checking the selected folder.")

    def open_settings(self, parent):
        if self.runtime is None:
            raise ValueError("Meeting sync requires a persistent library.")
        from .folder_sync_ui import FolderSyncDialog

        with FolderSyncDialog(
            parent, self.frame.database_path, self.runtime._config_path,
            self.reload, status_text=self.status,
        ) as dialog:
            dialog.ShowModal()

    def sync_now(self):
        reason = self.reason()
        if reason:
            raise ValueError(reason)
        self.runtime.request()
        self._user_sync = True
        self._sync_started = time.monotonic()
        self._set_status("Meeting sync is checking the selected folder.")

    # ------------------------------------------------------------- review
    def review_conflicts(self):
        """File > Review Sync Conflicts (Ctrl+Shift+R)."""
        reason = self.review_reason()
        if reason:
            raise ValueError(reason)
        self._drop_queued()
        # open_review ignores a second request while a review is opening or open.
        self.open_review()

    def _open_review_setting(self):
        config = self.runtime.config if self.runtime is not None else None
        return config is None or getattr(config, "open_review", True)

    def _idle(self, *, typing=True):
        """The window is active, no modal dialog is open and (optionally) no recent key."""
        frame = self.frame
        if not frame or frame.IsBeingDeleted() or not frame.IsShown() or frame.IsIconized():
            return False
        active = wx.GetActiveWindow()
        if active is None or wx.GetTopLevelParent(active) is not frame:
            return False
        if self._menu_open:
            return False
        if any(isinstance(window, wx.Dialog) and window.IsModal()
               for window in wx.GetTopLevelWindows()):
            return False
        return not typing or time.monotonic() - self._last_key >= IDLE_SECONDS

    def _drop_queued(self):
        self._queued = 0
        self._queued_direct = False
        if self._open_timer is not None:
            self._open_timer.Stop()
            self._open_timer = None

    def _review_found(self, count, previous, user):
        """React to the review count from a finished check (never touches an open review)."""
        if self._queued and count < self._queued:
            self._drop_queued()
        if count <= previous:
            return
        if not self._open_review_setting():
            speech.announce(
                f"{_items_text(count)} Press {REVIEW_SHORTCUT} to review.", self.label
            )
            return
        self._queued = count
        self._queued_direct = user
        self._try_open()

    def _try_open(self):
        self._open_timer = None
        if self._closed or not self._queued:
            return
        # After Sync Now the typing wait is skipped, unless a key was pressed
        # after the check started: then the person is busy and the normal rule applies.
        direct = self._queued_direct and self._last_key <= self._sync_started
        if self._review_open or not self._idle(typing=not direct):
            self._open_timer = wx.CallLater(RETRY_MS, self._try_open)
            return
        count = self._queued
        self._drop_queued()
        speech.announce(f"{_items_text(count)} Opening review.", self.label)
        announced = time.monotonic()
        self._open_timer = wx.CallLater(
            OPEN_DELAY_MS, lambda: self._open_announced(count, announced))

    def _open_announced(self, count, announced):
        self._open_timer = None
        if self._closed or self._review_open:
            return
        if self._last_key > announced or not self._idle(typing=False):
            # A key press or something else took over in the meantime; it stays
            # queued and waits for the normal idle rule.
            self._queued = max(count, self.review_count)
            self._queued_direct = False
            self._open_timer = wx.CallLater(RETRY_MS, self._try_open)
            return
        self.open_review()

    def open_review(self):
        """Read the review groups off the UI thread, then show the review dialog."""
        if self.active is not self or self._review_open or self.runtime is None or self._closed:
            return
        self._review_open = True
        # The review button stays enabled; focus goes back here after the review.
        focus = wx.Window.FindFocus()
        database = self.frame.database_path

        def work():
            from . import folder_sync_group_conflicts

            try:
                groups, error = folder_sync_group_conflicts.read_groups(database), None
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
                groups, error = None, exc
            wx.CallAfter(self._show_review, groups, error, focus)

        threading.Thread(target=work, daemon=True, name="meeting-sync-review").start()

    def _show_review(self, groups, error, focus=None):
        if self._closed or not self.frame or self.frame.IsBeingDeleted() or self.active is not self:
            self._review_open = False
            return
        closing = ""
        shown = False
        try:
            if error is not None:
                wx.MessageBox(
                    "Meeting sync items could not be read. Check library access and try again.",
                    "Review Sync Conflicts", wx.OK | wx.ICON_ERROR, self.frame,
                )
                return
            if not groups:
                self.review_count = 0
                speech.announce("No meeting sync items need review.", self.label)
                return
            from .folder_sync_ui import ConflictGroupsDialog

            with ConflictGroupsDialog(
                self.frame, self.frame.database_path, groups, self._after_resolution
            ) as dialog:
                shown = True
                dialog.ShowModal()
                remaining = dialog.remaining
                closing = dialog.closing_message
            if remaining is not None:
                self.review_count = remaining
        finally:
            self._review_open = False
            if not self._closed:
                self._update_controls()
                if shown:
                    wx.CallAfter(self._restore_focus, focus)
        if closing and not self._closed:
            # Spoken after the dialog closes, once focus has settled in the window.
            speech.announce(closing, self.label, delay_ms=300)

    def _restore_focus(self, focus):
        """Put focus back where it was before the review opened, if still usable."""
        if focus is None or self._closed or not self.frame or self.frame.IsBeingDeleted():
            return
        # ``not focus`` is also true when the window was destroyed meanwhile.
        if (not focus or wx.GetTopLevelParent(focus) is not self.frame
                or not focus.IsShownOnScreen() or not focus.IsEnabled()):
            focus = self.review_button if (
                self.review_button and self.review_button.IsEnabled()
            ) else self.read_status_button or self.button
        if focus:
            focus.SetFocus()

    def _after_resolution(self):
        self.reload()

    # ------------------------------------------------------------- results
    def _worker_result(self, result, error, generation):
        wx.CallAfter(self._deliver, result, error, generation)

    def _deliver(self, result, error, generation):
        if self._closed or not self.frame or self.frame.IsBeingDeleted():
            return
        if self.runtime is None or self.runtime.config is None:
            return
        if generation != self.runtime.generation:
            return
        if not self.runtime.config.connected or self.runtime.config.paused or self.runtime._stopping:
            return
        user = self._user_sync
        self._user_sync = False
        if error is not None:
            from .folder_sync_ui import redact

            self._set_status("Meeting sync could not check the folder: " + redact(str(error)))
            return
        if result["applied"] and self.active is self:
            self.frame.refresh_locations()
            self.frame.refresh()
        previous = self.review_count
        self.review_count = review_count(result)
        self._set_status(
            f'Meeting sync checked at {datetime.now().strftime("%X")}. '
            + review_text(result)
            + f'{result["queued"]} local changes queued; {result["pending"]} shared operations '
            f'waiting; {result["conflicts"]} conflict groups; '
            f'{result["missing_dependencies"]} missing dependencies. '
            "The provider and other devices cannot be confirmed by this local check."
        )
        if self.active is self:
            self._review_found(self.review_count, previous, user)

    def close(self):
        self._closed = True
        self._drop_queued()
        if self._retry is not None:
            self._retry.Stop()
            self._retry = None
        if self.runtime is not None:
            self.runtime.close()
