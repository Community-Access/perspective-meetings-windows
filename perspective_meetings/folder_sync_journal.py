"""Transaction-bound operation journal for shared-folder meeting sync.

The caller owns the SQLite transaction. Nothing here publishes files, applies
remote changes, or enables synchronization in the user interface.
"""

import json
from uuid import uuid4

from .folder_sync_protocol import (
    FORMAT,
    PROTOCOL_VERSION,
    _uuid,
    decode_operation,
    revision_view,
)


def _transaction(db):
    if not db.in_transaction:
        raise RuntimeError("Meeting sync journal requires an active library transaction.")


def initialize(db, collection_id, device_id):
    """Create journal tables after explicit consent, within the caller's transaction."""
    _transaction(db)
    collection_id, device_id = _uuid(collection_id), _uuid(device_id)
    db.execute(
        "CREATE TABLE IF NOT EXISTS folder_sync_config "
        "(id INTEGER PRIMARY KEY CHECK(id=1), collection_id TEXT NOT NULL, device_id TEXT NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS folder_sync_operations "
        "(operation_id TEXT PRIMARY KEY, payload BLOB NOT NULL, "
        "pending INTEGER NOT NULL CHECK(pending IN (0,1)))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS folder_sync_applied "
        "(kind TEXT NOT NULL, record_id TEXT NOT NULL, revision TEXT NOT NULL, "
        "PRIMARY KEY(kind,record_id,revision))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS folder_sync_processed "
        "(operation_id TEXT PRIMARY KEY)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS folder_sync_adopted "
        "(kind TEXT NOT NULL, record_id TEXT NOT NULL, revision TEXT NOT NULL, "
        "PRIMARY KEY(kind,record_id))"
    )
    ensure_repairs(db)
    config = db.execute(
        "SELECT collection_id, device_id FROM folder_sync_config WHERE id=1"
    ).fetchone()
    if config is None:
        db.execute(
            "INSERT INTO folder_sync_config(id,collection_id,device_id) VALUES(1,?,?)",
            (collection_id, device_id),
        )
    elif tuple(config) != (collection_id, device_id):
        raise ValueError("A different meeting sync collection or device is already configured.")


def _config(db):
    row = db.execute(
        "SELECT collection_id, device_id FROM folder_sync_config WHERE id=1"
    ).fetchone()
    if row is None:
        raise ValueError("Meeting folder sync is not configured.")
    return tuple(row)


def configured(db):
    """Return whether this library has a configured sync journal."""
    table = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='folder_sync_config'"
    ).fetchone()
    if table is None:
        return False
    return db.execute("SELECT 1 FROM folder_sync_config WHERE id=1").fetchone() is not None


def ensure_repairs(db):
    """Create the local repair table used for shared values shown elsewhere.

    A repair row records that a received shared value could not be stored as-is
    (its folder was deleted, or concurrent moves formed a cycle). The native row
    then holds a deterministic projection (``native``) while ``shared`` keeps
    the unchanged shared value for sync comparisons and review.
    """
    db.execute(
        "CREATE TABLE IF NOT EXISTS folder_sync_repairs "
        "(kind TEXT NOT NULL, record_id TEXT NOT NULL, reason TEXT NOT NULL, "
        "native TEXT NOT NULL, shared TEXT NOT NULL, PRIMARY KEY(kind,record_id))"
    )


def _has_repairs(db):
    return has_table(db, "folder_sync_repairs")


def has_table(db, name):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def ensure_intents(db):
    """Create the device-local tables that remember review choices made on this PC.

    ``folder_sync_intents`` holds the value this PC chose for each record of a
    resolved review group and the record's heads just after that choice.
    ``folder_sync_notices`` holds a note when a later change from another device
    undid that choice (S11). Neither is ever synced or published.
    """
    db.execute(
        "CREATE TABLE IF NOT EXISTS folder_sync_intents "
        "(kind TEXT NOT NULL, record_id TEXT NOT NULL, chosen TEXT NOT NULL, "
        "baseline_heads TEXT NOT NULL, PRIMARY KEY(kind,record_id))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS folder_sync_notices "
        "(kind TEXT NOT NULL, record_id TEXT NOT NULL, chosen TEXT NOT NULL, "
        "current TEXT NOT NULL, head TEXT NOT NULL, PRIMARY KEY(kind,record_id))"
    )


