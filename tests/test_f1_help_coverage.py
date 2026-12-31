"""Gate: every focusable control in every window has its own F1 topic.

F1 says what the focused control does, then what the window is for
(context_help.show_context_help). A control missing from its window's topics
falls back to the window's purpose alone, which tells a screen-reader user
nothing about the control they are on -- and nothing announces the gap. So
this test builds every window the app can open, walks its controls, and fails
on any focusable one without a topic of its own.

Adding a window: give it an entry in WINDOWS (a factory that builds it, or
that runs the command opening it with ShowModal intercepted). The AST check
below fails until you do, for every wx.Dialog/wx.Frame/wx.Panel subclass and
every inline stock dialog in perspective_meetings.

Adding a control: give it a topic in the window's set_context_help or
bind_context_help dict. Purely decorative or static controls only may be
exempted, in EXEMPT, with the reason.
"""

from __future__ import annotations

import ast
import contextlib
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")

wx = pytest.importorskip("wx")

from perspective_meetings import context_help

PACKAGE = Path(__file__).resolve().parents[1] / "perspective_meetings"

# Never focusable: static labels, pictures, rules and progress bars, and the
# status bar (Tab never reaches it; View > Read Status speaks it instead).
STATIC_TYPES = (wx.StaticText, wx.StaticBitmap, wx.StaticLine, wx.Gauge, wx.StatusBar)

# Dialogs Windows draws itself; their controls are not ours to describe, and
# ACCESSIBILITY.md says system dialogs may offer their own help instead.
NATIVE_DIALOGS = {"MessageBox", "MessageDialog", "FileDialog", "DirDialog",
                  "ColourDialog", "FontDialog", "RichMessageDialog"}

# Stock wx dialogs that wx builds from ordinary controls: we can (and do)
# give their text box, list and buttons help, so each creation site needs an
# entry in WINDOWS just like a class.
STOCK_DIALOGS = {"Dialog", "TextEntryDialog", "PasswordEntryDialog",
                 "SingleChoiceDialog", "MultiChoiceDialog", "NumberEntryDialog"}

# (window key, control name or label) -> reason. Decorative or static only.
EXEMPT: dict[tuple[str, str], str] = {}


# ------------------------------------------------------------------ walking
def focusable_controls(top: wx.Window) -> list[wx.Window]:
    """Every control a user could Tab to in ``top``, shown or not.

    Hidden and disabled controls count: a state change shows or enables
    them, and F1 must already be ready. Panels and static boxes are
    containers; a collapsible pane is a control (its header) whose pane is
    walked as a container. Child top-level windows are separate windows.
    """
    found: list[wx.Window] = []

    def walk(parent: wx.Window) -> None:
        for child in parent.GetChildren():
            if child.IsTopLevel() or isinstance(child, context_help.ContextHelpDialog):
                continue
            if isinstance(child, wx.CollapsiblePane):
                found.append(child)
                walk(child.GetPane())
            elif isinstance(child, (wx.StaticBox, wx.Panel, wx.SplitterWindow)):
                walk(child)
            elif isinstance(child, STATIC_TYPES):
                continue
            elif isinstance(child, wx.Control) or child.AcceptsFocus():
                found.append(child)

    walk(top)
    return found


def describe(control: wx.Window) -> str:
    label = control.GetLabel() if hasattr(control, "GetLabel") else ""
    name = control.GetName()
    return f"{type(control).__name__} name={name!r} label={label!r}"


def own_topic(top: wx.Window, control: wx.Window) -> str:
    """The topic keyed on ``control`` itself, in ``top`` or a panel between.

    Deliberately stricter than context_help_for, which also answers from a
    parent (so the header of a collapsible pane reads the pane's topic): here a
    control inside that pane must still have its own.
    """
    node = control
    while node is not None:
        topics = getattr(node, "_context_help_topics", None)
        if topics and topics.get(control):
            return topics[control]
        if node is top:
            break
        node = node.GetParent()
    return ""


def gaps(key: str, top: wx.Window) -> list[str]:
    """Controls in ``top`` whose F1 would not describe the control itself."""
    problems = []
    fallback = getattr(top, "_context_help_fallback", "")
    if not hasattr(top, "_context_help_topics"):
        problems.append(f"{key}: the window has no set_context_help or bind_context_help")
    elif not fallback.strip():
        problems.append(f"{key}: the window has no purpose (empty fallback)")
    for control in focusable_controls(top):
        if (key, control.GetName()) in EXEMPT or (key, control.GetLabel()) in EXEMPT:
            continue
        topic = own_topic(top, control)
        if not topic.strip() or topic == fallback:
            problems.append(f"{key}: {describe(control)} has no topic of its own")
    return problems


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def app():
    return wx.GetApp() or wx.App(False)


