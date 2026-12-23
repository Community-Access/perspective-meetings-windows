"""Structural screen-reader check through UI Automation.

What NVDA, JAWS and Narrator read for a control comes from UIA (or its MSAA
proxy): Name, ControlType, IsKeyboardFocusable and IsOffscreen. These tests
build the real Contacts dialog (review and edit modes) and the Calendar, ask UIA
for every keyboard-focusable control, and walk the Tab order with wx Navigate.
They replace part of a manual listen; they can't judge wording, verbosity or
timing of what a reader actually says.
"""

import ctypes
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="UI Automation is Windows-only")
wx = pytest.importorskip("wx")
comtypes_client = pytest.importorskip("comtypes.client")

from test_icloud_contacts_ui import load_ada, make

# UIA control type ids (UIAutomationClient.h).
BUTTON, CHECKBOX, COMBOBOX, EDIT, LIST, RADIO, SPINNER, TAB = (
    50000, 50002, 50003, 50004, 50008, 50013, 50016, 50018)
DATAGRID, GROUP, CUSTOM, TEXT, WINDOW, PANE = 50028, 50026, 50025, 50020, 50032, 50033
# Types a reader can't treat as an interactive control.
NOT_INTERACTIVE = {GROUP, CUSTOM, TEXT, WINDOW, PANE}
EXPECTED_TYPES = [
    (wx.Button, {BUTTON}), (wx.CheckBox, {CHECKBOX}), (wx.RadioButton, {RADIO}),
    (wx.Choice, {COMBOBOX}), (wx.ComboBox, {COMBOBOX}), (wx.ListCtrl, {LIST, DATAGRID}),
    (wx.ListBox, {LIST}), (wx.SpinCtrl, {SPINNER, EDIT}), (wx.TextCtrl, {EDIT}),
]
MAX_TAB_STOPS = 200


def _interactive_desktop():
    try:
        desktop = ctypes.windll.user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
    except (OSError, AttributeError):
        return False
    if not desktop:
        return False
    ctypes.windll.user32.CloseDesktop(desktop)
    return True


@pytest.fixture(scope="module")
def uia():
    if not _interactive_desktop():
        pytest.skip("no interactive desktop session (service, locked or headless)")
    try:
        module = comtypes_client.GetModule("UIAutomationCore.dll")
        return comtypes_client.CreateObject(module.CUIAutomation, interface=module.IUIAutomation)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"UI Automation unavailable: {exc}")


@pytest.fixture
def app():
    return wx.GetApp() or wx.App(False)


def settle():
    for _ in range(3):
        wx.YieldIfNeeded()


def _shown_descendants(window):
    for child in window.GetChildren():
        if child.IsShownOnScreen():
            yield child
            yield from _shown_descendants(child)


def focusable_controls(top):
    """Enabled, shown, keyboard-focusable controls (containers excluded)."""
    return [child for child in _shown_descendants(top)
            if child.IsEnabled() and child.AcceptsFocusFromKeyboard()
            and not isinstance(child, (wx.Panel, wx.StaticBox, wx.ScrolledWindow))]


def describe(window):
    return f"{type(window).__name__} {window.GetLabel()!r}"


def check_controls(uia, top, *, unique_names=True):
    """Assert name/role/focusable/on-screen for every focusable control; return names."""
    names = {}
    problems = []
    for control in focusable_controls(top):
        element = uia.ElementFromHandle(control.GetHandle())
        name = (element.CurrentName or "").strip()
        control_type = element.CurrentControlType
        if not name:
            problems.append(f"{describe(control)}: empty UIA Name")
        expected = next((types for cls, types in EXPECTED_TYPES if isinstance(control, cls)), None)
        if (expected and control_type not in expected) or control_type in NOT_INTERACTIVE:
            problems.append(f"{describe(control)}: ControlType {control_type}")
        if not element.CurrentIsKeyboardFocusable:
            problems.append(f"{describe(control)}: not keyboard focusable in UIA")
        if element.CurrentIsOffscreen:
            problems.append(f"{describe(control)}: IsOffscreen")
        names.setdefault(name, []).append(control)
    if unique_names:
        problems += [f"{len(controls)} controls share the name {name!r}"
                     for name, controls in names.items() if name and len(controls) > 1]
    assert not problems, "\n".join(problems)
    return set(names)


def _visible_rect(window):
    """Screen rect of ``window`` clipped by every ancestor's client area."""
    rect = window.GetScreenRect()
    parent = window.GetParent()
    while parent is not None:
        client = parent.GetClientRect()
        client.SetPosition(parent.ClientToScreen(client.GetPosition()))
        rect = rect.Intersect(client)
        if parent.IsTopLevel():
            break
        parent = parent.GetParent()
    return rect


