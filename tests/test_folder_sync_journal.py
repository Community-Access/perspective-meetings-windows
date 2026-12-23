import json
from uuid import uuid4

import pytest

from perspective_meetings import folder_sync_journal as journal
from perspective_meetings.folder_sync_protocol import FORMAT, decode_operation
from perspective_meetings.library import Library


def meeting(identifier, name):
    return {
        "kind": "meeting", "id": identifier,
        "value": {
            "id": identifier, "state": "active", "name": name,
            "link": "https://example.org/meeting", "folderID": None,
        },
    }


def operation_payload(collection, device, operation_id, changes):
    rows = []
    for change in changes:
        row = dict(change)
        row.setdefault("base", [])
        rows.append(row)
    return json.dumps({
        "format": FORMAT, "protocolVersion": 1, "collectionID": collection,
        "operationID": operation_id, "deviceID": device, "changes": rows,
    }).encode("utf-8")


def test_local_edit_and_journal_commit_or_rollback_together(tmp_path):
    path = tmp_path / "library.db"
    library = Library(path)
    collection, device = str(uuid4()), str(uuid4())
    identifier = library.add_meeting("Original", "https://example.org/meeting")
    with library._write():
        journal.initialize(library._db, collection, device)
        first = journal.queue(library._db, [meeting(identifier, "Original")])
    with pytest.raises(ValueError, match="Invalid local"), library._write(sync=False):
        library._db.execute("UPDATE meetings SET name='Not saved' WHERE id=?", (identifier,))
        journal.queue(library._db, [{"bad": "change"}])
    assert library.list_meetings()[0]["name"] == "Original"
    assert [row[0] for row in journal.pending(library._db)] == [first]
    with library._write(sync=False):
        library._db.execute("UPDATE meetings SET name='Updated' WHERE id=?", (identifier,))
        second = journal.queue(library._db, [meeting(identifier, "Updated")])
    library.close()

    reopened = Library(path)
    try:
        rows = journal.pending(reopened._db)
        assert [row[0] for row in rows] == [first, second]
        assert decode_operation(rows[1][1], collection).changes[0].base == (first,)
        assert reopened.list_meetings()[0]["name"] == "Updated"
    finally:
        reopened.close()


def test_received_unapplied_edit_does_not_become_local_edit_base():
    library = Library(":memory:")
    collection, device, remote_device, identifier, remote_id = (str(uuid4()) for _ in range(5))
    try:
        with library._write():
            journal.initialize(library._db, collection, device)
            first = journal.queue(library._db, [meeting(identifier, "Original")])
        remote_change = meeting(identifier, "Remote")
        remote_change["base"] = [first]
        payload = json.dumps({
            "format": FORMAT, "protocolVersion": 1, "collectionID": collection,
            "operationID": remote_id, "deviceID": remote_device, "changes": [remote_change],
        }).encode("utf-8")
        with library._write():
            assert journal.receive(library._db, payload)
            assert not journal.receive(library._db, payload)
        with library._write():
            local = journal.queue(library._db, [meeting(identifier, "Local")])
        view = journal.view(library._db)
        assert set(view.heads[("meeting", identifier)]) == {remote_id, local}
        with pytest.raises(ValueError, match="conflict"), library._write():
            journal.queue(library._db, [meeting(identifier, "Another")])
    finally:
        library.close()


def test_publication_requires_exact_queued_bytes_and_explicit_transaction():
    library = Library(":memory:")
    collection, device, identifier = (str(uuid4()) for _ in range(3))
    try:
        with pytest.raises(RuntimeError, match="transaction"):
            journal.initialize(library._db, collection, device)
        with library._write():
            journal.initialize(library._db, collection, device)
            op_id = journal.queue(library._db, [meeting(identifier, "New")])
        payload = journal.pending(library._db)[0][1]
        with pytest.raises(ValueError, match="missing or changed"), library._write():
            journal.mark_published(library._db, op_id, payload + b" ")
        with library._write():
            journal.mark_published(library._db, op_id, payload)
        assert journal.pending(library._db) == ()
    finally:
        library.close()


