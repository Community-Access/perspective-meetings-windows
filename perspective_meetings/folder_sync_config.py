"""Per-device settings for shared-folder meeting sync."""

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from .folder_sync_protocol import _uuid


@dataclass(frozen=True)
class FolderSyncConfig:
    folder: str
    collection_id: str
    interval_minutes: int = 5
    paused: bool = False
    connected: bool = True
    # When sync finds conflicts: open the review automatically when idle (default),
    # or only say so.
    open_review: bool = True

    def __post_init__(self):
        if not isinstance(self.folder, str) or not self.folder or not Path(self.folder).is_absolute():
            raise ValueError("The meeting sync folder must be an absolute path.")
        if _uuid(self.collection_id) != self.collection_id:
            raise ValueError("Invalid meeting sync collection ID.")
        if type(self.interval_minutes) is not int or not 1 <= self.interval_minutes <= 1440:
            raise ValueError("Meeting sync interval must be from 1 to 1440 minutes.")
        if (type(self.paused) is not bool or type(self.connected) is not bool
                or type(self.open_review) is not bool):
            raise ValueError("Invalid meeting sync state.")


def load_config(path):
    try:
        content = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeError as exc:
        raise ValueError("Meeting sync settings are invalid and were not changed.") from exc
    try:
        data = json.loads(content)
        if not isinstance(data, dict) or set(data) - {"open_review"} != {
            "folder", "collection_id", "interval_minutes", "paused", "connected"
        }:
            raise ValueError("Invalid meeting sync settings.")
        return FolderSyncConfig(**data)
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ValueError("Meeting sync settings are invalid and were not changed.") from exc


def save_config(path, config):
    if not isinstance(config, FolderSyncConfig):
        raise TypeError("Invalid meeting sync settings.")
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False,
            prefix=".folder-sync-", suffix=".tmp",
        ) as file:
            temporary = Path(file.name)
            data = asdict(config)
            if config.open_review:
                # The default is not written, so earlier versions can still read the file.
                del data["open_review"]
            json.dump(data, file, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
