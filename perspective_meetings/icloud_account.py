"""Optional Windows-protected iCloud account information."""

from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .google_auth import GoogleAuthError, WindowsTokenCache


class ICloudAccountError(ValueError):
    """A safe account-storage error for display."""


class ICloudAccountStore:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "icloud-account.dpapi"
        self.cache = WindowsTokenCache(self.path)

    def load(self):
        try:
            data = self.cache.load()
        except (GoogleAuthError, OSError):
            raise ICloudAccountError(
                "Could not open the saved iCloud account. Windows-protected credentials "
                "are available only to the Windows user and PC that saved them. "
                "Remove the saved account in Preferences and enter it again."
            ) from None
        if data is None:
            return None
        if (not {"email", "password"} <= set(data)
                or set(data) - {"email", "password", "default_calendar", "calendars",
                                "default_timezone"}
                or not isinstance(data["email"], str) or not data["email"].strip()
                or not isinstance(data["password"], str)
                or ("default_calendar" in data
                    and not self._valid_calendar(data["default_calendar"]))
                or ("calendars" in data and not self._valid_calendars(data["calendars"]))
                or ("default_timezone" in data
                    and (not isinstance(data["default_timezone"], str)
                         or not data["default_timezone"].strip()))):
            raise ICloudAccountError("The saved iCloud account is invalid. It was not changed.")
        return data

    @staticmethod
    def _valid_calendar(url):
        if not isinstance(url, str) or not url:
            return False
        from .icloud_calendar import ICloudError, _apple_url

        try:
            _apple_url(url)
        except (ICloudError, ValueError):
            return False
        return True

    @classmethod
    def _valid_calendars(cls, calendars):
        return (isinstance(calendars, list)
                and all(isinstance(item, list) and len(item) == 2
                        and cls._valid_calendar(item[0])
                        and isinstance(item[1], str) and bool(item[1].strip())
                        for item in calendars)
                and len({item[0] for item in calendars}) == len(calendars))

    @staticmethod
    def _valid_timezone(zone):
        if not isinstance(zone, str) or not zone:
            return False
        try:
            ZoneInfo(zone)
        except (ValueError, ZoneInfoNotFoundError):
            return False
        return True

    def save(self, email, password="", default_calendar="", calendars=None, default_timezone=""):
        if not isinstance(email, str) or not email.strip() or not isinstance(password, str):
            raise ICloudAccountError("Enter an Apple Account email address.")
        if not isinstance(default_calendar, str) or (
            default_calendar and not self._valid_calendar(default_calendar)
        ):
            raise ICloudAccountError("Choose a valid iCloud calendar.")
        data = {"email": email.strip(), "password": password}
        if default_calendar:
            data["default_calendar"] = default_calendar
        if calendars is not None:
            if not self._valid_calendars(calendars):
                raise ICloudAccountError("The iCloud calendar list is invalid.")
            data["calendars"] = calendars
        if default_timezone:
            if not self._valid_timezone(default_timezone):
                raise ICloudAccountError("Choose a valid iCloud time zone.")
            data["default_timezone"] = default_timezone
        try:
            self.cache.save(data)
        except (GoogleAuthError, OSError):
            raise ICloudAccountError("Could not save the iCloud account securely.") from None

    def clear(self):
        try:
            self.cache.clear()
        except OSError:
            raise ICloudAccountError("Could not remove the saved iCloud account.") from None


def account_store_for_window(parent):
    while parent is not None:
        database_path = getattr(parent, "database_path", None)
        if database_path is not None:
            return ICloudAccountStore(Path(database_path).parent)
        get_parent = getattr(parent, "GetParent", None)
        parent = get_parent() if get_parent is not None else None
    return None


def account_for_window(parent):
    store = account_store_for_window(parent)
    return store.load() if store else None
