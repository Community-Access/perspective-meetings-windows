import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest

from perspective_meetings.dav_account import DAVAccountError, DAVAccountStore
from perspective_meetings.dav_policy import FASTMAIL_CALDAV, FASTMAIL_CARDDAV
from perspective_meetings.google_auth import WindowsTokenCache


def account(username="person@example.test", name="Personal"):
    return {"display_name": name, "provider": "fastmail", "username": username, "password": "secret",
            "calendar_url": FASTMAIL_CALDAV, "contacts_url": FASTMAIL_CARDDAV}


class MemoryCache:
    def __init__(self, value=None, fail=False):
        self.value = deepcopy(value)
        self.fail = fail

    def load(self):
        return deepcopy(self.value)

    def save(self, data):
        if self.fail:
            raise OSError("test failure")
        self.value = deepcopy(data)


def store_with(value=None):
    store = DAVAccountStore(".")
    store.cache = MemoryCache(value)
    return store


def test_legacy_migration_retains_password_and_stable_id():
    legacy = {key: value for key, value in account().items() if key != "display_name"}
    store = store_with(legacy)
    accounts = store.list_accounts()
    assert len(accounts) == 1
    assert accounts[0]["has_password"]
    assert "password" not in accounts[0]
    account_id = accounts[0]["id"]
    assert store.get_account(account_id)["password"] == "secret"
    assert store.list_accounts()[0]["id"] == account_id
    assert store.cache.value["version"] == 2
    assert store.get_default("calendar") is None


def test_failed_migration_and_invalid_storage_do_not_replace_credentials():
    legacy = {key: value for key, value in account().items() if key != "display_name"}
    store = store_with(legacy)
    store.cache.fail = True
    with pytest.raises(DAVAccountError):
        store.list_accounts()
    assert store.cache.value == legacy
    store.cache.fail = False
    store.cache.value = {"password": "secret"}
    with pytest.raises(DAVAccountError):
        store.list_accounts()
    assert store.cache.value == {"password": "secret"}


def test_multiple_accounts_defaults_and_safe_removal():
    store = store_with()
    first = store.save_account(account())
    second = store.save_account(account("second@example.test", "Work"))
    assert first != second
    assert [item["id"] for item in store.list_accounts()] == [first, second]
    store.set_default("calendar", first, FASTMAIL_CALDAV + "events/")
    store.set_default("contacts", second, FASTMAIL_CARDDAV + "books/")
    assert store.get_default("calendar") == {"account_id": first, "url": FASTMAIL_CALDAV + "events/"}
    with pytest.raises(DAVAccountError):
        store.set_default("calendar", first, "https://evil.test/calendar/")
    assert store.get_default("calendar")["account_id"] == first
    store.remove_account(first)
    assert store.get_default("calendar") is None
    assert store.get_default("contacts")["account_id"] == second
    assert store.get_account(second)["password"] == "secret"
    with pytest.raises(DAVAccountError):
        store.get_account(first)


def test_account_update_cannot_break_default_or_recreate_removed_id():
    store = store_with()
    value = account()
    value.update(provider="custom", calendar_url="https://cal.example.test/",
                 contacts_url="https://contacts.example.test/")
    account_id = store.save_account(value)
    store.set_default("calendar", account_id, "https://cal.example.test/events/")
    updated = store.get_account(account_id)
    updated["calendar_url"] = "https://other.example.test/"
    with pytest.raises(DAVAccountError):
        store.save_account(updated, expected=store.get_account(account_id))
    assert store.get_account(account_id)["calendar_url"] == "https://cal.example.test/"
    store.remove_account(account_id)
    with pytest.raises(DAVAccountError):
        store.save_account(updated, expected=updated)
    assert store.list_accounts() == []


def test_stale_account_edit_cannot_replace_newer_password():
    store = store_with()
    account_id = store.save_account(account())
    old = store.get_account(account_id)
    newer = deepcopy(old)
    newer["password"] = "new-secret"
    store.save_account(newer, expected=old)
    stale = deepcopy(old)
    stale["display_name"] = "Renamed"
    with pytest.raises(DAVAccountError, match="changed"):
        store.save_account(stale, expected=old)
    assert store.get_account(account_id)["password"] == "new-secret"


def test_concurrent_store_instances_do_not_lose_accounts():
    class SlowCache(MemoryCache):
        def save(self, data):
            time.sleep(0.01)
            super().save(data)

    cache = SlowCache()
    stores = [DAVAccountStore(".") for _ in range(8)]
    for store in stores:
        store.cache = cache
    with ThreadPoolExecutor(max_workers=8) as executor:
        list(executor.map(lambda pair: pair[1].save_account(
            account(f"person{pair[0]}@example.test")), enumerate(stores)))
    assert len(stores[0].list_accounts()) == 8


@pytest.mark.parametrize("address", ["http://example.test/", "https://user@example.test/"])
def test_rejects_unsafe_custom_endpoint(address):
    value = account()
    value.update(provider="custom", calendar_url=address)
    with pytest.raises(DAVAccountError):
        store_with().save_account(value)


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_real_dpapi_migrates_without_plaintext_credentials():
    directory = Path.cwd() / ("dav_test_" + uuid4().hex)
    directory.mkdir()
    try:
        legacy = {key: value for key, value in account().items() if key != "display_name"}
        cache = WindowsTokenCache(directory / "dav-account.dpapi")
        cache.save(legacy)
        store = DAVAccountStore(directory)
        account_id = store.list_accounts()[0]["id"]
        assert store.get_account(account_id)["password"] == "secret"
        assert b"secret" not in cache.path.read_bytes()
        assert DAVAccountStore(directory).get_account(account_id)["password"] == "secret"
        cache.save({"password": "do-not-remove"})
        previous = cache.path.read_bytes()
        with pytest.raises(DAVAccountError):
            DAVAccountStore(directory).list_accounts()
        assert cache.path.read_bytes() == previous
    finally:
        shutil.rmtree(directory)


