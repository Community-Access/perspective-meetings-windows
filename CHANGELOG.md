# Changelog

The Windows companion is developed in partnership with Techopolis, whose
original work and innovation made it possible. See the
[partnership and Techopolis attribution](USER-GUIDE.md#partnership-and-techopolis).

## Windows 2.2.0 (not yet released)

### Added

- Fastmail and other calendar and contact servers (CalDAV and CardDAV): add
  as many accounts as you need in Preferences > Manage DAV account. Fastmail
  fills in its server addresses; for another provider, enter its secure
  (HTTPS) server addresses. Saving the password is optional, and a saved
  password is protected for your Windows user. These accounts have not yet
  been tested against live Fastmail or other servers.
- Calendar > Open DAV Calendar browses one DAV account's calendars (read
  only), and Tools > Open DAV Contacts adds, edits and deletes its contacts;
  several contact fields can be changed in one review. DAV events are added
  and changed from the calendar's All or DAV source. Every change is sent
  only after a review and a confirmation, and if the server copy changed
  meanwhile, nothing is written and you are asked to refresh first.
- The calendar's **All** source shows local events together with your iCloud
  and DAV calendars, and a filter narrows it to one provider, account or
  calendar. The **DAV** source shows DAV calendars alone.
- Tools > All Contacts shows iCloud and DAV contacts in one list, with a
  filter for one provider or account. Contacts stay in their own accounts and
  are never merged or copied between them.
- Event actions can set a default destination for new events (local, iCloud
  or a DAV calendar); the specific New ... event actions still create an
  event anywhere else.
- An optional local MCP server, Perspective Meetings MCP.exe, lets an AI
  client you trust read your meeting library and local calendar. It never
  starts by itself and does not use the network. By default it cannot change
  anything and hides meeting links, because they can contain passcodes; two
  options in the client's configuration allow changes and show links. What a
  client reads may reach its AI provider. Read "Local MCP server" in the user
  guide first.
- Installing and updating from QuillVille is quiet and keeps you informed:
  the installer now tells QuillVille what it is doing and how far it has got,
  so QuillVille can say "Installing Perspective Meetings: 60 percent" instead
  of a setup window nobody can find. QuillVille can also stop it safely before
  anything has been changed. A first install from QuillVille adds the desktop
  shortcut. Running the installer yourself shows the same wizard as before.

### Changed

- The Combined and All calendar views now show supported repeating iCloud and
  DAV events, as read-only occurrences in the dates shown. Before, Combined
  left repeating iCloud events out. Change or delete a repeating event in its
  own calendar.

## Windows 2.1.2 (2026-12-25)

It has no new features and changes nothing in your meetings, calendar,
contacts or settings.

### Fixed

- Every program in the download is now signed, so QuillVille can install
  the portable edition. Before, only Perspective Meetings.exe was signed, and
  QuillVille refused the portable ZIP with "the download could not be
  verified". Every .exe and .dll in the portable ZIP and in the installed
  app now carries the Perspective Meetings signature, as do the installer and
  its uninstaller.

## Windows 2.1.1 (2026-12-24)

Build 2 of Windows 2.1.0. It has no new features and changes nothing in your
meetings, calendar, contacts or settings.

### Changed

- The version number is 2.1.1, so that Help > Check for Updates and
  QuillVille can tell this build from earlier 2.1.0 downloads and offer it as
  an update. 2.1.0 was published more than once, and every download said
  "2.1.0", so a copy of an earlier one was never told about the later one.

### Included from the latest 2.1.0 download

Copies of an earlier 2.1.0 download get these with 2.1.1:

- F1 answers for every control in every window.
- Help > Check for Updates works, for the few earliest copies that said
  updates are not configured.

### Unchanged

- Meeting-folder sync skips the files macOS, Windows and Dropbox leave in a
  folder (such as `.DS_Store`, `._` files, `desktop.ini` and `Thumbs.db`), as
  2.1.0 already did.

## Windows 2.1.0 (2026-12-23)

### Added

- Added clipboard recognition and explicit preview for complete Zoom and
  Microsoft Teams invitations.
- Added optional image conversion and resized preview preparation for JPEG,
  PNG, HEIC and common supported image formats when choosing an iCloud contact
  photo.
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
- File > Review Sync Conflicts… (Ctrl+Shift+R) and a Review Sync Conflicts…
  button (Alt+W) beside Read Sync Status.
- Sync notices: if another device later undoes a conflict choice you made on
  this PC, this PC alone shows a notice with "Keep as it is now" (recommended)
  or "Apply my choice again". Notices are never shared.
- Added folder-sync scenario regression tests and tests for apply-on-Enter
  choices.
