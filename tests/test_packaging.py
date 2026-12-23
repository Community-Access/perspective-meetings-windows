import re
import sys
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

import pytest


def test_python_distribution_license_matches_project_license():
    windows = Path(__file__).resolve().parents[1]
    project_license = windows.parent / "LICENSE"
    if not project_license.is_file():
        pytest.skip("Standalone checkout has a single project license.")
    assert (windows / "LICENSE").read_text(encoding="utf-8") == project_license.read_text(encoding="utf-8")


def test_packaged_docs_preserve_guide_and_packaging_links(tmp_path):
    windows = Path(__file__).resolve().parents[1]
    copy_documentation = run_path(str(windows / "packaging" / "build.py"))["copy_documentation"]
    copy_documentation(tmp_path)
    docs = windows if (windows / "USER-GUIDE.md").is_file() else windows.parent / "docs" / "windows"
    for name in ("USER-GUIDE.md", "WHATS-NEW.md", "RELEASE-NOTES.md", "CHANGELOG.md",
                 "KEYBOARD-REFERENCE.md",
                 "packaging/README.md"):
        assert (tmp_path / name).read_bytes() == (docs / name).read_bytes()

    for document in tmp_path.rglob("*.md"):
        for link in re.findall(r"(?<!!)\[[^\]]+\]\(([^)]+)\)", document.read_text(encoding="utf-8")):
            target = urlsplit(link)
            if not target.scheme and not target.netloc and target.path:
                assert (document.parent / unquote(target.path)).is_file(), (document, link)


def test_signed_build_signs_payload_before_archiving_and_installer(tmp_path, monkeypatch):
    windows = Path(__file__).resolve().parents[1]
    script = run_path(str(windows / "packaging" / "build.py"))
    main = script["main"]
    monkeypatch.setitem(main.__globals__, "require_licenses", lambda *_args: None)
    monkeypatch.setitem(main.__globals__, "copy_documentation", lambda *_args: None)
    monkeypatch.setattr(script["importlib"].util, "find_spec", lambda _name: SimpleNamespace())
    output = tmp_path / "output"
    signer = tmp_path / "signer.py"
    iscc = tmp_path / "ISCC.exe"
    signer.touch()
    iscc.touch()
    monkeypatch.setattr(sys, "argv", ["build.py", "--output", str(output), "--installer",
                                    "--iscc", str(iscc), "--signer", str(signer)])
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if "-m" in command:
            application = output / "dist" / "Perspective Meetings"
            application.mkdir(parents=True)
            (application / "Perspective Meetings.exe").write_bytes(b"unsigned")
        elif "sign-tree" in command:
            (output / "dist" / "Perspective Meetings" / "Perspective Meetings.exe").write_bytes(
                b"signed")
        elif command[0] == str(iscc):
            assert "/DSign" in command
            assert any(argument.startswith("/Squilltrusted=") for argument in command)
            assert (output / "dist" / "Perspective Meetings" / "Perspective Meetings.exe").read_bytes() == b"signed"
            (output / "Perspective-Meetings-2.1.0-setup.exe").touch()
        assert kwargs["check"]

    monkeypatch.setattr(script["subprocess"], "run", run)
    main()

    with ZipFile(output / "Perspective-Meetings-2.1.0-portable.zip") as archive:
        assert archive.read("Perspective Meetings/Perspective Meetings.exe") == b"signed"
    assert any("verify" in command and "setup.exe" in command[-1] for command in calls)
    installer_script = (windows / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert "SignedUninstaller=yes" in installer_script


def test_release_assets_are_named_for_the_app_version(tmp_path):
    root = Path(__file__).resolve().parents[1]
    assets = run_path(str(root / "packaging" / "release_assets.py"))
    version = assets["app_version"]()
    init = (root / "perspective_meetings" / "__init__.py").read_text(encoding="utf-8")
    assert f'__version__ = "{version}"' in init
    names = [f"Perspective-Meetings-{version}-setup.exe",
             f"Perspective-Meetings-{version}-portable.zip",
             f"Perspective-Meetings-{version}-documentation.zip"]
    for name in names:
        (tmp_path / name).write_bytes(name.encode())
    sums = assets["checksums"](tmp_path, version).read_text(encoding="utf-8").splitlines()
    assert [line.split("  ")[1] for line in sums] == names
    assert all(len(line.split("  ")[0]) == 64 for line in sums)
    for source in assets["DOCUMENTS"]:
        assert (root / source).is_file(), source


def test_installer_and_portable_names_come_from_the_version():
    root = Path(__file__).resolve().parents[1]
    script = (root / "packaging" / "installer.iss").read_text(encoding="utf-8")
    build = (root / "packaging" / "build.py").read_text(encoding="utf-8")
    assert "Perspective-Meetings-{#AppVersion}-setup" in script
    assert 'f"Perspective-Meetings-{app_version}-portable{qualifier}.zip"' in build
    assert not re.search(r"\b\d+\.\d+\.\d+\b", script)
