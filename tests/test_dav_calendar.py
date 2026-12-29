from concurrent.futures import Future
from types import SimpleNamespace

import pytest
from perspective_meetings import dav_calendar
from perspective_meetings.dav_policy import DAVOriginPolicy


def account():
    return {"calendar_url": "https://calendar.example.test/dav/", "username": "person"}


def test_discovery_validates_resource_urls_and_closes_on_failure(monkeypatch):
    policy = DAVOriginPolicy(account()["calendar_url"])
    closed = []
    calendar = SimpleNamespace(url="https://evil.test/calendar/")
    client = SimpleNamespace(
        dav_policy=policy, principal=lambda: SimpleNamespace(calendars=lambda: [calendar]),
        close=lambda: closed.append(True),
    )
    monkeypatch.setattr(dav_calendar, "create_dav_client", lambda *_args: client)
    with pytest.raises(dav_calendar.DAVCalendarError):
        dav_calendar.connect(account(), "secret")
    assert closed == [True]
    calendar.url = "https://calendar.example.test/calendar/"
    assert dav_calendar.connect(account(), "secret") == (client, [calendar])


def test_list_events_blocks_cross_origin_and_handles_unsupported_events():
    policy = DAVOriginPolicy(account()["calendar_url"])
    client = SimpleNamespace(dav_policy=policy)
    event = SimpleNamespace(url="https://calendar.example.test/a.ics")
    calendar = SimpleNamespace(client=client, url="https://calendar.example.test/c/",
                               events=lambda: [event])
    assert dav_calendar.list_events(client, calendar) == ["(Event could not be displayed)"]
    event.url = "https://evil.test/a.ics"
    with pytest.raises(dav_calendar.DAVCalendarError):
        dav_calendar.list_events(client, calendar)