class Harness:
    """Builds windows for one test, tearing every one of them down after."""

    def __init__(self, app, tmp_path, monkeypatch):
        self.app = app
        self.tmp_path = tmp_path
        self.monkeypatch = monkeypatch
        self.windows: list[wx.Window] = []
        self.cleanups: list = []
        self.checked: list[tuple[str, wx.Window]] = []
        self.problems: list[str] = []
        monkeypatch.setattr(wx, "MessageBox", lambda *_a, **_k: wx.NO)
        from perspective_meetings import speech

        monkeypatch.setattr(speech, "announce", lambda *_a, **_k: None, raising=False)

    def keep(self, window):
        self.windows.append(window)
        return window

    def frame(self):
        from perspective_meetings.app import MainFrame
        from perspective_meetings.library import Library

        database = self.tmp_path / "meetings.sqlite3"
        library = Library(database)
        library.add_meeting("Synthetic meeting", "https://example.org/j/1")
        library.add_folder("Synthetic folder")
        frame = self.keep(MainFrame(library, database))
        frame.reload()
        self.cleanups.append(library.close if hasattr(library, "close") else lambda: None)
        return frame

    def store(self):
        from perspective_meetings.calendar_store import CalendarStore

        store = CalendarStore(self.tmp_path / "meetings.sqlite3")
        store.add_event("Synthetic event", "2027-01-04", "09:00", "10:00", 15)
        self.cleanups.append(store.close)
        return store

    def capture_modal(self, key: str, run, answer=lambda _dialog: wx.ID_CANCEL) -> None:
        """Run a command that builds a dialog inline; check it at ShowModal.

        ``answer`` returns each dialog's result, so a command that asks twice
        (choose an account, then its password) reaches its second dialog.
        """
        seen = []

        def show(dialog):
            seen.append(dialog)
            self.checked.append((key, dialog))
            self.problems.extend(gaps(key, dialog))
            return answer(dialog)

        for cls in (wx.Dialog, wx.TextEntryDialog, wx.PasswordEntryDialog,
                    wx.SingleChoiceDialog, wx.MultiChoiceDialog):
            self.monkeypatch.setattr(cls, "ShowModal", show)
        run()
        assert seen, f"{key}: the command did not open its dialog"

    def close(self):
        for window in reversed(self.windows):
            if window and not window.IsBeingDeleted():
                window.Destroy()
        self.app.ProcessPendingEvents()
        for cleanup in reversed(self.cleanups):
            with contextlib.suppress(Exception):  # teardown must finish
                cleanup()


# ---------------------------------------------------------------- factories
def _main_frame(h):
    return [h.frame()]


def _calendar_panel(h):
    """The Events view: the calendar embedded in the main window."""
    from perspective_meetings.calendar_ui import CalendarPanel

    frame = h.frame()
    frame.switch_view("events")
    h.app.Yield()
    panels = [child for child in frame.GetChildren() if isinstance(child, CalendarPanel)]
    assert panels, "The Events view did not build a CalendarPanel"
    return panels


def _contacts_panel(h):
    """The Contacts view: iCloud contacts embedded in the main window."""
    from test_icloud_contacts_ui import FakeBackend

    from perspective_meetings.icloud_contacts_ui import ContactsPanel

    panel = ContactsPanel(h.frame(), object(), backend=FakeBackend())
    h.cleanups.insert(0, lambda: panel.shutdown() if panel else None)
    return [panel]


def _meeting_new(h):
    from perspective_meetings.app import MeetingDialog

    return [h.keep(MeetingDialog(h.frame()))]


def _meeting_edit(h):
    from perspective_meetings.app import MeetingDialog

    frame = h.frame()
    return [h.keep(MeetingDialog(frame, frame.records[0]))]


def _folder(h):
    from perspective_meetings.app import FolderDialog

    frame = h.frame()
    return [h.keep(FolderDialog(frame, frame.folders[0]))]


def _preferences(h):
    from perspective_meetings.app import PreferencesDialog

    return [h.keep(PreferencesDialog(h.frame()))]


def _palette(h):
    from perspective_meetings.app import Palette

    return [h.keep(Palette(h.frame()))]


def _inline(method):
    def factory(h):
        frame = h.frame()
        h.capture_modal(f"app:MainFrame.{method}", getattr(frame, method))
        return []

    return factory


def _event_editor(h):
    from perspective_meetings.calendar_event_editor import EventEditorDialog
    from perspective_meetings.calendar_ui import for_window

    store = h.store()
    return [h.keep(EventEditorDialog(None, store, for_window(None),
                                     initial_date=date(2027, 1, 4)))]


def _recurring(h):
    from perspective_meetings.calendar_recurrence_ui import RecurringEventsDialog
    from perspective_meetings.calendar_ui import CalendarDialog

    store = h.store()
    parent = h.keep(CalendarDialog(None, store, data_dir=h.tmp_path))
    return [h.keep(RecurringEventsDialog(parent, store, h.tmp_path))]


def _calendar_search(h):
    from test_calendar_search_ui import dialog_for

    return [h.keep(dialog_for(h.app))]


