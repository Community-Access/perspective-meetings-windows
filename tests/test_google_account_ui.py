import sys
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx dialog")
wx = pytest.importorskip("wx")

from perspective_meetings import google_account_ui as ui
from perspective_meetings.context_help import context_help_for
from perspective_meetings.google_auth import (
    SCOPE_NOTICE,
    GoogleAuthError,
)
from perspective_meetings.google_privacy import PRIVACY_URL


@pytest.fixture
def app():
    return wx.GetApp() or wx.App(False)


class Account:
    def __init__(self):
        self.grants = {kind: False for kind, _, _ in ui._GRANTS}
        self.connected = False
        self.calls = []

    def status(self):
        self.calls.append(("status",))
        return {"connected": self.connected, "grants": self.grants.copy()}

    def authorize_all(self, client, secret, *, consent, cancel_event):
        self.calls.append(("authorize", consent, threading.get_ident()))
        assert (client, secret) == ((None, None) if self.connected else ("client", "secret"))
        self.connected = True
        self.grants = dict.fromkeys(self.grants, True)

    def disconnect(self, kind):
        self.calls.append(("disconnect", kind, threading.get_ident()))
        self.grants[kind] = False

    def remove(self):
        self.calls.append(("remove", threading.get_ident()))
        self.connected = False
        self.grants = dict.fromkeys(self.grants, False)


def finish(dialog):
    while dialog._future is not None:
        dialog._future.result(timeout=5)
        dialog._on_timer(None)


def test_combined_consent_and_local_permissions(app, monkeypatch, tmp_path):
    prompts = []
    answer = [False]

    def message_box(text, title, style, parent):
        prompts.append((text, title, style))
        return answer[0]

    monkeypatch.setattr(wx, "MessageBox", message_box)
    monkeypatch.setattr(ui, "_confirm_google_consent", lambda parent: answer[0])
    account = Account()
    dialog = ui.GoogleAccountDialog(None, tmp_path, account=account)
    try:
        finish(dialog)
        assert account.calls == [("status",)]
        assert dialog.client_secret.GetWindowStyleFlag() & wx.TE_PASSWORD
        dialog.client_id.SetValue("client")
        dialog.client_secret.SetValue("secret")
        dialog.on_authorize(None)
        assert account.calls == [("status",)]
        assert "beta" not in dialog.legacy_button.GetLabel().lower()
        assert "beta" not in context_help_for(dialog, dialog.legacy_button).lower()
        answer[0] = True
        dialog.on_authorize(None)
        finish(dialog)
        assert dialog.client_secret.GetValue() == ""
        assert account.calls[1][:2] == ("authorize", True)
        assert account.calls[1][2] != threading.get_ident()
        assert dialog.grant_labels["calendar_read"].GetLabel().endswith("authorized")
        assert dialog.grant_labels["contacts"].GetLabel().endswith("authorized")
        assert "Authorization completed" in dialog.status.GetValue()
        for label in ("Calendar read", "Calendar write", "Contacts"):
            assert f"{label}: authorized" in dialog.status.GetValue()
        assert wx.Window.FindFocus() == dialog.status
        assert not dialog.client_id.IsEnabled() and not dialog.client_secret.IsEnabled()
        assert "Calendar" in context_help_for(dialog, dialog.authorize_button)
        for kind, label, _ in ui._GRANTS:
            assert label in context_help_for(dialog, dialog.disconnect_buttons[kind])
        monkeypatch.setattr(wx, "MessageBox", lambda text, *args: prompts.append((text,)) or wx.YES)
        dialog.on_disconnect("calendar_read")
        finish(dialog)
        assert not account.grants["calendar_read"] and account.grants["contacts"]
        dialog.on_remove(None)
        finish(dialog)
        assert not any(account.grants.values())
        assert "Pending calendar writes" in prompts[-1][0]
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_consent_disclosure_is_scrollable_selectable_and_defaults_to_no(app):
    with ui.GoogleConsentDialog(None) as dialog:
        errors = []
        notice = dialog.details.GetValue()
        assert dialog.GetTitle() == "Google data-use and permission consent"
        assert dialog.details.GetWindowStyleFlag() & wx.TE_MULTILINE
        assert dialog.details.GetWindowStyleFlag() & wx.TE_READONLY
        assert not dialog.details.GetWindowStyleFlag() & wx.TE_NO_VSCROLL
        assert PRIVACY_URL in notice and SCOPE_NOTICE in notice
        assert "Do you agree" in notice and "Choose Yes to agree" in notice
        assert "privacy policy was unavailable when last checked" in notice
        assert "not agreement to a privacy policy" in notice
        assert "read and change your Google contacts" in notice
        assert "shared token" in notice and "beta" not in notice.lower()
        assert "unencrypted" in notice and "pending write" in notice
        assert "Windows protects the saved desktop client ID, client secret" in notice
        assert "Removing the account removes all shared local grants" in notice

        def inspect_and_close():
            try:
                assert dialog.GetDefaultItem().GetId() == wx.ID_NO
                assert dialog.GetEscapeId() == wx.ID_NO
                assert dialog.yes_button.GetLabel() == "&Yes"
                assert dialog.FindWindowById(wx.ID_NO)
                dialog.details.SetFocus()
                dialog.details.SetInsertionPointEnd()
                dialog.details.ShowPosition(dialog.details.GetLastPosition())
                assert dialog.details.GetInsertionPoint() == dialog.details.GetLastPosition()
                dialog.details.SetSelection(0, dialog.details.GetLastPosition())
                assert dialog.details.GetSelection() == (0, dialog.details.GetLastPosition())
            except AssertionError as exc:
                errors.append(exc)
            finally:
                dialog.EndModal(wx.ID_NO)

        wx.CallAfter(inspect_and_close)
        assert dialog.ShowModal() == wx.ID_NO
        assert not errors


