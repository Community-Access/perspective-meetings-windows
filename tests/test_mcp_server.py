import io
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from perspective_meetings import mcp_server
from perspective_meetings.calendar_store import CalendarStore
from perspective_meetings.folder_sync_journal import initialize
from perspective_meetings.library import Library

ROOT = Path(__file__).resolve().parents[1]


class Client:
    def __init__(self, base, executable=None, options=("--allow-changes", "--show-links")):
        env = os.environ.copy()
        env["LOCALAPPDATA"] = str(base)
        env["PYTHONPATH"] = str(ROOT)
        executable = executable or env.get("PERSPECTIVE_MCP_TEST_EXECUTABLE")
        command = ([executable] if executable else
                   [sys.executable, "-m", "perspective_meetings.mcp_server"])
        self.proc = subprocess.Popen(
            [*command, *options],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=ROOT, env=env,
        )
        self.seq = 0
        result = self.request("initialize", {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        })
        assert result["result"]["protocolVersion"] == "2025-03-26"
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, value):
        self.proc.stdin.write(json.dumps(value, ensure_ascii=False).encode("utf-8") + b"\n")
        self.proc.stdin.flush()

    def request(self, method, params=None):
        self.seq += 1
        self.send({"jsonrpc": "2.0", "id": self.seq, "method": method, "params": params or {}})
        reply = json.loads(self.proc.stdout.readline())
        assert reply["id"] == self.seq
        return reply

    def call(self, tool_name, **args):
        result = self.request("tools/call", {"name": tool_name, "arguments": args})["result"]
        if result.get("isError"):
            return result
        return json.loads(result["content"][0]["text"])

    def close(self):
        self.proc.stdin.close()
        assert self.proc.wait(timeout=10) == 0
        assert self.proc.stdout.read() == b""
        assert self.proc.stderr.read() == b""
        self.proc.stdout.close()
        self.proc.stderr.close()


@pytest.fixture
def client(tmp_path):
    value = Client(tmp_path)
    yield value
    value.close()


def test_stdio_meeting_crud_and_protocol_errors(client):
    assert len(client.request("tools/list")["result"]["tools"]) == 10
    assert client.request("missing")["error"]["code"] == -32601
    assert client.request("tools/call", {"name": "missing"})["error"]["code"] == -32602
    client.proc.stdin.write(b"not-json\n")
    client.proc.stdin.flush()
    assert json.loads(client.proc.stdout.readline())["error"]["code"] == -32700
    client.proc.stdin.write(b'{"jsonrpc":"2.0","id":1,"id":2,"method":"ping"}\n')
    client.proc.stdin.flush()
    assert json.loads(client.proc.stdout.readline())["error"]["code"] == -32700
    assert client.call("create_meeting", name="Bad", url="file:///private")["isError"]
    assert client.call("create_meeting", name="Bad", url="https://example.test", extra=1)["isError"]
    ident = client.call("create_meeting", name="Caf\u00e9", url="https://example.test/join")["id"]
    original = client.call("list_meetings")[0]
    assert original["id"] == ident and original["name"] == "Caf\u00e9"
    client.call("update_meeting", expected=original, name="Changed",
                url="https://example.test/next", folder_id=None)
    assert client.call("delete_meeting", expected=original)["isError"]
    changed = client.call("list_meetings")[0]
    client.call("delete_meeting", expected=changed)
    assert client.call("list_meetings") == []
    deleted = client.call("list_meetings", include_deleted=True)[0]
    assert deleted["deleted"]
    client.call("restore_meeting", expected=deleted)
    assert client.call("list_meetings")[0]["folder_id"] is None


def test_internal_error_is_reported_without_private_details(monkeypatch, capsys, tmp_path):
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "list_meetings", "arguments": {"secret": "private request"}}},
        {"jsonrpc": "2.0", "id": 3, "method": "ping"},
    ]
    stdin = io.BytesIO(b"".join(json.dumps(request).encode() + b"\n" for request in requests))
    stdout = io.BytesIO()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=stdin))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=stdout))
    monkeypatch.setattr(mcp_server, "meeting_database_path", lambda: tmp_path / "meetings.sqlite3")

    def fail(*_args):
        raise RuntimeError("private exception details")

    monkeypatch.setattr(mcp_server, "execute", fail)
    assert mcp_server.main([]) == 0
    replies = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert [reply["id"] for reply in replies] == [1, 2, 3]
    assert replies[1]["error"] == {"code": -32603, "message": "Internal error"}
    assert replies[2]["result"] == {}
    assert b"private" not in stdout.getvalue()
    assert capsys.readouterr().err == "MCP server: unexpected internal error.\n"
def test_calendar_occurrence_and_reminder_semantics(client, tmp_path):
    path = tmp_path / "Perspective Meetings" / "meetings.sqlite3"
    store = CalendarStore(path)
    ident = store.add_event("Recurring", "2027-01-01", "09:00", "10:00", 15,
                            recurrence_frequency="daily", occurrence_count=2)
    store.close()
    records = client.call("list_events", start_date="2027-01-01", end_date="2027-01-03")
    first = next(event for event in records if event["id"] == ident)
    client.call("update_event", expected=first, title="Updated", date="2027-01-01",
                start="09:30", end="10:30", overnight=False, meeting_link="")
    assert client.call("delete_event", expected=first)["isError"]
    current = client.call("list_events", start_date="2027-01-01", end_date="2027-01-03")
    client.call("delete_event", expected=next(event for event in current if event["id"] == ident))
    store = CalendarStore(path)
    assert len(store.list_events_range("2027-01-01", "2027-01-03")) == 1
    assert len(store.list_reminders()) == 1
    store.close()
    created = client.call("create_event", title="New", date="2027-02-01", start="23:00",
                          end="01:00", overnight=True, meeting_link="")
    assert "id" in created
    assert client.call("create_event", title="Bad", date="not a date", start="23:00",
                       end="01:00", overnight=True, meeting_link="")["isError"]