def _calendar(h):
    from perspective_meetings.calendar_ui import CalendarDialog

    return [h.keep(CalendarDialog(None, h.store(), data_dir=h.tmp_path))]


def _icloud_agenda_edit(h):
    from perspective_meetings.calendar_ui import ICloudAgendaEditDialog

    snapshot = {"title": "Synthetic", "location": "Room 1", "description": "Notes",
                "meeting_url": "https://example.com/meeting", "start": "2027-01-04T09:00",
                "end": "2027-01-04T10:00", "zone": "", "repeat": "None", "interval": "1",
                "count": "1", "all_day": False}
    return [h.keep(ICloudAgendaEditDialog(None, snapshot))]


def _remote_edit(h):
    from perspective_meetings.calendar_ui import RemoteEditDialog
    from perspective_meetings.outlook import EventSnapshot

    snapshot = EventSnapshot("id", '"v"', "account", "Planning", "2027-01-04T10:00:00",
                             "2027-01-04T11:00:00", "UTC", "UTC", 0, False)
    return [h.keep(RemoteEditDialog(None, "Outlook", "Planning", snapshot))]


def _event_details(h):
    from perspective_meetings.calendar_ui import EventDetailsDialog

    return [h.keep(EventDetailsDialog(None, "Title: Synthetic\nDate: 2027-01-04"))]


def _calendar_columns(h):
    from perspective_meetings.calendar_ui import CalendarColumnsDialog
    from perspective_meetings.calendar_view import defaults

    return [h.keep(CalendarColumnsDialog(None, defaults()))]


def _icloud_password(h):
    from perspective_meetings.calendar_ui import CalendarDialog

    dialog = h.keep(CalendarDialog(None, h.store(), data_dir=h.tmp_path))
    h.capture_modal("calendar_ui:_CalendarContent._prompt_icloud_password",
                    lambda: dialog._prompt_icloud_password("person@example.com"))
    return []


def _cloud_sign_in(h):
    from perspective_meetings.cloud_ui import SignInDialog

    return [h.keep(SignInDialog(None))]


def _cloud_review(h):
    from perspective_meetings.cloud_ui import CloudReviewDialog

    return [h.keep(CloudReviewDialog(None, "Synthetic change"))]


def _backup_options(h):
    from perspective_meetings.combined_backup_ui import BackupOptionsDialog

    return [h.keep(BackupOptionsDialog(None))]


def _restore_options(h):
    from perspective_meetings.combined_backup_ui import RestoreOptionsDialog

    return [h.keep(RestoreOptionsDialog(None, meetings=True, local_events=True,
                                        meetings_sync_configured=True))]


def _backup_progress(h):
    import threading

    from perspective_meetings.combined_backup_ui import BackupProgressDialog

    release = threading.Event()
    h.cleanups.insert(0, release.set)
    return [h.keep(BackupProgressDialog(None, lambda *_a, **_k: release.wait(5)))]


def _confirmation(h):
    from perspective_meetings.confirmations import ConfirmationDialog

    return [h.keep(ConfirmationDialog(None, "Confirm?", "Confirm", can_remember=True))]


def _folder_sync(h):
    from perspective_meetings import folder_sync_ui as ui

    parent = h.keep(wx.Frame(None))
    return [h.keep(ui.FolderSyncDialog(parent, h.tmp_path / "db", h.tmp_path / "config",
                                       lambda: None))]


def _conflict_groups(h):
    from test_folder_sync_ui import record

    from perspective_meetings import folder_sync_group_conflicts as groups
    from perspective_meetings import folder_sync_ui as ui

    parent = h.keep(wx.Frame(None))
    group = groups.ConflictGroup((record("folder", "f"), record("meeting", "m")))
    return [h.keep(ui.ConflictGroupsDialog(parent, h.tmp_path / "db", (group,),
                                           lambda: None))]


def _google_consent(h):
    from perspective_meetings import google_account_ui as ui

    return [h.keep(ui.GoogleConsentDialog(None))]


def _google_account(h):
    from perspective_meetings import google_account_ui as ui

    return [h.keep(ui.GoogleAccountDialog(None, h.tmp_path))]


def _google_agenda(h):
    from perspective_meetings import google_agenda_ui as ui

    return [h.keep(ui.GoogleAgendaDialog(None, h.tmp_path))]


def _google_write(h):
    from perspective_meetings import google_beta_ui as beta

    return [h.keep(beta.GoogleWriteConfirmation(None, "Write this?", "create"))]


def _google_beta(h):
    from test_google_beta_ui import Service

    from perspective_meetings import google_beta_ui as beta

    return [h.keep(beta.GoogleBetaDialog(None, str(h.tmp_path), service=Service()))]


def _google_person():
    from perspective_meetings.google_contacts import FullContact

    source = {"type": "CONTACT", "id": "c1"}
    return FullContact({
        "metadata": {"sources": [{"type": "CONTACT", "id": "c1", "etag": "v1"}]},
        "names": [{"displayName": "Synthetic Person", "givenName": "Synthetic"}],
        "emailAddresses": [
            {"value": "a@example.invalid", "type": "work",
             "metadata": {"source": source, "sourcePrimary": True}},
            {"value": "b@example.invalid", "metadata": {"source": source}},
        ],
        "memberships": [
            {"contactGroupMembership": {"contactGroupResourceName": "contactGroups/a"}},
        ],
    })


