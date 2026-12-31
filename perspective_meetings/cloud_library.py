"""A separate, per-account SQLite meeting library for Meetings sync v1."""

import hashlib
import json
import unicodedata
from contextlib import contextmanager
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from . import folder_sync_journal as tracking
from .cloud_api import MAX_BYTES, SERVICE, encode, revision
from .library import Library
from .transfer import _validated

_GROUPS = ("folders", "meetings", "trash")


def _device_id(directory):
    path = directory / "device-id"
    if not path.exists():
        with path.open("x", encoding="ascii") as stream:
            stream.write(str(uuid4()))
    return str(UUID(path.read_text(encoding="ascii")))


def _validate_record(row):
    name = row["name"]
    if (len(name.encode("utf-16-le")) > 1024
            or any(unicodedata.category(c) == "Cc" for c in name)):
        raise ValueError("Use a name of up to 512 characters without control characters.")
    if "link" in row:
        link = row["link"]
        if (len(link.encode("utf-16-le")) > 32768 or urlsplit(link).username is not None
                or any(c.isspace() or c == "\\" or unicodedata.category(c) == "Cc" for c in link)):
            raise ValueError("Use a complete meeting link without spaces or embedded credentials.")


def validated(snapshot):
    """Validate the entire replacement, including shared IDs across active and Trash."""
    if not isinstance(snapshot, dict) or not all(isinstance(snapshot.get(k), list) for k in _GROUPS):
        raise ValueError("The cloud library is incomplete.")
    cursor = revision(snapshot.get("revision"))
    folders, active, trash = (snapshot[k] for k in _GROUPS)
    if len(folders) > 1000 or len(active) + len(trash) > 5000:
        raise ValueError("Cloud libraries allow 1,000 folders and 5,000 meetings including Trash.")
    try:
        archive = _validated({"version": 1, "folders": folders, "meetings": active + trash})
    except ValueError:
        raise ValueError("Check the cloud library for invalid links, IDs or missing folders.") from None
    folders = archive["folders"]
    active, trash = archive["meetings"][:len(active)], archive["meetings"][len(active):]
    siblings = set()
    for folder in folders:
        name = unicodedata.normalize("NFD", folder["name"])
        key = " ".join("".join(c for c in name if not unicodedata.category(c).startswith("M"))
                       .lower().split())
        if (folder["parentID"], key) in siblings:
            raise ValueError("Two cloud folders would have the same name in one place.")
        siblings.add((folder["parentID"], key))
    if any(r["folderID"] is not None for r in trash):
        raise ValueError("Cloud Trash cannot refer to a folder.")
    for row in folders + active + trash:
        _validate_record(row)
    result = {"folders": folders, "meetings": active, "trash": trash}
    if len(encode({"version": 1, **result})) > MAX_BYTES:
        raise ValueError("The cloud library exceeds the 2 MB limit.")
    return {"revision": cursor, **result}


def _records(snapshot):
    """Key meetings independently of their current Trash state."""
    return {("folder" if group == "folders" else "meeting", row["id"]): (group, row)
            for group in _GROUPS for row in snapshot[group]}


def _native_records(values):
    records = {}
    for key, row in values.items():
        group = "folders" if key[0] == "folder" else "meetings"
        if row.pop("state") == "trashed":
            group = "trash"
        records[key] = (group, row)
    return records


def _changes(before, after):
    result = {group: [] for group in _GROUPS}
    result["deletedFolderIDs"] = []
    for key in sorted(before.keys() | after.keys()):
        if before.get(key) == after.get(key):
            continue
        if key in after:
            group, row = after[key]
            result[group].append(row)
        elif key[0] == "folder":
            result["deletedFolderIDs"].append(key[1])
        else:
            raise ValueError("Cloud meetings can only be moved to Trash.")
    return result


def _apply(snapshot, changes, cursor):
    records = _records(snapshot)
    for identifier in changes["deletedFolderIDs"]:
        records.pop(("folder", identifier), None)
    records.update(_records(changes))
    result = {group: [] for group in _GROUPS}
    for group, row in records.values():
        result[group].append(row)
    return {"revision": cursor, **result}