def forget_intents(db, keys):
    """Drop remembered choices and notices for records edited on this PC."""
    keys = list(keys)
    if not keys:
        return
    for table in ("folder_sync_intents", "folder_sync_notices"):
        if has_table(db, table):
            db.executemany(f"DELETE FROM {table} WHERE kind=? AND record_id=?", keys)


def canonical(value):
    """Return a stable JSON text for comparing complete record values."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def folder_value(identifier, name, parent_id):
    identifier = _uuid(identifier)
    return {
        "id": identifier, "state": "active", "name": name,
        "parentID": _uuid(parent_id) if parent_id is not None else None,
    }


def meeting_value(identifier, name, url, folder_id, deleted):
    identifier = _uuid(identifier)
    deleted = bool(deleted)
    return {
        "id": identifier, "state": "trashed" if deleted else "active",
        "name": name, "link": url,
        "folderID": _uuid(folder_id) if folder_id is not None and not deleted else None,
    }


def repairs(db):
    """Return ``{(kind, id): (reason, native, shared)}`` with decoded values."""
    if not _has_repairs(db):
        return {}
    return {
        (row[0], row[1]): (row[2], json.loads(row[3]), json.loads(row[4]))
        for row in db.execute(
            "SELECT kind,record_id,reason,native,shared FROM folder_sync_repairs"
        )
    }


def _shared_view(db, values):
    """Replace still-projected native values with their unchanged shared values."""
    if not _has_repairs(db):
        return values
    for kind, identifier, native, shared in db.execute(
        "SELECT kind,record_id,native,shared FROM folder_sync_repairs"
    ):
        key = (kind, identifier)
        current = values.get(key)
        if current is not None and canonical(current) == native:
            values[key] = json.loads(shared)
    return values


def library_snapshot(db):
    """Capture complete syncable values in the caller's transaction.

    Records shown at a repaired location report their shared value, so a local
    projection is never mistaken for a local edit.
    """
    result = {}
    for row in db.execute("SELECT id,name,parent_id FROM folders"):
        value = folder_value(*row)
        result[("folder", value["id"])] = value
    for row in db.execute("SELECT id,name,url,folder_id,deleted FROM meetings"):
        value = meeting_value(*row)
        result[("meeting", value["id"])] = value
    return _shared_view(db, result)


def native_values(db, keys):
    """Return current native values for the given record keys (absent omitted)."""
    result = {}
    for kind, identifier in keys:
        if kind == "folder":
            row = db.execute(
                "SELECT id,name,parent_id FROM folders WHERE id=?", (identifier,)
            ).fetchone()
            if row is not None:
                result[(kind, identifier)] = folder_value(*row)
        else:
            row = db.execute(
                "SELECT id,name,url,folder_id,deleted FROM meetings WHERE id=?", (identifier,)
            ).fetchone()
            if row is not None:
                result[(kind, identifier)] = meeting_value(*row)
    return result


def record_values(db, keys):
    """Return shared-view values for only the given record keys."""
    keys = list(keys)
    values = native_values(db, keys)
    if not _has_repairs(db) or not values:
        return values
    for key, current in list(values.items()):
        row = db.execute(
            "SELECT native,shared FROM folder_sync_repairs WHERE kind=? AND record_id=?", key
        ).fetchone()
        if row is not None and canonical(current) == row[0]:
            values[key] = json.loads(row[1])
    return values


def _tracking_trigger(table, event, kind, row, values):
    # The outer statement's conflict policy (for example an upsert) overrides an
    # OR IGNORE clause inside a trigger, so skip already-touched records explicitly.
    return (
        f"CREATE TEMP TRIGGER IF NOT EXISTS folder_sync_{kind}_{event.lower()} "
        f"{'AFTER' if event == 'INSERT' else 'BEFORE'} {event} ON main.{table} "
        f"BEGIN INSERT INTO folder_sync_touched(kind,id,present,name,url,ref,deleted) "
        f"SELECT '{kind}',{row}.id,{values} WHERE NOT EXISTS (SELECT 1 FROM "
        f"folder_sync_touched WHERE kind='{kind}' AND id={row}.id); END"
    )


_TRACKING = (
    (
        "CREATE TEMP TABLE IF NOT EXISTS folder_sync_touched "
        "(kind TEXT NOT NULL, id TEXT NOT NULL, present INTEGER NOT NULL, name TEXT, "
        "url TEXT, ref TEXT, deleted INTEGER, PRIMARY KEY(kind,id))"
    ),
    _tracking_trigger("folders", "INSERT", "folder", "NEW", "0,NULL,NULL,NULL,NULL"),
    _tracking_trigger("folders", "UPDATE", "folder", "OLD", "1,OLD.name,NULL,OLD.parent_id,0"),
    _tracking_trigger("folders", "DELETE", "folder", "OLD", "1,OLD.name,NULL,OLD.parent_id,0"),
    _tracking_trigger("meetings", "INSERT", "meeting", "NEW", "0,NULL,NULL,NULL,NULL"),
    _tracking_trigger(
        "meetings", "UPDATE", "meeting", "OLD", "1,OLD.name,OLD.url,OLD.folder_id,OLD.deleted"
    ),
    _tracking_trigger(
        "meetings", "DELETE", "meeting", "OLD", "1,OLD.name,OLD.url,OLD.folder_id,OLD.deleted"
    ),
)


def install_change_tracking(db):
    """Record the first prior value of each touched record on this connection.

    The temporary table and triggers belong to this connection only and are
    never stored in the library file.
    """
    for statement in _TRACKING:
        db.execute(statement)


def reset_change_tracking(db):
    db.execute("DELETE FROM temp.folder_sync_touched")


def tracked_changes(db):
    """Return shared-view ``(before, after)`` values for records touched since reset."""
    rows = db.execute(
        "SELECT kind,id,present,name,url,ref,deleted FROM temp.folder_sync_touched"
    ).fetchall()
    if not rows:
        return {}, {}
    before = {}
    for kind, identifier, present, name, url, ref, deleted in rows:
        if not present:
            continue
        value = (folder_value(identifier, name, ref) if kind == "folder"
                 else meeting_value(identifier, name, url, ref, deleted))
        before[(kind, value["id"])] = value
    keys = [(kind, _uuid(identifier)) for kind, identifier, *_rest in rows]
    after = native_values(db, keys)
    return _shared_view(db, before), _shared_view(db, after)


def queue_library_changes(db, before, after):
    """Queue all local changes from one library transaction as one operation."""
    changes = []
    for kind, identifier in sorted(before.keys() | after.keys()):
        key = (kind, identifier)
        if before.get(key) == after.get(key):
            continue
        value = after.get(key)
        if value is None:
            value = {"id": identifier, "state": "deleted" if kind == "folder" else "purged"}
        changes.append({"kind": kind, "id": identifier, "value": value})
    if not changes:
        return None
    operation_id = queue(db, changes)
    # An edit on this PC replaces any earlier review choice for the record.
    forget_intents(db, [(change["kind"], change["id"]) for change in changes])
    if _has_repairs(db):
        # The local edit is now the shared head, so nothing is projected any more.
        db.executemany(
            "DELETE FROM folder_sync_repairs WHERE kind=? AND record_id=?",
            [(change["kind"], change["id"]) for change in changes],
        )
    return operation_id


def _operations(db, collection_id):
    rows = db.execute("SELECT payload FROM folder_sync_operations ORDER BY operation_id").fetchall()
    return [decode_operation(bytes(row[0]), collection_id) for row in rows]


def queue(db, changes):
    """Queue one atomic local operation in the caller's library transaction.

    Each input has ``kind``, ``id`` and complete ``value``. The journal
    derives base revisions; unresolved conflicts require explicit review.
    """
    _transaction(db)
    collection_id, device_id = _config(db)
    existing = _operations(db, collection_id)
    view = revision_view(existing)
    if not isinstance(changes, (list, tuple)) or not changes:
        raise ValueError("A meeting sync operation needs changes.")
    rows = []
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"kind", "id", "value"}:
            raise ValueError("Invalid local meeting sync change.")
        if change["kind"] not in ("meeting", "folder"):
            raise ValueError("Invalid local meeting sync record kind.")
        identifier = _uuid(change["id"])
        known_heads = view.heads.get((change["kind"], identifier), ())
        if len(known_heads) > 1:
            raise ValueError("Resolve the meeting sync conflict before saving this change.")
        bases = [
            row[0] for row in db.execute(
                "SELECT revision FROM folder_sync_applied WHERE kind=? AND record_id=?",
                (change["kind"], identifier),
            )
        ]
        rows.append({
            "kind": change["kind"], "id": identifier,
            "base": bases, "value": change["value"],
        })
    return _store_local_operation(db, collection_id, device_id, rows, existing)


def _store_local_operation(db, collection_id, device_id, rows, existing):
    return _store_local_operations(
        db, collection_id, device_id, [rows], existing
    )[0]


def _store_local_operations(db, collection_id, device_id, groups, existing):
    encoded = []
    operations = []
    for rows in groups:
        operation_id = str(uuid4())
        payload = json.dumps({
            "format": FORMAT, "protocolVersion": PROTOCOL_VERSION,
            "collectionID": collection_id, "operationID": operation_id,
            "deviceID": device_id, "changes": rows,
        }, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        operation = decode_operation(payload, collection_id)
        encoded.append((operation_id, payload))
        operations.append(operation)
    if not operations:
        return ()
    revision_view([*existing, *operations])
    db.execute(
        "INSERT INTO folder_sync_operations(operation_id,payload,pending) VALUES(?,?,1)",
        encoded[0],
    )
    db.executemany(
        "INSERT INTO folder_sync_operations(operation_id,payload,pending) VALUES(?,?,1)",
        encoded[1:],
    )
    db.executemany(
        "INSERT INTO folder_sync_processed(operation_id) VALUES(?)",
        [(operation_id,) for operation_id, _payload in encoded],
    )
    for operation in operations:
        for change in operation.changes:
            db.execute(
                "DELETE FROM folder_sync_applied WHERE kind=? AND record_id=?",
                (change.kind, change.identifier),
            )
            db.execute(
                "DELETE FROM folder_sync_adopted WHERE kind=? AND record_id=?",
                (change.kind, change.identifier),
            )
            db.execute(
                "INSERT INTO folder_sync_applied(kind,record_id,revision) VALUES(?,?,?)",
                (change.kind, change.identifier, operation.operation_id),
            )
    return tuple(operation_id for operation_id, _payload in encoded)


def adopt_initial(db, records=None):
    """Associate unchanged local records with their unique, equal shared heads.

    The caller must re-read/recheck its previewed values in the same transaction.
    This does not publish an operation or change the native record values.
    """
    _transaction(db)
    collection_id, _device_id = _config(db)
    operations = _operations(db, collection_id)
    view = revision_view(operations)
    by_id = {operation.operation_id: operation for operation in operations}
    pending_keys = {
        (change.kind, change.identifier)
        for operation_id in view.pending
        for change in by_id[operation_id].changes
    }
    if records is None:
        local = library_snapshot(db)
        records = []
        for key, heads in view.heads.items():
            if len(heads) != 1 or key in pending_keys:
                continue
            operation = by_id[heads[0]]
            change = next(
                item for item in operation.changes
                if (item.kind, item.identifier) == key
            )
            if local.get(key) == change.value:
                records.append({
                    "kind": key[0], "id": key[1], "value": change.value,
                })
        if not records:
            return 0
    if not isinstance(records, (list, tuple)) or not records:
        raise ValueError("Initial sync adoption needs records.")
    seen = set()
    for record in records:
        if not isinstance(record, dict) or set(record) != {"kind", "id", "value"}:
            raise ValueError("Invalid initial sync adoption record.")
        kind = record["kind"]
        if kind not in ("meeting", "folder"):
            raise ValueError("Invalid initial sync adoption record.")
        identifier = _uuid(record["id"])
        key = (kind, identifier)
        if key in seen:
            raise ValueError("Duplicate initial sync adoption record.")
        seen.add(key)
        if key in pending_keys:
            raise ValueError("A shared meeting revision is pending dependencies.")
        heads = view.heads.get(key, ())
        if len(heads) != 1:
            raise ValueError("Initial sync adoption requires one unconflicted shared head.")
        head = heads[0]
        operation = by_id[head]
        change = next(
            change for change in operation.changes
            if (change.kind, change.identifier) == key
        )
        if record["value"] != change.value:
            raise ValueError("The local record differs from the shared revision.")
        if kind == "folder":
            row = db.execute(
                "SELECT id,name,parent_id FROM folders WHERE id=?", (identifier,)
            ).fetchone()
            local = None if row is None else {
                "id": identifier, "state": "active", "name": row[1],
                "parentID": _uuid(row[2]) if row[2] is not None else None,
            }
        else:
            row = db.execute(
                "SELECT id,name,url,folder_id,deleted FROM meetings WHERE id=?",
                (identifier,),
            ).fetchone()
            local = None if row is None else {
                "id": identifier, "state": "trashed" if row[4] else "active",
                "name": row[1], "link": row[2],
                "folderID": _uuid(row[3]) if row[3] is not None and not row[4] else None,
            }
        if local != record["value"]:
            raise ValueError("The local record changed since the sync preview.")
        db.execute(
            "DELETE FROM folder_sync_applied WHERE kind=? AND record_id=?", key
        )
        db.execute(
            "INSERT INTO folder_sync_applied(kind,record_id,revision) VALUES(?,?,?)",
            (kind, identifier, head),
        )
        db.execute(
            "INSERT INTO folder_sync_adopted(kind,record_id,revision) VALUES(?,?,?) "
            "ON CONFLICT(kind,record_id) DO UPDATE SET revision=excluded.revision",
            (kind, identifier, head),
        )
    return len(seen)


def merge_initial(db, records=None):
    """Adopt equal heads and journal every other unrepresented local record."""
    _transaction(db)
    collection_id, device_id = _config(db)
    operations = _operations(db, collection_id)
    view = revision_view(operations)
    local = library_snapshot(db)
    pending_keys = {
        (change.kind, change.identifier)
        for operation_id in view.pending
        for change in next(op for op in operations if op.operation_id == operation_id).changes
    }
    by_id = {operation.operation_id: operation for operation in operations}
    adoption_records = {}
    for key, heads in view.heads.items():
        if len(heads) != 1 or key in pending_keys or key not in local:
            continue
        value = next(
            change.value for change in by_id[heads[0]].changes
            if (change.kind, change.identifier) == key
        )
        if local[key] == value:
            adoption_records[key] = {
                "kind": key[0], "id": key[1], "value": value,
            }
    if records is not None:
        if not isinstance(records, (list, tuple)):
            raise TypeError("Initial sync adoption records must be a sequence.")
        for record in records:
            if not isinstance(record, dict) or set(record) != {"kind", "id", "value"}:
                raise ValueError("Invalid initial sync adoption record.")
            if record["kind"] not in ("meeting", "folder"):
                raise ValueError("Invalid initial sync adoption record.")
            key = (record["kind"], _uuid(record["id"]))
            if key in adoption_records and adoption_records[key]["value"] != record["value"]:
                raise ValueError("Conflicting initial sync adoption values.")
            adoption_records[key] = record
    if adoption_records:
        adopt_initial(db, list(adoption_records.values()))

    local = library_snapshot(db)
    operations = _operations(db, collection_id)
    view = revision_view(operations)
    by_id = {operation.operation_id: operation for operation in operations}
    applied_values = {}
    for kind, identifier, revision in db.execute(
        "SELECT kind,record_id,revision FROM folder_sync_applied"
    ):
        operation = by_id.get(revision)
        if operation is None:
            raise ValueError("A local meeting sync association references missing history.")
        change = next(
            (item for item in operation.changes
             if (item.kind, item.identifier) == (kind, identifier)),
            None,
        )
        if change is None:
            raise ValueError("A local meeting sync association references another record.")
        applied_values.setdefault((kind, identifier), set()).add(
            json.dumps(change.value, ensure_ascii=False, sort_keys=True)
        )

    additions = []
    for key, value in local.items():
        if json.dumps(value, ensure_ascii=False, sort_keys=True) in applied_values.get(key, set()):
            continue
        additions.append({"kind": key[0], "id": key[1], "value": value})
    if not additions:
        return None

    groups = []
    for change in additions:
        identifier = _uuid(change["id"])
        bases = [
            row[0] for row in db.execute(
                "SELECT revision FROM folder_sync_applied WHERE kind=? AND record_id=?",
                (change["kind"], identifier),
            )
        ]
        row = {
            "kind": change["kind"], "id": identifier,
            "base": bases, "value": change["value"],
        }
        groups.append([row])
    return _store_local_operations(db, collection_id, device_id, groups, operations)


def adopted_ancestor_map(db, operations=None):
    """Map adopted revisions' ancestors to the final value they represent."""
    collection_id, _device_id = _config(db)
    if operations is None:
        operations = _operations(db, collection_id)
    by_id = {item.operation_id: item for item in operations}
    result = {}
    for kind, identifier, revision in db.execute(
        "SELECT kind,record_id,revision FROM folder_sync_adopted"
    ):
        key = (kind, identifier)
        head = by_id.get(revision)
        adopted_change = None if head is None else next(
            (item for item in head.changes
             if (item.kind, item.identifier) == key),
            None,
        )
        if adopted_change is None:
            continue
        seen = set()
        stack = [revision]
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            ancestor = by_id.get(current)
            if ancestor is None:
                continue
            change = next(
                (item for item in ancestor.changes
                 if (item.kind, item.identifier) == key),
                None,
            )
            if change is None:
                continue
            result.setdefault(current, {})[key] = adopted_change.value
            stack.extend(change.base)
    return result


