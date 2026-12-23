import json

import pytest
from perspective_meetings.settings import (
    Preferences,
    load_preferences,
    save_preferences,
)


def test_preferences_default_and_persist_without_enabling_tray_implicitly(tmp_path):
    path = tmp_path / "preferences.json"
    defaults = Preferences()
    assert defaults.reminder_mode == "both"
    assert defaults.reminder_scope == "all"
    assert defaults.reminder_lead_minutes == (15,)
    assert defaults.reminder_snooze_minutes == 5
    assert not defaults.icloud_reminders_enabled
    assert load_preferences(path) == defaults
    saved = Preferences(minimize_to_tray=True)
    save_preferences(path, saved)
    assert load_preferences(path) == saved


def test_legacy_preferences_upgrade_with_new_opt_ins_disabled(tmp_path):
    path = tmp_path / "preferences.json"
    legacy = {
        "tray_enabled": True,
        "close_to_tray": True,
        "minimize_to_tray": False,
    }
    path.write_text(json.dumps(legacy), encoding="utf-8")

    preferences = load_preferences(path)
    assert preferences == Preferences(reminder_mode="window", reminder_scope="selected")
    assert json.loads(path.read_text(encoding="utf-8")) == legacy

    save_preferences(path, preferences)
    upgraded = json.loads(path.read_text(encoding="utf-8"))
    assert upgraded == {
        "minimize_to_tray": False,
        "start_at_sign_in": False,
        "reminder_mode": "window",
        "reminder_scope": "selected",
        "reminder_lead_minutes": [15],
        "reminder_snooze_minutes": 5,
        "icloud_reminders_enabled": False,
        "date_format": "windows",
        "auto_paste_clipboard_links": False,
        "beta_features_enabled": False,
        "icloud_draft_after_meeting": False,
    }
    assert load_preferences(path) == preferences


def test_beta_features_opt_in_migrates_existing_preferences(tmp_path):
    path = tmp_path / "preferences.json"
    save_preferences(path, Preferences(minimize_to_tray=True))
    original = json.loads(path.read_text(encoding="utf-8"))
    del original["beta_features_enabled"]
    del original["icloud_draft_after_meeting"]
    path.write_text(json.dumps(original), encoding="utf-8")

    migrated = load_preferences(path)
    assert migrated.minimize_to_tray
    assert not migrated.beta_features_enabled
    assert json.loads(path.read_text(encoding="utf-8")) == original

    save_preferences(path, Preferences(beta_features_enabled=True))
    assert load_preferences(path).beta_features_enabled
    with pytest.raises(ValueError):
        Preferences(beta_features_enabled="yes")