def _google_catalog():
    from perspective_meetings.google_contacts import GroupCatalog

    return GroupCatalog((
        {"resourceName": "contactGroups/a", "displayName": "Friends",
         "groupType": "USER_CONTACT_GROUP"},
        {"resourceName": "contactGroups/starred", "displayName": "Starred",
         "groupType": "SYSTEM_CONTACT_GROUP"},
    ))


def _google_contact_entry(field, entry):
    def factory(h):
        from perspective_meetings import google_contacts_ui as ui

        return [h.keep(ui.ContactEntryDialog(None, field, entry))]

    return factory


def _google_contact_editor(h):
    from perspective_meetings import google_contacts_ui as ui

    return [h.keep(ui.ContactEditorDialog(None, _google_person()))]


def _google_contact_groups(h):
    from perspective_meetings import google_contacts_ui as ui

    return [h.keep(ui.ContactGroupsDialog(None, _google_person(), _google_catalog()))]


def _google_draft_groups(h):
    from perspective_meetings import google_contacts_ui as ui

    return [h.keep(ui.DraftGroupsDialog(None, _google_catalog(), frozenset()))]


def _google_primary(h):
    from perspective_meetings import google_contacts_ui as ui

    return [h.keep(ui.ContactPrimaryDialog(None, _google_person()))]


def _google_contacts(h):
    from test_google_contacts_ui import Service

    from perspective_meetings import google_contacts_ui as ui

    return [h.keep(ui.GoogleContactsDialog(None, h.tmp_path, service=Service()))]


def _google_title_sync(h):
    from test_google_title_sync_ui import _dialog

    return [h.keep(_dialog(h.tmp_path))]


def _google(h):
    from test_google_ui import Service  # type: ignore[attr-defined]

    from perspective_meetings.google_ui import GoogleDialog

    return [h.keep(GoogleDialog(None, h.tmp_path, service=Service()))]


def _icloud_account(h):
    from perspective_meetings.icloud_account_ui import ICloudAccountDialog

    return [h.keep(ICloudAccountDialog(None, h.tmp_path))]


def _icloud_columns(h):
    from perspective_meetings import icloud_contacts_ui as ui

    return [h.keep(ui.ColumnsDialog(None, ["name", "emails"]))]


def _icloud_contact_entry(h):
    from test_icloud_contacts_ui import FakeBackend

    from perspective_meetings import icloud_contacts_ui as ui

    parent = h.keep(wx.Frame(None))
    return [h.keep(ui.ContactEntryDialog(parent, FakeBackend()))]


def _icloud_new_contact(h):
    from perspective_meetings import icloud_contacts_ui as ui

    return [h.keep(ui.NewContactDialog(None))]


def _icloud_contacts(picker):
    def factory(h):
        from test_icloud_contacts_ui import make

        dialog, _backend = make(picker=picker)
        return [h.keep(dialog)]

    return factory


def _icloud_contacts_editing(h):
    """The contact editor's rows exist only while a contact is being edited."""
    from test_icloud_contacts_ui import load_ada, make

    dialog, _backend = make()
    h.keep(dialog)
    load_ada(dialog)
    dialog.enter_edit()
    assert any(dialog.editor.rows.values()), "editing built no rows"
    return [dialog]


def _icloud_sign_in(h):
    from perspective_meetings import icloud_contacts_ui as ui

    return [h.keep(ui.ContactsSignInDialog(None))]


def _icloud_backup(h):
    import threading

    from perspective_meetings import icloud_contacts
    from perspective_meetings import icloud_contacts_ui as ui

    release = threading.Event()
    h.cleanups.insert(0, release.set)
    h.monkeypatch.setattr(icloud_contacts, "backup_contacts",
                          lambda *_a, **_k: release.wait(5) and 0)
    client = SimpleNamespace(close=lambda: None)
    return [h.keep(ui.ContactsBackupDialog(None, client, h.tmp_path / "contacts.vcf"))]

def _custom_label(h):
    from test_icloud_contacts_ui import load_ada, make

    dialog, _backend = make()
    h.keep(dialog)
    load_ada(dialog)
    dialog.enter_edit()
    editor = dialog.editor
    row = next(row for rows in editor.rows.values() for row in rows)
    h.capture_modal("contacts_editor:ContactEditor._custom_label",
                    lambda: editor._custom_label(row))
    return []


def _icloud_setup(h):
    from perspective_meetings.icloud_setup import ICloudSetupDialog

    return [h.keep(ICloudSetupDialog(None))]


def _icloud(h):
    from perspective_meetings.icloud_ui import ICloudDialog

    return [h.keep(ICloudDialog(None))]


