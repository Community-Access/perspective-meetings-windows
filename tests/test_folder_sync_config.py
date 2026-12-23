import json
from uuid import uuid4

import pytest

from perspective_meetings.folder_sync_config import (
    FolderSyncConfig,
    load_config,
    save_config,
)


def test_sync_configuration_round_trip_and_missing_file(tmp_path):
    path = tmp_path / "folder-sync.json"
    assert load_config(path) is None
    config = FolderSyncConfig(str(tmp_path), str(uuid4()), 12, True, False)
    save_config(path, config)
    assert load_config(path) == config


@pytest.mark.parametrize("change", [
    {"folder": "relative"},
    {"collection_id": "invalid"},
    {"interval_minutes": 0},
    {"interval_minutes": True},
    {"paused": 1},
    {"connected": "yes"},
    {"extra": "unexpected"},
])
def test_invalid_sync_configuration_is_not_rewritten(tmp_path, change):
    path = tmp_path / "folder-sync.json"
    data = {
        "folder": str(tmp_path), "collection_id": str(uuid4()),
        "interval_minutes": 5, "paused": False, "connected": True,
    }
    data.update(change)
    original = json.dumps(data)
    path.write_text(original, encoding="utf-8")
    with pytest.raises(ValueError, match="invalid"):
        load_config(path)
    assert path.read_text(encoding="utf-8") == original


def test_conflict_review_setting_defaults_on_and_round_trips(tmp_path):
    path = tmp_path / "folder-sync.json"
    config = FolderSyncConfig(str(tmp_path), str(uuid4()))
    assert config.open_review is True
    save_config(path, config)
    assert "open_review" not in json.loads(path.read_text(encoding="utf-8"))
    quiet = FolderSyncConfig(str(tmp_path), config.collection_id, open_review=False)
    save_config(path, quiet)
    assert json.loads(path.read_text(encoding="utf-8"))["open_review"] is False
    assert load_config(path) == quiet
    data = json.loads(path.read_text(encoding="utf-8"))
    data["open_review"] = "no"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid"):
        load_config(path)
