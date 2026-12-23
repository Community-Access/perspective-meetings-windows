"""Confirmed setup of a local library and a shared meeting folder."""

from uuid import uuid4

from . import folder_sync_journal as journal
from . import folder_sync_preview as preview
from . import folder_sync_service as service
from . import folder_sync_storage as storage
from .folder_sync_config import FolderSyncConfig, load_config, save_config
from .library import Library


def inspect(database_path, folder):
    """Build a read-only setup preview on the calling thread."""
    library = Library(database_path)
    try:
        return preview.preview(library, folder)
    finally:
        library.close()


def connect(database_path, config_path, folder, expected, interval_minutes=5):
    """Recheck a confirmed preview and connect without replacing either library."""
    collection_candidate = expected.collection_id or str(uuid4())
    candidate = FolderSyncConfig(str(folder), collection_candidate, interval_minutes)
    if expected.incomplete_operations:
        raise ValueError(
            "The shared folder has incomplete meeting history. "
            "Wait for the provider to finish downloading it and preview again."
        )
    existing_config = load_config(config_path)
    library = Library(database_path)
    try:
        with library._write(sync=False):
            preview.require_unchanged(expected, library, folder)
            already_configured = journal.configured(library._db)
            if already_configured:
                collection, device = journal._config(library._db)
                if expected.collection_id != collection:
                    raise ValueError(
                        "This library is already associated with a different meeting "
                        "sync collection. Reconnect to its original folder."
                    )
                service._checked_files(library, folder, collection)
            else:
                collection = collection_candidate
                device = str(uuid4())
                if existing_config and existing_config.collection_id != collection:
                    raise ValueError(
                        "The saved meeting sync settings refer to a different collection."
                    )
                if expected.collection_id is None:
                    storage.create_collection(folder, collection)
                journal.initialize(library._db, collection, device)
                journal.receive_many(library._db, expected._files.values())
                library.merge_sync_initial()
            config = candidate
        try:
            save_config(config_path, config)
        except OSError as exc:
            raise OSError(
                "The library was connected but its per-device settings could not be saved. "
                "Select the same folder again to finish setup."
            ) from exc
        return config
    finally:
        library.close()