def _icloud_create_calendar(h):
    from perspective_meetings.icloud_ui import ICloudDialog

    dialog = h.keep(ICloudDialog(None))
    h.capture_modal("icloud_ui:ICloudDialog.on_create_calendar",
                    lambda: dialog.on_create_calendar(None))
    return []


def _event_export(h):
    from perspective_meetings import ics_ui

    parent = h.keep(wx.Frame(None))
    return [h.keep(ics_ui.EventExportDialog(parent, {"name": "Synthetic",
                                                     "url": "https://example.org/j/1"}))]


def _invitation(h):
    from perspective_meetings import invitation_ui

    return [h.keep(invitation_ui.InvitationDialog(h.frame()))]


def _outlook_sync(h):
    from test_outlook_sync_ui import _dialog

    return [h.keep(_dialog(h.tmp_path)[0])]


def _outlook_draft(h):
    from perspective_meetings.outlook_ui import EventDraftDialog

    meeting = {"id": "saved-id", "name": "Saved", "url": "https://example.invalid/j/1"}
    return [h.keep(EventDraftDialog(None, [meeting], "sample"))]


def _outlook(h):
    from perspective_meetings import outlook_ui

    local_dir = h.tmp_path / "outlook"
    local_dir.mkdir()
    return [h.keep(outlook_ui.OutlookDialog(None, local_dir, client=object()))]


def _reminders(h):
    from perspective_meetings.reminder_ui import RemindersDialog

    return [h.keep(RemindersDialog(None, h.store()))]


def _reminder_window(h):
    from perspective_meetings.reminder_window import ReminderWindow

    owner = h.keep(wx.Frame(None))
    return [h.keep(ReminderWindow(owner, lambda *_: None, lambda *_: None, lambda *_: None))]


def _support(h):
    from perspective_meetings import support_ui

    return [h.keep(support_ui.SupportDialog(None))]


def _update_check(h):
    from perspective_meetings.updater import UpdateChecker
    from perspective_meetings.updater_ui import UpdateCheckDialog

    checker = UpdateChecker(feed_url=None, pinned_key=None, edition=None, channel=None)
    return [h.keep(UpdateCheckDialog(None, checker))]


# key -> factory. A key names the class ("module:Class") or, for a dialog
# built inline, the function that builds it ("module:Class.method"). A key
# with a "(variant)" suffix builds the same window in another state.

# ---- 2.2.0: DAV accounts, DAV calendar and contacts, All Contacts
class _FakeDAVStore:
    """A DAV account store with ``count`` accounts and no saved passwords."""

    def __init__(self, count):
        self.accounts = [{"id": f"dav-{index}", "display_name": f"Account {index}",
                          "username": f"person{index}@example.test", "provider": "fastmail",
                          "password": "", "has_password": False}
                         for index in range(count)]

    def list_accounts(self):
        return [dict(account) for account in self.accounts]

    def get_default(self, _kind):
        return None

    def get_account(self, account_id):
        return dict(next(account for account in self.accounts if account["id"] == account_id))


def _dav_client():
    return type("Client", (), {
        "dav_policy": type("Policy", (), {"validate": staticmethod(lambda url: url)})(),
        "close": lambda self: None,
    })()


def _calendar_dav_destination(h):
    from perspective_meetings.calendar_ui import CalendarDialog

    dialog = h.keep(CalendarDialog(None, h.store(), data_dir=h.tmp_path))
    account = {"id": "dav-0", "display_name": "Account 0", "username": "person"}
    calendars = [type("Calendar", (), {"url": "https://dav.example.test/one/", "name": "One"})()]
    h.capture_modal("calendar_ui:_CalendarContent._choose_dav_destination",
                    lambda: dialog._choose_dav_destination(
                        account, None, (_dav_client(), account, calendars)))
    return []


def _calendar_dav_password(h):
    from perspective_meetings.calendar_ui import CalendarDialog

    dialog = h.keep(CalendarDialog(None, h.store(), data_dir=h.tmp_path))
    h.capture_modal("calendar_ui:_CalendarContent._prompt_dav_password",
                    lambda: dialog._prompt_dav_password({"display_name": "Account 0"}))
    return []


def _calendar_dav_account(h):
    from perspective_meetings import dav_account
    from perspective_meetings.calendar_ui import CalendarDialog

    h.monkeypatch.setattr(dav_account, "DAVAccountStore", lambda _path: _FakeDAVStore(2))
    dialog = h.keep(CalendarDialog(None, h.store(), data_dir=h.tmp_path))
    h.capture_modal("calendar_ui:_CalendarContent._start_new_dav", dialog._start_new_dav)
    return []


def _dav_accounts(h):
    from perspective_meetings.dav_account_ui import DAVAccountDialog

    return [h.keep(DAVAccountDialog(None, h.tmp_path))]


def _dav_account_edit(h):
    from perspective_meetings.dav_account import DAVAccountStore
    from perspective_meetings.dav_account_ui import DAVAccountEditDialog

    return [h.keep(DAVAccountEditDialog(None, DAVAccountStore(h.tmp_path)))]


