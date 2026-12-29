# Perspective Meetings for Windows release notes

## Perspective Meetings for Windows 2.2.0

**Fastmail and other calendar servers, one calendar for everything, and one
list for all your contacts.**

Your meetings, calendar, contacts and settings carry over unchanged. Nothing
new is turned on until you set it up.

### What's new

- **Fastmail and other DAV accounts.** Add Fastmail, or any provider with
  standard calendar and contact servers (CalDAV and CardDAV), in Preferences >
  Manage DAV account. Add as many accounts as you need. Saving a password is
  optional, and a saved one is protected for your Windows user.
- **DAV calendars and contacts.** Calendar > Open DAV Calendar browses one
  account's calendars; Tools > Open DAV Contacts adds, edits and deletes its
  contacts. Add and change DAV events from the calendar's All or DAV source.
  Changes are shown for review and sent only when you confirm; if the server
  copy changed meanwhile, nothing is overwritten.
- **All calendars together.** The **All** calendar source shows local events
  with your iCloud and DAV calendars, and the calendar filter narrows it to
  one provider, account or calendar.
- **Repeating events in combined views.** Combined and All now show
  supported repeating iCloud and DAV events for the dates you are viewing, as
  read-only occurrences. Before, Combined left repeating iCloud events out.
- **All Contacts.** Tools > All Contacts lists iCloud and DAV contacts
  together, with a filter. Contacts are never merged or copied between
  accounts.
- **A default place for new events.** Event actions can set where new events
  go: local, iCloud or a DAV calendar.
- **An optional helper for AI assistants.** Perspective Meetings MCP, installed
  beside the app, lets an AI assistant you trust read and change your meeting
  library and local calendar. It never starts by itself and does not use the
  network. A connected assistant can change or delete data without asking
  each time, and what it reads, including meeting links, may reach that
  assistant's provider. Read "Local MCP server" in the user guide first.
- **Quiet installs from QuillVille.** QuillVille installs and updates the app
  quietly and reports its progress. Running the installer yourself shows the
  same wizard as before.

### Good to know

- Fastmail and other DAV servers have not yet been tested with live accounts.
  If something does not work with your provider, please use Help > Get Help
  from Support to tell us.
- DAV accounts are not an offline copy: the app reads and writes the server
  directly. DAV events are not included in local reminders or in combined
  backups.
- Fastmail's Basic plans do not include calendar and contact server access.

### Installing

Close Perspective Meetings first, then run the installer. It installs over
2.1.2 and keeps your data. For the portable edition, extract the new ZIP to a
new folder and copy your `data` folder into it.

## Perspective Meetings for Windows 2.1.2

**Every program in the download is now signed.**

This is the same app as 2.1.1. There is nothing new to learn and nothing to
set up again: your meetings, calendar, contacts and settings stay as they are.

### Why a new number

QuillVille checks every program inside a portable download before it installs
it. In 2.1.1 only Perspective Meetings.exe was signed, so QuillVille refused
the portable edition with "the download could not be verified". In 2.1.2 every
.exe and .dll in the portable ZIP and in the installer is signed, so QuillVille
installs either edition.

- **If QuillVille would not install the portable edition**, try again: it now
  offers 2.1.2.
- **If 2.1.1 is already working for you**, 2.1.2 changes nothing you will
  notice. Installing it is optional.

### Installing

Close Perspective Meetings first, then run the installer. It installs over
2.1.1 and keeps your data. For the portable edition, extract the new ZIP to a
new folder and copy your `data` folder into it.

## Perspective Meetings for Windows 2.1.1

**Build 2 of 2.1.0.**

This is the same app as the latest 2.1.0 download, with a new number. There is
nothing new to learn and nothing to set up again: your meetings, calendar,
contacts and settings stay as they are.

### Why a new number

2.1.0 was published more than once. The latest download, from December 24,
gives every control in every window its own F1 help. Every 2.1.0 download says
"2.1.0", so a copy of an earlier one could not be told about the later one.
2.1.1 gives that build its own number.

- **If you installed 2.1.0 on December 23**, install 2.1.1 to get F1 help for
  every control. Help > Check for Updates and QuillVille both offer it.
- **If Help > Check for Updates says updates are not configured**, your copy
  is one of the earliest 2.1.0 downloads. Install 2.1.1 from QuillVille or the
  releases page, and update checks work from then on.
- **If you installed 2.1.0 on December 24 or later**, 2.1.1 changes nothing
  you will notice. Installing it is optional.

### Installing