def test_library_mutations_are_recorded_in_the_same_transaction():
    library = Library(":memory:")
    collection, device = str(uuid4()), str(uuid4())
    try:
        with library._write():
            journal.initialize(library._db, collection, device)
        folder = library.add_folder("Work")
        meeting_id = library.add_meeting("Standup", "https://example.org", folder)
        library.edit_meeting(meeting_id, "New title", "https://example.org", folder)
        library.delete_folder(folder)
        operations = [
            decode_operation(payload, collection) for _, payload in journal.pending(library._db)
        ]
        assert len(operations) == 4
        assert operations[2].changes[0].value["name"] == "New title"
        promoted = {(change.kind, change.identifier): change.value
                    for change in operations[3].changes}
        assert promoted[("folder", folder)]["state"] == "deleted"
        assert promoted[("meeting", meeting_id)]["folderID"] is None
        library.delete_meeting(meeting_id)
        assert decode_operation(journal.pending(library._db)[-1][1], collection).changes[0].value[
            "state"
        ] == "trashed"
    finally:
        library.close()


def test_failed_journal_write_rolls_back_library_change(monkeypatch):
    library = Library(":memory:")
    try:
        with library._write():
            journal.initialize(library._db, str(uuid4()), str(uuid4()))
        monkeypatch.setattr(journal, "queue_library_changes",
                            lambda *_args: (_ for _ in ()).throw(ValueError("journal failed")))
        with pytest.raises(ValueError, match="journal failed"):
            library.add_meeting("Not saved", "https://example.org")
        assert library.list_meetings() == []
    finally:
        library.close()


def test_outbox_notifier_runs_only_after_successful_local_commit(monkeypatch):
    library = Library(":memory:")
    calls = []
    try:
        with library._write():
            journal.initialize(library._db, str(uuid4()), str(uuid4()))
        library.set_outbox_change_notifier(
            lambda: calls.append((library._db.in_transaction, len(journal.pending(library._db))))
        )
        identifier = library.add_meeting("Saved", "https://example.org/meeting")
        assert calls == [(False, 1)]
        assert not library.outbox_notification_failed

        payload = journal.pending(library._db)[0][1]
        assert library.receive_sync_operations([payload]) == {"applied": 0, "pending": 0}
        assert calls == [(False, 1)]

        monkeypatch.setattr(
            journal, "queue_library_changes",
            lambda *_args: (_ for _ in ()).throw(ValueError("injected rollback")),
        )
        with pytest.raises(ValueError, match="injected rollback"):
            library.add_meeting("Not saved", "https://example.org/not-saved")
        assert calls == [(False, 1)]
        assert [item["id"] for item in library.list_meetings()] == [identifier]
    finally:
        library.close()


def test_outbox_notifier_failure_does_not_fail_committed_save(caplog):
    library = Library(":memory:")
    try:
        with library._write():
            journal.initialize(library._db, str(uuid4()), str(uuid4()))

        def fail_notification():
            raise RuntimeError("notification failed")

        library.set_outbox_change_notifier(fail_notification)
        identifier = library.add_meeting("Saved", "https://example.org/meeting")
        assert library.list_meetings()[0]["id"] == identifier
        assert len(journal.pending(library._db)) == 1
        assert library.outbox_notification_failed
        assert "Meeting sync save notification failed (RuntimeError)" in caplog.text
        library.set_outbox_change_notifier(None)
        assert not library.outbox_notification_failed
    finally:
        library.close()


def test_received_operations_apply_out_of_order_and_keep_concurrent_edits():
    left = Library(":memory:")
    right = Library(":memory:")
    collection = str(uuid4())
    try:
        for library in (left, right):
            with library._write():
                journal.initialize(library._db, collection, str(uuid4()))
        folder = left.add_folder("Work")
        meeting_id = left.add_meeting("Original", "https://example.org", folder)
        payloads = [payload for _, payload in journal.pending(left._db)]
        result = right.receive_sync_operations(reversed(payloads))
        assert result == {"applied": 2, "pending": 0}
        assert right.list_meetings()[0]["folder_id"] == folder
        left.edit_meeting(meeting_id, "Left", "https://example.org", folder)
        right.edit_meeting(meeting_id, "Right", "https://example.org", folder)
        remote_edit = journal.pending(left._db)[-1][1]
        result = right.receive_sync_operations([remote_edit])
        assert result["pending"] == 1
        assert right.list_meetings()[0]["name"] == "Right"
        assert len(journal.view(right._db).heads[("meeting", meeting_id)]) == 2
    finally:
        left.close()
        right.close()


