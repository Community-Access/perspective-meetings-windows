"""Optional My Techopolis session, sign-in and review for the Meetings window."""

import sqlite3
import threading
from datetime import datetime

import wx

from . import cloud_api, speech
from .cloud_library import CloudLibrary, local_archive, validated
from .context_help import bind_context_help
from .transfer import import_archive, preview_import


def _background(work, done):
    """Keep HTTP off the UI thread. Never report raw network exceptions."""
    def run():
        try:
            result = work()
        except cloud_api.CloudError as error:
            wx.CallAfter(done, None, type(error)(str(error)))
        except Exception:
            wx.CallAfter(done, None, cloud_api.CloudError("Could not sync. Please try again."))
        else:
            wx.CallAfter(done, result, None)

    threading.Thread(target=run, daemon=True, name="my-techopolis").start()


class SignInDialog(wx.Dialog):
    def __init__(self, parent):
        super().__init__(parent, title="Sign in to My Techopolis",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.result = None
        root = wx.BoxSizer(wx.VERTICAL)
        note = wx.StaticText(self, label=(
            "Use your verified My Techopolis email and password. Create an account or "
            "reset your password at perspectivemeetings.com.\n\n"
            "This opens a separate cloud library. Changes there sync automatically, "
            "including full meeting links and passcodes. A readable copy is kept on this "
            "device while you are signed in, and removed at sign-out once your changes "
            "are sent. Your local library stays separate."
        ))
        note.Wrap(self.FromDIP(450))
        root.Add(note, 0, wx.ALL, 12)
        root.Add(wx.StaticText(self, label="&Email:"), 0, wx.LEFT, 12)
        self.email = wx.TextCtrl(self, name="My Techopolis email")
        root.Add(self.email, 0, wx.EXPAND | wx.ALL, 12)
        root.Add(wx.StaticText(self, label="&Password:"), 0, wx.LEFT, 12)
        self.password = wx.TextCtrl(self, style=wx.TE_PASSWORD, name="Password")
        root.Add(self.password, 0, wx.EXPAND | wx.ALL, 12)
        self.status = wx.StaticText(self, label="You will stay signed in until you sign out or exit.")
        root.Add(self.status, 0, wx.LEFT | wx.RIGHT, 12)
        buttons = wx.StdDialogButtonSizer()
        self.submit = wx.Button(self, wx.ID_OK, "&Sign in")
        cancel = wx.Button(self, wx.ID_CANCEL)
        buttons.AddButton(self.submit)
        buttons.AddButton(cancel)
        buttons.Realize()
        root.Add(buttons, 0, wx.ALL | wx.EXPAND, 12)
        self.SetSizerAndFit(root)
        self.submit.SetDefault()
        self.submit.Bind(wx.EVT_BUTTON, self._sign_in)
        bind_context_help(self, {
            self.email: "Enter the verified email address you use to sign in with a password.",
            self.password: "Enter your My Techopolis password. Windows masks this field. "
                           "The app sends it to Firebase for sign-in and never saves it.",
            self.submit: "Open your separate cloud library. This does not copy local meetings.",
            cancel: "Return to your local library without opening a cloud library.",
        }, "Use your My Techopolis email and password to sync with Perspective Meetings on "
           "the web. A readable copy of cloud links is on this PC while you are signed in. "
           "It is removed at sign-out unless changes are still waiting to be sent.",
           title="My Techopolis Sign-in Help")
        self.email.SetFocus()

    def _sign_in(self, event):
        email, password = self.email.GetValue(), self.password.GetValue()
        if not email.strip() or not password:
            wx.MessageBox("Enter your email and password.", "Sign in", wx.OK, self)
            (self.email if not email.strip() else self.password).SetFocus()
            return
        self.password.ChangeValue("")
        self.FindWindow(wx.ID_CANCEL).SetFocus()
        for control in (self.email, self.password, self.submit):
            control.Disable()
        self.status.SetLabelText("Signing in and checking your cloud library…")
        speech.announce(self.status.GetLabel(), self.status)

        def connect():
            session = cloud_api.sign_in(email, password)
            return session, session.snapshot()

        _background(connect, self._finished)

    def _finished(self, result, error):
        if not self or not self.IsModal():
            return
        if error:
            for control in (self.email, self.password, self.submit):
                control.Enable()
            self.status.SetLabelText("Sign-in failed.")
            wx.MessageBox(str(error), "Sign in", wx.OK | wx.ICON_ERROR, self)
            self.password.SetFocus()
            return
        self.result = result
        self.EndModal(wx.ID_OK)


def _describe(record, names):
    if record is None:
        return "Absent"
    group, row = record
    parent = row.get("parentID") or row.get("folderID")
    place = "Trash" if group == "trash" else names.get(parent, "Top level")
    return f'{row["name"]} in {place}' + (f' — {row["link"]}' if "link" in row else "")


def _review_text(library, remote):
    def names(folders):
        return {r["id"]: r["name"] for r in folders}

    base = names(library._base()["folders"])
    draft = names(library.list_folders())
    online = names(remote["folders"])
    lines = ["Compare your pending changes with the latest cloud copy. Links may contain "
             "passcodes. Applying your edits replaces the listed records, including any "
             "online edits to them. Other cloud changes are kept."]
    for (kind, _), old, new, latest in library.review(remote):
        lines.append(f"\n{kind.capitalize()}\nBefore: {_describe(old, base)}\n"
                     f"On this PC: {_describe(new, draft)}\nOnline: {_describe(latest, online)}")
    if len(lines) == 1:
        lines.append("Your pending edits cancel each other out. Use the cloud copy.")
    return "\n".join(lines)


class CloudReviewDialog(wx.Dialog):
    def __init__(self, parent, message):
        super().__init__(parent, title="Review My Techopolis changes",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        root = wx.BoxSizer(wx.VERTICAL)
        text = wx.TextCtrl(self, value=message, name="Changes to review",
                           style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2,
                           size=self.FromDIP((620, 310)))
        root.Add(text, 1, wx.ALL | wx.EXPAND, 12)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        apply = wx.Button(self, wx.ID_YES, "&Apply my edits")
        discard = wx.Button(self, wx.ID_NO, "&Use cloud copy")
        cancel = wx.Button(self, wx.ID_CANCEL)
        for button in (apply, discard, cancel):
            buttons.Add(button, 0, wx.RIGHT, 8)
        root.Add(buttons, 0, wx.ALL, 12)
        self.SetSizerAndFit(root)
        cancel.SetDefault()
        apply.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_YES))
        discard.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_NO))
        bind_context_help(self, {
            text: "Read each changed record before editing, on this PC and online. "
                  "The full private links are included for comparison.",
            apply: "Replace each listed online record with your version. You must confirm.",
            discard: "Discard all pending edits on this PC after confirmation.",
            cancel: "Keep your draft. Sync stays paused until you review again.",
        }, "Review your pending edits against the latest cloud library. "
           "Changes to other records are kept.", title="Cloud Sync Review Help")
        text.SetFocus()


