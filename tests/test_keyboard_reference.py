"""KEYBOARD-REFERENCE.md teaches only chords that do what it says.

A chord the reference teaches must be bound, and bound to the command it names:
following the guide should never do nothing, or worse, something else.

* **Everywhere** rows are checked against the main window's real menu
  accelerators, read from a constructed MainFrame (every AddExtraAccel call is
  recorded, so second chords such as Ctrl+Shift+N count). The reverse holds too:
  every main-window command with a chord appears in the reference.
* **Calendar** navigation rows are checked against the calendar's accelerator
  table in calendar_ui.py.
* Rows that a key handler answers in one place ("Escape in Search", "F2") are
  listed in CONTEXTUAL with the source that implements them, so a new row
  fails until somebody says where it is handled.
"""

import ast
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "perspective_meetings"
REFERENCE = ROOT / "KEYBOARD-REFERENCE.md"

# Action text in the "Everywhere" table -> the main-window command it names.
EVERYWHERE = {
    "New meeting": "New Meeting",
    "New folder": "New Folder",
    "Focus Search": "Focus Search",
    "Edit selected meeting": "Edit Meeting",
    "Explicitly join selected meeting": "Join Meeting",
    "Go up one folder level": "Go Up One Level",
    "Focus Subfolders": "Focus Subfolders",
    "Focus Meetings": "Focus Meetings",
    "Request a meeting-folder sync check": "Sync Now",
    "Review sync conflicts": "Review Sync Conflicts",
    "Show Meetings view": "Meetings View",
    "Show Events view": {"Ctrl+Alt+2": "Events View", "Ctrl+Shift+C": "Open Calendar"},
    "Show iCloud Contacts view": "iCloud Contacts View",
    "Start a local calendar event from the selected meeting":
        "Create Local Calendar Event from Selected Meeting",
    "Start an iCloud event from the selected meeting":
        "Create iCloud Calendar Event from Selected Meeting",
    "Open command palette": "Command Palette",
    "Open Preferences": "Preferences",
    "Get Help from Support": "Get Help from Support",
    "Refresh the current view; also request meeting sync when active": "Refresh",
    "Read status": "Read Status",
    "Ask to open the project's releases page in a browser": "Open Project Releases Page",
    "Exit": "Exit",
}

# Calendar rows -> names in calendar_ui.py's accelerator table.
CALENDAR_TABLE = {
    "Ctrl+G": "go_to_date",
    "Alt+Left": "previous",
    "Alt+Right": "next",
    "Alt+Shift+Left": "previous_event",
    "Alt+Shift+Right": "next_event",
    "Ctrl+F": "find",
}

# (section, shortcut cell) -> (module, a pattern its handler must contain).
CONTEXTUAL = {
    ("Everywhere", "Escape in Search"): ("app.py", r"def on_search_key[\s\S]{0,200}WXK_ESCAPE"),
    ("Everywhere", "Enter in meetings"): ("app.py", r"def on_list_key[\s\S]{0,200}WXK_RETURN"),
    ("Everywhere", "F1"): ("context_help.py", r"WXK_F1 or event\.GetModifiers\(\) != wx\.MOD_NONE"),
    ("Calendar", "Enter on a calendar choice"): ("choice_commit.py", r"WXK_RETURN"),
    ("Calendar", "Escape on a calendar choice"): ("choice_commit.py", r"WXK_ESCAPE"),
    ("Calendar", "Enter in Events"):
        ("calendar_ui.py", r"EVT_LIST_ITEM_ACTIVATED, self.on_details, self.agenda"),
    ("Calendar", "F2 in Events"): ("calendar_ui.py", r"key == wx\.WXK_F2 and modifiers == wx\.MOD_NONE"),
    ("Calendar", "Delete in Events"): ("calendar_ui.py", r"key in \(wx\.WXK_DELETE, wx\.WXK_NUMPAD_DELETE\)"),
    ("Calendar", "Applications key or Shift+F10"): ("calendar_ui.py", r"EVT_CONTEXT_MENU"),
    ("Calendar", "Ctrl+C in Details"): ("calendar_ui.py", r'key == ord\("C"\) and modifiers == wx\.MOD_CONTROL'),
    ("Calendar", "Escape in Details"): ("calendar_ui.py", r"WXK_ESCAPE"),
    ("Calendar", "Enter or Ctrl+S in the event editor"):
        ("calendar_event_editor.py", r'\(wx\.ACCEL_CTRL, ord\("S"\), save_id\)'),
    ("Calendar", "Escape in the event editor"): ("calendar_event_editor.py", r"ID_CANCEL|SetEscapeId"),
    ("iCloud Contacts", "Enter in the contact list"): ("icloud_contacts_ui.py", r"WXK_RETURN"),
    ("iCloud Contacts", "F2"): ("icloud_contacts_ui.py", r"WXK_F2 and not event\.HasAnyModifiers\(\)"),
    ("iCloud Contacts", "Ctrl+C in Details"):
        ("icloud_contacts_ui.py", r'key == ord\("C"\) and event\.GetModifiers\(\) == wx\.MOD_CONTROL'),
    ("iCloud Contacts", "Applications key or Shift+F10"): ("icloud_contacts_ui.py", r"EVT_CONTEXT_MENU"),
    ("iCloud Contacts", "Alt+Down in an entry"):
        ("contacts_editor.py", r"key in \(wx\.WXK_DOWN, wx\.WXK_NUMPAD_DOWN\) and event\.AltDown\(\)"),
    ("iCloud Contacts", "Alt+Shift+Up or Alt+Shift+Down in an entry"):
        ("contacts_editor.py", r"key in \(wx\.WXK_UP, wx\.WXK_NUMPAD_UP\)"),
    ("iCloud Contacts", "Alt+Shift+Home in an entry"):
        ("contacts_editor.py", r"key in \(wx\.WXK_HOME, wx\.WXK_NUMPAD_HOME\)"),
    ("iCloud Contacts", "Ctrl+Shift+Delete in an entry"):
        ("contacts_editor.py", r"WXK_NUMPAD_DELETE\) and event\.ControlDown\(\) and event\.ShiftDown\(\)"),
    ("iCloud Contacts", "Ctrl+S while editing"):
        ("contacts_editor.py", r'key == ord\("S"\) and event\.GetModifiers\(\) == wx\.MOD_CONTROL'),
    ("iCloud Contacts", "Escape while editing"): ("contacts_editor.py", r"WXK_ESCAPE"),
}


