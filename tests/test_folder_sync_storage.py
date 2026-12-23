import json
import os
import stat
from uuid import uuid4

import pytest

from perspective_meetings import folder_sync_storage as storage
from perspective_meetings.folder_sync_protocol import FORMAT


def operation(collection, identifier, item, name="Meeting"):
    return json.dumps({
        "format": FORMAT, "protocolVersion": 1, "collectionID": collection,
        "operationID": identifier, "deviceID": str(uuid4()),
        "changes": [{
            "kind": "meeting", "id": item, "base": [],
            "value": {"id": item, "state": "active", "name": name,
                      "link": "https://example.org", "folderID": None},
        }],
    }).encode()


def test_create_and_publish_without_overwriting(tmp_path):
    collection, identifier, item = (str(uuid4()) for _ in range(3))
    assert storage.inspect(tmp_path) == (None, {})
    assert not (tmp_path / storage.DIRECTORY).exists()
    storage.create_collection(tmp_path, collection)
    data = operation(collection, identifier, item)
    storage.publish(tmp_path, collection, identifier, data)
    storage.publish(tmp_path, collection, identifier, data)
    assert storage.inspect(tmp_path) == (collection, {identifier: data})
    with pytest.raises(ValueError, match="different content"):
        storage.publish(tmp_path, collection, identifier, operation(collection, identifier, item))
    assert storage.inspect(tmp_path) == (collection, {identifier: data})