def resolution_ancestor_map(operations, resolution_ids):
    """Map resolved record histories to the operation that supersedes them."""
    by_id = {operation.operation_id: operation for operation in operations}
    result = {}
    resolutions = set(resolution_ids)
    for operation in operations:
        if operation.operation_id not in resolutions:
            continue
        for change in operation.changes:
            key = (change.kind, change.identifier)
            seen = set()
            stack = list(change.base)
            while stack:
                current = stack.pop()
                if current in seen:
                    continue
                seen.add(current)
                ancestor = by_id.get(current)
                if ancestor is None:
                    continue
                ancestor_change = next(
                    (item for item in ancestor.changes
                     if (item.kind, item.identifier) == key),
                    None,
                )
                if ancestor_change is None:
                    continue
                result.setdefault(current, set()).add(key)
                stack.extend(ancestor_change.base)
    return result


def resolve(db, changes, expected_heads):
    """Queue an explicit resolution whose bases include every current conflict head."""
    _transaction(db)
    collection_id, device_id = _config(db)
    existing = _operations(db, collection_id)
    view = revision_view(existing)
    if not isinstance(changes, (list, tuple)) or not changes:
        raise ValueError("A meeting sync resolution needs changes.")
    if not isinstance(expected_heads, dict):
        raise TypeError("Expected meeting sync conflict heads are required.")
    rows = []
    seen = set()
    has_conflict = False
    pending_keys = {
        (change.kind, change.identifier)
        for operation_id in view.pending
        for change in next(
            op for op in existing if op.operation_id == operation_id
        ).changes
    }
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"kind", "id", "value"}:
            raise ValueError("Invalid meeting sync resolution change.")
        kind = change["kind"]
        if kind not in ("meeting", "folder"):
            raise ValueError("Invalid meeting sync record kind.")
        identifier = _uuid(change["id"])
        key = (kind, identifier)
        if key in seen:
            raise ValueError("Duplicate meeting sync resolution record.")
        seen.add(key)
        if key in pending_keys:
            raise ValueError("A meeting sync conflict has unresolved dependencies.")
        heads = tuple(view.heads.get(key, ()))
        supplied = expected_heads.get(key)
        if not isinstance(supplied, (list, tuple)):
            raise TypeError("Expected heads are required for every resolution record.")
        supplied_heads = tuple(_uuid(head) for head in supplied)
        if len(set(supplied_heads)) != len(supplied_heads) or set(supplied_heads) != set(heads):
            raise ValueError("The observed meeting sync conflict heads have changed.")
        has_conflict = has_conflict or len(heads) > 1
        rows.append({
            "kind": kind, "id": identifier, "base": list(heads), "value": change["value"],
        })
    if not has_conflict:
        raise ValueError("The meeting sync resolution does not include a conflict.")
    if set(expected_heads) != seen:
        raise ValueError("Resolution changes must cover expected heads exactly.")
    operation_id = _store_local_operation(db, collection_id, device_id, rows, existing)
    for change in rows:
        db.execute(
            "INSERT INTO folder_sync_adopted(kind,record_id,revision) VALUES(?,?,?)",
            (change["kind"], change["id"], operation_id),
        )
    return operation_id


