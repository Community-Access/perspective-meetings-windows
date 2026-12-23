"""Local, opt-in desktop preferences."""

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from .date_format import FORMATS


@dataclass(frozen=True, init=False)
class Preferences:
    minimize_to_tray: bool = False
    start_at_sign_in: bool = False
    reminder_mode: str = "both"
    reminder_scope: str = "all"
    reminder_lead_minutes: tuple[int, ...] = (15,)
    reminder_snooze_minutes: int = 5
    icloud_reminders_enabled: bool = False
    date_format: str = "windows"
    auto_paste_clipboard_links: bool = False
    beta_features_enabled: bool = False
    icloud_draft_after_meeting: bool = False

    def __init__(
        self,
        minimize_to_tray: bool = False,
        start_at_sign_in: bool = False,
        reminder_notifications: bool | None = None,
        date_format: str = "windows",
        auto_paste_clipboard_links: bool = False,
        *,
        reminder_mode: str | None = None,
        reminder_scope: str | None = None,
        reminder_lead_minutes: tuple[int, ...] = (15,),
        reminder_snooze_minutes: int = 5,
        icloud_reminders_enabled: bool = False,
        beta_features_enabled: bool = False,
        icloud_draft_after_meeting: bool = False,
    ):
        if reminder_notifications is not None and type(reminder_notifications) is not bool:
            raise ValueError("Preferences must contain true or false values.")
        if reminder_mode is None:
            reminder_mode = (
                "window" if reminder_notifications is False else "both"
            )
        elif (
            reminder_notifications is not None
            and reminder_notifications != (reminder_mode in ("windows", "both"))
        ):
            raise ValueError("Reminder mode conflicts with the legacy notification setting.")
        if reminder_scope is None:
            reminder_scope = "selected" if reminder_notifications is not None else "all"
        values = {
            "minimize_to_tray": minimize_to_tray,
            "start_at_sign_in": start_at_sign_in,
            "reminder_mode": reminder_mode,
            "reminder_scope": reminder_scope,
            "reminder_lead_minutes": reminder_lead_minutes,
            "reminder_snooze_minutes": reminder_snooze_minutes,
            "icloud_reminders_enabled": icloud_reminders_enabled,
            "date_format": date_format,
            "auto_paste_clipboard_links": auto_paste_clipboard_links,
            "beta_features_enabled": beta_features_enabled,
            "icloud_draft_after_meeting": icloud_draft_after_meeting,
        }
        for name, value in values.items():
            object.__setattr__(self, name, value)
        self.__post_init__()

    @property
    def reminder_notifications(self) -> bool:
        """Compatibility view for callers that only handle Windows notifications."""
        return self.reminder_mode in ("windows", "both")

    def __post_init__(self):
        boolean_fields = (
            "minimize_to_tray",
            "start_at_sign_in",
            "icloud_reminders_enabled",
            "auto_paste_clipboard_links",
            "beta_features_enabled",
            "icloud_draft_after_meeting",
        )
        if any(type(getattr(self, name)) is not bool for name in boolean_fields):
            raise ValueError("Preferences must contain true or false values.")
        if not isinstance(self.reminder_mode, str) or self.reminder_mode not in {
            "window", "windows", "both", "none"
        }:
            raise ValueError("Unrecognized reminder delivery mode.")
        if not isinstance(self.reminder_scope, str) or self.reminder_scope not in {
            "all", "selected"
        }:
            raise ValueError("Unrecognized reminder event scope.")
        if (
            not isinstance(self.reminder_lead_minutes, tuple)
            or not self.reminder_lead_minutes
            or any(type(value) is not int or not 1 <= value <= 525600
                   for value in self.reminder_lead_minutes)
            or len(set(self.reminder_lead_minutes)) != len(self.reminder_lead_minutes)
        ):
            raise ValueError(
                "Reminder lead times must be distinct whole minutes from 1 to 525600."
            )
        if (
            type(self.reminder_snooze_minutes) is not int
            or not 1 <= self.reminder_snooze_minutes <= 1440
        ):
            raise ValueError("The reminder snooze interval must be from 1 to 1440 minutes.")
        if not isinstance(self.date_format, str) or self.date_format not in FORMATS:
            raise ValueError("Unrecognized calendar date format.")


