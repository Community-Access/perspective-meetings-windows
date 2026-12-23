"""Strict codec and causal ordering for the proposed shared-folder protocol.

This module does not publish files or modify a meeting library.
"""

import json
from collections import defaultdict, deque
from dataclasses import dataclass, field
from uuid import UUID

FORMAT = "perspective-meetings-sync"
PROTOCOL_VERSION = 1
MAX_FILE_BYTES = 10_000_000
MAX_CHANGES = 10_000


def _invalid(message="Invalid meeting sync data."):
    raise ValueError(message)


def _object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            _invalid("Duplicate field in meeting sync data.")
        value[key] = item
    return value


def _json(content):
    if not isinstance(content, bytes):
        _invalid()
    if len(content) > MAX_FILE_BYTES:
        _invalid("Meeting sync file is too large.")
    try:
        return json.loads(
            content.decode("utf-8"),
            object_pairs_hook=_object,
            parse_constant=lambda _value: _invalid(),
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("Meeting sync file is not valid UTF-8 JSON.") from error


def _fields(value, fields):
    if not isinstance(value, dict) or set(value) != set(fields):
        _invalid("Meeting sync fields are missing or unsupported.")


def _uuid(value):
    if not isinstance(value, str):
        _invalid("Invalid meeting sync identifier.")
    try:
        parsed = UUID(value)
    except ValueError as error:
        raise ValueError("Invalid meeting sync identifier.") from error
    if str(parsed) != value.lower():
        _invalid("Invalid meeting sync identifier.")
    return str(parsed)


def _text(value, *, required=False):
    if not isinstance(value, str) or (required and not value.strip()):
        _invalid("Invalid meeting sync text.")
    try:
        value.encode("utf-8")
    except UnicodeError as error:
        raise ValueError("Invalid meeting sync text.") from error
    return value


def _reference(value):
    return None if value is None else _uuid(value)


def _envelope(value, fields):
    _fields(value, fields)
    if value["format"] != FORMAT:
        _invalid("Unrecognized meeting sync format.")
    if type(value["protocolVersion"]) is not int or value["protocolVersion"] != PROTOCOL_VERSION:
        _invalid("Unsupported meeting sync version.")


def decode_collection(content):
    """Validate a collection marker and return its canonical UUID."""
    data = _json(content)
    _envelope(data, ("format", "protocolVersion", "collectionID"))
    return _uuid(data["collectionID"])


@dataclass(frozen=True)
class Change:
    kind: str
    identifier: str
    base: tuple[str, ...]
    value: dict = field(repr=False)


@dataclass(frozen=True)
class Operation:
    collection_id: str
    operation_id: str
    device_id: str
    changes: tuple[Change, ...]


def decode_operation(content, collection_id):
    """Validate an operation without changing the library or accepting unknown fields."""
    data = _json(content)
    _envelope(
        data, ("format", "protocolVersion", "collectionID", "operationID", "deviceID", "changes")
    )
    collection = _uuid(data["collectionID"])
    if collection != _uuid(collection_id):
        _invalid("Meeting sync collection does not match.")
    operation_id = _uuid(data["operationID"])
    device_id = _uuid(data["deviceID"])
    rows = data["changes"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CHANGES:
        _invalid("Invalid number of meeting sync changes.")
    changes = []
    seen = set()
    for row in rows:
        _fields(row, ("kind", "id", "base", "value"))
        kind = row["kind"]
        if kind not in ("meeting", "folder"):
            _invalid("Invalid meeting sync record kind.")
        identifier = _uuid(row["id"])
        key = (kind, identifier)
        if key in seen:
            _invalid("Duplicate meeting sync record.")
        seen.add(key)
        base = row["base"]
        if not isinstance(base, list) or len(base) > MAX_CHANGES:
            _invalid("Invalid meeting sync revisions.")
        base_ids = tuple(_uuid(revision) for revision in base)
        if len(set(base_ids)) != len(base_ids) or operation_id in base_ids:
            _invalid("Invalid meeting sync revisions.")
        value = row["value"]
        if not isinstance(value, dict):
            _invalid()
        state = value.get("state")
        if kind == "meeting" and state in ("active", "trashed"):
            _fields(value, ("id", "state", "name", "link", "folderID"))
            folder_id = _reference(value["folderID"])
            if state == "trashed" and folder_id is not None:
                _invalid("A trashed meeting cannot belong to a folder.")
            record = {
                "id": _uuid(value["id"]), "state": state,
                "name": _text(value["name"], required=True), "link": _text(value["link"]),
                "folderID": folder_id,
            }
        elif kind == "folder" and state == "active":
            _fields(value, ("id", "state", "name", "parentID"))
            record = {
                "id": _uuid(value["id"]), "state": state,
                "name": _text(value["name"], required=True),
                "parentID": _reference(value["parentID"]),
            }
        elif (kind, state) in (("meeting", "purged"), ("folder", "deleted")):
            _fields(value, ("id", "state"))
            record = {"id": _uuid(value["id"]), "state": state}
        else:
            _invalid("Invalid meeting sync lifecycle state.")
        if record["id"] != identifier:
            _invalid("Meeting sync record ID does not match.")
        changes.append(Change(kind, identifier, base_ids, record))
    return Operation(collection, operation_id, device_id, tuple(changes))


@dataclass(frozen=True)
class RevisionView:
    ordered: tuple[str, ...]
    pending: tuple[str, ...]
    heads: dict


def revision_view(operations):
    """Order known operations and identify pending dependencies and record heads.

    An operation is pending until all its base revisions are available; all of
    its changes are held together. Parent folder availability and native-store
    conflicts must be checked separately before applying anything.
    """
    by_id = {}
    for operation in operations:
        existing = by_id.get(operation.operation_id)
        if existing is not None and existing != operation:
            _invalid("A meeting sync operation ID has conflicting content.")
        by_id[operation.operation_id] = operation
    if len({operation.collection_id for operation in by_id.values()}) > 1:
        _invalid("Meeting sync collections do not match.")
    records = {
        op_id: {(change.kind, change.identifier) for change in operation.changes}
        for op_id, operation in by_id.items()
    }
    dependencies = {}
    children = defaultdict(set)
    missing = set()
    for op_id, operation in by_id.items():
        dependencies[op_id] = set()
        for change in operation.changes:
            for base in change.base:
                if base not in by_id:
                    missing.add(op_id)
                elif (change.kind, change.identifier) not in records[base]:
                    _invalid("A base revision refers to a different meeting sync record.")
                else:
                    dependencies[op_id].add(base)
                    children[base].add(op_id)
    indegree = {op_id: len(bases) for op_id, bases in dependencies.items()}
    queue = deque(sorted(op_id for op_id, degree in indegree.items() if not degree))
    traversal = []
    while queue:
        op_id = queue.popleft()
        traversal.append(op_id)
        for child in sorted(children[op_id]):
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    if len(traversal) != len(by_id):
        _invalid("Meeting sync revision history contains a cycle.")
    pending = set()
    heads = defaultdict(set)
    ordered = []
    for op_id in traversal:
        if op_id in missing or dependencies[op_id] & pending:
            pending.add(op_id)
            continue
        ordered.append(op_id)
        for change in by_id[op_id].changes:
            key = (change.kind, change.identifier)
            heads[key].difference_update(change.base)
            heads[key].add(op_id)
    return RevisionView(
        tuple(ordered), tuple(op_id for op_id in traversal if op_id in pending),
        {key: tuple(sorted(revisions)) for key, revisions in heads.items()},
    )