def test_conflicting_markers_and_unexpected_files_stop_processing(tmp_path):
    collection = str(uuid4())
    storage.create_collection(tmp_path, collection)
    base = tmp_path / storage.DIRECTORY
    unexpected = base / "operations" / "conflicted copy.json"
    unexpected.write_text("not an operation", encoding="utf-8")
    with pytest.raises(ValueError):
        storage.inspect(tmp_path)
    unexpected.unlink()
    other = str(uuid4())
    marker = base / "collections" / (other + ".json")
    marker.write_text(json.dumps({
        "format": FORMAT, "protocolVersion": 1, "collectionID": other,
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="exactly one"):
        storage.inspect(tmp_path)


IGNORED = [
    ".DS_Store", ".ds_store", ".localized", "Icon\r", "Icon", "desktop.ini",
    "Desktop.ini", "Thumbs.db", "thumbs.db", ".dropbox", ".dropbox.attr",
    "._" + str(uuid4()) + ".json", "._.DS_Store", "._Icon\r",
]


def _create(path, directory):
    try:
        if directory:
            path.mkdir()
        else:
            path.write_bytes(b"\x00metadata")
    except (OSError, ValueError):
        pytest.skip(f"This file system cannot hold the name {path.name!r}.")


@pytest.mark.parametrize("directory", [False, True], ids=["file", "directory"])
@pytest.mark.parametrize("name", IGNORED, ids=repr)
def test_known_metadata_names_are_ignored_and_left_untouched(tmp_path, name, directory):
    assert storage.ignored_metadata(name)
    collection, identifier, item = (str(uuid4()) for _ in range(3))
    storage.create_collection(tmp_path, collection)
    data = operation(collection, identifier, item)
    storage.publish(tmp_path, collection, identifier, data)
    base = tmp_path / storage.DIRECTORY
    placed = [base / part / name for part in ("collections", "operations")]
    for path in placed:
        _create(path, directory)
    assert storage.inspect(tmp_path) == (collection, {identifier: data})
    second = str(uuid4())
    storage.publish(tmp_path, collection, second, operation(collection, second, item))
    assert set(storage.inspect(tmp_path)[1]) == {identifier, second}
    for path in placed:
        assert path.is_dir() if directory else path.read_bytes() == b"\x00metadata"


CONFLICT_COPIES = [
    "{id} (1).json",
    "{id} 2.json",
    "{id}-conflict-20261220.json",
    "{id} (Conflicted copy 2026-12-20).json",
    "{id} (Jane's conflicted copy 2026-12-20).json",
    "{id}-DESKTOP-AB12CD3.json",
    "{id}-DESKTOP-AB12CD3-2.json",
    "{id}.json.bak",
    "{id}.JSON",
    "{upper}.json",
    ".{id}.json.icloud",
    ".{id}.json",
    "notes.txt",
    ".~lock.{id}.json#",
    "~${id}.json",
    "DS_Store",
    "desktop.ini.json",
]


@pytest.mark.parametrize("part", ["collections", "operations"])
@pytest.mark.parametrize("pattern", CONFLICT_COPIES)
def test_conflict_copies_and_other_entries_still_stop_the_scan(tmp_path, pattern, part):
    collection, identifier, item = (str(uuid4()) for _ in range(3))
    storage.create_collection(tmp_path, collection)
    data = operation(collection, identifier, item)
    storage.publish(tmp_path, collection, identifier, data)
    reference = collection if part == "collections" else identifier
    name = pattern.format(id=reference, upper=reference.upper())
    assert not storage.ignored_metadata(name)
    path = tmp_path / storage.DIRECTORY / part / name
    if name.lower() == reference + ".json":
        # Case-insensitive file systems hold one entry: replace it with upper case.
        original = path.with_name(reference + ".json")
        content = original.read_bytes()
        original.unlink()
        path.write_bytes(content)
    else:
        path.write_bytes(data)
    with pytest.raises(ValueError):
        storage.inspect(tmp_path)
    assert path.exists()


def test_metadata_directory_with_operation_name_is_not_ignored(tmp_path):
    collection = str(uuid4())
    storage.create_collection(tmp_path, collection)
    (tmp_path / storage.DIRECTORY / "operations" / (str(uuid4()) + ".json")).mkdir()
    with pytest.raises(ValueError, match="regular file"):
        storage.inspect(tmp_path)


def test_missing_marker_and_missing_selected_folder_are_not_new_collections(tmp_path):
    with pytest.raises(ValueError, match="unavailable"):
        storage.inspect(tmp_path / "missing")
    (tmp_path / storage.DIRECTORY).mkdir()
    with pytest.raises(ValueError, match="missing or unavailable"):
        storage.inspect(tmp_path)


@pytest.mark.parametrize("linked_part", ["base", "operations"])
def test_managed_directory_links_are_rejected(tmp_path, linked_part):
    outside = tmp_path / "outside"
    outside.mkdir()
    selected = tmp_path / "selected"
    selected.mkdir()
    base = selected / storage.DIRECTORY
    if linked_part == "operations":
        storage.create_collection(selected, str(uuid4()))
        (base / "operations").rmdir()
        link = base / "operations"
    else:
        link = base
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Creating directory symbolic links is unavailable.")
    with pytest.raises(ValueError, match="link or junction"):
        storage.inspect(selected)
    assert not list(outside.iterdir())


def test_windows_junction_reparse_tag_is_rejected(tmp_path, monkeypatch):
    class Junction:
        st_mode = stat.S_IFDIR
        st_reparse_tag = 0xA0000003

    base = tmp_path / storage.DIRECTORY
    original = type(base).lstat

    def lstat(path, *args, **kwargs):
        return Junction() if path == base else original(path, *args, **kwargs)

    monkeypatch.setattr(type(base), "lstat", lstat)
    with pytest.raises(ValueError, match="link or junction"):
        storage.inspect(tmp_path)


def test_history_size_limit_is_reported_without_changing_files(tmp_path, monkeypatch):
    collection, identifier, item = (str(uuid4()) for _ in range(3))
    storage.create_collection(tmp_path, collection)
    data = operation(collection, identifier, item)
    storage.publish(tmp_path, collection, identifier, data)
    monkeypatch.setattr(storage, "MAX_HISTORY_BYTES", len(data) - 1)
    with pytest.raises(ValueError, match="supported total size"):
        storage.inspect(tmp_path)
    path = tmp_path / storage.DIRECTORY / "operations" / (identifier + ".json")
    assert path.read_bytes() == data


def test_publication_stops_before_exceeding_history_limit(tmp_path, monkeypatch):
    collection, identifier, item = (str(uuid4()) for _ in range(3))
    storage.create_collection(tmp_path, collection)
    data = operation(collection, identifier, item)
    monkeypatch.setattr(storage, "MAX_HISTORY_BYTES", len(data) - 1)
    with pytest.raises(ValueError, match="supported total size"):
        storage.publish(tmp_path, collection, identifier, data)
    assert storage.inspect(tmp_path)[1] == {}