def test_simultaneous_updates_reject_stale_snapshot(tmp_path):
    one, two = Client(tmp_path), Client(tmp_path)
    try:
        one.call("create_meeting", name="Original", url="https://example.test")
        expected = one.call("list_meetings")[0]
        def update(item):
            client, name = item
            return client.call("update_meeting", expected=expected, name=name,
                               url="https://example.test", folder_id=None)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(update, [(one, "First"), (two, "Second")]))
        assert sum("id" in result for result in results) == 1
        assert sum(result.get("isError", False) for result in results) == 1
    finally:
        one.close()
        two.close()


def test_meeting_sync_blocks_writes_but_not_reads(client, tmp_path):
    from uuid import uuid4

    client.call("create_meeting", name="Original", url="https://example.test")
    path = tmp_path / "Perspective Meetings" / "meetings.sqlite3"
    library = Library(path)
    with library._write():
        initialize(library._db, str(uuid4()), str(uuid4()))
    library.close()
    assert len(client.call("list_meetings")) == 1
    assert client.call("create_meeting", name="Blocked", url="https://example.test")["isError"]
    assert client.call("delete_meeting", expected=client.call("list_meetings")[0])["isError"]
    assert len(client.call("list_meetings")) == 1


def test_frozen_portable_uses_adjacent_data(tmp_path):
    executable = os.environ.get("PERSPECTIVE_MCP_TEST_EXECUTABLE")
    if not executable:
        pytest.skip("Set PERSPECTIVE_MCP_TEST_EXECUTABLE to test the packaged executable.")
    portable = tmp_path / "portable"
    portable.mkdir()
    copied = portable / "Perspective Meetings MCP.exe"
    shutil.copy2(executable, copied)
    (portable / "perspective-meetings.portable").touch()
    client = Client(tmp_path / "user", str(copied))
    try:
        client.call("create_meeting", name="Portable", url="https://example.test")
        assert len(client.call("list_meetings")) == 1
        assert (portable / "data" / "meetings.sqlite3").is_file()
        assert not (tmp_path / "user" / "Perspective Meetings").exists()
    finally:
        client.close()


LINK = "https://example.test/join?pwd=private-passcode"


def _seed(base):
    client = Client(base)
    client.call("create_meeting", name="Team", url=LINK)
    client.call("create_event", title="Standup", date="2027-02-01", start="09:00", end="09:30",
                overnight=False, meeting_link=LINK)
    client.close()


def test_by_default_nothing_can_be_changed_and_links_are_hidden(tmp_path):
    _seed(tmp_path)
    client = Client(tmp_path, options=())
    try:
        tools = {tool["name"] for tool in client.request("tools/list")["result"]["tools"]}
        assert tools == {"list_folders", "list_meetings", "list_events"}
        meetings = client.call("list_meetings")
        events = client.call("list_events", start_date="2027-02-01", end_date="2027-02-01")
        assert meetings[0]["name"] == "Team" and events[0]["title"] == "Standup"
        assert "example.test" not in json.dumps([meetings, events])
        assert meetings[0]["url"].startswith("hidden:")
        refused = client.call("delete_meeting", expected=meetings[0])
        assert refused["isError"] and "--allow-changes" in refused["content"][0]["text"]
        assert len(client.call("list_meetings")) == 1
    finally:
        client.close()


def test_a_hidden_link_survives_an_edit_and_cannot_be_invented(tmp_path):
    _seed(tmp_path)
    client = Client(tmp_path, options=("--allow-changes",))
    try:
        meeting = client.call("list_meetings")[0]
        event = client.call("list_events", start_date="2027-02-01", end_date="2027-02-01")[0]
        client.call("update_meeting", expected=meeting, name="Renamed", url=meeting["url"],
                    folder_id=None)
        client.call("update_event", expected=event, title="Moved", date="2027-02-01",
                    start="10:00", end="10:30", overnight=False,
                    meeting_link=event["meeting_link"])
        assert client.call("create_meeting", name="Bad", url="hidden:" + "0" * 32)["isError"]
        assert client.call("update_meeting", expected=meeting, name="Stale", url=meeting["url"],
                           folder_id=None)["isError"]
    finally:
        client.close()
    client = Client(tmp_path)
    try:
        assert [(m["name"], m["url"]) for m in client.call("list_meetings")] == [("Renamed", LINK)]
        event = client.call("list_events", start_date="2027-02-01", end_date="2027-02-01")[0]
        assert (event["title"], event["meeting_link"]) == ("Moved", LINK)
    finally:
        client.close()


def test_an_unknown_option_stops_the_server(capsys):
    assert mcp_server.main(["--allow-everything"]) == 2
    assert "--allow-changes" in capsys.readouterr().err