def test_initial_adoption_preserves_equal_value_with_ancestor_history():
    remote = Library(":memory:")
    local = Library(":memory:")
    collection, remote_device, local_device, identifier = (str(uuid4()) for _ in range(4))
    try:
        for library, device in ((remote, remote_device), (local, local_device)):
            with library._write():
                journal.initialize(library._db, collection, device)
        with remote._write():
            first = journal.queue(remote._db, [meeting(identifier, "Earlier")])
        with remote._write():
            head = journal.queue(remote._db, [meeting(identifier, "Current")])
        with local._write(sync=False):
            local._db.execute(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,?,0)",
                (identifier, "Current", "https://example.org/meeting", None),
            )
        payloads = [payload for _, payload in journal.pending(remote._db)]
        assert local.receive_sync_operations(payloads) == {"applied": 0, "pending": 2}

        with local._write(sync=False):
            assert local.merge_sync_initial() == {"applied": 2, "pending": 0}
        assert local.list_meetings()[0]["name"] == "Current"
        assert {row[0] for row in local._db.execute(
            "SELECT operation_id FROM folder_sync_processed"
        )} >= {first, head}
        assert journal.pending(local._db) == ()
    finally:
        remote.close()
        local.close()


def test_initial_adoption_keeps_grouped_operation_atomic_for_other_records():
    remote = Library(":memory:")
    local = Library(":memory:")
    collection, remote_device, local_device, first_id, second_id = (
        str(uuid4()) for _ in range(5)
    )
    try:
        for library, device in ((remote, remote_device), (local, local_device)):
            with library._write():
                journal.initialize(library._db, collection, device)
        with remote._write():
            first = journal.queue(remote._db, [
                meeting(first_id, "Earlier"), meeting(second_id, "Grouped"),
            ])
        with remote._write():
            head = journal.queue(remote._db, [meeting(first_id, "Current")])
        with local._write(sync=False):
            local._db.execute(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,?,0)",
                (first_id, "Current", "https://example.org/meeting", None),
            )
        local.receive_sync_operations(payload for _, payload in journal.pending(remote._db))
        assert local.list_meetings() == [{
            "id": first_id, "name": "Current", "url": "https://example.org/meeting",
            "folder_id": None, "deleted": False,
        }]

        result = local.adopt_sync_initial([meeting(first_id, "Current")])
        assert result == {"applied": 2, "pending": 0}
        assert {item["id"]: item["name"] for item in local.list_meetings()} == {
            first_id: "Current", second_id: "Grouped",
        }
        grouped = decode_operation(journal.pending(remote._db)[0][1], collection)
        assert grouped.operation_id == first
        assert len(grouped.changes) == 2
        assert journal.view(local._db).heads[("meeting", first_id)] == (head,)
    finally:
        remote.close()
        local.close()


def test_adoption_rejects_stale_local_values_and_shared_conflicts():
    remote = Library(":memory:")
    local = Library(":memory:")
    collection, remote_device, local_device, identifier = (str(uuid4()) for _ in range(4))
    try:
        for library, device in ((remote, remote_device), (local, local_device)):
            with library._write():
                journal.initialize(library._db, collection, device)
        with remote._write():
            first = journal.queue(remote._db, [meeting(identifier, "Shared")])
        left = meeting(identifier, "Left")
        left["base"] = [first]
        right = meeting(identifier, "Right")
        right["base"] = [first]
        left_id, right_id = str(uuid4()), str(uuid4())
        payloads = [
            json.dumps({
                "format": FORMAT, "protocolVersion": 1, "collectionID": collection,
                "operationID": op_id, "deviceID": remote_device, "changes": [change],
            }).encode()
            for op_id, change in ((left_id, left), (right_id, right))
        ]
        with local._write(sync=False):
            local._db.execute(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,?,0)",
                (identifier, "Changed locally", "https://example.org/meeting", None),
            )
        local.receive_sync_operations([journal.pending(remote._db)[0][1], *payloads])
        with pytest.raises(ValueError, match="one unconflicted"):
            local.adopt_sync_initial([meeting(identifier, "Changed locally")])
        assert local.list_meetings()[0]["name"] == "Changed locally"
        assert len(journal.view(local._db).heads[("meeting", identifier)]) == 2
    finally:
        remote.close()
        local.close()


