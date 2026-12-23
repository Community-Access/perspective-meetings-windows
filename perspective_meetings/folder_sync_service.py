"""Reconcile one configured Windows library with a shared folder."""

from . import folder_sync_journal as journal
from . import folder_sync_storage as storage


def _checked_files(library, folder, collection):
    found, files = storage.inspect(folder)
    if found != collection:
        raise ValueError("The configured meeting sync collection is missing or changed.")
    for identifier, payload in library._db.execute(
        "SELECT operation_id,payload FROM folder_sync_operations WHERE pending=0"
    ):
        existing = files.get(identifier)
        if existing is None:
            raise ValueError(
                f"Previously observed meeting sync operation {identifier} is missing. "
                "Restore the original file before syncing."
            )
        if existing != bytes(payload):
            raise ValueError(
                f"Previously observed meeting sync operation {identifier} has changed."
            )
    return files


def sync_once(library, folder):
    """Reconcile available history and publish pending changes, without claiming upload."""
    collection, _device = journal._config(library._db)
    files = _checked_files(library, folder, collection)
    result = library.receive_sync_operations(files.values())
    # Every previously observed file was verified above in this pass; each
    # publication still rechecks the collection marker and never overwrites.
    # Acknowledgements are committed together: an interrupted pass republishes
    # the identical file, which publication accepts without overwriting.
    published = []
    try:
        for identifier, payload in journal.pending(library._db):
            storage.publish(folder, collection, identifier, payload, known_operations=files)
            files[identifier] = payload
            published.append((identifier, payload))
    finally:
        if published:
            with library._write(sync=False):
                for identifier, payload in published:
                    journal.mark_published(library._db, identifier, payload)
    published = len(published)
    view = journal.view(library._db)
    conflict_groups, conflicting_records = journal.conflict_counts(library._db)
    return {
        "applied": result["applied"],
        "pending": result["pending"],
        "published": published,
        "queued": len(journal.pending(library._db)),
        # Conflict groups, as Review conflicts lists and Preferences counts them.
        "conflicts": conflict_groups,
        # Individual records with several heads (internal detail; one group
        # may hold several related records).
        "conflicting_records": conflicting_records,
        # Received changes stored at a repaired location, or same-name folders:
        # they are visible but need the person's review (not provider waiting).
        "blocked": library.sync_review_count(),
        # Device-local notes that another device undid a review choice made on
        # this PC (S11). Shown for review but never part of convergence.
        "notices": library.sync_notice_count(),
        "missing_dependencies": len(view.pending),
    }
