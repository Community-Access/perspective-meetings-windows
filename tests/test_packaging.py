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
    monkeypatch.setitem(main.__globals__, "check_release_contents", lambda *_args: None)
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
    binaries = ("Perspective Meetings.exe", "_internal/python314.dll", "_internal/VCRUNTIME140.dll",
                "_internal/wx/wxbase332u_vc140_x64.dll", "_internal/helper.EXE")
    # The MCP server is built on its own and copied in before signing.
    signed = (*binaries, "Perspective Meetings MCP.exe")

    def run(command, **kwargs):
        calls.append(command)
        if "-m" in command and "--onefile" in command:
            target = output / "mcp-dist"
            target.mkdir(parents=True)
            (target / "Perspective Meetings MCP.exe").write_bytes(b"mcp")
        elif "-m" in command:
            application = output / "dist" / "Perspective Meetings"
            application.mkdir(parents=True)
            (application / "_internal" / "wx").mkdir(parents=True)
            for binary in binaries:
                (application / binary).write_bytes(b"unsigned")
            (application / "_internal" / "wx" / "_core.pyd").write_bytes(b"unsigned")
        elif "sign" in command:
            # Every .exe and .dll is signed, vendors' included, before packaging.
            application = output / "dist" / "Perspective Meetings"
            assert sorted(command[3:]) == sorted(str(application / b) for b in signed)
            for path in command[3:]:
                Path(path).write_bytes(b"signed")
        elif "verify" in command and "setup.exe" not in command[-1]:
            application = output / "dist" / "Perspective Meetings"
            assert sorted(command[3:]) == sorted(str(application / b) for b in signed)
        elif command[0] == str(iscc):
            assert "/DSign" in command
            assert any(argument.startswith("/Squilltrusted=") for argument in command)
            assert (output / "dist" / "Perspective Meetings" / "Perspective Meetings.exe").read_bytes() == b"signed"
            assert (output / "dist" / "Perspective Meetings" / "Perspective Meetings MCP.exe").read_bytes() == b"signed"
            (output / f"Perspective-Meetings-{version}-setup.exe").touch()
        assert kwargs["check"]

    monkeypatch.setattr(script["subprocess"], "run", run)
    main()

    with ZipFile(output / f"Perspective-Meetings-{version}-portable.zip") as archive:
        for binary in signed:
            assert archive.read(f"Perspective Meetings/{binary}") == b"signed", binary
        # A .pyd is neither an .exe nor a .dll and is left as its maker built it.
        assert archive.read("Perspective Meetings/_internal/wx/_core.pyd") == b"unsigned"
    assert license_analyses == [output / "work" / "Perspective Meetings" / "Analysis-00.toc",
                                output / "mcp-work" / "Perspective Meetings MCP" / "Analysis-00.toc"]
    assert any("verify" in command and "setup.exe" in command[-1] for command in calls)
    assert not any("sign-tree" in command for command in calls)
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
             f"Perspective-Meetings-{version}-documentation.zip",
             f"Perspective-Meetings-{version}-lgpl-sources.zip"]
    assert assets["asset_names"](version) == names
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


def _fake_release(root):
    internal = root / "_internal"
    (internal / "accessible_output2" / "lib").mkdir(parents=True)
    (internal / "accessible_output2" / "lib" / "nvdaControllerClient64.dll").touch()
    (internal / "recurring_ical_events").mkdir()
    (internal / "recurring_ical_events" / "__init__.py").touch()
    (internal / "x_wr_timezone.py").touch()
    return internal


def test_release_contents_refuse_unredistributable_and_unused_files(tmp_path):
    windows = Path(__file__).resolve().parents[1]
    check = run_path(str(windows / "packaging" / "build.py"))["check_release_contents"]
    internal = _fake_release(tmp_path)
    check(tmp_path)
    for bad in (internal / "accessible_output2" / "lib" / "ZDSRAPI_x64.dll",
                internal / "accessible_output2" / "lib" / "dolapi.dll",
                internal / "libx265-217-abc.dll", internal / "numpy" / "__init__.pyc",
                internal / "pytest" / "x.pyc"):
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.touch()
        with pytest.raises(RuntimeError, match="must not ship"):
            check(tmp_path)
        bad.unlink()
        if bad.parent.name in ("numpy", "pytest"):
            bad.parent.rmdir()
    (internal / "x_wr_timezone.py").unlink()
    with pytest.raises(RuntimeError, match=r"\.py files"):
        check(tmp_path)


def test_build_hooks_keep_only_the_nvda_client_and_ship_lgpl_python_as_source():
    windows = Path(__file__).resolve().parents[1]
    hooks = windows / "packaging" / "hooks"
    ao2 = (hooks / "hook-accessible_output2.py").read_text(encoding="utf-8")
    assert "nvdaControllerClient64.dll" in ao2 and "collect_dynamic_libs" not in ao2
    for name in ("recurring_ical_events", "x_wr_timezone"):
        assert 'module_collection_mode = "py"' in (hooks / f"hook-{name}.py").read_text(
            encoding="utf-8")
    build = (windows / "packaging" / "build.py").read_text(encoding="utf-8")
    assert '"--collect-all", "accessible_output2"' not in build
    assert '"--additional-hooks-dir", str(PACKAGING / "hooks")' in build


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

