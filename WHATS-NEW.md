# What's new in Perspective Meetings for Windows

## Windows 2.2.0 (in development)

Add multiple Fastmail or custom DAV accounts and browse their calendars
alongside the other available calendar sources. **All** combines enabled
calendar providers and can be narrowed by account or calendar. Supported
recurring iCloud and DAV events appear as read-only occurrences. **All
Contacts** brings configured iCloud, DAV and enabled Google contacts into one
filterable view without merging them; supported DAV contact fields can be
staged and reviewed together. Live provider compatibility has not yet been
verified.

Trusted AI clients can optionally connect to a local MCP server to work with
the meeting library and local calendar. Connecting grants read and write
access; see the user guide's local MCP server section before enabling it.

iCloud Contacts now separates reading from editing. Arrow through the contact
list without loading anything, then press Enter to open a contact and read its
details one line at a time; Ctrl+C copies a value. Press F2, or Enter on a
detail, to edit. The editor is a single page of sections instead of tabs. Each
email, phone or address says which one it is, such as "Work email 1 of 2",
with its own Label and Remove buttons. Ctrl+S reviews and saves; Escape
cancels. Less common actions are in Contact actions or the Applications key.

Contacts also opens faster and no longer freezes the window. You can search,
browse and change address book while iCloud is still loading.

In Events, the view, source, iCloud calendar and sort choices preview as you
arrow and apply when you press Enter, so arrowing no longer reloads the
calendar. Escape keeps the previous value.

Messages are spoken by NVDA or JAWS without moving focus when the app can reach
the screen reader; F6 still reads the status.

## Windows 2.1.0

Perspective Meetings 2.1.0 turns more of the work around meetings into simple,
intentional actions.

Paste a complete Zoom or Microsoft Teams invitation to preview its title,
meeting links and a single occurrence. The app can also recognize a full
invitation or a supported meeting link on the clipboard when you return to a
new-meeting window. Standalone links remain supported.

iCloud contact editing is easier to scan, with field-type tabs for name,
organization, email, phone, address, URL, date, related name, note and other
fields. Repeated entries are shown as separate editable cards with iPhone-style
labels and custom-label support. You can browse for a photo and the app prepares
supported image formats for iCloud. A loaded contact can be exported as a
standard vCard (.vcf) file for sharing or importing into Outlook or another
contact application.

The iCloud calendar and contact experience includes additional editable
fields, contact creation and confirmed deletion, supported all-day events,
expanded agenda editing and an optional verified-session draft after saving a
meeting.

## Windows 2.0.0 reference

**Your meetings, your calendar, your contacts—where you need them.**

Perspective Meetings is a Windows companion designed with
blind and low-vision users in mind. The aim is to make finding a meeting,
working with a calendar and managing contact information more approachable
with a keyboard and screen reader. It combines a local meeting library and
calendar with direct access to supported iCloud calendar and contact features.

