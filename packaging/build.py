"""Build Windows one-folder, portable ZIP and optional installer."""

import argparse
import ast
import importlib.metadata
import importlib.util
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

WINDOWS = Path(__file__).resolve().parents[1]
PACKAGING = Path(__file__).resolve().parent
DOCUMENTATION = WINDOWS if (WINDOWS / "USER-GUIDE.md").is_file() else WINDOWS.parent / "docs" / "windows"
NAME = "Perspective Meetings"
MARKER = "perspective-meetings.portable"
# Screen-reader speech bridges (speech.py). Their wheels carry the reader client
# DLLs, so nothing is added to assets by hand.
SPEECH_MODULES = ("prism", "accessible_output2", "libloader", "platform_utils", "comtypes")
SPEECH_DISTRIBUTIONS = ("prismatoid", "accessible_output2", "libloader", "platform-utils",
                        "comtypes")


def add_speech_license_notes(destination):
    """accessible_output2 ships NVDA's controller client (LGPL-2.1) without its
    text; Prism ships the same text, so place a copy beside accessible_output2."""
    prism = importlib.metadata.distribution("prismatoid")
    lgpl = next((f for f in prism.files or [] if f.name.lower() == "lgpl-2.1.txt"), None)
    if lgpl is None or not Path(prism.locate_file(lgpl)).is_file():
        raise RuntimeError("LGPL-2.1 text for the NVDA controller client not found in prismatoid")
    ao2 = importlib.metadata.distribution("accessible_output2")
    folder = destination / f"{ao2.metadata['Name']}-{ao2.version}"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(prism.locate_file(lgpl), folder / "nvdaControllerClient-LGPL-2.1.txt")


def copy_documentation(application):
    for filename in ("USER-GUIDE.md", "WHATS-NEW.md", "RELEASE-NOTES.md", "CHANGELOG.md",
                     "KEYBOARD-REFERENCE.md", "PRIVACY.md"):
        shutil.copy2(DOCUMENTATION / filename, application / filename)
    # Perspective Meetings is MIT: the licence text sits beside the app as well as
    # in licenses\, and THIRD-PARTY-NOTICES.txt says what else ships and under what.
    shutil.copy2(WINDOWS / "LICENSE", application / "LICENSE.txt")
    (application / "packaging").mkdir()
    shutil.copy2(DOCUMENTATION / "packaging" / "README.md",
                 application / "packaging" / "README.md")


def _installed(name):
    try:
        importlib.metadata.distribution(name)
    except importlib.metadata.PackageNotFoundError:
        return False
    return True


def require_licenses(destination, analysis_path):
    destination.mkdir()
    shutil.copy2(WINDOWS / "LICENSE", destination / "Perspective-Meetings-MIT.txt")
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if not python_license.is_file():
        raise RuntimeError(f"Python license not found: {python_license}")
    shutil.copy2(python_license, destination / "Python-LICENSE.txt")
    analysis = ast.literal_eval(analysis_path.read_text(encoding="utf-8"))
    module_names = {
        entry[0].split(".")[0]
        for section in analysis if isinstance(section, list)
        for entry in section
        if isinstance(entry, tuple) and len(entry) >= 3 and isinstance(entry[0], str)
    }
    distribution_map = importlib.metadata.packages_distributions()
    packages = {"wxPython", "numpy", "PyInstaller", "altgraph", "pyinstaller-hooks-contrib",
                *SPEECH_DISTRIBUTIONS}
    # Shipped by PyInstaller's setuptools runtime hook without appearing under its
    # own name in the analysis, so its licence was missed in 2.1.0's first build.
    packages.update(name for name in ("tomli",) if _installed(name))
    packages.update(
        name for module in module_names for name in distribution_map.get(module, [])
    )
    for package in sorted(packages):
        # The project license is already copied above, including for editable installs.
        if package.lower().replace("_", "-") == "perspective-meetings-windows":
            continue
        dist = importlib.metadata.distribution(package)
        files = dist.files or []
        licenses = [
            f for f in files
            if ("license" in str(f).lower() or "copying" in str(f).lower())
            and (".dist-info" in str(f).lower() or str(f).lower().startswith("wx/"))
        ]
        if not licenses:
            expression = dist.metadata.get("License-Expression") or dist.metadata.get("License")
            if expression:
                package_dir = destination / f"{dist.metadata['Name']}-{dist.version}"
                package_dir.mkdir(parents=True, exist_ok=True)
                (package_dir / "LICENSE-SPDX.txt").write_text(
                    f"{dist.metadata['Name']} {dist.version}\nLicense: {expression}\n",
                    encoding="utf-8",
                )
                continue
            raise RuntimeError(f"No installed license files or SPDX metadata found for {package}")
        package_dir = destination / f"{dist.metadata['Name']}-{dist.version}"
        for item in licenses:
            source = Path(dist.locate_file(item))
            if source.is_file():
                target = package_dir / Path(*item.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)


