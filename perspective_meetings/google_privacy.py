"""Google authorization disclosures and public project links."""

PRIVACY_URL = "https://jeffbishop.com/perspective-meetings/privacy-policy.html"
HOMEPAGE_URL = "https://jeffbishop.com/perspective-meetings/"

COMMON = (
    "\n\nData use: Perspective Meetings sends requests directly to Google using your "
    "account authorization. Sign-in opens your browser and verifies your Google "
    "account identity. Windows protects the saved desktop client ID, client secret, "
    "and tokens for this Windows user. Disconnecting a permission removes only its "
    "local grant; another feature may retain a shared token with that permission. "
    "Removing the account removes all shared local grants and the saved "
    "client credentials. Neither action revokes Google's permission; revoke it in "
    "your Google account settings. Legacy token files are managed separately. "
    "The privacy policy was unavailable when last checked on 15 December 2026; "
    "the planned address is "
    + PRIVACY_URL
    + ". This consent covers the data use and permissions described here, not agreement "
      "to a privacy policy.\n\nDo you agree to this data use and the requested permissions and want to "
      "continue to Google sign-in? Choose Yes to agree or No to cancel."
)

CALENDAR_BETA = (
    "Event details are held in memory, not saved for offline use. The app reads "
    "your calendar list and events from the calendar you select, and sends event changes you explicitly confirm "
    "to Google. Changes can affect shared calendars and guests; Google may send "
    "notifications even when disabled. No local calendar is synced."
)
CALENDAR_READ = (
    "The app reads your calendar list and events from the calendar you select; event details are not saved for "
    "offline use. No local events are uploaded."
)
CONTACTS = (
    "Google grants access to read and change your Google contacts, not just a "
    "selected contact. The app reads contacts for display and sends only contact "
    "changes you explicitly confirm to Google. Contacts are held in memory and "
    "are not synced with local or iCloud contacts or saved for offline use."
)