def load_preferences(path: Path) -> Preferences:
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Preferences()
    except UnicodeError as exc:
        raise ValueError("Preferences are invalid. They were not changed.") from exc
    try:
        data = json.loads(content)
        legacy_keys = {"tray_enabled", "close_to_tray", "minimize_to_tray"}
        startup_keys = legacy_keys | {"start_at_sign_in"}
        notification_keys = startup_keys | {"reminder_notifications"}
        legacy_date_keys = notification_keys | {"date_format"}
        legacy_current_keys = legacy_date_keys | {"auto_paste_clipboard_links"}
        current_keys = set(asdict(Preferences()))
        previous_keys = current_keys - {"icloud_draft_after_meeting"}
        previous_without_beta = previous_keys - {"beta_features_enabled"}
        if not isinstance(data, dict) or set(data) not in (
            legacy_keys, startup_keys, notification_keys, legacy_date_keys,
            legacy_current_keys, previous_without_beta, previous_keys, current_keys,
        ):
            raise ValueError("Unrecognized preferences.")
        if "tray_enabled" in data:
            if (type(data["tray_enabled"]) is not bool
                    or type(data["close_to_tray"]) is not bool
                    or type(data["minimize_to_tray"]) is not bool):
                raise ValueError("Preferences must contain true or false values.")
            if not data["tray_enabled"] and (data["close_to_tray"] or data["minimize_to_tray"]):
                raise ValueError("Invalid legacy tray preferences.")
            del data["tray_enabled"]
            del data["close_to_tray"]
        data.setdefault("start_at_sign_in", False)
        if "reminder_mode" not in data:
            legacy_notifications = data.pop("reminder_notifications", False)
            if type(legacy_notifications) is not bool:
                raise ValueError("Preferences must contain true or false values.")
            data["reminder_mode"] = "both" if legacy_notifications else "window"
            data["reminder_scope"] = "selected"
        data.setdefault("date_format", "windows")
        data.setdefault("auto_paste_clipboard_links", False)
        data.setdefault("reminder_scope", "all")
        data.setdefault("reminder_lead_minutes", (15,))
        data.setdefault("reminder_snooze_minutes", 5)
        data.setdefault("icloud_reminders_enabled", False)
        data.setdefault("beta_features_enabled", False)
        data.setdefault("icloud_draft_after_meeting", False)
        if isinstance(data.get("reminder_lead_minutes"), list):
            data["reminder_lead_minutes"] = tuple(data["reminder_lead_minutes"])
        return Preferences(**data)
    except (ValueError, TypeError, UnicodeError) as exc:
        raise ValueError("Preferences are invalid. They were not changed.") from exc


def save_preferences(path: Path, preferences: Preferences) -> None:
    payload = json.dumps(asdict(preferences), indent=2) + "\n"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False,
            prefix=".preferences-", suffix=".tmp",
        ) as file:
            temporary = Path(file.name)
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


STARTUP_REGISTRY_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_VALUE_NAME = "Perspective Meetings"


def _startup_registry():
    if os.name != "nt":
        raise OSError("Start at sign-in is available only on Windows.")
    try:
        import winreg
    except ImportError as exc:
        raise OSError("Windows startup registration is unavailable.") from exc
    return winreg


def startup_registration_available() -> bool:
    try:
        _startup_registry()
    except OSError:
        return False
    return True


def startup_command() -> str:
    """Return a quoted per-user Run command independent of the current directory."""
    if getattr(sys, "frozen", False):
        command = [sys.executable]
    else:
        source_root = Path(__file__).resolve().parent.parent
        launch = (
            "import sys; "
            f"sys.path.insert(0, {str(source_root)!r}); "
            "from perspective_meetings.app import main; main()"
        )
        command = [sys.executable, "-c", launch]
    return subprocess.list2cmdline(command)


def get_startup_registration():
    """Snapshot this app's existing per-user Run value for transactional updates."""
    winreg = _startup_registry()
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, STARTUP_REGISTRY_KEY, 0, winreg.KEY_QUERY_VALUE
        ) as key:
            try:
                return winreg.QueryValueEx(key, STARTUP_VALUE_NAME)
            except FileNotFoundError:
                return None
    except FileNotFoundError:
        return None


def set_startup_registration(enabled: bool) -> None:
    """Create or remove only this application's per-user sign-in entry."""
    if type(enabled) is not bool:
        raise ValueError("Startup registration must be enabled or disabled.")
    winreg = _startup_registry()
    if enabled:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, STARTUP_REGISTRY_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(
                key, STARTUP_VALUE_NAME, 0, winreg.REG_SZ, startup_command()
            )
        return
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, STARTUP_REGISTRY_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            try:
                winreg.DeleteValue(key, STARTUP_VALUE_NAME)
            except FileNotFoundError:
                pass
    except FileNotFoundError:
        pass


def restore_startup_registration(snapshot) -> None:
    """Restore the exact prior value after a failed preference-file commit."""
    winreg = _startup_registry()
    if snapshot is None:
        set_startup_registration(False)
        return
    value, value_type = snapshot
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, STARTUP_REGISTRY_KEY, 0, winreg.KEY_SET_VALUE
    ) as key:
        winreg.SetValueEx(key, STARTUP_VALUE_NAME, 0, value_type, value)