def test_calendar_dialog_loads_and_closes_client(monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings import dav_calendar_ui

    class ImmediateExecutor:
        def __init__(self, **_kwargs):
            pass

        def submit(self, operation):
            future = Future()
            try:
                future.set_result(operation())
            except Exception as exc:  # noqa: BLE001 - emulate an executor future
                future.set_exception(exc)
            return future

        def shutdown(self, **_kwargs):
            pass

    closed = []
    client = SimpleNamespace(close=lambda: closed.append(True))
    calendar = SimpleNamespace(name="Work", url="https://calendar.example.test/work/")
    monkeypatch.setattr(dav_calendar_ui, "ThreadPoolExecutor", ImmediateExecutor)
    monkeypatch.setattr(dav_calendar, "connect", lambda *_args: (client, [calendar]))
    monkeypatch.setattr(dav_calendar, "list_events", lambda *_args: ["2027-01-01 — Test"])
    app = wx.GetApp() or wx.App(False)
    dialog = dav_calendar_ui.DAVCalendarDialog(
        None, account(), "secret", default_url="https://calendar.example.test/work/")
    try:
        dialog._finish(None)
        assert dialog.choice.GetStringSelection() == "Work"
        dialog.on_refresh(None)
        dialog._finish(None)
        assert dialog.events.GetStrings() == ["2027-01-01 — Test"]
    finally:
        dialog.Destroy()
        del app
    assert closed == [True]


def test_missing_default_requires_explicit_calendar_choice(monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings import dav_calendar_ui

    class ImmediateExecutor:
        def __init__(self, **_kwargs):
            pass

        def submit(self, operation):
            future = Future()
            future.set_result(operation())
            return future

        def shutdown(self, **_kwargs):
            pass

    client = SimpleNamespace(close=lambda: None)
    calendar = SimpleNamespace(name="Work", url="https://calendar.example.test/work/")
    monkeypatch.setattr(dav_calendar_ui, "ThreadPoolExecutor", ImmediateExecutor)
    monkeypatch.setattr(dav_calendar, "connect", lambda *_args: (client, [calendar]))
    app = wx.GetApp() or wx.App(False)
    dialog = dav_calendar_ui.DAVCalendarDialog(
        None, account(), "secret", default_url="https://calendar.example.test/missing/")
    try:
        dialog._finish(None)
        assert dialog.choice.GetSelection() == wx.NOT_FOUND
        assert not dialog.refresh.IsEnabled()
        assert "not found" in dialog.status.GetValue()
    finally:
        dialog.Destroy()
        del app


def test_contacts_dialog_uses_contact_backend(monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings import dav_calendar_ui, dav_contact_editor, dav_contacts

    class ImmediateExecutor:
        def __init__(self, **_kwargs):
            pass

        def submit(self, operation):
            future = Future()
            future.set_result(operation())
            return future

        def shutdown(self, **_kwargs):
            pass

    client = SimpleNamespace(close=lambda: None)
    book = SimpleNamespace(name="Personal", url="https://example.test/books/")
    monkeypatch.setattr(dav_calendar_ui, "ThreadPoolExecutor", ImmediateExecutor)
    monkeypatch.setattr(dav_contacts, "connect", lambda *_args: (client, [book]))
    entry = SimpleNamespace(name="Example", emails=("e@example.test",), url="https://example.test/a")
    monkeypatch.setattr(dav_contacts, "list_contacts", lambda *_args: [entry])
    field = SimpleNamespace(kind="Email", label="", value="e@example.test", index=1)
    contact = SimpleNamespace(name="Example", fields=(field,), read_only=())
    monkeypatch.setattr(dav_contacts, "load_contact", lambda *_args: contact)
    writes = []
    monkeypatch.setattr(dav_contacts, "save_contact",
                        lambda *args, **kwargs: writes.append(("save", args, kwargs)))
    monkeypatch.setattr(dav_contacts, "delete_contact", lambda *args: writes.append(("delete", args)))
    monkeypatch.setattr(dav_contacts, "create_contact", lambda *args: writes.append(("create", args)))
    monkeypatch.setattr(wx, "MessageBox", lambda *_args: wx.YES)

    class Editor:
        def __init__(self, *_args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def result(self):
            return ({field.index: ("new@example.test", field.label)}, [], set(), {})

        def summary(self):
            return "Email:\nBefore: e@example.test\nAfter: new@example.test"

        def values(self):
            return "New", "Person", "", ""

    monkeypatch.setattr(dav_contact_editor, "DAVContactFieldDialog", Editor)
    monkeypatch.setattr(dav_contact_editor, "NewDAVContactDialog", Editor)
    app = wx.GetApp() or wx.App(False)
    dialog = dav_calendar_ui.DAVCalendarDialog(None, account(), "secret", contacts=True)
    try:
        dialog._finish(None)
        assert dialog.GetTitle() == "DAV Contacts"
        assert dialog.choice.GetStringSelection() == "Personal"
        dialog.on_refresh(None)
        dialog._finish(None)
        assert dialog.events.GetStrings() == ["Example — e@example.test"]
        dialog.events.SetSelection(0)
        dialog.on_selection(None)
        dialog.on_load_contact(None)
        dialog._finish(None)
        assert "e@example.test" in dialog.contact_review.GetValue()
        dialog.on_edit_contact(None)
        dialog._finish(None)
        assert writes[-1][0] == "save"
        assert not dialog.new_contact.IsEnabled()
        dialog.on_refresh(None)
        dialog._finish(None)
        dialog.on_new_contact(None)
        dialog._finish(None)
        assert writes[-1][0] == "create"
        dialog.on_refresh(None)
        dialog._finish(None)
        dialog.events.SetSelection(0)
        dialog.on_selection(None)
        dialog.on_load_contact(None)
        dialog._finish(None)
        dialog.on_delete_contact(None)
        dialog._finish(None)
        assert writes[-1][0] == "delete"
        assert not dialog.delete_contact.IsEnabled()
    finally:
        dialog.Destroy()
        del app