@pytest.mark.parametrize(("result", "accepted"),
                         [(wx.ID_YES, True), (wx.ID_NO, False), (wx.ID_CANCEL, False)])
def test_consent_requires_explicit_yes(app, monkeypatch, result, accepted):
    class DismissedConsent(ui.GoogleConsentDialog):
        def ShowModal(self):
            if result == wx.ID_CANCEL:
                wx.CallAfter(self.Close)
            else:
                def click():
                    button = self.yes_button if result == wx.ID_YES else self.no_button
                    event = wx.CommandEvent(wx.EVT_BUTTON.typeId, button.GetId())
                    event.SetEventObject(button)
                    self.GetEventHandler().ProcessEvent(event)

                wx.CallAfter(click)
            watchdog = wx.CallLater(3000, self.EndModal, wx.ID_CANCEL)
            try:
                return super().ShowModal()
            finally:
                watchdog.Stop()

    monkeypatch.setattr(ui, "GoogleConsentDialog", DismissedConsent)
    assert ui._confirm_google_consent(None) is accepted


def test_beta_off_blocks_authorization_but_allows_removing_grants(app, monkeypatch, tmp_path):
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    account = Account()
    account.connected = True
    account.grants["contacts"] = True
    dialog = ui.GoogleAccountDialog(None, tmp_path, account=account, allow_authorize=False)
    try:
        finish(dialog)
        assert any("Enable Google integrations" in " ".join(child.GetLabel().split())
                   for panel in dialog.GetChildren() for child in panel.GetChildren()
                   if isinstance(child, wx.StaticText))
        assert not dialog.authorize_button.IsEnabled()
        assert dialog.disconnect_buttons["contacts"].IsEnabled()
        dialog.on_authorize(None)
        assert not any(call[0] == "authorize" for call in account.calls)
        dialog.on_disconnect("contacts")
        finish(dialog)
        assert not account.grants["contacts"]
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_real_account_opens_without_network(app, monkeypatch, tmp_path):
    from perspective_meetings import google_auth

    def unexpected_network(*args, **kwargs):
        raise AssertionError("Opening settings must not authorize")

    monkeypatch.setattr(google_auth.GoogleAuthorization, "connect", unexpected_network)
    dialog = ui.GoogleAccountDialog(None, tmp_path)
    try:
        finish(dialog)
        assert "No Google account" in dialog.status.GetValue()
        assert all(not button.IsEnabled() for button in dialog.disconnect_buttons.values())
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_real_account_reuses_saved_credentials_and_refreshes(app, monkeypatch, tmp_path):
    from perspective_meetings import google_auth
    from perspective_meetings.google_shared_account import SharedGoogleAccount

    calls = []

    def connect(auth, *, consent, expected_subject=None, cancel_event=None):
        calls.append((auth.client_id, auth.client_secret, expected_subject, consent))
        auth.cache.save({
            "client_id": auth.client_id, "subject": "verified-subject",
            "access_token": "access-secret", "refresh_token": "refresh-secret",
            "expires_at": time.time() + 3600, "scopes": list(auth.scopes),
        })
        return "verified-subject"

    monkeypatch.setattr(google_auth.GoogleAuthorization, "connect", connect)
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    monkeypatch.setattr(ui, "_confirm_google_consent", lambda parent: True)
    dialog = ui.GoogleAccountDialog(None, tmp_path)
    try:
        finish(dialog)
        dialog.client_id.SetValue("client")
        dialog.client_secret.SetValue("secret")
        dialog.on_authorize(None)
        finish(dialog)
        assert calls == [("client", "secret", None, True)]
        assert not dialog.client_secret.IsEnabled()
        SharedGoogleAccount(tmp_path).disconnect("contacts")
        dialog.on_refresh(None)
        finish(dialog)
        assert dialog.grant_labels["contacts"].GetLabel() == "Contacts: not authorized"
        assert dialog.grant_labels["calendar_read"].GetLabel() == "Calendar read: authorized"
        assert "verified-subject" not in dialog.status.GetValue()
        dialog.on_authorize(None)
        finish(dialog)
        assert calls[-1] == ("client", "secret", "verified-subject", True)
        assert "Contacts: authorized" in dialog.status.GetValue()
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_cancel_and_safe_pending_write_error(app, monkeypatch, tmp_path):
    started = threading.Event()
    prompts = []

    class Blocking(Account):
        def authorize_all(self, client, secret, *, consent, cancel_event):
            started.set()
            assert cancel_event.wait(5)
            raise ValueError("secret token value")

        def remove(self):
            raise ValueError("secret token pending write")

    monkeypatch.setattr(wx, "MessageBox", lambda text, *args: prompts.append(text) or wx.YES)
    monkeypatch.setattr(ui, "_confirm_google_consent", lambda parent: True)
    dialog = ui.GoogleAccountDialog(None, tmp_path, account=Blocking())
    try:
        finish(dialog)
        dialog.client_id.SetValue("client")
        dialog.client_secret.SetValue("secret")
        dialog.on_authorize(None)
        assert started.wait(5)
        dialog.on_close(None)
        assert not dialog._closed
        dialog.on_cancel(None)
        with pytest.raises(ValueError):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        finish(dialog)
        assert "secret token" not in dialog.status.GetValue()
        dialog.on_remove(None)
        with pytest.raises(ValueError):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        finish(dialog)
        assert "pending calendar write" in dialog.status.GetValue()
        assert "secret token" not in dialog.status.GetValue()
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_status_is_loaded_off_ui_thread(app, tmp_path):
    entered, release = threading.Event(), threading.Event()
    threads = []

    class SlowStatus(Account):
        def status(self):
            threads.append(threading.get_ident())
            entered.set()
            assert release.wait(5)
            return super().status()

    dialog = ui.GoogleAccountDialog(None, tmp_path, account=SlowStatus())
    try:
        assert entered.wait(5)
        assert not dialog.authorize_button.IsEnabled()
        release.set()
        finish(dialog)
        dialog.on_refresh(None)
        finish(dialog)
        assert threads and all(thread != threading.get_ident() for thread in threads)
    finally:
        release.set()
        dialog.on_close(None)
        app.ProcessPendingEvents()


