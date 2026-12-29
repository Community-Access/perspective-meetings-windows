# What's new in Perspective Meetings for Windows

## Windows 2.2.0

**More of your calendars and contacts, in one place.**

### Fastmail and other calendar servers

Perspective Meetings can now work with Fastmail and with other providers that
offer standard calendar and contact servers (CalDAV and CardDAV). Open
Preferences, choose **Manage DAV account**, then **Add**. For Fastmail, enter
your user name and an app-specific password from Fastmail's settings; the
server addresses are filled in for you. For another provider, enter the
secure server addresses it gives you. Add as many accounts as you like.
Saving the password is up to you, and a saved one is protected for your
Windows user.

Calendar > **Open DAV Calendar** lets you look through one account's
calendars, and Tools > **Open DAV Contacts** lets you add, edit and delete
its contacts. To add or change DAV events, choose the **All** or **DAV**
calendar source in the calendar. Every change is shown for review and sent
only when you confirm. If someone changed the same item on the server in the
meantime, nothing is overwritten; refresh and look again.
These accounts have not yet been tested with live Fastmail or other servers,
so please tell us how they work for you.

### Everything in one calendar

Choose **All** under Calendar source to see your local events together with
your iCloud and DAV calendars. The calendar filter narrows the view to one
provider, account or calendar. Repeating iCloud and DAV events now appear in the Combined and All views for
the dates you are looking at; they are read-only there, so change them in
their own calendar. Event actions can set where new events go by default.

### Every contact in one list

Tools > **All Contacts** lists your iCloud and DAV contacts together, with a
filter for one provider or account. Nothing is merged or copied: every contact
stays in its own account.

### Optional: let a trusted AI assistant help

Perspective Meetings MCP is an optional helper, installed beside the app, that
lets an AI assistant you trust read and change your meeting library and local
calendar. It never starts by itself and does not use the network, but a
connected assistant can change or delete things without asking each time,
and what it reads, including meeting links, may be sent to that assistant's
provider. Read "Local MCP server" in the user guide before you connect one.

### Quiet installs from QuillVille

QuillVille now installs and updates Perspective Meetings quietly and tells you
how far it has got. Running the installer yourself works as before.

## Windows 2.1.2

Every program in the download is now signed, so QuillVille can install the
portable edition. Nothing changes in how the app works.

## Windows 2.1.1

Build 2 of 2.1.0, with a new number so that update checks and QuillVille can
offer it. Nothing changes in how the app works. If you installed 2.1.0 on
December 23, 2.1.1 brings you F1 help for every control. Everything below
about 2.1.0 still applies.

## Windows 2.1.0

**Arrow to look. Press Enter to act.**

Version 2.1.0 is about calm. Moving through a list, a contact or a calendar
choice never sets anything off on its own any more: you read first, and things
happen when you decide. Along the way, invitations got smarter, contacts got a
proper reading view, and your meeting library can now travel between your PCs.

### Paste the whole invitation

Copy an entire Zoom or Microsoft Teams invitation, open a new meeting and
choose **Paste invitation...**. The app reads it on your computer and shows
you the title, the meeting links and the dates it found, so you can choose
the link you want and at most one date before applying anything. When the
invitation states its repeat plainly, such as "Every day, 365 occurrences" or
an Outlook "Occurs every Monday" line with an end, **Use the invitation's
repeat** is offered for you to confirm. Dates that could be read two ways,
such as 1/6/2027, are left for you to enter, and the preview says why.

After you save a meeting from an invitation with a chosen date, the app asks
whether to create a local calendar event for it (No is the default). The event
opens filled in for you to review; nothing is saved until you choose Save.

### Contacts you can read before you edit

In iCloud Contacts, arrowing through the list no longer loads anything. Press
Enter on a contact and its **Details** appear one fact per line, such as "Work
email: ada@example.org" or "Birthday: March 15 (no year)". Ctrl+C copies a
line. When you want to change something, press F2, or Enter on the line itself.

The editor is now a single page of sections instead of eleven tabs. Every
email, phone and address says which one it is, such as "Work email 1 of 2,
default", with its own Label and Remove buttons. Alt+Shift+Up and
Alt+Shift+Down reorder entries, and Alt+Shift+Home makes one the default.
Ctrl+S reviews the complete change before anything goes to iCloud; Escape
cancels and asks first if you changed something. Photos added on an iPhone can
now be replaced, removed or saved to a file, birthdays without a year are
editable, and social profiles have their own section.

Contacts also opens without freezing the window. You can search and browse
while iCloud is still loading, and the second time you open it in a session it
is much faster.

### A quieter calendar

The calendar now has about a dozen Tab stops instead of forty. The event form
moved into its own window: choose **New event...** or press F2 on an event,
then Enter or Ctrl+S to save. Press Enter on an event for a read-only details
list that names the meeting link without reading it out and hides passcodes and
meeting IDs in the notes. Everything else, from Find events to backups, is in
one **Event actions** menu, also on the Applications key. Calendar view,
source and sort choices preview while you arrow and apply when you press
Enter, so arrowing no longer reloads your agenda.

### Your meeting library on more than one PC

Meeting folder sync shares your meetings and folders between Windows PCs
through a folder you choose, such as one in OneDrive or Dropbox. Setup shows a
preview and merges rather than replaces. If two PCs disagree, for example both
already had a folder called "Work", nothing goes missing: everything stays
visible, and **Review Sync Conflicts** (Ctrl+Shift+R) shows the differences
one line at a time, with a recommendation you confirm. Meeting links and
passcodes are never shown in the review.

### Heard, not just shown

Messages such as "Copied." or "Event saved" are now spoken, and brailled,
through NVDA and JAWS without moving your focus, and sent to Narrator as
notifications. **Help > Test Screen Reader Speech** checks the route on your
computer. F6 still reads the latest status whenever you want it again.

Access keys were tidied too: within each window, no two controls share an
Alt+letter, and Close buttons rely on Escape.

### Know when there is something new

**Help > Check for Updates** now does what it says. Choose **Check now** and
the app tells you whether a newer version is out, with its release notes.
**Download** saves it in your Downloads folder after checking it is exactly
the file the signed release list describes. It looks only when you ask, and
nothing installs until you open the file. The new [privacy statement](PRIVACY.md)
explains what that check, and everything else in the app, does with your
information.

See the [release notes](RELEASE-NOTES.md) for limitations and the
[changelog](CHANGELOG.md) for the full list of changes.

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
