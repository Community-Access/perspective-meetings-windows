"""Local, stdio-only MCP access to meeting and calendar data.

Read-only, with links hidden, unless the person's own client configuration says
otherwise: ``--show-links`` and ``--allow-changes``.
"""

import hashlib
import hmac
import json
import secrets
import sqlite3
import sys
from contextlib import contextmanager

from .calendar_store import CalendarStore
from .folder_sync_journal import configured
from .library import Library
from .runtime_paths import meeting_database_path

MAX_LINE = 1024 * 1024
VERSIONS = ("2025-03-26", "2024-11-05")
LINK_FIELDS = ("url", "meeting_link")
HIDDEN = "hidden:"


class Access:
    """What the person allowed in the client's configuration. Nothing here is on by default."""

    def __init__(self, *, changes=False, links=False):
        self.changes = changes
        self.links = links
        self._key = secrets.token_bytes(32)  # tokens mean nothing outside this process

    @classmethod
    def from_arguments(cls, arguments):
        known = {"--allow-changes", "--show-links"}
        if set(arguments) - known:
            raise ValueError("Unknown option. Use --allow-changes, --show-links or neither.")
        return cls(changes="--allow-changes" in arguments, links="--show-links" in arguments)

    def tools(self):
        return {name: tool for name, tool in TOOLS.items()
                if self.changes or tool["annotations"]["readOnlyHint"]}

    def _token(self, link):
        return HIDDEN + hmac.new(self._key, link.encode("utf-8"), hashlib.sha256).hexdigest()[:32]

    def view(self, record):
        """A record as this client may see it. The token still shows that a link changed."""
        if self.links:
            return record
        return {key: self._token(value) if key in LINK_FIELDS and value else value
                for key, value in record.items()}

    def link(self, value, saved=None):
        """The link to store: the saved one when the client handed back its token."""
        if saved and value == self._token(saved):
            return saved
        if value.startswith(HIDDEN):
            raise ValueError("That hidden link does not belong to this record. List it again.")
        return value


class LocalLibrary(Library):
    guard = None

    @contextmanager
    def _write(self, **kwargs):
        with super()._write(**kwargs):
            if self.guard is not None:
                # Check under the same SQLite write lock as the mutation.
                if configured(self._db):
                    raise ValueError("Meeting writes are disabled while folder sync is configured.")
                self.guard()
            yield


class LocalCalendar(CalendarStore):
    guard = None

    @contextmanager
    def _write(self):
        with super()._write():
            if self.guard is not None:
                self.guard()
            yield


STRING = {"type": "string", "minLength": 1}
NULLABLE = {"type": ["string", "null"]}
BOOL = {"type": "boolean"}
OBJECT = {"type": "object"}