def test_icloud_draft_preference_migrates_disabled(tmp_path):
    path = tmp_path / "preferences.json"
    save_preferences(path, Preferences(beta_features_enabled=True))
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["icloud_draft_after_meeting"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert not load_preferences(path).icloud_draft_after_meeting
    save_preferences(path, Preferences(icloud_draft_after_meeting=True))
    assert load_preferences(path).icloud_draft_after_meeting
    with pytest.raises(ValueError):
        Preferences(icloud_draft_after_meeting="yes")


def test_legacy_minimize_to_tray_is_preserved(tmp_path):
    path = tmp_path / "preferences.json"
    path.write_text(json.dumps({
        "tray_enabled": True, "close_to_tray": False, "minimize_to_tray": True,
    }), encoding="utf-8")
    assert load_preferences(path).minimize_to_tray


def test_clipboard_auto_paste_preference_migrates_and_persists(tmp_path):
    path = tmp_path / "preferences.json"
    original = {
        "tray_enabled": False, "close_to_tray": False, "minimize_to_tray": False,
        "start_at_sign_in": False, "reminder_notifications": False, "date_format": "windows",
    }
    path.write_text(json.dumps(original), encoding="utf-8")
    assert not load_preferences(path).auto_paste_clipboard_links
    assert json.loads(path.read_text(encoding="utf-8")) == original
    save_preferences(path, Preferences(auto_paste_clipboard_links=True))
    assert load_preferences(path).auto_paste_clipboard_links
    with pytest.raises(ValueError):
        Preferences(auto_paste_clipboard_links="yes")


def test_startup_preferences_gain_opt_in_notifications_default(tmp_path):
    path = tmp_path / "preferences.json"
    path.write_text(json.dumps({
        "tray_enabled": False,
        "close_to_tray": False,
        "minimize_to_tray": False,
        "start_at_sign_in": True,
    }), encoding="utf-8")
    preferences = load_preferences(path)
    assert preferences.start_at_sign_in
    assert preferences.reminder_mode == "window"
    assert preferences.reminder_scope == "selected"
    assert not preferences.reminder_notifications


@pytest.mark.parametrize(
    ("legacy_value", "expected_mode"),
    [(False, "window"), (True, "both")],
)
def test_legacy_notification_preference_preserves_reminder_behavior(
    tmp_path, legacy_value, expected_mode
):
    path = tmp_path / "preferences.json"
    path.write_text(json.dumps({
        "tray_enabled": False,
        "close_to_tray": False,
        "minimize_to_tray": False,
        "start_at_sign_in": False,
        "reminder_notifications": legacy_value,
        "date_format": "windows",
        "auto_paste_clipboard_links": False,
    }), encoding="utf-8")

    preferences = load_preferences(path)

    assert preferences.reminder_mode == expected_mode
    assert preferences.reminder_scope == "selected"
    assert preferences.reminder_notifications is legacy_value
    assert not preferences.icloud_reminders_enabled


@pytest.mark.parametrize("extra_keys", [
    {},
    {"start_at_sign_in": False},
    {"start_at_sign_in": False, "reminder_notifications": True},
    {"start_at_sign_in": False, "reminder_notifications": True, "date_format": "windows"},
    {"start_at_sign_in": False, "reminder_notifications": True, "date_format": "windows",
     "auto_paste_clipboard_links": False},
])
def test_all_legacy_schemas_keep_explicit_reminders_only(tmp_path, extra_keys):
    path = tmp_path / "preferences.json"
    original = {
        "tray_enabled": False, "close_to_tray": False, "minimize_to_tray": False,
        **extra_keys,
    }
    path.write_text(json.dumps(original), encoding="utf-8")
    migrated = load_preferences(path)
    assert migrated.reminder_scope == "selected"
    assert json.loads(path.read_text(encoding="utf-8")) == original
    save_preferences(path, migrated)
    assert load_preferences(path).reminder_scope == "selected"


def test_reminder_preferences_round_trip_and_validate(tmp_path):
    path = tmp_path / "preferences.json"
    preferences = Preferences(
        reminder_mode="windows",
        reminder_scope="selected",
        reminder_lead_minutes=(30, 10, 5),
        reminder_snooze_minutes=7,
        icloud_reminders_enabled=True,
    )
    save_preferences(path, preferences)
    assert load_preferences(path) == preferences
    assert preferences.reminder_notifications
    assert json.loads(path.read_text(encoding="utf-8"))["reminder_lead_minutes"] == [30, 10, 5]

    for values in (
        {"reminder_mode": "popup"},
        {"reminder_scope": "some"},
        {"reminder_lead_minutes": ()},
        {"reminder_lead_minutes": (5, 5)},
        {"reminder_lead_minutes": (0,)},
        {"reminder_lead_minutes": (525601,)},
        {"reminder_snooze_minutes": 0},
        {"reminder_snooze_minutes": 1441},
        {"icloud_reminders_enabled": "yes"},
    ):
        with pytest.raises(ValueError):
            Preferences(**values)

    assert Preferences(
        reminder_lead_minutes=(525600,), reminder_snooze_minutes=1440
    ).reminder_lead_minutes == (525600,)


def test_legacy_reminder_notifications_constructor_remains_compatible():
    window_only = Preferences(reminder_notifications=False)
    both = Preferences(reminder_notifications=True)

    assert window_only.reminder_mode == "window"
    assert window_only.reminder_scope == "selected"
    assert not window_only.reminder_notifications
    assert both.reminder_mode == "both"
    assert both.reminder_scope == "selected"
    assert both.reminder_notifications


def test_invalid_preferences_are_reported_without_replacing_file(tmp_path):
    path = tmp_path / "preferences.json"
    original = json.dumps({"tray_enabled": "yes", "close_to_tray": False,
                           "minimize_to_tray": False})
    path.write_text(original, encoding="utf-8")
    with pytest.raises(ValueError, match="invalid"):
        load_preferences(path)
    assert path.read_text(encoding="utf-8") == original
    path.write_text(json.dumps({
        "tray_enabled": False, "close_to_tray": True, "minimize_to_tray": False,
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid"):
        load_preferences(path)


def test_unknown_preference_key_is_not_migrated_or_overwritten(tmp_path):
    path = tmp_path / "preferences.json"
    original = json.dumps({
        "tray_enabled": False,
        "close_to_tray": False,
        "minimize_to_tray": False,
        "unknown": True,
    })
    path.write_text(original, encoding="utf-8")
    with pytest.raises(ValueError, match="invalid"):
        load_preferences(path)
    assert path.read_text(encoding="utf-8") == original


def test_preferences_write_failure_preserves_existing_file(tmp_path, monkeypatch):
    path = tmp_path / "preferences.json"
    original = Preferences()
    save_preferences(path, original)
    monkeypatch.setattr("perspective_meetings.settings.os.replace",
                        lambda *_args: (_ for _ in ()).throw(OSError("injected")))
    with pytest.raises(OSError):
        save_preferences(path, Preferences(minimize_to_tray=True))
    assert load_preferences(path) == original
    assert sorted(item.name for item in tmp_path.iterdir()) == ["preferences.json"]


def test_startup_registration_is_per_user_reversible_and_restores_exact_value(
    monkeypatch,
):
    from perspective_meetings import settings

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class Registry:
        HKEY_CURRENT_USER = object()
        KEY_QUERY_VALUE = 1
        KEY_SET_VALUE = 2
        REG_SZ = 3

        def __init__(self):
            self.values = {}

        def OpenKey(self, *_args):
            if not self.values:
                raise FileNotFoundError
            return Key()

        def CreateKeyEx(self, *_args):
            return Key()

        def QueryValueEx(self, _key, _name):
            try:
                return self.values["Perspective Meetings"]
            except KeyError:
                raise FileNotFoundError from None

        def SetValueEx(self, _key, name, _reserved, value_type, value):
            self.values[name] = (value, value_type)

        def DeleteValue(self, _key, name):
            try:
                del self.values[name]
            except KeyError:
                raise FileNotFoundError from None

    registry = Registry()
    monkeypatch.setattr(settings, "_startup_registry", lambda: registry)
    original = ("existing command", 9)
    registry.values["Perspective Meetings"] = original

    snapshot = settings.get_startup_registration()
    settings.set_startup_registration(True)
    assert registry.values["Perspective Meetings"][1] == registry.REG_SZ
    settings.set_startup_registration(False)
    assert settings.get_startup_registration() is None
    settings.restore_startup_registration(snapshot)
    assert settings.get_startup_registration() == original


def test_startup_registration_fails_closed_when_unavailable(monkeypatch):
    from perspective_meetings import settings

    monkeypatch.setattr(
        settings, "_startup_registry",
        lambda: (_ for _ in ()).throw(OSError("unavailable")),
    )
    assert not settings.startup_registration_available()
    with pytest.raises(OSError, match="unavailable"):
        settings.set_startup_registration(True)


def test_source_startup_command_uses_explicit_quoted_project_path(
    tmp_path, monkeypatch
):
    from perspective_meetings import settings

    source_root = tmp_path / "Source Checkout" / "windows"
    package_dir = source_root / "perspective_meetings"
    package_dir.mkdir(parents=True)
    monkeypatch.setattr(settings, "__file__", str(package_dir / "settings.py"))
    executable = tmp_path / "Python Install" / "python.exe"
    monkeypatch.setattr(settings.sys, "executable", str(executable))
    monkeypatch.delattr(settings.sys, "frozen", raising=False)

    launch = (
        "import sys; "
        f"sys.path.insert(0, {str(source_root.resolve())!r}); "
        "from perspective_meetings.app import main; main()"
    )
    expected = settings.subprocess.list2cmdline([str(executable), "-c", launch])

    assert settings.startup_command() == expected
    assert "Source Checkout" in expected
    assert "perspective_meetings.app import main" in expected
    assert "-m perspective_meetings" not in expected