def receive_many(db, payloads):
    """Validate a batch against the existing graph once, then store it atomically."""
    _transaction(db)
    collection_id, _device_id = _config(db)
    existing_ops = _operations(db, collection_id)
    existing_payloads = {
        row[0]: bytes(row[1])
        for row in db.execute(
            "SELECT operation_id,payload FROM folder_sync_operations"
        )
    }
    new_payloads = {}
    new_operations = {}
    for payload in payloads:
        operation = decode_operation(payload, collection_id)
        known = existing_payloads.get(operation.operation_id)
        if known is not None:
            if known != payload:
                raise ValueError("A meeting sync operation ID has conflicting content.")
            continue
        previous = new_payloads.get(operation.operation_id)
        if previous is not None:
            if previous != payload:
                raise ValueError("A meeting sync operation ID has conflicting content.")
            continue
        new_payloads[operation.operation_id] = payload
        new_operations[operation.operation_id] = operation
    if not new_operations:
        return 0
    revision_view([*existing_ops, *new_operations.values()])
    db.executemany(
        "INSERT INTO folder_sync_operations(operation_id,payload,pending) VALUES(?,?,0)",
        [
            (operation_id, new_payloads[operation_id])
            for operation_id in new_operations
        ],
    )
    return len(new_operations)


def receive(db, payload):
    """Remember one validated remote operation; application is a separate step."""
    return bool(receive_many(db, (payload,)))


