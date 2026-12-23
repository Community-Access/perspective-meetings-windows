import io
import json
import struct
import sys
import zlib
from concurrent.futures import Future
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
wx = pytest.importorskip("wx")

from perspective_meetings import context_help, icloud_contacts
from perspective_meetings import icloud_contacts_ui as ui


def png_image():
    def chunk(name, value):
        return (struct.pack(">I", len(value)) + name + value
                + struct.pack(">I", zlib.crc32(name + value) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\xff"))
            + chunk(b"IEND", b""))


class ContactsError(Exception):
    pass


class ContactsConflict(ContactsError):
    pass


@dataclass(frozen=True)
class Book:
    name: str
    url: str


@dataclass(frozen=True)
class Summary:
    name: str
    url: str
    emails: tuple


@dataclass(frozen=True)
class Field:
    index: int
    kind: str
    label: str
    value: str


@dataclass(frozen=True)
class Contact:
    name: str
    url: str
    etag: str
    fields: tuple
    read_only: tuple = ()
    _raw: bytes | None = None


@dataclass(frozen=True)
class ContactEntry:
    kind: str
    value: str | tuple
    label: str = ""


ADA = Contact("Ada Lovelace", "u/ada", '"1"', (
    Field(10, "Display name", "", "Ada Lovelace"),
    Field(20, "Email", "work", "ada@example.org"),
    Field(30, "Email", "home", "ada@home.example"),
    Field(40, "Phone", "mobile", "+1 555 0100"),
    Field(50, "Photo", "", "BASE64DATA"),
))


class FakeBackend:
    ContactsError = ContactsError
    ContactsConflict = ContactsConflict
    ContactEntry = ContactEntry

    def __init__(self, books=None):
        self.books = books if books is not None else [Book("Contacts", "b/1")]
        self.summaries = [Summary("Zed", "u/zed", ()),
                          Summary("Ada Lovelace", "u/ada", ("ada@example.org",))]
        self.contacts = {"u/ada": ADA}
        self.saves = []
        self.entry_saves = []
        self.loads = []
        self.save_error = None
        self.creates = []
        self.deletes = []
        self.discoveries = []

    def discover_books(self, client, fresh=False):
        self.discoveries.append(fresh)
        return list(self.books)

    def list_contacts(self, client, book):
        return list(self.summaries)

    def load_contact(self, client, url):
        self.loads.append(url)
        return self.contacts[url]

    def save_contact(self, client, contact, changes, **entry_changes):
        self.saves.append((contact, changes))
        if entry_changes:
            self.entry_saves.append(entry_changes)
        if self.save_error is not None:
            raise self.save_error

    def create_contact(self, client, book, given_name, family_name, email, phone):
        self.creates.append((book, given_name, family_name, email, phone))
        url = f"u/new-{len(self.creates)}"
        name = " ".join(part for part in (given_name, family_name) if part)
        self.summaries.append(Summary(name, url, (email,) if email else ()))
        return url

    def delete_contact(self, client, contact):
        self.deletes.append(contact)
        self.summaries = [summary for summary in self.summaries if summary.url != contact.url]

    @staticmethod
    def photo_status(raw):
        try:
            return icloud_contacts.photo_status(raw)
        except icloud_contacts.ContactsError as exc:
            raise ContactsError(str(exc)) from None

    MAX_PHOTO_BYTES = icloud_contacts.MAX_PHOTO_BYTES

    @staticmethod
    def validate_photo_image(data):
        try:
            return icloud_contacts.validate_photo_image(data)
        except icloud_contacts.ContactsError as exc:
            raise ContactsError(str(exc)) from None

    @staticmethod
    def prepare_photo_image(data, filename=""):
        try:
            return icloud_contacts.prepare_photo_image(data, filename)
        except icloud_contacts.ContactsError as exc:
            raise ContactsError(str(exc)) from None


class ImmediateExecutor:
    def submit(self, fn):
        future = Future()
        try:
            future.set_result(fn())
        except BaseException as exc:  # noqa: BLE001
            future.set_exception(exc)
        return future

    def shutdown(self, wait=True, cancel_futures=False):
        pass


class ManualExecutor(ImmediateExecutor):
    def __init__(self):
        self.pending = []

    def submit(self, fn):
        future = Future()
        self.pending.append((fn, future))
        return future

    def run_all(self):
        while self.pending:
            fn, future = self.pending.pop(0)
            if not future.set_running_or_notify_cancel():
                continue  # cancelled, like ThreadPoolExecutor
            try:
                future.set_result(fn())
            except BaseException as exc:  # noqa: BLE001
                future.set_exception(exc)


@pytest.fixture
def app():
    yield wx.GetApp() or wx.App(False)


@pytest.fixture(autouse=True)
def quiet_screen_reader(monkeypatch):
    """Never speak test statuses through a running NVDA/JAWS; use the status fallback."""
    from perspective_meetings import speech
    monkeypatch.setattr(speech, "_speak_direct", lambda _text: False)


def make(backend=None, *, picker=False, executor=None, answers=(), parent=None):
    backend = backend or FakeBackend()
    dialog = ui.ContactsDialog(parent, object(), picker=picker, backend=backend,
                               executor=executor or ImmediateExecutor(),
                               call_after=lambda fn, *args: fn(*args))
    asked = []
    replies = list(answers)

    def ask(message, title, style):
        asked.append((title, message))
        return replies.pop(0) if replies else wx.NO

    dialog._ask = ask
    dialog.asked = asked
    return dialog, backend


def load_ada(dialog):
    dialog.contact_list.Select(0)  # sorted: Ada before Zed
    dialog.on_load(None)
    assert dialog.contact is ADA


def _row_for(dialog, index):
    """The editor row (email, phone, address...) that holds field ``index``."""
    for rows in dialog.editor.rows.values():
        for row in rows:
            if row.index is not None and any(f.index == index for f in row.fields.values()):
                return row
    return None


def edit(dialog, index, value=None, label=None):
    """Type into the edit-mode card like a user would.

    ``index`` is the backend field index (ADA: 10 display name, 20 work email,
    30 home email, 40 mobile phone, 50 unsupported Photo).
    """
    if not dialog.editing:
        dialog.enter_edit()
    assert dialog.editing
    if label is not None:
        row = _row_for(dialog, index)
        assert row is not None, "only multi-value entries carry labels"
        dialog.editor.set_label(row, label)
    if value is not None:
        control = dialog.editor.control_for(index)
        assert control is not None, f"no editor control for field {index}"
        control.SetValue(value)


def detail_lines(dialog):
    return [dialog.details.GetItemText(row) for row in range(dialog.details.GetItemCount())]


def visible_windows(window):
    for child in window.GetChildren():
        if child.IsShownOnScreen():
            yield child
            yield from visible_windows(child)


def pump(cycles=1, sleep_ms=0):
    for _ in range(cycles):
        if sleep_ms:
            wx.MilliSleep(sleep_ms)
        wx.Yield()


def char_hook(window, key, modifiers=wx.MOD_NONE):
    """Deliver a key the way Windows does: to the focused control, bubbling upwards."""
    event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    event.SetEventObject(window)
    event.SetKeyCode(key)
    event.SetControlDown(bool(modifiers & wx.MOD_CONTROL))
    event.SetShiftDown(bool(modifiers & wx.MOD_SHIFT))
    event.SetAltDown(bool(modifiers & wx.MOD_ALT))
    event.ResumePropagation(wx.EVENT_PROPAGATE_MAX)
    return window.GetEventHandler().ProcessEvent(event)


def test_standalone_dialog_has_file_menu_for_alt_f(app):
    dialog, _ = make()
    try:
        file_menu = dialog.file_menu
        assert any(item.GetItemLabel() == "&Close" for item in file_menu.GetMenuItems())
    finally:
        dialog.Destroy()


def test_single_book_lists_contacts_and_explains_privacy(app):
    dialog, _ = make()
    try:
        assert dialog.book is not None
        assert dialog.contact_list.GetItemText(0).startswith("Ada Lovelace")
        notice = dialog.notice.GetLabel()
        assert "not yet been fully verified" in notice and "session" in notice
        assert not dialog.save_button.IsEnabled()
        assert not dialog.load_button.IsEnabled()  # nothing selected yet
        assert dialog.contact is None
        help_text = context_help.context_help_for(dialog, dialog.save_button)
        assert "confirm" in help_text
        assert "session" in context_help.context_help_for(dialog, None)
    finally:
        dialog.Destroy()


def test_multiple_books_wait_for_explicit_choice(app):
    dialog, _ = make(FakeBackend([Book("A", "b/a"), Book("B", "b/b")]))
    try:
        assert dialog.book is None and not dialog.summaries
        assert dialog.book_choice.IsEnabled()
        assert not dialog.search_contacts.IsEnabled()
        dialog.book_choice.SetSelection(1)
        dialog.on_book(None)
        assert dialog.book.name == "B"
        assert len(dialog.summaries) == 2
        assert dialog.search_contacts.IsEnabled()
    finally:
        dialog.Destroy()


def test_failed_discovery_does_not_report_empty_search_results(app):
    class FailedBackend(FakeBackend):
        def discover_books(self, client, fresh=False):
            raise ContactsError("iCloud did not accept the sign-in.")

    dialog, _ = make(FailedBackend())
    try:
        assert not dialog.search_contacts.IsEnabled()
        before = dialog.status.GetValue()
        dialog.search_contacts.SetValue("Bishop")
        assert dialog.status.GetValue() == before
        assert "did not accept" in before
    finally:
        dialog.Destroy()


def test_search_does_not_report_zero_while_contacts_are_loading(app):
    executor = ManualExecutor()
    dialog, _ = make(executor=executor)
    try:
        before = dialog.status.GetValue()
        dialog.search_contacts.SetValue("Ada")
        assert dialog.status.GetValue() == before
        executor.run_all()
        assert [summary.name for summary in dialog.summaries] == ["Ada Lovelace"]
        assert "Showing 1 of 2 contacts" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_fields_show_type_and_label_and_unsupported_is_read_only(app):
    dialog, _ = make()
    try:
        load_ada(dialog)
        assert not dialog.editing  # opening is read-only review
        lines = detail_lines(dialog)
        assert lines == ["Display name: Ada Lovelace", "Work email (default): ada@example.org",
                         "Home email: ada@home.example", "Mobile phone: +1 555 0100"]
        assert dialog.detail_targets == [10, 20, 30, 40]
        assert not any("BASE64DATA" in line for line in lines)
        edit(dialog, 20)
        editor = dialog.editor
        work = _row_for(dialog, 20)
        assert work.kind == "Email" and work.label == "work"
        assert work.controls["value"].IsEditable() and work.label_button.IsEnabled()
        assert "Work" in work.label_button.GetLabel()
        # Single fields such as the display name have no label to change.
        assert editor.single_controls[10].IsEditable() and _row_for(dialog, 10) is None
        # The unsupported Photo field has no editor control and is never collected.
        assert editor.control_for(50) is None
        assert not any(control.GetValue() == "BASE64DATA" for control in
                       list(editor.single_controls.values())
                       + [c for rows in editor.rows.values() for r in rows
                          for c in r.controls.values()])
        assert editor.collect() == ({}, [], set(), {})
    finally:
        dialog.Destroy()


def test_save_requires_confirmation_and_sends_only_changed_fields(app):
    dialog, backend = make(answers=[wx.NO, wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 20, value="ada@new.example", label="office")
        assert dialog.save_button.IsEnabled()
        dialog.on_save(None)
        assert backend.saves == []
        assert "Nothing was sent" in dialog.status.GetValue()
        assert dialog.editing and dialog.drafts  # declining keeps the edits
        dialog.on_save(None)
        _title, message = dialog.asked[-1]
        assert "ada@example.org (work)" in message and "ada@new.example (office)" in message
        assert backend.saves == [(ADA, {20: ("ada@new.example", "office")})]
        assert backend.loads == ["u/ada", "u/ada"]  # reloaded after saving
        assert dialog.drafts == {} and "Saved" in dialog.status.GetValue()
        assert not dialog.editing  # back to review mode
        assert "Work email (default): ada@example.org" in detail_lines(dialog)
    finally:
        dialog.Destroy()


def test_restoring_a_value_and_validation_prevent_bad_saves(app):
    # Behavior change: there is no per-field Revert button any more. Typing the
    # original value back un-stages the change; Esc discards everything.
    dialog, backend = make(answers=[wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 40, value="+1 555 0199")
        assert dialog.drafts == {40: ("+1 555 0199", "mobile")}
        assert dialog.save_button.IsEnabled()
        edit(dialog, 40, value="+1 555 0100")
        assert dialog.drafts == {} and not dialog.save_button.IsEnabled()
        edit(dialog, 10, value="   ")
        dialog.on_save(None)
        assert backend.saves == [] and dialog.asked == []
        assert "cannot be empty" in dialog.status.GetValue()
        edit(dialog, 10, value="Ada")
        edit(dialog, 20, value="not-an-email")
        dialog.on_save(None)
        assert backend.saves == [] and dialog.asked == []
        assert "valid email" in dialog.status.GetValue()
        # The problem is attached to the offending field's caption (its accessible name).
        work = _row_for(dialog, 20)
        assert "invalid" in work.captions["value"].GetLabel()
        assert work.problem
    finally:
        dialog.Destroy()


def _complex_contact():
    return Contact("Ada", "u/ada", '"1"', (
        Field(10, "Display name", "", "Ada"),
        Field(70, "Address PO box", "Home", ""),
        Field(71, "Address extended", "Home", ""),
        Field(72, "Address street", "Home", "First Street"),
        Field(73, "Address city", "Home", "London"),
        Field(74, "Address region", "Home", ""),
        Field(75, "Address postal code", "Home", ""),
        Field(76, "Address country", "Home", ""),
        Field(80, "Organization", "", "Company"),
        Field(81, "Organization unit", "", "Research"),
        Field(90, "Related name", "Friend", "Grace"),
        Field(100, "Birthday", "", "1815-12-10"),
    ), (SimpleNamespace(name="PHOTO", group="item1", raw="SECRET-BINARY-DATA"),))


def test_entry_validation_without_a_window():
    assert ui._entry_problem("Address", ("", "", "Main", "", "", "", ""), "Home") is None
    assert ui._entry_problem("Email", "not-an-email", "Work") == "Enter a valid email address."
    assert "YYYY-MM-DD" in ui._entry_problem("Birthday", "2023-02-29", "")
    assert "label" in ui._entry_problem("Phone", "123", "")


def test_panel_leave_checks_busy_and_discards_only_with_confirmation():
    events = []
    state = SimpleNamespace(
        future=Future(), closing=False, additions=[], removals=set(), order={},
        _wait_message=lambda: events.append("wait"),
        _changes=lambda: {20: ("new", "work")},
        _discard_ok=lambda: events.append("ask") or False,
        _clear_contact=lambda: events.append("clear"),
        _enable=lambda: events.append("enable"),
        _set_status=lambda _text: events.append("status"),
    )
    assert not ui.ContactsPanel.can_leave(state)
    assert events == ["wait"]
    state.future = None
    assert not ui.ContactsPanel.can_leave(state)
    assert events == ["wait", "ask"]
    state._discard_ok = lambda: events.append("ask") or True
    assert ui.ContactsPanel.can_leave(state)
    assert events == ["wait", "ask", "ask", "clear", "enable", "status"]


@pytest.mark.parametrize("changes,additions,removals,order", [
    ({1: ("new", "")}, [], set(), {}), ({}, [object()], set(), {}), ({}, [], {1}, {}),
    ({}, [], set(), {"Email": [30, 20]}),
])
def test_panel_leave_confirms_each_kind_of_pending_edit(changes, additions, removals, order):
    events = []
    state = SimpleNamespace(
        future=None, closing=False, additions=additions, removals=removals, order=order,
        _changes=lambda: changes, _discard_ok=lambda: events.append("ask") or False,
    )
    assert not ui.ContactsPanel.can_leave(state)
    assert events == ["ask"]


def test_panel_shutdown_is_nonblocking_and_client_stays_busy_until_worker_finishes():
    events = []
    future = Future()
    assert future.set_running_or_notify_cancel()
    executor = SimpleNamespace(shutdown=lambda **kw: events.append(kw))
    state = SimpleNamespace(future=future, closing=False, _owns_executor=True,
                            executor=executor)
    ui.ContactsPanel.shutdown(state)
    ui.ContactsPanel.shutdown(state)
    assert events == [{"wait": False, "cancel_futures": True}]
    assert not ui.ContactsPanel.can_leave(state)
    future.set_result(None)
    assert ui.ContactsPanel.can_leave(state)
    ui.ContactsPanel._start(state, "load", lambda: None, lambda _: None, "")
    assert len(events) == 1


def test_panel_destroy_shutdown_only_for_the_panel():
    events = []
    panel = SimpleNamespace(shutdown=lambda: events.append("shutdown"))
    event = SimpleNamespace(GetEventObject=lambda: object(), Skip=lambda: events.append("skip"))
    ui.ContactsPanel._on_destroy(panel, event)
    assert events == ["skip"]
    event.GetEventObject = lambda: panel
    ui.ContactsPanel._on_destroy(panel, event)
    assert events == ["skip", "shutdown", "skip"]


def test_closed_panel_ignores_late_delivery():
    panel = SimpleNamespace(closing=True, _deliver=lambda _: pytest.fail("late delivery"))
    ui._deliver_safely(panel, Future())


def test_panel_leave_without_edits_does_not_prompt():
    state = SimpleNamespace(future=None, closing=False, additions=[], removals=set(),
                            order={}, _changes=dict, _photo_dirty=lambda: False,
                            _discard_ok=lambda: pytest.fail("unexpected prompt"))
    assert ui.ContactsPanel.can_leave(state)


def test_address_validation_without_a_window():
    contact = _complex_contact()
    dialog = SimpleNamespace(contact=contact, editing=False, editor=None)
    changes = {72: ("First Street", "Work"), 73: ("London", "Home")}
    assert "same label" in ui.ContactsDialog._validate(dialog, changes)
    changes = {72: ("", "Home"), 73: ("", "Home")}
    assert "address cannot be empty" in ui.ContactsDialog._validate(dialog, changes).lower()


def test_address_labels_share_draft_and_conflicts_are_rejected(app):
    backend = FakeBackend()
    backend.contacts["u/ada"] = _complex_contact()
    dialog, _ = make(backend, answers=[wx.YES])
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        edit(dialog, 72, label="Custom label")
        address = _row_for(dialog, 73)
        assert address is _row_for(dialog, 72)  # one row for the whole address
        assert address.label == "Custom label"
        assert address.captions["city"].GetLabel().startswith("Custom label address")
        edit(dialog, 73, value="Oxford")
        assert all(dialog.drafts[index][1] == "Custom label" for index in range(70, 77))
        assert dialog.drafts[73] == ("Oxford", "Custom label")
        dialog.drafts[72] = ("First Street", "Conflicting")
        dialog.on_save(None)
        assert not backend.saves and not dialog.asked
        assert "same label" in dialog.status.GetValue()
        dialog.drafts[72] = ("First Street", "Custom label")
        dialog.on_save(None)
        assert backend.saves and not backend.entry_saves
    finally:
        dialog.Destroy()


def test_restoring_address_label_keeps_other_values(app):
    # Behavior change: no per-field Revert; choosing the original label again
    # un-stages the label change for every component and keeps typed values.
    backend = FakeBackend()
    backend.contacts["u/ada"] = _complex_contact()
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        edit(dialog, 73, value="Oxford")
        edit(dialog, 72, label="Work")
        assert all(dialog.drafts[index][1] == "Work" for index in range(70, 77))
        edit(dialog, 72, label="Home")
        assert dialog._changes() == {73: ("Oxford", "Home")}
        assert _row_for(dialog, 73).captions["city"].GetLabel().startswith("Home address")
    finally:
        dialog.Destroy()


def test_invalid_birthday_and_empty_address_are_rejected(app):
    backend = FakeBackend()
    backend.contacts["u/ada"] = _complex_contact()
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        edit(dialog, 100, value="2023-02-29")
        dialog.on_save(None)
        assert "YYYY-MM-DD" in dialog.status.GetValue()
        assert not backend.saves
        edit(dialog, 100, value="1815-12-10")
        assert dialog.drafts == {}
        edit(dialog, 72, value="")
        edit(dialog, 73, value="")
        dialog.on_save(None)
        assert "address cannot be empty" in dialog.status.GetValue().lower()
        assert not backend.saves
    finally:
        dialog.Destroy()


def test_remove_shared_entry_requires_confirmation_and_preserves_other_drafts(app):
    backend = FakeBackend()
    backend.contacts["u/ada"] = _complex_contact()
    # Behavior change: Remove no longer asks at once. Removal is staged in the
    # card (and undone with Esc); the save confirmation lists the whole entry.
    dialog, _ = make(backend, answers=[wx.NO, wx.YES])
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        edit(dialog, 80, value="New company")
        edit(dialog, 90, value="Hopper")
        edit(dialog, 73, value="Oxford")  # a draft inside the entry being removed
        address = _row_for(dialog, 73)
        dialog.editor.remove_row(address)
        assert dialog.removals == {70}
        assert not any(index // 10 == 7 for index in dialog.drafts)  # dropped with the entry
        assert dialog.drafts == {80: ("New company", ""), 90: ("Hopper", "Friend")}
        assert not backend.saves and not dialog.asked
        dialog.on_save(None)
        assert not backend.saves
        dialog.on_save(None)
        assert backend.saves[0][1] == {80: ("New company", ""), 90: ("Hopper", "Friend")}
        assert backend.entry_saves == [{"additions": (), "removals": (70,),
                                        "confirm_entry_changes": True}]
        message = dialog.asked[-1][1]
        assert "Remove entire entry" in message
        assert "First Street" in message and "London" in message
    finally:
        dialog.Destroy()


def test_add_entry_staged_and_unsaved_addition_blocks_close(app, monkeypatch):
    class FakeEntryDialog:
        def __init__(self, parent, backend):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def entry(self):
            return ContactEntry("Address", ("", "", "Street", "City", "", "", ""), "Custom")

    monkeypatch.setattr(ui, "ContactEntryDialog", FakeEntryDialog)
    dialog, backend = make(answers=[wx.NO, wx.YES])
    try:
        load_ada(dialog)
        dialog.on_add_entry(None)
        assert len(dialog.additions) == 1 and dialog.save_button.IsEnabled()
        dialog.on_close(None)
        assert not dialog.closing and dialog.additions
        dialog.on_save(None)
        assert backend.entry_saves[0]["additions"] == (ContactEntry(
            "Address", ("", "", "Street", "City", "", "", ""), "Custom"),)
        assert backend.entry_saves[0]["confirm_entry_changes"] is True
    finally:
        dialog.Destroy()


def test_editor_is_one_card_with_sections_and_no_tabs(app):
    # Behavior change (fix.md Part 5): the 11 field-group tabs are gone; every
    # field is in one card, grouped into sections in a fixed order.
    dialog, _ = make()
    try:
        load_ada(dialog)
        dialog.enter_edit()
        assert not any(isinstance(window, wx.Notebook) for window in visible_windows(dialog))
        titles = [box.GetLabel() for box in dialog.editor.boxes.values()]
        assert titles[:3] == ["Name", "Emails", "Phones"]
        emails = dialog.editor.rows["Email"]
        assert [row.index for row in emails] == [20, 30]
        for row in emails:
            assert row.controls["value"].IsShown() and row.label_button.IsShown()
            assert row.remove_button.IsShown()
        assert [row.index for row in dialog.editor.rows["Phone"]] == [40]
    finally:
        dialog.Destroy()


def test_unsupported_property_content_is_never_displayed(app):
    backend = FakeBackend()
    backend.contacts["u/ada"] = _complex_contact()
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        lines = detail_lines(dialog)
        # Behavior change: technical or unreadable properties are not listed at all
        # (they were "(not shown; not editable here)" rows that were only noise).
        assert not any("PHOTO" in line or "not shown" in line for line in lines)
        assert not any("SECRET-BINARY-DATA" in line for line in lines)
        dialog.enter_edit()
        def descendants(window):
            for child in window.GetChildren():
                yield child
                yield from descendants(child)

        texts = [window.GetValue() if isinstance(window, wx.TextCtrl) else window.GetLabel()
                 for window in descendants(dialog.editor)]
        assert texts and not any("SECRET-BINARY-DATA" in text for text in texts)
        assert not any("PHOTO" in text for text in texts)  # nothing to edit
    finally:
        dialog.Destroy()


def test_conflict_keeps_draft_and_blocks_save_until_reload(app):
    backend = FakeBackend()
    backend.save_error = ContactsConflict("This contact changed on iCloud.")
    dialog, _ = make(backend, answers=[wx.YES, wx.NO])
    try:
        load_ada(dialog)
        edit(dialog, 10, value="Ada King")
        dialog.on_save(None)
        assert len(backend.saves) == 1
        assert dialog.needs_reload and dialog.drafts == {10: ("Ada King", "")}
        assert dialog.editor.single_controls[10].GetValue() == "Ada King"  # kept for reference
        assert not dialog.save_button.IsEnabled()
        assert "nothing was saved" in dialog.status.GetValue()
        dialog.on_save(None)
        assert len(backend.saves) == 1  # never retried silently
        assert "Reload" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_conflict_reload_discards_draft(app):
    backend = FakeBackend()
    backend.save_error = ContactsConflict("Changed.")
    dialog, _ = make(backend, answers=[wx.YES, wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 10, value="Ada King")
        dialog.on_save(None)
        assert backend.loads == ["u/ada", "u/ada"]
        assert dialog.drafts == {} and not dialog.needs_reload
        assert not dialog.editing
        assert "Display name: Ada Lovelace" in detail_lines(dialog)
    finally:
        dialog.Destroy()


@pytest.mark.parametrize("error", [
    OSError("connection reset"),
    ContactsError("Could not save the contact (HTTP 502). Check Apple Contacts before retrying."),
    ContactsError("iCloud redirected too many times."),
])
def test_every_save_failure_keeps_draft_and_requires_reload(app, error):
    backend = FakeBackend()
    backend.save_error = error
    dialog, _ = make(backend, answers=[wx.YES, wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 10, value="Ada King")
        dialog.on_save(None)
        status = dialog.status.GetValue()
        assert dialog.needs_reload and not dialog.save_button.IsEnabled()
        assert "Apple Contacts" in status and "reload" in status
        assert "connection reset" not in status
        assert dialog.drafts == {10: ("Ada King", "")}
        assert dialog.editor.single_controls[10].GetValue() == "Ada King"
        dialog.on_save(None)
        assert len(backend.saves) == 1  # no blind retry
        dialog.on_reload(None)  # confirms discarding the draft
        assert backend.loads == ["u/ada", "u/ada"]
        assert not dialog.needs_reload and dialog.drafts == {}
    finally:
        dialog.Destroy()


def test_switching_contact_with_unsaved_edits_asks_first(app):
    dialog, backend = make(answers=[wx.NO])
    try:
        load_ada(dialog)
        edit(dialog, 10, value="Ada King")
        dialog.contact_list.Select(1)  # Zed
        dialog.on_load(None)
        assert dialog.asked[0][0] == "Unsaved Changes"
        assert backend.loads == ["u/ada"] and dialog.drafts
        assert dialog.contact is ADA and dialog.editing
        # Enter on the contact that is already open never reloads or prompts.
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert backend.loads == ["u/ada"] and len(dialog.asked) == 1 and dialog.drafts
    finally:
        dialog.Destroy()


def test_busy_reads_keep_browsing_and_busy_save_locks_editing_and_close(app):
    # Behavior change (fix.md 1.3): reads (books/list/load) no longer disable the
    # list, search, book choice or Find address books. Writes are still blocked.
    executor = ManualExecutor()
    dialog, backend = make(executor=executor, answers=[wx.YES])
    try:
        assert dialog.busy_kind == "books"
        assert dialog.find_books_button.IsEnabled() and dialog.contact_list.IsEnabled()
        assert "Please wait" in dialog.status.GetValue()
        executor.run_all()
        assert dialog.future is None and dialog.contact_list.IsEnabled()
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert dialog.busy_kind == "load"
        assert dialog.contact_list.IsEnabled() and dialog.search_contacts.IsEnabled()
        assert dialog.book_choice.IsEnabled()
        executor.run_all()
        edit(dialog, 10, value="Ada King")
        dialog.on_save(None)
        assert dialog.busy_kind == "save"
        # Save stays enabled (focus is never dropped); pressing it says to wait.
        assert dialog.save_button.IsEnabled() and not dialog.reload_button.IsEnabled()
        dialog.on_save(None)
        assert "Wait until it finishes" in dialog.status.GetValue()
        assert len(backend.saves) == 0
        assert not dialog.new_contact_button.IsEnabled()
        assert not dialog.find_books_button.IsEnabled()
        assert not dialog.editor.single_controls[10].IsEditable()
        assert not any(row.remove_button.IsEnabled() for row in dialog.editor.rows["Email"])
        dialog.contact_list.Select(1)
        dialog.on_load(None)  # no load may start while a save's outcome is unknown
        assert backend.loads == ["u/ada"]
        dialog.on_close(None)
        assert not dialog.closing and "Wait" in dialog.status.GetValue()
        event = _close_event()
        dialog.on_close(event)
        assert event.GetVeto() and not dialog.closing
        executor.run_all()
        assert dialog.busy_kind is None and backend.saves
    finally:
        dialog.Destroy()


def test_selecting_another_contact_identifies_the_loaded_editor(app):
    dialog, _ = make()
    try:
        load_ada(dialog)
        dialog.contact_list.Select(1)
        dialog.on_contact_selected(None)
        assert "Selected" not in dialog.status.GetValue()
        assert dialog.contact is ADA
    finally:
        dialog.Destroy()


def test_extended_fields_are_accessible_and_reviewed_before_saving(app):
    backend = FakeBackend()
    extra = Contact("Ada Lovelace", "u/ada", '"1"', (
        SimpleNamespace(index=10, kind="Family name", label="", value="Lovelace", ordinal=1),
        SimpleNamespace(index=15, kind="Family name", label="", value="Byron", ordinal=2),
        Field(20, "Date", "Anniversary", "2000-02-29"),
        Field(30, "Instant message", "Work", "xmpp:ada@example.org"),
        Field(40, "Phonetic middle name", "", "Lee"),
        Field(50, "Maiden name", "", "Byron"),
    ))
    backend.contacts["u/ada"] = extra
    dialog, _ = make(backend, answers=[wx.YES])
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        lines = detail_lines(dialog)
        assert "Family name: Lovelace" in lines and "Family name (2): Byron" in lines
        edit(dialog, 15, value="King")
        # Repeated parts have distinct names for screen readers.
        assert dialog.editor.single_captions[15].GetLabel() == "Family name (2):"
        assert dialog.editor.single_captions[10].GetLabel() == "Family name:"
        edit(dialog, 20, value="2004-02-29", label="Personal")
        date = _row_for(dialog, 20)
        assert date.label_button.IsEnabled() and "Personal" in date.label_button.GetLabel()
        assert _row_for(dialog, 30).kind == "Instant message"
        dialog.on_save(None)
        assert backend.saves[0][1] == {
            15: ("King", ""), 20: ("2004-02-29", "Personal")}
        assert "Family name (2)" in dialog.asked[0][1]
        assert "Date:" in dialog.asked[0][1]
    finally:
        dialog.Destroy()


def test_extended_entry_validation_uses_labeled_native_fields():
    assert ui._entry_problem("Date", "2000-02-29", "Anniversary") is None
    assert "YYYY-MM-DD" in ui._entry_problem("Date", "2001-02-29", "Anniversary")
    assert ui._entry_problem("Instant message", "xmpp:a@example.org", "Work") is None
    assert ui._entry_problem("Phonetic middle name", "Lee", "") is None
    assert ui._entry_problem("Maiden name", "Byron", "") is None
    assert ui._entry_problem("Organization unit", "Research", "") is None
    assert ui._entry_problem("Date", "2000-02-29", "")


def test_new_contact_validation_is_safe_without_opening_a_window():
    assert ui._new_contact_problem("Ada", "Lovelace", "ada@example.org", "+1 555 0100") is None
    assert ui._new_contact_problem("", " ", "", "") is not None
    assert ui._new_contact_problem("Ada\nFN:Forged", "Lovelace", "", "") is not None
    assert ui._new_contact_problem("Ada", "Lovelace", "not-an-address", "") is not None


def test_new_contact_requires_confirmation_and_preserves_loaded_contact(app, monkeypatch):
    class FakeNewContactDialog:
        def __init__(self, parent):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def values(self):
            return "Grace", "Hopper", "grace@example.org", ""

    monkeypatch.setattr(ui, "NewContactDialog", FakeNewContactDialog)
    dialog, backend = make(answers=[wx.NO])
    try:
        load_ada(dialog)
        dialog.on_new_contact(None)
        assert not backend.creates
        assert dialog.contact is ADA
    finally:
        dialog.Destroy()


def test_new_contact_confirmation_creates_in_selected_book_and_refreshes(app, monkeypatch):
    class FakeNewContactDialog:
        def __init__(self, parent):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def values(self):
            return "Grace", "Hopper", "grace@example.org", ""

    monkeypatch.setattr(ui, "NewContactDialog", FakeNewContactDialog)
    dialog, backend = make(answers=[wx.YES])
    try:
        load_ada(dialog)
        dialog.on_new_contact(None)
        assert backend.creates == [(backend.books[0], "Grace", "Hopper",
                                    "grace@example.org", "")]
        assert dialog.contact is ADA
        assert any(summary.name == "Grace Hopper" for summary in dialog.all_summaries)
        assert "Grace Hopper" in dialog.asked[-1][1]
        assert dialog.new_contact_button.IsEnabled()
    finally:
        dialog.Destroy()


def test_delete_contact_confirms_and_deletes_entire_loaded_contact(app):
    dialog, backend = make(answers=[wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 20, value="updated@example.org")
        dialog.on_delete_contact(None)
        assert backend.deletes == [ADA]
        assert dialog.contact is None
        assert all(summary.url != ADA.url for summary in dialog.all_summaries)
        prompt = dialog.asked[-1][1]
        assert "Permanently delete" in prompt
        assert "photos" in prompt
        assert "Unsaved edits" in prompt
    finally:
        dialog.Destroy()


def test_delete_contact_cancel_and_uncertain_error_never_retry_automatically(app):
    dialog, backend = make(answers=[wx.NO])
    try:
        load_ada(dialog)
        dialog.on_delete_contact(None)
        assert not backend.deletes
        assert dialog.contact is ADA
    finally:
        dialog.Destroy()

    backend = FakeBackend()
    backend.delete_contact = lambda *_: (_ for _ in ()).throw(ContactsError("HTTP 500"))
    dialog, _ = make(backend, answers=[wx.YES])
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert dialog.contact is backend.contacts["u/ada"]
        dialog.on_delete_contact(None)
        assert dialog.contact is ADA
        assert dialog.needs_reload
        assert not dialog.delete_contact_button.IsEnabled()
        assert "may or may not have been deleted" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_export_loaded_contact_as_vcard(app, monkeypatch, tmp_path):
    class FakeFileDialog:
        def __init__(self, *args, **kwargs):
            assert "vCard" in kwargs["wildcard"]
            assert kwargs["defaultFile"] == "Ada Lovelace.vcf"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(tmp_path / "Ada Lovelace.vcf")

    raw = (b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ada Lovelace\r\n"
           b"EMAIL;TYPE=WORK:ada@example.org\r\nEND:VCARD\r\n")
    backend = FakeBackend()
    backend.contacts["u/ada"] = Contact(
        "Ada Lovelace", "u/ada", '"1"', ADA.fields, (), raw)
    monkeypatch.setattr(ui.wx, "FileDialog", FakeFileDialog)
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert dialog.export_contact_button.IsEnabled()
        dialog.on_export_contact(None)
        destination = tmp_path / "Ada Lovelace.vcf"
        assert destination.read_bytes() == raw
        assert "Exported" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_photo_selection_decodes_bounds_and_stages_until_review(app, monkeypatch):
    class FakeFileDialog:
        def __init__(self, *args, **kwargs):
            assert "Common image files" in kwargs["wildcard"]
            assert "*.heic" in kwargs["wildcard"]
            assert kwargs["style"] == wx.FD_OPEN | wx.FD_FILE_MUST_EXIST

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return r"C:\photos\headshot.png"

    class FakeImage:
        def IsOk(self):
            return True

        def GetWidth(self):
            return 1

        def GetHeight(self):
            return 1

    image = png_image()
    monkeypatch.setattr(ui.wx, "FileDialog", FakeFileDialog)
    monkeypatch.setattr(ui.wx, "Image", lambda *_args: FakeImage())
    monkeypatch.setattr(ui.Path, "open",
                        lambda _path, *_args, **_kwargs: io.BytesIO(image))
    backend = FakeBackend()
    no_photo = (b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ada Lovelace\r\n"
                b"N:Lovelace;Ada;;;\r\nEND:VCARD\r\n")
    backend.contacts["u/ada"] = Contact(
        ADA.name, ADA.url, ADA.etag, ADA.fields, ADA.read_only, no_photo)
    dialog, _ = make(backend, answers=[wx.YES])
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert dialog.contact is backend.contacts["u/ada"]
        assert dialog.choose_photo_button.IsEnabled()
        dialog.on_choose_photo(None)
        assert dialog.photo_update == (image, "PNG", "headshot.png", 1, 1)
        assert not backend.entry_saves
        dialog.on_save(None)
        options = backend.entry_saves[-1]
        assert options["photo"] == image
        assert options["confirm_photo_change"] is True
        assert "Replace photo with headshot.png (PNG, 1 by 1 pixels" in dialog.asked[0][1]
        assert "iCloud" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_photo_removal_is_staged_confirmed_and_can_be_reverted(app):
    backend = FakeBackend()
    photo_card = (b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ada Lovelace\r\n"
                  b"N:Lovelace;Ada;;;\r\nPHOTO:https://example.test/a.jpg\r\nEND:VCARD\r\n")
    backend.contacts["u/ada"] = Contact(
        ADA.name, ADA.url, ADA.etag, ADA.fields, ADA.read_only, photo_card)
    dialog, _ = make(backend, answers=[wx.YES])
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert dialog.contact is backend.contacts["u/ada"]
        assert dialog.remove_photo_button.IsEnabled()
        dialog.on_remove_photo(None)
        assert dialog.photo_removal
        assert dialog.save_button.IsEnabled()
        dialog.on_revert_photo(None)
        assert not dialog.photo_removal
        assert not dialog.save_button.IsEnabled()
        dialog.on_remove_photo(None)
        dialog.on_save(None)
        assert backend.entry_saves[-1] == {
            "remove_photo": True, "confirm_photo_change": True}
        assert "Remove the existing contact photo" in dialog.asked[-1][1]
    finally:
        dialog.Destroy()


def test_invalid_or_unsupported_photo_is_never_staged(app, monkeypatch):
    class FakeFileDialog:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return r"C:\photos\bad.png"

    monkeypatch.setattr(ui.wx, "FileDialog", FakeFileDialog)
    monkeypatch.setattr(ui.Path, "open",
                        lambda _path, *_args, **_kwargs: io.BytesIO(b"not an image"))
    backend = FakeBackend()
    unsupported = (b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Ada Lovelace\r\n"
                   b"N:Lovelace;Ada;;;\r\nPHOTO;ENCODING=BASE64;TYPE=JPEG:YWJj\r\n"
                   b"END:VCARD\r\n")
    backend.contacts["u/ada"] = Contact(
        ADA.name, ADA.url, ADA.etag, ADA.fields, ADA.read_only, unsupported)
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert dialog.contact is backend.contacts["u/ada"]
        # Behavior change: the action stays available and explains why it cannot run.
        assert dialog.choose_photo_button.IsEnabled()
        assert "unsupported vCard encoding" in dialog.photo_notice.GetLabel()
        assert "Photo: yes (change it in Apple Contacts)" in detail_lines(dialog)
        dialog.on_choose_photo(None)
        assert "unsupported vCard encoding" in dialog.status.GetValue()
        assert dialog.photo_update is None
        assert not backend.saves
    finally:
        dialog.Destroy()


def test_add_organization_unit_to_existing_organization(app, monkeypatch):
    class FakeEntryDialog:
        def __init__(self, parent, backend):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def entry(self):
            return ContactEntry("Organization unit", "Accessibility")

    monkeypatch.setattr(ui, "ContactEntryDialog", FakeEntryDialog)
    backend = FakeBackend()
    backend.contacts["u/ada"] = _complex_contact()
    dialog, _ = make(backend, answers=[wx.YES])
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        dialog.on_add_entry(None)
        assert dialog.additions == [ContactEntry("Organization unit", "Accessibility")]
        dialog.on_save(None)
        assert backend.entry_saves[0]["additions"] == (dialog.backend.ContactEntry(
            "Organization unit", "Accessibility"),)
    finally:
        dialog.Destroy()


def test_staged_structured_entry_can_be_edited_and_confirmed(app, monkeypatch):
    original = ContactEntry("Address", ("", "", "Old", "City", "", "", ""), "Home")
    updated = ContactEntry("Address", ("", "", "New", "City", "", "", ""), "Work")
    dialog, backend = make(answers=[wx.YES])
    try:
        load_ada(dialog)
        with ui.ContactEntryDialog(dialog, backend, entry=original) as entry_dialog:
            assert entry_dialog.entry() == original
            assert not entry_dialog.kind.IsEnabled()
        # Behavior change: a staged entry is edited in place in the card, not
        # through an "Edit staged entry" dialog.
        dialog.additions.append(original)
        dialog.enter_edit()
        [row] = dialog.editor.rows["Address"]
        assert row.index is None and row.controls["street"].GetValue() == "Old"
        row.controls["street"].SetValue("New")
        dialog.editor.set_label(row, "Work")
        assert dialog.additions == [updated]
        assert not backend.saves
        dialog.on_save(None)
        assert "Add Address: New, City (Work)" in dialog.asked[-1][1]
        assert backend.entry_saves[0]["additions"] == (updated,)
    finally:
        dialog.Destroy()


def test_material_status_notifies_without_announcing_each_search_keystroke(app, monkeypatch):
    announced = []
    monkeypatch.setattr(ui, "_announce_status", lambda control: announced.append(control.GetValue()))
    dialog, _ = make()
    try:
        announced.clear()
        dialog.search_contacts.SetValue("Ada")
        assert not announced
        dialog._on_error("load", "Could not read contact.", uncertain=False)
        assert announced and "Could not read contact" in announced[-1]
        assert "Could not load" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_status_notification_uses_accessibility_value_change(monkeypatch):
    events = []
    monkeypatch.setattr(ui.wx, "Accessible", SimpleNamespace(NotifyEvent=lambda *args: events.append(args)))
    status = object()
    ui._announce_status(status)
    assert events == [(wx.ACC_EVENT_OBJECT_VALUECHANGE, status, wx.OBJID_CLIENT, wx.ACC_SELF)]


def _close_event(can_veto=True):
    event = wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW)
    event.SetCanVeto(can_veto)
    return event


@pytest.mark.parametrize("picker", [False, True])
def test_close_escape_and_ok_are_refused_during_every_operation(app, picker):
    executor = ManualExecutor()
    dialog, _ = make(picker=picker, executor=executor)
    try:
        assert dialog.busy_kind == "books"
        dialog.on_close(None)  # Close button, and Escape via the ID_CANCEL escape id
        assert not dialog.closing and "Wait" in dialog.status.GetValue()
        event = _close_event()
        dialog.on_close(event)
        assert event.GetVeto() and not dialog.closing
        executor.run_all()
        for start in ("list", "load"):
            if start == "list":
                dialog.on_refresh(None)
            else:
                dialog.contact_list.Select(0)
                dialog.on_load(None)
            assert dialog.busy_kind == start
            dialog.on_close(None)
            assert not dialog.closing
            if picker:
                dialog.picked = [("Ada", "ada@example.org")]
                dialog._enable()
                assert not dialog.ok_button.IsEnabled()
                dialog.on_ok(None)
                assert dialog.result == [] and not dialog.closing
            executor.run_all()
        assert dialog.future is None
        if picker:
            assert dialog.ok_button.IsEnabled()
        dialog.on_close(None)
        assert dialog.closing and dialog.GetReturnCode() == wx.ID_CANCEL
    finally:
        dialog.Destroy()


def test_forced_close_ignores_late_result(app):
    executor = ManualExecutor()
    dialog, _ = make(executor=executor)
    dialog.on_close(_close_event(can_veto=False))  # e.g. Windows shutdown
    assert dialog.closing
    executor.run_all()  # late delivery must not touch the dialog
    assert dialog.books == []
    dialog.Destroy()
    ui._deliver_safely(dialog, Future())  # destroyed dialog: silently ignored


def test_read_errors_are_reported(app):
    backend = FakeBackend()

    def fail(client, url):
        raise ContactsError("This contact contains unsupported fields; use Apple Contacts.")

    backend.load_contact = fail
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert dialog.contact is None
        assert "unsupported fields" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_picker_filters_names_and_emails_without_losing_correct_contact(app):
    dialog, backend = make(picker=True)
    try:
        dialog.search_contacts.SetValue("EXAMPLE.ORG")
        dialog.on_search_contacts(None)
        dialog.on_search_contacts(None)
        dialog.on_search_contacts(None)
        dialog.on_search_contacts(None)
        assert dialog.contact_list.GetItemCount() == 1
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert backend.loads == ["u/ada"]
        dialog.search_contacts.SetValue("no matches")
        dialog.on_search_contacts(None)
        dialog.on_search_contacts(None)
        # One placeholder row, never a selectable contact.
        assert dialog.summaries == [] and dialog.contact_list.GetItemCount() == 1
        assert dialog.contact_list.GetItemText(0) == "No contacts match the search."
        assert dialog._selected_summary() is None
        dialog.search_contacts.Clear()
        assert dialog.contact_list.GetItemCount() == 2
    finally:
        dialog.Destroy()


def test_picker_requires_loading_and_returns_individual_addresses(app):
    dialog, _ = make(picker=True)
    try:
        assert dialog.editor is None and dialog.details is None
        assert dialog.save_button is None and dialog.edit_button is None
        assert not any(isinstance(window, (ui.ContactEditor, wx.TextCtrl))
                       and window is not dialog.search_contacts and window is not dialog.status
                       for window in dialog.panel.GetChildren())
        assert not dialog.email_list.IsEnabled() and dialog.email_list.GetCount() == 0
        assert not dialog.ok_button.IsEnabled()
        assert "no invitations" in dialog.notice.GetLabel()
        load_ada(dialog)
        dialog.enter_edit()
        dialog.on_load(None, edit=True)
        assert not dialog.editing and dialog.editor is None
        assert dialog.email_list.GetStrings() == [
            "ada@example.org (work)", "ada@home.example (home)"]
        dialog.email_list.Check(1)
        dialog._enable()
        dialog.on_add_checked(None)
        dialog.email_list.Check(1)
        dialog.on_add_checked(None)  # duplicate ignored
        assert dialog.picked == [("Ada Lovelace", "ada@home.example")]
        assert dialog.ok_button.IsEnabled()
        dialog.on_ok(None)
        assert dialog.result == [("Ada Lovelace", "ada@home.example")]
        assert dialog.GetReturnCode() == wx.ID_OK
    finally:
        dialog.Destroy()


def test_picker_remove_and_cancel_return_nothing(app):
    dialog, _ = make(picker=True)
    try:
        load_ada(dialog)
        dialog.email_list.SetCheckedItems([0, 1])
        dialog.on_add_checked(None)
        dialog.picked_list.SetSelection(0)
        dialog.on_remove_picked(None)
        assert dialog.picked == [("Ada Lovelace", "ada@home.example")]
        dialog.on_close(None)
        assert dialog.result == [] and dialog.GetReturnCode() == wx.ID_CANCEL
    finally:
        dialog.Destroy()


def test_open_contacts_returns_choices_only_in_confirmed_picker(app, monkeypatch):
    def fake_modal(self):
        self.result = [("Ada", "ada@example.org")]
        return wx.ID_OK

    monkeypatch.setattr(ui.ContactsDialog, "ShowModal", fake_modal)
    backend = FakeBackend()
    assert ui.open_contacts(None, object(), picker=True, backend=backend) == [
        ("Ada", "ada@example.org")]
    assert ui.open_contacts(None, object(), backend=backend) == []
    monkeypatch.setattr(ui.ContactsDialog, "ShowModal", lambda self: wx.ID_CANCEL)
    assert ui.open_contacts(None, object(), picker=True, backend=backend) == []


def test_standalone_contacts_opens_and_closes_its_own_client(app, monkeypatch):
    from perspective_meetings import icloud_calendar

    calls = []

    class Client:
        def close(self):
            calls.append("closed")

    client = Client()
    monkeypatch.setattr(ui.ContactsSignInDialog, "ShowModal", lambda self: (
        self.email.SetValue("person@example.test"),
        self.password.SetValue("app-password"),
        wx.ID_OK,
    )[-1])
    monkeypatch.setattr(icloud_calendar, "create_client",
                        lambda email, password: calls.append((email, password)) or client)
    monkeypatch.setattr(ui, "open_contacts", lambda parent, active: calls.append(active))
    ui.open_icloud_contacts(None)
    assert calls == [("person@example.test", "app-password"), client, "closed"]
    app.ProcessPendingEvents()


def test_standalone_contacts_uses_saved_credentials_without_sign_in(monkeypatch):
    from perspective_meetings import icloud_account, icloud_calendar

    calls = []
    client = SimpleNamespace(close=lambda: calls.append("closed"))
    parent = object()
    monkeypatch.setattr(icloud_account, "account_for_window",
                        lambda window: {"email": "person@example.test", "password": "saved"})
    monkeypatch.setattr(icloud_calendar, "create_client",
                        lambda email, password: calls.append((email, password)) or client)
    monkeypatch.setattr(ui, "ContactsSignInDialog",
                        lambda *_args: pytest.fail("Sign-in should not be shown"))
    monkeypatch.setattr(ui, "open_contacts",
                        lambda window, active: calls.append((window, active)))

    ui.open_icloud_contacts(parent)

    assert calls == [("person@example.test", "saved"), (parent, client), "closed"]


def test_standalone_contacts_prompts_when_password_not_saved(monkeypatch):
    from perspective_meetings import icloud_account

    account = {"email": "person@example.test", "password": ""}
    calls = []

    class SignIn:
        def __init__(self, parent, saved):
            calls.append((parent, saved))

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            return wx.ID_CANCEL

    parent = object()
    monkeypatch.setattr(icloud_account, "account_for_window", lambda _window: account)
    monkeypatch.setattr(ui, "ContactsSignInDialog", SignIn)
    ui.open_icloud_contacts(parent)
    assert calls == [(parent, account)]


def test_saved_contacts_client_is_closed_if_window_fails(monkeypatch):
    from perspective_meetings import icloud_account, icloud_calendar

    closed = []
    monkeypatch.setattr(icloud_account, "account_for_window",
                        lambda _window: {"email": "person@example.test", "password": "saved"})
    monkeypatch.setattr(icloud_calendar, "create_client",
                        lambda *_args: SimpleNamespace(close=lambda: closed.append(True)))

    def fail(*_args):
        raise RuntimeError("Window failed")

    monkeypatch.setattr(ui, "open_contacts", fail)
    with pytest.raises(RuntimeError, match="Window failed"):
        ui.open_icloud_contacts(None)
    assert closed == [True]


def test_saved_contacts_client_creation_error_is_shown(monkeypatch):
    from perspective_meetings import icloud_account, icloud_calendar

    messages = []
    monkeypatch.setattr(icloud_account, "account_for_window",
                        lambda _window: {"email": "person@example.test", "password": "saved"})

    def fail(*_args):
        raise icloud_calendar.ICloudError("iCloud support is missing.")

    monkeypatch.setattr(icloud_calendar, "create_client", fail)
    monkeypatch.setattr(ui.wx, "MessageBox", lambda *args: messages.append(args))
    monkeypatch.setattr(ui, "ContactsSignInDialog",
                        lambda *_args: pytest.fail("Sign-in should not be shown"))
    ui.open_icloud_contacts(None)
    assert messages[0][0] == "iCloud support is missing."


def test_real_backend_contract_is_compatible():
    contacts = pytest.importorskip("perspective_meetings.icloud_contacts")
    assert issubclass(contacts.ContactsConflict, contacts.ContactsError)
    for name in ("discover_books", "list_contacts", "load_contact", "save_contact",
                 "photo_status", "validate_photo_image", "prepare_photo_image"):
        assert callable(getattr(contacts, name))


@pytest.mark.parametrize("picker", [False, True])
def test_sorting_headings_selection_search_and_activation(app, picker):
    backend = FakeBackend()
    backend.summaries = [
        Summary("Zed", "u/zed", ("aaa@example.org", "z@example.org")),
        Summary("Ada Lovelace", "u/ada", ("zzz@example.org",)),
        Summary("Nobody", "u/none", ()),
    ]
    dialog, _ = make(backend, picker=picker)
    try:
        assert dialog.contact_list.GetColumn(0).GetText() == "Name (ascending)"
        dialog.contact_list.Select(0)
        dialog._sort_by("emails", False)
        assert [s.name for s in dialog.summaries] == ["Zed", "Ada Lovelace", "Nobody"]
        assert dialog._selected_summary().url == "u/ada"
        dialog._sort_by("emails", True)
        assert [s.name for s in dialog.summaries] == ["Ada Lovelace", "Zed", "Nobody"]
        assert dialog.contact_list.GetColumn(1).GetText() == "Email addresses (descending)"
        dialog.search_contacts.SetValue("ZZZ@EXAMPLE")
        dialog.on_search_contacts(None)
        assert [s.url for s in dialog.summaries] == ["u/ada"]
        dialog.contact_list.Select(0)
        event = wx.ListEvent(wx.wxEVT_LIST_ITEM_ACTIVATED, dialog.contact_list.GetId())
        event.SetEventObject(dialog.contact_list)
        dialog.GetEventHandler().ProcessEvent(event)
        assert backend.loads == ["u/ada"]
        dialog.search_contacts.SetValue("nobody")
        dialog.on_search_contacts(None)
        assert [s.url for s in dialog.summaries] == ["u/none"]
    finally:
        dialog.Destroy()


def test_columns_dialog_reorders_hides_and_shows_columns(app):
    with ui.ColumnsDialog(None, ["name", "emails"]) as dialog:
        assert dialog.visible_columns.GetStrings() == ["Name", "Email addresses"]
        assert dialog.hidden_columns.GetStrings() == ["Email count"]
        dialog.visible_columns.SetSelection(1)
        dialog._move(-1)
        assert dialog.selected_columns() == ["emails", "name"]
        assert dialog.visible_columns.GetSelection() == 0
        dialog.visible_columns.SetSelection(1)
        dialog._hide()
        assert dialog.hidden_column_order() == ["email_count", "name"]
        assert not dialog.hide_button.IsEnabled()
        dialog._hide()
        assert dialog.selected_columns() == ["emails"]
        dialog.hidden_columns.SetSelection(0)
        dialog._show()
        assert dialog.selected_columns() == ["emails", "email_count"]
        assert dialog.hidden_column_order() == ["name"]
        assert dialog.visible_columns.GetSelection() == 1
        assert "at least one" in context_help.context_help_for(dialog).lower()


def test_ordered_visibility_dialog_accepts_other_item_types(app):
    labels = {"phone": "Phone", "email": "Email", "note": "Note"}
    with ui.OrderedVisibilityDialog(
            None, ["phone", "email"], ["note"], labels=labels, title="Field Types",
            item="field type", items="field types") as dialog:
        assert dialog.visible_items.GetStrings() == ["Phone", "Email"]
        assert dialog.hidden_items.GetStrings() == ["Note"]
        assert dialog.hide_button.GetLabel() == "&Hide selected field type"
        dialog.visible_items.SetSelection(1)
        dialog._move(-1)
        dialog._hide()
        assert dialog.selected_items() == ["phone"]
        assert dialog.hidden_item_order() == ["note", "email"]
        dialog.hidden_items.SetSelection(0)
        dialog._show()
        assert dialog.selected_items() == ["phone", "note"]
        assert dialog.hidden_item_order() == ["email"]
        assert "field type" in context_help.context_help_for(dialog)


@pytest.mark.parametrize("picker", [False, True])
def test_search_reaches_all_matches_and_keyboard_moves_to_results(app, picker, monkeypatch):
    backend = FakeBackend()
    backend.summaries = [Summary(f"Match {i:03}", f"u/{i}", (f"{i}@example.org",))
                         for i in range(250)]
    dialog, _ = make(backend, picker=picker)

    class Key:
        def __init__(self, code, modifiers=wx.MOD_NONE):
            self.code = code
            self.modifiers = modifiers
            self.skipped = False

        def GetKeyCode(self):
            return self.code

        def GetModifiers(self):
            return self.modifiers

        def Skip(self):
            self.skipped = True

    try:
        dialog.search_contacts.SetValue("EXAMPLE.ORG")
        dialog.on_search_contacts(None)
        assert dialog.contact_list.GetItemCount() == 250
        assert "Showing 250 of 250" in dialog.status.GetValue()
        focused = []
        monkeypatch.setattr(dialog.contact_list, "SetFocus", lambda: focused.append(True))
        dialog.on_search_key(Key(wx.WXK_DOWN))
        assert dialog.contact_list.GetFirstSelected() == 0
        assert dialog.contact_list.GetFocusedItem() == 0
        assert focused
        dialog.contact_list.Select(249)
        dialog.on_search_key(Key(wx.WXK_RETURN))
        assert dialog._selected_summary().url == "u/249"
        assert dialog.contact_list.GetFocusedItem() == 249
        other_key = Key(wx.WXK_DOWN, wx.MOD_CONTROL)
        dialog.on_search_key(other_key)
        assert other_key.skipped
        dialog.search_contacts.SetValue("no matches")
        dialog.on_search_contacts(None)
        focused.clear()
        dialog.on_search_key(Key(wx.WXK_DOWN))
        assert not focused
        assert "Showing 0 of 250" in dialog.status.GetValue()
        assert "Down Arrow" in context_help.context_help_for(dialog, dialog.search_contacts)
    finally:
        dialog.Destroy()


def test_column_click_toggles_sort_and_numeric_count(app):
    backend = FakeBackend()
    backend.summaries = [Summary("Ten", "u/10", tuple(str(i) for i in range(10))),
                         Summary("Two", "u/2", ("a", "b"))]
    dialog, _ = make(backend)
    try:
        event = wx.ListEvent(wx.wxEVT_LIST_COL_CLICK, dialog.contact_list.GetId())
        event.SetColumn(2)
        dialog.on_column_click(event)
        assert [s.name for s in dialog.summaries] == ["Two", "Ten"]
        assert dialog.contact_list.GetColumn(2).GetText() == "Email count (ascending)"
        dialog.on_column_click(event)
        assert [s.name for s in dialog.summaries] == ["Ten", "Two"]
        assert dialog.contact_list.GetColumn(2).GetText() == "Email count (descending)"
    finally:
        dialog.Destroy()


def test_view_preferences_round_trip_and_no_contact_data(app, tmp_path, monkeypatch):
    parent = wx.Frame(None)
    parent.database_path = tmp_path / "meetings.sqlite"
    dialog, _ = make(parent=parent)
    try:
        class FakeColumns:
            def __init__(self, parent, visible, hidden):
                assert visible == list(ui.COLUMNS)
                assert hidden is None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def ShowModal(self):
                return wx.ID_OK

            def selected_columns(self):
                return ["emails", "name"]

            def hidden_column_order(self):
                return ["email_count"]

        monkeypatch.setattr(ui, "ColumnsDialog", FakeColumns)
        dialog.contact_list.Select(0)
        dialog.on_columns(None)
        assert dialog._selected_summary().url == "u/ada"
        dialog._sort_by("email_count", True)
        assert dialog._selected_summary().url == "u/ada"
        assert "email count, descending" in dialog.sort_notice.GetLabel().lower()
        path = tmp_path / "icloud-contacts-view.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data == {"columns": ["emails", "name"], "hidden_columns": ["email_count"],
                        "sort": "email_count",
                        "descending": True}
        assert "Ada" not in path.read_text(encoding="utf-8")
        assert "example.org" not in path.read_text(encoding="utf-8")
        assert "saved" in dialog.preferences_notice.GetLabel()
    finally:
        dialog.Destroy()
    picker, _ = make(parent=parent, picker=True)
    try:
        assert picker.view_preferences == data
        assert picker.contact_list.GetColumn(0).GetText() == "Email addresses"
        assert picker.editor is picker.details is picker.save_button is None
    finally:
        picker.Destroy()
        parent.Destroy()


@pytest.mark.parametrize("contents", [
    "{", '{"columns": [], "sort": "name", "descending": false}',
    '{"columns": ["name", "name"], "sort": "name", "descending": false}',
    '{"columns": ["name"], "sort": [], "descending": false}',
    '{"columns": ["name"], "sort": "name", "descending": 1}',
    '{"columns": ["name"], "hidden_columns": ["name"], "sort": "name", "descending": false}',
    '{"columns": ["name"], "hidden_columns": ["emails", "emails"], "sort": "name", "descending": false}',
])
def test_invalid_preferences_fall_back_without_contact_data(app, tmp_path, contents):
    path = tmp_path / "icloud-contacts-view.json"
    path.write_text(contents, encoding="utf-8")
    prefs, message = ui._read_preferences(path)
    assert prefs == {"columns": list(ui.COLUMNS), "sort": "name", "descending": False}
    assert "Could not read" in message
    assert path.read_text(encoding="utf-8") == contents


def test_legacy_preferences_and_hidden_order(app, tmp_path):
    path = tmp_path / "icloud-contacts-view.json"
    old = {"columns": ["email_count"], "sort": "name", "descending": False}
    path.write_text(json.dumps(old), encoding="utf-8")
    prefs, _ = ui._read_preferences(path)
    assert prefs == old
    with ui.ColumnsDialog(None, prefs["columns"]) as dialog:
        assert dialog.hidden_column_order() == ["name", "emails"]
    prefs["hidden_columns"] = ["emails", "name"]
    assert ui._write_preferences(path, prefs)
    restored, _ = ui._read_preferences(path)
    with ui.ColumnsDialog(None, restored["columns"], restored["hidden_columns"]) as dialog:
        assert dialog.hidden_column_order() == ["emails", "name"]


def test_storage_unavailable_and_write_failure_are_reported(app, tmp_path, monkeypatch):
    dialog, _ = make()
    try:
        assert "session-only" in dialog.preferences_notice.GetLabel()
        dialog._sort_by("name", True)
        assert "session-only" in dialog.preferences_notice.GetLabel()
    finally:
        dialog.Destroy()
    path = tmp_path / "missing" / "icloud-contacts-view.json"
    assert "unavailable" in ui._read_preferences(path)[1]
    parent = wx.Frame(None)
    parent.database_path = tmp_path / "meetings.sqlite"
    dialog, _ = make(parent=parent)
    try:
        def fail(*args):
            raise OSError("private path")

        monkeypatch.setattr(ui.os, "replace", fail)
        dialog._sort_by("emails", False)
        assert "session-only" in dialog.preferences_notice.GetLabel()
        assert "private path" not in dialog.preferences_notice.GetLabel()
        assert not list(tmp_path.iterdir())
    finally:
        dialog.Destroy()
        parent.Destroy()


def test_preferences_find_app_folder_through_parent_chain(app, tmp_path):
    frame = wx.Frame(None)
    frame.database_path = tmp_path / "meetings.sqlite"
    intermediate = wx.Dialog(frame)
    dialog, _ = make(parent=intermediate, picker=True)
    try:
        assert dialog.preferences_path == tmp_path / "icloud-contacts-view.json"
    finally:
        dialog.Destroy()
        intermediate.Destroy()
        frame.Destroy()


def test_copy_selected_is_explicit_and_handles_clipboard_failure(app, monkeypatch):
    class Clipboard:
        available = True
        text = None

        def Open(self):
            return self.available

        def SetData(self, data):
            self.text = data.GetText()
            return True

        def Close(self):
            pass

    clipboard = Clipboard()
    monkeypatch.setattr(ui.wx, "TheClipboard", clipboard)
    dialog, _ = make(picker=True)
    try:
        dialog.contact_list.Select(0)
        dialog._copy_selected("emails")
        assert clipboard.text == "ada@example.org"
        assert "Copied" in dialog.status.GetValue()
        clipboard.available = False
        dialog._copy_selected("name")
        assert "Could not" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


@pytest.mark.parametrize("picker", [False, True])
def test_context_menu_offers_actions_without_editing_picker(app, picker, monkeypatch):
    dialog, _ = make(picker=picker)
    captured = []
    try:
        dialog.contact_list.Select(0)

        def inspect_menu(menu):
            captured.extend(item.GetItemLabelText() for item in menu.GetMenuItems())
            for item in menu.GetMenuItems():
                if item.GetSubMenu():
                    expected = 4 if item.GetItemLabelText() == "Photo" else len(ui.COLUMNS)
                    assert len(item.GetSubMenu().GetMenuItems()) == expected

        monkeypatch.setattr(dialog, "PopupMenu", inspect_menu)
        dialog.on_context_menu(None)
        assert "Open selected contact" in captured
        assert "Sort ascending" in captured and "Sort descending" in captured
        assert "Choose columns..." in captured
        assert "Copy name" in captured and "Copy email addresses" in captured
        assert "Refresh contacts" in captured
        if picker:
            assert not any("edit" in item.lower() or "delete" in item.lower()
                           or "new contact" in item.lower() for item in captured)
        else:
            assert "Edit selected contact" in captured
    finally:
        dialog.Destroy()


def test_backup_dialog_closes_client_and_reports_result(app, monkeypatch, tmp_path):
    from perspective_meetings import icloud_contacts

    calls = []
    client = SimpleNamespace(close=lambda: calls.append("closed"))
    monkeypatch.setattr(icloud_contacts, "backup_contacts",
                        lambda received, path, cancelled: (
                            calls.append((received, path, cancelled())), 2)[1])
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda message, *_args: messages.append(message))
    dialog = ui.ContactsBackupDialog(None, client, tmp_path / "contacts.vcf")
    ended = []
    monkeypatch.setattr(dialog, "EndModal", ended.append)
    try:
        dialog.future.result(timeout=5)
        dialog.on_finish(None)
        assert calls == [(client, tmp_path / "contacts.vcf", False), "closed"]
        assert "Saved 2" in messages[0]
        assert ended == [wx.ID_OK]
    finally:
        dialog.Destroy()


def test_backup_menu_uses_saved_account(app, monkeypatch, tmp_path):
    from perspective_meetings import icloud_account, icloud_calendar

    calls = []
    target = tmp_path / "contacts.vcf"
    client = object()
    monkeypatch.setattr(icloud_account, "account_for_window",
                        lambda _parent: {"email": "user@example.test", "password": "app-password"})
    monkeypatch.setattr(icloud_calendar, "create_client",
                        lambda email, password: calls.append((email, password)) or client)
    monkeypatch.setattr(wx, "MessageBox", lambda *_args: wx.YES)

    class FileDialog:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(target)

    class BackupDialog(FileDialog):
        def __init__(self, _parent, received, destination):
            calls.append((received, destination))

    monkeypatch.setattr(wx, "FileDialog", FileDialog)
    monkeypatch.setattr(ui, "ContactsBackupDialog", BackupDialog)
    ui.backup_icloud_contacts(None)
    assert calls == [("user@example.test", "app-password"), (client, target)]

# --------------------------------------------------------------------------
# Review/edit redesign regressions (fix.md Parts 1, 4 and 5)

def _activate(dialog, row):
    """Press Enter on a contact-list row (EVT_LIST_ITEM_ACTIVATED)."""
    dialog.contact_list.select_row(row)
    event = wx.ListEvent(wx.wxEVT_LIST_ITEM_ACTIVATED, dialog.contact_list.GetId())
    event.SetEventObject(dialog.contact_list)
    event.SetIndex(row)
    dialog.contact_list.GetEventHandler().ProcessEvent(event)


def test_enter_on_contact_shows_details_on_screen(app):
    dialog, backend = make()
    try:
        dialog.Show()
        pump()
        dialog.contact_list.SetFocus()
        _activate(dialog, 0)
        pump(3)  # run the CallAfter that moves into the details
        assert backend.loads == ["u/ada"] and dialog.contact is ADA
        assert not dialog.editing
        # IsShownOnScreen, not IsShown: a child of a hidden panel reports IsShown.
        assert dialog.details.IsShownOnScreen()
        assert dialog.details_label.IsShownOnScreen()
        assert "Ada Lovelace" in dialog.details_label.GetLabel()
        lines = detail_lines(dialog)
        assert "Work email (default): ada@example.org" in lines
        assert "Home email: ada@home.example" in lines
        assert "Mobile phone: +1 555 0100" in lines
        assert not dialog.editor.IsShownOnScreen()
        assert dialog.edit_button.IsShownOnScreen() and dialog.edit_button.IsEnabled()
        if wx.Window.FindFocus() is not None:  # only when the test window is active
            assert wx.Window.FindFocus() is dialog.details
    finally:
        dialog.Destroy()


def test_edit_mode_controls_are_on_screen_focusable_and_tab_reaches_emails(app):
    dialog, _ = make()
    try:
        dialog.Show()
        load_ada(dialog)
        dialog.enter_edit()
        pump()
        assert dialog.editing and not dialog.details.IsShownOnScreen()
        first = dialog.editor.first_control()
        assert first is dialog.editor.single_controls[10]
        assert first.IsShownOnScreen() and first.GetValue() == "Ada Lovelace"
        for control in (dialog.save_button, dialog.cancel_edit_button,
                        dialog.add_field_button):
            assert control.IsShownOnScreen()
        first.SetFocus()
        pump()
        assert wx.Window.FindFocus() is first
        emails = {row.controls["value"] for row in dialog.editor.rows["Email"]}
        reached = []
        for _ in range(12):
            wx.Window.FindFocus().Navigate()  # Tab
            pump()
            focused = wx.Window.FindFocus()
            assert focused is not None and focused.IsShownOnScreen()
            if focused in emails:
                reached.append(focused)
            if len(reached) == len(emails):
                break
        assert {control.GetValue() for control in reached} == {"ada@example.org",
                                                                "ada@home.example"}
        assert all(control.IsShownOnScreen() for control in reached)
    finally:
        dialog.Destroy()


def test_arrowing_or_selecting_contacts_never_loads(app):
    backend = FakeBackend()
    backend.summaries.append(Summary("Grace Hopper", "u/grace", ("grace@example.org",)))
    dialog, _ = make(backend)
    try:
        dialog.Show()
        dialog.contact_list.SetFocus()
        for row in (0, 1, 2, 1, 0):
            dialog.contact_list.Select(row)  # fires EVT_LIST_ITEM_SELECTED
            pump()
        for key in (wx.WXK_DOWN, wx.WXK_DOWN, wx.WXK_UP, wx.WXK_HOME, wx.WXK_END):
            event = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
            event.SetEventObject(dialog.contact_list)
            event.SetKeyCode(key)
            dialog.contact_list.GetEventHandler().ProcessEvent(event)
            selected = wx.ListEvent(wx.wxEVT_LIST_ITEM_SELECTED, dialog.contact_list.GetId())
            selected.SetEventObject(dialog.contact_list)
            selected.SetIndex(1)
            dialog.contact_list.GetEventHandler().ProcessEvent(selected)
        pump(30, sleep_ms=20)  # longer than any preview/auto-load delay
        assert backend.loads == [] and dialog.contact is None
        assert dialog.contact_list.IsEnabled()
        assert dialog.load_button.IsEnabled()  # Enter/Open is the explicit action
    finally:
        dialog.Destroy()


def test_multiples_add_relabel_remove_and_renumber(app):
    dialog, _ = make()
    try:
        load_ada(dialog)
        dialog.enter_edit()
        editor = dialog.editor
        work, home = editor.rows["Email"]
        assert work.captions["value"].GetLabel() == "Work email 1 of 2, default:"
        assert home.captions["value"].GetLabel() == "Home email 2 of 2:"
        assert work.label_button.GetLabel() == "Label: Work, email 1, default"
        editor.add_row("Email")
        assert len(editor.rows["Email"]) == 3
        new = editor.rows["Email"][-1]
        assert new.index is None and new.label == "Other"  # next unused default label
        assert new.captions["value"].GetLabel() == "Other email 3 of 3:"
        assert work.captions["value"].GetLabel() == "Work email 1 of 3, default:"
        assert dialog.additions == []  # an empty new row is not staged
        new.controls["value"].SetValue("ada@third.example")
        _drafts, additions, _removals, _order = editor.collect()
        assert additions == [ContactEntry("Email", "ada@third.example", "Other")]
        assert dialog.additions == additions
        editor.set_label(new, "Home")
        assert new.captions["value"].GetLabel().startswith("Home email")
        assert new.captions["value"].GetLabel() == "Home email 3 of 3:"
        assert new.label_button.GetLabel() == "Label: Home, email 3"
        assert dialog.additions == [ContactEntry("Email", "ada@third.example", "Home")]
        editor.remove_row(work)
        assert dialog.removals == {20}
        assert editor.rows["Email"] == [home, new]
        assert home.captions["value"].GetLabel() == "Home email 1 of 2, default:"
        assert new.captions["value"].GetLabel() == "Home email 2 of 2:"
        assert home.remove_button.GetLabel() == "Remove email 1"
        assert dialog.save_button.IsEnabled()
    finally:
        dialog.Destroy()


def test_escape_without_changes_returns_to_review_and_keeps_dialog_open(app):
    dialog, _ = make()
    try:
        dialog.Show()
        load_ada(dialog)
        dialog.enter_edit(20)
        pump()
        control = dialog.editor.control_for(20)
        control.SetFocus()
        assert char_hook(control, wx.WXK_ESCAPE)
        pump()
        assert not dialog.editing and dialog.IsShown() and not dialog.closing
        assert dialog.asked == []  # nothing to discard, no prompt
        assert dialog.details.IsShownOnScreen()
        assert not dialog.editor.IsShownOnScreen()
        assert dialog.contact is ADA
    finally:
        dialog.Destroy()


def test_escape_and_close_with_changes_ask_before_discarding(app):
    dialog, backend = make(answers=[wx.NO, wx.NO, wx.YES])
    try:
        dialog.Show()
        load_ada(dialog)
        edit(dialog, 20, value="ada@changed.example")
        control = dialog.editor.control_for(20)
        assert char_hook(control, wx.WXK_ESCAPE)
        assert dialog.asked[-1][0] == "Unsaved Changes"
        assert dialog.editing and dialog.drafts and dialog.IsShown()
        dialog.on_close(None)  # Close button
        assert dialog.asked[-1][0] == "Unsaved Changes" and not dialog.closing
        assert dialog.drafts
        assert char_hook(control, wx.WXK_ESCAPE)  # confirm discarding
        assert not dialog.editing and dialog.drafts == {} and dialog.IsShown()
        assert not backend.saves
    finally:
        dialog.Destroy()


def test_ctrl_s_in_editor_opens_save_confirmation(app):
    dialog, backend = make(answers=[wx.NO])
    try:
        load_ada(dialog)
        edit(dialog, 10, value="Ada King")
        assert char_hook(dialog.editor.control_for(10), ord("S"), wx.MOD_CONTROL)
        assert dialog.asked and dialog.asked[-1][0] == "Confirm iCloud Contact Change"
        assert not backend.saves and dialog.editing
    finally:
        dialog.Destroy()


def test_reads_never_disable_contact_list_or_search(app):
    executor = ManualExecutor()
    dialog, _ = make(executor=executor)
    try:
        executor.run_all()  # books, then the contact list
        assert dialog.future is None and dialog.contacts_loaded
        for start in ("list", "load", "books"):
            if start == "list":
                dialog.on_refresh(None)
            elif start == "load":
                dialog.contact_list.Select(0)
                dialog.on_load(None)
            else:
                dialog.on_find_books(None)
            assert dialog.busy_kind == start
            assert dialog.contact_list.IsEnabled(), start
            assert dialog.search_contacts.IsEnabled(), start
            if start != "books":
                assert dialog.book_choice.IsEnabled(), start
            assert dialog.find_books_button.IsEnabled(), start
            executor.run_all()
    finally:
        dialog.Destroy()


def _access_keys(dialog):
    keys = []
    for window in visible_windows(dialog):
        if isinstance(window, (wx.StaticText, wx.Button, wx.StaticBox)):
            label = window.GetLabel().replace("&&", "")
            if "&" in label:
                index = label.index("&") + 1
                if index < len(label):
                    keys.append((label[index].casefold(), label))
    return keys


def _duplicates(keys):
    seen = {}
    for key, label in keys:
        seen.setdefault(key, []).append(label)
    return {key: labels for key, labels in seen.items() if len(labels) > 1}


def test_access_keys_are_unique_in_review_and_edit_modes(app):
    for contact in (ADA, _complex_contact()):  # the second also has address/org/notes
        backend = FakeBackend()
        backend.contacts["u/ada"] = contact
        dialog, _ = make(backend)
        try:
            dialog.Show()
            dialog.contact_list.Select(0)
            dialog.on_load(None)
            pump()
            review = _access_keys(dialog)
            assert len(review) >= 4
            assert not _duplicates(review), review
            dialog.enter_edit()
            pump()
            editing = _access_keys(dialog)
            assert not _duplicates(editing), editing
        finally:
            dialog.Destroy()


# --------------------------------------------------------------------------
# Focus, keyboard and announcement behavior for screen-reader users.

@pytest.fixture
def focus_spy(monkeypatch):
    """Control FindFocus and record SetFocus calls (window, shown, enabled at the time)."""
    state = SimpleNamespace(focus=None, calls=[])
    original = wx.Window.SetFocus

    def set_focus(window):
        state.calls.append((window, ui._focusable(window)))
        state.focus = window
        original(window)

    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: state.focus))
    monkeypatch.setattr(wx.Window, "SetFocus", set_focus)
    return state


def _load_ada_manual(dialog, executor):
    dialog.contact_list.Select(0)
    dialog.on_load(None)
    executor.run_all()
    assert dialog.contact is ADA


def _spoken(monkeypatch):
    spoken = []
    monkeypatch.setattr(ui, "announce", lambda text, *_a, delay_ms=0, **_k:
                        spoken.append((text, delay_ms)))
    return spoken


def test_cancel_button_hides_only_after_focus_moves_to_contact_list(app, focus_spy):
    executor = ManualExecutor()
    dialog, _ = make(executor=executor)
    try:
        dialog.Show()
        assert dialog.cancel_button.IsShown() and dialog.cancel_button.IsEnabled()
        focus_spy.focus = dialog.cancel_button
        executor.run_all()  # books, then contacts: the operation ends
        assert not dialog.cancel_button.IsShown()
        target, focusable = focus_spy.calls[0]
        assert target is dialog.contact_list and focusable
        assert focus_spy.focus is dialog.contact_list
    finally:
        dialog.Destroy()


def test_disabled_control_with_focus_is_parked_on_contact_list(app, focus_spy):
    executor = ManualExecutor()
    dialog, _ = make(executor=executor)
    try:
        dialog.Show()
        executor.run_all()
        _load_ada_manual(dialog, executor)
        assert dialog.reload_button.IsEnabled()
        focus_spy.focus = dialog.reload_button
        dialog.needs_reload = True
        dialog._enable()  # nothing changes for reload, focus stays
        assert focus_spy.focus is dialog.reload_button
        dialog.contact = None
        dialog._enable()  # reload is disabled: focus moves first
        assert not dialog.reload_button.IsEnabled()
        assert focus_spy.calls[-1] == (dialog.contact_list, True)
    finally:
        dialog.Destroy()


def test_save_keeps_focus_and_busy_save_says_wait(app, focus_spy):
    executor = ManualExecutor()
    dialog, backend = make(executor=executor, answers=[wx.YES])
    try:
        dialog.Show()
        executor.run_all()
        _load_ada_manual(dialog, executor)
        edit(dialog, 10, value="Ada King")
        focus_spy.focus = dialog.save_button
        calls = len(focus_spy.calls)
        dialog.on_save(None)
        assert dialog.busy_kind == "save"
        assert dialog.save_button.IsEnabled() and focus_spy.focus is dialog.save_button
        assert len(focus_spy.calls) == calls
        dialog.on_save(None)  # pressed again while saving
        assert "Wait until it finishes" in dialog.status.GetValue()
        assert len(backend.saves) == 0 and len(dialog.asked) == 1
    finally:
        dialog.Destroy()


def test_locking_editor_moves_focus_from_row_buttons_to_value_box(app, focus_spy):
    dialog, _ = make()
    try:
        dialog.Show()
        load_ada(dialog)
        dialog.enter_edit()
        work = dialog.editor.rows["Email"][0]
        for button in (work.remove_button, work.label_button):
            focus_spy.focus = button
            dialog.editor.set_editable(False)
            assert focus_spy.focus is work.controls["value"]
            assert not button.IsEnabled() and work.controls["value"].IsEnabled()
            dialog.editor.set_editable(True)
        focus_spy.focus = dialog.editor.add_buttons["Phone"]
        dialog.editor.set_editable(False)
        assert focus_spy.focus is dialog.editor.rows["Phone"][-1].controls["value"]
    finally:
        dialog.Destroy()


def test_conflict_reload_returns_focus_to_details(app, focus_spy, monkeypatch):
    spoken = _spoken(monkeypatch)
    backend = FakeBackend()
    backend.save_error = ContactsConflict("Changed on iCloud.")
    dialog, _ = make(backend, answers=[wx.YES, wx.YES])  # confirm save, then reload
    try:
        dialog.Show()
        load_ada(dialog)
        edit(dialog, 10, value="Ada King")
        focus_spy.focus = dialog.save_button
        dialog.on_save(None)
        assert backend.loads == ["u/ada", "u/ada"]
        assert not dialog.editing and dialog._open_request is None
        # The editor (and Save) went away: focus was moved to the details first.
        assert focus_spy.focus is dialog.details
        focus_spy.focus = None  # and even if focus is lost entirely...
        pump(3)  # run _after_open
        assert focus_spy.focus is dialog.details
        assert ("Ada Lovelace opened.", 150) in spoken
    finally:
        dialog.Destroy()


def test_failed_save_focuses_first_editor_field(app, focus_spy):
    backend = FakeBackend()
    backend.save_error = ContactsError("Server refused the change.")
    dialog, _ = make(backend, answers=[wx.YES])
    try:
        dialog.Show()
        load_ada(dialog)
        edit(dialog, 10, value="Ada King")
        focus_spy.focus = dialog.save_button
        dialog.on_save(None)
        assert dialog.needs_reload and dialog.editing
        assert not dialog.save_button.IsEnabled()
        assert focus_spy.focus is dialog.editor.first_control()
        assert all(focusable for _window, focusable in focus_spy.calls)
    finally:
        dialog.Destroy()


def test_invalid_single_field_caption_names_the_problem(app, focus_spy):
    dialog, _ = make(answers=[wx.YES])
    try:
        dialog.Show()
        load_ada(dialog)
        edit(dialog, 10, value="   ")
        dialog.on_save(None)
        caption = dialog.editor.single_captions[10].GetLabel()
        assert caption.startswith("Display name, invalid:") and "empty" in caption
        assert focus_spy.focus is dialog.editor.single_controls[10]
        dialog.editor.single_controls[10].SetValue("Ada")
        assert dialog.editor.single_captions[10].GetLabel() == "Display name:"
    finally:
        dialog.Destroy()


def test_invalid_new_row_is_marked_and_focused(app, focus_spy):
    dialog, backend = make()
    try:
        dialog.Show()
        load_ada(dialog)
        dialog.enter_edit()
        dialog.editor.add_row("Email")
        new = dialog.editor.rows["Email"][-1]
        new.controls["value"].SetValue("not-an-email")
        focus_spy.focus = dialog.save_button
        dialog.on_save(None)
        assert "invalid: Enter a valid email address." in new.captions["value"].GetLabel()
        assert focus_spy.focus is new.controls["value"]
        assert not backend.saves and dialog.asked == []
    finally:
        dialog.Destroy()


def test_escape_in_search_clears_without_closing_and_enter_is_processed(app):
    dialog, _ = make()
    try:
        assert dialog.search_contacts.HasFlag(wx.TE_PROCESS_ENTER)
        dialog.search_contacts.SetValue("ada")
        assert len(dialog.summaries) == 1
        assert char_hook(dialog.search_contacts, wx.WXK_ESCAPE)
        assert dialog.search_contacts.GetValue() == "" and len(dialog.summaries) == 2
        assert not dialog.closing
    finally:
        dialog.Destroy()


def test_escape_and_ctrl_s_work_on_edit_buttons_without_closing(app):
    dialog, backend = make(answers=[wx.NO])
    try:
        load_ada(dialog)
        dialog.enter_edit()
        assert char_hook(dialog.save_button, ord("S"), wx.MOD_CONTROL)
        assert dialog.status.GetValue() == "No changes to save."
        edit(dialog, 10, value="Ada King")
        assert char_hook(dialog.add_field_button, ord("S"), wx.MOD_CONTROL)
        assert dialog.asked[-1][0] == "Confirm iCloud Contact Change"
        assert char_hook(dialog.cancel_edit_button, wx.WXK_ESCAPE)
        # Unsaved changes: asked (and refused), still editing, dialog still open.
        assert dialog.asked[-1][0] == "Unsaved Changes"
        assert dialog.editing and not dialog.closing
        dialog.editor.control_for(10).SetValue("Ada Lovelace")
        assert char_hook(dialog.save_button, wx.WXK_ESCAPE)
        assert not dialog.editing and not dialog.closing and not backend.saves
    finally:
        dialog.Destroy()


def test_cancel_edit_while_saving_says_wait(app):
    executor = ManualExecutor()
    dialog, _ = make(executor=executor, answers=[wx.YES])
    try:
        executor.run_all()
        _load_ada_manual(dialog, executor)
        edit(dialog, 10, value="Ada King")
        dialog.on_save(None)
        assert dialog.busy_kind == "save"
        dialog.cancel_edit()
        assert dialog.editing and dialog.drafts
        assert "Wait until it finishes" in dialog.status.GetValue()
        assert len(dialog.asked) == 1  # no discard prompt
    finally:
        dialog.Destroy()


def test_saved_focuses_details_before_announcing(app, focus_spy, monkeypatch):
    spoken = _spoken(monkeypatch)
    dialog, _ = make(answers=[wx.YES])
    try:
        dialog.Show()
        load_ada(dialog)
        edit(dialog, 10, value="Ada King")
        spoken.clear()
        dialog.on_save(None)
        assert focus_spy.focus is dialog.details
        message = "Saved “Ada Lovelace” and reloaded it from iCloud."
        assert (message, 150) in spoken
    finally:
        dialog.Destroy()


def test_details_label_keeps_access_key_and_escapes_name(app):
    backend = FakeBackend()
    backend.contacts["u/ada"] = Contact("Tom & Jerry", "u/ada", '"1"', ADA.fields)
    dialog, _ = make(backend)
    try:
        load_ada_like = dialog.contact_list
        load_ada_like.Select(0)
        dialog.on_load(None)
        assert dialog.details_label.GetLabel() == "&Details for Tom && Jerry:"
    finally:
        dialog.Destroy()


def test_empty_contact_list_explains_why(app):
    dialog, _ = make(FakeBackend(books=[Book("A", "b/1"), Book("B", "b/2")]))
    try:
        assert dialog.book is None
        assert dialog.contact_list.GetItemCount() == 1
        assert dialog.contact_list.GetItemText(0) == "Choose an address book first."
    finally:
        dialog.Destroy()
    backend = FakeBackend()
    backend.summaries = []
    dialog, _ = make(backend)
    try:
        assert dialog.contact_list.GetItemText(0) == "No contacts in this address book."
        assert dialog._selected_summary() is None
    finally:
        dialog.Destroy()
    dialog, _ = make()
    try:
        dialog.search_contacts.SetValue("nobody")
        assert dialog.contact_list.GetItemText(0) == "No contacts match the search."
        dialog.search_contacts.SetValue("")
        assert dialog.contact_list.GetItemCount() == 2
    finally:
        dialog.Destroy()


def test_add_and_remove_row_renumber_then_focus_then_announce(app, focus_spy, monkeypatch):
    spoken = []
    dialog, _ = make()
    try:
        dialog.Show()
        load_ada(dialog)
        dialog.enter_edit()
        editor = dialog.editor
        editor._announce = lambda text, delay_ms=0: spoken.append(
            (text, delay_ms, focus_spy.focus))
        editor.add_row("Email")
        new = editor.rows["Email"][-1]
        assert focus_spy.focus is new.controls["value"]
        assert spoken[-1] == ("Other email 3 of 3 added.", 150, new.controls["value"])
        home = editor.rows["Email"][1]
        labels_at_focus = []
        original = wx.Window.SetFocus

        def record(window):
            labels_at_focus.append(home.captions["value"].GetLabel())
            focus_spy.focus = window
            original(window)

        monkeypatch.setattr(wx.Window, "SetFocus", record)
        editor.remove_row(editor.rows["Email"][0])
        # Captions were renumbered before focus moved to the next row.
        assert labels_at_focus == ["Home email 1 of 2, default:"]
        assert focus_spy.focus is home.controls["value"]
        assert spoken[-1][1] == 150 and spoken[-1][0].startswith("Work email 1 of 3, default removed.")
    finally:
        dialog.Destroy()


# ------------------------------------------------- address-book cache (fix.md P4)
@pytest.fixture
def empty_books_cache(monkeypatch):
    monkeypatch.setattr(ui, "_BOOKS_CACHE", {})


def open_for(account, backend, executor=None):
    """A view for ``account`` (a LazyClient-style client: key readable without creating it)."""
    client = SimpleNamespace(account_key=account)
    dialog = ui.ContactsDialog(None, client, backend=backend,
                               executor=executor or ImmediateExecutor(),
                               call_after=lambda fn, *args: fn(*args))
    dialog._ask = lambda *_args: wx.NO
    return dialog


def run_next(executor):
    fn, future = executor.pending.pop(0)
    if future.set_running_or_notify_cancel():
        try:
            future.set_result(fn())
        except BaseException as exc:  # noqa: BLE001
            future.set_exception(exc)


def test_second_open_uses_cached_books_and_refreshes_once_after_listing(app, empty_books_cache):
    backend = FakeBackend()
    open_for("person@example.test", backend).Destroy()
    assert backend.discoveries == [False]

    executor = ManualExecutor()
    dialog = open_for("Person@Example.test", backend, executor)
    try:
        # Shown and auto-selected at once; only listing is queued, no discovery yet.
        assert dialog.book == Book("Contacts", "b/1")
        assert dialog.book_choice.GetStringSelection() == "Contacts"
        assert backend.discoveries == [False] and len(executor.pending) == 1
        run_next(executor)  # list contacts
        assert len(dialog.summaries) == 2
        # Background check queued after listing; nothing is disabled or busy.
        assert len(executor.pending) == 1 and dialog.books_refresh is not None
        assert dialog.future is None
        assert dialog.find_books_button.IsEnabled() and dialog.book_choice.IsEnabled()
        assert dialog.refresh_button.IsEnabled() and not dialog.cancel_button.IsShown()
        status = dialog.status.GetValue()
        run_next(executor)
        assert backend.discoveries == [False, False]
        assert dialog.books_refresh is None and not executor.pending
        assert dialog.status.GetValue() == status  # unchanged list: silent
        assert dialog.book == Book("Contacts", "b/1") and len(dialog.summaries) == 2
        dialog.on_refresh(None)
        executor.run_all()
        assert backend.discoveries == [False, False]  # only once per open
    finally:
        dialog.Destroy()


def test_find_books_again_bypasses_cache(app, empty_books_cache):
    backend = FakeBackend()
    open_for("person@example.test", backend).Destroy()
    dialog = open_for("person@example.test", backend)
    try:
        backend.discoveries.clear()
        backend.books = [Book("Contacts", "b/1"), Book("Work", "b/2")]
        dialog.on_find_books(None)
        assert backend.discoveries == [True]
        assert dialog.book_choice.GetCount() == 2
        assert ui._cached_books("person@example.test") == backend.books
    finally:
        dialog.Destroy()


def test_books_cache_is_per_account(app, empty_books_cache):
    first, second = FakeBackend([Book("Mine", "b/1")]), FakeBackend([Book("Theirs", "b/9")])
    open_for("person@example.test", first).Destroy()
    dialog = open_for("someone.else@example.test", second)
    try:
        assert second.discoveries == [False]
        assert dialog.book.name == "Theirs"
    finally:
        dialog.Destroy()
    # Clients without an account name never use or fill the cache.
    anonymous = FakeBackend()
    make(anonymous)[0].Destroy()
    make(anonymous)[0].Destroy()
    assert anonymous.discoveries == [False, False]
    assert set(ui._BOOKS_CACHE) == {"person@example.test", "someone.else@example.test"}


def test_lazy_client_account_key_does_not_create_the_client():
    from perspective_meetings.lazy_client import lazy_icloud_client

    client = lazy_icloud_client(" Person@Example.test ", "secret")
    assert ui._account_key(client) == "person@example.test"
    assert not client.created


def test_background_refresh_updates_changed_list_and_keeps_selection(app, empty_books_cache):
    backend = FakeBackend([Book("A", "b/a"), Book("B", "b/b")])
    open_for("person@example.test", backend).Destroy()
    executor = ManualExecutor()
    dialog = open_for("person@example.test", backend, executor)
    spoken = []
    dialog._announce = lambda text, delay_ms=0: spoken.append(text)
    try:
        # Several books: nothing to list, so the check is queued straight away.
        assert dialog.book is None and dialog.books_refresh is not None
        dialog.book_choice.SetSelection(1)
        dialog.on_book(None)  # cancels the queued check; it runs after listing
        backend.books = [Book("A", "b/a"), Book("Renamed B", "b/b"), Book("C", "b/c")]
        executor.run_all()
        assert [dialog.book_choice.GetString(i) for i in range(3)] == ["A", "Renamed B", "C"]
        assert dialog.book_choice.GetSelection() == 1
        assert dialog.book == Book("Renamed B", "b/b") and len(dialog.summaries) == 2
        assert "address book list changed" in dialog.status.GetValue()
        assert not any("changed" in text for text in spoken)
        assert ui._cached_books("person@example.test") == backend.books
    finally:
        dialog.Destroy()


def test_background_refresh_announces_when_selected_book_vanished(app, empty_books_cache):
    backend = FakeBackend()
    open_for("person@example.test", backend).Destroy()
    executor = ManualExecutor()
    dialog = open_for("person@example.test", backend, executor)
    spoken = []
    dialog._announce = lambda text, delay_ms=0: spoken.append(text)
    try:
        backend.books = [Book("Other", "b/2")]
        executor.run_all()
        assert dialog.book is None and not dialog.summaries
        assert dialog.book_choice.GetSelection() == wx.NOT_FOUND
        assert dialog.book_choice.IsEnabled()
        assert "no longer on iCloud" in dialog.status.GetValue()
        assert spoken and "no longer on iCloud" in spoken[-1]
    finally:
        dialog.Destroy()


def test_background_refresh_failure_keeps_cached_books(app, empty_books_cache):
    backend = FakeBackend()
    open_for("person@example.test", backend).Destroy()

    class Offline(FakeBackend):
        def discover_books(self, client, fresh=False):
            raise ContactsError("offline")

    dialog = open_for("person@example.test", Offline())
    try:
        assert dialog.book == Book("Contacts", "b/1") and len(dialog.summaries) == 2
        assert "offline" not in dialog.status.GetValue()
        assert ui._cached_books("person@example.test") == [Book("Contacts", "b/1")]
    finally:
        dialog.Destroy()


# ------------------------------------------- entry reordering (fix.md Part 13)
def key_down(window, key, modifiers=wx.MOD_NONE):
    """Deliver EVT_KEY_DOWN to ``window`` the way the native control would."""
    event = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
    event.SetEventObject(window)
    event.SetKeyCode(key)
    event.SetControlDown(bool(modifiers & wx.MOD_CONTROL))
    event.SetShiftDown(bool(modifiers & wx.MOD_SHIFT))
    event.SetAltDown(bool(modifiers & wx.MOD_ALT))
    return window.GetEventHandler().ProcessEvent(event)


ALT_SHIFT = wx.MOD_ALT | wx.MOD_SHIFT


def _menu_items(menu):
    return {item.GetItemLabel(): item for item in menu.GetMenuItems()
            if not item.IsSeparator()}


def _run_menu_item(menu, item):
    event = wx.CommandEvent(wx.wxEVT_MENU, item.GetId())
    event.SetEventObject(menu)
    menu.ProcessEvent(event)


def _editing_ada(focus_spy=None):
    dialog, backend = make(answers=[wx.NO, wx.YES])
    dialog.Show()
    load_ada(dialog)
    dialog.enter_edit()
    spoken = []
    dialog.editor._announce = lambda text, delay_ms=0: spoken.append((text, delay_ms))
    return dialog, backend, spoken


def test_alt_shift_keys_move_entry_keep_focus_and_announce(app, focus_spy, monkeypatch):
    monkeypatch.setattr(wx, "Bell", lambda: pytest.fail("no bell at an edge"))
    dialog, _backend, spoken = _editing_ada()
    try:
        editor = dialog.editor
        work, home = editor.rows["Email"]
        value = home.controls["value"]
        scrolled = []
        monkeypatch.setattr(dialog.panel, "ScrollChildIntoView",
                            lambda window: scrolled.append(window))
        focus_spy.focus = value
        assert key_down(value, wx.WXK_UP, ALT_SHIFT)
        assert editor.rows["Email"] == [home, work]
        # Same control, still focused, captions already renumbered, scrolled into view.
        assert focus_spy.focus is value and value.IsShownOnScreen()
        assert scrolled[-1] is value
        assert home.captions["value"].GetLabel() == "Home email 1 of 2, default:"
        assert home.label_button.GetLabel() == "Label: Home, email 1, default"
        assert work.captions["value"].GetLabel() == "Work email 2 of 2:"
        assert spoken[-1] == ("Moved to 1 of 2. Now the default email.", 150)
        # Layout and tab order follow: home's controls now come before work's.
        section = editor.box_sizers["Emails"]
        assert section.GetItem(0).GetSizer() is home.grid
        assert section.GetItem(1).GetSizer() is home.buttons
        children = list(editor.boxes["Emails"].GetChildren())
        assert (children.index(home.captions["value"]) < children.index(value)
                < children.index(home.remove_button) < children.index(work.captions["value"]))
        assert dialog.order == {"Email": [30, 20]} and dialog.save_button.IsEnabled()
        # At the edge nothing moves and there is no bell.
        assert key_down(value, wx.WXK_UP, ALT_SHIFT)
        assert spoken[-1] == ("Already the first email.", 150)
        assert key_down(value, wx.WXK_HOME, ALT_SHIFT)
        assert spoken[-1] == ("Already the default email.", 150)
        assert key_down(value, wx.WXK_DOWN, ALT_SHIFT)
        assert editor.rows["Email"] == [work, home]
        assert spoken[-1] == ("Moved to 2 of 2.", 150)
        assert dialog.order == {} and not dialog.save_button.IsEnabled()  # back as saved
        assert key_down(value, wx.WXK_DOWN, ALT_SHIFT)
        assert spoken[-1] == ("Already the last email.", 150)
        assert key_down(value, wx.WXK_HOME, ALT_SHIFT)
        assert editor.rows["Email"] == [home, work] and focus_spy.focus is value
        # From the entry's buttons too; plain Alt+Down still opens the Label menu.
        focus_spy.focus = work.label_button
        assert key_down(work.label_button, wx.WXK_UP, ALT_SHIFT)
        assert editor.rows["Email"] == [work, home] and focus_spy.focus is work.label_button
        opened = []
        monkeypatch.setattr(editor, "choose_label", lambda row, anchor=None: opened.append(row))
        key_down(value, wx.WXK_DOWN, wx.MOD_ALT)
        assert opened == [home]
    finally:
        dialog.Destroy()


def test_label_menu_move_commands_and_edges(app, focus_spy):
    dialog, _backend, spoken = _editing_ada()
    try:
        editor = dialog.editor
        editor.add_row("Email")
        work, home, new = editor.rows["Email"]
        expected = ["Move up\tAlt+Shift+Up", "Move down\tAlt+Shift+Down",
                    "Make default\tAlt+Shift+Home"]
        for row, enabled in ((work, [False, True, False]), (home, [True, True, True]),
                             (new, [True, False, True])):
            menu = editor.label_menu(row)
            try:
                labels = [item.GetItemLabel() for item in menu.GetMenuItems()]
                # After the labels and "Custom label...", behind a separator.
                custom = labels.index("Custom label...")
                assert menu.GetMenuItems()[custom + 1].IsSeparator()
                assert labels[custom + 2:] == expected
                items = _menu_items(menu)
                assert [items[text].IsEnabled() for text in expected] == enabled
            finally:
                menu.Destroy()
        focus_spy.focus = home.label_button
        menu = editor.label_menu(home)
        try:
            _run_menu_item(menu, _menu_items(menu)["Move down\tAlt+Shift+Down"])
        finally:
            menu.Destroy()
        assert editor.rows["Email"] == [work, new, home]
        assert spoken[-1] == ("Moved to 3 of 3.", 350)  # from the menu: waits longer
        assert focus_spy.focus is home.label_button
        menu = editor.label_menu(home)
        try:
            _run_menu_item(menu, _menu_items(menu)["Make default\tAlt+Shift+Home"])
        finally:
            menu.Destroy()
        assert editor.rows["Email"] == [home, work, new]
        assert spoken[-1] == ("Moved to 1 of 3. Now the default email.", 350)
        assert home.captions["value"].GetLabel() == "Home email 1 of 3, default:"
        # Locked while saving: no move commands, keys do nothing.
        editor.set_editable(False)
        menu = editor.label_menu(work)
        try:
            assert not any(_menu_items(menu)[text].IsEnabled() for text in expected)
        finally:
            menu.Destroy()
        key_down(work.controls["value"], wx.WXK_UP, ALT_SHIFT)
        editor.move_row(work, 0)
        assert editor.rows["Email"] == [home, work, new]
        editor.set_editable(True)
    finally:
        dialog.Destroy()


def test_new_unsaved_row_can_become_default_and_is_staged_in_order(app, focus_spy):
    dialog, backend, spoken = _editing_ada()
    try:
        editor = dialog.editor
        editor.add_row("Email")
        new = editor.rows["Email"][-1]
        new.controls["value"].SetValue("ada@new.example")
        focus_spy.focus = new.controls["value"]
        key_down(new.controls["value"], wx.WXK_HOME, ALT_SHIFT)
        assert spoken[-1] == ("Moved to 1 of 3. Now the default email.", 150)
        assert focus_spy.focus is new.controls["value"]
        _drafts, additions, _removals, order = editor.collect()
        assert additions == [ContactEntry("Email", "ada@new.example", "Other")]
        assert order == {"Email": [("new", 0), 20, 30]} and dialog.order == order
        # An empty new row is not staged, so it has no place in the order.
        editor.add_row("Phone")
        assert editor.collect()[3] == order
        dialog.on_save(None)  # answers: NO
        message = dialog.asked[-1][1]
        assert ("New email order: 1. Other: ada@new.example (new); "
                "2. Work: ada@example.org (was 1); 3. Home: ada@home.example (was 2).") in message
        assert "Default email changes from ada@example.org to ada@new.example." in message
        assert not backend.saves
        dialog.on_save(None)  # answers: YES
        assert backend.entry_saves[-1] == {
            "additions": (ContactEntry("Email", "ada@new.example", "Other"),),
            "removals": (), "confirm_entry_changes": True,
            "order": {"Email": [("new", 0), 20, 30]}}
    finally:
        dialog.Destroy()


def test_order_only_change_is_dirty_cancellable_and_discard_prompted(app, focus_spy):
    dialog, backend = make(answers=[wx.NO, wx.NO, wx.YES])
    try:
        dialog.Show()
        load_ada(dialog)
        dialog.enter_edit()
        editor = dialog.editor
        home = editor.rows["Email"][1]
        editor.make_default(home)
        assert dialog.order == {"Email": [30, 20]}
        assert dialog._changes() == {} and not dialog.additions and not dialog.removals
        assert dialog.save_button.IsEnabled()
        control = home.controls["value"]
        assert char_hook(control, wx.WXK_ESCAPE)  # NO: keep editing
        assert dialog.asked[-1][0] == "Unsaved Changes" and dialog.editing
        assert dialog.order == {"Email": [30, 20]}
        dialog.on_reload(None)  # NO: nothing reloaded
        assert dialog.asked[-1][0] == "Unsaved Changes" and backend.loads == ["u/ada"]
        assert char_hook(control, wx.WXK_ESCAPE)  # YES: discard
        assert not dialog.editing and dialog.order == {}
        assert "Changes discarded." in dialog.status.GetValue()
        dialog.enter_edit()  # the card is back in saved order
        assert [row.index for row in dialog.editor.rows["Email"]] == [20, 30]
        assert dialog.editor.rows["Email"][0].captions["value"].GetLabel() == (
            "Work email 1 of 2, default:")
        assert not backend.saves
    finally:
        dialog.Destroy()


def test_order_survives_reload_of_the_card_and_includes_new_entries(app, monkeypatch, focus_spy):
    class FakeEntryDialog:
        def __init__(self, parent, backend):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def entry(self):
            return ContactEntry("Email", "ada@third.example", "Other")

    monkeypatch.setattr(ui, "ContactEntryDialog", FakeEntryDialog)
    dialog, _backend = make()
    try:
        dialog.Show()
        load_ada(dialog)
        dialog.enter_edit()
        dialog.editor.make_default(dialog.editor.rows["Email"][1])
        dialog.on_add_entry(None)  # rebuilds the card from the staged state
        rows = dialog.editor.rows["Email"]
        assert [row.index for row in rows] == [30, 20, None]
        assert rows[0].captions["value"].GetLabel() == "Home email 1 of 3, default:"
        assert dialog.order == {"Email": [30, 20, ("new", 0)]}
    finally:
        dialog.Destroy()


def test_save_confirms_order_and_reports_when_icloud_kept_another(app):
    reordered = Contact("Ada Lovelace", "u/ada", '"2"', (
        Field(10, "Display name", "", "Ada Lovelace"),
        Field(20, "Email", "home", "ada@home.example"),
        Field(30, "Email", "work", "ada@example.org"),
        Field(40, "Phone", "mobile", "+1 555 0100"),
    ))
    for kept, reloaded in ((False, reordered), (True, ADA)):
        dialog, backend = make(answers=[wx.YES])
        try:
            load_ada(dialog)
            dialog.enter_edit()
            dialog.editor.move_down(dialog.editor.rows["Email"][0])
            backend.contacts["u/ada"] = reloaded
            dialog.on_save(None)
            title, message = dialog.asked[-1]
            assert title == "Confirm iCloud Contact Change"
            assert ("New email order: 1. Home: ada@home.example (was 2); "
                    "2. Work: ada@example.org (was 1).") in message
            assert "Default email changes from ada@example.org to ada@home.example." in message
            assert backend.saves[-1][1] == {}
            assert backend.entry_saves[-1]["order"] == {"Email": [30, 20]}
            assert backend.entry_saves[-1]["confirm_entry_changes"] is True
            status = dialog.status.GetValue()
            assert status.startswith("Saved")
            assert ("iCloud kept a different email order; review the emails." in status) is kept
            assert dialog.order == {}
        finally:
            dialog.Destroy()


def test_kinds_without_a_default_only_have_an_order(app, focus_spy):
    """Websites, dates, related people and IMs have no TYPE=pref default."""
    contact = Contact("Ada Lovelace", "u/ada", '"1"', (
        Field(10, "Display name", "", "Ada Lovelace"),
        Field(20, "URL", "homepage", "https://ada.example"),
        Field(30, "URL", "work", "https://work.example"),
        Field(40, "URL", "other", "https://other.example"),
    ))
    kept = Contact("Ada Lovelace", "u/ada", '"2"', contact.fields)
    backend = FakeBackend()
    backend.contacts["u/ada"] = contact
    dialog, _ = make(backend, answers=[wx.YES])
    try:
        dialog.Show()
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        lines = detail_lines(dialog)
        assert "Homepage website: https://ada.example" in lines
        assert not any("(default)" in line for line in lines)
        dialog.enter_edit()
        spoken = []
        editor = dialog.editor
        editor._announce = lambda text, delay_ms=0: spoken.append((text, delay_ms))
        first, second, third = editor.rows["URL"]
        assert first.captions["value"].GetLabel() == "Homepage website 1 of 3:"
        assert first.label_button.GetLabel() == "Label: Homepage, website 1"
        menu = editor.label_menu(third)
        try:
            items = _menu_items(menu)
            assert "Make default\tAlt+Shift+Home" not in items
            _run_menu_item(menu, items["Move to top\tAlt+Shift+Home"])
        finally:
            menu.Destroy()
        assert editor.rows["URL"] == [third, first, second]
        assert spoken[-1] == ("Moved to 1 of 3.", 350)
        assert third.captions["value"].GetLabel() == "Other website 1 of 3:"
        focus_spy.focus = third.controls["value"]
        assert key_down(third.controls["value"], wx.WXK_HOME, ALT_SHIFT)
        assert spoken[-1] == ("Already at the top.", 150)
        assert key_down(third.controls["value"], wx.WXK_UP, ALT_SHIFT)
        assert spoken[-1] == ("Already the first website.", 150)
        backend.contacts["u/ada"] = kept  # iCloud ignores the new order
        dialog.on_save(None)
        message = dialog.asked[-1][1]
        assert ("New website order: 1. Other: https://other.example (was 3); "
                "2. Homepage: https://ada.example (was 1); "
                "3. Work: https://work.example (was 2).") in message
        assert "Default website" not in message
        assert ("iCloud kept a different website order; review the websites."
                in dialog.status.GetValue())
    finally:
        dialog.Destroy()


def test_review_details_mark_the_default_only_when_there_are_several(app):
    contact = Contact("Grace Hopper", "u/ada", '"1"', (
        Field(10, "Display name", "", "Grace Hopper"),
        Field(20, "Email", "work", "grace@example.org"),
        Field(30, "Phone", "work", "+1 555 0101"),
        Field(40, "Phone", "home", "+1 555 0102"),
        Field(50, "Address street", "home", "1 Main"),
        Field(60, "Address street", "work", "2 Navy Way"),
    ))
    backend = FakeBackend()
    backend.contacts["u/ada"] = contact
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        lines = detail_lines(dialog)
        assert "Work email: grace@example.org" in lines  # only one email: no default
        assert "Work phone (default): +1 555 0101" in lines
        assert "Home phone: +1 555 0102" in lines
        assert "Home address (default): 1 Main" in lines
        assert "Work address: 2 Navy Way" in lines
    finally:
        dialog.Destroy()



# ------------------------------------------- Apple fields, photo actions (Dec 2026)
APPLE_RAW = (b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Alex Example\r\nN:Example;Alex;;;\r\n"
             b"PHOTO;X-ABCROP-RECTANGLE=ABClipRect_1&0&0&320&320&FNZ==;"
             b"VALUE=uri:https://gateway.icloud.com/p/1\r\nEND:VCARD\r\n")
NO_PHOTO_RAW = b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Alex Example\r\nN:Example;Alex;;;\r\nEND:VCARD\r\n"


def apple_contact(raw=APPLE_RAW):
    prop = icloud_contacts.ContactProperty
    return Contact("Alex Example", "u/ada", '"1"', (
        Field(10, "Display name", "", "Alex Example"),
        Field(60, "Birthday", "", "1970-01-31"),
        Field(70, "Date", "Anniversary", "02-29"),
        Field(80, "Social profile", "LinkedIn", "alex-e"),
    ), (prop("UID", "", "UID:abc\r\n", "abc", True),
        prop("X-ABLABEL", "item1", "", "_$!<Anniversary>!$_", True),
        prop("X-PRIVATE-CUSTOM", "", "X-PRIVATE-CUSTOM:kept\r\n", "kept", False)), raw)


class PhotoBackend(FakeBackend):
    def __init__(self, raw=APPLE_RAW):
        super().__init__()
        self.contacts["u/ada"] = apple_contact(raw)
        self.fetches = []

    def fetch_photo(self, client, contact):
        self.fetches.append(contact.url)
        return png_image(), "png"


def open_apple(raw=APPLE_RAW):
    backend = PhotoBackend(raw)
    dialog, _ = make(backend)
    dialog.contact_list.Select(0)
    dialog.on_load(None)
    return dialog, backend


def test_details_show_friendly_dates_social_profiles_photo_and_hide_bookkeeping(app):
    dialog, _ = open_apple()
    try:
        lines = detail_lines(dialog)
        assert "Birthday: January 31, 1970" in lines
        assert "Anniversary date: February 29 (no year)" in lines
        assert "LinkedIn profile: alex-e" in lines
        assert "Private custom: kept (read only)" in lines
        assert lines[-1] == "Photo: yes"
        assert not any(word in line for line in lines
                       for word in ("UID", "ABLABEL", "abc", "not shown"))
    finally:
        dialog.Destroy()


def test_read_only_detail_explains_instead_of_opening_the_editor(app):
    dialog, _ = open_apple()
    try:
        row = detail_lines(dialog).index("Private custom: kept (read only)")
        dialog._activate_detail(row)
        assert not dialog.editing
        assert "read only" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_photo_row_opens_the_photo_menu(app, monkeypatch):
    dialog, _ = open_apple()
    shown = []
    try:
        monkeypatch.setattr(dialog.details, "PopupMenu", lambda menu, *_a: shown.append(
            [item.GetItemLabelText() for item in menu.GetMenuItems()]))
        dialog._activate_detail(detail_lines(dialog).index("Photo: yes"))
        assert shown == [["Choose photo...", "Remove photo", "Save photo to file...",
                          "Revert photo change"]]
        assert not dialog.editing
    finally:
        dialog.Destroy()


def test_apple_photo_can_be_staged_for_removal_and_row_says_so(app):
    dialog, _ = open_apple()
    try:
        assert dialog.photo_supported and dialog.remove_photo_button.IsEnabled()
        dialog.on_remove_photo(None)
        assert dialog.photo_removal
        assert "Photo: yes (removal staged)" in detail_lines(dialog)
        dialog.on_revert_photo(None)
        assert "Photo: yes" in detail_lines(dialog)
        dialog.on_revert_photo(None)
        assert dialog.status.GetValue() == "No photo change is staged."
    finally:
        dialog.Destroy()


def test_photo_actions_without_a_photo_explain_instead_of_being_dimmed(app):
    dialog, backend = open_apple(NO_PHOTO_RAW)
    try:
        assert not any(line.startswith("Photo") for line in detail_lines(dialog))
        assert dialog.remove_photo_button.IsEnabled() and dialog.save_photo_button.IsEnabled()
        dialog.on_remove_photo(None)
        assert dialog.status.GetValue() == "This contact has no photo to remove."
        dialog.on_save_photo(None)
        assert dialog.status.GetValue() == "This contact has no photo to save."
        assert not backend.fetches and not dialog.photo_removal
    finally:
        dialog.Destroy()


class SaveDialog:
    path = ""
    code = wx.ID_OK
    seen = {}

    def __init__(self, parent, message, **kwargs):
        SaveDialog.seen = dict(kwargs, message=message)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def ShowModal(self):
        return SaveDialog.code

    def GetPath(self):
        return SaveDialog.path


def test_save_photo_downloads_then_saves_with_the_real_image_type(app, monkeypatch, tmp_path):
    dialog, backend = open_apple()
    monkeypatch.setattr(ui.wx, "FileDialog", SaveDialog)
    monkeypatch.setattr(dialog, "IsActive", lambda: True)
    SaveDialog.path, SaveDialog.code = str(tmp_path / "Alex"), wx.ID_OK
    try:
        dialog.on_save_photo(None)
        assert backend.fetches == ["u/ada"]
        assert SaveDialog.seen["defaultFile"] == "Alex Example.png"
        assert (tmp_path / "Alex.png").read_bytes() == png_image()
        assert not list(tmp_path.glob("*.partial"))
        assert "Photo saved to" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_save_photo_cancel_or_inactive_window_writes_nothing(app, monkeypatch, tmp_path):
    dialog, _ = open_apple()
    monkeypatch.setattr(ui.wx, "FileDialog", SaveDialog)
    SaveDialog.path, SaveDialog.code = str(tmp_path / "x.png"), wx.ID_CANCEL
    try:
        monkeypatch.setattr(dialog, "IsActive", lambda: False)
        dialog.on_save_photo(None)
        assert "again" in dialog.status.GetValue()  # never a dialog over another app
        monkeypatch.setattr(dialog, "IsActive", lambda: True)
        dialog.on_save_photo(None)
        assert dialog.status.GetValue() == "Photo not saved."
        assert not list(tmp_path.iterdir())
    finally:
        dialog.Destroy()


def test_photo_download_failure_keeps_the_contact_open(app):
    dialog, backend = open_apple()

    def fail(client, contact):
        raise ContactsError("iCloud no longer has this photo. Reload the contact.")

    backend.fetch_photo = fail
    try:
        dialog.on_save_photo(None)
        assert dialog.contact is not None
        assert "Could not download the photo. iCloud no longer" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


@pytest.mark.parametrize("typed, stored", [
    ("1970-01-31", "1970-01-31"), ("1970/1/31", "1970-01-31"), ("1/31/1970", "1970-01-31"),
    ("03-15", "03-15"), ("--03-15", "03-15"), ("3/15", "03-15"), ("02-29", "02-29"),
])
def test_dates_accept_common_forms_and_no_year(typed, stored):
    value = ui._format_field_value("birthday", typed)
    assert value == stored and ui._birthday_problem(value) is None


@pytest.mark.parametrize("typed", ["13-01", "1970-02-30", "Jan 31", "31"])
def test_invalid_dates_explain_both_forms(typed):
    problem = ui._birthday_problem(ui._format_field_value("birthday", typed))
    assert "YYYY-MM-DD" in problem and "MM-DD" in problem


def test_friendly_dates():
    assert ui._friendly_date("1970-01-31") == "January 31, 1970"
    assert ui._friendly_date("03-15") == "March 15 (no year)"
    assert ui._friendly_date("not a date") == "not a date"


@pytest.mark.parametrize("typed, stored", [
    ("jeff", "jeff"), ("@jeff", "jeff"), (" jeff ", "jeff"),
    ("https://www.linkedin.com/in/jeff-b/", "jeff-b"),
])
def test_social_user_names_accept_handles_and_pasted_addresses(typed, stored):
    assert ui._format_field_value("Social profile", typed) == stored
    assert ui._entry_problem("Social profile", stored, "LinkedIn") is None


def test_social_entries_need_a_service_and_a_plain_user_name():
    assert "service" in ui._entry_problem("Social profile", "jeff", "")
    assert "user name" in ui._entry_problem("Social profile", "two words", "LinkedIn")
    assert ui._label_choices("social profile")[0] == "X (Twitter)"


def test_entry_dialog_relabels_fields_for_social_profiles_and_dates(app):
    parent = wx.Frame(None)
    dialog = ui.ContactEntryDialog(parent, FakeBackend())
    try:
        dialog.label.ChangeValue("Work")
        dialog.kind.SetStringSelection("Social profile")
        dialog._kind_changed(None)
        assert dialog.entry_label.GetLabel() == "&Service (choose or type your own):"
        assert dialog.value_label.GetLabel() == "&User name:"
        assert dialog.label.GetValue() == ""  # "Work" is not a service
        assert dialog.label.GetString(0) == "X (Twitter)"
        dialog.kind.SetStringSelection("Birthday")
        dialog._kind_changed(None)
        assert "MM-DD if the year is unknown" in dialog.value_label.GetLabel()
        assert dialog.value is dialog.line_value and not dialog.value.IsMultiLine()
        dialog.kind.SetStringSelection("Note")
        dialog._kind_changed(None)
        assert dialog.value is dialog.note_value and dialog.value.IsMultiLine()
    finally:
        dialog.Destroy()
        parent.Destroy()


def test_editor_has_social_profile_section_and_birthday_format_in_caption(app):
    dialog, _ = open_apple()
    try:
        dialog.enter_edit()
        (row,) = dialog.editor.rows["Social profile"]
        assert row.label_button.GetLabel() == "Service: LinkedIn, social profile 1"
        assert row.captions["value"].GetLabel() == "LinkedIn social profile:"
        caption = dialog.editor.single_captions[60].GetLabel()
        assert caption == "Birthday (YYYY-MM-DD, or MM-DD if the year is unknown):"
    finally:
        dialog.Destroy()


def test_address_books_are_remembered_encrypted_for_the_same_account_only(tmp_path):
    path = tmp_path / ui._BOOKS_FILE
    books = [Book("Contacts", "https://p1-contacts.icloud.com/123/carddavhome/card/")]
    ui._store_books(path, "person@example.test", books)
    assert b"carddavhome" not in path.read_bytes()  # DPAPI-protected, not plain text
    backend = SimpleNamespace(AddressBook=Book)
    assert ui._stored_books(path, "person@example.test", backend) == books
    assert ui._stored_books(path, "other@example.test", backend) == []
    ui._store_books(path, "person@example.test", [Book("Evil", "https://example.test/x")])
    assert ui._stored_books(path, "person@example.test", backend) == []
    ui._store_books(path, "person@example.test", [])
    assert not path.exists()


def test_save_photo_never_silently_replaces_a_file_when_adding_the_extension(
        app, monkeypatch, tmp_path):
    dialog, _ = open_apple()
    monkeypatch.setattr(ui.wx, "FileDialog", SaveDialog)
    monkeypatch.setattr(dialog, "IsActive", lambda: True)
    existing = tmp_path / "Alex.png"
    existing.write_bytes(b"keep me")
    SaveDialog.path, SaveDialog.code = str(tmp_path / "Alex"), wx.ID_OK
    try:
        dialog.on_save_photo(None)  # make() answers No to every question
        assert existing.read_bytes() == b"keep me"
        assert dialog.asked and "already exists" in dialog.asked[-1][1]
        assert dialog.status.GetValue() == "Photo not saved."
    finally:
        dialog.Destroy()


# ------------------------------------- 2.1.0 review: the card's own default entry
@dataclass(frozen=True)
class PrefField(Field):
    preferred: bool = False


PREF_ADA = Contact("Ada Lovelace", "u/ada", '"1"', (
    PrefField(10, "Display name", "", "Ada Lovelace"),
    PrefField(20, "Email", "work", "ada@example.org"),
    PrefField(30, "Email", "home", "ada@home.example", preferred=True),
    PrefField(40, "Phone", "mobile", "+1 555 0100"),
))


def test_editor_names_the_cards_preferred_entry_and_can_make_the_first_default(app):
    backend = FakeBackend()
    backend.contacts["u/ada"] = PREF_ADA
    dialog, _ = make(backend)
    try:
        dialog.Show()
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert dialog.contact is PREF_ADA
        dialog.enter_edit()
        spoken = []
        dialog.editor._announce = lambda text, delay_ms=0: spoken.append(text)
        editor = dialog.editor
        work, home = editor.rows["Email"]
        # iCloud marks the second email as the default; the editor must not claim the first.
        assert work.captions["value"].GetLabel() == "Work email 1 of 2:"
        assert home.captions["value"].GetLabel() == "Home email 2 of 2, default:"
        menu = editor.label_menu(work)
        try:
            assert _menu_items(menu)["Make default\tAlt+Shift+Home"].IsEnabled()
        finally:
            menu.Destroy()
        editor.make_default(work)
        assert spoken[-1] == "Now the default email."
        assert work.captions["value"].GetLabel() == "Work email 1 of 2, default:"
        assert home.captions["value"].GetLabel() == "Home email 2 of 2:"
        assert dialog.order == {"Email": [20, 30]} and dialog.save_button.IsEnabled()
        editor.make_default(work)
        assert spoken[-1] == "Already the default email."
    finally:
        dialog.Destroy()


def test_contact_name_with_ampersand_is_shown_literally(app):
    backend = FakeBackend()
    smith = Contact("Smith & Jones", "u/ada", '"1"', ADA.fields)
    backend.contacts["u/ada"] = smith
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert dialog.contact_identity.GetLabel().replace("&&", "&") == "Smith & Jones"
        assert dialog.contact_identity.GetLabelText() == "Smith & Jones"
        assert dialog.loaded_text.GetLabelText() == "Open contact: Smith & Jones"
    finally:
        dialog.Destroy()
