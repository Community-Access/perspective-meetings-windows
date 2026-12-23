"""Write THIRD-PARTY-NOTICES for a built Perspective Meetings application folder.

Perspective Meetings' own code is MIT; every bundled third-party component keeps
its own licence. The notice is built from two sources:

* the ``licenses`` folder that ``build.py`` collects (one ``<Name>-<version>``
  folder per Python distribution, holding its dist-info licence files), and
* ``NATIVE_COMPONENTS`` below: native DLLs that ship without a dist-info of their
  own (screen-reader client DLLs, the Visual C++ runtime, OpenSSL, the HEIF codec
  libraries, ...). A curated entry is listed only when one of its files is
  actually present in the application folder.

Run as a script to regenerate the repository's static THIRD-PARTY-NOTICES.md
from an existing build (for the documentation zip)::

    python packaging\\third_party_notices.py --application "<build>\\dist\\Perspective Meetings"
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from email.parser import Parser
from pathlib import Path

NOTICE_NAME = "THIRD-PARTY-NOTICES.txt"
MARKDOWN_NAME = "THIRD-PARTY-NOTICES.md"
PROJECT_LICENSE = "Perspective-Meetings-MIT.txt"
PYTHON_LICENSE = "Python-LICENSE.txt"
REPOSITORY = Path(__file__).resolve().parents[1]

# dist-info members that are never licence text.
_NOT_LICENCE = {"METADATA", "RECORD", "WHEEL", "INSTALLER", "top_level.txt",
                "entry_points.txt", "REQUESTED", "direct_url.json"}


@dataclass(frozen=True)
class NativeComponent:
    """A bundled native component with no dist-info of its own."""

    name: str
    licence: str
    files: tuple[str, ...]  # filename globs, matched anywhere under the application
    licence_text: tuple[str, ...] = ()  # globs relative to the licenses folder
    version: str = ""  # fallback when the file carries no version resource
    note: str = ""
    source: str = ""
    # The version pi-heif reports at run time (its LICENSES_bundled.txt is stale),
    # else the one in LICENSES_bundled.txt ("tree/v1.2.3").
    bundled_version: bool = False
    # Take the version from this distribution's folder in the licenses folder
    # (for files whose version resource is not the component's own version).
    version_from: str = ""


@dataclass
class Entry:
    name: str
    version: str
    licence: str
    licence_text: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    note: str = ""
    source: str = ""


NATIVE_COMPONENTS: tuple[NativeComponent, ...] = (
    NativeComponent(
        "Python runtime", "PSF-2.0",
        # Stdlib extensions sit directly in _internal with no ABI tag.
        ("python3*.dll", "_internal/_[a-z]*[a-z].pyd", "pyexpat.pyd", "select.pyd",
         "unicodedata.pyd"),
        (PYTHON_LICENSE,),
        note="Includes bzip2, liblzma (xz), zstd, Expat, mpdecimal, zlib and HACL*; "
             "the full list of their licences is at https://docs.python.org/3/license.html",
        source="https://www.python.org/downloads/source/"),
    NativeComponent(
        "Microsoft Visual C++ runtime", "LicenseRef-Microsoft-VC-Redistributable",
        ("VCRUNTIME140*.dll", "MSVCP140*.dll", "msvcp140-*.dll"),
        (PYTHON_LICENSE,),
        note="Microsoft Distributable Code, redistributed unmodified; see the "
             "\"Additional Conditions for this Windows binary build\" section of the "
             "Python licence file."),
    NativeComponent(
        "OpenSSL (Python ssl/hashlib)", "Apache-2.0", ("libcrypto-3*.dll", "libssl-3*.dll"),
        (PYTHON_LICENSE,), source="https://github.com/openssl/openssl"),
    NativeComponent(
        "OpenSSL (statically linked in cryptography)", "Apache-2.0",
        ("_rust.pyd",), ("cryptography-*/**/LICENSE*",),
        source="https://github.com/openssl/openssl"),
    NativeComponent(
        "libffi", "MIT", ("libffi-*.dll",), (PYTHON_LICENSE,),
        source="https://github.com/libffi/libffi"),
    NativeComponent(
        "SQLite", "blessing", ("sqlite3.dll",),
        note="Public domain; no licence text is required.",
        source="https://sqlite.org/copyright.html"),
    NativeComponent(
        "NVDA Controller Client", "LGPL-2.1-only", ("nvdaControllerClient*.dll",),
        ("accessible-output2-*/nvdaControllerClient-LGPL-2.1.txt",
         "prismatoid-*/**/nvdaController/lgpl-2.1.txt"),
        note="Shipped by accessible_output2 as a separate, replaceable DLL (64-bit only). "
             "Its source is in the LGPL sources ZIP (see the start of this file).",
        source="https://github.com/nvaccess/nvda"),
    NativeComponent(
        "libheif", "LGPL-3.0-or-later", ("libheif*.dll",),
        ("pi_heif-*/**/LICENSES_bundled.txt", "recurring-ical-events-*/**/LICENSE"),
        note="Bundled by the pi-heif wheel as a separate, replaceable DLL. Its source and "
             "build recipe are in the LGPL sources ZIP (see the start of this file).",
        source="https://github.com/strukturag/libheif", bundled_version=True),
    NativeComponent(
        "libde265", "LGPL-3.0-or-later", ("libde265*.dll",),
        ("pi_heif-*/**/LICENSES_bundled.txt", "recurring-ical-events-*/**/LICENSE"),
        note="Bundled by the pi-heif wheel as a separate, replaceable DLL. Its source and "
             "build recipe are in the LGPL sources ZIP (see the start of this file).",
        source="https://github.com/strukturag/libde265", bundled_version=True),
    NativeComponent(
        "MinGW-w64 runtime (libgcc, libstdc++, libwinpthread)",
        "GPL-3.0-or-later WITH GCC-exception-3.1 AND MIT",
        ("libgcc_s_seh-*.dll", "libstdc++-*.dll", "libwinpthread-*.dll"),
        ("MinGW-w64-*.txt",),
        note="Bundled by the pi-heif wheel.",
        source="https://sourceforge.net/p/mingw-w64/mingw-w64/"),
    NativeComponent(
        "libxml2, libxslt, libiconv and zlib (statically linked in lxml)",
        "MIT AND LGPL-2.1-or-later AND Zlib", ("etree.cp*.pyd",),
        ("lxml-*/**/LICENSES.txt",),
        note="libiconv (LGPL-2.1) is statically linked into lxml's etree extension, itself "
             "a separate file built from public sources (https://github.com/lxml/lxml) that "
             "can be replaced.",
        source="https://lxml.de/"),
    NativeComponent(
        "wxWidgets", "LGPL-2.0-or-later WITH WxWindows-exception-3.1", ("wx*u_*.dll",),
        ("wxPython-*/**/LICENSE.txt",), source="https://github.com/wxWidgets/wxWidgets"),
    NativeComponent(
        "PyInstaller bootloader", "GPL-2.0-or-later WITH Bootloader-exception",
        ("Perspective Meetings.exe",), ("pyinstaller-*/**/COPYING.txt",),
        version_from="pyinstaller",
        note="The launcher executable; the bootloader exception allows the bundled "
             "application to be distributed under its own licence.",
        source="https://github.com/pyinstaller/pyinstaller"),
)

# Notes for collected Python distributions, keyed by normalised name.
DISTRIBUTION_NOTES = {
    name: "Dual licensed; distributed here under Apache-2.0."
    for name in ("caldav", "calendaring-config", "icalendar-searcher")
}
DISTRIBUTION_NOTES.update({
    "pi-heif": "Its own code is BSD-3-Clause; its binary wheel bundles libheif and "
               "libde265 (LGPL-3.0), listed under native components. It decodes only: "
               "it carries no HEVC encoder.",
    "pyinstaller": "Only the bootloader ships (see native components).",
    "prismatoid": "Includes prism.dll; MPL-2.0 source: https://github.com/ethindp/prism",
    "certifi": "MPL-2.0 source: https://github.com/certifi/python-certifi",
})


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _file_version(path: Path) -> str:
    """The fixed file version from a Windows version resource, or ""."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        version = ctypes.WinDLL("version")
        size = version.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return ""
        buffer = ctypes.create_string_buffer(size)
        if not version.GetFileVersionInfoW(str(path), 0, size, buffer):
            return ""
        pointer = ctypes.c_void_p()
        length = wintypes.UINT()
        if version.VerQueryValueW(buffer, r"\VarFileInfo\Translation",
                                  ctypes.byref(pointer), ctypes.byref(length)) and length.value:
            language, codepage = (wintypes.WORD * 2).from_address(pointer.value)
            key = rf"\StringFileInfo\{language:04x}{codepage:04x}\ProductVersion"
            if version.VerQueryValueW(buffer, key, ctypes.byref(pointer),
                                      ctypes.byref(length)) and length.value:
                text = ctypes.wstring_at(pointer.value, length.value).rstrip(chr(0)).strip()
                if text and re.match(r"\d", text):
                    return text.replace(", ", ".")
        if not version.VerQueryValueW(buffer, "\\", ctypes.byref(pointer), ctypes.byref(length)):
            return ""
        words = (wintypes.DWORD * 4).from_address(pointer.value + 8)  # dwFileVersionMS/LS
        parts = [words[0] >> 16, words[0] & 0xFFFF, words[1] >> 16, words[1] & 0xFFFF]
        while len(parts) > 2 and parts[-1] == 0:
            parts.pop()
        return ".".join(map(str, parts)) if any(parts) else ""
    except Exception:  # noqa: BLE001 - a missing version is not an error
        return ""


