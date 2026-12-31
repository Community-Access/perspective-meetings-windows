# Privacy statement for Perspective Meetings for Windows

Effective December 23, 2026. This statement describes Windows versions 2.1.0 to 2.2.0.
It covers the Windows app only; it is not a privacy statement for the QUILL
website or the separate Apple app.

## Who publishes the app

Perspective Meetings for Windows is published by Jeff Bishop. For privacy
questions, contact
[support@community-access.org](mailto:support@community-access.org).

## Information the app uses

Perspective Meetings is a local-first app. You can use its meeting library and
local calendar without signing in to Google or Microsoft. The app stores the
information you enter, such as meeting names and links, folder names, local
calendar event details, reminders, and preferences, on your device. A meeting
link can contain a passcode or other private information.

The standard Windows installation stores app data in your local app-data
folder. The portable edition keeps data beside the app. Diagnostic logs are
stored on your device; they record operation names, outcomes, timings, counts,
and selected HTTP status codes. The app's documentation says logs do not
intentionally include meeting links, event text, account names, tokens, or
passwords. Review any log before sharing it.

## Optional iCloud access

The current Windows release includes optional iCloud calendar and contacts
features. If you choose to connect, the app sends authentication and calendar
or contact requests directly to Apple. You can optionally save your Apple
Account email and app-specific password using Windows user-bound protection.
Calendar events are read or changed directly in iCloud; contacts are accessed
from iCloud and are not kept as an offline address book.

If you add a photo to an iCloud contact, the app sends the photo to Apple. A
JPEG or PNG photo is sent as it is, including any information stored inside
the file, such as where and when it was taken; other formats are converted
first, which leaves that information out.

If you explicitly choose to send an iCloud calendar invitation and confirm it,
Apple handles delivery to the invitees. Event details and recipient addresses
are then shared with those recipients.

## Optional Fastmail and other DAV accounts

Version 2.2.0 can connect to Fastmail and to other calendar and contact
servers that use the CalDAV and CardDAV standards. Nothing is sent until you
add an account in Preferences. The app then sends your user name, password and
the calendar or contact requests you make directly to the server you entered,
over HTTPS; that provider handles them under its own privacy terms. You can
optionally save the password using Windows user-bound protection. Account
names and server addresses are stored on your device. Events and contacts are
read and changed on the server and are not kept as an offline copy, and DAV
data is not included in local reminders or combined backups.

## Optional local MCP server

Version 2.2.0 includes Perspective Meetings MCP, an optional program that lets
an AI client you configure read and change your local meeting library and
local calendar. It never starts by itself, does not listen on a network port
and does not connect to the internet. When a client starts it, that client can
read meeting names, folders and local event details, and nothing more:

- **Links are hidden.** Meeting links can contain passcodes, so the client gets
  a meaningless code in their place, unless you add `--show-links` to its
  configuration.
- **Nothing can be changed**, unless you add `--allow-changes`. The client can
  then create, change and delete meetings and local events. This server does
  not ask you each time; your client may.

The client may send what it reads to its AI provider or keep it in its logs,
under that client's and provider's privacy terms. If you typed a link or
passcode into a meeting name or an event title, it is not hidden. The server
cannot reach your contacts, saved passwords or online calendars. Connect only
clients you trust.

## Google and Outlook status

Google Calendar and Outlook connection controls are hidden in Windows versions
2.1.0 to 2.2.0. This release does not connect to or refresh those calendars. Some
account and synchronization data from older builds may remain on the device.
Previously cached Google and Outlook event data, including meeting links, may
be unencrypted, and this release does not provide an in-app disconnect control.
Revoking an app's access in a Google or Microsoft account does not remove data
already stored on your device.

If a future Windows release enables Google or Outlook access, it should explain
the requested permissions and data handling before you connect. This statement
must be reviewed and updated before those features are made available.

## Optional My Techopolis cloud library (in development)

This section describes the upcoming sign-in option. When you choose **Sign in**,
the app gets the public Firebase configuration from perspectivemeetings.com
and sends your email and password directly to Google Firebase Authentication
for My Techopolis. It keeps sign-in tokens in memory for this session and
does not save your password. It sends an ID token to the Meetings service
over HTTPS to verify your account and sync your cloud library.

