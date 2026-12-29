import sys
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx dialog")
wx = pytest.importorskip("wx")

from perspective_meetings import unified_contacts_ui as ui
from perspective_meetings.unified_contacts import (
    Collection,
    Destination,
    PasswordRequired,
    Source,
    save_default,
)


class Adapter:
    def __init__(self, names, error=False):
        self.names = names
        self.error = error
        self.created = []

    def collections(self):
        return [Collection("book", "Book", None)]

    def contacts(self, _book):
        if self.error:
            raise ValueError("private response")
        return self.names

    def name(self, contact):
        return contact

    def close(self):
        pass

    def create(self, book, values):
        self.created.append((book.id, values))


def test_filters_and_missing_default_never_select_another_account(monkeypatch, tmp_path):
    app = wx.GetApp() or wx.App(False)
    sources = [
        Source("icloud:1", "icloud", "iCloud", Adapter(["Alex"])),
        Source("dav:1", "fastmail", "Fastmail", Adapter(["Alex"])),
        Source("dav:2", "custom", "Other DAV", Adapter([], error=True)),
    ]
    monkeypatch.setattr(ui, "discover_sources", lambda *args, **kwargs: sources)
    save_default(tmp_path / "default-contact-destination.json", Destination("dav:missing", "book"))
    dialog = ui.UnifiedContactsDialog(None, tmp_path)
    try:
        dialog.future.result(timeout=5)
        dialog._finish(None)
        assert len(dialog.rows) == 2
        assert dialog.destination.GetSelection() == 0
        assert any("separate from the DAV browser's default" in control.GetLabel()
                   for control in dialog.GetChildren() if isinstance(control, wx.StaticText))
        assert "default destination is unavailable" in dialog.status.GetValue()
        assert "Other DAV" in dialog.status.GetValue()
        assert "private response" not in dialog.status.GetValue()
        dialog.filter.SetSelection(dialog.filters.index((None, "dav:1")))
        dialog.on_filter(None)
        assert len(dialog.rows) == 1
        assert dialog.rows[0].source.id == "dav:1"
        dialog.destination.SetSelection(2)
        dialog.on_destination(None)
        dialog.on_set_default(None)
        assert ui.load_default(dialog.default_path) == Destination("dav:1", "book")
    finally:
        dialog.timer.Stop()
        if dialog.model:
            dialog.model.close()
        dialog.executor.shutdown(wait=True)
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_new_contact_override_is_sent_only_to_selected_source(monkeypatch, tmp_path):
    app = wx.GetApp() or wx.App(False)
    first, second = Adapter([]), Adapter([])
    sources = [Source("icloud:1", "icloud", "iCloud", first),
               Source("dav:1", "fastmail", "Fastmail", second)]
    monkeypatch.setattr(ui, "discover_sources", lambda *args, **kwargs: sources)
    save_default(tmp_path / "default-contact-destination.json", Destination("icloud:1", "book"))

    class NewDialog:
        def __init__(self, parent, destination):
            assert "Fastmail" in destination

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def values(self):
            return ("Alex", "Example", "", "")

    monkeypatch.setattr(ui, "NewContactDialog", NewDialog)
    monkeypatch.setattr(ui.wx, "MessageBox", lambda *args: wx.YES)
    dialog = ui.UnifiedContactsDialog(None, tmp_path)
    try:
        dialog.future.result(timeout=5)
        dialog._finish(None)
        assert dialog.destination.GetSelection() == 1
        dialog.destination.SetSelection(2)
        dialog.on_new(None)
        dialog.future.result(timeout=5)
        dialog._finish(None)
        assert not first.created
        assert second.created == [("book", ("Alex", "Example", "", ""))]
        assert ui.load_default(dialog.default_path) == Destination("icloud:1", "book")
    finally:
        dialog.timer.Stop()
        if dialog.model:
            dialog.model.close()
        dialog.executor.shutdown(wait=True)
        dialog.Destroy()
        app.ProcessPendingEvents()