We are proud to work in partnership with Techopolis; its original work and
innovation made this project possible. Thank you to Michael Doise and Taylor
Arndt. See the
[partnership and Techopolis attribution](USER-GUIDE.md#partnership-and-techopolis)
and the planned QUILL family connection.

Special thanks to Michael Babcock for his tremendous and valued feedback.

This is about the joy of building with and for our community: listening to
real experiences, making everyday tasks simpler, and exploring what we can
create together with our partners. We look forward to the ideas and feedback
that will help shape what comes next.

## A meeting library at your fingertips

Save meeting links and create as many folders and subfolders as you need for
work, friends, community groups or other parts of your life. Search by meeting
or folder name, and use folder paths to distinguish meetings with the same
name. Rename or move folders without detaching their contents. See details
without joining; Join is always a separate action. Deleted meetings go to
Trash and can be restored.
The meeting editor detects common providers from links without contacting a
server. When you return to an in-progress new meeting with a supported link on
the clipboard, you can choose whether to paste it.

## Keyboard-friendly navigation

Explore the native menus or press Ctrl+Shift+P to search commands. F6 displays
status and F1 opens help for the focused control in app windows. Help > What's
New also presents an offline summary. The
[keyboard reference](USER-GUIDE.md#keyboard-reference) lists the shortcuts.
Ctrl+E focuses Search and Escape clears it. Ctrl+1 and Ctrl+2 focus the
subfolder and meeting lists; Alt+Left returns to the parent folder. New
folders remain selected without being opened, and direct active-meeting
counts appear beside folder names.
App-specific F1 help is not guaranteed inside system-owned file dialogs and
message boxes.

For private help, **Help > Get Help from Support...** (Ctrl+Alt+F2) prepares an
email to support@community-access.org in your own mail program. You review and
send it there; the app sends nothing itself. You can also copy the message for
webmail.

## Local calendar and manual transfer

Open the local calendar with Ctrl+Shift+C to browse day, week, month or agenda
views, schedule a saved meeting, paste links, create overnight or finite
daily/weekly events, and set reminders. The app must be running and the device
awake. The calendar works without Outlook or sign-in. Use Ctrl+G to focus the
date, choose day/week/month/year jumps, and open event details without changing
the event.
Use File > Import Meetings or Export Meetings to exchange
the agreed version 1 JSON format. Files can contain passwords, so keep them
private. Preview imports before applying them, or export one selected meeting
instead of the whole library. This is manual transfer, not automatic sync.

Import now shows a preview. File > Preferences enables optional tray,
sign-in startup and configurable reminder delivery; Tools > Test Notification
requests a Windows notification after confirmation. The Windows window and
tray use the official Perspective Meetings artwork.

## Combined ZIP backups

Use **File > Back Up...** to create an unencrypted ZIP containing any selected
combination of the full meeting library (folders and Trash included), local
calendar events and reminders, iCloud calendar events, and iCloud contacts.
Choose an inclusive date range for event data. Local events use local dates;
iCloud events use the saved default iCloud time zone. Full local recurring
series and some complex iCloud resources may include data outside that range.

**File > Restore Combined Backup...** validates the archive and lets you choose
whether to replace the entire meeting library and/or local calendar. Restore
does not write to iCloud: iCloud events and contacts in the ZIP are export-only.
A date-limited local calendar backup omits events outside its range, so
replacing the calendar removes its other current events. The ZIP is not
encrypted and can contain private meeting links, event details and contacts.
The existing SQLite library restore, calendar-only backup and restore, and
contact export remain available.

## iCloud calendar and contacts

Bring supported iCloud calendar and contact information into your Windows
workflow without moving it into the local meeting library. Configure an
iCloud account in File > Preferences. Saving the app-specific password is
optional and uses Windows protection. Set a default iCloud calendar, or choose
one each time, and set a default IANA time zone for new events. Refresh the
calendar list and event list on demand. You can create a named iCloud calendar
and work with supported events directly in iCloud. The View menu can show
Local, iCloud, Combined (local plus iCloud), or All enabled calendar sources,
including Google, Outlook and DAV when available. Choose visible columns and
their order, sort events, browse recurring series and occurrences, or press
Ctrl+F in the calendar to search. Create and change supported timed events directly on iCloud.
New events start with **Custom** duration; choose a 15-, 30-, 45-, 60-, 90- or
120-minute preset to calculate the end from the start, or enter a custom end.
The View menu opens iCloud Contacts independently; browse and edit supported fields
on existing contacts, or search by name or email when choosing contacts for a
new event. Start an iCloud event with a saved meeting link, choose people from
your iCloud contacts and opt in to sending invitations. You review and confirm
separately; iCloud controls delivery. Without opt-in, selected contact details
are added as plain text to the description, not as attendees. Event details and
links may be shared with invitees.

The Combined and All agendas show supported recurring iCloud and DAV events as
read-only occurrences in the visible date range. The Recurring events window
browses local and iCloud series; use the original DAV calendar for recurring
series details and changes. Recurrence views are read-only; unsupported
patterns, exceptions and search limits are reported.
Some events and contact formats cannot be edited in this app. See the
[user guide](USER-GUIDE.md#icloud-calendar) for details and limitations.

## Your information, your order

Choose the calendar and contact columns you want, arrange them in your
preferred order, and sort or search the results. This lets you tailor what is
displayed and presented to your screen reader. Choose your date format and
whether to enable the tray, startup at sign-in, generic Windows notifications,
and automatic pasting into an empty meeting-link field. An existing link still
requires confirmation before replacement.

## Reminders that fit your day

Choose a reminder window, generic Windows notifications, both, or neither.
Set notice times and a snooze interval, join a supported meeting link
explicitly, or dismiss an occurrence. Include supported iCloud calendar events
by enabling background access and saving an app-specific password. Reminders
work while the app is running and the device is awake; they do not sync to
Apple Reminders or other devices.

Eligible non-destructive confirmation prompts can be remembered individually
using **Do not show this confirmation again**. Use **Preferences > Restore
confirmation prompts** to show them again. Deletion, data replacement and
invitation confirmations remain explicit.

## Try it from source

After installing Python and wxPython, run `run.bat` or start the module as
described in the [user guide](USER-GUIDE.md#run-the-application). See
[release notes](RELEASE-NOTES.md) for current
features and limitations.

## Future enhancements

Notification sounds, quiet mode and Windows Do Not Disturb integration may
become available in a later release. See the
[settings roadmap](USER-GUIDE.md#planned-settings-and-quiet-controls).
