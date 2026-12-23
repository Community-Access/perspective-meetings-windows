"""Visibility of unfinished integrations."""

import json
from pathlib import Path

SHOW_REMOTE_CALENDARS = False
SHOW_GOOGLE_INTEGRATIONS = False


def load_developer_features(data_dir: Path) -> bool:
    """Read the optional developer override; missing means release defaults."""
    path = data_dir / "developer-features.json"
    try:
        contents = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    except UnicodeError as exc:
        raise ValueError(f"Invalid developer feature configuration: {path}") from exc
    except OSError as exc:
        raise OSError(f"Cannot read developer feature configuration: {path}") from exc
    try:
        data = json.loads(contents)
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"Invalid developer feature configuration: {path}") from exc
    if (not isinstance(data, dict) or set(data) != {"google_integrations"}
            or type(data["google_integrations"]) is not bool):
        raise ValueError(
            f"Developer feature configuration {path} must contain only "
            'a boolean "google_integrations".'
        )
    return data["google_integrations"]