Close Perspective Meetings first, then run the installer. It installs over
2.1.0 and keeps your data. For the portable edition, extract the new ZIP to a
new folder and copy your `data` folder into it.

## Perspective Meetings for Windows 2.1.0

**Read first. Act when you are ready.**

Many of the messages we heard after 2.0 came down to the same moment: you
pressed Down Arrow to look at something, and the app went and *did*
something. It loaded a contact, reloaded the calendar or moved your focus
somewhere else. Version 2.1.0 changes that. Moving around is now always safe,
and the app acts when you press Enter, Space, F2 or a shortcut.

### What you will notice first

- **Invitations, all at once.** Paste a complete Zoom or Microsoft Teams
  invitation into a new meeting with **Paste invitation...**. Review the
  title, choose a link and up to one date, and accept a clearly stated repeat
  if you want it. After saving, you can open a matching local calendar event to
  review.
- **Contacts you can read.** Enter opens a contact as a read-only list of
  details, one per line. F2 edits it on one page of clearly named sections,
  where every email, phone and address says which one it is. Reorder entries,
  choose the default, replace an iPhone photo or save it to a file, and edit
  birthdays without a year and social profiles.
- **A calendar with room to breathe.** About a dozen Tab stops, an event
  editor in its own window, read-only event details that keep meeting links
  and passcodes private, and one **Event actions** menu for everything else.
- **Meeting folder sync.** Share your meeting library between Windows PCs
  through a folder you choose. When two PCs disagree, nothing disappears: the
  review explains the difference and recommends a choice for you to confirm.
- **Speech that does not steal focus.** Results are spoken and brailled
  through NVDA and JAWS, and sent to Narrator as notifications. Try **Help >
  Test Screen Reader Speech**.
- **Hear about the next version.** **Help > Check for Updates** now tells you
  when a newer Perspective Meetings is out, shows what changed, and can
  download it for you and check it is the genuine file. It looks only when you
  ask, and you choose when to install.

### Fixed in this release

- F1 now answers for every control in every window, reading what the
  control does first and then what the window is for. Before, about 170
  controls, including most OK, Cancel and Close buttons and the contact
  editor's fields, only repeated the window's description.
- Opening iCloud Contacts no longer freezes the window, and the list, search
  and address book stay usable while contacts load.
- Arrowing through contacts, calendar views, calendar sources and address
  books no longer loads, reloads or prompts.
- The sync conflict review no longer shows each version's full content, which
  could include a meeting link and passcode.
- Folder changes from another PC that could not apply cleanly (two folders
  with the same name, a folder deleted while a meeting was added to it, or
  folders moved into each other) no longer wait forever as "pending". They
  are shown in a predictable place and listed for review. The first sync of a
  large library is also much faster.
- Reordering or choosing the default address works for addresses created on
  Apple devices, and the editor names the entry iCloud actually treats as the
  default.
- A contact whose name contains "&" is shown and read correctly.
- Access keys no longer clash within a window, so every Alt+letter reaches
  its control.
- An unexpected error during a background sync check no longer stops sync
  until the app is restarted.
- Going straight to Close after previewing a choice keeps what you had,
  instead of quietly applying the preview.
- Help > Privacy Policy opens a page that exists: the privacy statement, which
  is also installed with the app.

### Good to know

- Reminders work while the app is running and the computer is awake.
- Meeting folder sync is not a backup. The app cannot confirm that your cloud
  provider uploaded a change or that another PC received it. The shared
  folder contains private meeting links.
- iCloud events and contacts are changed directly on iCloud. If the outcome
  of an operation is uncertain, check Apple Calendar or Apple Contacts before
  trying again.
- Google and Outlook integrations remain hidden in this release.
- Narrator support is new in this release. If you miss a message with any
  screen reader, press F6 to read the latest status.
- The app does not install updates automatically. Copies of 2.0.0, and of
  2.1.0 downloaded before this refresh, cannot check for updates at all; the
  releases page and QuillVille are how they hear about new versions.
- Perspective Meetings is open source under the MIT License. The components it
  is built on keep their own licences, listed in THIRD-PARTY-NOTICES.txt.

### Get Perspective Meetings 2.1.0