def confirm_import(parent, preview):
    message = (f'Add {preview["meetings_added"]} meetings and {preview["folders_added"]} '
               f'folders to {parent.cloud.session.email}?\n'
               f'Already saved or in Trash: {preview["meetings_skipped"]}.\n\n'
               "The cloud service will receive full links, including any passcodes. "
               "Existing records will be kept.")
    return wx.MessageBox(message, "Copy to My Techopolis", wx.YES_NO | wx.NO_DEFAULT |
                         wx.ICON_WARNING, parent) == wx.YES


class CloudSync:
    """One session, one in-flight request. Local folder sync keeps its original database."""

    def __init__(self, frame, session, snapshot):
        self.frame = frame
        self.session = session
        self.library = CloudLibrary(frame.database_path.parent, session.uid, snapshot)
        self.library.set_outbox_change_notifier(self._edited)
        self.status = ""
        self.remote = None
        self._timer = None
        self._busy = self._closed = self._manual = False
        self._retry = 5

    def start(self):
        if self.library.pending:
            self.sync_now()
        else:
            self._current()

    def close(self):
        self._closed = True
        self.session.close()
        self._cancel_timer()
        return self.library.close_and_forget()

    def _status(self, message, *, announce=False):
        self.status = f"My Techopolis ({self.session.email}). {message}"
        self.frame.folder_sync._update_controls()
        if announce:
            speech.announce(message, self.frame.folder_sync.label, delay_ms=150)

    def _cancel_timer(self):
        if self._timer:
            self._timer.Stop()
            self._timer = None

    def _schedule(self, seconds):
        self._cancel_timer()
        self._timer = wx.CallLater(seconds * 1000, self._sync)

    def _edited(self):
        if self.remote is None and not self._busy:
            self._status("Changes saved on this PC. Waiting to sync.")
            self._schedule(1)

    def _current(self):
        self._status(f'Synced at {datetime.now().strftime("%X")}.', announce=self._manual)
        self._manual = False
        self._schedule(60)

    def reason(self):
        if self.remote is not None:
            return "Review your My Techopolis changes first. Press Ctrl+Shift+R."
        if self._busy:
            return "Cloud sync is already running."
        return ""

    def review_reason(self):
        return "" if self.remote is not None else "No cloud changes need review."

    def sync_now(self):
        self._manual = True
        self._sync()

    def _sync(self):
        if self._closed or self.reason():
            return
        self._cancel_timer()
        try:
            operation = self.library.next_operation()
            cursor = self.library.cursor
        except (sqlite3.Error, ValueError):
            self._failed("Could not read the cloud cache.")
            return
        self._busy = True
        self._status("Syncing…")
        session = self.session

        def work():
            if operation is None:
                return None, session.changes(cursor)
            receipt = session.commit(operation)
            if receipt is None and not self._closed:
                return None, session.snapshot()
            return receipt, None

        _background(work, lambda result, error: self._finish(operation, result, error))

    def _failed(self, message):
        self._status(message + " Will retry.", announce=self._manual or self._retry == 5)
        self._manual = False
        self._schedule(self._retry)
        self._retry = min(self._retry * 2, 300)

    def _finish(self, operation, result, error):
        if self._closed or not self.frame or self.frame.IsBeingDeleted():
            return
        # Do not change the records underneath an open editor, import preview or confirmation.
        if any(isinstance(w, wx.Dialog) and w.IsModal() for w in wx.GetTopLevelWindows()):
            self._timer = wx.CallLater(500, self._finish, operation, result, error)
            return
        self._busy = False
        if isinstance(error, cloud_api.SignInRequired):
            self.frame.sign_out(expired=True)
            wx.MessageBox(str(error) + " Pending edits remain on this PC.", "My Techopolis",
                          wx.OK | wx.ICON_WARNING, self.frame)
            return
        if error:
            self._failed(str(error))
            return
        try:
            receipt, snapshot = result
            if operation is not None:
                if receipt is None:
                    self.remote = validated(snapshot)
                    self._status("Upload paused. Press Ctrl+Shift+R to review changes.", announce=True)
                    return
                self.library.acknowledge(operation, receipt)
            elif snapshot is not None and self.library.download(snapshot):
                self.frame.reload()
            self._retry = 5
            if operation is not None or self.library.pending:
                self._sync()  # Drain in order, then pull even after a replayed receipt.
            else:
                self._current()
        except (sqlite3.Error, ValueError):
            self._failed("Could not apply cloud changes. Your local copy is safe.")

    def review_conflicts(self):
        if self.remote is None:
            return
        with CloudReviewDialog(self.frame, _review_text(self.library, self.remote)) as dialog:
            choice = dialog.ShowModal()
        if choice not in (wx.ID_YES, wx.ID_NO):
            return
        keep = choice == wx.ID_YES
        prompt = ("Upload your listed changes and replace any competing online edits?" if keep
                  else "Discard all pending edits on this PC and use the cloud copy?")
        if wx.MessageBox(prompt, "My Techopolis", wx.YES_NO | wx.NO_DEFAULT |
                         wx.ICON_WARNING, self.frame) != wx.YES:
            return
        self.library.resolve(self.remote, keep_edits=keep)
        self.remote = None
        self.frame.reload()
        self.sync_now()

    def copy_local(self):
        archive = local_archive(self.frame.local_library)
        preview = preview_import(self.library, archive)
        if confirm_import(self.frame, preview):
            import_archive(self.library, archive)
            self.frame.reload()
