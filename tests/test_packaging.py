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
                 "packaging/README.md", "MCP.md", "DAV-IMPLEMENTATION.md"):
        source = windows if name in ("MCP.md", "DAV-IMPLEMENTATION.md") else docs
        assert (tmp_path / name).read_bytes() == (source / name).read_bytes()

    for document in tmp_path.rglob("*.md"):
        for link in re.findall(r"(?<!!)\[[^\]]+\]\(([^)]+)\)", document.read_text(encoding="utf-8")):
            target = urlsplit(link)
            if not target.scheme and not target.netloc and target.path:
                assert (document.parent / unquote(target.path)).is_file(), (document, link)


def test_signed_build_signs_payload_before_archiving_and_installer(tmp_path, monkeypatch):
    windows = Path(__file__).resolve().parents[1]
    script = run_path(str(windows / "packaging" / "build.py"))
    main = script["main"]
    version = run_path(str(windows / "perspective_meetings" / "__init__.py"))["__version__"]
    license_analyses = []
    monkeypatch.setitem(main.__globals__, "require_licenses",
                        lambda _destination, analysis: license_analyses.append(analysis))
    monkeypatch.setitem(main.__globals__, "add_speech_license_notes", lambda *_args: None)
    monkeypatch.setitem(main.__globals__, "copy_documentation", lambda *_args: None)
    monkeypatch.setattr(script["importlib"].util, "find_spec", lambda _name: SimpleNamespace())
    monkeypatch.setattr(script["importlib"].metadata, "distribution",
                        lambda _name: SimpleNamespace(locate_file=lambda path: tmp_path / path))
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
        if "-m" in command and "--onefile" in command:
            target = output / "mcp-dist"
            target.mkdir(parents=True)
            (target / "Perspective Meetings MCP.exe").write_bytes(b"mcp")
        elif "-m" in command:
            application = output / "dist" / "Perspective Meetings"
            application.mkdir(parents=True)
            (application / "Perspective Meetings.exe").write_bytes(b"unsigned")
        elif "sign-tree" in command:
            (output / "dist" / "Perspective Meetings" / "Perspective Meetings.exe").write_bytes(
                b"signed")
            (output / "dist" / "Perspective Meetings" / "Perspective Meetings MCP.exe").write_bytes(
                b"signed-mcp")
        elif command[0] == str(iscc):
            assert "/DSign" in command
            assert any(argument.startswith("/Squilltrusted=") for argument in command)
            assert (output / "dist" / "Perspective Meetings" / "Perspective Meetings.exe").read_bytes() == b"signed"
            assert (output / "dist" / "Perspective Meetings" / "Perspective Meetings MCP.exe").read_bytes() == b"signed-mcp"
            (output / f"Perspective-Meetings-{version}-setup.exe").touch()
        assert kwargs["check"]

    monkeypatch.setattr(script["subprocess"], "run", run)
    main()

    with ZipFile(output / f"Perspective-Meetings-{version}-portable.zip") as archive:
        assert archive.read("Perspective Meetings/Perspective Meetings.exe") == b"signed"
        assert archive.read("Perspective Meetings/Perspective Meetings MCP.exe") == b"signed-mcp"
    assert license_analyses == [output / "work" / "Perspective Meetings" / "Analysis-00.toc",
                                output / "mcp-work" / "Perspective Meetings MCP" / "Analysis-00.toc"]
    assert any("verify" in command and str(output / "dist" / "Perspective Meetings" /
                                            "Perspective Meetings MCP.exe") in command
               for command in calls)
    assert any("verify" in command and "setup.exe" in command[-1] for command in calls)
    installer_script = (windows / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert "SignedUninstaller=yes" in installer_script


def test_installer_reports_progress_for_quiet_installs():
    """QuillVille runs the setup quietly and reads its stage and percentage.

    The fragment is a copy of QUILL's installer/progress-report.isi; a quiet
    first install passes /DESKTOPICON=yes for the desktop shortcut.
    """
    packaging = Path(__file__).resolve().parents[1] / "packaging"
    installer = (packaging / "installer.iss").read_text(encoding="utf-8")
    fragment = (packaging / "progress-report.isi").read_text(encoding="utf-8")
    assert '#include "progress-report.isi"' in installer
    assert "Check: WantsDesktopIcon" in installer
    assert "{param:DESKTOPICON|no}" in installer
    for marker in ("{param:PROGRESSFILE|}", "stage=", "percent=", "cancel=",
                   "<event('PrepareToInstall')>", "<event('CurInstallProgressChanged')>",
                   "MoveFileExW@kernel32.dll"):
        assert marker in fragment, marker