The service receives a random device identifier, change identifiers, folder
names and relationships, meeting names, full links including passcodes and
Trash state. The service encrypts the library on its servers and can decrypt
it to handle your requests. Trash is retained until you restore it. Sign-out
stops future sync and leaves the server copy intact. A request already sent
may still complete. No local meetings are uploaded just by signing in.
Copying or importing meetings into the cloud requires confirmation.

While you are signed in, the my-techopolis subfolder of the app data folder
holds a separate, unencrypted SQLite copy of that account's library. This
includes portable installations. Anyone with access to these files can read the
links. The app deletes the copy when you sign out or close it. The copy stays
in two cases: when changes are still waiting to be sent, until you sign in
again and they are sent, and when the app or computer stops unexpectedly, until
your next sign-out. Deleting is an ordinary file deletion, so recovery tools and
backups made meanwhile may still hold it. A random device identifier also stays
in the folder. You can delete the folder yourself after closing the app; that
also discards unsent changes, and does not erase online data.

## Meeting folder sync

Meeting folder sync is optional and off until you set it up. When you connect
it to a folder you choose, the app regularly writes your meeting names, links,
folder names and Trash state to that folder, in files that are not encrypted.
If the folder is synchronized by a service such as OneDrive or Dropbox, that
service copies the files to its servers and to your other devices, under its
own privacy terms. The folder keeps a history of changes, so a name or link
can remain there after you delete the meeting. Disconnect folder sync and
delete the folder's PerspectiveMeetingsSync files when you no longer want them.

## Checking for updates

The app checks for updates only when you choose **Help > Check for Updates**
and then **Check now**. It then downloads the Perspective Meetings release list
and its signature from the QUILL website, which GitHub hosts. The request
includes no account, meeting or contact information; like any web request, it
shows the website your IP address and the app's generic name. If you then
choose **Download**, the new version comes from the project's GitHub releases
and is saved in your Downloads folder. The app remembers only the release
list's sequence number on your device, so it can refuse an out-of-date list.

## When information is shared

The local calendar and local meeting library stay on your device. Optional
folder sync shares the local library through a folder you choose. The
My Techopolis option above syncs a separate cloud library. When you choose to
use iCloud, authentication and the requested calendar or contact operations go
directly between the app and Apple; for a DAV account, directly between the app
and the server you entered. If you connect an AI client to the local MCP
server, that client receives the meeting and local calendar information it
asks for. Google and Outlook access is not available
in the current release.

Backups and exports are created only when you choose those commands. They are
not encrypted and may include meeting links, passcodes, event details, or
contacts. You choose where to save and whether to share them.

The app can prepare a support email for you, but it does not send it. If you
choose to send that email, the information in it goes through your email
provider to the support address. Public issue reports on GitHub are visible to
the public; remove private information before posting.

## Storage, retention, and deletion

Your local meeting, calendar, reminder, and preference data remains on your
device until you remove it. Meetings moved to Trash can be restored until they
are permanently deleted. Deleting a local item does not delete a separate
event in iCloud or remove copies in backups or exports.

iCloud events and contacts remain in your Apple account unless you change or
delete them there. The app does not automatically delete your provider-account
data when you close the app. Some Google or Outlook data from an older build
may remain locally even though those integrations are hidden. The current
release has no in-app Google or Outlook disconnect control; revoke old access
in the relevant account's connected-app settings, and remember that revocation
does not erase local files.

The project does not operate a server copy of your local meeting library or
local calendar that it can retrieve or delete for you. Keep backups private,
and remove local app data and exported files from your device or storage
locations when you no longer need them.

## Security

The app uses Windows user-bound protection for saved provider credentials
where supported. This does not encrypt every local database, backup, or
export. In particular, backups, exports and meeting folder sync files are
unencrypted, and older Google and Outlook synchronization data may be
unencrypted. Protect your device and any files you create with the app.

## Changes and contact

This statement should be updated if the app's data practices or account
integrations change. For questions about this statement or the Windows app,
contact [support@community-access.org](mailto:support@community-access.org).