def _relative(path: Path, base: Path) -> str:
    return path.relative_to(base).as_posix()


def _metadata_licence(metadata, fallback: str = "see licence text") -> str:
    expression = metadata.get("License-Expression")
    if expression:
        return expression.strip()
    licence = (metadata.get("License") or "").strip()
    if licence and "\n" not in licence and len(licence) <= 80 and licence != "UNKNOWN":
        return licence
    classifiers = [c.split("::")[-1].strip() for c in metadata.get_all("Classifier") or []
                   if c.startswith("License ::")]
    return " / ".join(classifiers) or fallback


# First matching pattern wins; used only when no metadata names the licence.
_LICENCE_SIGNATURES = (
    (r"GNU LESSER GENERAL PUBLIC LICENSE\s+Version 3", "LGPL-3.0-or-later"),
    (r"GNU LESSER GENERAL PUBLIC LICENSE\s+Version 2.1", "LGPL-2.1-or-later"),
    (r"Mozilla Public License,? (Version|v\.?) ?2\.0", "MPL-2.0"),
    (r"Apache License,?\s+Version 2\.0", "Apache-2.0"),
    ("PYTHON SOFTWARE FOUNDATION LICENSE", "PSF-2.0"),
    ("Permission is hereby granted, free of charge", "MIT"),
    ("Neither the name", "BSD-3-Clause"),
    ("Redistribution and use in source and binary forms", "BSD-2-Clause"),
    ("Permission to use, copy, modify, and/?or distribute", "ISC"),
)


