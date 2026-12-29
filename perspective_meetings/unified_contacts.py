"""Provider-neutral contacts aggregation and explicit destination selection.

Adapters own authentication and provider-specific operations.  They must not
start an interactive sign-in while listing contacts.
"""

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class Destination:
    source_id: str
    collection_id: str


@dataclass(frozen=True)
class Collection:
    id: str
    name: str
    native: Any


@dataclass(frozen=True)
class Source:
    id: str
    provider: str
    name: str
    adapter: Any


@dataclass(frozen=True)
class Row:
    source: Source
    collection: Collection
    name: str
    native: Any


@dataclass(frozen=True)
class SourceError:
    source: Source
    collection: Collection | None
    message: str


class ContactAdapter(Protocol):
    def collections(self) -> list[Collection]: ...
    def contacts(self, collection: Collection) -> list[Any]: ...
    def name(self, contact: Any) -> str: ...
    def close(self) -> None: ...


class DestinationError(ValueError):
    """The configured or selected destination is unavailable."""


class PasswordRequired(ValueError):
    """A configured account has no password available for this session."""


class UnifiedContacts:
    def __init__(self, sources: list[Source]):
        if len({source.id for source in sources}) != len(sources):
            raise ValueError("Contact source IDs must be unique.")
        self.sources = tuple(sources)
        self.rows: list[Row] = []
        self.errors: list[SourceError] = []
        self.collections: list[tuple[Source, Collection]] = []

    def refresh(self):
        self.rows = []
        self.errors = []
        self.collections = []
        for source in self.sources:
            try:
                collections = list(source.adapter.collections())
                if len({item.id for item in collections}) != len(collections):
                    raise ValueError("Duplicate collection identifiers.")
            except PasswordRequired:
                self.errors.append(SourceError(
                    source, None, "Password not saved. Choose Enter account password."))
                continue
            except Exception:  # noqa: BLE001 - never display provider responses
                self.errors.append(SourceError(source, None, "Could not read address books."))
                continue
            for collection in collections:
                try:
                    contacts = list(source.adapter.contacts(collection))
                    rows = [Row(source, collection, source.adapter.name(item), item)
                            for item in contacts]
                except Exception:  # noqa: BLE001 - never display provider responses
                    self.errors.append(SourceError(source, collection, "Could not read contacts."))
                    continue
                self.collections.append((source, collection))
                self.rows.extend(rows)

    def filtered(self, *, provider=None, source_id=None, query=""):
        needle = query.strip().casefold()
        return [row for row in self.rows
                if (provider is None or row.source.provider == provider)
                and (source_id is None or row.source.id == source_id)
                and (not needle or needle in row.name.casefold())]

    def destination(self, selected: Destination | None):
        if selected is None:
            raise DestinationError("Choose a destination for the new contact.")
        for source, collection in self.collections:
            if (source.id, collection.id) == (selected.source_id, selected.collection_id):
                return source, collection
        raise DestinationError("The chosen contact destination is unavailable. Choose another.")

    def close(self):
        for source in self.sources:
            try:
                source.adapter.close()
            except Exception:  # noqa: BLE001, S110 - close remaining sources
                pass


def load_default(path: Path) -> Destination | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, ValueError):
        raise DestinationError("The default contact destination could not be read.") from None
    if (not isinstance(data, dict) or set(data) != {"source_id", "collection_id"}
            or any(not isinstance(data[key], str) or not data[key]
                   for key in ("source_id", "collection_id"))):
        raise DestinationError("The default contact destination is invalid.")
    return Destination(data["source_id"], data["collection_id"])


def save_default(path: Path, destination: Destination):
    if (not isinstance(destination, Destination)
            or not isinstance(destination.source_id, str) or not destination.source_id
            or not isinstance(destination.collection_id, str) or not destination.collection_id):
        raise DestinationError("Choose a valid contact destination.")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".contact-destination-", delete=False) as handle:
            temporary = handle.name
            json.dump({"source_id": destination.source_id,
                       "collection_id": destination.collection_id}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