@pytest.mark.parametrize(
    ("error", "visible"),
    [(GoogleAuthError("The signed-in Google account does not match."),
      "The signed-in Google account does not match."),
     (RuntimeError("secret token"), "unexpected error")],
)
def test_authorization_errors_are_visible_without_unexpected_details(
    app, monkeypatch, tmp_path, error, visible
):
    class Failed(Account):
        def authorize_all(self, *args, **kwargs):
            raise error

    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    monkeypatch.setattr(ui, "_confirm_google_consent", lambda parent: True)
    dialog = ui.GoogleAccountDialog(None, tmp_path, account=Failed())
    try:
        finish(dialog)
        dialog.client_id.SetValue("client")
        dialog.client_secret.SetValue("secret")
        dialog.on_authorize(None)
        with pytest.raises(type(error)):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        finish(dialog)
        assert visible in dialog.status.GetValue()
        assert "secret token" not in dialog.status.GetValue()
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_legacy_cleanup_requires_confirmation_and_preserves_other_files(
    app, monkeypatch, tmp_path
):
    from pathlib import Path

    for name in (*ui._LEGACY_TOKEN_FILES, "google-browser-tokens.dat", "google-browser.sqlite3",
                 "google-agenda-account.dat", "google-sync.json"):
        (tmp_path / name).write_text("keep until requested")
    answer, prompts = [wx.NO], []
    monkeypatch.setattr(wx, "MessageBox", lambda text, *args: prompts.append(text) or answer[0])
    original_unlink = Path.unlink

    def unlink(path, *args, **kwargs):
        if path.name == "google-contacts-tokens.dat":
            raise PermissionError("private path detail")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    dialog = ui.GoogleAccountDialog(None, tmp_path, account=Account())
    try:
        finish(dialog)
        dialog.on_remove_legacy(None)
        assert all((tmp_path / name).exists() for name in ui._LEGACY_TOKEN_FILES)
        assert "pending writes" in prompts[-1] and "google-browser.sqlite3" in prompts[-1]
        assert "google-browser-tokens.dat" in prompts[-1]
        answer[0] = wx.YES
        dialog.on_remove_legacy(None)
        finish(dialog)
        assert not (tmp_path / ui._LEGACY_TOKEN_FILES[0]).exists()
        assert (tmp_path / ui._LEGACY_TOKEN_FILES[1]).exists()
        assert "google-contacts-tokens.dat" in dialog.status.GetValue()
        assert "private path detail" not in dialog.status.GetValue()
        for name in ("google-browser-tokens.dat", "google-browser.sqlite3",
                     "google-agenda-account.dat", "google-sync.json"):
            assert (tmp_path / name).exists()
    finally:
        dialog.on_close(None)
        app.ProcessPendingEvents()


