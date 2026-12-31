# Perspective Meetings for Windows

Perspective Meetings for Windows 2.2.0 is a local-first wxPython app. Create
and organize meeting links, search by name or folder, view details, explicitly
join, move meetings to Trash and restore them. The local calendar supports day,
week, month and agenda views, event editing and in-app reminders while the app
is running. The native menu bar and command palette share the same actions.

An optional local MCP server lets trusted clients read meeting and local
calendar data and, if you allow it, change it. See [MCP setup and security](MCP.md).
Perspective Meetings also supports multiple Fastmail and custom DAV accounts;
see [DAV setup and limitations](DAV-IMPLEMENTATION.md). Live provider
compatibility has not yet been verified.

Developed in partnership with Techopolis, this Windows companion would not be
possible without the team's original work and innovation. Read the
[partnership and Techopolis attribution](USER-GUIDE.md#partnership-and-techopolis),
including Apple source and related project links. QUILL family integration
alongside QUILL Tasks is planned; it is not implemented, and this app does not
currently require QUILL or share its data.

Commands that require a selected meeting are disabled until one is selected;
the palette shows why an unavailable command cannot run. Help > Check for
Updates checks, only when you ask, whether a newer version is listed in the
signed release list on the QUILL website, and can download and verify it;
Help > Open Project Releases Page asks to open the website instead. Meeting > Create Local Calendar Event from Selected Meeting
opens an unsaved local-event draft, not an external meeting invitation.

File > Import Meetings and Export Meetings use the Perspective Meetings
version 1 JSON transfer format.
Import preserves local records, including meetings in Trash; export includes
active meetings and folders. JSON transfers contain full links and are not
encrypted.
The [synthetic transfer export](examples/iphone-test-export.json) shows the format
and contains no real meeting links or passcodes.

## My Techopolis cloud library (in development)

Choose **File > Sign in to My Techopolis** to open the same meetings, folders
and Trash as [Perspective Meetings on the web](https://perspectivemeetings.com).
Use a verified email and password. Changes sync automatically during this session.
The local library and Windows folder sync remain separate. **Copy Local Meetings
to Cloud** previews additions before you upload private links. **Sign out of
My Techopolis** returns to local meetings and removes the readable copy from
this PC, unless changes are still waiting to be sent.

See [cloud sync and conflict review](USER-GUIDE.md#use-my-techopolis) and the
[privacy notes](PRIVACY.md#optional-my-techopolis-cloud-library-in-development).
This client uses the [Meetings v1 API](https://github.com/Techopolis/perspective-meetings-web/blob/main/docs/sync.md).
No additional Python packages or developer credentials are required.

## Run from source

On Windows, install Python 3.10 or later, then open a PowerShell terminal in
the root folder of your checkout. Install the project and run it:

```powershell
python -m pip install -e .
python -m perspective_meetings
```

If `python` is unavailable but `py` is installed, replace `python` in both
commands with `py -3`. Use the same interpreter for installing and running.
For a complete beginner walkthrough, see
[Run the application](USER-GUIDE.md#run-the-application).

For iCloud calendar and contacts access, install optional dependencies
with `python -m pip install -e ".[icloud]"`. Back up important calendar and
contact data before making changes. See
[iCloud instructions](USER-GUIDE.md#icloud-calendar).
Preferences Accounts lets you choose a default iCloud calendar (or choose one each
time) and an IANA time zone for new events. In the iCloud calendar window,
refresh the calendar list and event list on demand. New timed events offer
15-, 30-, 45-, 60-, 90- and 120-minute durations, or a Custom end time.
The 2.1.0 update adds supported all-day calendar events, contact creation,
confirmed contact deletion and prepared JPEG/PNG photo changes. An optional
setting opens an unsaved iCloud calendar draft after adding a meeting if a
verified session is already connected. Windows meeting-folder sync is available
through Preferences for users who choose a shared local or synchronized folder.

In New Meeting, choose **Paste invitation** to preview a full Zoom or Microsoft
Teams invitation. Parsing is local; review the link and choose at most one
occurrence. A repeat the invitation states plainly is offered for you to
confirm; unclear repeats and end times are not imported. Standalone meeting
links still work.

In iCloud Contacts, arrowing through the list never loads a contact. Enter
shows a read-only list of the contact's details; F2 edits it on one page of
named sections, with Ctrl+S to review and save. In the calendar, view and
source choices apply when you press Enter, and less frequent commands are in
one Event actions menu.

After installing dependencies, double-click [run.bat](run.bat) to start the
app from source. The launcher reports missing Python or wxPython; it does not
install dependencies.

The database is stored in `%LOCALAPPDATA%\Perspective Meetings`. **File >
Back Up...** creates an unencrypted ZIP; choose any combination of the meeting
library (including folders and Trash), local calendar events and reminders,
iCloud calendar events, and iCloud contacts. Event dates are an inclusive
range; local events use local dates and iCloud events use the saved default
iCloud time zone. Recurring local series are complete, and some complex iCloud
resources may include data outside the selected range.

**File > Restore Combined Backup...** can replace the entire meeting library
and/or local calendar from a ZIP, with a separate confirmation. It does not
restore iCloud events or contacts. A date-limited local-calendar backup does
not include events outside its range, so replacing the calendar loses its
other current events. The SQLite library restore, calendar-only backup and
restore, and contact export remain available. ZIP, database backup and export files are not encrypted and
can contain meeting links, event details or contacts; keep them private.
File > Preferences enables optional tray, startup and notification features.
See [calendar instructions](USER-GUIDE.md#use-the-local-calendar).
Eligible non-destructive confirmation prompts can be remembered individually;
use **Preferences > Restore confirmation prompts** to show them again.
Deletion, data replacement and invitation confirmations remain explicit.

## Keyboard

- `Ctrl+N`: New meeting; `Ctrl+Shift+E` or `Ctrl+Shift+N`: New folder.
- `Ctrl+E`: Focus Search; `Ctrl+Shift+M`: edit the selected meeting;
  `Ctrl+J`: explicitly join it.
- `Escape` in Search: clear the filter.
- `Enter` in the meetings list: view details without joining.
- `Alt+Left`: go up one folder level in the main window.
- `Ctrl+1`: focus Subfolders; `Ctrl+2`: focus Meetings.
- `Ctrl+Shift+C`: open the calendar.
- In the calendar, `Ctrl+G`: focus Go to date; `Alt+Left` and `Alt+Right`:
  jump backward or forward by the selected interval.
- `Ctrl+Shift+P`: Search and run commands; `F1`: offline context help in app windows.
- `Ctrl+Alt+F2`: prepare an email to support in your mail program.
- `F5`: Refresh; `F6`: read status; `Ctrl+Q`: exit.
- `Ctrl+Alt+U`: open the releases page with confirmation.

Use the Location list to select a folder, the top level, all meetings, or
Trash. New folders are created inside the selected folder; otherwise they are
created at the top level. The new folder is selected in Subfolders without
opening it. Browse direct children in Subfolders; use Edit or
the subfolder context menu to rename, move or delete a folder. A folder cannot
be moved inside itself or a descendant. Deleting a folder promotes its contents
to its parent. Restored meetings return to the top level.
Subfolder counts include active meetings directly in each folder, not meetings
in nested folders or Trash. Each location remembers its selected meeting while
the app is running.

## Development

Run `python -m pytest` from this directory. If pytest is not installed in the
chosen Python environment, install it with `python -m pip install pytest`
(or use `py -3` for both commands). Test the keyboard workflow with NVDA
and Narrator on Windows; automated tests do not establish screen-reader
accessibility. In each screen reader, navigate into and out of a folder and
check that its location and counts are announced; also check Ctrl+1, Ctrl+2,
and single-click tray restore. Native Windows file dialogs and message boxes do not guarantee
app-specific F1 help.

**Help > Get Help from Support...** prepares an email to
support@community-access.org; review and send it in your mail program, or
copy the message for webmail. The app does not send it directly.

Reminders require the app to run and the device to be awake.
Calendar events use local date and time; finite daily and weekly recurrence and
overnight events are supported, but time-zone conversion is not. See the
[shared behavior](docs/behavior.md) and [testing guidance](docs/testing.md).

For detailed instructions, see the [user guide](USER-GUIDE.md),
[what's new](WHATS-NEW.md),
[release notes](RELEASE-NOTES.md) and
[changelog](CHANGELOG.md).

Read the [Perspective Meetings 2.1 announcement](ANNOUNCEMENT.md).

## Accessibility and license

Read our [accessibility commitments and reporting guidance](ACCESSIBILITY.md).
We are adopting the
[Open Source Accessibility Framework](https://open-source-accessibility.github.io/Open-Source-Accessibility-Framework/)
as an ongoing improvement process, not a certification.
Our [framework progress tracker](https://github.com/open-source-accessibility/Open-Source-Accessibility-Framework/issues/68)
records the work publicly.

Perspective Meetings is open source under the [MIT License](LICENSE).
Third-party components keep their own licenses; the
[third-party notices](THIRD-PARTY-NOTICES.md) list what a build ships, and
every build carries their full texts in its `licenses` folder.

Read the [privacy statement](PRIVACY.md) for what the app stores, what it
sends, and when.
