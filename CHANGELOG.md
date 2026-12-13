# Changelog

The Windows companion is developed in partnership with Techopolis, whose
original work and innovation made it possible. See the
[partnership and Techopolis attribution](USER-GUIDE.md#partnership-and-techopolis).

## Windows 2.0.0

### Added

- Source-run wxPython application, SQLite meeting library, nested folder
  navigation and editing, search, explicit joining, Trash and restore.
- Native menus, command palette, status, control-specific offline F1 help,
  an in-app What's New summary and a release-page link.
- Local daily agenda with event creation, editing and deletion.
- Perspective Meetings version 1 JSON import and export, including duplicate
  ID handling, transactional import and a synthetic iPhone test export.
- `run.bat` source launcher with dependency checks.
- User guide, release notes and what's new.
- Import preview, optional tray behavior and test notification.
- Calendar day/week/month/agenda views and in-app reminders.
- Calendar date focus shortcut, selectable day/week/month/year jumps, and
  read-only event details.
- Linked local calendar events, overnight events, finite daily/weekly repeats,
  optional generic reminders and opt-in per-user sign-in startup.
- Selected-meeting JSON export, iCalendar export and privacy-limited local logs.
- Offline detection of common meeting providers and an explicit clipboard
  paste offer when returning to an in-progress new meeting.
- Official Perspective Meetings window and tray icon.
- Folder meeting counts, return-to-parent selection, search focus and clear
  shortcuts, and session-only per-location meeting selection.
- Optional automatic clipboard pasting into an empty new-meeting link field.
- iCloud Calendar access, calendar creation and supported event editing,
  plus supported iCloud Contacts editing and optional, confirmed invitations.
- Configurable default iCloud calendar and time zone, manual calendar and event
  refresh, and timed-event duration presets with a custom end time.
- Configurable calendar and contact columns and their order.
- Configurable reminder delivery, notice times and snooze, including a modeless
  Join-enabled window and optional background iCloud calendar event reminders.
- Individually rememberable eligible non-destructive confirmations, with a
  Preferences action to restore prompts; destructive and invitation prompts
  remain explicit.
- Selective, unencrypted ZIP backups of the meeting library, local calendar
  events and reminders, iCloud events, and iCloud contacts. Event ranges are
  inclusive; combined restore replaces selected local data only and never
  restores iCloud data.
- Techopolis partnership attribution and the 2.0 release version target.

### Planned, not implemented

- Categorized settings, notification sounds, manual and scheduled quiet mode,
  and validated Windows Do Not Disturb handling.
- Google and Outlook integrations are hidden; their existing experimental
  code and previously saved account data are retained for future work.

### Limitations

This is not a signed release. Reminders require the app running and the device
awake. This changelog does not report test results or constitute release
acceptance.