def _installed_licence(name: str, version: str) -> str:
    """The licence from the installed distribution's metadata, if it is this version."""
    try:
        import importlib.metadata

        distribution = importlib.metadata.distribution(name)
    except Exception:  # noqa: BLE001 - not installed here
        return ""
    if version and distribution.version != version:
        return ""
    return _metadata_licence(distribution.metadata, fallback="")


def _sniff_licence(texts: list[Path]) -> str:
    for path in texts:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[:4000]
        except OSError:
            continue
        for pattern, spdx in _LICENCE_SIGNATURES:
            if re.search(pattern, text, re.IGNORECASE):
                return f"{spdx} (detected from licence text)"
    return ""


def collected_distributions(licenses_dir: Path) -> list[Entry]:
    """One entry per ``<Name>-<version>`` folder in the collected licenses folder."""
    entries = []
    for folder in sorted((p for p in licenses_dir.iterdir() if p.is_dir()),
                         key=lambda p: p.name.lower()):
        name, _, version = folder.name.rpartition("-")
        if not name:
            name, version = folder.name, ""
        licence = ""
        metadata_files = sorted(folder.glob("*.dist-info/METADATA"))
        if metadata_files:
            metadata = Parser().parsestr(metadata_files[0].read_text(encoding="utf-8",
                                                                     errors="replace"))
            name = metadata.get("Name", name)
            version = metadata.get("Version", version)
            licence = _metadata_licence(metadata, fallback="")
        spdx = folder / "LICENSE-SPDX.txt"
        if spdx.is_file():
            match = re.search(r"^License:\s*(.+)$", spdx.read_text(encoding="utf-8"), re.MULTILINE)
            if match:
                licence = match.group(1).strip()
        files = sorted((p for p in folder.rglob("*")
                        if p.is_file() and p.name not in _NOT_LICENCE),
                       key=lambda p: _relative(p, folder).lower())
        licence = (licence or _installed_licence(name, version) or _sniff_licence(files)
                   or "see licence text")
        texts = [_relative(p, licenses_dir.parent) for p in files]
        entries.append(Entry(name, version, licence, texts,
                             note=DISTRIBUTION_NOTES.get(_normalise(name), "")))
    return entries