def walk_tab_order(uia, top, start):
    """Tab forward from ``start`` until the order wraps; assert each stop is visible."""
    start.SetFocus()
    settle()
    first = wx.Window.FindFocus()
    assert first is not None, "focus did not land in the window"
    stops, problems = [first], []
    current = first
    for _ in range(MAX_TAB_STOPS):
        current.Navigate(wx.NavigationKeyEvent.IsForward)
        settle()
        focus = wx.Window.FindFocus()
        assert focus is not None, f"focus lost after {describe(current)}"
        if focus in stops:
            break
        if focus.GetTopLevelParent() is not top:
            problems.append(f"Tab left the window at {describe(focus)}")
            break
        visible = _visible_rect(focus)
        size = focus.GetSize()
        if (not focus.IsShownOnScreen() or visible.GetHeight() < min(size.GetHeight(), 12)
                or visible.GetWidth() < min(size.GetWidth(), 12)):
            problems.append(f"Tab stop {describe(focus)} is not scrolled into view")
        element = uia.ElementFromHandle(focus.GetHandle())
        if element.CurrentIsOffscreen or not (element.CurrentName or "").strip():
            problems.append(f"Tab stop {describe(focus)}: offscreen or unnamed in UIA")
        stops.append(focus)
        current = focus
    else:
        problems.append("Tab order never wrapped")
    assert not problems, "\n".join(problems)
    return stops


def assert_every_control_is_a_tab_stop(top, stops):
    missing = [describe(c) for c in focusable_controls(top) if c not in stops]
    assert not missing, "not reachable with Tab: " + ", ".join(missing)


# ------------------------------------------------------------------- Contacts
@pytest.fixture
def contacts(app):
    dialog, _backend = make()
    dialog.Show()
    dialog.Raise()
    settle()
    load_ada(dialog)
    settle()
    yield dialog
    dialog.Destroy()
    app.ProcessPendingEvents()


def test_contacts_review_mode_structure_and_tab_order(uia, contacts):
    names = check_controls(uia, contacts)
    assert {"Search contacts by name or email:", "Contact list:", "Status:"} <= names
    assert any(name.startswith("Details for Ada Lovelace") for name in names)
    stops = walk_tab_order(uia, contacts, contacts.contact_list)
    assert_every_control_is_a_tab_stop(contacts, stops)


def test_contacts_edit_mode_structure_and_tab_order(uia, contacts):
    contacts.enter_edit()
    settle()
    assert contacts.editing
    names = check_controls(uia, contacts)
    # Repeated entries are told apart by position; captions name the fields.
    assert {"Work email 1 of 2, default:", "Home email 2 of 2:", "Label: Work, email 1, default",
            "Remove email 2", "Display name:"} <= names
    for box in (c for c in _shown_descendants(contacts.editor) if isinstance(c, wx.StaticBox)):
        element = uia.ElementFromHandle(box.GetHandle())
        assert element.CurrentName.strip() == box.GetLabel().replace("&", "").strip()
    stops = walk_tab_order(uia, contacts, contacts.editor.first_control())
    assert_every_control_is_a_tab_stop(contacts, stops)


# ------------------------------------------------------------------- Calendar
@pytest.fixture
def calendar_store(tmp_path):
    from perspective_meetings.calendar_store import CalendarStore

    store = CalendarStore(tmp_path / "meetings.sqlite3")
    yield store
    store.close()


def test_calendar_dialog_structure_and_tab_order(uia, app, calendar_store):
    from perspective_meetings.calendar_ui import CalendarDialog

    dialog = CalendarDialog(None, calendar_store)
    try:
        dialog.Show()
        dialog.Raise()
        settle()
        check_controls(uia, dialog)
        stops = walk_tab_order(uia, dialog, focusable_controls(dialog)[0])
        assert_every_control_is_a_tab_stop(dialog, stops)
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_calendar_panel_structure_and_tab_order(uia, app, calendar_store):
    from perspective_meetings.calendar_ui import CalendarPanel

    frame = wx.Frame(None, title="Calendar host", size=(1000, 800))
    try:
        panel = CalendarPanel(frame, calendar_store)
        frame.Show()
        frame.Raise()
        settle()
        check_controls(uia, frame)
        stops = walk_tab_order(uia, frame, focusable_controls(panel)[0])
        assert_every_control_is_a_tab_stop(frame, stops)
    finally:
        frame.Destroy()
        app.ProcessPendingEvents()