def _dav_browser(contacts):
    def factory(h):
        from perspective_meetings import dav_calendar, dav_calendar_ui, dav_contacts

        def offline(*_args):
            raise RuntimeError("offline test")

        h.monkeypatch.setattr(dav_contacts if contacts else dav_calendar, "connect", offline)
        dialog = h.keep(dav_calendar_ui.DAVCalendarDialog(
            None, {"id": "dav-0", "display_name": "Account 0"}, "secret", contacts=contacts))

        def stop():
            dialog.timer.Stop()
            dialog.executor.shutdown(wait=True)

        h.cleanups.insert(0, stop)
        return [dialog]

    return factory


def _open_dav(count):
    def factory(h):
        from perspective_meetings import dav_calendar_ui

        h.monkeypatch.setattr(dav_calendar_ui, "DAVAccountStore",
                              lambda _path: _FakeDAVStore(count))
        h.capture_modal("dav_calendar_ui:_open_dav",
                        lambda: dav_calendar_ui.open_dav_calendar(None, h.tmp_path))
        return []

    return factory


def _dav_contact_fields(h):
    from perspective_meetings import icloud_contacts
    from perspective_meetings.dav_contact_editor import DAVContactFieldDialog

    contact = icloud_contacts.Contact(
        "Alex Example", "https://contacts.example.test/book/alex.vcf", '"v1"',
        (icloud_contacts.ContactField(0, "Display name", "", "Alex Example"),
         icloud_contacts.ContactField(10, "Email", "Work", "alex@work.example"),
         icloud_contacts.ContactField(30, "Phone", "Mobile", "+1 555 010 0100")),
        b"BEGIN:VCARD\r\nVERSION:3.0\r\nEND:VCARD\r\n",
    )
    return [h.keep(DAVContactFieldDialog(None, contact))]


def _dav_new_contact(h):
    from perspective_meetings.dav_contact_editor import NewDAVContactDialog

    return [h.keep(NewDAVContactDialog(None))]


def _dav_event(h):
    from perspective_meetings.dav_event_editor import DAVEventEditorDialog

    return [h.keep(DAVEventEditorDialog(None, initial_date=date(2027, 1, 4)))]


def _unified_new_contact(h):
    from perspective_meetings.unified_contacts_ui import NewContactDialog

    return [h.keep(NewContactDialog(None, "Account 0 — Book"))]


def _unified_contacts_dialog(h):
    from perspective_meetings import unified_contacts_ui

    h.monkeypatch.setattr(unified_contacts_ui, "discover_sources", lambda *_a, **_k: [])
    dialog = h.keep(unified_contacts_ui.UnifiedContactsDialog(None, h.tmp_path))

    def stop():
        dialog.timer.Stop()
        dialog.executor.shutdown(wait=True)
        if dialog.model:
            dialog.model.close()

    h.cleanups.insert(0, stop)
    return dialog


def _unified_contacts(h):
    return [_unified_contacts_dialog(h)]


def _unified_password(h):
    """Choose an account (answered OK), then the password prompt."""
    dialog = _unified_contacts_dialog(h)
    dialog.future.result(timeout=5)
    dialog._finish(None)
    adapter = type("Adapter", (), {"credential_identity": lambda self: ("person",)})()
    dialog.model = SimpleNamespace(sources=[SimpleNamespace(id="dav:1", name="Account 0",
                                                            adapter=adapter)],
                                   close=lambda: None)
    h.capture_modal("unified_contacts_ui:UnifiedContactsDialog.on_password",
                    lambda: dialog.on_password(None),
                    answer=lambda shown: (wx.ID_OK if isinstance(shown, wx.SingleChoiceDialog)
                                          else wx.ID_CANCEL))
    assert len(h.checked) == 2, "on_password did not ask for the password"
    return []


