"""Support aid: ``Perspective Meetings.exe --self-check-report <file> [--speak]``.

Checks, without a window and without the network, that a build carries what
the app needs: every Perspective Meetings module imports, and so does every
library it reaches for (iCloud, Outlook, Google, updates, speech); an
invitation calendar with a repeat and an X-WR-TIMEZONE expands; a vCard
parses; a HEIC contact photo decodes; and the speech bridges load. The JSON
report says which screen readers Prism and accessible_output2 can reach.

``--speak`` also speaks one fixed test phrase through the first working route
(as Help > Test Screen Reader Speech does). Nothing private is read or written.
"""

from __future__ import annotations

import base64
import importlib
import json
import pkgutil
import sys
import traceback
from datetime import datetime
from pathlib import Path

# Libraries the app imports, many of them lazily (so a build can lose one quietly).
LIBRARIES = (
    "wx", "PIL.Image", "pi_heif", "icalendar", "recurring_ical_events", "x_wr_timezone",
    "caldav", "niquests", "vobject", "lxml.etree", "msal", "requests", "google.auth",
    "google.oauth2.credentials", "cryptography.hazmat.primitives.asymmetric.ed25519",
    "win32crypt", "zoneinfo", "tzdata", "prism", "accessible_output2", "comtypes",
)
# 48 x 32 HEIC, red on the left and blue on the right (tests/fixtures/contact-photo.heic).
HEIC = (
    "AAAAHGZ0eXBoZWljAAAAAG1pZjFoZWljbWlhZgAAAX1tZXRhAAAAAAAAACFoZGxyAAAAAAAAAABwaWN0"
    "AAAAAAAAAAAAAAAAAAAAACJpbG9jAAAAAERAAAEAAQAAAAABoQABAAAAAAAAAE0AAAAjaWluZgAAAAAA"
    "AQAAABVpbmZlAgAAAAABAABodmMxAAAAAA5waXRtAAAAAAABAAAA/WlwcnAAAADdaXBjbwAAAHZodmND"
    "AQNwAAAAkAAAAAAAHvAA/P34+AAADwNgAAEAGEABDAH//wNwAAADAJAAAAMAAAMAHroCQGEAAQAqQgEB"
    "A3AAAAMAkAAAAwAAAwAeoCCBBZbq5Ka5uAhoMCAAAAMDIAAAAwAhYgABAAZEAcFzwIkAAAATY29scm5j"
    "bHgAAQANAAaAAAAAFGlzcGUAAAAAAAAAQAAAAEAAAAAoY2xhcAAAADAAAAABAAAAIAAAAAH////wAAAA"
    "Av///+AAAAACAAAAEHBpeGkAAAAAAwgICAAAABhpcG1hAAAAAAAAAAEAAQWBAgMFhAAAAFVtZGF0AAAA"
    "SSgBrwngyIE1Lf/rX//43PIeNFmN3z/puLvGrv/hUOlycHuEzFC+30hJ4E0Q49XQz+2VVcyo6q9bEbkC"
    "o6Ze62IJum0mCtOOkXc="
)
CALENDAR = b"""BEGIN:VCALENDAR\r
VERSION:2.0\r
PRODID:-//Perspective Meetings//self-check//EN\r
X-WR-TIMEZONE:America/Phoenix\r
BEGIN:VEVENT\r
UID:self-check@perspective-meetings\r
DTSTAMP:20261201T000000Z\r
DTSTART:20261207T170000Z\r
DTEND:20261207T173000Z\r
RRULE:FREQ=WEEKLY;COUNT=3\r
SUMMARY:Weekly check\r
END:VEVENT\r
END:VCALENDAR\r
"""
CARD = (b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Alex Example\r\nN:Example;Alex;;;\r\n"
        b"EMAIL;TYPE=INTERNET:alex@example.test\r\nEND:VCARD\r\n")
# Prism backends worth knowing about; SAPI and OneCore are listed to show the
# native library works, although the app never self-voices with them.
PRISM_BACKENDS = ("JAWS", "NVDA", "SYSTEM_ACCESS", "ZDSR", "ZOOM_TEXT", "PC_TALKER",
                  "SAPI", "ONE_CORE")