def _runtime_heif_version(licenses_dir: Path, name: str) -> str:
    """libheif / libde265 version from the installed pi-heif, if it is the bundled one."""
    try:
        import importlib.metadata

        installed = importlib.metadata.version("pi_heif")
        if not (licenses_dir / f"pi_heif-{installed}").is_dir():
            return ""
        import pi_heif

        info = pi_heif.libheif_info()
    except Exception:  # noqa: BLE001 - not installed here
        return ""
    if name == "libheif":
        return str(info.get("libheif", ""))
    match = re.search(r"version ([0-9][0-9.]*)", str(info.get("decoders", {}).get(name, "")))
    return match.group(1) if match else ""


def _bundled_version(licenses_dir: Path, name: str) -> str:
    runtime = _runtime_heif_version(licenses_dir, name)
    if runtime:
        return runtime
    for listing in licenses_dir.glob("pi_heif-*/**/LICENSES_bundled.txt"):
        text = listing.read_text(encoding="utf-8", errors="replace")
        block = re.search(rf"^Name:\s*{re.escape(name)}\s*$(.*?)(?=^Name:|\Z)", text,
                          re.MULTILINE | re.DOTALL | re.IGNORECASE)
        if block:
            match = re.search(r"/tree/v?([0-9][^/\s]*)", block.group(1))
            if match:
                return match.group(1)
    return ""


def native_components(application: Path, licenses_dir: Path,
                      table: tuple[NativeComponent, ...] = NATIVE_COMPONENTS) -> list[Entry]:
    """Curated native components whose files are present in the application."""
    shipped = [p for p in application.rglob("*")
               if p.is_file() and licenses_dir not in p.parents]
    entries = []
    for component in table:
        files = sorted({p for p in shipped
                        if any(p.match(pattern) for pattern in component.files)},
                       key=lambda p: _relative(p, application).lower())
        if not files:
            continue
        version = ""
        if component.version_from:
            folders = sorted(licenses_dir.glob(f"{component.version_from}-*"))
            if folders:
                version = folders[0].name.rpartition("-")[2]
        if not version and component.bundled_version:
            version = _bundled_version(licenses_dir, component.name)
        version = version or next(filter(None, map(_file_version, files)), "") or component.version
        texts = []
        for pattern in component.licence_text:
            texts.extend(_relative(p, licenses_dir.parent)
                         for p in sorted(licenses_dir.glob(pattern)) if p.is_file())
        names = [_relative(p, application) for p in files]
        if len(names) > 6:
            names = names[:6] + [f"and {len(names) - 6} more"]
        entries.append(Entry(component.name, version, component.licence,
                             list(dict.fromkeys(texts)), names, component.note,
                             component.source))
    return entries


