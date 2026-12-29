# DAV accounts

In Preferences, choose **Manage DAV account** to add multiple Fastmail or
custom DAV accounts, including multiple accounts at the same provider. Give
each a name and separate HTTPS CalDAV and CardDAV server URLs. A password is
optional to save; when saved, Windows DPAPI protects it for the current Windows
user and PC. If not saved, the app asks for it when opening a DAV browser. Use
an app-specific password when your provider requires one. Existing single-account
settings migrate into the same protected file on first access.

The account manager can save DAV-specific default accounts and collection URLs
for events and contacts. Enter each actual calendar or address book URL; only
its HTTPS origin is validated, not whether the collection exists or is writable.
The DAV browser selects the configured collection when it appears in discovery;
if it is missing, choose another explicitly. The **All Contacts** view has a
separate default destination.

Use **Calendar > Open DAV Calendar** to choose an account and calendar and
refresh event summaries. Use **Tools > Open DAV Contacts** to choose an account
and address book and refresh contact names and email addresses. The calendar
browser is read-only; it cannot create, edit, or delete events. The contacts
browser can create a basic contact, load and review a contact, edit multiple
supported fields in one staged session, or delete the loaded contact. A
confirmed edit can add, remove, or reorder supported fields; unsupported
properties are preserved. Deletion removes the entire contact, including
fields not shown in full.
Changes use conditional requests; a missing strong contact version blocks
editing and deletion. A stale version blocks the entire staged update. Refresh
after a change or an uncertain result and review the server state before
retrying. Unsupported contact fields cannot be edited and are preserved during
supported edits.

The combined calendar can display DAV events alongside other enabled calendar
sources and provides separate create, edit and delete actions for supported
DAV events. Supported recurring DAV events are shown as read-only occurrences
in the displayed range; changing or deleting an occurrence is not offered.
**Tools > All Contacts** displays contacts from configured DAV,
iCloud and enabled Google accounts without merging the underlying records.
Use its provider or account filter to narrow the list. iCloud and Google use
their existing editors. DAV uses a staged editor for all supported existing
and new fields, with one final review and conditional save. Unsupported DAV
properties remain unchanged. Both views report accounts and data that could
not be loaded.

These are direct server operations, **not offline two-way sync**. DAV data is
not copied into local contact storage, reminders, or combined backups.

Requests go directly to the configured server. Credentials and discovered
resources are restricted to each configured HTTPS origin, including its port;
cross-origin discovery and redirects are rejected. Servers requiring
cross-origin discovery or redirects are not supported. The existing iCloud host
policy is unchanged.

Fastmail and other DAV services have not been verified with live accounts.
Provider compatibility, conditional-write behavior and individual data
formats are not guaranteed; unsupported entries may not display or be
editable. Back up important data before testing.

## Calendar editing backend

The DAV calendar backend provides `load_event(client, event_url)`,
`create_event(client, calendar_url, values)`,
`update_event(client, snapshot, changes)`, and `delete_event(client, snapshot)`.
The existing DAV browser remains read-only. Integrations must load and review
the event, obtain explicit user confirmation, and use the same live client for
the snapshot and its update or deletion. Reload after reconnecting or changing
an event. The snapshot contains a resource URL, strong ETag and event details;
the caller must retain the account and calendar identity separately.

Creation requires `title`, `start`, `end` and `zone`, with optional `all_day`,
`location`, `description` and `meeting_url`. Timed values use
`YYYY-MM-DD HH:MM` and an IANA zone; all-day values use `YYYY-MM-DD` and an
exclusive end date. New events do not repeat or send invitations. The chosen
collection must exactly match a freshly discovered calendar. Creation uses a
new random resource URL and `If-None-Match: *`.

Updates support the title, location, description and meeting link, plus start
and end together for non-recurring events without changing their time zone or
all-day type. Untouched raw iCalendar content is preserved byte-for-byte.
Events with attendees, organizers, recurrence-exception components, unsupported
date representations or missing strong ETags are refused. Unsupported property
parameters are not rewritten. Updating or deleting uses `If-Match`; a conflict
requires refresh and review. For an uncertain network result, refresh before
retrying. Correctness still depends on the server honoring HTTP preconditions;
no live provider has been tested.
