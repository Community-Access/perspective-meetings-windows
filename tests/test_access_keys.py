"""Within one window no two controls share an access key (Alt+letter).

Windows cycles focus between controls that claim the same mnemonic instead of
activating one, so one of them silently cannot be reached. OK, Cancel and Close
carry no access key: Enter and Escape already serve them.

This is a static check over the control labels each window class creates.
Menu items are separate namespaces and are not counted. Hidden developer-only
windows (Google, Outlook) are not covered yet.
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

# (module, window class) for every release-visible window checked here.
WINDOWS = [
    ("app.py", "PreferencesDialog"),
    ("calendar_ui.py", "_CalendarContent"),
    ("calendar_ui.py", "ICloudAgendaEditDialog"),
    ("calendar_ui.py", "RemoteEditDialog"),
    ("calendar_ui.py", "CalendarColumnsDialog"),
    ("reminder_ui.py", "RemindersDialog"),
    ("calendar_event_editor.py", "EventEditorDialog"),
    ("calendar_search_ui.py", "CalendarSearchDialog"),
    ("calendar_recurrence_ui.py", "RecurringEventsDialog"),
    ("icloud_ui.py", "ICloudDialog"),
    ("reminder_window.py", "ReminderWindow"),
    ("updater_ui.py", "UpdateCheckDialog"),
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
