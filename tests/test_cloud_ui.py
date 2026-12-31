"""Exercise the real wx controls with deterministic, offline network completions."""

from contextlib import closing
from types import SimpleNamespace

import pytest

wx = pytest.importorskip("wx")

from perspective_meetings import cloud_api, cloud_ui, speech
from perspective_meetings.app import MainFrame
from perspective_meetings.library import Library

EMPTY = {"revision": "0", "meetings": [], "folders": [], "trash": []}


@pytest.fixture
def frame(tmp_path, monkeypatch):
    app = wx.GetApp() or wx.App(False)
    monkeypatch.setattr(speech, "announce", lambda *_a, **_k: None)
    path = tmp_path / "meetings.sqlite3"
    local = Library(path)
    local.add_meeting("Local", "https://example.org/local")
    window = MainFrame(local, path)
    yield window
    window.Close()
    app.ProcessPendingEvents()


def connect(frame, monkeypatch):
    calls = []
    session = SimpleNamespace(
        email="person@example.org", uid="test-user", close=lambda: calls.append("closed"),
        changes=lambda cursor: calls.append(cursor), snapshot=lambda: EMPTY,
        commit=lambda operation: calls.append(operation) or "1",
    )
    monkeypatch.setattr(cloud_ui, "_background", lambda work, done: done(work(), None))
    cloud = cloud_ui.CloudSync(frame, session, EMPTY)
    frame._switch_library(cloud)
    cloud.start()
    return calls


def test_cloud_commands_and_explicit_copy_are_separate_from_local_sync(frame, monkeypatch):
    commands = {c.title: c for c in frame.commands}
    assert not commands["Sign in to My Techopolis"].reason()
    assert commands["Sign out of My Techopolis"].reason()
    frame.search.SetValue("Local")
    calls = connect(frame, monkeypatch)
    assert not frame.records and not frame.search.GetValue()
    assert commands["Restore Backup"].reason() and commands["Back Up"].reason()
    assert frame.folder_sync.runtime._library is frame.local_library
    assert "My Techopolis" in frame.folder_sync.label.GetLabel()
    assert not commands["Sync Now"].reason()
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.NO)
    frame.execute(commands["Copy Local Meetings to Cloud"])
    assert not frame.library.pending and not calls
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    frame.execute(commands["Copy Local Meetings to Cloud"])
    assert frame.library.pending == 1 and not calls
    frame.execute(commands["Sync Now"])
    assert calls[0]["changes"]["meetings"][0]["name"] == "Local"
    assert calls[1] == "1" and not frame.library.pending
    frame.execute(commands["Sign out of My Techopolis"])
    assert calls[-1] == "closed"
    assert frame.library is frame.local_library and frame.selected()["name"] == "Local"
    assert not commands["Restore Backup"].reason()


def test_sign_out_removes_the_readable_copy_unless_changes_are_waiting(frame, monkeypatch):
    connect(frame, monkeypatch)
    path = frame.library.cache_path
    frame.library.add_meeting("Sent", "https://example.org/private")
    frame.cloud.sync_now()
    assert not frame.library.pending and path.exists()
    frame.sign_out()
    assert not list(path.parent.glob("*.sqlite3*"))
    connect(frame, monkeypatch)
    frame.library.add_meeting("Draft", "https://example.org/draft")
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    frame.sign_out()
    assert path.exists()


def test_sign_out_says_when_the_copy_could_not_be_removed(frame, monkeypatch):
    connect(frame, monkeypatch)
    monkeypatch.setattr(frame.library, "close_and_forget", lambda: False)
    library, shown = frame.library, []
    monkeypatch.setattr(wx, "MessageBox", lambda message, *args: shown.append(message))
    frame.sign_out()
    library.close()
    assert "could not be removed" in shown[0]


def test_sign_out_ignores_late_result_and_keeps_pending_op(frame, monkeypatch):
    connect(frame, monkeypatch)
    frame.library.add_meeting("Draft", "https://example.org/draft")
    op = frame.library.next_operation()
    delayed = []
    monkeypatch.setattr(cloud_ui, "_background", lambda work, done: delayed.append(done))
    frame.cloud.sync_now()
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    frame.sign_out()
    delayed.pop()(("1", None), None)
    assert frame.selected()["name"] == "Local"
    with closing(cloud_ui.CloudLibrary(frame.database_path.parent, "test-user", EMPTY)) as lib:
        assert lib.next_operation() == op


def test_retry_and_conflict_pause_do_not_replace_draft(frame, monkeypatch):
    connect(frame, monkeypatch)
    cloud = frame.cloud
    frame.library.add_folder("Pending")
    op = frame.library.next_operation()
    delayed = []
    monkeypatch.setattr(cloud_ui, "_background", lambda work, done: delayed.append(done))
    cloud.sync_now()
    delayed.pop()(None, cloud_api.CloudError("Offline."))
    assert "retry" in cloud.status and frame.library.next_operation() == op
    cloud.sync_now()
    delayed.pop()((None, dict(EMPTY, revision="2")), None)
    assert cloud.reason() and not cloud.review_reason()
    assert frame.library.next_operation() == op
    assert frame.folder_sync.review_button.IsEnabled()
    monkeypatch.setattr(cloud_ui.CloudReviewDialog, "ShowModal", lambda self: wx.ID_CANCEL)
    cloud.review_conflicts()
    assert frame.library.next_operation() == op
    monkeypatch.setattr(cloud_ui.CloudReviewDialog, "ShowModal", lambda self: wx.ID_YES)
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    cloud.review_conflicts()
    assert frame.library.next_operation()["baseRevision"] == "2"
    assert frame.library.next_operation()["operationID"] != op["operationID"]


def test_sign_in_clears_password_and_cancellation_ignores_completion(frame, monkeypatch):
    delayed = []
    monkeypatch.setattr(cloud_ui, "_background", lambda work, done: delayed.append(done))
    with cloud_ui.SignInDialog(frame) as dialog:
        assert dialog.password.HasFlag(wx.TE_PASSWORD)
        dialog.email.SetValue("person@example.org")
        dialog.password.SetValue("test-password")
        dialog._sign_in(None)
        assert not dialog.password.GetValue()
        assert not dialog.submit.IsEnabled()
        delayed.pop()((object(), EMPTY), None)
        assert dialog.result is None