def test_initial_merge_publishes_local_values_and_keeps_same_id_conflict_explicit():
    remote = Library(":memory:")
    local = Library(":memory:")
    joining = Library(":memory:")
    collection, remote_device, local_device, joining_device, shared_id, local_id = (
        str(uuid4()) for _ in range(6)
    )
    try:
        for library, device in (
            (remote, remote_device), (local, local_device), (joining, joining_device),
        ):
            with library._write():
                journal.initialize(library._db, collection, device)
        with remote._write():
            journal.queue(remote._db, [meeting(shared_id, "Shared")])
        with local._write(sync=False):
            local._db.execute(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,?,0)",
                (shared_id, "Local version", "https://example.org/meeting", None),
            )
            local._db.execute(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,?,0)",
                (local_id, "Local only", "https://example.org/local", None),
            )
        remote_payload = journal.pending(remote._db)[0][1]
        local.receive_sync_operations([remote_payload])

        calls = []
        local.set_outbox_change_notifier(lambda: calls.append(local._db.in_transaction))
        with local._write(sync=False):
            result = local.merge_sync_initial()
        assert result["pending"] == 1
        assert calls == [False]
        local_operations = [
            decode_operation(payload, collection)
            for _, payload in journal.pending(local._db)
        ]
        assert len(local_operations) == 2
        assert {operation.changes[0].identifier for operation in local_operations} == {
            shared_id, local_id,
        }
        assert len(journal.view(local._db).heads[("meeting", shared_id)]) == 2
        local_only_operation = next(
            operation for operation in local_operations
            if operation.changes[0].identifier == local_id
        )
        assert journal.view(local._db).heads[("meeting", local_id)] == (
            local_only_operation.operation_id,
        )

        with local._write(sync=False):
            local.merge_sync_initial()
        assert len(journal.pending(local._db)) == 2
        assert calls == [False]

        payloads = [
            bytes(row[0]) for row in local._db.execute(
                "SELECT payload FROM folder_sync_operations"
            )
        ]
        assert joining.receive_sync_operations(payloads) == {
            "applied": 1, "pending": 2,
        }
        assert {item["id"]: item["name"] for item in joining.list_meetings()} == {
            local_id: "Local only",
        }
        assert len(journal.view(joining._db).heads[("meeting", shared_id)]) == 2
    finally:
        remote.close()
        local.close()
        joining.close()


def test_conflict_resolution_bases_all_observed_heads_and_is_atomic():
    left = Library(":memory:")
    right = Library(":memory:")
    joining = Library(":memory:")
    unknown = Library(":memory:")
    collection = str(uuid4())
    try:
        for library in (left, right, joining, unknown):
            with library._write():
                journal.initialize(library._db, collection, str(uuid4()))
        identifier = left.add_meeting("Original", "https://example.org/meeting")
        base_payload = journal.pending(left._db)[-1][1]
        right.receive_sync_operations([base_payload])
        left.edit_meeting(identifier, "Left", "https://example.org/meeting")
        right.edit_meeting(identifier, "Right", "https://example.org/meeting")
        remote_payload = journal.pending(left._db)[-1][1]
        right.receive_sync_operations([remote_payload])
        heads = journal.view(right._db).heads[("meeting", identifier)]
        assert len(heads) == 2
        before_ops = journal.pending(right._db)
        with pytest.raises(ValueError, match="heads have changed"):
            right.resolve_sync_conflicts(
                [meeting(identifier, "Resolved")],
                {("meeting", identifier): heads[:1]},
            )
        assert journal.pending(right._db) == before_ops
        assert right.list_meetings()[0]["name"] == "Right"

        notifications = []
        right.set_outbox_change_notifier(
            lambda: notifications.append(right._db.in_transaction)
        )
        op_id = right.resolve_sync_conflicts(
            [meeting(identifier, "Resolved")],
            {("meeting", identifier): heads},
        )
        assert notifications == [False]
        payload = next(payload for operation_id, payload in journal.pending(right._db)
                       if operation_id == op_id)
        operation = decode_operation(payload, collection)
        assert set(operation.changes[0].base) == set(heads)
        assert right.list_meetings()[0]["name"] == "Resolved"
        assert journal.view(right._db).heads[("meeting", identifier)] == (op_id,)

        all_payloads = [
            bytes(row[0]) for row in right._db.execute(
                "SELECT payload FROM folder_sync_operations"
            )
        ]
        assert left.receive_sync_operations(all_payloads) == {
            "applied": 2, "pending": 0,
        }
        assert left.list_meetings()[0]["name"] == "Resolved"
        assert joining.receive_sync_operations(all_payloads) == {
            "applied": 4, "pending": 0,
        }
        assert joining.list_meetings()[0]["name"] == "Resolved"
        with unknown._write(sync=False):
            unknown._db.execute(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,?,0)",
                (identifier, "Unrelated local value", "https://example.org/meeting", None),
            )
        result = unknown.receive_sync_operations(all_payloads)
        assert result["pending"] > 0
        assert unknown.list_meetings()[0]["name"] == "Unrelated local value"
    finally:
        left.close()
        right.close()
        joining.close()
        unknown.close()


