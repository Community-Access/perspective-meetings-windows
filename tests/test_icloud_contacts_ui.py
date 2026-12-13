import json
import sys
from concurrent.futures import Future
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
wx = pytest.importorskip("wx")

from perspective_meetings import context_help
from perspective_meetings import icloud_contacts_ui as ui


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

    def discover_books(self, client):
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


def edit(dialog, row, value=None, label=None):
    dialog._select_field(row)
    if label is not None:
        dialog.label_ctrl.SetValue(label)
    if value is not None:
        dialog.value_ctrl.SetValue(value)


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
        def discover_books(self, client):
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
        dialog._select_field(1)
        assert dialog.type_ctrl.GetValue() == "Email"
        assert dialog.label_ctrl.GetValue() == "work"
        assert dialog.value_ctrl.IsEditable() and dialog.label_ctrl.IsEditable()
        dialog._select_field(0)
        assert dialog.value_ctrl.IsEditable() and not dialog.label_ctrl.IsEditable()
        dialog._select_field(4)
        assert "read only" in dialog.type_ctrl.GetValue()
        assert not dialog.value_ctrl.IsEditable()
        assert dialog.field_list.GetItemText(4, 3) == "Read only"
    finally:
        dialog.Destroy()


def test_save_requires_confirmation_and_sends_only_changed_fields(app):
    dialog, backend = make(answers=[wx.NO, wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 1, value="ada@new.example", label="office")
        assert dialog.save_button.IsEnabled()
        dialog.on_save(None)
        assert backend.saves == []
        assert "Nothing was sent" in dialog.status.GetValue()
        dialog.on_save(None)
        _title, message = dialog.asked[-1]
        assert "ada@example.org (work)" in message and "ada@new.example (office)" in message
        assert backend.saves == [(ADA, {20: ("ada@new.example", "office")})]
        assert backend.loads == ["u/ada", "u/ada"]  # reloaded after saving
        assert dialog.drafts == {} and "Saved" in dialog.status.GetValue()
    finally:
        dialog.Destroy()


def test_revert_and_validation_prevent_bad_saves(app):
    dialog, backend = make(answers=[wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 3, value="+1 555 0199")
        dialog.on_revert(None)
        assert dialog.drafts == {} and not dialog.save_button.IsEnabled()
        edit(dialog, 0, value="   ")
        dialog.on_save(None)
        assert backend.saves == [] and dialog.asked == []
        assert "cannot be empty" in dialog.status.GetValue()
        edit(dialog, 0, value="Ada")
        edit(dialog, 1, value="not-an-email")
        dialog.on_save(None)
        assert backend.saves == [] and dialog.selected_row == 1
    finally:
        dialog.Destroy()


def _select_kind(dialog, kind):
    row = next(i for i, field in enumerate(dialog.field_rows) if field.kind == kind)
    dialog._select_field(row)
    return row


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
        future=Future(), closing=False, additions=[], removals=set(),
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


@pytest.mark.parametrize("changes,additions,removals", [
    ({1: ("new", "")}, [], set()), ({}, [object()], set()), ({}, [], {1}),
])
def test_panel_leave_confirms_each_kind_of_pending_edit(changes, additions, removals):
    events = []
    state = SimpleNamespace(
        future=None, closing=False, additions=additions, removals=removals,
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
                            _changes=dict,
                            _discard_ok=lambda: pytest.fail("unexpected prompt"))
    assert ui.ContactsPanel.can_leave(state)


def test_address_validation_without_a_window():
    contact = _complex_contact()
    dialog = SimpleNamespace(contact=contact, field_rows=list(contact.fields),
                             _select_field=lambda row: None)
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
        _select_kind(dialog, "Address street")
        dialog.label_ctrl.SetValue("Custom label")
        _select_kind(dialog, "Address city")
        assert dialog.label_ctrl.GetValue() == "Custom label"
        dialog.value_ctrl.SetValue("Oxford")
        assert all(dialog.drafts[index][1] == "Custom label" for index in range(70, 77))
        dialog.drafts[72] = ("First Street", "Conflicting")
        dialog.on_save(None)
        assert not backend.saves and not dialog.asked
        assert "same label" in dialog.status.GetValue()
        dialog.drafts[72] = ("First Street", "Custom label")
        dialog.on_save(None)
        assert backend.saves and not backend.entry_saves
    finally:
        dialog.Destroy()


def test_reverting_address_restores_shared_label_but_keeps_other_values(app):
    backend = FakeBackend()
    backend.contacts["u/ada"] = _complex_contact()
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        _select_kind(dialog, "Address city")
        dialog.value_ctrl.SetValue("Oxford")
        _select_kind(dialog, "Address street")
        dialog.label_ctrl.SetValue("Work")
        dialog.on_revert(None)
        assert dialog._changes() == {73: ("Oxford", "Home")}
        _select_kind(dialog, "Address city")
        assert dialog.label_ctrl.GetValue() == "Home"
    finally:
        dialog.Destroy()


def test_invalid_birthday_and_empty_address_are_rejected(app):
    backend = FakeBackend()
    backend.contacts["u/ada"] = _complex_contact()
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        _select_kind(dialog, "Birthday")
        dialog.value_ctrl.SetValue("2023-02-29")
        dialog.on_save(None)
        assert "YYYY-MM-DD" in dialog.status.GetValue()
        assert not backend.saves
        dialog.on_revert(None)
        _select_kind(dialog, "Address street")
        dialog.value_ctrl.SetValue("")
        _select_kind(dialog, "Address city")
        dialog.value_ctrl.SetValue("")
        dialog.on_save(None)
        assert "address cannot be empty" in dialog.status.GetValue().lower()
        assert not backend.saves
    finally:
        dialog.Destroy()


def test_remove_shared_entry_requires_confirmation_and_preserves_other_drafts(app):
    backend = FakeBackend()
    backend.contacts["u/ada"] = _complex_contact()
    dialog, _ = make(backend, answers=[wx.NO, wx.YES, wx.NO, wx.YES])
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        _select_kind(dialog, "Organization")
        dialog.value_ctrl.SetValue("New company")
        _select_kind(dialog, "Related name")
        dialog.value_ctrl.SetValue("Hopper")
        _select_kind(dialog, "Organization unit")
        dialog.on_remove_entry(None)
        assert not dialog.removals and 80 in dialog.drafts
        dialog.on_remove_entry(None)
        assert dialog.removals == {81} and 80 not in dialog.drafts and 90 in dialog.drafts
        assert "organization units" in dialog.asked[-1][1]
        dialog.on_save(None)
        assert not backend.saves
        dialog.on_save(None)
        assert backend.saves[0][1] == {90: ("Hopper", "Friend")}
        assert backend.entry_saves == [{"additions": (), "removals": (81,),
                                        "confirm_entry_changes": True}]
        assert "Company" in dialog.asked[-1][1] and "Research" in dialog.asked[-1][1]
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


def test_field_layout_preserves_hidden_drafts_and_excludes_contact_data(app, tmp_path, monkeypatch):
    parent = wx.Frame(None)
    parent.database_path = tmp_path / "meetings.sqlite"
    dialog, _ = make(parent=parent)

    class Layout:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def selected_items(self):
            return ["phone", "display name"]

        def hidden_item_order(self):
            return [key for key in ui.FIELD_TYPES if key not in self.selected_items()]

    try:
        load_ada(dialog)
        edit(dialog, 1, value="private@example.org")
        monkeypatch.setattr(ui, "OrderedVisibilityDialog", Layout)
        dialog.on_field_layout(None)
        assert [field.kind for field in dialog.field_rows] == ["Phone", "Display name"]
        assert dialog._changes() == {20: ("private@example.org", "work")}
        assert dialog.save_button.IsEnabled()
        text = (tmp_path / "icloud-contacts-view.json").read_text(encoding="utf-8")
        assert "private@example.org" not in text and "Ada" not in text
        prefs, _ = ui._read_preferences(tmp_path / "icloud-contacts-view.json")
        assert prefs["field_types"] == ["phone", "display name"]
        assert "email" in prefs["hidden_field_types"]
    finally:
        dialog.Destroy()
        parent.Destroy()


def test_unsupported_property_content_is_never_displayed(app):
    backend = FakeBackend()
    backend.contacts["u/ada"] = _complex_contact()
    dialog, _ = make(backend)
    try:
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        row = _select_kind(dialog, "PHOTO")
        assert dialog.field_list.GetItemText(row, 1) == "item1"
        assert "SECRET-BINARY-DATA" not in dialog.value_ctrl.GetValue()
        assert "not displayed" in dialog.value_ctrl.GetValue()
        assert not dialog.value_ctrl.IsEditable()
    finally:
        dialog.Destroy()


def test_conflict_keeps_draft_and_blocks_save_until_reload(app):
    backend = FakeBackend()
    backend.save_error = ContactsConflict("This contact changed on iCloud.")
    dialog, _ = make(backend, answers=[wx.YES, wx.NO])
    try:
        load_ada(dialog)
        edit(dialog, 0, value="Ada King")
        dialog.on_save(None)
        assert len(backend.saves) == 1
        assert dialog.needs_reload and dialog.drafts
        assert not dialog.save_button.IsEnabled()
        assert "nothing was saved" in dialog.status.GetValue()
        dialog.on_save(None)
        assert len(backend.saves) == 1  # never retried silently
    finally:
        dialog.Destroy()


def test_conflict_reload_discards_draft(app):
    backend = FakeBackend()
    backend.save_error = ContactsConflict("Changed.")
    dialog, _ = make(backend, answers=[wx.YES, wx.YES])
    try:
        load_ada(dialog)
        edit(dialog, 0, value="Ada King")
        dialog.on_save(None)
        assert backend.loads == ["u/ada", "u/ada"]
        assert dialog.drafts == {} and not dialog.needs_reload
        assert dialog.value_ctrl.GetValue() == "Ada Lovelace"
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
        edit(dialog, 0, value="Ada King")
        dialog.on_save(None)
        status = dialog.status.GetValue()
        assert dialog.needs_reload and not dialog.save_button.IsEnabled()
        assert "Apple Contacts" in status and "reload" in status
        assert "connection reset" not in status
        assert dialog.drafts == {10: ("Ada King", "")}
        assert dialog.value_ctrl.GetValue() == "Ada King"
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
        edit(dialog, 0, value="Ada King")
        dialog.on_load(None)
        assert dialog.asked[0][0] == "Unsaved Changes"
        assert backend.loads == ["u/ada"] and dialog.drafts
    finally:
        dialog.Destroy()


def test_busy_state_disables_actions_and_save_blocks_close(app):
    executor = ManualExecutor()
    dialog, backend = make(executor=executor, answers=[wx.YES])
    try:
        assert dialog.busy_kind == "books"
        assert not dialog.find_books_button.IsEnabled()
        assert "Please wait" in dialog.status.GetValue()
        executor.run_all()
        assert dialog.future is None and dialog.contact_list.IsEnabled()
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        executor.run_all()
        edit(dialog, 0, value="Ada King")
        dialog.on_save(None)
        assert dialog.busy_kind == "save"
        assert not dialog.save_button.IsEnabled() and not dialog.reload_button.IsEnabled()
        assert not dialog.value_ctrl.IsEditable()
        dialog.on_close(None)
        assert not dialog.closing and "Wait" in dialog.status.GetValue()
        executor.run_all()
        assert dialog.busy_kind is None and backend.saves
    finally:
        dialog.Destroy()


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
        assert dialog.contact_list.GetItemCount() == 1
        dialog.contact_list.Select(0)
        dialog.on_load(None)
        assert backend.loads == ["u/ada"]
        dialog.search_contacts.SetValue("no matches")
        assert dialog.contact_list.GetItemCount() == 0
        dialog.search_contacts.Clear()
        assert dialog.contact_list.GetItemCount() == 2
    finally:
        dialog.Destroy()


def test_picker_requires_loading_and_returns_individual_addresses(app):
    dialog, _ = make(picker=True)
    try:
        assert dialog.field_list is None
        assert dialog.save_button is None
        assert not dialog.email_list.IsEnabled() and dialog.email_list.GetCount() == 0
        assert not dialog.ok_button.IsEnabled()
        assert "no invitations" in dialog.notice.GetLabel()
        load_ada(dialog)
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
    for name in ("discover_books", "list_contacts", "load_contact", "save_contact"):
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
        assert [s.url for s in dialog.summaries] == ["u/ada"]
        dialog.contact_list.Select(0)
        event = wx.ListEvent(wx.wxEVT_LIST_ITEM_ACTIVATED, dialog.contact_list.GetId())
        event.SetEventObject(dialog.contact_list)
        dialog.GetEventHandler().ProcessEvent(event)
        assert backend.loads == ["u/ada"]
        dialog.search_contacts.SetValue("nobody")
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
        assert picker.field_list is picker.value_ctrl is picker.save_button is None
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
                    assert len(item.GetSubMenu().GetMenuItems()) == len(ui.COLUMNS)

        monkeypatch.setattr(dialog, "PopupMenu", inspect_menu)
        dialog.on_context_menu(None)
        assert "Load selected contact" in captured
        assert "Sort ascending" in captured and "Sort descending" in captured
        assert "Choose columns..." in captured
        assert "Copy name" in captured and "Copy email addresses" in captured
        assert "Refresh contacts" in captured
        assert not any("save" in item.lower() or "edit" in item.lower() for item in captured)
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