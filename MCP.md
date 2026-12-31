# Local MCP server

The optional stdio MCP server lets a trusted AI client read the current Windows
user's local meeting library and local calendar and, if you allow it, change
them. It does not start with the app, listen on a network port, access
credentials, or call cloud APIs. Only configure clients and models you trust.
Tool results include meeting names and event details; your client may send them
to its model provider, retain them in logs, or expose them to other extensions.
Protect the client configuration and backups accordingly.

## Choose what the client may do

By default the client can only read, and meeting links are hidden, because a
link can contain a passcode. Two options in `args` give it more:

- `--allow-changes`: create, update, delete and restore. The server does not
  ask before each change. Without this option the changing tools are not
  offered, and a call to one is refused.
- `--show-links`: real links in `url` and `meeting_link`. Without it, each link
  is a code such as `hidden:3f2a...`. Send the code back unchanged in an update
  to keep the saved link, or send a new link to replace it. A code works only
  until the server stops. Names and titles are never altered, so a passcode
  typed into one is still visible.

To allow both, use `"args": ["--allow-changes", "--show-links"]`. Any other
option stops the server.

## Configure a client

Use the client's MCP server configuration interface. For an installed app,
an example JSON server entry is:

```json
{
  "mcpServers": {
    "perspective-meetings": {
      "command": "C:\\Users\\YOUR-USER\\AppData\\Local\\Programs\\Perspective Meetings\\Perspective Meetings MCP.exe",
      "args": []
    }
  }
}
```

Replace the path with the actual installed executable. For the portable
edition use `Perspective Meetings MCP.exe` beside the app executable and
portable marker. For a source checkout, use the absolute path to the Python
interpreter where the project is installed and use
`"args": ["-m", "perspective_meetings.mcp_server"]`, followed by any options. In an editable checkout
the module must be installed with `python -m pip install -e .`, or the client
must start with the Windows source directory on its Python module path.
Keep stdout reserved for MCP; diagnostics go to stderr.

The installed/source server uses `%LOCALAPPDATA%\Perspective Meetings`;
the portable executable uses the adjacent `data` directory. It uses the same
SQLite stores, schema checks, validation and locking as the app. It can run
alongside the app or other server processes. Refresh the app's view (F5) to
see external changes. A busy database can cause a tool error; retry after
checking the current data. No arbitrary database paths are accepted.

## Capabilities and consequences

The server supports MCP protocol versions 2025-03-26 and 2024-11-05 over
newline-delimited UTF-8 JSON-RPC stdio, `initialize`, `ping`, `tools/list` and
`tools/call`. It accepts messages up to 1 MiB; oversized or incomplete input
closes the connection. It exposes:

* `list_folders`, `list_meetings` (optional `include_deleted`),
  `create_meeting`, `update_meeting`, `delete_meeting`, and `restore_meeting`.
  Deleting moves a meeting to Trash; restoring moves it to the root. Folder
  IDs are obtained from `list_folders`; null denotes the root.
* `list_events` for an inclusive date range, `create_event`, `update_event`
  and `delete_event` for local calendar events. Dates are `YYYY-MM-DD`, times
  are system-local wall times `HH:MM`; specify `overnight` and `meeting_link`.
  Creation is a single nonrecurring event without a reminder. Updates and
  deletes affect one occurrence, not the whole recurring series. Editing
  retains reminders, but changing the start resets reminder state; deletion
  permanently deletes the occurrence and its reminders.

Updates, deletes and restores require the **complete unmodified record** from
the relevant list tool in `expected`. The server compares it while holding
the SQLite write lock and fails on a stale or missing record. Read again before
retrying; never blindly replay an old operation. Edits replace the explicitly
specified fields, rather than performing a partial update. Meeting folder
changes are not supported. The server cannot create or edit reminders,
recurrence rules, accounts, preferences, contacts, or cloud events.

Meeting writes are refused if shared-folder meeting sync is configured, even
when it is paused, to avoid silently publishing MCP changes. Enabling sync
later may publish existing library data, including earlier MCP changes.
Calendar changes are local, but existing explicit Google event pairing may later offer those
changes for review and upload through the app; do not approve such an upload
if it is not intended. Separately configured filesystem backup or sync software
may copy local database files. The server has the Windows permissions of its
client and does not provide an authentication boundary between local programs.
Back up private data securely before granting write access.
