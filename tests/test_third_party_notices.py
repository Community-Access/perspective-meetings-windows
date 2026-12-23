"""packaging/third_party_notices.py, against a fake application folder."""

import importlib.util
import sys
from pathlib import Path

import pytest

_MODULE = Path(__file__).resolve().parents[1] / "packaging" / "third_party_notices.py"


@pytest.fixture(scope="module")
def notices():
    # Load by path: "packaging" is also the name of a PyPI distribution.
    spec = importlib.util.spec_from_file_location("third_party_notices", _MODULE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module by name
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(spec.name, None)


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def application(tmp_path):
    app = tmp_path / "Perspective Meetings"
    internal = app / "_internal"
    _write(app / "Perspective Meetings.exe")
    _write(internal / "python314.dll")
    _write(internal / "_brotli.cp314-win_amd64.pyd")  # not a stdlib extension
    _write(internal / "VCRUNTIME140.dll")
    _write(internal / "accessible_output2" / "lib" / "nvdaControllerClient64.dll")
    _write(internal / "libde265-0-abc.dll")
    _write(internal / "libwinpthread-1-abc.dll")
    licenses = app / "licenses"
    _write(licenses / "Perspective-Meetings-MIT.txt", "MIT License")
    _write(licenses / "Python-LICENSE.txt", "PSF")
    _write(licenses / "accessible-output2-0.17" / "nvdaControllerClient-LGPL-2.1.txt", "LGPL")
    _write(licenses / "accessible-output2-0.17" / "accessible_output2-0.17.dist-info" / "LICENSE",
           "Permission is hereby granted, free of charge, to any person")
    _write(licenses / "caldav-3.7.0" / "caldav-3.7.0.dist-info" / "METADATA",
           "Metadata-Version: 2.4\nName: caldav\nVersion: 3.7.0\n"
           "License-Expression: GPL-3.0-or-later OR Apache-2.0\n")
    _write(licenses / "caldav-3.7.0" / "caldav-3.7.0.dist-info" / "licenses" / "COPYING.APACHE")
    _write(licenses / "dnspython-2.9.0" / "LICENSE-SPDX.txt", "dnspython 2.9.0\nLicense: ISC\n")
    _write(licenses / "pyinstaller-6.22.3" / "pyinstaller-6.22.3.dist-info" / "licenses"
           / "COPYING.txt", "GPL")
    _write(licenses / "MinGW-w64-winpthreads.txt", "Permission is hereby granted")
    _write(licenses / "pi_heif-0.0.1" / "pi_heif-0.0.1.dist-info" / "licenses"
           / "LICENSES_bundled.txt",
           "Name: libheif\nLicense: LGPLv3\n  Source code: https://github.com/x/libheif/tree/v1.18.1\n"
           "\nName: libde265\nLicense: LGPLv3\n  Source code: https://github.com/x/libde265/tree/v1.0.15\n")
    return app


def test_writes_notice_with_header_and_every_component(notices, application):
    target = notices.write_third_party_notices(application, application / "licenses")
    assert target == application / "THIRD-PARTY-NOTICES.txt"
    text = target.read_text(encoding="utf-8")
    assert text.startswith("THIRD-PARTY NOTICES")
    assert "MIT License" in text and "licenses/Perspective-Meetings-MIT.txt" in text
    for name in ("caldav 3.7.0", "dnspython 2.9.0", "accessible-output2 0.17",
                 "NVDA Controller Client", "libde265 1.0.15",
                 "Microsoft Visual C++ runtime", "Python runtime",
                 "PyInstaller bootloader 6.22.3"):
        assert name in text, name
    # The project's own licence is the header, never a third-party component.
    assert "Perspective-Meetings-MIT.txt\n  Licence" not in text
    assert b"\r\n" in target.read_bytes()  # Notepad-friendly line endings
    # Where the LGPL sources are, and the written offer.
    assert "Perspective-Meetings-2.1.0-lgpl-sources.zip" in text
    assert "releases/tag/v2.1.0" in text and "support@community-access.org" in text
    for gone in ("dolapi", "SAAPI32", "PCTKUSR", "ZDSRAPI", "x265", "OpenBLAS"):
        assert gone not in text, gone


def test_curated_component_absent_from_build_is_omitted(notices, application):
    native = notices.native_components(application, application / "licenses")
    names = {entry.name for entry in native}
    assert "libheif" not in names  # no libheif DLL in this fake build
    assert "SQLite" not in names
    assert "libde265" in names


def test_native_entry_files_and_licence_text(notices, application):
    native = {e.name: e for e in notices.native_components(application, application / "licenses")}
    nvda = native["NVDA Controller Client"]
    assert nvda.files == ["_internal/accessible_output2/lib/nvdaControllerClient64.dll"]
    assert nvda.licence_text == ["licenses/accessible-output2-0.17/nvdaControllerClient-LGPL-2.1.txt"]
    assert native["libde265"].version == "1.0.15"  # read from LICENSES_bundled.txt
    assert "LGPL sources ZIP" in native["libde265"].note
    mingw = native["MinGW-w64 runtime (libgcc, libstdc++, libwinpthread)"]
    assert mingw.licence_text == ["licenses/MinGW-w64-winpthreads.txt"]
    lxml = next(c for c in notices.NATIVE_COMPONENTS if c.name.startswith("libxml2"))
    assert "libiconv" in lxml.note
    python = native["Python runtime"]
    assert "_internal/_brotli.cp314-win_amd64.pyd" not in python.files
    assert python.licence_text == ["licenses/Python-LICENSE.txt"]


def test_distribution_licences_from_metadata_spdx_and_text(notices, application, monkeypatch):
    monkeypatch.setattr(notices, "_installed_licence", lambda name, version: "")
    entries = {e.name: e for e in notices.collected_distributions(application / "licenses")}
    assert entries["caldav"].licence == "GPL-3.0-or-later OR Apache-2.0"
    assert "Apache-2.0" in entries["caldav"].note
    assert entries["caldav"].licence_text == [
        "licenses/caldav-3.7.0/caldav-3.7.0.dist-info/licenses/COPYING.APACHE"]
    assert entries["dnspython"].licence == "ISC"
    assert entries["accessible-output2"].licence.startswith("MIT")
    assert "Perspective-Meetings-MIT.txt" not in {e.name for e in entries.values()}


def test_markdown_cli_regenerates_static_copy(notices, application, tmp_path):
    output = tmp_path / "THIRD-PARTY-NOTICES.md"
    assert notices.main(["--application", str(application), "--output", str(output)]) == 0
    text = output.read_text(encoding="utf-8")
    assert text.startswith("# Third-party notices")
    assert "## Native components" in text and "## Python distributions" in text
    assert "**caldav** 3.7.0" in text
    assert not (application / "THIRD-PARTY-NOTICES.txt").exists()


def test_missing_licenses_folder_is_an_error(notices, tmp_path):
    with pytest.raises(FileNotFoundError):
        notices.write_third_party_notices(tmp_path, tmp_path / "licenses")


def test_heif_versions_come_from_the_bundled_pi_heif_when_installed(notices, tmp_path):
    pi_heif = pytest.importorskip("pi_heif")
    import importlib.metadata
    licenses = tmp_path / "licenses"
    (licenses / f"pi_heif-{importlib.metadata.version('pi_heif')}").mkdir(parents=True)
    # pi-heif's LICENSES_bundled.txt still names libheif 1.18.1; the DLL is newer.
    assert notices._bundled_version(licenses, "libheif") == pi_heif.libheif_info()["libheif"]
    assert notices._bundled_version(licenses, "libde265")
