import json
from uuid import uuid4

import pytest

from perspective_meetings.folder_sync_protocol import (
    FORMAT,
    MAX_FILE_BYTES,
    decode_collection,
    decode_operation,
    revision_view,
)


def encoded(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def change(identifier, *, kind="meeting", base=(), name="Standup", link="invalid legacy link"):
    value = {"id": identifier, "state": "active", "name": name}
    if kind == "meeting":
        value.update(link=link, folderID=None)
    else:
        value["parentID"] = None
    return {"kind": kind, "id": identifier, "base": list(base), "value": value}


def operation(collection, identifier, changes, device=None):
    return {
        "format": FORMAT,
        "protocolVersion": 1,
        "collectionID": collection,
        "operationID": identifier,
        "deviceID": device or str(uuid4()),
        "changes": changes,
    }


def test_codec_preserves_full_link_and_canonicalizes_identifiers():
    collection, op_id, item, folder = (str(uuid4()) for _ in range(4))
    marker = {"format": FORMAT, "protocolVersion": 1, "collectionID": collection.upper()}
    assert decode_collection(encoded(marker)) == collection
    row = change(item.upper(), name="Café", link="invalid legacy link")
    row["value"]["folderID"] = folder.upper()
    parsed = decode_operation(encoded(operation(collection, op_id, [row])), collection)
    assert parsed.changes[0].identifier == item
    assert parsed.changes[0].value == {
        "id": item, "state": "active", "name": "Café",
        "link": "invalid legacy link", "folderID": folder,
    }


def test_rejects_malformed_unknown_and_unsafe_records():
    collection, op_id, item = (str(uuid4()) for _ in range(3))
    original = operation(collection, op_id, [change(item)])
    for edit in (
        lambda value: value.update(protocolVersion=True),
        lambda value: value.update(protocolVersion=2),
        lambda value: value.update(unexpected=True),
        lambda value: value["changes"].append(value["changes"][0]),
        lambda value: value["changes"][0]["base"].append(op_id),
        lambda value: value["changes"][0]["value"].update(id=str(uuid4())),
        lambda value: value["changes"][0]["value"].update(state="trashed", folderID=item),
    ):
        data = json.loads(json.dumps(original))
        edit(data)
        with pytest.raises(ValueError):
            decode_operation(encoded(data), collection)
    with pytest.raises(ValueError, match="Duplicate field"):
        decode_collection(b'{"format":"x","format":"y"}')
    with pytest.raises(ValueError, match="too large"):
        decode_collection(b" " * (MAX_FILE_BYTES + 1))
    with pytest.raises(ValueError, match="collection"):
        decode_operation(encoded(original), str(uuid4()))


def test_revisions_resolve_out_of_order_and_keep_all_conflict_heads():
    collection, item, root, left, right, merged, late = (str(uuid4()) for _ in range(7))
    device = str(uuid4())

    def op(identifier, bases, name):
        return decode_operation(encoded(operation(
            collection, identifier, [change(item, base=bases, name=name)], device
        )), collection)

    operations = [
        op(merged, [left, right], "resolved"), op(right, [root], "right"),
        op(late, [root], "late"), op(root, [], "original"), op(left, [root], "left"),
    ]
    view = revision_view(operations + [operations[0]])
    assert view.ordered.index(root) < view.ordered.index(left) < view.ordered.index(merged)
    assert set(view.heads[("meeting", item)]) == {merged, late}
    assert not view.pending


def test_missing_dependency_holds_whole_operation_and_descendants():
    collection, item, folder, absent, first, second = (str(uuid4()) for _ in range(6))
    first_op = decode_operation(encoded(operation(collection, first, [
        change(item, base=[absent]), change(folder, kind="folder"),
    ])), collection)
    second_op = decode_operation(encoded(operation(collection, second, [
        change(folder, kind="folder", base=[first]),
    ])), collection)
    view = revision_view([second_op, first_op])
    assert set(view.pending) == {first, second}
    assert not view.ordered and not view.heads


def test_wrong_record_revisions_cycles_and_id_collisions_fail_closed():
    collection, first, second, item, other = (str(uuid4()) for _ in range(5))
    device = str(uuid4())

    def parsed(identifier, row):
        return decode_operation(encoded(operation(collection, identifier, [row], device)), collection)

    root = parsed(first, change(item))
    with pytest.raises(ValueError, match="different"):
        revision_view([root, parsed(second, change(other, base=[first]))])
    with pytest.raises(ValueError, match="cycle"):
        revision_view([
            parsed(first, change(item, base=[second])),
            parsed(second, change(item, base=[first])),
        ])
    with pytest.raises(ValueError, match="conflicting content"):
        revision_view([root, parsed(first, change(item, name="different"))])