def pending(db):
    """Return queued immutable operation IDs and bytes for a publishing worker."""
    _config(db)
    return tuple(
        (row[0], bytes(row[1])) for row in db.execute(
            "SELECT operation_id,payload FROM folder_sync_operations "
            "WHERE pending=1 ORDER BY rowid"
        )
    )


def mark_published(db, operation_id, payload):
    """Mark a verified exact local file as published, not as provider-uploaded."""
    _transaction(db)
    collection_id, _device_id = _config(db)
    operation = decode_operation(payload, collection_id)
    if operation.operation_id != _uuid(operation_id):
        raise ValueError("Published meeting sync operation ID does not match.")
    cursor = db.execute(
        "UPDATE folder_sync_operations SET pending=0 "
        "WHERE operation_id=? AND payload=? AND pending=1",
        (operation.operation_id, payload),
    )
    if cursor.rowcount != 1:
        raise ValueError("Published meeting sync operation is missing or changed.")


def view(db):
    """Return known causal heads without changing any meeting records."""
    collection_id, _device_id = _config(db)
    return revision_view(_operations(db, collection_id))


def conflict_groups(operations, state):
    """Group records with several heads as Review conflicts shows them.

    Records changed together in any operation belong to one group, so a
    resolution covers them all at once. Returns sorted lists of ``(kind, id)``
    keys, one per group that contains at least one record with several heads.
    """
    parents = {}

    def find(key):
        parents.setdefault(key, key)
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    for operation in operations:
        keys = [(change.kind, change.identifier) for change in operation.changes]
        if keys:
            root = find(keys[0])
            for key in keys[1:]:
                parents[find(key)] = root
    members = {}
    for key in list(parents):
        members.setdefault(find(key), set()).add(key)
    conflicting = {key for key, heads in state.heads.items() if len(heads) > 1}
    return sorted(sorted(keys) for keys in members.values() if keys & conflicting)


def conflict_counts(db):
    """Return ``(groups, records)`` with unresolved concurrent heads.

    ``groups`` is what people see and count in Review conflicts; ``records``
    is the number of individual records with more than one head.
    """
    collection_id, _device_id = _config(db)
    operations = _operations(db, collection_id)
    state = revision_view(operations)
    records = sum(len(heads) > 1 for heads in state.heads.values())
    if not records:
        return 0, 0
    return len(conflict_groups(operations, state)), records
