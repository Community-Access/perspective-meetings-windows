from datetime import date
from types import SimpleNamespace

import pytest

wx = pytest.importorskip("wx")
from perspective_meetings import combined_backup, combined_backup_ui, folder_sync_journal
from perspective_meetings.calendar_store import CalendarStore
from perspective_meetings.combined_backup_ui import BackupOptionsDialog, RestoreOptionsDialog
from perspective_meetings.library import Library


def test_backup_options_require_dates_only_for_event_backups(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = BackupOptionsDialog(None)
    finished = []
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda message, *_args: messages.append(message))
    monkeypatch.setattr(dialog, "EndModal", finished.append)
    try:
        assert not dialog.first.IsEnabled()
        dialog.local_events.SetValue(True)
        dialog.on_event_option(None)
        assert dialog.first.IsEnabled()
        dialog.on_continue(None)
        assert not finished and "date range" in messages[-1]
        dialog.first.SetValue("2027-01-03")
        dialog.last.SetValue("2027-01-02")
        dialog.on_continue(None)
        assert not finished
        dialog.last.SetValue("2027-01-05")
        dialog.on_continue(None)
        assert finished == [wx.ID_OK]
        assert dialog.options["first"].isoformat() == "2027-01-03"
        assert dialog.options["last"].isoformat() == "2027-01-05"
        assert dialog.options["meetings"] and dialog.options["local_events"]
        assert not dialog.options["icloud_events"]
    finally:
        dialog.Destroy()
        del app


def test_restore_selection_excludes_unavailable_parts(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    dialog = RestoreOptionsDialog(None, meetings=True, local_events=False)
    finished = []
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda message, *_args: messages.append(message))
    monkeypatch.setattr(dialog, "EndModal", finished.append)
    try:
        assert not dialog.local_events.IsEnabled()
        dialog.on_continue(None)
        assert not finished and messages
        dialog.meetings.SetValue(True)
        dialog.on_continue(None)
        assert dialog.options == {"meetings": True, "local_events": False}
        assert finished == [wx.ID_OK]
    finally:
        dialog.Destroy()
        del app


def test_restore_options_warn_when_meeting_changes_can_sync():
    app = wx.GetApp() or wx.App(False)
    dialog = RestoreOptionsDialog(
        None, meetings=True, local_events=False, meetings_sync_configured=True,
    )
    try:
        labels = [
            " ".join(child.GetLabel().split()) for child in dialog.GetChildren()
            if isinstance(child, wx.StaticText)
        ]
        assert any("propagate to the shared folder" in label for label in labels)
    finally:
        dialog.Destroy()
        del app


def test_local_backup_and_restore_workflow(tmp_path, monkeypatch):
    database = tmp_path / "live.sqlite3"
    archive = tmp_path / "backup.zip"
    library = Library(database)
    calendar = CalendarStore(database)
    with library._write():
        folder_sync_journal.initialize(library._db, "4b5e3a9d-cbe0-4b6a-83e4-a08c84c06ea8",
                                       "32cfc0aa-0ef0-43bf-8f40-fab9c462b58c")
    library.add_meeting("Original", "https://example.test/meeting")
    calendar.add_event("Original event", "2026-12-12", "09:00", "10:00")
    calendar.close()
    options = {
        "meetings": True, "local_events": True, "icloud_events": False,
        "contacts": False, "first": date(2026, 12, 12), "last": date(2026, 12, 12),
    }

    class Dialog:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(archive)

    class Progress(Dialog):
        def __init__(self, _parent, operation, **_kwargs):
            self.operation = operation
            self.error = None
            self.result = None

        def ShowModal(self):
            try:
                self.result = self.operation(lambda: False)
            except Exception as exc:
                self.error = exc
                return wx.ID_CANCEL
            return wx.ID_OK

    class Panel:
        def __init__(self):
            self.discard_checks = 0
            self.refreshed = False

        def can_leave(self):
            self.discard_checks += 1
            return True

        def _clear_form(self):
            pass

        def refresh_agenda(self):
            self.refreshed = True

    panel = Panel()
    statuses, messages, reloads = [], [], []
    confirmation = [wx.NO]
    parent = SimpleNamespace(
        library=library, database_path=database, view_panels={"events": panel},
        SetStatusText=statuses.append, reload=lambda: reloads.append(True),
    )
    monkeypatch.setattr(combined_backup_ui, "BackupOptionsDialog",
                        lambda _parent: SimpleNamespaceContext(options))
    monkeypatch.setattr(combined_backup_ui, "RestoreOptionsDialog",
                        lambda _parent, **_kw: SimpleNamespaceContext(
                            {"meetings": True, "local_events": True}))
    monkeypatch.setattr(combined_backup_ui, "BackupProgressDialog", Progress)
    monkeypatch.setattr(wx, "FileDialog", lambda *_args, **_kw: Dialog())
    monkeypatch.setattr(wx, "MessageBox",
                        lambda message, *_args: messages.append(message) or confirmation[0])
    monkeypatch.setattr(combined_backup.icloud_calendar, "create_client",
                        lambda *_args: pytest.fail("Local operations must not contact iCloud"))
    try:
        combined_backup_ui.open_backup(parent)
        assert archive.exists() and "saved" in statuses[-1]
        library.add_meeting("Later", "https://example.test/later")
        calendar = CalendarStore(database)
        calendar.add_event("Later event", "2026-12-12", "11:00", "12:00")
        calendar.close()

        combined_backup_ui.open_restore(parent)
        assert panel.discard_checks == 0
        assert len(library.list_meetings()) == 2

        confirmation[0] = wx.YES
        combined_backup_ui.open_restore(parent)
        assert [meeting["name"] for meeting in library.list_meetings()] == ["Original"]
        calendar = CalendarStore(database)
        try:
            assert [event["title"] for event in calendar.list_events("2026-12-12")] == [
                "Original event"
            ]
        finally:
            calendar.close()
        assert panel.discard_checks == 1 and panel.refreshed and reloads == [True]
        assert any("iCloud was not changed" in message for message in messages)
        assert any("may later propagate to the shared folder" in message for message in messages)
    finally:
        library.close()


class SimpleNamespaceContext:
    def __init__(self, options):
        self.options = options

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def ShowModal(self):
        return wx.ID_OK