def spec(description, properties=None, required=(), *, readonly=False, destructive=False):
    schema = {"type": "object", "properties": properties or {}, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return {"description": description, "inputSchema": schema, "annotations": {
        "readOnlyHint": readonly, "destructiveHint": destructive,
        "idempotentHint": readonly, "openWorldHint": False,
    }}


MEETING_FIELDS = {"name": STRING, "url": STRING, "folder_id": NULLABLE}
EVENT_FIELDS = {
    "title": STRING, "date": STRING, "start": STRING, "end": STRING,
    "overnight": BOOL, "meeting_link": {"type": "string"},
}
TOOLS = {
    "list_folders": spec("List local meeting folders.", readonly=True),
    "list_meetings": spec("List local meetings, optionally including Trash.",
                          {"include_deleted": BOOL}, readonly=True),
    "create_meeting": spec("Create a local meeting; folder_id null means the root.",
                           MEETING_FIELDS, ("name", "url")),
    "update_meeting": spec("Replace an active meeting only if expected matches the listed snapshot.",
                           {"expected": OBJECT, **MEETING_FIELDS},
                           ("expected", "name", "url", "folder_id"), destructive=True),
    "delete_meeting": spec("Move an active meeting to Trash if expected matches.",
                           {"expected": OBJECT}, ("expected",), destructive=True),
    "restore_meeting": spec("Restore a trashed meeting to the root if expected matches.",
                            {"expected": OBJECT}, ("expected",)),
    "list_events": spec("List local calendar events in the inclusive date range (YYYY-MM-DD).",
                        {"start_date": STRING, "end_date": STRING},
                        ("start_date", "end_date"), readonly=True),
    "create_event": spec("Create one local event, with local wall times HH:MM; no reminder.",
                         EVENT_FIELDS, tuple(EVENT_FIELDS)),
    "update_event": spec("Replace one occurrence if expected matches; reminders are retained.",
                         {"expected": OBJECT, **EVENT_FIELDS},
                         ("expected", *EVENT_FIELDS), destructive=True),
    "delete_event": spec("Permanently delete one occurrence and its reminders if expected matches.",
                         {"expected": OBJECT}, ("expected",), destructive=True),
}


def validate_arguments(schema, args):
    if not isinstance(args, dict):
        raise TypeError("Arguments must be an object.")
    properties = schema["properties"]
    if set(args) - set(properties) or set(schema.get("required", ())) - set(args):
        raise ValueError("Missing or unexpected arguments.")
    for key, value in args.items():
        typ = properties[key]["type"]
        kinds = [typ] if isinstance(typ, str) else typ
        valid = (("string" in kinds and isinstance(value, str))
                 or ("null" in kinds and value is None)
                 or ("boolean" in kinds and isinstance(value, bool))
                 or ("object" in kinds and isinstance(value, dict)))
        if not valid or (isinstance(value, str) and len(value) < properties[key].get("minLength", 0)):
            raise ValueError(f"Invalid argument: {key}.")


def expected_guard(expected, current):
    if not isinstance(expected.get("id"), str) or current(expected["id"]) != expected:
        raise ValueError("The record changed or no longer exists; list it again before retrying.")


def execute(name, args, path, access):
    if name not in TOOLS:
        raise ValueError("Unknown tool.")
    if name not in access.tools():
        raise ValueError("Changes are not allowed. The person using this computer can add "
                         "--allow-changes to this server's arguments.")
    validate_arguments(TOOLS[name]["inputSchema"], args)
    if "expected" in args and not isinstance(args["expected"].get("id"), str):
        raise ValueError("Expected must be a complete snapshot returned by a list tool.")
    if name in {"list_folders", "list_meetings", "create_meeting", "update_meeting",
                "delete_meeting", "restore_meeting"}:
        store = LocalLibrary(path)
        try:
            if name == "list_folders":
                return store.list_folders()
            if name == "list_meetings":
                return [access.view(m) for m in store.list_meetings(args.get("include_deleted", False))]
            expected = args.get("expected")

            def saved(ident):
                return next((m for m in store.list_meetings(True) if m["id"] == ident), None)

            def seen(ident):
                record = saved(ident)
                return record and access.view(record)

            def guard():
                if expected is not None:
                    expected_guard(expected, seen)
            store.guard = guard
            if name == "create_meeting":
                return {"id": store.add_meeting(args["name"], access.link(args["url"]), args.get("folder_id"))}
            if name == "update_meeting":
                url = access.link(args["url"], (saved(expected["id"]) or {}).get("url"))
                store.edit_meeting(expected["id"], args["name"], url, args["folder_id"])
            elif name == "delete_meeting":
                store.delete_meeting(expected["id"])
            else:
                store.restore_meeting(expected["id"])
            return {"id": expected["id"]}
        finally:
            store.close()
    store = LocalCalendar(path)
    try:
        if name == "list_events":
            return [access.view(e) for e in
                    store.list_events_range(args["start_date"], args["end_date"])]
        expected = args.get("expected")
        def guard():
            if expected is not None:
                expected_guard(expected, lambda ident: access.view(store.get_event(ident)))
        store.guard = guard
        if name == "delete_event":
            store.delete_event(expected["id"])
            return {"id": expected["id"]}
        values = (args["title"], args["date"], args["start"], args["end"])
        saved_link = store.get_event(expected["id"])["meeting_link"] if expected else None
        options = {"overnight": args["overnight"],
                   "meeting_link": access.link(args["meeting_link"], saved_link)}
        if name == "create_event":
            return {"id": store.add_event(*values, **options)}
        store.edit_event(expected["id"], *values, **options)
        return {"id": expected["id"]}
    finally:
        store.close()


def response(request, path, initialized, access):
    """Return (response or None, initialized state)."""
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        return error(None, -32600, "Invalid Request"), initialized
    ident = request.get("id")
    if "id" in request and (isinstance(ident, bool) or not isinstance(ident, (str, int, type(None)))):
        return error(None, -32600, "Invalid Request"), initialized
    method = request.get("method")
    if not isinstance(method, str) or ("params" in request and not isinstance(request["params"], dict)):
        return (error(ident, -32600, "Invalid Request") if "id" in request else None), initialized
    if "id" not in request:
        return None, initialized
    params = request.get("params", {})
    if method == "initialize":
        version = params.get("protocolVersion")
        if not isinstance(version, str) or not isinstance(params.get("capabilities"), dict) or not isinstance(params.get("clientInfo"), dict):
            return error(ident, -32602, "Invalid params"), initialized
        result = {"protocolVersion": version if version in VERSIONS else VERSIONS[0],
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "perspective-meetings-local", "version": "1.0"}}
        initialized = True
    elif not initialized:
        return error(ident, -32002, "Server not initialized"), initialized
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": key, **value} for key, value in access.tools().items()]}
    elif method == "tools/call":
        name, args = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or name not in TOOLS:
            return error(ident, -32602, "Unknown tool"), initialized
        try:
            data = execute(name, args, path, access)
            result = {"content": [{"type": "text", "text": json.dumps(data)}]}
        except (ValueError, TypeError) as exc:
            result = {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
        except (OSError, sqlite3.Error):
            result = {"isError": True, "content": [{"type": "text", "text": "Local storage unavailable."}]}
    else:
        return error(ident, -32601, "Method not found"), initialized
    return {"jsonrpc": "2.0", "id": ident, "result": result}, initialized


def error(ident, code, message):
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}


def json_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate JSON field")
        value[key] = item
    return value


def invalid_constant(_value):
    raise ValueError("Invalid JSON constant")


def main(arguments=None):
    try:
        access = Access.from_arguments(sys.argv[1:] if arguments is None else arguments)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    try:
        path = meeting_database_path()
        initialized = False
        while True:
            line = sys.stdin.buffer.readline(MAX_LINE + 1)
            if not line:
                break
            if len(line) > MAX_LINE or not line.endswith(b"\n"):
                # Close rather than treating a suffix as another request.
                break
            try:
                request = json.loads(line.decode("utf-8"), object_pairs_hook=json_object,
                                     parse_constant=invalid_constant)
            except (UnicodeDecodeError, ValueError, RecursionError):
                reply = error(None, -32700, "Parse error")
            else:
                try:
                    reply, initialized = response(request, path, initialized, access)
                except Exception:  # noqa: BLE001 - keep protocol output free of tracebacks.
                    print("MCP server: unexpected internal error.", file=sys.stderr, flush=True)
                    reply = error(request.get("id") if isinstance(request, dict) else None,
                                  -32603, "Internal error")
            if reply is not None:
                sys.stdout.buffer.write((json.dumps(reply) + "\n").encode("utf-8"))
                sys.stdout.buffer.flush()
    except (OSError, RuntimeError):
        print("Unable to start local MCP server.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
