import threading
import time
from uuid import uuid4

import pytest
import wx

from perspective_meetings import folder_sync_group_conflicts as groups
from perspective_meetings import folder_sync_service as service
from perspective_meetings import folder_sync_setup as setup
from perspective_meetings import folder_sync_ui as ui
from perspective_meetings.folder_sync_config import (
    FolderSyncConfig,
    load_config,
    save_config,
)
from perspective_meetings.folder_sync_preview import SetupPreview
from perspective_meetings.library import Library


@pytest.fixture
def parent():
    app = wx.GetApp() or wx.App(False)
    window = wx.Frame(None)
    yield window
    window.Destroy()
    app.ProcessPendingEvents()


@pytest.fixture(autouse=True)
def quiet_screen_reader(monkeypatch):
    """Never speak test statuses through a running NVDA/JAWS/Narrator."""
    from perspective_meetings import speech
    monkeypatch.setattr(speech, "_speak_direct", lambda _text: False)
    monkeypatch.setattr(speech, "_speak_narrator", lambda _window, _text: False)


def drain_until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        wx.GetApp().Yield()
        time.sleep(0.01)
    assert predicate()


def dialog_text(dialog):
    """Every string a screen reader could reach in the dialog."""
    texts = [dialog.GetTitle()]
    for window in dialog.GetChildren():
        texts.append(window.GetLabel())
        if isinstance(window, wx.TextCtrl):
            texts.append(window.GetValue())
        elif isinstance(window, (wx.Choice, wx.ListBox)):
            texts.extend(window.GetStrings())
        elif isinstance(window, wx.ListCtrl):
            texts.extend(window.GetItemText(i) for i in range(window.GetItemCount()))
        texts.append(window.GetHelpText())
    return "\n".join(texts)


def preview():
    return SetupPreview(None, 1, 2, 3, 4, 5, 6, 7, 8, 9, 0, {}, {})


def record(kind, identifier):
    return groups.GroupRecord(
        kind, identifier, ("head1", "head2"),
        (groups.GroupOption("Version one", {"name": "First", "link": "https://private.test/a"}),
         groups.GroupOption("Version two", {"name": "Second"})),
    )


def test_native_preview_confirmation_cancel_and_connect(parent, tmp_path, monkeypatch):
    folder = tmp_path / "shared"
    folder.mkdir()
    db = tmp_path / "library.db"
    library = Library(db)
    library.add_meeting("Private", "https://example.test/secret")
    library.close()
    changes = []
    dialog = ui.FolderSyncDialog(parent, db, tmp_path / "settings.json", lambda: changes.append(1))
    confirmation = []
    monkeypatch.setattr(wx, "MessageBox", lambda message, *args: confirmation.append(message) or wx.NO)
    try:
        dialog.folder.ChangeValue(str(folder))
        dialog.on_inspect(None)
        drain_until(lambda: dialog.preview is not None)
        assert dialog.connect_button.IsEnabled()
        assert "Local meetings: 1" in dialog.preview_text.GetValue()
        assert dialog.status.GetValue().startswith(
            "Preview complete for currently available files."
        )
        dialog.on_connect(None)
        assert "Restoring a backup replaces the local library" in confirmation[0]
        assert "changes can propagate" in confirmation[0]
        assert "Backup links are private and unencrypted" in confirmation[0]
        assert "does not replace a backup" in confirmation[0]
        assert "connecting will create one" in confirmation[0]
        assert "Provider downloads can add more shared changes later" in confirmation[0]
        assert not list(folder.iterdir())
        assert not (tmp_path / "settings.json").exists()
        assert changes == []

        monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
        dialog.interval.SetValue(17)
        dialog.on_connect(None)
        assert not dialog.choose.IsEnabled()
        drain_until(lambda: not dialog._busy)
        assert load_config(tmp_path / "settings.json").interval_minutes == 17
        assert changes == [1]
    finally:
        dialog.Destroy()


