# Changelog

The Windows companion is developed in partnership with Techopolis, whose
original work and innovation made it possible. See the
[partnership and Techopolis attribution](USER-GUIDE.md#partnership-and-techopolis).

## Unreleased (2.2.0)

### Changed

- iCloud contacts: photos added on Apple devices (with Apple's crop setting) can now be replaced and removed; before, their Photo commands were dimmed. Photo commands stay available and say why when they cannot run.
- iCloud contacts: new **Save photo to file...** saves a contact's photo with its real image type.
- iCloud contacts: birthdays and dates written by Apple devices are now editable, including dates without a year (MM-DD). Details reads them as "January 31, 1970" or "March 15 (no year)".
- iCloud contacts: social profiles can be viewed, edited, added, removed and reordered, with the service as the entry's label and the user name as its value.
- iCloud contacts: Details no longer lists technical vCard data as "(not shown; not editable here)"; other read-only information shows its value with "(read only)", and a "Photo: yes" line opens the Photo menu.
- iCloud contacts: opening Contacts is about three times faster after the first session (about 2 instead of 6 seconds). The address book location is remembered, encrypted for the Windows user, and the iCloud components load in the background after start-up.
- iCloud contacts: reorder emails, phones, addresses and other entries with Alt+Shift+Up/Down, or make one the default with Alt+Shift+Home (also in each entry's Label menu); the save confirmation lists the new order and default.
- Invitation preview: a repeat stated clearly by Zoom, Outlook or Teams (for
  example "Every day, 365 occurrence(s)") is now offered as a checked Repeat
  box for review, and carried into the unsaved iCloud draft when the draft
  can represent it. Unclear or conflicting repeats are still not imported.
- Invitation preview: Teams and Outlook invitations that give their start only
  in the "Occurs ... effective <date> ... from <time>" line now get a start
  date and time from it, and their repeat is offered, when the date can be read
  only one way. A date such as 1/6/2027 (January 6 or June 1) is left for you
  to enter, and the preview says why. Outlook time zone names such as
  "(UTC-05:00) Eastern Time (US & Canada)" and common European ones are
  recognized.
- New meeting: after saving a meeting from a pasted invitation with a chosen
  occurrence, you are asked (No by default) whether to open a local Calendar
  event filled in with its date, start time and repeat, for review before
  saving. The iCloud draft question, if enabled, follows unchanged.
- Calendar access keys no longer clash with the menu bar: Today (Alt+Y), Find
  events (Alt+I), Recurring events (Alt+U), Calendar view (Alt+W), Google
  connection (Alt+G) and Outlook event sync (Alt+K).
- Folder sync: a change from another device that can't apply cleanly (same-name
  folders, a folder deleted while something was added to it, or crossing moves)
  is now shown in a predictable place and listed in Review conflicts, instead
  of waiting forever. The first sync of a large library is much faster.
- Folder sync: when a check finds conflicts, the review now opens by itself
  once the app is idle (its window is active, no dialog is open and no key was
  pressed for 3 seconds), after saying, for example, "2 meeting sync items
  need review. Opening review." Choose "Just tell me" under "When sync finds
  conflicts" in Meeting folder sync settings to be told instead.
- Redesigned the sync conflict review: each version is named by device ("This
  PC: 'Budget review'"), a read-only Differences list shows one field per line
  with changed fields first (Ctrl+C copies a line), and a Recommendation box
  explains the preselected version. Recommendations follow fixed rules and are
  applied only after you confirm; the confirmation lists every choice. Next
  group skips a group without losing your choices, and after resolving a group
  the review moves on to the next one.
- Redesigned iCloud Contacts around "review, then edit". Enter opens a contact
  and shows a read-only Details list, one fact per line, with Ctrl+C and
  Copy all details. F2, or Enter on a detail, starts editing.
- Replaced the contact editor's field tabs, repeating-entry list and separate
  entry editors with one sectioned editor. Each entry's caption names it (for
  example "Work email 1 of 2"), and each has a Label button (also Alt+Down,
  including Custom label) and a Remove button (also Ctrl+Shift+Delete, staged
  until save). Ctrl+S reviews and saves; Escape cancels and asks first if
  there are changes.
- Moved rare contact actions (refresh, sort, columns, export, photo, delete,
  reload and find address books) into Contact actions and the context menu.
- Arrowing in the contact list no longer loads contacts; Enter opens one.
- Calendar view, Calendar source, iCloud calendar, Sort by and Sort order
  preview while arrowing and apply on Enter, focus change or drop-down close;
  Escape restores the previous value. The address book choice in Contacts
  works the same way.
- Status messages are spoken through NVDA or JAWS when available, without
  moving focus.

### Fixed

- Privacy: the sync conflict review no longer shows each version's full value,
  which included the meeting link and any passcode. Links now show only as
  "same" or "different (hidden)".
- Opening Contacts no longer freezes the window: the iCloud library loads in
  the background, and the address book, search and contact list stay usable
  while contacts load. Large address books use a faster virtual list.
- Escape in contact Search clears it.

### Added

- Added multiple Fastmail and custom CalDAV/CardDAV accounts, a filterable
  unified calendar and contacts view, provider-specific event/contact editing,
  and bounded, read-only occurrences for supported recurring remote events.
  DAV contact updates can stage multiple supported fields in one conditional
  write. Provider compatibility has not yet been verified with live accounts.
- Added an optional local stdio MCP server for trusted clients to read and
  change meeting-library and local-calendar data.
- File > Review Sync Conflicts… (Ctrl+Shift+R) and a Review Sync Conflicts…
  button (Alt+W) beside Read Sync Status.
- Sync notices: if another device later undoes a conflict choice you made on
  this PC, this PC alone shows a notice with "Keep as it is now" (recommended)
  or "Apply my choice again". Notices are never shared.
- Added folder-sync scenario regression tests and tests for apply-on-Enter
  choices.
- Installing and updating from QuillVille is quiet and keeps you informed:
  the installer now tells QuillVille what it is doing and how far it has got,
  so QuillVille can say "Installing Perspective Meetings: 60 percent" instead
  of a setup window nobody can find. QuillVille can also stop it safely before
  anything has been changed. A first install from QuillVille adds the desktop
  shortcut. Running the installer yourself shows the same wizard as before.

## Windows 2.1.0

### Added

- Added clipboard recognition and explicit preview for complete Zoom and
  Microsoft Teams invitations.
- Added optional image conversion and resized preview preparation for JPEG,
  PNG, HEIC and common supported image formats when choosing an iCloud contact
  photo.
- Added field-type tabs and grouped repeated-entry editing to the iCloud
  contact editor, including email, phone, address, URL, date and related-name
  cards with standard and custom iPhone-style labels.
- Added vCard (.vcf) export for a selected iCloud contact, suitable for
  sharing or importing into Outlook and other contact applications.
- Added iCloud contact creation, confirmed permanent deletion, photo changes,
  and additional editable contact fields and staged-entry editing.
- Added an off-by-default option to open an unsaved iCloud event draft after
  adding a meeting, when a verified iCloud calendar session is already
  available.
- Added supported iCloud all-day events and expanded event editing in the
  combined agenda.
- Added Windows meeting-folder sync through a user-selected local or
  cloud-synchronized folder, including setup preview, status, background
  checks, pause, reconnect and grouped conflict review. Review conflicts is
  enabled only when unresolved conflicts exist, and the setup dialog uses
  Close because saved settings take effect immediately.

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

### Limitations

The installer and the app inside the portable ZIP are digitally signed.
Reminders require the app running and the device awake.