Choose the [Windows installer](https://github.com/Community-Access/perspective-meetings-windows/releases/download/v2.1.0/Perspective-Meetings-2.1.0-setup.exe)
or the [portable ZIP](https://github.com/Community-Access/perspective-meetings-windows/releases/download/v2.1.0/Perspective-Meetings-2.1.0-portable.zip).
The installer, the app and its libraries are digitally signed. Check the
downloads against `SHA256SUMS.txt` on the releases page if you like.

**Upgrading from 2.0.** Close Perspective Meetings and run the 2.1.0
installer; it installs over 2.0 and keeps your meetings, calendar and
settings. For the portable edition, extract the new ZIP to a new folder and
copy your existing `data` folder into it, as described in
[Upgrade from an earlier version](USER-GUIDE.md#upgrade-from-an-earlier-version). Keep the old folder until you have checked the
new one.

Read the [user guide](USER-GUIDE.md), see [what's new](WHATS-NEW.md), or
browse the [changelog](CHANGELOG.md) for every change.

## Made together

Perspective Meetings for Windows is a partnership with
[Techopolis](https://techopolis.app/), building on the original Apple app by
Michael Doise. Thank you to Michael Doise, Taylor Arndt and the Techopolis
team for their work and innovation, and to Michael Babcock for his tremendous
and valued feedback. Thank you to everyone in the community whose ideas and
experience help make software more welcoming.

From all of us: may your next meeting link be exactly where you left it.

## Windows 2.0.0 reference

**A little less searching. A lot more getting together.**

The book club starts in five minutes. The link is in an email somewhere, the
calendar is in another place, and the person you wanted to invite is in your
contacts. Sound familiar?

Perspective Meetings brings those pieces closer together. It is a free
Windows app made with blind and low-vision people in mind: a place to find
your meeting links, keep a local calendar, and work with supported iCloud
calendars and contacts using your keyboard and screen reader.

### Find the meeting, not the scavenger hunt

Save a meeting link once and put it somewhere that makes sense to you: a
folder for work, one for friends, another for your choir. Make folders inside
folders, move or rename them, and find a meeting or folder by name. When two
meetings have the same name, their paths help you tell them apart.

Look at the details without joining by accident. When you are ready, choose
**Join**. If you delete a meeting by mistake, Trash gives you a way to bring
it back.

New folders stay selected so you can make another. **Ctrl+Shift+N** makes a
folder, **Alt+Left** takes you up a level, and **Ctrl+E** takes you to
Search. Less hunting for buttons; more getting on with your day.

### Make room on your calendar

Your local calendar lives on your computer, with no Outlook account or
sign-in required. Browse by day, week, month or agenda, save a meeting link
with an event, and set reminders. You can make overnight events and finite
daily or weekly repeats, too.

Choose a reminder window, a Windows notification, both, or neither. Snooze
or dismiss a reminder, or choose **Join** when it is time. Reminders work
while Perspective Meetings is running and your computer is awake.

### Bring iCloud along

If you use iCloud, connect your Apple Account with an app-specific password
to browse supported calendar events and contacts on Windows. Set a default
calendar and time zone, or choose a calendar when you need one. Refresh the
lists when you ask; there is no need to wait for a refresh every time you
start a new event.

Choose a meeting length and the end time follows. Find people by name or
email, and decide whether to invite them. Invitations are optional and
confirmed separately; iCloud handles delivery. Without an invitation, the
selected contact details are added as text to the event description.

You can create a calendar, work with supported events, and edit supported
fields on existing contacts. Some event, recurrence and contact formats
cannot be edited here; the [user guide](USER-GUIDE.md#icloud-calendar)
explains which ones.

### Keep what matters

**File > Back Up...** gathers your choices into one ZIP: your meeting
library, local calendar events, iCloud events and iCloud contacts. You can
choose an event date range. Import and export are also available when you
want to move or share meeting entries.

Your backup is **not encrypted** and can contain private links, passcodes,
events and contacts. Keep it somewhere private. Restoring a combined backup
replaces the selected *local* library or calendar; it does not restore data
to iCloud. A date-limited local calendar backup omits other events, and
restoring it replaces the whole local calendar. Read the
[backup guidance](USER-GUIDE.md#back-up-your-data) before restoring.

### Make it feel like yours

Choose and arrange the calendar and contact columns you want. Pick a date
format, reminder settings and whether the app starts with Windows or uses
the system tray. Let the app offer a copied meeting link when the field is
empty. You can remember eligible confirmation choices and bring those
prompts back later; important choices such as sending invitations or replacing
data still ask.

Prefer to search for a command? Press **Ctrl+Shift+P**. Need a hand with the
control you are using? Press **F1** in an app window. The
[keyboard reference](USER-GUIDE.md#keyboard-reference) has more ways to get
around.

### When you need a person

Choose **Help > Get Help from Support...**, or press **Ctrl+Alt+F2**, to
prepare an email to support@community-access.org. Your email program opens
the message for you to review and send. Use webmail? You can copy the
message instead. The app does not send it for you.