def test_interval_pause_disconnect_preserve_folder_and_notify(parent, tmp_path, monkeypatch):
    folder = str(tmp_path / "shared")
    config_path = tmp_path / "sync.json"
    config = FolderSyncConfig(folder, str(uuid4()))
    save_config(config_path, config)
    changed = []
    dialog = ui.FolderSyncDialog(parent, tmp_path / "db", config_path, lambda: changed.append(1))
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    try:
        assert not dialog.choose.IsEnabled()
        drain_until(lambda: dialog.conflict_count == 0 and not dialog._busy)
        assert not dialog.review_button.IsEnabled()
        dialog.interval.SetValue(1440)
        dialog.on_save_interval(None)
        drain_until(lambda: not dialog._busy)
        assert load_config(config_path).interval_minutes == 1440
        dialog.on_pause(None)
        drain_until(lambda: not dialog._busy)
        assert load_config(config_path).paused
        dialog.on_pause(None)
        drain_until(lambda: not dialog._busy)
        assert not load_config(config_path).paused
        dialog.on_disconnect(None)
        drain_until(lambda: not dialog._busy)
        saved = load_config(config_path)
        assert not saved.connected
        assert saved.folder == folder
        assert saved.collection_id == config.collection_id
        assert dialog.choose.IsEnabled()
        assert len(changed) == 4
    finally:
        dialog.Destroy()


def test_preview_is_read_only_and_result_discarded_after_close(parent, tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    main_thread = threading.get_ident()
    threads = []

    def inspect(*args):
        threads.append(threading.get_ident())
        started.set()
        release.wait(5)
        return preview()

    monkeypatch.setattr(setup, "inspect", inspect)
    changes = []
    dialog = ui.FolderSyncDialog(parent, tmp_path / "db", tmp_path / "config", lambda: changes.append(1))
    dialog.folder.ChangeValue(str(tmp_path))
    dialog.on_inspect(None)
    assert started.wait(5)
    future = dialog._future
    dialog.Destroy()
    wx.GetApp().ProcessPendingEvents()
    release.set()
    future.result(timeout=5)
    wx.GetApp().Yield()
    assert dialog._closed
    assert changes == []
    assert threads[0] != main_thread


def test_connected_disallows_previewing_another_folder(parent, tmp_path, monkeypatch):
    config_path = tmp_path / "sync.json"
    save_config(config_path, FolderSyncConfig(str(tmp_path / "old"), str(uuid4())))
    calls = []
    monkeypatch.setattr(setup, "inspect", lambda *args: calls.append(args))
    dialog = ui.FolderSyncDialog(parent, tmp_path / "db", config_path, lambda: None)
    try:
        dialog.folder.ChangeValue(str(tmp_path / "new"))
        dialog.on_inspect(None)
        dialog.on_connect(None)
        assert calls == []
    finally:
        dialog.Destroy()


def test_group_requires_every_choice_and_resolves_whole_group(parent, tmp_path, monkeypatch):
    group = groups.ConflictGroup((record("folder", "folder-id"), record("meeting", "meeting-id")))
    calls = []
    changed = []
    ui_thread = threading.get_ident()
    monkeypatch.setattr(groups, "resolve_group",
                        lambda db, item, selections: calls.append(
                            (db, item, selections, threading.get_ident())))
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = ui.ConflictGroupsDialog(parent, tmp_path / "db", (group,),
                                     lambda: changed.append(threading.get_ident()))
    monkeypatch.setattr(dialog, "EndModal", lambda result: None)
    try:
        dialog.group_choice.SetSelection(0)
        dialog.on_group(None)
        dialog.records.SetSelection(0)
        dialog.on_record(None)
        assert dialog.options.GetSelection() == wx.NOT_FOUND
        dialog.options.SetSelection(1)
        dialog.on_option(None)
        assert not dialog.resolve.IsEnabled()
        dialog.on_resolve(None)
        assert not calls
        dialog.records.SetSelection(1)
        dialog.on_record(None)
        dialog.options.SetSelection(0)
        dialog.on_option(None)
        assert "private.test" not in dialog_text(dialog)
        assert dialog.resolve.IsEnabled()
        dialog.on_resolve(None)
        drain_until(lambda: bool(changed))
        assert calls[0][:3] == (
            tmp_path / "db", group, {("folder", "folder-id"): 1, ("meeting", "meeting-id"): 0}
        )
        assert calls[0][3] != ui_thread
        assert changed == [ui_thread]
    finally:
        dialog.Destroy()


def test_blocked_group_displays_reason_without_partial_resolution(parent, tmp_path, monkeypatch):
    group = groups.ConflictGroup((record("meeting", "id"),), "Waiting for missing history.")
    calls = []
    monkeypatch.setattr(groups, "resolve_group", lambda *args: calls.append(args))
    dialog = ui.ConflictGroupsDialog(parent, tmp_path / "db", (group,), lambda: None)
    try:
        dialog.group_choice.SetSelection(0)
        dialog.on_group(None)
        assert dialog.blocked.GetValue() == "Waiting for missing history."
        dialog.records.SetSelection(0)
        dialog.on_record(None)
        dialog.options.SetSelection(0)
        dialog.on_option(None)
        assert "private.test" not in dialog_text(dialog)
        assert dialog.selections == {}
        assert not dialog.resolve.IsEnabled()
        dialog.on_resolve(None)
        assert calls == []
    finally:
        dialog.Destroy()


def test_cancel_confirmation_does_not_resolve(parent, tmp_path, monkeypatch):
    group = groups.ConflictGroup((record("meeting", "id"),))
    calls = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.NO)
    monkeypatch.setattr(groups, "resolve_group", lambda *args: calls.append(args))
    dialog = ui.ConflictGroupsDialog(parent, tmp_path / "db", (group,), lambda: None)
    try:
        dialog.group_choice.SetSelection(0)
        dialog.on_group(None)
        dialog.records.SetSelection(0)
        dialog.on_record(None)
        dialog.options.SetSelection(0)
        dialog.on_option(None)
        dialog.on_resolve(None)
        assert not calls
        assert not dialog._writing
    finally:
        dialog.Destroy()