def _error(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


def _modules() -> dict:
    import perspective_meetings

    names = sorted(info.name for info in pkgutil.iter_modules(perspective_meetings.__path__))
    failed = {}
    for name in names:
        try:
            importlib.import_module(f"perspective_meetings.{name}")
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            failed[name] = _error(exc)
    return {"ok": bool(names) and not failed, "count": len(names), "failed": failed}


def _libraries() -> dict:
    failed, loaders = {}, {}
    for name in LIBRARIES:
        try:
            module = importlib.import_module(name)
        except Exception as exc:  # noqa: BLE001
            failed[name] = _error(exc)
            continue
        if name in ("recurring_ical_events", "x_wr_timezone"):
            # LGPL-3.0: shipped as plain .py files a person can replace.
            loaders[name] = {"loader": type(module.__loader__).__name__,
                             "file": Path(getattr(module, "__file__", "") or "").name}
    replaceable = all(info["file"].endswith(".py") for info in loaders.values())
    return {"ok": not failed and replaceable, "failed": failed, "lgpl_modules": loaders}


def _calendar() -> dict:
    import icalendar
    import recurring_ical_events
    import x_wr_timezone

    calendar = x_wr_timezone.to_standard(icalendar.Calendar.from_ical(CALENDAR))
    events = recurring_ical_events.of(calendar).between(datetime(2026, 12, 1),
                                                        datetime(2027, 1, 1))
    return {"ok": len(events) == 3, "occurrences": len(events)}


def _vcard() -> dict:
    import vobject

    card = vobject.readOne(CARD.decode("ascii"))
    return {"ok": card.fn.value == "Alex Example"}


def _heic() -> dict:
    import pi_heif

    from .icloud_contacts import prepare_photo_image

    info = pi_heif.libheif_info()
    _data, image_type, width, height = prepare_photo_image(base64.b64decode(HEIC),
                                                           "self-check.heic")
    encoders = [*info.get("encoders", {}), *info.get("encoders", {}).values()]
    return {"ok": (image_type, width, height) == ("JPEG", 48, 32)
            and not any("x265" in str(name).lower() for name in encoders),
            "libheif": info.get("libheif", ""), "decoders": info.get("decoders", {}),
            "encoders": info.get("encoders", {}), "result": [image_type, width, height]}


def _speech(speak: bool) -> dict:
    from . import speech

    report: dict = {"screen_reader_running": speech._screen_reader_running()}
    import prism

    context = prism.Context()
    backends = {}
    for name in PRISM_BACKENDS:
        member = getattr(prism.BackendId, name, None)
        if member is None:
            continue
        try:
            backend = context.acquire(member)
            backends[name] = "running" if backend.features.is_supported_at_runtime else "not running"
        except Exception as exc:  # noqa: BLE001 - this reader's backend is not there
            backends[name] = ("not available" if "NotAvailable" in type(exc).__name__
                              else _error(exc))
    report["prism"] = backends
    outputs = {}
    for output in speech._ao2_outputs().outputs:
        try:
            active = bool(output.is_active())
        except Exception:  # noqa: BLE001
            active = False
        outputs[type(output).__name__] = "running" if active else "not running"
    report["accessible_output2"] = outputs
    lib = Path(sys._MEIPASS if getattr(sys, "frozen", False)  # type: ignore[attr-defined]
               else Path(importlib.import_module("accessible_output2").__file__).parent.parent)
    folder = lib / "accessible_output2" / "lib"
    report["accessible_output2_dlls"] = sorted(p.name for p in folder.glob("*.dll"))
    report["ok"] = "NVDA" in outputs and "Jaws" in outputs and bool(backends)
    if speak:
        report["spoken_route"] = speech.self_test(None)
    return report


def run(speak: bool = False) -> dict:
    from . import __version__

    report: dict = {"app_version": __version__, "frozen": bool(getattr(sys, "frozen", False))}
    for name, check in (("modules", _modules), ("libraries", _libraries),
                        ("calendar", _calendar), ("vcard", _vcard), ("heic", _heic),
                        ("speech", lambda: _speech(speak))):
        try:
            report[name] = check()
        except Exception as exc:  # noqa: BLE001 - one failed check never hides the rest
            report[name] = {"ok": False, "error": _error(exc),
                            "where": traceback.format_exc(limit=-3)}
    report["ok"] = all(value.get("ok") for value in report.values() if isinstance(value, dict))
    return report


def write_self_check_report(target: Path, speak: bool = False) -> int:
    report = run(speak)
    Path(target).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1
