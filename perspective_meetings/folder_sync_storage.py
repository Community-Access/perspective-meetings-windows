"""Validated, immutable shared-folder storage for meeting sync."""

import json
import os
import stat
import tempfile
from pathlib import Path

from .folder_sync_protocol import (
    FORMAT,
    MAX_FILE_BYTES,
    PROTOCOL_VERSION,
    _uuid,
    decode_collection,
    decode_operation,
)

DIRECTORY = "PerspectiveMeetingsSync"
MAX_FILES = 100_000
MAX_HISTORY_BYTES = 256 * 1024 * 1024


def _redirects(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    tag = getattr(info, "st_reparse_tag", 0)
    return stat.S_ISLNK(info.st_mode) or tag in {
        getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
        getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
    }


def _directory(folder):
    if _redirects(folder):
        raise ValueError(f"Meeting sync directory cannot be a link or junction: {folder.name}")
    if not folder.is_dir():
        raise ValueError(f"Meeting sync folder is missing or unavailable: {folder.name}")


# Opening a file is far slower than reading its metadata on Windows (and with
# provider placeholders), and every pass re-verifies the whole history. Bytes
# already read are reused only while the file's identity, size and modification
# time are unchanged; anything else is read and validated again.
_READ_CACHE = {}
_READ_CACHE_LIMIT = MAX_HISTORY_BYTES


def _identity(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    tag = getattr(info, "st_reparse_tag", 0)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or tag in {
        getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
        getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
    }:
        return None
    return (info.st_ino, info.st_dev, info.st_size, info.st_mtime_ns)


def _remember(path, identity, data):
    if identity is None or identity[2] != len(data):
        return
    if sum(len(item[1]) for item in _READ_CACHE.values()) + len(data) > _READ_CACHE_LIMIT:
        _READ_CACHE.clear()
    _READ_CACHE[str(path)] = (identity, data)


def _read(path):
    identity = _identity(path)
    cached = _READ_CACHE.get(str(path))
    if identity is not None and cached is not None and cached[0] == identity:
        return cached[1]
    if _redirects(path) or not path.is_file():
        raise ValueError(f"Meeting sync item is not a regular file: {path.name}")
    try:
        with path.open("rb") as source:
            data = source.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise OSError(f"Cannot read meeting sync item: {path.name}") from exc
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"Meeting sync item is too large: {path.name}")
    if _identity(path) == identity:
        _remember(path, identity, data)
    return data


# Operating-system and provider metadata that may appear in any folder a person
# opens, but never holds sync data (PRD 9.2.1). Matched case-insensitively,
# whether file or directory; never read, written or deleted. Anything else that
# is not exactly ``<uuid>.json`` still stops the scan, including provider
# conflict copies ("<uuid> (1).json", "<uuid>-DESKTOP-ABC.json"...) and iCloud
# placeholders (".<uuid>.json.icloud"), because those may hide real history.
IGNORED_NAMES = frozenset(name.casefold() for name in (
    ".DS_Store",       # macOS Finder view settings
    ".localized",      # macOS localized folder name marker
    "Icon\r",          # macOS custom folder icon
    "Icon",      # the same name as SMB/Services for Macintosh stores it on Windows
    "desktop.ini",     # Windows Explorer folder settings
    "Thumbs.db",       # Windows Explorer thumbnail cache
    ".dropbox",        # Dropbox folder marker
    ".dropbox.attr",   # Dropbox folder attributes
))
IGNORED_PREFIXES = ("._",)  # macOS AppleDouble resource forks


def ignored_metadata(name):
    """Return True for known OS/provider metadata names that readers skip."""
    return name.casefold() in IGNORED_NAMES or name.startswith(IGNORED_PREFIXES)


def _temporary(name):
    return name.startswith(".pending-") and name.endswith(".tmp")


def _files(folder):
    _directory(folder)
    entries = []
    try:
        for path in folder.iterdir():
            if _temporary(path.name) or ignored_metadata(path.name):
                continue
            if len(entries) >= MAX_FILES:
                raise ValueError("Meeting sync history exceeds the supported file limit.")
            if path.suffix.lower() != ".json":
                raise ValueError(f"Unexpected meeting sync item: {path.name}")
            identifier = _uuid(path.stem)
            if path.name != identifier + ".json":
                raise ValueError(f"Invalid meeting sync item name: {path.name}")
            entries.append((identifier, path))
    except OSError as exc:
        raise OSError(f"Cannot list meeting sync folder: {folder.name}") from exc
    return sorted(entries)


def inspect(folder):
    """Read an existing collection and operations without modifying the folder."""
    root = Path(folder)
    if not root.is_dir():
        raise ValueError("The selected meeting sync folder is unavailable.")
    base = root / DIRECTORY
    if _redirects(base):
        raise ValueError("Meeting sync directory cannot be a link or junction.")
    if not base.exists():
        return None, {}
    _directory(base)
    markers = _files(base / "collections")
    if len(markers) != 1:
        raise ValueError("Meeting sync requires exactly one collection marker; review this folder.")
    collection, marker_path = markers[0]
    if decode_collection(_read(marker_path)) != collection:
        raise ValueError("Meeting sync collection marker does not match its filename.")
    operations = {}
    total_bytes = 0
    for identifier, path in _files(base / "operations"):
        payload = _read(path)
        total_bytes += len(payload)
        if total_bytes > MAX_HISTORY_BYTES:
            raise ValueError("Meeting sync history exceeds the supported total size.")
        operation = decode_operation(payload, collection)
        if operation.operation_id != identifier:
            raise ValueError("Meeting sync operation does not match its filename.")
        operations[identifier] = payload
    return collection, operations


def _publish(folder, name, content):
    """Create a file without overwriting an existing entry."""
    target = folder / name
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=folder, prefix=".pending-", suffix=".tmp", delete=False
        ) as file:
            temporary = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        try:
            if os.name == "nt":
                os.rename(temporary, target)
                temporary = None
            else:
                os.link(temporary, target)
            _remember(target, _identity(target), content)
        except FileExistsError:
            if _read(target) != content:
                raise ValueError(f"Existing meeting sync item has different content: {name}") from None
    except OSError as exc:
        raise OSError(f"Cannot publish meeting sync item: {name}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def create_collection(folder, collection_id):
    """Initialize a collection after explicit user confirmation."""
    root = Path(folder)
    if not root.is_dir():
        raise ValueError("The selected meeting sync folder is unavailable.")
    collection = _uuid(collection_id)
    existing, _operations = inspect(root)
    if existing is not None:
        raise ValueError("The selected folder already contains a meeting sync collection.")
    base = root / DIRECTORY
    try:
        base.mkdir(exist_ok=True)
        _directory(base)
        (base / "collections").mkdir(exist_ok=True)
        _directory(base / "collections")
        (base / "operations").mkdir(exist_ok=True)
        _directory(base / "operations")
    except OSError as exc:
        raise OSError("Cannot create the meeting sync directories.") from exc
    marker = json.dumps({
        "format": FORMAT, "protocolVersion": PROTOCOL_VERSION, "collectionID": collection,
    }, separators=(",", ":")).encode("utf-8")
    _publish(base / "collections", collection + ".json", marker)
    found, _operations = inspect(root)
    if found != collection:
        raise ValueError("The meeting sync collection changed during setup.")


def _marker(folder):
    """Return the single visible collection ID without reading operation files."""
    root = Path(folder)
    base = root / DIRECTORY
    if not root.is_dir() or _redirects(base) or not base.exists():
        return None
    _directory(base)
    markers = _files(base / "collections")
    if len(markers) != 1:
        raise ValueError("Meeting sync requires exactly one collection marker; review this folder.")
    collection, marker_path = markers[0]
    if decode_collection(_read(marker_path)) != collection:
        raise ValueError("Meeting sync collection marker does not match its filename.")
    return collection


def publish(folder, collection_id, operation_id, payload, known_operations=None):
    """Publish a validated operation, preserving any already published content.

    ``known_operations`` may supply the operations a caller has just inspected
    in the same pass, so a batch of publications does not re-read the whole
    history for each file; the collection marker is still rechecked.
    """
    collection = _uuid(collection_id)
    identifier = _uuid(operation_id)
    operation = decode_operation(payload, collection)
    if operation.operation_id != identifier:
        raise ValueError("Meeting sync operation ID does not match its filename.")
    if known_operations is None:
        found, operations = inspect(folder)
    else:
        found, operations = _marker(folder), known_operations
    if found != collection:
        raise ValueError("The meeting sync collection is missing or changed.")
    if identifier not in operations:
        if len(operations) >= MAX_FILES:
            raise ValueError("Meeting sync history exceeds the supported file limit.")
        if sum(map(len, operations.values())) + len(payload) > MAX_HISTORY_BYTES:
            raise ValueError("Meeting sync history exceeds the supported total size.")
    _publish(Path(folder) / DIRECTORY / "operations", identifier + ".json", payload)
