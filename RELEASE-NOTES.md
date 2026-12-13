# Perspective Meetings for Windows 2.0.0

Your calendar, your contacts and your meeting links should be where you need
them—and usable in the way that works for you. Perspective Meetings for
Windows is designed for people who are blind or have low vision, with
keyboard-friendly navigation and screen readers in mind. It brings meeting
links together with a local calendar and direct iCloud calendar and contacts
access, without requiring Outlook.

Developed in partnership with Techopolis, this companion would not be possible
without its work and innovation. Thank you to Michael Doise and Taylor Arndt
for their contributions. See the
[partnership and Techopolis attribution](USER-GUIDE.md#partnership-and-techopolis),
including the planned QUILL family connection.

Special thanks to Michael Babcock for his tremendous and valued feedback.

## Built with community, for community

The best tools grow from the people who use them. This project brings
community experience and Techopolis innovation together around a simple
idea: everyday tasks should feel less complicated, and your information should
be easier to reach. We are excited to keep listening, learning and building
alongside the community as this partnership opens the door to what comes next.

## Bring your meetings with you

Save a link once, then organize meetings in multiple folders that make sense
to you: work, family, community groups, or anything else. Create folders
inside folders, move or rename them without losing their contents, and see
how many active meetings are directly inside each one. The same meeting name
can appear in different folders, with its path helping you tell them apart.
Search, browse and review details without accidentally joining; join only
when you choose to.

Import and export let you move a version 1 meeting library by hand, preview
an import before applying it, or share a selected meeting without exporting
the whole library. These files are not encrypted and can contain passcodes.
They are a manual transfer, not automatic sync.

## Your iCloud calendar and contacts on Windows

Connect using an Apple Account and an app-specific password to work directly
with iCloud. Create a named iCloud calendar, browse and manage supported
calendar events, view contacts, and edit supported fields on existing
contacts. Search, column choices and keyboard-oriented controls are intended
to make information easier to find and use. You can also start a calendar
event from a saved meeting link and find people in your iCloud contacts by
name or email. Choose whether to invite them: sending invitations is opt-in,
requires a separate confirmation and depends on iCloud. Without opt-in, the
selected contact details are recorded as plain text in the event description,
not added as attendees. Event details and links may be shared with invitees.

Choose a default iCloud calendar or choose one each time, and set a default
IANA time zone for new events. Refresh the calendar list and events on demand.
For a new timed event, choose a 15-, 30-, 45-, 60-, 90- or 120-minute duration,
or enter a custom end date and time; **Custom** is selected initially. A preset
calculates the end from the start and supports crossing midnight.

Some recurring events, attendee-bearing events and contact formats cannot be
edited here. Back up important data first. See the
[iCloud guide](USER-GUIDE.md#icloud-calendar) for the supported operations and
limitations.

## Choose what matters to you

Show or hide calendar and contact columns, put them in the order you prefer,
and sort or search your results. Your choices shape the information displayed
and presented to your screen reader. Choose a calendar date format, tray and
startup behavior, generic Windows notifications, and whether an empty
meeting-link field can be filled from the clipboard automatically.

## A person to ask for help

Choose **Help > Get Help from Support...** or press Ctrl+Alt+F2 to prepare a
message to support@community-access.org. Your mail program opens an editable
draft; the app does not send the email. You can copy the message for webmail,
and long messages can be copied in full for pasting. **Help > Report a
Problem** offers the public GitHub issue page separately.

## Backups and confirmation prompts

**File > Back Up...** creates an unencrypted ZIP. Select any combination of the
meeting library (including folders and Trash), local calendar events and
reminders, iCloud calendar events, and iCloud contacts. Event dates use an
inclusive range: local events use local dates, and iCloud events use the saved
default iCloud time zone. Complete local recurring series and some complex
iCloud resources can include data outside the selected range.

**File > Restore Combined Backup...** validates the ZIP and lets you choose
whether to replace the entire meeting library and/or local calendar. Restore
is local-only: iCloud events and contacts in the ZIP are export-only. A
date-limited local calendar backup does not contain events outside its range;
replacing the calendar removes its other current events. Deletion and
replacement require explicit confirmation. If restoring both local components
and one restore fails, the other may already have been applied. The SQLite
library restore, calendar-only backup and restore, and contact export remain
available. ZIP,
database backup and export files are not encrypted and may contain private
links, event details or contacts; keep them secure.

Eligible non-destructive confirmation prompts can be remembered individually.
Use **Preferences > Restore confirmation prompts** to show them again.

## Stay in control of reminders

Choose a modeless reminder window with Join, Snooze and Dismiss, a generic
Windows notification, both, or neither. Reminder delivery and notice settings
are configurable. You can use explicitly selected local reminders; supported
iCloud calendar events can be included when background access is enabled and
an app-specific password is saved. Reminders run only while the app is running
and the device is awake. They do not create iCloud Calendar alarms or Apple
Reminders tasks and do not sync snooze or dismissal to other devices.

## What is available

- Create, edit, find, organize and explicitly join local meeting links. Browse,
  rename and move nested folders; their contents remain with them.
- Identify common providers offline and offer to paste a supported clipboard
  link when returning to an in-progress new meeting. Optional automatic
  pasting applies only to an empty field; replacing text requires confirmation.
- Browse direct active-meeting counts, use Alt+Left to go up a folder,
  Ctrl+E to focus Search and Escape to clear it.
- Use a native menu bar, searchable command palette, status and offline
  control-specific F1 help in app windows; Help also includes What's New.
- Schedule local linked events, including overnight and finite daily/weekly
  repeats, with day, week, month and agenda views and optional reminders.
- Configure the default iCloud calendar and time zone; refresh available
  calendars and events on demand. New iCloud events support preset or custom
  durations.
- Jump by day, week, month or year, focus the date field with Ctrl+G, and
  inspect selected event details without changing the event.
- Import and export Perspective Meetings version 1 JSON files. Existing meeting
  IDs, including those in Trash, are retained on import.
- Create an iCloud calendar and access supported calendar events and existing
  contacts directly; account setup and live-operation caveats apply.
- Create a ZIP backup with selected meeting-library, local calendar, iCloud
  event and iCloud contact data; restore selected local components only.
- Export a selected meeting as JSON or a calendar event as an iCalendar file.
- Enable optional tray behavior, sign-in startup and generic reminder
  notifications, and request a test notification.
- Use the official Perspective Meetings icon.
- Start from source with `run.bat` after installing Python and wxPython.

See the [user guide](USER-GUIDE.md) for setup and detailed steps and
[what's new](WHATS-NEW.md) for a feature-oriented summary.

## Important limitations

- No signed release, configured trusted update feed or in-app update installation.
- Reminders require the app running and the device awake; Windows notification
  display depends on system settings.
- Configurable sounds, quiet mode, quiet hours and verified app-level Windows
  Do Not Disturb handling are planned; they are not available in this build.
- Google and Outlook calendar controls are hidden, and the calendar does not
  automatically refresh them. Previously saved account data and journals are retained. The
  existing integration code remains for future development.
- Local calendar time-zone conversion, monthly and indefinite recurrence are
  unsupported.
- JSON and backup files are unencrypted and may contain meeting passcodes.
- iCloud editing supports specific event and contact formats; see the iCloud
  guide above. Invitation delivery is controlled by iCloud.
- System-owned file dialogs and message boxes do not guarantee app-specific
  F1 help.

These notes do not announce a shipping release or claim accessibility
conformance. Supported OS versions and architectures are not yet established.
