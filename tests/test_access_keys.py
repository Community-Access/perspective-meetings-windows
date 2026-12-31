"""Within one window no two controls share an access key (Alt+letter).

Windows cycles focus between controls that claim the same mnemonic instead of
activating one, so one of them silently cannot be reached. OK, Cancel and Close
carry no access key: Enter and Escape already serve them.

This is a static check over the control labels each window class creates.
Menu items are separate namespaces and are not counted. Every dialog, panel and
frame class in the package is checked, including the hidden developer-only
Google and Outlook windows, except MainFrame, whose labels are its menu rows.
"""

import ast
import re
from collections import defaultdict
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "perspective_meetings"
_KEY = re.compile(r"(?<!&)&([A-Za-z0-9])")
_MENU_CALLS = {"Append", "AppendSubMenu", "Insert", "Prepend", "AppendCheckItem",
               "AppendRadioItem", "MenuItem"}

# (module, window class) for every window checked here: release-visible ones
# first, then the hidden developer-only Google and Outlook windows.
WINDOWS = [
    ("app.py", "MeetingDialog"),
    ("app.py", "FolderDialog"),
    ("app.py", "PreferencesDialog"),
    ("app.py", "Palette"),
    ("calendar_ui.py", "_CalendarContent"),
    ("calendar_ui.py", "ICloudAgendaEditDialog"),
    ("calendar_ui.py", "RemoteEditDialog"),
    ("calendar_ui.py", "EventDetailsDialog"),
    ("calendar_ui.py", "CalendarColumnsDialog"),
    ("calendar_ui.py", "CalendarPanel"),
    ("calendar_ui.py", "CalendarDialog"),
    ("reminder_ui.py", "RemindersDialog"),
    ("calendar_event_editor.py", "EventEditorDialog"),
    ("calendar_search_ui.py", "CalendarSearchDialog"),
    ("calendar_recurrence_ui.py", "RecurringEventsDialog"),
    ("cloud_ui.py", "SignInDialog"),
    ("cloud_ui.py", "CloudReviewDialog"),
    ("combined_backup_ui.py", "BackupOptionsDialog"),
    ("combined_backup_ui.py", "RestoreOptionsDialog"),
    ("combined_backup_ui.py", "BackupProgressDialog"),
    ("confirmations.py", "ConfirmationDialog"),
    ("contacts_editor.py", "ContactEditor"),
    ("context_help.py", "ContextHelpDialog"),
    ("folder_sync_ui.py", "FolderSyncDialog"),
    ("folder_sync_ui.py", "ConflictGroupsDialog"),
    ("icloud_account_ui.py", "ICloudAccountDialog"),
    ("icloud_contacts_ui.py", "OrderedVisibilityDialog"),
    ("icloud_contacts_ui.py", "ColumnsDialog"),
    ("icloud_contacts_ui.py", "ContactEntryDialog"),
    ("icloud_contacts_ui.py", "NewContactDialog"),
    ("icloud_contacts_ui.py", "ContactsDialog"),
    ("icloud_contacts_ui.py", "ContactsPanel"),
    ("icloud_contacts_ui.py", "ContactsSignInDialog"),
    ("icloud_contacts_ui.py", "ContactsBackupDialog"),
    ("icloud_setup.py", "ICloudSetupDialog"),
    ("icloud_ui.py", "ICloudDialog"),
    ("ics_ui.py", "EventExportDialog"),
    ("invitation_ui.py", "InvitationDialog"),
    ("reminder_window.py", "ReminderWindow"),
    ("support_ui.py", "SupportDialog"),
    ("updater_ui.py", "UpdateCheckDialog"),
    ("dav_account_ui.py", "DAVAccountEditDialog"),
    ("dav_account_ui.py", "DAVAccountDialog"),
    ("dav_calendar_ui.py", "DAVCalendarDialog"),
    ("dav_contact_editor.py", "NewDAVContactDialog"),
    ("dav_contact_editor.py", "DAVContactFieldDialog"),
    ("dav_event_editor.py", "DAVEventEditorDialog"),
    ("unified_contacts_ui.py", "NewContactDialog"),
    ("unified_contacts_ui.py", "UnifiedContactsDialog"),
    ("unified_contacts_icloud_ui.py", "SelectedICloudContactDialog"),
    # Hidden, developer-only (features.py): still reachable, so still checked.
    ("google_account_ui.py", "GoogleConsentDialog"),
    ("google_account_ui.py", "GoogleAccountDialog"),
    ("google_agenda_ui.py", "GoogleAgendaDialog"),
    ("google_beta_ui.py", "GoogleWriteConfirmation"),
    ("google_beta_ui.py", "GoogleBetaDialog"),
    ("google_contacts_ui.py", "ContactEntryDialog"),
    ("google_contacts_ui.py", "ContactEditorDialog"),
    ("google_contacts_ui.py", "ContactGroupsDialog"),
    ("google_contacts_ui.py", "DraftGroupsDialog"),
    ("google_contacts_ui.py", "ContactPrimaryDialog"),
    ("google_contacts_ui.py", "GoogleContactsDialog"),
    ("google_title_sync_ui.py", "GoogleTitleSyncDialog"),
    ("google_ui.py", "GoogleDialog"),
    ("outlook_sync_ui.py", "OutlookSyncDialog"),
    ("outlook_ui.py", "EventDraftDialog"),
    ("outlook_ui.py", "OutlookDialog"),
]

