# Windows accessibility and compatibility checks

Use fictional links such as `https://example.org/one` and `https://example.org/two`. Run these checks with the keyboard alone and again with Narrator or NVDA.

1. Save two meetings called Standup in Home and Work. Restart the app and verify both folder paths are announced.
2. Open details without launching a browser. Edit a name and cancel. Check that the name is unchanged and focus returns to the selected meeting.
3. Join one meeting. Verify that only the selected link opens.
4. Delete a meeting. Verify it disappears from search. Restore it from Trash and confirm it appears once at the top level.
5. Run the [JSON round-trip check](transfer.md) with the [sample file](meetings-v1.json). Importing must never open a link.