def test_conflict_resolution_does_not_delete_children_on_invalid_folder_choice():
    left = Library(":memory:")
    right = Library(":memory:")
    collection = str(uuid4())
    try:
        for library in (left, right):
            with library._write():
                journal.initialize(library._db, collection, str(uuid4()))
        folder = left.add_folder("Work")
        meeting_id = left.add_meeting("Standup", "https://example.org/meeting", folder)
        right.receive_sync_operations([payload for _, payload in journal.pending(left._db)])
        left.edit_folder(folder, "Remote")
        right.edit_folder(folder, "Local")
        right.receive_sync_operations([journal.pending(left._db)[-1][1]])
        heads = journal.view(right._db).heads[("folder", folder)]
        before = (right.list_folders(), right.list_meetings())
        with pytest.raises(ValueError, match="invalid hierarchy"):
            right.resolve_sync_conflicts(
                [{"kind": "folder", "id": folder, "value": {"id": folder, "state": "deleted"}}],
                {("folder", folder): heads},
            )
        assert (right.list_folders(), right.list_meetings()) == before
        assert len(journal.view(right._db).heads[("folder", folder)]) == 2
        assert meeting_id == right.list_meetings()[0]["id"]
    finally:
        left.close()
        right.close()


def test_folder_delete_conflict_resolution_includes_promotions_atomically():
    left = Library(":memory:")
    right = Library(":memory:")
    joining = Library(":memory:")
    collection = str(uuid4())
    try:
        for library in (left, right, joining):
            with library._write():
                journal.initialize(library._db, collection, str(uuid4()))
        folder = left.add_folder("Work")
        meeting_id = left.add_meeting("Standup", "https://example.org/meeting", folder)
        right.receive_sync_operations([payload for _, payload in journal.pending(left._db)])
        left.delete_folder(folder)
        deletion_id, deletion_payload = journal.pending(left._db)[-1]
        right.edit_folder(folder, "Renamed")
        right.receive_sync_operations([deletion_payload])
        view = journal.view(right._db)
        folder_heads = view.heads[("folder", folder)]
        meeting_heads = view.heads[("meeting", meeting_id)]
        assert len(folder_heads) == 2
        assert meeting_heads == (deletion_id,)

        operation_id = right.resolve_sync_conflicts(
            [
                {"kind": "folder", "id": folder, "value": {"id": folder, "state": "deleted"}},
                {
                    "kind": "meeting", "id": meeting_id,
                    "value": {
                        "id": meeting_id, "state": "active", "name": "Standup",
                        "link": "https://example.org/meeting", "folderID": None,
                    },
                },
            ],
            {
                ("folder", folder): folder_heads,
                ("meeting", meeting_id): meeting_heads,
            },
        )
        resolution_payload = next(
            payload for op_id, payload in journal.pending(right._db)
            if op_id == operation_id
        )
        resolution = decode_operation(resolution_payload, collection)
        by_key = {(change.kind, change.identifier): change for change in resolution.changes}
        assert set(by_key[("folder", folder)].base) == set(folder_heads)
        assert by_key[("meeting", meeting_id)].base == (deletion_id,)
        assert right.list_folders() == []
        assert right.list_meetings()[0]["folder_id"] is None

        payloads = [
            bytes(row[0]) for row in right._db.execute(
                "SELECT payload FROM folder_sync_operations"
            )
        ]
        assert joining.receive_sync_operations(payloads) == {
            "applied": 5, "pending": 0,
        }
        assert joining.list_folders() == []
        assert joining.list_meetings()[0]["folder_id"] is None
    finally:
        left.close()
        right.close()
        joining.close()


