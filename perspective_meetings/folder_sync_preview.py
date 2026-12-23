"""Read-only setup previews for a shared-folder meeting collection."""

from dataclasses import dataclass, field

from . import folder_sync_journal as journal
from . import folder_sync_storage as storage
from .folder_sync_protocol import decode_operation, revision_view
from .library import _key


@dataclass(frozen=True)
class SetupPreview:
    collection_id: str | None
    local_folders: int
    local_meetings: int
    local_trash: int
    shared_folders: int
    shared_meetings: int
    shared_trash: int
    matching_records: int
    conflicting_records: int
    possible_duplicates: int
    incomplete_operations: int
    _local: dict = field(repr=False, compare=True)
    _files: dict = field(repr=False, compare=True)


def preview(library, folder):
    """Inspect current data without changes; call off the UI thread."""
    collection, files = storage.inspect(folder)
    if library._db.in_transaction:
        local = journal.library_snapshot(library._db)
    else:
        library._db.execute("BEGIN")
        try:
            local = journal.library_snapshot(library._db)
        finally:
            library._db.rollback()
    operations = [decode_operation(payload, collection) for payload in files.values()]
    state = revision_view(operations)
    changes = {
        (operation.operation_id, change.kind, change.identifier): change.value
        for operation in operations for change in operation.changes
    }
    shared = {}
    conflicting = 0
    matching = 0
    for key, heads in state.heads.items():
        if len(heads) != 1:
            conflicting += 1
            continue
        value = changes[(heads[0], *key)]
        shared[key] = value
        if key in local:
            if local[key] == value:
                matching += 1
            else:
                conflicting += 1
    local_folders = sum(kind == "folder" for kind, _ in local)
    local_trash = sum(
        kind == "meeting" and value["state"] == "trashed"
        for (kind, _), value in local.items()
    )
    local_meetings = sum(
        kind == "meeting" and value["state"] == "active"
        for (kind, _), value in local.items()
    )
    shared_folders = sum(
        kind == "folder" and value["state"] == "active"
        for (kind, _), value in shared.items()
    )
    shared_meetings = sum(
        kind == "meeting" and value["state"] == "active"
        for (kind, _), value in shared.items()
    )
    shared_trash = sum(
        kind == "meeting" and value["state"] == "trashed"
        for (kind, _), value in shared.items()
    )
    shared_names = {}
    shared_links = {}
    shared_folder_names = {}
    for (kind, identifier), value in shared.items():
        if kind == "meeting" and value["state"] == "active":
            shared_names.setdefault(value["name"].casefold().strip(), set()).add(identifier)
            if value["link"]:
                shared_links.setdefault(value["link"], set()).add(identifier)
        elif kind == "folder" and value["state"] == "active":
            key = (value["parentID"], _key(value["name"]))
            shared_folder_names.setdefault(key, set()).add(identifier)
    duplicates = sum(
        bool((shared_names.get(value["name"].casefold().strip(), set())
              | shared_links.get(value["link"], set())) - {identifier})
        for (kind, identifier), value in local.items()
        if kind == "meeting" and value["state"] == "active"
    )
    duplicates += sum(
        bool(shared_folder_names.get((value["parentID"], _key(value["name"])), set())
             - {identifier})
        for (kind, identifier), value in local.items()
        if kind == "folder" and value["state"] == "active"
    )
    return SetupPreview(
        collection, local_folders, local_meetings, local_trash, shared_folders,
        shared_meetings, shared_trash, matching, conflicting, duplicates,
        len(state.pending), local, files,
    )


def require_unchanged(expected, library, folder):
    """Require a fresh confirmation if the local library or visible files changed.

    Setup must call this inside its library write transaction immediately before
    changing metadata. The provider may still change shared files independently.
    """
    if not library._db.in_transaction:
        raise RuntimeError("Recheck meeting sync setup within a library transaction.")
    actual = preview(library, folder)
    if actual != expected:
        raise ValueError("The meeting library or shared folder changed; review the preview again.")
    return actual