def test_account_dialog_only_reuses_password_for_same_servers(monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings import dav_account_ui

    store = store_with()
    account_id = store.save_account(account())
    app = wx.GetApp() or wx.App(False)
    dialog = dav_account_ui.DAVAccountEditDialog(None, store, store.get_account(account_id))
    monkeypatch.setattr(dialog, "EndModal", lambda _code: None)
    try:
        dialog.on_save(None)
        assert store.get_account(account_id)["password"] == "secret"
        dialog.username.SetValue("other@example.test")
        messages = []
        monkeypatch.setattr(wx, "MessageBox", lambda *args: messages.append(args))
        dialog.on_save(None)
        assert messages
        assert store.get_account(account_id)["username"] == "person@example.test"
    finally:
        dialog.Destroy()
        del app


def test_account_manager_sets_independent_defaults(monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings import dav_account_ui

    store = store_with()
    first = store.save_account(account())
    second = store.save_account(account("work@example.test", "Work"))
    monkeypatch.setattr(dav_account_ui, "DAVAccountStore", lambda _path: store)
    app = wx.GetApp() or wx.App(False)
    dialog = dav_account_ui.DAVAccountDialog(None, ".")
    try:
        assert dialog.list.GetCount() == 2
        dialog.default_choices["contacts"].SetSelection(2)
        dialog.on_default_choice("contacts")
        dialog.default_urls["contacts"].SetValue(FASTMAIL_CARDDAV + "work/")
        dialog.default_choices["calendar"].SetSelection(1)
        dialog.on_default_choice("calendar")
        dialog.default_urls["calendar"].SetValue(FASTMAIL_CALDAV + "personal/")
        dialog.on_default_save("calendar")
        assert store.get_default("calendar")["account_id"] == first
        assert dialog.default_urls["contacts"].GetValue() == FASTMAIL_CARDDAV + "work/"
        dialog.on_default_save("contacts")
        assert store.get_default("contacts")["account_id"] == second
    finally:
        dialog.Destroy()
        del app


def test_account_manager_disables_changes_if_storage_unavailable(monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings import dav_account_ui

    class BrokenCache:
        def load(self):
            raise OSError("failure")

    store = store_with()
    store.cache = BrokenCache()
    monkeypatch.setattr(dav_account_ui, "DAVAccountStore", lambda _path: store)
    app = wx.GetApp() or wx.App(False)
    dialog = dav_account_ui.DAVAccountDialog(None, ".")
    try:
        assert not dialog.add.IsEnabled()
        assert not dialog.remove.IsEnabled()
        assert not dialog.default_saves["calendar"].IsEnabled()
        assert "Could not open" in dialog.status.GetValue()
    finally:
        dialog.Destroy()
        del app


def test_empty_account_manager_allows_adding(monkeypatch):
    wx = pytest.importorskip("wx")
    from perspective_meetings import dav_account_ui

    store = store_with()
    monkeypatch.setattr(dav_account_ui, "DAVAccountStore", lambda _path: store)
    app = wx.GetApp() or wx.App(False)
    dialog = dav_account_ui.DAVAccountDialog(None, ".")
    try:
        assert dialog.list.GetCount() == 0
        assert dialog.add.IsEnabled()
        assert not dialog.edit.IsEnabled()
        assert dialog.default_choices["calendar"].GetSelection() == 0
    finally:
        dialog.Destroy()
        del app


@pytest.mark.parametrize(("selection", "expected"), [
    (0, ("person@example.test", "", "secret", True, "")),
    (1, ("work@example.test", "", "work-secret", True, FASTMAIL_CARDDAV + "work/")),
])
def test_browser_selects_account_and_uses_matching_credentials(monkeypatch, selection, expected):
    wx = pytest.importorskip("wx")
    from perspective_meetings import dav_calendar_ui

    store = store_with()
    store.save_account(account())
    second = store.save_account(account("work@example.test", "Work"))
    value = store.get_account(second)
    original = deepcopy(value)
    value["password"] = "work-secret"
    store.save_account(value, expected=original)
    store.set_default("contacts", second, FASTMAIL_CARDDAV + "work/")
    monkeypatch.setattr(dav_calendar_ui, "DAVAccountStore", lambda _path: store)
    chosen = []

    class Choice:
        # bind_context_help gives the stock dialog's list and buttons F1 help.
        def GetChildren(self):
            return []

        def FindWindow(self, _id):
            return None

        def Bind(self, *_args, **_kwargs):
            pass

        def __init__(self, _parent, _message, _title, choices):
            assert len(choices) == 2
            self.preferred = None

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def SetSelection(self, index):
            self.preferred = index

        def ShowModal(self):
            assert self.preferred == 1
            return wx.ID_OK

        def GetSelection(self):
            return selection

    class Browser:
        def __init__(self, _parent, selected, password, *, contacts, default_url):
            chosen.append((selected["username"], selected["password"], password, contacts,
                           default_url))

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            return wx.ID_CANCEL

    monkeypatch.setattr(wx, "SingleChoiceDialog", Choice)
    monkeypatch.setattr(dav_calendar_ui, "DAVCalendarDialog", Browser)
    dav_calendar_ui.open_dav_contacts(None, ".")
    assert chosen == [expected]
