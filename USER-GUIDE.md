# Perspective Meetings for Windows user guide

This guide covers Perspective Meetings for Windows 2.2.0. It is a local
meeting-link library with a separate daily calendar. It does not require
Outlook or a Microsoft account.

## Choose where to start

- [Run the application](#run-the-application) for source setup.
- [Try your first meeting and folder](#try-your-first-meeting-and-folder) for
  a safe practice exercise.
- [Back up your data](#back-up-your-data) before replacing important data.
- [Use My Techopolis](#use-my-techopolis) to sync with the web app.
- [Use meeting folder sync on Windows](#use-meeting-folder-sync-on-windows) to
  share your meeting library between your PCs through a folder you choose.
- [iCloud Contacts](#icloud-contacts) to read a contact line by line and edit
  it in one page.
- [Use the local calendar](#use-the-local-calendar) or review
  [iCloud Calendar](#icloud-calendar), including supported operations and limitations.
- [Fastmail and other DAV accounts](#fastmail-and-other-dav-accounts) and
  [All Contacts](#all-contacts) for working with multiple providers.
- [Keyboard reference](#keyboard-reference) and
  [privacy and troubleshooting](#privacy-and-troubleshooting) for quick help.
- [Local MCP server](#local-mcp-server) for connecting trusted AI clients.

## Partnership and Techopolis

Perspective Meetings for Windows is developed in partnership with
[Techopolis](https://techopolis.app/), building on the original Apple app
created by Michael Doise. We could not have done this without the Techopolis
team's work, creativity, accessibility commitment and innovation. Thank you
to Michael Doise, Taylor Arndt and the Techopolis team for helping make this
Windows companion possible.

Special thanks to Michael Babcock for his tremendous and valued feedback.

The [shared Apple source repository](https://github.com/Techopolis/perspective-meetings/tree/main/apple)
contains the iPhone, iPad and Mac implementation. See also
[Perspective Meetings for Apple devices](https://techopolis.app/apps/perspective-meetings).
Perspective Meetings is prepared for future participation in the
[QUILL family](https://github.com/Community-Access/quill) alongside QUILL Tasks.
It remains independent of QUILL and does not require QUILL data or services.

Explore more Techopolis projects:

- [Perspective Connect](https://www.perspectiveconnect.com/), a workspace for
  teams and AI agents with channels, messages and shared handoffs.
- [Perspective Intelligence](https://techopolis.app/apps/perspective-intelligence),
  accessible AI tools for Apple devices.
- [Perspective Transcribe](https://techopolis.app/apps/perspective-transcribe),
  recording, transcription and summaries.
- [Perspective Tasks](https://techopolis.app/apps/perspective-tasks), an Apple
  task app distinct from QUILL Tasks.
- [Start Navigating](https://techopolis.app/apps/start-navigating), indoor route
  recording and guidance.
- [Beyond The Gallery](https://techopolis.app/apps/beyond-the-gallery), a
  community for discovering and sharing shortcuts.
- [Perspective Apps](https://perspectiveapps.net/) and
  [Techopolis on GitHub](https://github.com/Techopolis), for more projects.

Help > About includes partnership information and browser links. Links ask
before opening.

## Run the application

Choose the [Windows installer](https://github.com/Community-Access/perspective-meetings-windows/releases/download/v2.2.0/Perspective-Meetings-2.2.0-setup.exe)
or the [portable ZIP](https://github.com/Community-Access/perspective-meetings-windows/releases/download/v2.2.0/Perspective-Meetings-2.2.0-portable.zip).
The installer, the program it installs and every program file in the portable
ZIP are digitally signed.

To install, open the installer and follow its instructions, then open
Perspective Meetings from the Start menu. To use the portable edition, extract
the ZIP to a writable folder and open **Perspective Meetings.exe** inside it.
The portable edition keeps its data in that folder, so keep the folder and
its data together when moving or backing it up.

### Upgrade from an earlier version

Close Perspective Meetings first. The installer installs over an earlier
version and keeps your meetings, calendar and settings. For the portable
edition, extract the new ZIP to a **new** folder, then copy the `data` folder
from your old portable folder into it. Keep the old folder until you have
checked that everything is there; the `data` folder holds private links and is
not encrypted.

### Check for updates

Choose **Help > Check for Updates**, then **Check now**. The app reads the
Perspective Meetings release list on the QUILL website and tells you either
that a newer version is available, with its release notes, or that you have
the newest one. It checks only when you ask.

When a newer version is available, **Open release page** shows it on GitHub,
and **Download** saves the installer (or, for the portable edition, the new
ZIP) in your Downloads folder. The list is signed, and the app checks that the
file it downloaded is exactly the one the list describes before it says it is
ready; then **Show in folder** takes you to it. Nothing installs itself: close
Perspective Meetings and open the file when you are ready, as described in
[Upgrade from an earlier version](#upgrade-from-an-earlier-version).

Versions 2.0.0 and the first 2.1.0 download could not check for updates; their
Check for Updates dialog says updates are not configured. Watch the project
releases page or QuillVille for news of a new version.

### Run from source

To run from source, you need a Windows computer, a checkout
of this repository, Python 3.10 or later and internet access to install the
project's dependencies. A supported wxPython version is installed as a project
dependency. Python's launcher must be available on PATH.

1. In File Explorer, open the root folder of **your** checkout.
   Open a PowerShell terminal in that folder. Do not copy a path from
   another person's computer.
2. Run the following commands. The first installs the project and dependencies;
   the second opens the app:

```powershell
python -m pip install -e .
python -m perspective_meetings
```

3. If `python` is not available but `py` is, use `py -3 -m pip install -e .`
   and then `py -3 -m perspective_meetings` instead. Use the same Python
   environment for installation and launch. If neither command works, install
   Python and make its launcher available on PATH before trying again.
4. Later, run the launch command from the same directory, or double-click
   `run.bat` in the checkout root.

If the app is already running in your Windows session, launching it again
brings its existing window forward, including from the system tray.

The batch launcher uses `python` on PATH or falls back to the Windows `py -3`
launcher. It checks for wxPython and reports how to install missing
dependencies; it does not install them automatically. If both launchers
exist, the batch file may choose `python`; install dependencies for that
interpreter or start the module with the interpreter you configured. This is a
developer/source launch. Development and signed release build instructions are
in the [packaging guide](packaging/README.md). The project requires Python 3.10
or later and wxPython 4.2 or later; the exact Windows,
Python and architecture support matrix has not been established.

The meeting database is stored under `%LOCALAPPDATA%\Perspective Meetings`.
The daily calendar uses a separate database in the same directory. If the
library cannot be opened, the application reports an error instead of
replacing it.

## Meetings and calendar events

A **saved meeting** is a reusable name and link in your meeting library. Saving
one does not put anything on a calendar, set a date or time, or invite anyone.
Use it to find and join the same meeting link again.

A **calendar event** has a date and time and can include a meeting link. It can
occur once or repeat daily or weekly for a specified number of occurrences.
Local events stay on this computer and cannot send invitations. iCloud events
are stored on iCloud; invitations require the separate opt-in and confirmation
described below.

To turn a saved meeting into a calendar event, select it and choose **Meeting >
Create Local Calendar Event from Selected Meeting** or **Meeting > Create iCloud
Calendar Event from Selected Meeting**. The app copies the name and link into
an unsaved event draft. Enter the date, time and repeat settings, then save or
create the event. The saved meeting and event are separate: changing one does
not automatically update the other.

## Try your first meeting and folder

This exercise uses a fictional link and does not join a real meeting.

1. Choose **Top level** in Location. Press Ctrl+Shift+N, type `Practice`, and
   confirm. The new folder is selected in Subfolders, but is not opened.
2. Press Enter in Subfolders to open `Practice`. Press Ctrl+N, enter
   `Example standup` as the name and `https://example.org/standup` as the
   link, then choose OK.
3. Press Ctrl+2 to focus Meetings, select the example and press Enter. Details
   appear; no meeting is joined. Close details, then press Alt+Left to return
   to Top level. The `Practice` folder shows one direct active meeting.
4. Choose **All Meetings**, press Ctrl+E, search for `Example`, and press
   Escape to clear the filter. To remove the practice meeting, select it and
   choose Edit > Delete Meeting. It moves to Trash. Select Trash and choose
   Edit > Restore Meeting if you want it back at the top level.

When using a real link, join only after selecting the meeting and explicitly
choosing **Join Meeting**. The meeting provider or browser handles what happens
next.

## Find your way around

Use **View > Meetings**, **Events**, or **iCloud Contacts** to switch between
the main views. The current view is checked. Ctrl+Alt+1, Ctrl+Alt+2, and
Ctrl+Alt+3 switch to Meetings, Events, and iCloud Contacts respectively.
When leaving an edited view, confirm whether to discard unsaved changes.

The Meetings view contains:

1. **Location:** choose All Meetings, Top level, Trash, or a folder.
2. **Search meetings and folders:** filter the current location. Search uses
   names and folder paths, not links. Trash search uses meeting names. Press
   Escape in Search to clear the filter.
3. **Subfolders:** browse direct child folders. Press Enter or choose Open
   Folder to enter one; press Alt+Left or choose Go Up One Level to return to
   its parent, with the folder you left selected. Each folder shows its count of active meetings directly inside
   it, excluding nested folders and Trash. The title bar shows the current location.
   The location summary gives the meeting and subfolder counts when you browse.
4. **Meetings:** choose a meeting. Its folder path is shown beside its name.
   Duplicate names are allowed. Each location remembers its selected meeting
   while the app is running.
5. **New Meeting**, **Details**, and **Join Meeting** buttons.
6. A menu bar and a status bar with the current location and result counts.

Use Tab and Shift+Tab to move between controls and the arrow keys to navigate
lists. Press Enter in the meetings list to view details. Opening details does
not join the meeting. To join, choose Meeting > Join Meeting or press Ctrl+J.
Windows opens the registered handler only after that explicit action.
Use the context-menu key or Shift+F10 on a meeting or calendar event to access
its available actions, including scheduling, exporting, editing or joining.

The File, Edit, View, Meeting, Calendar, Tools and Help menus offer the same
commands as the command palette. Press Ctrl+Shift+P, type words from a command
name, alias or shortcut, and use the arrow keys and Enter to run a result.
Menu commands that need a selected meeting or folder are disabled until one is
selected; the palette shows unavailable commands with the reason they cannot
run. Escape closes the palette. F6 displays the current status.

Press F1 on any control in any Perspective Meetings window for offline
context help. Help first says what the focused control does, under "About
this control", and then what the window is for, under "About this window".
Help opens in a resizable window with selectable, read-only text. Use arrow keys to read, Tab to reach Close, and Escape to
return to the previous control without saving or discarding your input.
Help > User Guide opens a
short in-app guide; Help > What's New summarizes the application. Help > Check
for Updates tells you whether a newer version is available; see
[Check for updates](#check-for-updates). Help > Open Project Releases
Page asks to open the project's releases website instead. The detailed guide
is this file. Native Windows file dialogs and message boxes are owned by
the system, so app-specific F1 help is not guaranteed inside them.

## Save and organize meetings

1. Press Ctrl+N or choose File > New Meeting.
2. Enter a name, complete meeting link and destination folder.
3. Choose OK. The link's query string and fragment are preserved.

The editor and meeting details show the detected meeting type. Zoom,
Microsoft Teams, Google Meet, Webex, FaceTime, GoTo Meeting, Jitsi Meet and
legacy BlueJeans links are recognized for known provider domains. Unrecognized
or self-hosted links show Other. Detection is offline and does not check
whether a link is safe.

While creating a new meeting, if you switch away and return with a supported
link on the clipboard, the app offers to paste it, with Yes selected by default.
In File > Preferences, you can enable automatic pasting into an empty link
field. If the field already contains text, the app still asks before replacing
it. The
same unchanged clipboard value is not repeatedly offered. Press F6 to read
the clipboard suggestion status, or type or paste manually at any time.
The clipboard may contain private links; the prompt does not display them.

To use a full Zoom or Microsoft Teams invitation, choose **Paste invitation**
in New Meeting, paste the text, and choose **Preview invitation**. Review the
title and link, choose a link and, if available, one occurrence, then choose
**Apply preview**. This can replace the current name and link; Cancel leaves
them unchanged. Parsing is local and does not download calendar links. The
preview can show a complete link with private tokens, so keep it private.

Not every invitation format can be recognized. Multiple meeting links require
your selection; start or alternative-host links may require special access.
Check the source invitation and enter missing or ambiguous details yourself.
The preview imports at most one occurrence and does not import an end time.
A standalone meeting link can still be entered or pasted directly into the
link field.

When the invitation clearly states how the meeting repeats, the preview says
so (for example "Repeat found: every day, 365 occurrences. The Use the
invitation's repeat check box below is checked; uncheck it to use only the
chosen date.") and adds a **Use the invitation's repeat** check box (Alt+R)
after the occurrence, checked by default; its label names the repeat, such as
"Use the invitation's repeat: every month on the 5th of the month, 12
occurrences". Uncheck it to use only the one occurrence; choosing **Do not use
a date (no repeat)** also turns it off. Repeats are recognized only in Zoom's wording (such as "Every week on Mon,
Wed, 10 occurrence(s)" or "Every month on the 5th, until Mar 3, 2027") and
Outlook or Teams "Occurs every ..." lines, only when they have an end and match
the invitation's single start date and time. A repeat is never guessed from a
list of dates; anything else keeps the "Repeating schedules are not imported"
note.

Some Outlook and Teams invitations give the start only in their repeat line,
for example "Occurs every Wednesday effective 1/13/2027 until 2/24/2027 from
9:00 AM to 9:30 AM (UTC-05:00) Eastern Time (US & Canada)". The preview then
takes the start date from "effective" and the start time from "from", and says
"Start date and time taken from the invitation's repeat line; check them." The
date is used only when it can be read one way: 1/13/2027 or 13/1/2027 (one
number is above 12) and 5/5/2027 (the same number twice) are clear, but
1/6/2027 could be January 6 or June 1, so the preview says so and you enter the
date yourself. The time zone is used only when the invitation states it
clearly, including Outlook names such as "(UTC-05:00) Eastern Time (US &
Canada)" or "(UTC+01:00) Brussels, Copenhagen, Madrid, Paris"; otherwise the
preview asks you to enter it.

After you save a new meeting from a pasted invitation with a chosen
occurrence, a question asks "Create a local Calendar event for <title> on
<date> at <time>, repeating ...? You can review it before saving." The date and
time are shown in your computer's time zone, or marked as having an unknown
time zone. No is the default. Yes opens the local Calendar event editor filled
in with the title, link, date, start time and, if checked, the repeat; nothing
is saved until you choose Save there. The question is not asked when no
occurrence was chosen or the link was changed before saving. Focus then returns
to the meeting list, and the iCloud draft question below follows if enabled.

If the off-by-default iCloud draft preference is enabled and a verified session
is available, after saving the meeting you can open an unsaved iCloud draft
with the selected occurrence and, if checked, its repeat. The draft fills in
daily repeats, weekly repeats on the start's weekday and monthly repeats on the
start's day, every 1 to 30 days, weeks or months and up to 366 occurrences.
Other repeats, such as several weekdays, must be set by hand in the event
form: the preview says so, the check box label ends with "(set it by hand in
the event form)", and the draft's status says the repeat could not be filled in
and why. Review the date, time
zone and repeat and enter the end time. Creating the event and sending
invitations require separate actions.

Supported link schemes are HTTP, HTTPS, Zoom (`zoommtg`, `zoomus`), Microsoft
Teams (`msteams`), Webex (`webex`, `wbx`), FaceTime and FaceTime Audio. Some
schemes require a registered Windows handler. If Windows cannot open a link,
the app reports an error; installing a meeting application is separate.

Select a meeting and use Edit > Edit Meeting to change it, or Edit > Move
Meeting to choose a different folder. Copy Meeting Link warns that the link
may contain a password before copying it to the clipboard. Clipboard contents
may be visible to other software.

To create a folder, select its parent in Location and press Ctrl+Shift+E or
Ctrl+Shift+N.
With All Meetings, Top level or Trash selected, the new folder is top-level.
After creation, the new folder is selected in Subfolders without opening it,
so you can create another folder at the same level. Creating from Trash shows
the top level.
Folder names must be nonblank and unique among siblings after normalization.
Select a subfolder and use its context menu, Edit > Edit Selected Subfolder,
or open it and use Edit > Edit Current Folder to rename it or choose a new
parent. A folder cannot be moved inside itself or one of its descendants.
Meetings and child folders stay with the moved folder. In the subfolder list,
the context menu also offers Open and Delete.
Deleting the selected folder promotes its direct meetings and child folders to
its parent; a conflicting sibling folder name prevents deletion.

To remove a meeting, choose Edit > Delete Meeting and confirm. It moves to
Trash and is excluded from normal search and export. Select Trash, select the
meeting and choose Edit > Restore Meeting to return it to the top level.
Permanent deletion and emptying Trash are not implemented.

## Import and export meetings

To import a Perspective Meetings version 1 JSON transfer file:

1. Back up your meeting library first if it contains data you need to keep.
2. Choose File > Import Meetings and select the file. The app validates the
   complete file and previews folders and meetings to add and meetings to skip.
3. Review the counts and confirm to import, or cancel to leave the library
   unchanged. The app reports the result.

Existing meeting IDs are kept, including records in Trash. Distinct meetings
with the same name are retained. Folder IDs are matched first, then normalized
sibling names; existing local folder names and locations are kept.

Use File > Export Meetings to export all active meetings and all folders,
including empty folders. Confirm the privacy warning and choose a **new**
filename. Existing files are not overwritten. The JSON file is not encrypted
and may contain passcodes; use a trusted channel and handle it as sensitive.

The source checkout includes a synthetic transfer example at
`examples\iphone-test-export.json`; it is not included in the packaged
app. These files provide manual transfer, not automatic synchronization. Calendar events
are not included.

To share one active meeting rather than the whole library, select it and
choose Export Selected Meeting. The file contains that meeting and its
ancestor folders, not other meetings. It has the same privacy warning and
does not overwrite an existing file.

To exchange a calendar event rather than a meeting-library archive, select
a meeting and choose Meeting > Export Calendar Event (.ics). Enter a title and
start and end dates and times in UTC, then review and confirm the preview.
The new iCalendar file includes the complete meeting link and may contain a
passcode. It is not encrypted and does not itself send invitations. Importing
the file in another calendar application is not guaranteed.

## Use My Techopolis

This feature is in development. The app starts in your local library. Signing
in opens a separate library in the same window.

1. In the Meetings view choose **File > Sign in to My Techopolis**. You can also
   press **Ctrl+Shift+P** and search for "sign in". Use the same verified
   email and password as on [the web](https://perspectivemeetings.com).
   Use the website to create an account, verify your email or reset a password.
   This Windows sign-in option does not support Apple or Google sign-in.
2. The title includes My Techopolis. **Read Sync Status** gives the account
   and latest result. Use the usual commands to search, join, create, move,
   edit or delete meetings and folders. Trash and restores also sync. Calendar
   events, contacts, reminders and preferences stay outside this library.
3. To bring local meetings over, make a backup before signing in. Choose
   **File > Copy Local Meetings to Cloud** and review the counts. Only confirm
   if you want to upload complete links and any passcodes. The local library
   stays intact. This copies active meetings and folders once. It skips
   meetings already present by ID, including those in cloud Trash, and reuses
   matching folders. **Import Meetings** also asks before adding to the cloud.
4. The app sends edits automatically and checks for changes every minute.
   Press **Ctrl+R** to sync now or **F5** to refresh in Meetings. If you lose
   your connection, your changes stay on this PC and the app retries. Wait
   for a successful sync before switching devices.
5. If sync pauses, press **Ctrl+Shift+R**. Compare each pending change with
   the earlier and online versions. The review includes private links.
   **Apply my edits** replaces the listed records with your versions and
   keeps unrelated online changes. **Use cloud copy** discards all pending
   edits on this PC. Both require confirmation. **Cancel** keeps the draft
   and pauses uploads. You can export active meetings before deciding.
   If a folder no longer exists online, move pending meetings out of it or
   keep a separate copy before choosing the online version.
6. **File > Sign out of My Techopolis** returns to the local library. The
   app also signs out on exit. Signing out removes the readable copy of your
   cloud library from this PC. If changes are still waiting to be sent, the
   copy and those changes stay until you sign in again with the same account
   and they are sent. Sign out to use
   local backup, restore and folder sync settings. Existing local folder
   sync continues independently while you use My Techopolis.

## Use meeting folder sync on Windows

Meeting-folder sync uses a user-selected local or cloud-synchronized folder.
The shared files contain private, unencrypted meeting links, and sync is not a
backup.

The folder is a transport. A local folder alone does not transfer data to
another PC. A cloud-synchronized folder transfers it only after the provider
uploads and downloads the files.

### Set up folder sync

1. Choose **File > Preferences > Meeting folder sync**.
2. Choose an existing local folder or a provider folder visible in File
   Explorer. A dedicated folder is recommended.
3. Choose **Preview folder**. The preview is read only and compares the local
   meeting library with files currently visible in the folder. It reports local
   and shared meetings, folders and Trash items, exact matches, possible
   duplicates and conflicts.
4. Review every count. A normal preview reports: “Preview complete for currently
   available files.” This confirms that the local scan completed; it does not
   prove that a provider has downloaded every remote file.
5. Choose **Connect** and confirm the merge. The first connection initializes
   the sync collection. Setup does not replace or empty either library.
6. On another Windows device, wait for that provider folder to download, then
   open Meeting folder sync, choose the corresponding local folder path,
   preview and connect.

After setup, the status **“Folder sync setup saved. This app cannot confirm
provider upload or delivery to another device.”** means only that the local
configuration and shared files were saved. Provider upload and other-device
delivery are separate outcomes that require provider or device confirmation.
Use **Close** to leave the settings window. Closing does not cancel saved
interval, pause or disconnect choices; a write already in progress finishes
before the dialog closes.

### Checks, pause and disconnect

Automatic checks use the interval in minutes, from 1 through 1,440. The setting
takes effect without restarting the app. Saving a meeting, starting the app,
foregrounding it, reconnecting and **Sync Now** can request additional checks.

Use **Sync Now** or Ctrl+R for an immediate check. F5 requests the same check
from the Meetings view. **Read Sync Status** reports the queued local changes,
pending shared operations, missing dependencies and conflicts. A successful
local check does not prove provider upload or delivery to another PC.

Check **Pause automatic checks** to stop automatic timers and periodic checks.
The checkbox is the saved pause state: checked means paused, and clearing it
resumes. Pausing does not delete queued changes or local meetings. Saving a
meeting while paused retains the local change for reconciliation after resume.
An in-progress check may finish before pausing takes effect.

Choose **Disconnect** to stop sync without deleting local meetings or shared
files. Reconnect to the same collection from a preview. Changing to a different
collection starts a separate setup and must be confirmed before it can merge.

### Review sync conflicts

When a check finds something that needs your choice (a conflict, a folder
change or a sync notice), the review opens by itself once the app is idle: its
window is active, no other dialog or menu is open, and you haven't pressed a
key for 3 seconds. You first hear, for example, "2 meeting sync items need
review. Opening review." If you press a key before it opens, it waits until you
are idle again. After **Sync Now**, it opens as soon as no dialog is in the
way, unless you press a key while the check runs; then it waits for the usual 3
seconds. It never opens twice for the same items, and a background check never
changes a review you have open.

The idle check only sees key presses. It can't tell when your screen reader is
reading a long passage aloud, so the review can open while you are still
listening. If it opens too soon for you, choose **Just tell me** (below).

To be told instead, set **When sync finds conflicts** to **Just tell me** in
**File > Preferences > Meeting folder sync**. You then hear "... Press
Ctrl+Shift+R to review."

To open the review yourself, press **Ctrl+Shift+R**, choose **File > Review
Sync Conflicts…**, or choose **Review Sync Conflicts…** (Alt+W) beside **Read
Sync Status**. These are unavailable when nothing needs review. **Review
conflicts** in Meeting folder sync settings opens the same review.

The review has, in Tab order:

1. **Conflict group:** for example "Meeting 'Budget review': edited on both
   devices (1 of 3)". Arrow keys only preview a group; press Enter or Tab to
   go to it. You hear, for example, "Group 1 of 3, 2 records, recommendation
   available."
2. **Group details:** what happened, in plain words.
3. **Related record:** each record the choice covers.
4. **Differences:** a read-only list, one field per line, changed fields first,
   for example "Name: this PC 'Budget review', other device 'Budget meeting'"
   and "Folder: same (Work)". Press Ctrl+C to copy a line.
5. **Version:** for example "This PC: 'Budget review' (Recommended)".
6. **Recommendation:** why a version is recommended, or "No recommendation:
   both versions are complete."
7. **Status**, then **Resolve group…**, **Next group** (skips without losing
   your choices) and **Close** (Escape).

The review never shows meeting links or passcodes: a link appears only as
"Link: same (hidden)" or "Link: different (hidden)".

**Recommendations** follow fixed rules, so every device suggests the same
thing: an edit wins over a delete or Trash; a complete version wins over one
that lost a name, link or folder; a deleted folder that still holds items is
restored and the items put back; folders moved into each other both stay at the
top level; and of two folders with the same name, the one with more meetings
keeps the name (on a tie, the same folder on every device, by folder ID).
Otherwise there is no recommendation. A recommended version is selected for
you, but nothing changes until you choose **Resolve group…** and confirm. The
confirmation lists every chosen version and marks the recommended ones. After a group is resolved, the
review moves to the next one, or closes when none are left.

Choosing a deletion can remove data. If a group is blocked by missing history,
restore or download the missing shared operations and reopen review. If another
device changed the same records while the review was open, **Resolve group…**
fails without changing anything; close and reopen the review. Matching names or
links are suggestions, not proof of identity. The app keeps independent records
separate unless you explicitly confirm a resolution.

**Sync notices.** If you made a choice here and another device later undid it,
this PC alone shows a notice, for example "On this PC you chose to put
'Standup' back in 'Work'. Another device then kept it at the top level." Choose
**Keep as it is now** (recommended; nothing is sent) or **Apply my choice
again**, which saves your choice as an ordinary change. Other devices never see
your notices.

Restoring a meeting-library backup replaces local records and queues those
changes for the shared collection, even if sync is currently paused or
disconnected. They can propagate after sync resumes.

## Back up your data

1. Choose **File > Back Up...**. Select any combination of the meeting
   library, local calendar events, iCloud calendar events and iCloud contacts.
   The meeting library includes folders and Trash.
2. If you selected events, enter the first and last dates to include; both
   dates are included. Local events use local dates; iCloud events use your
   saved default iCloud time zone, or UTC if none is set.
3. If prompted, provide your Apple Account and app-specific password. Choose a
   **new** ZIP filename in a private location. Existing files are not
   overwritten. Cancel waits for the current network request to finish.

The ZIP is **not encrypted** and can contain meeting links, passcodes, event
details and contacts. Temporary unencrypted local snapshot files are also used
during backup and restore. Keep your backups private. The meeting-library
snapshot is complete; event dates do not filter it or contacts. A local
recurring series is retained in full if an occurrence overlaps the range.
Complex iCloud resources are retained whole, sometimes including occurrences
outside the range. iCloud collections are checked individually, not as one
atomic snapshot. Cloud data is exported in the ZIP and is not restored to
iCloud by this app.

### Restore a combined backup

1. Back up your current data first. Choose **File > Restore Combined Backup...**
   and select a combined ZIP. The app checks its contents and local databases.
2. Choose whether to restore the meeting library, local calendar, or both.
   iCloud events and contacts are export-only and will not be changed.
3. Read the replacement warning and confirm only when ready. Each selected
   local component is replaced in full, including the library's Trash. A
   date-limited calendar backup omits unrelated events outside its range, so
   those current events will be removed when the calendar is replaced.

If you select both components and the second restore fails, the first may
already have been applied. The app reports what was restored. Unsaved calendar
edits require a separate discard confirmation.

Older SQLite meeting-library backups can still be restored with **File >
Restore Backup**. This replaces the library, including Trash, but does not
change the local calendar. The calendar also retains its own backup and
restore controls.

## Back up iCloud contacts

Choose File > Back Up iCloud Contacts, review the privacy warning, and choose a
new `.vcf` file in a secure location. The saved iCloud account is used when
available; otherwise, enter an Apple Account and app-specific password.
All discovered iCloud address books are combined into one vCard file, including
contact properties the app cannot edit. The file is unencrypted and can contain
photos and other sensitive information. Existing files are not overwritten.
The backup does not include calendars or preserve separate address books;
restoring contacts depends on the importing app and is not guaranteed. Cancelling
waits for the current network request; if saving has already begun, it may finish.

## Local MCP server

The optional MCP server lets a trusted client, such as an AI assistant, read
the local meeting library and calendar using standard input and output. It does
not start automatically or listen on a network port. Meeting names and calendar
details may be sent to the client's model provider or stored in its logs. Only
connect clients you trust.

**You choose what the client may do.** By default it can only read, and meeting
links are hidden because they can contain passcodes. In the client's
configuration, add `--allow-changes` to its arguments to let it create, change
and delete, and `--show-links` to let it see links. With `--allow-changes`, the
server does not ask you before each change.

In the client's MCP configuration, choose `Perspective Meetings MCP.exe`
from the installed or portable application folder as the command. The server
uses the same local data location as the app it came with; the portable
edition uses its own `data` folder.

The available tools list meetings, folders and local events and, with
`--allow-changes`, create, update, delete and restore meetings and create,
update and delete local events.
Meeting deletion moves the item to Trash; event deletion is permanent.
Changes require a current record from the appropriate list tool, so stale
updates are rejected. Meeting writes are disabled while meeting-folder sync
is configured, including when paused. Existing calendar pairing may later
offer local changes for upload. Contacts and cloud data are not accessible
through this server. Refresh the app to see changes. The packaged `MCP.md`
contains a configuration example and the complete tool limitations.

## Tray, startup and notifications

File > Preferences can enable **Minimize to system tray**, which is off by
default. Minimizing then hides the window; click the tray icon once to reopen
it, or use the tray menu to reopen it or exit. Closing the window, File > Exit
and Ctrl+Q quit the app. If the icon
cannot be created, the window will not hide. Previous minimize-to-tray
preferences are preserved; the former close-to-tray option no longer applies.
Preferences can also opt the current Windows user into startup at sign-in.
Reminder notifications use generic text without event details. The app must
be running and the device awake for reminders.

### Configure meeting reminders

1. Choose File > Preferences. Under **Reminder delivery**, choose the
   reminder window, Windows notifications, both, or neither. New installations
   default to both. Windows controls whether notifications appear.
2. Under **Reminder event scope**, choose all supported events or selected
   local reminders only. The latter uses reminders explicitly added to local
   events; it does not select iCloud events.
3. Enter one or more distinct lead times in minutes, separated by commas:
   `60, 30, 15` requests notices at those intervals before an event. Enter a
   default snooze interval from 1 to 1440 minutes. The initial defaults are
   15 minutes before and five minutes snooze.
4. To include supported iCloud calendar events, use **Manage iCloud account**
   in Accounts to save your account and optionally remember its app-specific password;
   background reminders require the remembered password. Then enable
   **iCloud calendar event reminders** and select all events. Background
   access is off until explicitly enabled. Choose OK to save the preferences.
5. When a reminder is due, the reminder window lists its title, source, start
   time and whether joining is available. Select it to choose **Join Meeting**,
   **Snooze**, or **Dismiss**. Join opens a supported link only when you choose
   it. Snooze accepts a different interval for that action. Dismiss stops
   further automatic notices for that occurrence; changing its start time
   reschedules it. A separately scheduled local reminder can still become due
   later. Close or Hide leaves reminders pending.
6. To review due reminders yourself, choose Calendar > **View Due Reminders**.
   Calendar > **Manage Local Reminders** manages explicitly added local reminders.
   Local reminders for the same event are combined in the reminder window.

These are Perspective Meetings notifications, not alarms saved to iCloud
Calendar or tasks in Apple Reminders; snooze and dismissal do not sync to
other devices. The app checks iCloud in the background approximately once per
minute and reports incomplete or failed refreshes. Unsupported iCloud events
may be omitted, and declined invitations are not filtered. iCloud must be
reachable, and reminders can be delayed or missed while the app is closed,
the device is asleep, or Windows suppresses notifications. Reminders expire
when their event ends. Only one app instance can run reminders for the same
data folder. Automatic reminder acknowledgement and snooze state is stored
separately from local calendar backups.

Preferences also offers a calendar date format. The default follows the
Windows regional short date; ISO (year-month-day), month/day/year and
day/month/year can be selected explicitly. Reopen calendar windows after
changing it. The date field labels show the expected format; ISO dates are also
accepted. If the Windows
format is unavailable or unsupported (for example a non-Gregorian calendar
or a two-digit year), the app says so and uses ISO instead. Times and time
zones are unchanged; saved dates and provider data remain in ISO format.

Tools > Test Notification asks before requesting a Windows notification. A
successful request does not guarantee delivery: Windows notification settings
and operating-system support determine whether it appears.

### Planned settings and quiet controls

The current build does **not** yet provide configurable notification
sounds, manual quiet mode, scheduled quiet hours, or verified app-level Do Not
Disturb detection. These are planned, not settings you can turn on today.
Windows notification settings may independently affect whether notifications
appear or make sound; the app's current behavior has not been validated against
every Windows quiet state.

The planned experience includes a categorized, keyboard-accessible Settings
window; sound selection and an explicit preview; manual and scheduled quiet
mode; and respect for Windows Do Not Disturb. Due reminders would remain
available in the app without a burst of delayed sounds after quiet time ends.
The app must still be running and the device awake unless a separately
implemented and validated background mechanism becomes available.

## Use the local calendar

Press Ctrl+Shift+C or choose **View > Events**. The calendar shows local events
in day, week, month or agenda view. It is laid out so that Tab visits only what
you use every day, in this order:

1. **Agenda date**, in the format shown beside it. Type a date and press Enter
   to go there. Ctrl+G brings you back to this field from anywhere in the
   calendar.
2. **Previous**, **Next** and **Today**. Alt+Left and Alt+Right also move back
   and forward.
3. **Calendar view** and **Calendar source**, and **iCloud calendar** when an
   iCloud source is chosen.
4. **Events**, the list of events in view.
5. **New event...**, **Open details**, **Edit event...**, **Delete event** and
   **Event actions**.
6. The read-only calendar status. F6 reads it too.

### Choices apply when you mean them

**Calendar view**, **Calendar source**, **iCloud calendar**, **Sort by** and
**Sort order** apply a new choice only when you mean it. Arrowing through a
choice previews it; the first time, the app says to press Enter or Tab to
apply it, or Escape to keep the current value. The choice applies when you
press Enter, when you Tab or click away, or when you pick it from the open
drop-down. Press Escape, or go straight to Close, to restore the previous
value; the same is true of the choices in Folder Sync and Sync Conflicts. Nothing reloads while
you are still arrowing.

### Read an event

Arrowing through **Events** only selects; it never opens anything. Press Enter
(or choose **Open details**) to show **Details for** the event: a read-only
list with one fact per line, such as when it happens, its time zone, whether it
repeats, its location, attendees, notes, reminder and calendar. Use the arrow
keys to read the lines and Ctrl+C to copy one. The meeting link is named but
never read out, and notes have web addresses, passcodes, meeting IDs and
similar private details hidden. Enter on the meeting-link line offers **Join
meeting** or **Copy link**; Enter on another line edits that field. Escape
closes the details and returns you to the same event. For iCloud events, more
details may arrive a moment later; the app says so only if you are still on
that event.

### Create and change events

Choose **New event...** (Alt+N) to open the event editor. Enter a title, an
optional meeting link, the date, and start and end times in 24-hour `HH:MM`
format. Choose **Ends the next day** for an overnight event. **Repeat** creates
a finite daily or weekly series of 2 to 366 occurrences at intervals of 1 to
30 days or weeks. You can also turn on the first reminder and choose how many
minutes before the event it appears. Press Enter or Ctrl+S, or choose
**Save**, to save. Escape closes the editor and asks first if you changed
anything.

After saving, focus moves to the new event in the list and you hear it, for
example "Event saved: Choir rehearsal, ...". To change an event, select it and
press F2 or choose **Edit event...**; to delete it, press Delete or choose
**Delete event** and confirm. When editing or deleting a recurring event, choose
one occurrence or the whole remaining series. F2 and Delete work on the list
only, so Delete still deletes text while you are typing in a field.

Join an event's saved link explicitly with **Join meeting** in Event actions
or in its details; saving and reminders never join a meeting. From a selected
meeting, Ctrl+Shift+L starts a local event and Ctrl+Shift+I starts an iCloud
event, carrying over its title and link. From the library, **Meeting > Create
Local Calendar Event from Selected Meeting** opens the editor prefilled with
that meeting's name and link. When you save a new meeting from a pasted
invitation and chose one of its dates, the app asks (No by default) whether to
open a local event for it, with the date, start time and any repeat filled in
for you to review. None of this schedules an external meeting or sends an
invitation.

### Event actions

Less frequent commands live in one menu. Open it with **Event actions**, the
Applications key or Shift+F10. Event commands come first (open, edit, delete,
join, new event, new iCloud event), followed by three submenus:

- **Go:** previous and next, Today, previous and next event (Alt+Shift+Left
  and Alt+Shift+Right), Go to date (Ctrl+G), Jump by, **Find events...**
  (Ctrl+F) and **Recurring events...**.
- **View:** Calendar view, Calendar source, Sort by, Sort order and **Choose
  columns...**.
- **Accounts and data:** Refresh calendars (F5), and backing up or restoring
  the local calendar.

**Jump by** sets how far Previous and Next move: the current view (the
default), a day, week, month or year, or to the previous or next event. At the end of a month or on leap day, jumps use
the last valid day of the destination month.

### Reminders

Calendar > Manage Local Reminders lists reminders and lets you add another
reminder for an event that already has one, edit, delete, snooze or dismiss it.
Reminders appear only while the app is running and the device is awake; they
are not guaranteed, and overdue reminders expire at the end of the event. The
calendar is local and separate from the meeting library, and uses
system-local wall time. Daylight-saving transitions and clock changes have not
been independently validated.

### Back up the local calendar

Choose **Back up local calendar...** or **Restore local calendar...** under
Event actions > Accounts and data for the calendar's separate, unencrypted
database. Restoring replaces calendar events and reminders but not meetings.
Calendar backups can include complete links and passcodes. Time-zone
conversion, monthly or indefinite recurrence and local-calendar invitations are
not supported.

The [privacy statement](PRIVACY.md) is installed with the app. Help > Privacy
Policy and the About dialog open its
[online copy](https://quillforall.org/docs/perspective-meetings/PRIVACY.html);
the app asks before opening it in a browser.

Connection credentials, synchronization journals and cached data from older
builds are not removed or revoked by this change. Some older cached data,
including meeting links, may be stored unencrypted. Use the provider's
connected-app settings to revoke access if needed; revocation does not remove
local files.

## Fastmail and other DAV accounts

Open **Preferences > Manage DAV account**, then choose **Add**. Give the
account a name, choose Fastmail or Custom DAV servers, and enter the username.
Fastmail supplies the server addresses automatically and requires an
app-specific password. Its Basic plans do not include CalDAV or CardDAV.
For another provider, enter its HTTPS CalDAV and CardDAV server URLs.

Choose **Remember password on this PC** only if you want to save it; Windows
protects saved passwords for the current Windows user. Otherwise enter it
when prompted. Repeat these steps for each account. Account changes save
separately from other preferences.

In the calendar, choose **All** under Calendar source to combine available
providers, or **DAV** to narrow the view. Choose a calendar in the calendar
filter. Accounts or events that could not be loaded are reported in the
source status; a combined view may therefore be incomplete. Use **Event
actions** to choose a default event destination, or a specific new-event
action to use another provider. DAV event changes go to the selected account
and calendar after review and confirmation.

DAV support is direct server access, not an offline two-way sync. Some event
and contact formats cannot be edited safely; conflicts and uncertain writes
require refreshing and reviewing the server before retrying. DAV data is not
included in local reminders or combined backups. Servers that require
cross-origin discovery or redirects are not supported. Fastmail and other DAV
providers have not yet been verified with live accounts.

## All Contacts

Choose **Tools > All Contacts** to see available iCloud, DAV and enabled
Google contacts together. Records stay in their original accounts; they are
not merged or copied between providers. Use the filter to show one provider
or account, and use **Enter account password** for an account whose password
was not saved. Source status reports accounts and address books that could
not be loaded.

Choose a destination before creating a contact. **Set as default for All
Contacts** remembers that selection; you can choose a different destination
for an individual contact. This default is separate from the DAV account
manager's default. Existing contacts are edited in their original provider.
The iCloud and Google views use their existing editors. DAV has a staged editor
for multiple supported fields: edit existing values, add or remove supported
entries, and reorder repeated entries before one final review. Unsupported
contact properties are preserved. The update is sent only after confirmation;
if the contact changed on the server, the full update is rejected and you must
refresh and review it before trying again.

## iCloud Calendar

Connecting and discovering calendars works through your iCloud account.
Back up important calendar data before changing it. For a source installation, run
`python -m pip install -e ".[icloud]"` from the root of your checkout, using
`py -3` instead of `python` if that is how you installed and start the app.
File > Preferences > Accounts > Manage iCloud account explains how to create an
app-specific password and saves your account email. You can optionally save
the app-specific password with Windows user-bound protection. In the portable
edition the protected account is in the portable data folder, but its password
normally cannot be opened on another PC or Windows account. Use **Find iCloud
calendars** in account settings to choose a default calendar and time zone, then save.
The app supports one saved iCloud account. Calendar > Open
iCloud Calendar opens a separate session. When both credentials are saved, it
uses the saved calendar list and moves focus to the event title; otherwise, enter
the missing credentials and choose Connect. Calendar discovery happens only when
you choose **Refresh iCloud calendars**, or when you find calendars in settings.
Calendar options start collapsed. Expand them to select or create a calendar.
The selected or saved default calendar is used when available. Saved calendar
choices may become outdated; refresh them if a calendar changes or an operation
fails. Choose Refresh events to load or reload
the selected calendar without interrupting navigation through the calendar
list. While iCloud is working, focus moves to the
read-only status field, and returns to the results when they are ready. If an
operation fails, read the status field and tab to continue. If you did not
choose to remember the password, enter it again for each session.

### Create an iCloud calendar

1. Open Calendar > Open iCloud Calendar. If your account and password are not
   saved, enter them and choose **Connect**.
2. Expand **Choose or create an iCloud calendar**, choose **Create new iCloud
   calendar**, then enter a name. Review the
   confirmation before accepting; this creates a
   calendar in your iCloud account, not just on this computer.
3. Wait for the status to say the calendar was created and selected in
   **iCloud calendar**. Choose **Refresh events** to browse it.
4. If the result is uncertain, check iCloud or Apple Calendar before trying
   again so you do not accidentally create a second calendar.

To start from a saved meeting, select it and choose Meeting > Create iCloud
Calendar Event from Selected Meeting. The unsaved draft includes its title and
link. Select an existing calendar (a single calendar is selected automatically),
or create one with **Create new iCloud calendar** in the calendar options.
Press Escape within an expanded section to collapse it and return to its heading.
For an all-day event, select **All day** and enter its first and last dates,
both inclusive. Otherwise, enter the start date, start
time, end date and end time; times use 24-hour HH:MM format. Choose the event's
IANA time zone from the dropdown or type its name; the saved default is used,
or UTC when none is set. Choose a duration to calculate the end automatically,
including overnight; choose Custom to enter the end yourself. When a duration
is selected, changing the start recalculates the end even if you edited it.
The end must be later than the start; overnight events can end at an earlier
clock time on a later date.
Choose **Create event** at the bottom of the window and review the confirmation.
You can also press Ctrl+Enter from anywhere in the iCloud window. Creation is
confirmed unless you previously chose to skip that non-invitation confirmation.

To open a prefilled draft automatically after adding a new meeting, enable
**Open an iCloud event draft after adding a meeting** in Preferences. It is
off by default. Open iCloud Calendar and successfully refresh its calendars
or complete another calendar operation to verify the connection, then close
the calendar window. The verified session remains available while the app
runs. A saved account or a Connect attempt alone is not enough. When there is
no verified session, the meeting is saved without opening a draft.

The draft contains the meeting's saved name and link; you choose the dates and
times. No event or invitation is sent automatically. Changing iCloud account
settings, turning the preference off, an iCloud operation failure, or exiting
the app ends the retained session. Connect and verify again when needed.

Eligible non-destructive confirmations can be skipped in future by selecting
**Do not show this confirmation again** and choosing Yes. File > Preferences >
**Restore confirmation prompts** shows them again. Deletion, replacement,
discarding unsaved changes and invitation confirmations always remain explicit.

### iCloud Contacts

Choose View > iCloud Contacts or press Ctrl+Alt+3 to browse an address book,
read contacts and edit supported fields, including names, organization, job
title, role, nickname, birthday, phonetic and maiden names, notes, email
addresses, phone numbers, addresses, websites, social profiles, instant
messages, labeled dates and related people.

When an account and app-specific password are saved in Preferences, Contacts
opens without showing the sign-in form. Otherwise, enter the missing account
information when prompted. The window opens quickly, and while iCloud finds
address books and downloads contacts, the **Address book**, **Search
contacts** and **Contact list** controls stay usable. The list shows
"Loading contacts…" until the contacts arrive. Contacts are accessed directly
on iCloud and are not stored as an offline address book. To open faster, the
app remembers only where your address books are (encrypted for your Windows
account) and loads the iCloud components in the background after start-up.

#### Browse and open a contact

1. If several address books are found, choose one in **Address book**. The
   arrow keys only preview a choice; press Enter, or Tab away, to switch to it.
   Escape keeps the current address book.
2. Type in **Search contacts by name or email** to filter the list. Press Down
   Arrow or Enter to move into the results. Press Escape in the search box, or
   choose **Clear search**, to show every contact again.
3. In **Contact list**, use the arrow keys to move through contacts. Arrowing
   never opens or loads a contact, and focus stays in the list.
4. Press Enter, or choose **Open selected contact**, to open the selected
   contact. When it has loaded, focus moves to its details and you hear its
   name and the number of details. If you moved elsewhere while it loaded, the
   app says the contact is open; Tab to **Details** to read it.

**Details** lists the open contact one fact per line, such as "Work email:
ada@example.org", "Home address: 12 Analytical St, London", "Birthday: January
31, 1970", "LinkedIn profile: ada-l" or "Photo: yes". A birthday without a
year reads "March 15 (no year)". Information the app cannot change ends in
"(read only)"; pressing Enter on it says it is kept unchanged when you save.
Technical vCard data, such as version numbers, IDs and photo fingerprints, is
not listed. Pressing Enter on the Photo line opens the Photo menu. Use the
arrow keys to read the lines. Ctrl+C copies the selected line's value. The
context-menu key or Shift+F10 offers **Edit this detail**, **Copy value** and
**Copy all details**. Reading details never changes the contact.

#### Edit a contact

Press F2 or Enter on a detail line to edit the contact with focus on that
detail. You can also choose **Edit contact (F2)**, or press F2 in the contact
list to open the selected contact straight into editing.

The editor is one page of sections in a fixed order: Name, Organization,
Birthday, Emails, Phones, Addresses, Websites, Social profiles, Dates, Related
people, Instant messages and Notes. Name, Organization, Birthday and Notes appear when the
contact has those fields. Use Tab and Shift+Tab to move through it; there are
no tabs to switch between.

- **Each entry's caption names it.** For example, you hear "Work email 1 of 2,
  default" or "Mobile phone". An address has a box for each part, such as "Home
  address, street" and "Home address, city". Changing the label renames the
  entry at once.
- **Change a label:** choose the entry's **Label** button, for example
  "Label: Work, email 1", or press Alt+Down in the entry's value. A menu lists
  the standard labels; choose **Custom label...** to type your own.
- **Social profiles:** each profile's caption names its service, for example
  "LinkedIn social profile", and its value is the user name. Its **Service**
  button (for example "Service: LinkedIn, social profile 1") lists X (Twitter),
  LinkedIn, Facebook, Instagram and other services; choose **Other service...**
  to type one. You can type a user name with or without @, or paste the
  profile's web address. The app updates the profile's address to match.
- **Reorder entries:** press Alt+Shift+Up or Alt+Shift+Down in an entry to move
  it, or Alt+Shift+Home to move it to the top. These keys do not switch your
  keyboard layout: Windows switches layouts only when you press Alt+Shift on
  their own. If you prefer menus, the entry's Label menu offers the same
  commands at its end: **Move up**, **Move down** and **Make default** (for
  emails, phones and addresses) or **Move to top** (for websites, dates,
  related people and instant messages). Focus stays on the entry and you hear
  its new place, for example "Moved to 1 of 3. Now the default email." To hear
  the updated caption again, press NVDA+Tab (or your screen reader's command
  to read the focused control).
- **Default entries:** emails, phones and addresses have a default: the first
  entry of the kind. When there is more than one, its caption ends in
  "default", and Details marks it "(default)". Websites, dates, related people
  and instant messages only have an order, so moving one to the top just says
  "Moved to 1 of 3." New entries can be moved before they are saved. The save
  confirmation lists the new order, for example "New email order: 1. Home: b@y
  (was 2); 2. Work: a@x (was 1).", followed by any change of default. On
  iCloud, each entry moves together with its label, and the default email,
  phone or address is marked as preferred for Apple devices. If iCloud keeps a
  different order, the status after saving names the kind, for example
  "iCloud kept a different email order; review the emails."
- **Remove an entry:** choose its **Remove** button, for example "Remove email
  1", or press Ctrl+Shift+Delete in its value. Focus moves to the next entry or
  the section's Add button. Removal is only staged: nothing is deleted until you
  save, and Escape discards it with your other edits. Ctrl+Delete and Ctrl+Z
  keep their usual text-editing meanings.
- **Add an entry:** choose **Add email**, **Add phone**, **Add address** or
  **Add website** (Dates, Related people and Instant messages have their own
  Add buttons). A new empty entry appears before the button, with the next
  unused label, and receives focus. Empty new entries are not saved.
- **Add other fields:** choose **Add other field...** to add a field such as a
  nickname, birthday or note.
- **Save:** press Ctrl+S or choose **Save changes... (Ctrl+S)**. Review the
  complete change in the confirmation dialog before anything is sent to
  iCloud. If a value is not valid, the entry's caption says why and focus
  moves to it.
- **Cancel:** press Escape or choose **Cancel editing (Esc)**. If you made
  changes, the app asks before discarding them. Escape in the editor never
  closes the window. Either way you return to Details.

Birthdays and dates use YYYY-MM-DD, or MM-DD when the year is unknown; the
Birthday caption says so. Removing an address removes the complete address
entry.
Unsupported fields remain read-only. Only vCard 3.0 contacts can be edited;
other versions, some complex cards and shared labels must be edited in Apple
Contacts.

The app preserves unchanged vCard fields, including photos, and checks the
contact's server version before saving. **New contact...** creates
a contact in the selected address book after review and confirmation.

#### Contact actions

Less common actions are in **Contact actions...**, or press the Applications
key or Shift+F10 in the contact list. They include opening or editing the
selected contact, a new contact, exporting the open contact as a vCard (.vcf)
file, reloading the open contact, **Photo** (choose, remove, save to a file or
revert a photo),
deleting the open contact, sorting ascending or descending by any column,
**Choose columns...**, copying the name or email addresses, **Refresh
contacts** and **Find address books again**.

Exported vCard files are suitable for sharing by email or importing into
Outlook, Apple Contacts or another contact application. Keep the file private
because it can contain photos and other personal details. Deleting a contact
is permanent, needs a separate confirmation and includes fields that the
editor cannot show.

Photos added on an iPhone, iPad or Mac can be replaced, removed or saved. The
Photo commands are always offered while a contact is open; if one cannot run,
for example **Remove photo** on a contact without a photo, the app says why.
**Save photo to file...** downloads the photo stored on iCloud and asks where
to save it, suggesting the contact's name in your Pictures folder with the
image's real type (usually .jpg).

To change a photo, choose a JPEG, PNG or another common image format, and
stage it or remove the existing photo. The app prepares supported images for
bounded iCloud upload and keeps staged photo changes until you review and
confirm **Save changes**. Unsupported or damaged formats are rejected rather
than sent. As with other contact changes, check iCloud before retrying an
operation whose outcome is uncertain.

If sign-in is rejected, close Contacts, check the Apple Account email and
app-specific password in Preferences, then reconnect. A failed connection does
not mean there are no matching contacts.

#### Hearing messages with a screen reader

Results such as "Copied." or "Editing Ada Lovelace. Ctrl+S saves, Escape
cancels." are spoken, and shown on a braille display, through NVDA or JAWS
without moving focus. Narrator and other UI Automation screen readers receive
them as notifications. To check which route your screen reader uses, choose
**Help > Test Screen Reader Speech**: it speaks a short phrase and then shows
how it was sent. If you ever miss a message, press F6 (View > Read Status) to
read the latest status.

### Invitations and iCloud events

Choose Select contacts for a new event to pick email addresses, or type an
address in **Recipient email address** and choose **Add email recipient**.
You can combine typed addresses and contacts, and remove individual recipients.
With Send
invitations unchecked, selected names and email addresses are saved as plain
text in the event description, not as calendar attendees; no invitations are
sent. To ask iCloud to send invitations, check the box and confirm separately
after reviewing the event and recipients. The meeting link and event details
may be shared with invitees. The app requires iCloud to advertise automatic
scheduling, and iCloud controls delivery. If an operation's outcome is
uncertain, check Apple Calendar before trying again.

Events are read and changed directly on iCloud, not copied from the local
calendar. Create, load, edit or delete supported all-day events and timed events
with an IANA time zone; the standalone editor also supports location,
description and meeting link. An existing event cannot be converted between
timed and all-day here, and all-day events need an explicit end date.
The combined agenda's iCloud editor can change the title, location, description,
meeting link, dates and supported recurrence.
The standalone iCloud editor supports daily, weekly, monthly and yearly series
with a finite occurrence count. Edits and deletions require confirmation. A
changed server version blocks the operation and requires review. Events with
unsupported recurrence or attendees cannot be
edited or deleted here, including events created with invitations. Use Apple
Calendar for those events. Selecting contacts applies to new events only;
it does not update a loaded event. Offline editing is not
available. Do not enter your main Apple Account password into Perspective
Meetings.

### Combined calendar

The View menu opens the Local, iCloud, or Combined calendar; the calendar
source control also offers All, Google, Outlook and DAV when available. **All**
combines local events with enabled providers, while **Combined** remains the
local-plus-iCloud view. Configure remote accounts in Preferences first. If a
password was not saved, enter it for the current calendar session when asked.

When viewing iCloud or Combined, use **iCloud calendar** to switch between all
calendars and a single calendar without reloading; arrow to a calendar and
press Enter to show it. Combined continues to show local events. In All, use
the provider/account/calendar filter to narrow the view; filters do not move
or delete events. The separate search and recurring-events windows search
across calendars.

Use the calendar's column controls to choose, reorder and sort displayed
columns. The event context menu provides actions and sorting. Alt+Shift+Left
and Alt+Shift+Right move to the previous or next event, starting at the selected
event or the displayed date.

Choose **Recurring events...** under Event actions > Go to browse series or individual occurrences from Local,
iCloud, or both. The view is read-only. Choose the inclusive date range for
occurrences and Refresh recurring events to load them. Unsupported patterns,
exceptions and truncated results are reported rather than silently treated as
complete; use the original calendar to make changes.

Choose **Find events...** under Event actions > Go, or press Ctrl+F in the calendar, to search titles, descriptions
and participants within an inclusive date range. Search the current source or
Local and iCloud together. Local events do not store descriptions or
participants, so those fields cannot match local events. Search reports skipped
events and limits. iCloud recurring search supports all-day, UTC and supported
IANA time-zone daily, weekly, monthly and yearly series; unsupported rules,
time zones or exceptions may be omitted. Recurring iCloud results are read-only.

The Combined and All views display supported recurring iCloud and DAV events as
read-only occurrences in the visible date range. Unsupported recurrence rules,
exceptions, ambiguous resources and unsupported event types may be omitted;
check source status for omissions. Use the provider's calendar to change or
delete those recurring events. Non-recurring remote events can be changed or
deleted after review and confirmation, subject to provider support. Use the
provider-specific **New ... event** action for event creation.

## Choose your information and settings

The calendar and contacts tables let you choose which fields are displayed
and their order. This also shapes the information presented to a screen reader.

1. In the calendar, open **Event actions**, then **View**, and choose
   **Choose columns...**. In iCloud Contacts, open **Contact actions...** and
   choose **Choose columns...**.
2. In the calendar, use the arrow keys to select a field and Space to show or
   hide it. In Contacts, select an item in the visible or hidden list and use
   **Hide selected column** or **Show selected column**. Choose **Move up**
   or **Move down** to change the order. At least one item must remain visible.
3. Choose OK to apply your choices, or Cancel to leave them unchanged. In the
   calendar, use **Sort by** and **Sort order** under Event actions > View to
   arrange the events. Contact actions provides contact sorting.
4. Browse the updated list. If the order does not suit you, open the columns
   dialog again and adjust it.

File > Preferences controls minimizing to the tray, starting at Windows
sign-in, reminder delivery, event scope, notice and snooze intervals,
background iCloud calendar reminders, automatic clipboard pasting into an
empty new-meeting link field, the optional iCloud draft after adding a meeting,
the calendar date format, and
Accounts settings for iCloud. Changes to the main Preferences
controls apply when you choose OK; Cancel leaves those controls unchanged.
Account changes are saved separately. Reopen calendar windows after changing
the date format.

Notification sounds and quiet controls are planned; they are not currently
available as preferences.

## Keyboard reference

| Shortcut | Action |
| --- | --- |
| Ctrl+N | New meeting |
| Ctrl+Shift+E or Ctrl+Shift+N | New folder |
| Ctrl+E | Focus Search |
| Escape in Search | Clear the search filter |
| Ctrl+Shift+M | Edit selected meeting |
| Ctrl+J | Explicitly join selected meeting |
| Enter in meetings | View details |
| Alt+Left in the main window | Go up one folder level |
| Ctrl+1 | Focus Subfolders |
| Ctrl+2 | Focus Meetings |
| Ctrl+R | Sync the active meeting library |
| Ctrl+Shift+R | Review sync conflicts |
| Ctrl+Alt+1 | Show Meetings view |
| Ctrl+Alt+2 | Show Events view |
| Ctrl+Alt+3 | Show iCloud Contacts view |
| Ctrl+Shift+C | Show Events view |
| Ctrl+F | Find events while the calendar is open |
| Ctrl+G in the calendar | Go to the agenda date field |
| Enter in the calendar's Events list | Show the event's details |
| F2 in the calendar's Events list | Edit the selected event |
| Delete in the calendar's Events list | Delete the selected event (asks first) |
| Applications key or Shift+F10 in the calendar | Open Event actions |
| Enter or Ctrl+S in the event editor | Save the event |
| Escape in the calendar's details | Close the details and return to the event |
| Ctrl+Shift+P | Open command palette |
| Ctrl+Comma | Open Preferences |
| Ctrl+Alt+F2 | Get Help from Support |
| F5 | Refresh the current view; also request meeting sync when active |
| F6 | Read status |
| Enter in iCloud Contacts list | Open the selected contact and show its details |
| F2 in iCloud Contacts | Edit the selected contact or detail |
| Ctrl+C in contact Details | Copy the selected detail's value |
| Alt+Down in a contact entry | Choose the entry's label |
| Ctrl+Shift+Delete in a contact entry | Remove the entry (staged until saved) |
| Alt+Shift+Up or Alt+Shift+Down in a contact entry | Move the entry up or down (staged until saved; does not switch keyboard layout) |
| Alt+Shift+Home in a contact entry | Move the entry to the top; for emails, phones and addresses this makes it the default |
| Ctrl+S while editing a contact | Review and save changes |
| Escape while editing a contact | Cancel editing (asks if there are changes) |
| Enter on a calendar choice | Apply the previewed view, source, calendar or sort |
| F1 | Context help for the focused control |
| Ctrl+Alt+U | Ask to open the project's releases page in a browser |
| Ctrl+Q | Exit |

F1 always gives help for the control you are on; Help > User Guide opens the
short in-app guide.

## Privacy and troubleshooting

- Local diagnostic logs record operation names, outcomes, timings, counts and
  selected HTTP status codes. They do not intentionally include meeting
  links, event text, account names, tokens or passwords. Logs stay on this
  device; they are rotated and older files are eventually removed. Review a
  log before sharing it, including its timestamps. Help > Open Log Folder
  opens their location.
- Meeting links and transfer files can contain passwords. Do not include
  private links in support reports. JSON exports and SQLite backups are not
  encrypted.
- If Join is unavailable, select an active meeting and check that its link is
  valid. If no application is registered for the link's scheme, Windows may
  not be able to open it.
- If import fails, check the file's version, size, UUIDs, folder references,
  names and links against the transfer specification. The 10,000,000-byte
  limit applies to the whole file.
- If a meeting seems missing, clear Search with Escape and check All Meetings
  and Trash. A restored meeting returns to the top level.
- If the app does not start, launch it from PowerShell using the same Python
  interpreter in which you installed the project. Read the displayed error;
  the batch launcher does not automatically install missing dependencies.
- If an iCloud operation reports an uncertain result, check the original
  calendar or address book before retrying. Do not retry a create or delete
  blindly.
- For a storage error, check that the local data directory is writable and that
  another process is not locking the database. Do not delete the database as
  a troubleshooting step without first safeguarding the data.
- For private help, choose **Help > Get Help from Support...** or press
  Ctrl+Alt+F2. Choose a message type, enter a subject and describe what
  happened. Expected behavior, reproduction steps, an alternate reply
  address and your screen reader are optional. The draft includes the app
  and Windows versions; it does not automatically attach logs or data.
  **Open email draft** hands the message to your mail program; you must send
  it there. If there is no configured mail program, use **Copy message** and
  paste it into your usual email service to write to
  support@community-access.org. A long message requires your permission to
  copy it to the clipboard so you can paste the complete text into the draft.
  Review the message and remove anything private before sending.

## Usage notes

Reminders require the app to be running and the device to be awake.
Meeting-folder sync does not replace a separate backup. iCloud events and
contacts are changed directly on iCloud, and uncertain network outcomes should
be checked in Apple Calendar or Apple Contacts before retrying. See the
[release notes](RELEASE-NOTES.md) and [changelog](CHANGELOG.md).