def test_folder_delete_and_move_reconcile_atomically_without_losing_contents():
    left = Library(":memory:")
    right = Library(":memory:")
    collection = str(uuid4())
    try:
        for library in (left, right):
            with library._write():
                journal.initialize(library._db, collection, str(uuid4()))
        folder = left.add_folder("Work")
        child = left.add_folder("Child", folder)
        destination = left.add_folder("Destination")
        direct_meeting = left.add_meeting("Direct", "https://example.org/direct", folder)
        nested_meeting = left.add_meeting("Nested", "https://example.org/nested", child)
        right.receive_sync_operations([payload for _, payload in journal.pending(left._db)])

        left.delete_folder(folder)
        delete_payload = journal.pending(left._db)[-1][1]
        delete_operation = decode_operation(delete_payload, collection)
        assert {change.identifier for change in delete_operation.changes} == {
            folder, child, direct_meeting,
        }
        right._db.execute(
            "CREATE TRIGGER interrupt_folder_sync BEFORE UPDATE ON folders "
            "BEGIN SELECT RAISE(ABORT, 'interrupted'); END"
        )
        known_operations = right._db.execute(
            "SELECT COUNT(*) FROM folder_sync_operations"
        ).fetchone()[0]
        before = (right.list_folders(), right.list_meetings())
        with pytest.raises(ValueError):
            right.receive_sync_operations([delete_payload])
        assert (right.list_folders(), right.list_meetings()) == before
        assert right._db.execute(
            "SELECT COUNT(*) FROM folder_sync_operations"
        ).fetchone()[0] == known_operations
        right._db.execute("DROP TRIGGER interrupt_folder_sync")
        assert right.receive_sync_operations([delete_payload]) == {
            "applied": 1, "pending": 0,
        }
        folders = {item["id"]: item for item in right.list_folders()}
        meetings = {item["id"]: item for item in right.list_meetings()}
        assert folder not in folders
        assert folders[child]["parent_id"] is None
        assert meetings[direct_meeting]["folder_id"] is None
        assert meetings[nested_meeting]["folder_id"] == child

        left.edit_folder(child, "Child", destination)
        move_payload = journal.pending(left._db)[-1][1]
        assert right.receive_sync_operations([move_payload]) == {
            "applied": 1, "pending": 0,
        }
        folders = {item["id"]: item for item in right.list_folders()}
        assert folders[child]["parent_id"] == destination
        assert nested_meeting in {item["id"] for item in right.list_meetings()}
    finally:
        left.close()
        right.close()


def test_batch_receive_retains_missing_dependencies_then_applies_out_of_order():
    library = Library(":memory:")
    collection, device, remote_device, identifier, base_id, child_id = (
        str(uuid4()) for _ in range(6)
    )
    try:
        with library._write():
            journal.initialize(library._db, collection, device)
        base_change = meeting(identifier, "Base")
        child_change = meeting(identifier, "Child")
        child_change["base"] = [base_id]
        child = operation_payload(collection, remote_device, child_id, [child_change])
        base = operation_payload(collection, remote_device, base_id, [base_change])

        assert library.receive_sync_operations([child, child]) == {
            "applied": 0, "pending": 1,
        }
        assert library.list_meetings() == []
        assert library.receive_sync_operations([base]) == {"applied": 2, "pending": 0}
        assert library.list_meetings()[0]["name"] == "Child"
        assert len(journal.view(library._db).ordered) == 2
    finally:
        library.close()


def test_batch_receive_rolls_back_valid_item_when_graph_is_malformed():
    library = Library(":memory:")
    collection, device, remote_device, identifier, one, two, independent = (
        str(uuid4()) for _ in range(7)
    )
    try:
        with library._write():
            journal.initialize(library._db, collection, device)
        first = meeting(identifier, "Cycle one")
        second = meeting(identifier, "Cycle two")
        first["base"] = [two]
        second["base"] = [one]
        valid = operation_payload(
            collection, remote_device, independent,
            [meeting(str(uuid4()), "Independent")],
        )
        with pytest.raises(ValueError, match="cycle"):
            library.receive_sync_operations([
                valid,
                operation_payload(collection, remote_device, one, [first]),
                operation_payload(collection, remote_device, two, [second]),
            ])
        assert library.list_meetings() == []
        assert library._db.execute(
            "SELECT COUNT(*) FROM folder_sync_operations"
        ).fetchone()[0] == 0
    finally:
        library.close()