@pytest.mark.parametrize(("feature", "beta", "expected"), [
    (False, True, False), (True, False, False), (True, True, True),
])
def test_app_wiring_respects_google_feature_gates(monkeypatch, tmp_path, feature, beta, expected):
    from perspective_meetings import app, features

    calls = []
    monkeypatch.setattr(features, "SHOW_GOOGLE_INTEGRATIONS", feature)
    monkeypatch.setattr(ui, "open_unified_contacts",
                        lambda parent, path, *, google_enabled:
                        calls.append((path, google_enabled)))
    frame = SimpleNamespace(database_path=tmp_path / "meetings.db",
                            preferences=SimpleNamespace(beta_features_enabled=beta))
    app.MainFrame.open_unified_contacts(frame)
    assert calls == [(tmp_path, expected)]


def test_password_is_requested_only_on_action_and_bound_to_account(monkeypatch, tmp_path):
    app = wx.GetApp() or wx.App(False)
    identities = ["first"]
    prompts = []

    class AccountAdapter(Adapter):
        def __init__(self):
            super().__init__(["Alex"])
            self.identity = identities[0]
            self.password = ""

        def credential_identity(self):
            return (self.identity,)

        def use_session_password(self, password):
            self.password = password

        def collections(self):
            if not self.password:
                raise PasswordRequired()
            return super().collections()

    monkeypatch.setattr(ui, "discover_sources", lambda *args, **kwargs: [
        Source("dav:1", "custom", "DAV account", AccountAdapter())])

    class Choice:
        # bind_context_help gives the stock dialog's list and buttons F1 help.
        def GetChildren(self):
            return []

        def FindWindow(self, _id):
            return None

        def Bind(self, *_args, **_kwargs):
            pass

        cancelled = False

        def __init__(self, *args):
            prompts.append("choose")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def ShowModal(self):
            return wx.ID_CANCEL if self.cancelled else wx.ID_OK

        def GetSelection(self):
            return 0

    class Password(Choice):
        def __init__(self, *args):
            prompts.append("password")

        def GetValue(self):
            return "session-secret"

    monkeypatch.setattr(ui.wx, "SingleChoiceDialog", Choice)
    monkeypatch.setattr(ui.wx, "PasswordEntryDialog", Password)
    dialog = ui.UnifiedContactsDialog(None, tmp_path)
    try:
        dialog.future.result(timeout=5)
        dialog._finish(None)
        assert prompts == [] and not dialog.rows
        assert "Password not saved" in dialog.status.GetValue()
        Choice.cancelled = True
        dialog.on_password(None)
        assert prompts == ["choose"] and not dialog.session_passwords
        Choice.cancelled = False
        Password.cancelled = True
        dialog.on_password(None)
        assert prompts == ["choose", "choose", "password"] and not dialog.session_passwords
        Password.cancelled = False
        dialog.on_password(None)
        dialog.future.result(timeout=5)
        dialog._finish(None)
        assert prompts == ["choose", "choose", "password", "choose", "password"]
        assert len(dialog.rows) == 1
        dialog.on_refresh(None)
        dialog.future.result(timeout=5)
        dialog._finish(None)
        assert len(dialog.rows) == 1 and len(prompts) == 5
        identities[0] = "changed"
        dialog.on_refresh(None)
        dialog.future.result(timeout=5)
        dialog._finish(None)
        assert not dialog.rows and len(prompts) == 5
        monkeypatch.setattr(dialog, "EndModal", lambda _code: None)
        dialog.on_close(None)
        assert not dialog.session_passwords
    finally:
        dialog.timer.Stop()
        if dialog.model:
            dialog.model.close()
        dialog.session_passwords.clear()
        dialog.executor.shutdown(wait=True)
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_selected_icloud_editor_keeps_client_busy_until_forced_close_finishes(monkeypatch, tmp_path):
    from perspective_meetings import unified_contacts_icloud_ui
    from perspective_meetings.unified_contacts_sources import ICloudSource

    app = wx.GetApp() or wx.App(False)
    book = SimpleNamespace(name="Book", url="https://contacts.icloud.com/book/")
    summary = SimpleNamespace(name="Alex", url=book.url + "alex.vcf", emails=())
    client = object()

    class ICloudAdapter(ICloudSource):
        def __init__(self):
            super().__init__({"email": "alex@example.test", "password": "saved"})
            self.client = client

        def collections(self):
            return [Collection(book.url, book.name, book)]

        def contacts(self, _book):
            return [summary]

        def close(self):
            pass

    adapter = ICloudAdapter()
    monkeypatch.setattr(ui, "discover_sources", lambda *args, **kwargs: [
        Source("icloud:alex", "icloud", "iCloud", adapter)])
    editor_future = Future()
    calls = []
    monkeypatch.setattr(unified_contacts_icloud_ui, "open_selected_icloud_contact",
                        lambda *args: calls.append(args) or (editor_future,))
    dialog = ui.UnifiedContactsDialog(None, tmp_path)
    try:
        dialog.future.result(timeout=5)
        dialog._finish(None)
        dialog.list.SetSelection(0)
        dialog.on_edit(None)
        assert calls == [(dialog, client, book, summary)]
        assert dialog.future is not None
        assert not dialog.refresh.IsEnabled()
        editor_future.set_result(None)
        dialog.future.result(timeout=5)
        dialog._finish(None)
        assert dialog.refresh.IsEnabled()
        assert "Refresh contacts" in dialog.status.GetValue()
    finally:
        dialog.timer.Stop()
        if dialog.model:
            dialog.model.close()
        dialog.executor.shutdown(wait=True)
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_cancelled_editor_work_does_not_block_cleanup():
    pending = Future()
    assert pending.cancel()
    ui._wait_for_editor((pending,))


