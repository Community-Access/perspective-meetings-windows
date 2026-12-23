import pytest

from perspective_meetings import folder_sync_service as service
from perspective_meetings import folder_sync_setup as setup
from perspective_meetings.library import Library


def test_setup_merges_two_existing_libraries_without_replacement(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    left_db, right_db = tmp_path / "left.db", tmp_path / "right.db"
    left = Library(left_db)
    left.add_meeting("Left", "https://example.org/left")
    left.close()
    right = Library(right_db)
    right.add_meeting("Right", "https://example.org/right")
    right.close()

    left_config = tmp_path / "left.json"
    right_config = tmp_path / "right.json"
    setup.connect(left_db, left_config, shared, setup.inspect(left_db, shared))
    left = Library(left_db)
    service.sync_once(left, shared)
    left.close()
    setup.connect(right_db, right_config, shared, setup.inspect(right_db, shared))
    right = Library(right_db)
    service.sync_once(right, shared)
    assert {row["name"] for row in right.list_meetings()} == {"Left", "Right"}
    right.close()
    left = Library(left_db)
    service.sync_once(left, shared)
    assert {row["name"] for row in left.list_meetings()} == {"Left", "Right"}
    left.close()


def test_setup_requires_new_confirmation_if_library_changes(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    database = tmp_path / "library.db"
    library = Library(database)
    library.close()
    before = setup.inspect(database, shared)
    library = Library(database)
    library.add_meeting("New", "https://example.org")
    library.close()
    with pytest.raises(ValueError, match="review the preview again"):
        setup.connect(database, tmp_path / "settings.json", shared, before)
    assert list(shared.iterdir()) == []


def test_invalid_interval_does_not_create_shared_collection(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    database = tmp_path / "library.db"
    library = Library(database)
    library.close()
    with pytest.raises(ValueError, match="interval"):
        setup.connect(database, tmp_path / "settings.json", shared,
                      setup.inspect(database, shared), 0)
    assert list(shared.iterdir()) == []


def test_setup_can_finish_after_settings_save_fails(tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    shared.mkdir()
    database = tmp_path / "library.db"
    library = Library(database)
    library.add_meeting("Preserved", "https://example.org")
    library.close()
    config_path = tmp_path / "settings.json"
    original = setup.save_config

    def fail_save(*_args):
        raise OSError("no disk space")

    monkeypatch.setattr(setup, "save_config", fail_save)
    with pytest.raises(OSError, match="Select the same folder again"):
        setup.connect(database, config_path, shared, setup.inspect(database, shared))
    monkeypatch.setattr(setup, "save_config", original)
    config = setup.connect(database, config_path, shared, setup.inspect(database, shared))
    library = Library(database)
    assert service.sync_once(library, shared)["published"] == 1
    assert library.list_meetings()[0]["name"] == "Preserved"
    library.close()
    assert config_path.exists()
    assert config.collection_id