WINDOWS = {
    "app:MainFrame": _main_frame,
    "app:MeetingDialog": _meeting_new,
    "app:MeetingDialog (edit)": _meeting_edit,
    "app:FolderDialog": _folder,
    "app:PreferencesDialog": _preferences,
    "app:Palette": _palette,
    "app:MainFrame.new_folder": _inline("new_folder"),
    "app:MainFrame.move_meeting": _inline("move_meeting"),
    "app:MainFrame.help": _inline("help"),
    "app:MainFrame.whats_new": _inline("whats_new"),
    "app:MainFrame.about": _inline("about"),
    "calendar_event_editor:EventEditorDialog": _event_editor,
    "calendar_recurrence_ui:RecurringEventsDialog": _recurring,
    "calendar_search_ui:CalendarSearchDialog": _calendar_search,
    "calendar_ui:CalendarDialog": _calendar,
    "calendar_ui:CalendarPanel": _calendar_panel,
    "calendar_ui:ICloudAgendaEditDialog": _icloud_agenda_edit,
    "calendar_ui:RemoteEditDialog": _remote_edit,
    "calendar_ui:EventDetailsDialog": _event_details,
    "calendar_ui:CalendarColumnsDialog": _calendar_columns,
    "calendar_ui:_CalendarContent._prompt_icloud_password": _icloud_password,
    "cloud_ui:SignInDialog": _cloud_sign_in,
    "cloud_ui:CloudReviewDialog": _cloud_review,
    "combined_backup_ui:BackupOptionsDialog": _backup_options,
    "combined_backup_ui:RestoreOptionsDialog": _restore_options,
    "combined_backup_ui:BackupProgressDialog": _backup_progress,
    "confirmations:ConfirmationDialog": _confirmation,
    "contacts_editor:ContactEditor": _icloud_contacts_editing,
    "contacts_editor:ContactEditor._custom_label": _custom_label,
    "folder_sync_ui:FolderSyncDialog": _folder_sync,
    "folder_sync_ui:ConflictGroupsDialog": _conflict_groups,
    "google_account_ui:GoogleConsentDialog": _google_consent,
    "google_account_ui:GoogleAccountDialog": _google_account,
    "google_agenda_ui:GoogleAgendaDialog": _google_agenda,
    "google_beta_ui:GoogleWriteConfirmation": _google_write,
    "google_beta_ui:GoogleBetaDialog": _google_beta,
    "google_contacts_ui:ContactEntryDialog": _google_contact_entry(
        "emailAddresses", {"value": "a@example.invalid", "type": "work"}),
    "google_contacts_ui:ContactEntryDialog (organization)": _google_contact_entry(
        "organizations", {"name": "Synthetic Co", "title": "Tester"}),
    "google_contacts_ui:ContactEntryDialog (birthday)": _google_contact_entry(
        "birthdays", {"date": {"year": 2000, "month": 1, "day": 2}}),
    "google_contacts_ui:ContactEntryDialog (event)": _google_contact_entry(
        "events", {"date": {"month": 1, "day": 2}, "type": "anniversary"}),
    "google_contacts_ui:ContactEditorDialog": _google_contact_editor,
    "google_contacts_ui:ContactGroupsDialog": _google_contact_groups,
    "google_contacts_ui:DraftGroupsDialog": _google_draft_groups,
    "google_contacts_ui:ContactPrimaryDialog": _google_primary,
    "google_contacts_ui:GoogleContactsDialog": _google_contacts,
    "google_title_sync_ui:GoogleTitleSyncDialog": _google_title_sync,
    "google_ui:GoogleDialog": _google,
    "icloud_account_ui:ICloudAccountDialog": _icloud_account,
    "icloud_contacts_ui:OrderedVisibilityDialog": _icloud_columns,
    "icloud_contacts_ui:ColumnsDialog": _icloud_columns,
    "icloud_contacts_ui:ContactEntryDialog": _icloud_contact_entry,
    "icloud_contacts_ui:NewContactDialog": _icloud_new_contact,
    "icloud_contacts_ui:ContactsDialog": _icloud_contacts(False),
    "icloud_contacts_ui:ContactsDialog (picker)": _icloud_contacts(True),
    "icloud_contacts_ui:ContactsPanel": _contacts_panel,
    "icloud_contacts_ui:ContactsSignInDialog": _icloud_sign_in,
    "icloud_contacts_ui:ContactsBackupDialog": _icloud_backup,
    "icloud_setup:ICloudSetupDialog": _icloud_setup,
    "icloud_ui:ICloudDialog": _icloud,
    "icloud_ui:ICloudDialog.on_create_calendar": _icloud_create_calendar,
    "ics_ui:EventExportDialog": _event_export,
    "invitation_ui:InvitationDialog": _invitation,
    "outlook_sync_ui:OutlookSyncDialog": _outlook_sync,
    "outlook_ui:EventDraftDialog": _outlook_draft,
    "outlook_ui:OutlookDialog": _outlook,
    "reminder_ui:RemindersDialog": _reminders,
    "reminder_window:ReminderWindow": _reminder_window,
    "support_ui:SupportDialog": _support,
    "updater_ui:UpdateCheckDialog": _update_check,
    "calendar_ui:_CalendarContent._choose_dav_destination": _calendar_dav_destination,
    "calendar_ui:_CalendarContent._prompt_dav_password": _calendar_dav_password,
    "calendar_ui:_CalendarContent._start_new_dav": _calendar_dav_account,
    "dav_account_ui:DAVAccountDialog": _dav_accounts,
    "dav_account_ui:DAVAccountEditDialog": _dav_account_edit,
    "dav_calendar_ui:DAVCalendarDialog": _dav_browser(False),
    "dav_calendar_ui:DAVCalendarDialog (contacts)": _dav_browser(True),
    "dav_calendar_ui:_open_dav": _open_dav(2),
    "dav_calendar_ui:_open_dav (password)": _open_dav(1),
    "dav_contact_editor:DAVContactFieldDialog": _dav_contact_fields,
    "dav_contact_editor:NewDAVContactDialog": _dav_new_contact,
    "dav_event_editor:DAVEventEditorDialog": _dav_event,
    "unified_contacts_ui:NewContactDialog": _unified_new_contact,
    "unified_contacts_ui:UnifiedContactsDialog": _unified_contacts,
    "unified_contacts_ui:UnifiedContactsDialog.on_password": _unified_password,
}

