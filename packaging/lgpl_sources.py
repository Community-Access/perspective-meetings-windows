"""Make Perspective-Meetings-<version>-lgpl-sources.zip, a release asset.

The LGPL asks that whoever distributes a library's binary also makes its source
available. The release ships three LGPL libraries as separate, replaceable
DLLs: the NVDA Controller Client (LGPL-2.1), libheif and libde265 (LGPL-3.0).
This zip holds the source of each, as published by its project, plus the build
recipe that produced the shipped DLL, and a README naming which file is which.

Every download is pinned by SHA-256: a changed or substituted file stops the
build. ``release_assets.py`` calls ``sources_zip``; nothing is uploaded.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import re
import shutil
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

USER_AGENT = "PerspectiveMeetings-ReleaseBuild/1"
PI_HEIF_VERSION = "1.4.0"
LIBHEIF_VERSION = "1.23.0"
LIBDE265_VERSION = "1.1.1"
NVDA_COMMIT = "afa2f0679a905042ddcf1b51131b69bb8e33f741"
MSYS2_LIBDE265_COMMIT = "151a937bfc2d5afa3576ed379de63b282838d7ee"


@dataclass(frozen=True)
class Source:
    name: str  # file name inside the zip
    url: str
    sha256: str
    size: int


SOURCES = (
    Source(f"nvda-{NVDA_COMMIT[:12]}.tar.gz",
           f"https://codeload.github.com/nvaccess/nvda/tar.gz/{NVDA_COMMIT}",
           "a6c0df37073c8dc9e17c160f32085c7f29533add996a3adf80597021d129c92e", 1531125),
    Source(f"libheif-{LIBHEIF_VERSION}.tar.gz",
           f"https://github.com/strukturag/libheif/releases/download/v{LIBHEIF_VERSION}/"
           f"libheif-{LIBHEIF_VERSION}.tar.gz",
           "4c9182b18897617182eed12ab5eb9f9d855b3aa3a736d6bdb31abc034ec7d393", 2064049),
    Source(f"libde265-{LIBDE265_VERSION}.tar.gz",
           f"https://github.com/strukturag/libde265/releases/download/v{LIBDE265_VERSION}/"
           f"libde265-{LIBDE265_VERSION}.tar.gz",
           "fd48a927e94ed74fc7ce8829d222b9d8599fcbfe8b6448ba66705babc56ab219", 315566),
    Source("msys2-mingw-w64-libde265-PKGBUILD",
           f"https://raw.githubusercontent.com/msys2/MINGW-packages/{MSYS2_LIBDE265_COMMIT}/"
           "mingw-w64-libde265/PKGBUILD",
           "fc2de1efa3f6da827dc032252d3d6cdb0e2747d923870d0b04d6968596b50901", 2092),
    Source(f"pi_heif-{PI_HEIF_VERSION}.tar.gz",
           "https://files.pythonhosted.org/packages/6a/a2/"
           "70168b601b41bdf5726dfc8dc110eb4052a2e851fed9c9bdae95910e401d/"
           f"pi_heif-{PI_HEIF_VERSION}.tar.gz",
           "e1199d9d41d9ecc877cf3ae7322ff099f6404574f2e62da47590cd4ecb9ec554", 17125614),
)

README = f"""Source code for the LGPL libraries in Perspective Meetings {{version}}
====================================================================

Perspective Meetings is MIT-licensed. Its release ships three libraries under
the GNU Lesser General Public License as separate DLLs, which you may replace
with your own builds. This archive holds their source code.

1. NVDA Controller Client (LGPL-2.1)
   Shipped as: _internal\\accessible_output2\\lib\\nvdaControllerClient64.dll
   (from the accessible_output2 0.17 wheel; the DLL carries no version
   resource and was linked on 2010-02-19).
   Source: nvda-{NVDA_COMMIT[:12]}.tar.gz, the NV Access NVDA repository at
   commit {NVDA_COMMIT} (2010-02-18), the last change to the
   controller client before that link date. The client is built from
   source/NVDAHelper (client, interfaces/nvdaController, sconstruct);
   source/NVDAHelper/license.txt and extras/controllerClient/license.txt
   give its licence.
   Repository: https://github.com/nvaccess/nvda

