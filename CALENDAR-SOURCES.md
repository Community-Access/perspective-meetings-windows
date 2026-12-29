# Unified calendar view

The calendar's **All** source combines the local calendar, iCloud, enabled
Google and Outlook calendars, and configured DAV accounts. **Combined** keeps
its existing local-plus-iCloud behavior. The calendar/account filter narrows
the selected remote collection; in **Combined**, local events remain visible
while an iCloud calendar is selected. Filtering is read-only and does not move
or delete events.

Remote event changes are sent to that event's original provider. Local events
use the local store. iCloud, Google, and Outlook actions retain their existing
provider-specific confirmation and feature-gate behavior. DAV event changes
first reload the selected resource from its discovered account and calendar.
Only events that load safely with a strong ETag can be edited or deleted;
events with attendees, unsupported iCalendar data, or unsafe versions are
rejected with a provider-safe explanation. DAV writes use conditional ETags,
require a separate confirmation, and are never retried automatically. A
repeating DAV event's dates cannot be edited, and deletion of a repeating
resource removes the series. DAV-created events are single events without
invitations. DAV access runs only for accounts with saved credentials; an
account without a saved password is not contacted until the user explicitly
refreshes or starts a DAV operation and supplies a session password. The
session password is not saved.

**Event actions > Global default event destination** is the destination used
by **New event...**. It is persisted with calendar-view preferences. Local and
iCloud are directly available; Google requires its enabled integration,
Outlook opens the existing saved-meeting-to-event workflow, and DAV uses the
DAV account's selected calendar when it is discovered. If no DAV collection
default is configured, the user explicitly chooses an account and calendar.
If a configured DAV account or collection is unavailable, the UI reports that
fact and requires an explicit alternate selection; it never substitutes a
different destination silently. **New DAV event...** is also available as an
alternate destination, and **New DAV event in another account/calendar...**
explicitly lets the user choose a different DAV account and collection. The
DAV account **default calendar** is a collection choice within DAV account
management, not the agenda-wide destination setting.

Google and Outlook remain subject to their existing feature flags and account
permissions. Provider data stays in memory for the agenda session and is not
copied into the local calendar.