# Classes that are never shown on their own, with the reason.
NOT_WINDOWS = {
    "context_help:ContextHelpDialog": "the F1 viewer itself: one read-only text and Close",
    "folder_sync_ui:_AsyncDialog": "an abstract base; its subclasses are listed",
}


# ------------------------------------------------------------- the AST half
WINDOW_BASES = ("wx.Dialog", "wx.Frame", "wx.Panel", "wx.lib.scrolledpanel.ScrolledPanel")


def _is_window(node: ast.ClassDef, classes: dict[str, ast.ClassDef], seen=()) -> bool:
    """A wx window class, directly or through another class in the same module."""
    for base in node.bases:
        text = ast.unparse(base)
        if text in WINDOW_BASES:
            return True
        if text in classes and text not in seen and _is_window(classes[text], classes,
                                                               (*seen, text)):
            return True
    return False


def _stock_dialog_functions(node: ast.AST, owner: str = "") -> set[str]:
    """``Class.method`` (or ``function``) names that construct a stock wx dialog."""
    found: set[str] = set()
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.ClassDef):
            found |= _stock_dialog_functions(child, child.name)
        elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                   and isinstance(call.func.value, ast.Name) and call.func.value.id == "wx"
                   and call.func.attr in STOCK_DIALOGS for call in ast.walk(child)):
                found.add(f"{owner + '.' if owner else ''}{child.name}")
        else:
            found |= _stock_dialog_functions(child, owner)
    return found


def _window_sites() -> set[str]:
    """Every window class, and every function that builds a stock dialog."""
    sites: set[str] = set()
    for path in sorted(PACKAGE.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        module = path.stem
        classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
        sites |= {f"{module}:{name}" for name, node in classes.items()
                  if _is_window(node, classes)}
        sites |= {f"{module}:{name}" for name in _stock_dialog_functions(tree)}
    return sites


def test_every_window_and_inline_dialog_has_a_coverage_entry():
    listed = {key.split(" (")[0] for key in WINDOWS} | set(NOT_WINDOWS)
    missing = sorted(_window_sites() - listed)
    assert not missing, (
        "These windows are not in tests/test_f1_help_coverage.py WINDOWS, so nothing "
        "checks that their controls have F1 help:\n  " + "\n  ".join(missing))


@pytest.mark.parametrize("key", sorted(WINDOWS))
def test_every_focusable_control_has_its_own_f1_topic(key, app, tmp_path, monkeypatch):
    h = Harness(app, tmp_path, monkeypatch)
    try:
        built = WINDOWS[key](h)
        for window in built:
            h.problems.extend(gaps(key, window))
        assert built or h.checked, f"{key}: the factory built nothing"
    finally:
        h.close()
    assert not h.problems, "\n".join(h.problems)


def test_the_walker_finds_controls_and_skips_static_ones(app):
    frame = wx.Frame(None)
    try:
        panel = wx.Panel(frame)
        wx.StaticText(panel, label="Label")
        text = wx.TextCtrl(panel)
        box = wx.StaticBox(panel, label="Group")
        inside = wx.CheckBox(box, label="Inside")
        pane = wx.CollapsiblePane(panel, label="More")
        hidden = wx.Button(pane.GetPane(), label="Hidden")
        context_help.set_context_help(frame, {text: "Type here."}, "Purpose.")
        assert focusable_controls(frame) == [text, inside, pane, hidden]
        assert len(gaps("probe", frame)) == 3
    finally:
        frame.Destroy()


def test_f1_reads_the_focused_control_before_the_window(app, monkeypatch):
    frame = wx.Frame(None)
    shown = []
    monkeypatch.setattr(context_help.ContextHelpDialog, "ShowModal",
                        lambda dialog: shown.append(dialog.help_text.GetValue()))
    try:
        text = wx.TextCtrl(frame)
        context_help.set_context_help(frame, {text: "Type a name."}, "Edit one meeting.")
        context_help.show_context_help(frame, text)
        expected = ("About this control\n\nType a name.\n\n"
                    "About this window\n\nEdit one meeting.")
        assert shown == [expected]
    finally:
        frame.Destroy()


def test_a_panel_with_its_own_topics_answers_for_its_controls(app):
    frame = wx.Frame(None)
    try:
        panel = wx.Panel(frame)
        text = wx.TextCtrl(panel)
        context_help.set_context_help(frame, {}, "The window.")
        context_help.set_context_help(panel, {text: "The panel's text box."}, "The panel.")
        assert context_help.context_help_for(frame, text) == "The panel's text box."
    finally:
        frame.Destroy()