# Labels that one control shows at different times (relabelled, not two controls).
SAME_CONTROL = {
    "_CalendarContent": [{"&Details:", "&Details for "}],
}


def _label_strings(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, (ast.JoinedStr, ast.IfExp, ast.BinOp)):
        for child in ast.walk(node):
            if isinstance(child, ast.Constant) and isinstance(child.value, str):
                yield child.value


def _class(module, name):
    tree = ast.parse((PACKAGE / module).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return node
    return None


def _keys(cls):
    keys = defaultdict(set)
    for node in ast.walk(cls):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name in _MENU_CALLS:
            continue
        for argument in list(node.args) + [keyword.value for keyword in node.keywords]:
            for text in _label_strings(argument):
                for match in _KEY.finditer(text.replace("&&", "")):
                    keys[match.group(1).casefold()].add(text)
    return keys


def _windows():
    for module, name in WINDOWS:
        if _class(module, name) is not None:
            yield module, name


@pytest.mark.parametrize(("module", "name"), list(_windows()))
def test_no_two_controls_in_a_window_share_an_access_key(module, name):
    clashes = {}
    for key, labels in _keys(_class(module, name)).items():
        for group in SAME_CONTROL.get(name, ()):
            if labels & group:
                labels = (labels - group) | {min(group)}
        if len(labels) > 1:
            clashes[key] = sorted(labels)
    assert clashes == {}, f"{module}:{name} reuses access keys: {clashes}"


def test_the_checked_windows_exist():
    missing = [f"{module}:{name}" for module, name in WINDOWS if _class(module, name) is None]
    assert missing == []


def test_close_and_cancel_buttons_carry_no_access_key():
    offenders = []
    pattern = re.compile(r'wx\.ID_(?:CANCEL|CLOSE),\s*(?:label=)?"&(?:Close|Cancel)"')
    for path in sorted(PACKAGE.glob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line) and ".Append(" not in line:
                offenders.append(f"{path.name}:{number}")
    assert offenders == []


def test_every_window_class_is_checked():
    """A new dialog, panel or frame joins WINDOWS, or this fails."""
    bases = ("Dialog", "Frame", "Panel", "ScrolledPanel")
    found = set()
    for path in sorted(PACKAGE.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef) and any(
                (isinstance(base, ast.Attribute) and base.attr in bases)
                or getattr(base, "id", "").endswith(bases)
                for base in node.bases
            ):
                found.add((path.name, node.name))
    # MainFrame's labels are its menu rows; _AsyncDialog is an abstract base.
    found -= {("app.py", "MainFrame"), ("folder_sync_ui.py", "_AsyncDialog")}
    assert sorted(found - set(WINDOWS)) == []