def test_selected_icloud_editor_keeps_full_edit_and_conflict_protection():
    from perspective_meetings import icloud_contacts
    from perspective_meetings.unified_contacts_icloud_ui import (
        SelectedICloudContactDialog,
    )

    app = wx.GetApp() or wx.App(False)
    book = icloud_contacts.AddressBook("Personal", "https://contacts.icloud.com/book/")
    summary = icloud_contacts.ContactSummary("Alex", book.url + "alex.vcf", ())
    contact = icloud_contacts.Contact(
        "Alex", summary.url, '"etag"',
        (icloud_contacts.ContactField(10, "Display name", "", "Alex"),), b"")
    pending = []

    class Backend:
        ContactsError = icloud_contacts.ContactsError
        ContactsConflict = icloud_contacts.ContactsConflict
        ContactEntry = icloud_contacts.ContactEntry

        def __init__(self):
            self.loads = []
            self.saves = []

        def load_contact(self, _client, url):
            self.loads.append(url)
            return contact

        def save_contact(self, _client, selected, changes, **options):
            self.saves.append((selected, changes, options))
            raise self.ContactsConflict("The contact changed.")

        def photo_status(self, _raw):
            return False

    class ImmediateExecutor:
        def submit(self, function):
            future = Future()
            try:
                future.set_result(function())
            except Exception as error:  # noqa: BLE001 - reproduce worker failure
                future.set_exception(error)
            return future

    backend = Backend()
    dialog = SelectedICloudContactDialog(
        None, object(), book, summary, backend=backend, executor=ImmediateExecutor(),
        call_after=lambda callback, *args: pending.append((callback, args)))
    try:
        dialog.Show()
        callback, args = pending.pop(0)
        callback(*args)
        app.ProcessPendingEvents()
        if not dialog.editing:
            dialog._after_open(summary.url, edit=True)
        assert backend.loads == [summary.url]
        assert dialog.book is book and dialog.contact is contact and dialog.editing
        dialog.editor.add_row("Email")
        dialog.editor.rows["Email"][-1].controls["value"].SetValue("alex@example.test")
        answers = iter([wx.YES, wx.NO])
        dialog._ask = lambda *args: next(answers)
        dialog.on_save(None)
        callback, args = pending.pop(0)
        callback(*args)
        assert backend.saves[0][2]["confirm_entry_changes"] is True
        assert backend.saves[0][2]["additions"][0].value == "alex@example.test"
        assert dialog.needs_reload
        assert not dialog.save_button.IsEnabled()
    finally:
        dialog.shutdown()
        dialog.Destroy()
        app.ProcessPendingEvents()