def test_preferences_account_group_beta_restart(app, monkeypatch, tmp_path):
    from types import ModuleType

    from perspective_meetings import features
    from perspective_meetings.app import MainFrame, PreferencesDialog
    from perspective_meetings.library import Library
    from perspective_meetings.settings import Preferences

    monkeypatch.setattr(features, "SHOW_GOOGLE_INTEGRATIONS", True)
    calls = []
    module = ModuleType("perspective_meetings.google_account_ui")
    module.open_google_account_settings = (
        lambda parent, path, *, allow_authorize: calls.append((parent, path, allow_authorize)))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    frame = MainFrame(Library(":memory:"), tmp_path / "meetings.sqlite3")
    try:
        with PreferencesDialog(frame) as dialog:
            assert dialog.icloud_account_button
            assert dialog.google_account_button is not None
            dialog.on_google_account(None)
            assert calls[-1] == (dialog, tmp_path, False)
            monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", True)
            dialog.on_google_account(None)
            assert calls[-1] == (dialog, tmp_path, True)
            monkeypatch.setattr(features, "SHOW_REMOTE_CALENDARS", False)
        frame.apply_preferences(Preferences(beta_features_enabled=True))
        with PreferencesDialog(frame) as dialog:
            assert dialog.google_account_button is not None
            dialog.on_google_account(None)
            assert calls[-1] == (dialog, tmp_path, False)
    finally:
        frame.Close()
        app.ProcessPendingEvents()

    frame = MainFrame(Library(":memory:"), tmp_path / "meetings.sqlite3")
    try:
        with PreferencesDialog(frame) as dialog:
            assert dialog.google_account_button is not None
            assert "Google" in context_help_for(dialog, dialog.google_account_button)
            assert "Cancel does not undo" in dialog._context_help_fallback
            dialog.on_google_account(None)
            assert calls[-1] == (dialog, tmp_path, True)
    finally:
        frame.Close()
        app.ProcessPendingEvents()


def test_deferred_destroy_stops_the_timer(app, tmp_path):
    """Destroy() of a top-level window is deferred; the timer must stop at once anyway."""
    entered, release = threading.Event(), threading.Event()

    class SlowStatus(Account):
        def status(self):
            entered.set()
            release.wait(5)
            return super().status()

    dialog = ui.GoogleAccountDialog(None, tmp_path, account=SlowStatus())
    try:
        assert entered.wait(5)
        timer = dialog._timer
        assert timer.IsRunning()
        dialog.Destroy()
        assert dialog._closed and dialog._cancel.is_set() and not timer.IsRunning()
    finally:
        release.set()
        app.ProcessPendingEvents()
        app.Yield()


def test_destroy_event_matches_stored_window_id(app, tmp_path):
    """A destroy event whose object is a new wrapper still shuts the dialog down."""
    dialog = ui.GoogleAccountDialog(None, tmp_path, account=Account())
    try:
        finish(dialog)
        dialog._timer.Start(1000)
        event = wx.WindowDestroyEvent()
        event.SetId(dialog.GetId())
        event.SetEventObject(None)  # Not "self", as for a deferred top-level delete.
        dialog._on_destroy(event)
        assert dialog._closed and not dialog._timer.IsRunning()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()