- Help > Test Screen Reader Speech.
- Help > Check for Updates now works. It reads the Perspective Meetings
  release list that QUILL signs and publishes (the
  `quillville-release-feed/2` list for `perspectivemeetings`), says whether a
  newer version is available, opens its release page, and can download the
  installer or portable ZIP to Downloads and check it against the signed list.
  It checks only when asked and installs nothing. Redirects are followed only
  to the QUILL site and GitHub's release-asset storage.
- A privacy statement (PRIVACY.md), third-party notices
  (THIRD-PARTY-NOTICES.txt in the app folder, with every licence text in
  `licenses`), the MIT licence beside the app, and the Perspective Meetings 2.0
  announcement (ANNOUNCEMENT-2.0.md).
- Continuous integration runs the whole test suite on every pull request.
- A test (tests/test_f1_help_coverage.py) builds every window and fails if
  a focusable control has no F1 help of its own, or if a new window is not
  checked.

### Changed

- F1 now answers for every control in every window. Before, about 170
  controls (most OK, Cancel and Close buttons, the contact editor's fields,
  label and remove buttons, the stock New Folder, Move Meeting, iCloud
  sign-in, custom label and new calendar prompts, and several confirmation
  and progress windows that had no F1 help at all) only repeated the
  window's description. Each now says what it does.
- F1 help reads the focused control first, then the window's purpose, the
  same order as the QUILL apps.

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
- Decluttered the calendar to about a dozen Tab stops. The event form moved
  into an event editor window (New event..., Edit event... or F2; Enter or
  Ctrl+S saves, Escape asks before discarding). Enter on an event shows a
  read-only details list that names the meeting link without reading it and
  hides passcodes, meeting IDs and SIP addresses in notes. Find events,
  Recurring events, columns, sorting, refresh and backups moved into one Event
  actions menu (button, Applications key or Shift+F10). Calendar access keys no
  longer clash with the menu bar.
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
- What the release ships, after a licence review (docs/licences-review-2.1.md):
  - HEIC contact photos are decoded with pi-heif, the decode-only build of
    pillow-heif, so the release no longer carries the x265 encoder (GPL-2.0).
  - The Dolphin, System Access, PC-Talker and ZDSR client DLLs that
    accessible_output2 bundles are left out: they came with no redistribution
    grant, and Prism reaches those readers itself. NVDA and JAWS are
    unaffected.
  - The source of the LGPL libraries (the NVDA Controller Client, libheif and
    libde265) is published beside the release as
    Perspective-Meetings-2.1.0-lgpl-sources.zip, and THIRD-PARTY-NOTICES says
    where it is.
  - recurring-ical-events and x_wr_timezone (LGPL-3.0) ship as plain .py files
    that can be replaced.
  - Only Perspective Meetings' own files carry its signature; other makers'
    DLLs keep their own signatures or ship unsigned.
  - Code the app never runs (numpy, pytest, pythonnet, setuptools and others)
    is no longer bundled, so the download is smaller.

### Fixed

- Privacy: the sync conflict review no longer shows each version's full value,
  which included the meeting link and any passcode. Links now show only as
  "same" or "different (hidden)".
- Opening Contacts no longer freezes the window: the iCloud library loads in
  the background, and the address book, search and contact list stay usable
  while contacts load. Large address books use a faster virtual list.
- Escape in contact Search clears it.
- iCloud contacts: reordering addresses, or making one the default, no longer
  fails for addresses created on Apple devices (their X-ABADR line now moves
  with the address).
- iCloud contacts: the editor now names the entry the card actually marks as
  the default; it no longer claims the first entry is the default when iCloud
  prefers another, and Make default on the first entry moves the preference.
- iCloud contacts: a name containing "&" is no longer shown as an access key.
- Access keys: no two controls share an Alt+letter in the iCloud calendar
  window, Find events, Recurring events, the reminder window and Preferences;
  Close buttons carry no access key (Escape closes). A test now checks the
  release windows.
- Folder sync: an unexpected error during a background check is reported as a
  failed check instead of silently stopping sync until restart.
- Google write confirmation keeps references to its own Yes and No buttons.
- Access keys: the developer-only Google and Outlook windows no longer reuse
  an Alt+letter, and the access-key test now covers every window.
- Going straight from a previewed choice to Close (Folder Sync's "When sync
  finds conflicts", Sync Conflicts' group, the calendar and address book
  choices) now keeps the previous value instead of applying the preview.
- Help > User Guide no longer shows F1, which has always given help for the
  focused control. The keyboard reference now lists Ctrl+Comma for
  Preferences, and a test checks every chord it teaches.
- Help > Privacy Policy and the About dialog opened a page that did not
  exist; they now open the privacy statement on the QUILL website.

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