class CloudLibrary(Library):
    """The UI owns this connection. Workers only receive immutable request copies."""

    def __init__(self, directory, uid, snapshot):
        directory = directory / "my-techopolis"
        directory.mkdir(parents=True, exist_ok=True)
        self.device = _device_id(directory)
        owner = hashlib.sha256((SERVICE + "\0" + uid).encode()).hexdigest()
        self.cache_path = directory / (owner + ".sqlite3")
        super().__init__(self.cache_path)
        try:
            with super()._write(sync=False):
                self._db.execute("CREATE TABLE IF NOT EXISTS cloud_base "
                                 "(singleton INTEGER PRIMARY KEY CHECK(singleton=1), "
                                 "owner TEXT NOT NULL, snapshot BLOB NOT NULL)")
                self._db.execute("CREATE TABLE IF NOT EXISTS cloud_queue "
                                 "(seq INTEGER PRIMARY KEY, id TEXT UNIQUE, changes BLOB NOT NULL)")
                row = self._db.execute("SELECT owner FROM cloud_base").fetchone()
                if row and row[0] != owner:
                    raise ValueError("The cloud cache belongs to another account.")
                if not self.pending:
                    self._replace(validated(snapshot), owner)
        except Exception:
            self.close()
            raise

    def close_and_forget(self):
        """Close, and delete this PC's readable copy unless it holds edits not yet sent.

        Every sign-in downloads the whole library, so nothing is lost. Returns
        False when a copy that should have gone is still there.
        """
        keep = self.pending
        self.close()
        if keep:
            return True
        try:
            for suffix in ("", "-journal", "-wal", "-shm"):
                self.cache_path.with_name(self.cache_path.name + suffix).unlink(missing_ok=True)
        except OSError:
            return False
        return True

    def _base(self):
        return json.loads(self._db.execute("SELECT snapshot FROM cloud_base").fetchone()[0])

    @property
    def cursor(self):
        return self._base()["revision"]

    @property
    def pending(self):
        return self._db.execute("SELECT count(*) FROM cloud_queue").fetchone()[0]

    def _current(self):
        result = {group: [] for group in _GROUPS}
        for group, row in _native_records(tracking.library_snapshot(self._db)).values():
            result[group].append(row)
        return result

    def _replace(self, snapshot, owner=None):
        """Caller holds the transaction. Never import replacement rows as local edits."""
        self._db.execute("DELETE FROM meetings")
        self._db.execute("DELETE FROM folders")
        self._db.executemany(
            "INSERT INTO folders(id,name,name_key,parent_id) VALUES (?,?,?,?)",
            [(r["id"], r["name"], r["id"], r["parentID"]) for r in snapshot["folders"]],
        )
        self._sync_normalize_name_keys()
        self._db.executemany(
            "INSERT INTO meetings(id,name,url,folder_id,deleted) VALUES (?,?,?,?,?)",
            [(r["id"], r["name"], r["link"], r["folderID"], group == "trash")
             for group in ("meetings", "trash") for r in snapshot[group]],
        )
        if owner is not None:
            self._db.execute("INSERT OR REPLACE INTO cloud_base VALUES (1,?,?)",
                             (owner, encode(snapshot)))
        else:
            self._db.execute("UPDATE cloud_base SET snapshot=?", (encode(snapshot),))

    @contextmanager
    def _write(self, *, sync=True, notify_outbox=False):
        # Library's constructor also calls _write, before the sync tables exist.
        track = sync and self._change_tracking
        with super()._write(sync=False, notify_outbox=notify_outbox):
            if track:
                tracking.reset_change_tracking(self._db)
            yield
            if track:
                before, after = tracking.tracked_changes(self._db)
                if before != after:
                    validated({"revision": self.cursor, **self._current()})
                    self._enqueue(_changes(_native_records(before), _native_records(after)))

    def _enqueue(self, changes):
        if not any(changes.values()):
            return
        identifier = str(uuid4())
        if len(encode(self._operation(identifier, changes))) > MAX_BYTES:
            raise ValueError("This cloud change exceeds 2 MB. Try importing fewer meetings.")
        self._db.execute("INSERT INTO cloud_queue(id,changes) VALUES (?,?)",
                         (identifier, encode(changes)))
        self._outbox_change_pending = True

    def _operation(self, identifier, changes):
        return {"deviceID": self.device, "operationID": identifier,
                "baseRevision": self.cursor, "changes": changes}

    def next_operation(self):
        # Only the head can be sent. Its base stays frozen until its own receipt.
        row = self._db.execute("SELECT id,changes FROM cloud_queue ORDER BY seq LIMIT 1").fetchone()
        return self._operation(row[0], json.loads(row[1])) if row else None

    def acknowledge(self, operation, cursor):
        with super()._write(sync=False):
            if operation != self.next_operation() or int(revision(cursor)) != int(self.cursor) + 1:
                raise ValueError("Unexpected cloud receipt. Retry sync.")
            base = _apply(self._base(), operation["changes"], cursor)
            self._db.execute("UPDATE cloud_base SET snapshot=?", (encode(base),))
            self._db.execute("DELETE FROM cloud_queue WHERE id=?", (operation["operationID"],))

    def download(self, snapshot):
        with super()._write(sync=False):
            if self.pending:
                return False  # An edit happened while the download was in flight.
            self._replace(validated(snapshot))
            return True

    def review(self, remote):
        original, draft, online = map(_records, (self._base(), self._current(), remote))
        return [(key, original.get(key), draft.get(key), online.get(key))
                for key in sorted(original.keys() | draft.keys())
                if original.get(key) != draft.get(key)]

    def resolve(self, remote, *, keep_edits):
        """Only after explicit review. Retain online changes to untouched records."""
        with super()._write(sync=False):
            remote = validated(remote)
            result = remote
            if keep_edits:
                delta = _changes(_records(self._base()), _records(self._current()))
                result = validated(_apply(remote, delta, remote["revision"]))
            self._db.execute("DELETE FROM cloud_queue")
            self._replace(result)
            if keep_edits:
                self._db.execute("UPDATE cloud_base SET snapshot=?", (encode(remote),))
                self._enqueue(_changes(_records(remote), _records(result)))

    def restore_backup(self, source_path):
        raise ValueError("Sign out to restore the local meeting library.")


def local_archive(library):
    """Read a consistent, parent-first copy for preview and explicit additive import."""
    folders, meetings = library._transfer_snapshot()
    return _validated({
        "version": 1,
        "folders": [{"id": r["id"], "name": r["name"], "parentID": r["parent_id"]}
                    for r in folders],
        "meetings": [{"id": r["id"], "name": r["name"], "link": r["url"],
                      "folderID": r["folder_id"]} for r in meetings],
    })