def test_restore_synced_backup_queues_one_atomic_snapshot_without_importing_history(tmp_path):
    source = Library(tmp_path / "source.sqlite")
    destination = Library(tmp_path / "destination.sqlite")
    unsynced_destination = Library(":memory:")
    collection, source_device, destination_collection, destination_device = (
        str(uuid4()) for _ in range(4)
    )
    backup = tmp_path / "synced-backup.sqlite"
    try:
        with source._write():
            journal.initialize(source._db, collection, source_device)
        source_folder = source.add_folder("Restored")
        active_id = source.add_meeting(
            "Active", "https://example.org/active", source_folder
        )
        trashed_id = source.add_meeting(
            "Trash", "https://example.org/trash", source_folder
        )
        source.delete_meeting(trashed_id)
        source_operation_ids = {
            row[0] for row in source._db.execute(
                "SELECT operation_id FROM folder_sync_operations"
            )
        }
        source_snapshot = journal.library_snapshot(source._db)
        source.backup(backup)

        with destination._write():
            journal.initialize(destination._db, destination_collection, destination_device)
        old_folder = destination.add_folder("Old")
        old_meeting = destination.add_meeting(
            "Old", "https://example.org/old", old_folder
        )
        destination_operations = {
            row[0] for row in destination._db.execute(
                "SELECT operation_id FROM folder_sync_operations"
            )
        }
        previous_pending = journal.pending(destination._db)
        destination.restore_backup(backup)

        assert journal.library_snapshot(destination._db) == source_snapshot
        assert destination.list_meetings(True) == [
            {
                "id": active_id, "name": "Active", "url": "https://example.org/active",
                "folder_id": source_folder, "deleted": False,
            },
            {
                "id": trashed_id, "name": "Trash", "url": "https://example.org/trash",
                "folder_id": source_folder, "deleted": True,
            },
        ]
        assert tuple(journal._config(destination._db)) == (
            destination_collection, destination_device,
        )
        current_operations = {
            row[0] for row in destination._db.execute(
                "SELECT operation_id FROM folder_sync_operations"
            )
        }
        assert current_operations - destination_operations
        assert not current_operations & source_operation_ids
        pending = journal.pending(destination._db)
        assert len(pending) == len(previous_pending) + 1
        restore_operation = decode_operation(pending[-1][1], destination_collection)
        assert len(restore_operation.changes) == 5
        restore_values = {
            (change.kind, change.identifier): change.value
            for change in restore_operation.changes
        }
        assert restore_values[("folder", old_folder)]["state"] == "deleted"
        assert restore_values[("meeting", old_meeting)]["state"] == "purged"

        unsynced_destination.add_meeting(
            "Keep until restore", "https://example.org/before"
        )
        unsynced_destination.restore_backup(backup)
        assert journal.library_snapshot(unsynced_destination._db) == source_snapshot
        assert not journal.configured(unsynced_destination._db)
    finally:
        source.close()
        destination.close()
        unsynced_destination.close()


def test_restore_unsynced_backup_into_synced_library_keeps_local_journal(tmp_path):
    source = Library(tmp_path / "plain-source.sqlite")
    destination = Library(tmp_path / "sync-destination.sqlite")
    backup = tmp_path / "plain-backup.sqlite"
    collection, device = str(uuid4()), str(uuid4())
    try:
        source_folder = source.add_folder("Imported")
        source.add_meeting("Imported", "https://example.org/imported", source_folder)
        source_snapshot = journal.library_snapshot(source._db)
        source.backup(backup)
        assert not journal.configured(source._db)

        with destination._write():
            journal.initialize(destination._db, collection, device)
        old_id = destination.add_meeting("Local", "https://example.org/local")
        old_operations = {
            row[0] for row in destination._db.execute(
                "SELECT operation_id FROM folder_sync_operations"
            )
        }
        destination.restore_backup(backup)

        assert journal.library_snapshot(destination._db) == source_snapshot
        assert tuple(journal._config(destination._db)) == (collection, device)
        operations = journal._operations(destination._db, collection)
        assert len(operations) == len(old_operations) + 1
        restore = next(operation for operation in operations
                       if operation.operation_id not in old_operations)
        assert len(restore.changes) == 3
        assert any(
            change.kind == "meeting" and change.identifier == old_id
            and change.value["state"] == "purged"
            for change in restore.changes
        )
    finally:
        source.close()
        destination.close()