def version_resource(version):
    """PyInstaller version resource so Windows shows the release version on the exe."""
    numbers = [int(part) for part in version.split(".")[:3]]
    if len(numbers) != 3 or any(number < 0 or number > 65535 for number in numbers):
        raise ValueError(f"__version__ must be MAJOR.MINOR.PATCH, not {version!r}")
    quad = (*numbers, 0)
    strings = {
        "CompanyName": "Community Access",
        "FileDescription": NAME,
        "FileVersion": version,
        "InternalName": NAME,
        "LegalCopyright": "Copyright (c) 2026 Community Access and Techopolis",
        "OriginalFilename": f"{NAME}.exe",
        "ProductName": NAME,
        "ProductVersion": version,
    }
    entries = ",\n".join(f"          StringStruct({key!r}, {value!r})"
                          for key, value in strings.items())
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={quad}, prodvers={quad}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
{entries}
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True,
                        help="new, nonexistent output directory")
    parser.add_argument("--installer", action="store_true", help="also compile Inno Setup installer")
    parser.add_argument("--iscc", help="path to ISCC.exe (defaults to PATH)")
    parser.add_argument("--signer", type=Path,
                        help="QUILL code_signing.py for a fail-closed signed build")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("A Windows Python interpreter is required.")
    if importlib.util.find_spec("PyInstaller") is None:
        parser.error("PyInstaller is missing from this Python environment.")
    if importlib.util.find_spec("wx") is None or importlib.util.find_spec("numpy") is None:
        parser.error("wxPython and numpy must be installed in this Python environment.")
    if importlib.util.find_spec("tzdata") is None:
        parser.error("tzdata is required to package calendar time-zone support.")
    if any(importlib.util.find_spec(name) is None for name in ("msal", "requests", "win32crypt")):
        parser.error("msal, requests and pywin32 are required to package Outlook support.")
    if (importlib.util.find_spec("google") is None
            or importlib.util.find_spec("google.oauth2") is None):
        parser.error("google-auth is required to package Google Calendar support.")
    if any(importlib.util.find_spec(name) is None for name in
           ("caldav", "icalendar", "recurring_ical_events", "vobject", "niquests")):
        parser.error("caldav, icalendar, recurring-ical-events, vobject and niquests "
                     "are required to package iCloud support.")
    if importlib.util.find_spec("cryptography") is None:
        parser.error("cryptography is required to verify signed update lists.")
    if any(importlib.util.find_spec(name) is None for name in SPEECH_MODULES):
        parser.error("prismatoid, accessible_output2 (with libloader and platform-utils) and "
                     "comtypes are required to package screen-reader speech.")
    assets = WINDOWS / "perspective_meetings" / "assets"
    icon = assets / "perspective-meetings.ico"
    if not icon.is_file():
        parser.error(f"Application icon is missing: {icon}")
    asset_files = sorted(p for p in assets.iterdir() if p.is_file() and p.suffix.lower() in {".ico", ".png"})
    iscc = args.iscc or shutil.which("ISCC.exe")
    if args.installer and (not iscc or not Path(iscc).is_file()):
        parser.error("Inno Setup ISCC.exe is required; pass --iscc or add it to PATH.")
    signer = args.signer.resolve() if args.signer else None
    if signer and not signer.is_file():
        parser.error(f"Signing script not found: {signer}")
    output = args.output.resolve()
    if output.exists():
        parser.error(f"Output already exists; choose a fresh directory: {output}")
    output.mkdir(parents=True)

    module = ast.parse((WINDOWS / "perspective_meetings" / "__init__.py").read_text(encoding="utf-8"))
    app_version = next(
        ast.literal_eval(node.value)
        for node in module.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets)
    )
    prism_native = Path(importlib.metadata.distribution("prismatoid").locate_file("prism/_native"))
    (output / "work").mkdir()
    version_file = output / "work" / "version-info.txt"
    version_file.write_text(version_resource(app_version), encoding="utf-8")
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
        "--name", NAME, "--icon", str(icon), "--paths", str(WINDOWS),
        "--version-file", str(version_file),
        "--distpath", str(output / "dist"), "--workpath", str(output / "work"),
        "--specpath", str(output / "work"), "--collect-all", "tzdata",
        "--collect-submodules", "caldav", "--collect-submodules", "niquests",
        "--collect-submodules", "recurring_ical_events",
        # Speech bridges, collected as QUILL's builds do: Prism's native library
        # and cffi module (prism/_native), and accessible_output2's reader DLLs,
        # which it loads from _MEIPASS/accessible_output2/lib when frozen.
        "--collect-all", "prism", "--copy-metadata", "prismatoid",
        "--hidden-import", "_cffi_backend",
        "--add-binary", f"{prism_native / '_prism_cffi.pyd'};prism/_native",
        "--collect-all", "accessible_output2",
        "--collect-submodules", "libloader", "--collect-submodules", "platform_utils",
        # comtypes, including the UIAutomationCore wrappers in comtypes.gen.
        "--collect-submodules", "comtypes",
        # The update checker verifies the signed release list with Ed25519; it is
        # imported lazily, so name it rather than trust the analysis to find it.
        "--hidden-import", "cryptography.hazmat.primitives.asymmetric.ed25519",
        "--hidden-import", "perspective_meetings.update_config",
    ]
    for package in ("urllib3", "urllib3_future"):
        if importlib.util.find_spec(package) is not None:
            command.extend(["--collect-submodules", package])
    # niquests (caldav) installs urllib3-future, which replaces urllib3 for every
    # requests user too (Outlook, updater). Its HTTP/2 and HTTP/3 stacks (jh2,
    # qh3 with native code) and wassima's certificates must be bundled whole, or
    # HTTPS fails in the frozen app with NotImplementedError "HTTP2Protocol".
    for package in ("urllib3_future", "jh2", "qh3", "wassima"):
        if importlib.util.find_spec(package) is not None:
            command.extend(["--collect-all", package])
    for asset in asset_files:
        command.extend(["--add-data", f"{asset};perspective_meetings\\assets"])
    command.append(str(PACKAGING / "launcher.py"))
    subprocess.run(command, check=True, cwd=WINDOWS)
    application = output / "dist" / NAME
    (application / "assets").mkdir()
    for asset in asset_files:
        shutil.copy2(asset, application / "assets" / asset.name)
    require_licenses(application / "licenses", output / "work" / NAME / "Analysis-00.toc")
    add_speech_license_notes(application / "licenses")
    # Imported here: tests load this file with run_path, which does not put
    # packaging\ on sys.path.
    sys.path.insert(0, str(PACKAGING))
    from third_party_notices import write_third_party_notices
    write_third_party_notices(application, application / "licenses")
    copy_documentation(application)

    sign_env = os.environ.copy()
    sign_env.update(QUILL_SIGN_VERSION=app_version, QUILL_SIGN_DEV="0",
                    QUILL_SIGN_REQUIRED="1")
    if signer:
        subprocess.run([sys.executable, str(signer), "sign-tree", str(application)],
                       check=True, cwd=WINDOWS, env=sign_env)
        binaries = sorted(p for p in application.rglob("*")
                          if p.is_file() and p.suffix.lower() in {".exe", ".dll"})
        if application / f"{NAME}.exe" not in binaries:
            raise RuntimeError("The application executable is missing after signing.")
        for offset in range(0, len(binaries), 20):
            subprocess.run([sys.executable, str(signer), "verify",
                            *(str(path) for path in binaries[offset:offset + 20])],
                           check=True, cwd=WINDOWS, env=sign_env)

    portable_root = output / "portable"
    portable_app = portable_root / NAME
    shutil.copytree(application, portable_app)
    (portable_app / MARKER).write_text("Portable edition\n", encoding="utf-8")
    (portable_app / "data").mkdir()
    (portable_app / "data" / "README.txt").write_text(
        "Private local data is stored here. Back up this folder securely before upgrading.\n",
        encoding="utf-8",
    )
    qualifier = "" if signer else "-UNSIGNED"
    archive = output / f"Perspective-Meetings-{app_version}-portable{qualifier}.zip"
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(portable_app.rglob("*")):
            if item.is_file():
                zf.write(item, item.relative_to(portable_root))
    if args.installer:
        inno_command = [
            str(iscc), f"/DAppSource={application}", f"/DAppVersion={app_version}",
            f"/DOutputDir={output}",
        ]
        if signer:
            inno_command.extend([
                "/DSign",
                f"/Squilltrusted=$q{sys.executable}$q $q{signer}$q sign $f",
            ])
        inno_command.append(str(PACKAGING / "installer.iss"))
        subprocess.run(inno_command, check=True, cwd=WINDOWS, env=sign_env)
        if signer:
            installer = output / f"Perspective-Meetings-{app_version}-setup.exe"
            subprocess.run([sys.executable, str(signer), "verify", str(installer)],
                           check=True, cwd=WINDOWS, env=sign_env)
    print(f"{'Signed' if signer else 'Unsigned'} build artifacts: {output}")


if __name__ == "__main__":
    main()
