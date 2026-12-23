"""Manual update dialog; ``open_update_check(parent, checker=None, open_page=None)``.

Opening the dialog performs no network request. Check now reads the family's
signed release list and says whether a newer version is listed. When one is,
the person can open its release page or download and verify its file; the
download goes to their Downloads folder and nothing is installed or run.
"""

import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import wx

from .context_help import bind_context_help
from .updater import RELEASES_PAGE, UpdateChecker, UpdateError


def downloads_folder() -> Path:
    """The user's Downloads folder (falls back to the profile folder)."""
    folder = Path.home() / "Downloads"
    return folder if folder.is_dir() else Path.home()


def _free_name(folder: Path, name: str) -> Path:
    candidate = folder / name
    stem, suffix = os.path.splitext(name)
    number = 2
    while candidate.exists():
        candidate = folder / f"{stem} ({number}){suffix}"
        number += 1
    return candidate


def download_and_verify(checker: UpdateChecker, release, folder: Path) -> Path:
    """Stage privately, verify, then move into *folder* under a free name and re-verify."""
    staging = Path(tempfile.mkdtemp(prefix="pm-update-"))
    try:
        staged = staging / release.artifact_name
        checker.stage_artifact(release, staged)
        target = _free_name(folder, release.artifact_name)
        try:
            shutil.move(str(staged), str(target))
        except OSError:
            raise UpdateError("Could not save the download in your Downloads folder.") from None
        try:
            checker.verify_artifact(release, target)
        except UpdateError:
            try:
                target.unlink()
            except OSError:
                pass
            raise
        return target
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def describe(release) -> str:
    if release.is_newer:
        heading = (f"Perspective Meetings {release.version} is available. "
                   f"You have {release.current_version}.")
    else:
        heading = (f"You have the newest version, {release.current_version}. "
                   f"The newest listed release is {release.version}.")
    lines = [heading, ""]
    if release.published_at:
        lines.append(f"Published: {release.published_at[:10]}")
    lines.append(f"Download: {release.artifact_name}, {release.artifact_size:,} bytes")
    if release.notes.strip():
        lines += ["", "Release notes:", release.notes.strip()]
    return "\n".join(lines)