def _app_version() -> str:
    import ast

    tree = ast.parse((REPOSITORY / "perspective_meetings" / "__init__.py").read_text(
        encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "__version__"
                for target in node.targets):
            return str(ast.literal_eval(node.value))
    return ""


def lgpl_sources_name(version: str) -> str:
    return f"Perspective-Meetings-{version}-lgpl-sources.zip"


def _header(application_name: str) -> list[str]:
    version = _app_version()
    return [
        (f"{application_name} is licensed under the MIT License; its text is in "
        f"licenses/{PROJECT_LICENSE}."),
        "",
        ("It is distributed together with the third-party components listed below. Each "
        "component remains under its own licence, which neither changes nor is changed by "
        "the MIT License of Perspective Meetings. The full licence texts are in the "
        "licenses folder beside the application."),
        "",
        ("Source code for the LGPL libraries (the NVDA Controller Client, libheif and "
        f"libde265) is in {lgpl_sources_name(version)}, published with this release at "
        "https://github.com/Community-Access/perspective-meetings-windows/releases/tag/"
        f"v{version} . If it is ever unavailable, write to support@community-access.org "
        "and the same source will be sent to you, for at least three years after this "
        "release. The LGPL Python modules recurring-ical-events and x_wr_timezone are "
        "shipped as their own .py source files in _internal."),
    ]


def render_text(native: list[Entry], distributions: list[Entry],
                application_name: str = "Perspective Meetings") -> str:
    lines = ["THIRD-PARTY NOTICES", "", *_header(application_name), ""]
    for title, entries in (("Native components", native),
                           ("Python distributions", distributions)):
        lines += [title, "=" * len(title), ""]
        for entry in entries:
            lines.append(f"{entry.name} {entry.version}".rstrip())
            lines.append(f"  Licence: {entry.licence}")
            if entry.files:
                lines.append(f"  Files: {', '.join(entry.files)}")
            lines.append("  Licence text: " + (", ".join(entry.licence_text)
                                               or "none included in this folder"))
            if entry.note:
                lines.append(f"  Note: {entry.note}")
            if entry.source:
                lines.append(f"  Source: {entry.source}")
            lines.append("")
    return "\r\n".join(lines)


def render_markdown(native: list[Entry], distributions: list[Entry],
                    application_name: str = "Perspective Meetings") -> str:
    lines = ["# Third-party notices", "", *_header(application_name), "",
             ("This file was generated from a release build by "
             "`packaging/third_party_notices.py`."), ""]
    for title, entries in (("Native components", native),
                           ("Python distributions", distributions)):
        lines += [f"## {title}", ""]
        for entry in entries:
            parts = [f"- **{entry.name}** {entry.version}".rstrip() + f": {entry.licence}."]
            if entry.files:
                parts.append("Files: " + ", ".join(f"`{f}`" for f in entry.files) + ".")
            parts.append("Licence text: " + (", ".join(f"`{t}`" for t in entry.licence_text)
                                             or "none included") + ".")
            if entry.note:
                parts.append(entry.note)
            if entry.source:
                parts.append(f"Source: <{entry.source}>")
            lines.append(" ".join(parts))
        lines.append("")
    return "\n".join(lines)


def _collect(application: Path, licenses_dir: Path) -> tuple[list[Entry], list[Entry]]:
    if not licenses_dir.is_dir():
        raise FileNotFoundError(f"licenses folder not found: {licenses_dir}")
    return native_components(application, licenses_dir), collected_distributions(licenses_dir)


def write_third_party_notices(application: Path, licenses_dir: Path) -> Path:
    """Write THIRD-PARTY-NOTICES.txt into ``application`` and return its path."""
    application, licenses_dir = Path(application), Path(licenses_dir)
    native, distributions = _collect(application, licenses_dir)
    target = application / NOTICE_NAME
    target.write_bytes(render_text(native, distributions).encode("utf-8"))
    return target


def write_markdown_notices(application: Path, licenses_dir: Path, target: Path) -> Path:
    native, distributions = _collect(Path(application), Path(licenses_dir))
    target = Path(target)
    target.write_text(render_markdown(native, distributions), encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--application", type=Path, required=True,
                        help="Built application folder (holds the licenses folder)")
    parser.add_argument("--licenses", type=Path,
                        help="Collected licenses folder (default: <application>\\licenses)")
    parser.add_argument("--output", type=Path, default=REPOSITORY / MARKDOWN_NAME,
                        help=f"Markdown file to write (default: repository {MARKDOWN_NAME})")
    parser.add_argument("--text", action="store_true",
                        help=f"Also write {NOTICE_NAME} into the application folder")
    args = parser.parse_args(argv)
    licenses_dir = args.licenses or args.application / "licenses"
    print(write_markdown_notices(args.application, licenses_dir, args.output))
    if args.text:
        print(write_third_party_notices(args.application, licenses_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