def test_restore_rejects_conflicted_ids_and_rolls_back_without_changes(tmp_path):
    library = Library(tmp_path / "live.sqlite")
    source = Library(tmp_path / "source.sqlite")
    collection, device, remote_device, identifier = (str(uuid4()) for _ in range(4))
    backup = tmp_path / "backup.sqlite"
    try:
        with library._write():
            journal.initialize(library._db, collection, device)
        identifier = library.add_meeting("Base", "https://example.org/base")
        base_id = journal.pending(library._db)[-1][0]
        with source._write(sync=False):
            source._db.execute(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,?,0)",
                (identifier, "Backup", "https://example.org/backup", None),
            )
        source.backup(backup)

        branches = []
        for name in ("Remote A", "Remote B"):
            change = meeting(identifier, name)
            change["base"] = [base_id]
            branches.append(operation_payload(
                collection, remote_device, str(uuid4()), [change]
            ))
        assert library.receive_sync_operations(branches)["pending"] == 2
        before_snapshot = journal.library_snapshot(library._db)
        before_payloads = tuple(
            (row[0], bytes(row[1])) for row in library._db.execute(
                "SELECT operation_id,payload FROM folder_sync_operations ORDER BY operation_id"
            )
        )

        with pytest.raises(ValueError, match="Resolve the meeting sync conflict"):
            library.restore_backup(backup)
        assert journal.library_snapshot(library._db) == before_snapshot
        assert tuple(
            (row[0], bytes(row[1])) for row in library._db.execute(
                "SELECT operation_id,payload FROM folder_sync_operations ORDER BY operation_id"
            )
        ) == before_payloads
    finally:
        library.close()
        source.close()


def test_restore_sql_failure_rolls_back_native_data_and_sync_outbox(tmp_path):
    library = Library(tmp_path / "live.sqlite")
    source = Library(tmp_path / "source.sqlite")
    collection, device = str(uuid4()), str(uuid4())
    backup = tmp_path / "backup.sqlite"
    try:
        with library._write():
            journal.initialize(library._db, collection, device)
        original_folder = library.add_folder("Original")
        library.add_meeting("Original", "https://example.org/original", original_folder)
        with source._write(sync=False):
            folder_id = str(uuid4())
            source._db.execute(
                "INSERT INTO folders(id,name,name_key,parent_id) VALUES(?,?,?,NULL)",
                (folder_id, "Restored", "restored"),
            )
            source._db.execute(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,?,0)",
                (str(uuid4()), "Restored", "https://example.org/restored", folder_id),
            )
        source.backup(backup)
        before_snapshot = journal.library_snapshot(library._db)
        before_pending = journal.pending(library._db)
        library._db.execute(
            "CREATE TRIGGER fail_restore_insert BEFORE INSERT ON meetings "
            "BEGIN SELECT RAISE(ABORT, 'injected restore failure'); END"
        )

        with pytest.raises(ValueError, match="could not be accessed or saved"):
            library.restore_backup(backup)
        assert journal.library_snapshot(library._db) == before_snapshot
        assert journal.pending(library._db) == before_pending
        assert library.list_folders()[0]["id"] == original_folder
    finally:
        library.close()
        source.close()


def test_restore_rejects_invalid_foreign_keys_before_modifying_destination(tmp_path):
    source = Library(tmp_path / "invalid-source.sqlite")
    destination = Library(tmp_path / "destination.sqlite")
    backup = tmp_path / "invalid-backup.sqlite"
    try:
        destination.add_meeting("Keep", "https://example.org/keep")
        before = journal.library_snapshot(destination._db)
        source._db.execute("PRAGMA foreign_keys=OFF")
        with source._write(sync=False):
            source._db.execute(
                "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES(?,?,?,?,0)",
                (str(uuid4()), "Broken", "https://example.org/broken", str(uuid4())),
            )
        source.backup(backup)

        with pytest.raises(ValueError, match="invalid folder references"):
            destination.restore_backup(backup)
        assert journal.library_snapshot(destination._db) == before
    finally:
        source.close()
        destination.close()