def sections():
    """{section: [(shortcut cell, action cell)]} from the reference's tables."""
    found, current = {}, None
    for line in REFERENCE.read_text(encoding="utf-8").splitlines():
        heading = re.match(r"## (.+)", line)
        if heading:
            current = heading.group(1).strip()
            continue
        row = re.match(r"\|\s*(.+?)\s*\|\s*(.+?)\s*\|\s*$", line)
        if current and row and row.group(1) not in ("Shortcut", "---"):
            found.setdefault(current, []).append((row.group(1), row.group(2)))
    return found


def chords(cell):
    """``Ctrl+Shift+E or Ctrl+Shift+N`` -> both; the qualifier after " in " dropped."""
    cell = re.split(r" in | on | while ", cell)[0]
    return [part.strip() for part in cell.split(" or ")]


def normal(chord):
    order = ["Ctrl", "Alt", "Shift"]
    parts = chord.replace("Comma", ",").split("+")
    mods = sorted((p for p in parts[:-1]), key=order.index)
    return "+".join(mods + [parts[-1]])


@pytest.fixture(scope="module")
def bound():
    """{command title: {chords}} for the main window, from its real accelerators."""
    if sys.platform != "win32":
        pytest.skip("Windows wx frame")
    wx = pytest.importorskip("wx")
    app = wx.GetApp() or wx.App(False)
    from perspective_meetings.app import MainFrame
    from perspective_meetings.library import Library

    original = wx.MenuItem.AddExtraAccel
    seen = []

    def record(item, entry):
        seen.append((item.GetId(), entry.ToString()))
        return original(item, entry)

    wx.MenuItem.AddExtraAccel = record
    try:
        frame = MainFrame(Library(":memory:"))
    finally:
        wx.MenuItem.AddExtraAccel = original
    try:
        titles = {item.GetId(): command.title for item, command in frame.menu_items}
        result = {}
        for item_id, chord in seen:
            result.setdefault(titles[item_id], set()).add(normal(chord))
        for item, command in frame.menu_items:
            if command.shortcut:
                result.setdefault(command.title, set()).add(normal(command.shortcut))
        yield result
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()


def test_every_row_is_classified():
    unclassified = []
    for section, rows in sections().items():
        for shortcut, action in rows:
            if (section, shortcut) in CONTEXTUAL:
                continue
            if section == "Everywhere" and action in EVERYWHERE:
                continue
            if section == "Calendar" and all(c in CALENDAR_TABLE for c in chords(shortcut)):
                continue
            unclassified.append(f"{section}: {shortcut} | {action}")
    assert unclassified == []


def test_everywhere_chords_are_bound_to_the_command_they_name(bound):
    wrong = []
    for shortcut, action in sections()["Everywhere"]:
        if ("Everywhere", shortcut) in CONTEXTUAL:
            continue
        expected = EVERYWHERE[action]
        for chord in chords(shortcut):
            title = expected[chord] if isinstance(expected, dict) else expected
            if normal(chord) not in bound.get(title, set()):
                owner = [t for t, keys in bound.items() if normal(chord) in keys]
                wrong.append(f"{chord} ({action}) is bound to {owner or 'nothing'}, not {title}")
    assert wrong == []


def test_every_main_window_chord_is_in_the_reference(bound):
    documented = {normal(c) for shortcut, _ in sections()["Everywhere"] for c in chords(shortcut)}
    missing = sorted(f"{title}: {chord}" for title, keys in bound.items() for chord in keys
                     if chord not in documented)
    assert missing == []


def test_calendar_navigation_chords_match_its_accelerator_table():
    tree = ast.parse((PACKAGE / "calendar_ui.py").read_text(encoding="utf-8"))
    table = {}
    names = {"ACCEL_CTRL": "Ctrl", "ACCEL_ALT": "Alt", "ACCEL_SHIFT": "Shift"}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Tuple) and len(node.elts) == 4
                and isinstance(node.elts[0], ast.Constant)
                and isinstance(node.elts[0].value, str)):
            flags = [names[n.attr] for n in ast.walk(node.elts[1])
                     if isinstance(n, ast.Attribute) and n.attr in names]
            key = node.elts[2]
            if isinstance(key, ast.Call):
                letter = key.args[0].value
            elif isinstance(key, ast.Attribute) and key.attr.startswith("WXK_"):
                letter = key.attr[4:].title()
            else:
                continue
            table[node.elts[0].value] = normal("+".join(flags + [letter]))
    for shortcut, _action in sections()["Calendar"]:
        for chord in chords(shortcut):
            if chord in CALENDAR_TABLE:
                assert table.get(CALENDAR_TABLE[chord]) == normal(chord), chord


@pytest.mark.parametrize(("where", "evidence"), sorted(CONTEXTUAL.items()))
def test_contextual_rows_are_handled_where_they_say(where, evidence):
    module, pattern = evidence
    assert where[1] in [s for s, _ in sections().get(where[0], [])], f"stale entry {where}"
    assert re.search(pattern, (PACKAGE / module).read_text(encoding="utf-8")), where