2. libheif {LIBHEIF_VERSION} (LGPL-3.0)
   Shipped as: _internal\\libheif-*.dll (from the pi-heif {PI_HEIF_VERSION} wheel).
   Source: libheif-{LIBHEIF_VERSION}.tar.gz, the upstream release.
   Build recipe: pi_heif-{PI_HEIF_VERSION}.tar.gz, file
   libheif/windows/mingw-w64-libheif/PKGBUILD (MSYS2 MinGW-w64, x265 and
   every encoder off). The same archive is the source of the pi-heif
   extension (_pi_heif.*.pyd, BSD-3-Clause).
   Repository: https://github.com/strukturag/libheif

3. libde265 {LIBDE265_VERSION} (LGPL-3.0)
   Shipped as: _internal\\libde265-*.dll (from the pi-heif {PI_HEIF_VERSION} wheel).
   Source: libde265-{LIBDE265_VERSION}.tar.gz, the upstream release.
   Build recipe: msys2-mingw-w64-libde265-PKGBUILD, the MSYS2 package recipe
   at commit {MSYS2_LIBDE265_COMMIT}.
   Repository: https://github.com/strukturag/libde265

The LGPL texts are in the application's licenses folder. If this archive is
ever unavailable, write to support@community-access.org and a copy of the same
source will be sent to you, for at least three years after this release.
"""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fetch(source: Source, cache: Path, opener=urllib.request.urlopen) -> Path:
    """The verified download for *source*, from *cache* when already there."""
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / source.name
    if target.is_file() and _sha256(target) == source.sha256:
        return target
    partial = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(source.url, headers={"User-Agent": USER_AGENT})
    with opener(request, timeout=60) as response, partial.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    actual = _sha256(partial)
    if actual != source.sha256 or partial.stat().st_size != source.size:
        partial.unlink()
        raise RuntimeError(f"{source.url} does not match its pinned SHA-256 "
                           f"(got {actual}); refusing to package it.")
    partial.replace(target)
    return target


def check_bundled_versions(application: Path) -> None:
    """The zip must describe the DLLs this build ships, or nothing is made."""
    licenses = application / "licenses"
    if not list(licenses.glob(f"pi_heif-{PI_HEIF_VERSION}")):
        raise RuntimeError(f"The build does not ship pi-heif {PI_HEIF_VERSION}; "
                           "update lgpl_sources.py.")
    if importlib.metadata.version("pi_heif") != PI_HEIF_VERSION:
        raise RuntimeError("Installed pi-heif differs from the one this zip describes.")
    import pi_heif

    info = pi_heif.libheif_info()
    de265 = re.search(r"version ([0-9.]+)", info.get("decoders", {}).get("libde265", ""))
    found = (info.get("libheif"), de265.group(1) if de265 else "")
    if found != (LIBHEIF_VERSION, LIBDE265_VERSION):
        raise RuntimeError(f"pi-heif bundles libheif {found[0]} and libde265 {found[1]}; "
                           "update lgpl_sources.py.")
    for pattern in ("nvdaControllerClient64.dll", "libheif-*.dll", "libde265-*.dll"):
        if not list(application.rglob(pattern)):
            raise RuntimeError(f"{pattern} is not in the build; update lgpl_sources.py.")


def sources_zip(output: Path, version: str, application: Path, cache: Path,
                opener=urllib.request.urlopen) -> Path:
    archive = output / f"Perspective-Meetings-{version}-lgpl-sources.zip"
    if archive.exists():
        raise FileExistsError(f"{archive} already exists.")
    check_bundled_versions(application)
    files = [fetch(source, cache, opener) for source in SOURCES]
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("README.txt", README.format(version=version).replace("\n", "\r\n"))
        for path in files:
            zf.write(path, path.name)
    return archive