class UpdateCheckDialog(wx.Dialog):
    def __init__(self, parent, checker, open_page=None):
        super().__init__(parent, title="Check for Updates",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.checker = checker
        self.open_page = open_page or wx.LaunchDefaultBrowser
        self.release = None
        self.saved_path = None
        self._closed = False
        self._busy = False
        self._executor = None
        self._future = None
        self._task = None
        self._timer = wx.Timer(self)
        root = wx.BoxSizer(wx.VERTICAL)
        notice = wx.StaticText(
            self, label="Check now contacts the Perspective Meetings release list on the QUILL "
            "website only when you choose it. Nothing is downloaded unless you choose Download, "
            "and nothing is installed."
        )
        notice.Wrap(self.FromDIP(560))
        root.Add(notice, 0, wx.ALL | wx.EXPAND, 10)
        root.Add(wx.StaticText(self, label="Update &information:"), 0, wx.LEFT | wx.RIGHT, 10)
        self.details = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY)
        root.Add(self.details, 1, wx.ALL | wx.EXPAND, 10)
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.check_button = wx.Button(self, label="&Check now")
        self.page_button = wx.Button(self, label="Open release &page")
        self.download_button = wx.Button(self, label="&Download")
        self.folder_button = wx.Button(self, label="Show in &folder")
        close_button = wx.Button(self, wx.ID_CLOSE, label="Close")
        for button in (self.check_button, self.page_button, self.download_button,
                       self.folder_button):
            row.Add(button, 0, wx.RIGHT, 8)
        row.Add(close_button)
        root.Add(row, 0, wx.ALL, 10)
        self.SetSizerAndFit(root)
        self.SetMinSize(self.FromDIP((540, 340)))
        self.SetSize(self.FromDIP((660, 440)))
        self.Bind(wx.EVT_BUTTON, self.on_check, self.check_button)
        self.Bind(wx.EVT_BUTTON, self.on_page, self.page_button)
        self.Bind(wx.EVT_BUTTON, self.on_download, self.download_button)
        self.Bind(wx.EVT_BUTTON, self.on_folder, self.folder_button)
        self.Bind(wx.EVT_BUTTON, self.on_close, close_button)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self._window_id = self.GetId()
        self.Bind(wx.EVT_WINDOW_DESTROY, self.on_destroy)
        self.Bind(wx.EVT_TIMER, self._on_timer, self._timer)
        self.SetEscapeId(wx.ID_CLOSE)
        bind_context_help(
            self,
            {
                self.details: "Read the update check status or signed release information. "
                              "Use the arrow keys to review the text.",
                self.check_button: "Choose Check now to contact the Perspective Meetings "
                                   "release list and verify its signature. This does not "
                                   "download a file.",
                self.page_button: "Open the release page on GitHub in your web browser, "
                                  "where the release notes and downloads are.",
                self.download_button: "Download the newer release's file into your Downloads "
                                      "folder and check that it matches the signed release "
                                      "list. Nothing is installed or run.",
                self.folder_button: "Open File Explorer at the file you downloaded, so you "
                                    "can run it when you are ready.",
                close_button: "Close this dialog. A check already in progress may finish in "
                              "the background, but its result will be discarded.",
            },
            "Check whether a newer Perspective Meetings is available. The release list is "
            "signed, and a download is checked against it. Nothing is installed for you. "
            "Press Escape or Close to exit.",
            title="Update Check Help",
        )
        self._update_buttons()
        try:
            self.checker.check_configuration()
        except UpdateError as exc:
            self.details.SetValue(str(exc))
            self.check_button.Disable()
            self.details.SetFocus()
        else:
            self.details.SetValue("Choose Check now to find out whether a newer version "
                                  "is available.")
            self.check_button.SetFocus()

    def _update_buttons(self):
        newer = self.release is not None and self.release.is_newer
        self.check_button.Enable(not self._busy)
        self.page_button.Enable(self.release is not None and not self._busy)
        self.download_button.Enable(newer and not self._busy and self.saved_path is None)
        self.folder_button.Enable(self.saved_path is not None)

    def _start(self, task, work, status):
        if self._closed or self._busy:
            return
        self._busy = True
        self._task = task
        self._update_buttons()
        self.details.SetValue(status)
        try:
            self._executor = ThreadPoolExecutor(max_workers=1,
                                                thread_name_prefix="update-" + task)
            self._future = self._executor.submit(work)
            if not self._timer.Start(100):
                self._stop_check()
                self._finish(None, "Could not monitor the update " + task + ".")
        except RuntimeError:
            self._stop_check()
            self._finish(None, "Could not start the update " + task + ".")

    def on_check(self, _event):
        if self._closed or self._busy:
            return
        self.release = None
        self.saved_path = None
        self._start("check", self.checker.check, "Checking for a newer version...")

    def on_download(self, _event):
        if self.release is None or not self.release.is_newer:
            return
        release = self.release
        folder = downloads_folder()
        self._start("download", lambda: download_and_verify(self.checker, release, folder),
                    f"Downloading {release.artifact_name} and checking it against the signed "
                    "release list. This can take a few minutes...")

    def on_page(self, _event):
        url = self.release.page_url if self.release is not None else RELEASES_PAGE
        if not self.open_page(url):
            self.details.SetValue(f"Could not open the web browser. The release page is {url}")
            self.details.SetFocus()

    def on_folder(self, _event):
        if self.saved_path is None:
            return
        try:
            subprocess.Popen(["explorer.exe", f"/select,{self.saved_path}"])
        except OSError:
            self.details.SetValue(f"Could not open File Explorer. The file is {self.saved_path}")
            self.details.SetFocus()

    def _on_timer(self, _event):
        if self._closed or self._future is None or not self._future.done():
            return
        future = self._future
        task = self._task or "check"
        if future.cancelled():
            result, error = None, f"The update {task} was cancelled."
        else:
            failure = future.exception()
            if isinstance(failure, UpdateError):
                result, error = None, str(failure)
            elif failure is not None:
                result, error = None, f"The update {task} failed unexpectedly; try again later."
            else:
                result, error = future.result(), None
        self._stop_check()
        self._finish(result, error)

    def _stop_check(self):
        self._timer.Stop()
        if self._future is not None:
            self._future.cancel()
            self._future = None
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None

    def _finish(self, result, error):
        task = self._task
        self._busy = False
        self._task = None
        if error is not None:
            self.details.SetValue(error)
        elif task == "download":
            self.saved_path = result
            self.details.SetValue(
                f"Downloaded and verified: {result}\n\nThe file matches the signed release "
                "list. Choose Show in folder, then open it when you are ready. Windows checks "
                "its publisher signature when it runs.")
        elif result is not None:
            self.release = result
            self.details.SetValue(describe(result))
        self._update_buttons()
        self.details.SetFocus()

    def on_close(self, _event):
        self._closed = True
        self._stop_check()
        if self.IsModal():
            self.EndModal(wx.ID_CLOSE)
        else:
            self.Destroy()

    def on_destroy(self, event):
        # Destroy() of a top-level window is deferred to idle time; wx then sends the
        # destroy event with a new wrapper object, so "is self" alone misses it.
        if event.GetEventObject() is self or event.GetId() == getattr(self, "_window_id", None):
            self._closed = True
            self._stop_check()
        event.Skip()

    def Destroy(self):
        # Stop the timer and any check before wx deletes the window later.
        self._closed = True
        self._stop_check()
        return super().Destroy()


def open_update_check(parent, checker=None, open_page=None):
    """Open the manual checker for this build's configuration (no network until asked)."""
    if checker is None:
        from .updater import build_checker

        checker = build_checker()
    with UpdateCheckDialog(parent, checker, open_page) as dialog:
        dialog.ShowModal()