def test_config_save_error_preserves_previous_state(parent, tmp_path, monkeypatch):
    config_path = tmp_path / "sync.json"
    config = FolderSyncConfig(str(tmp_path / "folder"), str(uuid4()))
    save_config(config_path, config)
    changed = []
    dialog = ui.FolderSyncDialog(parent, tmp_path / "db", config_path, lambda: changed.append(1))
    monkeypatch.setattr(ui, "save_config", lambda *args: (_ for _ in ()).throw(OSError("disk full")))
    try:
        dialog.on_pause(None)
        drain_until(lambda: not dialog._busy)
        assert load_config(config_path) == config
        assert dialog.config == config
        assert "not saved" in dialog.status.GetValue()
        assert not changed
    finally:
        dialog.Destroy()


def test_confirmed_connect_cannot_be_cancelled_mid_write(parent, tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    config = FolderSyncConfig(str(tmp_path), str(uuid4()))
    notified = []

    def connect(*args, **kwargs):
        started.set()
        release.wait(5)
        return config

    monkeypatch.setattr(setup, "connect", connect)
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = ui.FolderSyncDialog(parent, tmp_path / "db", tmp_path / "config",
                                 lambda: notified.append(threading.get_ident()))

    class CloseEvent:
        vetoed = False

        def CanVeto(self):
            return True

        def Veto(self):
            self.vetoed = True

    try:
        dialog.folder.ChangeValue(str(tmp_path))
        dialog.preview = preview()
        dialog.preview_folder = str(tmp_path)
        dialog.on_connect(None)
        assert started.wait(5)
        event = CloseEvent()
        dialog._on_close(event)
        dialog._on_cancel(None)
        assert event.vetoed
        assert not dialog._closed
        assert not dialog.FindWindow(wx.ID_CANCEL).IsEnabled()
        release.set()
        drain_until(lambda: bool(notified))
        assert notified == [threading.get_ident()]
    finally:
        release.set()
        dialog.Destroy()


def test_real_group_review_resolves_related_records(parent, tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    shared.mkdir()
    first, second = tmp_path / "first.db", tmp_path / "second.db"
    library = Library(first)
    folder_id = library.add_folder("Original")
    library.add_meeting("Meeting", "https://example.test/private", folder_id)
    library.close()
    setup.connect(first, tmp_path / "first.json", shared, setup.inspect(first, shared))
    library = Library(first)
    service.sync_once(library, shared)
    library.close()
    library = Library(second)
    library.close()
    setup.connect(second, tmp_path / "second.json", shared, setup.inspect(second, shared))
    left, right = Library(first), Library(second)
    left.delete_folder(folder_id)
    right.edit_folder(folder_id, "Renamed")
    service.sync_once(left, shared)
    service.sync_once(right, shared)
    left.close()
    right.close()
    group, = groups.read_groups(second)
    changed = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = ui.ConflictGroupsDialog(parent, second, (group,), lambda: changed.append(1))
    monkeypatch.setattr(dialog, "EndModal", lambda result: None)
    try:
        dialog.group_choice.SetSelection(0)
        dialog.on_group(None)
        for index, item in enumerate(group.records):
            dialog.records.SetSelection(index)
            dialog.on_record(None)
            if item.kind == "folder":
                option = next(i for i, value in enumerate(item.options)
                              if value.value.get("name") == "Renamed")
            else:
                option = next(i for i, value in enumerate(item.options)
                              if value.value.get("folderID") == folder_id)
            dialog.options.SetSelection(option)
            dialog.on_option(None)
        dialog.on_resolve(None)
        drain_until(lambda: bool(changed))
        assert groups.read_groups(second) == ()
        library = Library(second)
        try:
            assert library.list_folders()[0]["name"] == "Renamed"
            assert library.list_meetings()[0]["folder_id"] == folder_id
        finally:
            library.close()
    finally:
        dialog.Destroy()


def test_review_summary_counts_conflicts_and_folder_changes():
    conflict = groups.ConflictGroup((record("meeting", "a"),))
    repair = groups.ConflictGroup((record("folder", "b"),), "", "Explained.", True)
    assert ui.review_summary((repair,)) == "1 folder change needs review."
    assert ui.review_summary((conflict, repair, repair)) == (
        "1 conflict group needs review. 2 folder changes need review."
    )
    notice = groups.ConflictGroup((record("meeting", "c"),), "", "Undone.", True, notice=True)
    assert ui.review_summary((repair, notice)) == (
        "1 folder change needs review. 1 sync notice needs review."
    )


def test_folder_change_review_restores_deleted_folder_from_dialog(parent, tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    shared.mkdir()
    first, second = tmp_path / "first.db", tmp_path / "second.db"
    for database, config in ((first, "first.json"), (second, "second.json")):
        Library(database).close()
        setup.connect(database, tmp_path / config, shared, setup.inspect(database, shared))
    left, right = Library(first), Library(second)
    try:
        folder_id = left.add_folder("Work")
        service.sync_once(left, shared)
        service.sync_once(right, shared)
        left.delete_folder(folder_id)
        right.add_meeting("Added offline", "https://example.test/private", folder_id)
        service.sync_once(left, shared)
        assert service.sync_once(right, shared)["blocked"] == 1
        assert service.sync_once(left, shared)["blocked"] == 1
        # Both devices show the meeting at the deleted folder's parent.
        assert left.list_meetings()[0]["folder_id"] is None
        assert right.list_meetings()[0]["folder_id"] is None
    finally:
        left.close()
        right.close()
    group, = groups.read_groups(second)
    assert group.repair and "deleted" in group.description
    assert "private" not in repr(group)
    changed = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = ui.ConflictGroupsDialog(parent, second, (group,), lambda: changed.append(1))
    monkeypatch.setattr(dialog, "EndModal", lambda result: None)
    try:
        assert dialog.group_choice.GetString(0) == (
            "Folder 'Work': deleted on one device while another added items (1 of 1)")
        # The rule "restore the folder and put its items back" is preselected only.
        assert "restore the deleted folder" in dialog.recommendation.GetValue()
        assert dialog.resolve.IsEnabled() and not changed
        dialog.group_choice.SetSelection(0)
        dialog.on_group(None)
        assert "deleted" in dialog.blocked.GetValue()
        assert sorted(dialog.records.GetStrings()) == [
            'Deleted folder "Work"', 'Meeting "Added offline"',
        ]
        for index, item in enumerate(group.records):
            dialog.records.SetSelection(index)
            dialog.on_record(None)
            prefix = "Restore" if item.kind == "folder" else "Put back"
            dialog.options.SetSelection(next(
                i for i, option in enumerate(item.options) if option.label.startswith(prefix)
            ))
            dialog.on_option(None)
        dialog.on_resolve(None)
        drain_until(lambda: bool(changed))
        assert groups.read_groups(second) == ()
        library = Library(second)
        try:
            assert library.list_folders()[0]["name"] == "Work"
            assert library.list_meetings()[0]["folder_id"] == folder_id
            assert service.sync_once(library, shared)["blocked"] == 0
        finally:
            library.close()
        library = Library(first)
        try:
            assert service.sync_once(library, shared)["blocked"] == 0
            assert library.list_meetings()[0]["folder_id"] == folder_id
        finally:
            library.close()
    finally:
        dialog.Destroy()


def _choose(dialog, record_index, option_index):
    dialog.records.SetSelection(record_index)
    dialog.on_record(None)
    dialog.options.SetSelection(option_index)
    dialog.on_option(None)


def test_switching_groups_keeps_chosen_versions_and_speaks_progress(parent, tmp_path,
                                                                     monkeypatch):
    spoken = []
    monkeypatch.setattr(ui, "announce", lambda text, *_a, **_k: spoken.append(text))
    first = groups.ConflictGroup((record("folder", "a"), record("meeting", "b")))
    second = groups.ConflictGroup((record("meeting", "c"),), "", "Moved into a deleted folder.",
                                  True)
    dialog = ui.ConflictGroupsDialog(parent, tmp_path / "db", (first, second), lambda: None)
    try:
        _choose(dialog, 0, 1)
        assert spoken[-1] == "Selected 1 of 2 records."
        _choose(dialog, 0, 0)  # changing a version doesn't change the count: no speech
        assert spoken.count("Selected 1 of 2 records.") == 1
        _choose(dialog, 1, 0)
        assert spoken[-1] == "Selected 2 of 2 records." and dialog.resolve.IsEnabled()
        # Arrowing the group choice only previews; nothing is reset.
        dialog.group_commit._keyboard = True
        monkeypatch.setattr(dialog.group_choice, "HasFocus", lambda: True)
        dialog.group_choice.SetSelection(1)
        event = wx.CommandEvent(wx.wxEVT_CHOICE, dialog.group_choice.GetId())
        event.SetEventObject(dialog.group_choice)
        dialog.group_choice.GetEventHandler().ProcessEvent(event)
        assert dialog.group is first and len(dialog.selections) == 2
        assert "press Enter or Tab to apply" in dialog.status.GetValue()
        # Applying the other group shows its details in a focusable read-only box.
        dialog.group_commit.apply()
        assert dialog.group is second and dialog.selections == {}
        assert dialog.blocked.GetValue() == "Moved into a deleted folder."
        assert dialog.blocked.IsEnabled() and dialog.blocked.AcceptsFocus()
        assert not dialog.resolve.IsEnabled()
        # Coming back restores every chosen version.
        dialog.group_choice.SetSelection(0)
        dialog.group_commit.apply()
        assert dialog.group is first
        assert dialog.selections == {("folder", "a"): 0, ("meeting", "b"): 0}
        assert dialog.resolve.IsEnabled()
        assert dialog.status.GetValue() == (
            "Group 1 of 2, 2 records, no recommendation. Selected 2 of 2 records.")
        dialog.records.SetSelection(0)
        dialog.on_record(None)
        assert dialog.options.GetSelection() == 0
    finally:
        dialog.Destroy()


def test_failed_resolution_moves_focus_reenables_and_announces(parent, tmp_path, monkeypatch):
    spoken = []
    monkeypatch.setattr(ui, "announce", lambda text, *_a, **_k: spoken.append(text))
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)

    def fail(*_args):
        raise OSError("database is locked")

    monkeypatch.setattr(groups, "resolve_group", fail)
    group = groups.ConflictGroup((record("meeting", "id"),))
    dialog = ui.ConflictGroupsDialog(parent, tmp_path / "db", (group,), lambda: None)
    try:
        dialog.Show()
        _choose(dialog, 0, 0)
        focused = []
        original = wx.Window.SetFocus

        def spy(window):
            focused.append((window, window.IsEnabled()))
            original(window)

        monkeypatch.setattr(wx.Window, "SetFocus", spy)
        dialog.on_resolve(None)
        # Status is focused (while Resolve is still enabled) before Resolve is disabled.
        assert focused and focused[0][0] is dialog.status
        assert not dialog.resolve.IsEnabled()
        assert dialog.status.GetValue() == "Resolving the entire group…"
        cancel = dialog.FindWindow(wx.ID_CANCEL)
        drain_until(lambda: not dialog._writing and spoken)
        assert focused[-1] == (cancel, True)
        assert cancel.IsEnabled() and dialog.records.IsEnabled()
        assert dialog.group_choice.IsEnabled() and dialog.options.IsEnabled()
        assert not dialog.resolve.IsEnabled()
        assert "database is locked" in dialog.status.GetValue()
        assert spoken[-1].startswith("Resolution failed.")
        assert "database is locked" not in spoken[-1]
    finally:
        dialog.Destroy()


def _edited_on_both(tmp_path):
    """Device two sees a meeting renamed on both devices, plus a trash-vs-edit one."""
    shared = tmp_path / "shared"
    shared.mkdir()
    first, second = tmp_path / "first.db", tmp_path / "second.db"
    for database, config in ((first, "first.json"), (second, "second.json")):
        Library(database).close()
        setup.connect(database, tmp_path / config, shared, setup.inspect(database, shared))
    left, right = Library(first), Library(second)
    try:
        folder = left.add_folder("Work")
        budget = left.add_meeting("Budget review", "https://zoom.us/j/1?pwd=SECRET", folder)
        standup = left.add_meeting("Standup", "https://zoom.us/j/2?pwd=SECRET", folder)
        service.sync_once(left, shared)
        service.sync_once(right, shared)
        left.edit_meeting(budget, "Budget review", "https://zoom.us/j/1?pwd=OTHER", folder)
        right.edit_meeting(budget, "Budget meeting", "https://zoom.us/j/1?pwd=SECRET", folder)
        left.delete_meeting(standup)
        right.edit_meeting(standup, "Daily standup", "https://zoom.us/j/2?pwd=SECRET", folder)
        service.sync_once(left, shared)
        service.sync_once(right, shared)
    finally:
        left.close()
        right.close()
    return second, groups.read_groups(second)


def test_dialog_shows_differences_and_recommendation_without_private_data(
        parent, tmp_path, monkeypatch):
    spoken = []
    monkeypatch.setattr(ui, "announce", lambda text, *_a, **_k: spoken.append(text))
    database, found = _edited_on_both(tmp_path)
    found = tuple(sorted(found, key=lambda group: group.title))
    dialog = ui.ConflictGroupsDialog(parent, database, found, lambda: None)
    try:
        assert dialog.group_choice.GetStrings() == [
            "Meeting 'Budget meeting': edited on both devices (1 of 2)",
            "Meeting 'Daily standup': edited on one device, moved to Trash on another (2 of 2)",
        ]
        assert spoken[-1] == "Group 1 of 2, 1 record, no recommendation."
        assert dialog.differences.GetWindowStyle() & wx.LC_NO_HEADER
        lines = [dialog.differences.GetItemText(i)
                 for i in range(dialog.differences.GetItemCount())]
        assert lines == [
            "Name: this PC 'Budget meeting', other device 'Budget review'",
            "Link: different (hidden)",
            "Folder: same (Work)",
            "State: same (active)",
        ]
        assert dialog.recommendation.GetValue() == (
            "No recommendation: both versions are complete.")
        assert dialog.options.GetSelection() == wx.NOT_FOUND
        assert not dialog.resolve.IsEnabled()
        # Next group keeps going without resolving and speaks the group summary.
        dialog.on_next_group(None)
        assert spoken[-1] == "Group 2 of 2, 1 record, recommendation available."
        assert dialog.options.GetStrings() == [
            "This PC: 'Daily standup', in 'Work' (Recommended)",
            "Other device: 'Standup', in Trash",
        ]
        assert dialog.options.GetSelection() == 0
        assert dialog.recommendation.GetValue().startswith("Recommended: keep the edited")
        assert dialog.resolve.IsEnabled()
        text = dialog_text(dialog)
        for private in ("SECRET", "OTHER", "pwd", "zoom", "{", '"link"'):
            assert private not in text
        # The old full-value box is gone.
        assert not hasattr(dialog, "value")
    finally:
        dialog.Destroy()


def test_recommendation_is_preselected_but_only_applied_after_confirmation(
        parent, tmp_path, monkeypatch):
    database, found = _edited_on_both(tmp_path)
    trash = next(group for group in found if group.recommendation)
    asked = []
    calls = []
    original = groups.resolve_group
    monkeypatch.setattr(groups, "resolve_group",
                        lambda *args: calls.append(args) or original(*args))
    monkeypatch.setattr(wx, "MessageBox", lambda message, *args: asked.append(message) or wx.NO)
    dialog = ui.ConflictGroupsDialog(parent, database, (trash,), lambda: None)
    monkeypatch.setattr(dialog, "EndModal", lambda result: None)
    try:
        assert dialog.selections == dict(trash.recommendation)
        assert calls == [] and groups.read_groups(database)  # nothing applied yet
        dialog.on_resolve(None)
        assert calls == []
        assert ("Meeting 'Daily standup': This PC: 'Daily standup', in 'Work' (Recommended)"
                in asked[0])
        assert "SECRET" not in asked[0] and "zoom" not in asked[0]
        monkeypatch.setattr(wx, "MessageBox", lambda message, *args: wx.YES)
        dialog.on_resolve(None)
        drain_until(lambda: dialog.remaining is not None)
        assert len(calls) == 1
        assert dialog.remaining == 1  # the other group is still waiting
    finally:
        dialog.Destroy()


def test_resolving_one_group_moves_to_the_next(parent, tmp_path, monkeypatch):
    spoken = []
    monkeypatch.setattr(ui, "announce", lambda text, *_a, **_k: spoken.append(text))
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    database, found = _edited_on_both(tmp_path)
    found = tuple(sorted(found, key=lambda group: not group.recommendation))
    changed = []
    dialog = ui.ConflictGroupsDialog(parent, database, found, lambda: changed.append(1))
    ended = []
    monkeypatch.setattr(dialog, "EndModal", ended.append)
    try:
        dialog.on_resolve(None)
        drain_until(lambda: dialog.remaining is not None)
        assert changed == [1] and not ended
        assert dialog.group_choice.GetCount() == 1
        assert spoken[-1] == ("Group resolved. 1 group remains. "
                              "Group 1 of 1, 1 record, no recommendation.")
        assert dialog.group_choice.IsEnabled() and not dialog.next_group.IsEnabled()
        _choose(dialog, 0, 0)
        dialog.on_resolve(None)
        drain_until(lambda: bool(ended))
        assert ended == [wx.ID_OK] and dialog.remaining == 0
        # The opener speaks it after the dialog closes, so focus changes can't cut it off.
        assert dialog.closing_message == "Group resolved. No more sync items need review."
        assert "No more sync items" not in " ".join(spoken)
    finally:
        dialog.Destroy()


def test_close_stays_enabled_while_rereading_after_resolution(parent, tmp_path, monkeypatch):
    from concurrent.futures import Future

    database, found = _edited_on_both(tmp_path)
    dialog = ui.ConflictGroupsDialog(parent, database, found, lambda: None)
    try:
        assert dialog.GetTitle() == "Review Sync Conflicts"
        dialog._enable_controls(False)  # as while the resolution was being written
        submitted = []
        monkeypatch.setattr(dialog, "_submit",
                            lambda _op, _done, writing=False: submitted.append(writing))
        done = Future()
        done.set_result(None)
        dialog._resolve_done(done)
        # The re-read is not a write: Close (and so Escape) stays available.
        assert submitted == [False]
        assert dialog.FindWindow(wx.ID_CANCEL).IsEnabled()
    finally:
        dialog.Destroy()


def test_blocked_group_version_choice_is_reset_and_explained(parent, monkeypatch):
    spoken = []
    monkeypatch.setattr(ui, "announce", lambda text, *_a, **_k: spoken.append(text))
    value = {"id": "f", "state": "active", "name": "Work", "parentID": None}
    record = groups.GroupRecord("folder", "f", ("h1", "h2"), (
        groups.GroupOption("This PC: 'Work'", value, "this PC"),
        groups.GroupOption("Other device: 'Jobs'", dict(value, name="Jobs"), "other device"),
    ), label="Folder 'Work'")
    blocked = groups.ConflictGroup((record,), blocked_reason="Blocked: history is incomplete.")
    dialog = ui.ConflictGroupsDialog(parent, "unused.db", (blocked,), lambda: None)
    try:
        assert dialog.options.GetSelection() == wx.NOT_FOUND
        dialog.options.SetSelection(1)
        dialog.on_option(None)
        assert dialog.options.GetSelection() == wx.NOT_FOUND
        assert dialog.selections == {} and not dialog.resolve.IsEnabled()
        assert spoken[-1] == "This group is blocked; it can't be resolved."
    finally:
        dialog.Destroy()


def test_redact_hides_links_and_passcodes_in_every_dialog_text(parent, monkeypatch):
    spoken, asked = [], []
    monkeypatch.setattr(ui, "announce", lambda text, *_a, **_k: spoken.append(text))
    monkeypatch.setattr(wx, "MessageBox", lambda message, *args: asked.append(message) or wx.NO)
    name = "Standup https://zoom.us/j/8123456789?pwd=SECRET Passcode: 424242"
    value = {"id": "m", "state": "active", "name": name, "link": "", "folderID": None}
    record = groups.GroupRecord("meeting", "m", ("h1", "h2"), (
        groups.GroupOption(f"This PC: '{name}'", value, "this PC"),
        groups.GroupOption(f"Other device: '{name} 2'", dict(value, name=name + " 2"),
                           "other device"),
    ), label=f"Meeting '{name}'", differences=(f"Name: this PC '{name}', other device "
                                               f"'{name} 2'",))
    group = groups.ConflictGroup(
        (record,), title=f"Meeting '{name}': edited on both devices",
        description=f"'{name}' was edited on both devices.",
        recommendation=((("meeting", "m"), 0),),
        recommendation_reason=f"Recommended: keep '{name}'.")
    dialog = ui.ConflictGroupsDialog(parent, "unused.db", (group,), lambda: None)
    try:
        dialog.on_resolve(None)
        text = "\n".join([dialog_text(dialog), *asked, *spoken])
        for private in ("SECRET", "424242", "zoom", "8123456789", "pwd"):
            assert private not in text
        assert "Standup [address hidden] Passcode: [hidden]" in dialog.group_choice.GetString(0)
        assert asked and "Standup [address hidden]" in asked[0]
    finally:
        dialog.Destroy()
    assert ui.redact("Meeting ID 812 3456 7890\nwww.example.org/x pin 1234") == (
        "Meeting ID [hidden]\n[address hidden] pin [hidden]")


def test_stale_group_fails_with_the_existing_message(parent, tmp_path, monkeypatch):
    database, found = _edited_on_both(tmp_path)
    group = next(group for group in found if group.recommendation)
    groups.resolve_group(database, group, dict(group.recommendation))  # resolved elsewhere
    monkeypatch.setattr(wx, "MessageBox", lambda *args: wx.YES)
    dialog = ui.ConflictGroupsDialog(parent, database, (group,), lambda: None)
    try:
        dialog.on_resolve(None)
        drain_until(lambda: not dialog._writing)
        assert "heads have changed" in dialog.status.GetValue()
        assert not dialog.resolve.IsEnabled()
    finally:
        dialog.Destroy()


def test_copy_difference_line_with_control_c(parent, tmp_path, monkeypatch):
    copied = []

    class Clipboard:
        def Open(self):
            return True

        def SetData(self, data):
            copied.append(data.GetText())

        def Close(self):
            pass

    monkeypatch.setattr(wx, "TheClipboard", Clipboard())
    spoken = []
    monkeypatch.setattr(ui, "announce", lambda text, *_a, **_k: spoken.append(text))
    database, found = _edited_on_both(tmp_path)
    dialog = ui.ConflictGroupsDialog(parent, database, found, lambda: None)
    try:
        dialog.differences.SetItemState(1, wx.LIST_STATE_SELECTED, wx.LIST_STATE_SELECTED)
        dialog.differences.SetItemState(0, 0, wx.LIST_STATE_SELECTED)

        class Key:
            def GetKeyCode(self):
                return ord("C")

            def ControlDown(self):
                return True

            def AltDown(self):
                return False

            def ShiftDown(self):
                return False

            def Skip(self):
                raise AssertionError("Ctrl+C must be handled")

        dialog._on_differences_key(Key())
        assert copied == [dialog.differences.GetItemText(1)]
        assert spoken[-1] == "Copied."
    finally:
        dialog.Destroy()


def test_when_sync_finds_conflicts_setting_is_saved(parent, tmp_path):
    folder = str(tmp_path / "shared")
    config_path = tmp_path / "sync.json"
    save_config(config_path, FolderSyncConfig(folder, str(uuid4())))
    assert "open_review" not in config_path.read_text(encoding="utf-8")
    dialog = ui.FolderSyncDialog(parent, tmp_path / "db", config_path, lambda: None)
    try:
        drain_until(lambda: not dialog._busy)
        assert dialog.review_mode.GetStrings() == ["Open review automatically", "Just tell me"]
        assert dialog.review_mode.GetSelection() == 0
        dialog.review_mode.SetSelection(1)
        dialog.review_mode_commit.apply()
        drain_until(lambda: not dialog._busy)
        assert load_config(config_path).open_review is False
        assert "Control+Shift+R" in dialog.status.GetValue()
        dialog.review_mode.SetSelection(0)
        dialog.review_mode_commit.apply()
        drain_until(lambda: not dialog._busy)
        assert load_config(config_path).open_review is True
        # The default is not written, so earlier versions still read the file.
        assert "open_review" not in config_path.read_text(encoding="utf-8")
    finally:
        dialog.Destroy()
