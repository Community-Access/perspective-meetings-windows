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
# Code the analysis drags in through optional imports and that the app never
# runs (docs/licences-review-2.1.md, "Bundled but unused"). Each was checked by
# the frozen self-check and the test suite before it was left out.
EXCLUDED_MODULES = (
    "numpy", "threadpoolctl", "psutil",  # optional in Pillow, comtypes and pytest
    "pytest", "_pytest", "pluggy", "iniconfig", "py", "tests",  # test packages
    "recurring_ical_events.test", "comtypes.test",
    "pythonnet", "clr", "clr_loader", "pyreadline3", "readline",  # pdb's readline
    "setuptools", "pkg_resources", "_distutils_hack", "wheel",  # PyInstaller hook
    "rich", "pygments", "markdown_it", "mdurl", "click",  # httpx2's command line
    "werkzeug",  # websockets' router
    "tkinter", "_tkinter", "PIL._imagingtk", "PIL.ImageTk",
    # Still installed beside pi-heif on build machines: never bundle the
    # pillow-heif build, which carries the x265 encoder (GPL-2.0).
    "pillow_heif", "_pillow_heif",
)
# Files a release must not carry (docs/licences-review-2.1.md): reader client
# DLLs with no redistribution grant, the 32-bit NVDA client a 64-bit app never
# loads, and x265.
FORBIDDEN_FILES = ("dolapi.dll", "SAAPI32.dll", "PCTKUSR*.dll", "ZDSRAPI*.dll",
                   "nvdaControllerClient32.dll", "libx265*.dll", "_pillow_heif*.pyd")
# LGPL-3.0 Python code that must ship as plain, replaceable .py files.
REPLACEABLE_SOURCES = ("recurring_ical_events/__init__.py", "x_wr_timezone.py")


def check_release_contents(application):
    """Fail the build if it carries a forbidden file or an excluded package, or
    if the LGPL Python modules were compiled into the archive."""
    internal = application / "_internal"
    found = sorted({str(path.relative_to(application)) for pattern in FORBIDDEN_FILES
                    for path in application.rglob(pattern)})
    found += sorted(str(path.relative_to(application)) for name in EXCLUDED_MODULES
                    if "." not in name
                    for path in (internal / name, internal / f"{name}.py",
                                 internal / f"{name}.pyc") if path.exists())
    if found:
        raise RuntimeError("The build carries files it must not ship: " + ", ".join(found))
    missing = [name for name in REPLACEABLE_SOURCES if not (internal / name).is_file()]
    if missing:
        raise RuntimeError("LGPL modules are not shipped as .py files: " + ", ".join(missing))
    if not (internal / "accessible_output2" / "lib" / "nvdaControllerClient64.dll").is_file():
        raise RuntimeError("The NVDA controller client is missing from the build.")


SIGNED_SUFFIXES = (".exe", ".dll")


def signable_binaries(application):
    """Every .exe and .dll in the build, sorted: what a signed build signs."""
    return sorted(path for path in application.rglob("*")
                  if path.is_file() and path.suffix.lower() in SIGNED_SUFFIXES)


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
    for filename in ("MCP.md", "DAV-IMPLEMENTATION.md"):
        shutil.copy2(WINDOWS / filename, application / filename)
    (application / "packaging").mkdir()
    shutil.copy2(DOCUMENTATION / "packaging" / "README.md",
                 application / "packaging" / "README.md")


# Namespace packages several distributions share: a distribution's licence is
# collected only if one of its own modules ships.
NAMESPACE_PACKAGES = ("google",)


def _ships_from(distribution, namespace, module_paths):
    """True when *distribution* provides a module under *namespace* that ships."""
    own = set()
    for item in importlib.metadata.distribution(distribution).files or []:
        parts = item.parts
        if len(parts) >= 2 and parts[0] == namespace and item.suffix == ".py":
            own.add(f"{namespace}.{parts[1].removesuffix('.py')}")
    return any(path == name or path.startswith(name + ".") for path in module_paths
               for name in own)


def require_licenses(destination, analysis_path):
    destination.mkdir(exist_ok=True)
    shutil.copy2(WINDOWS / "LICENSE", destination / "Perspective-Meetings-MIT.txt")
    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if not python_license.is_file():
        raise RuntimeError(f"Python license not found: {python_license}")
    shutil.copy2(python_license, destination / "Python-LICENSE.txt")
    # Licence texts for native files that come without one (the MinGW-w64 runtime
    # bundled by pi-heif); see packaging/licenses.
    for text in sorted((PACKAGING / "licenses").glob("*.txt")):
        shutil.copy2(text, destination / text.name)
    analysis = ast.literal_eval(analysis_path.read_text(encoding="utf-8"))
    # Extension modules are named with backslashes ("tomli\_parser"), so split on both.
    module_paths = {
        entry[0].replace("\\", ".")
        for section in analysis if isinstance(section, list)
        for entry in section
        if isinstance(entry, tuple) and len(entry) >= 3 and isinstance(entry[0], str)
    }
    module_names = {path.split(".")[0] for path in module_paths}
    distribution_map = importlib.metadata.packages_distributions()
    # Only what ships: the PyInstaller bootloader is the exe; altgraph and the
    # hooks are build tools and are not distributed.
    packages = {"wxPython", "PyInstaller", *SPEECH_DISTRIBUTIONS}
    for module in module_names:
        for name in distribution_map.get(module, []):
            if module in NAMESPACE_PACKAGES and not _ships_from(name, module, module_paths):
                continue  # e.g. google-cloud-*: same "google" namespace, not bundled
            packages.add(name)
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
    if importlib.util.find_spec("wx") is None:
        parser.error("wxPython must be installed in this Python environment.")
    if importlib.util.find_spec("pi_heif") is None:
        parser.error("pi-heif is required to package HEIC contact photos.")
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
        "--additional-hooks-dir", str(PACKAGING / "hooks"),
        "--collect-submodules", "caldav", "--collect-submodules", "niquests",
        "--collect-submodules", "recurring_ical_events",
        # Speech bridges: Prism's native library and cffi module (prism/_native),
        # and accessible_output2 with only the NVDA client DLL (hooks/), which it
        # loads from _MEIPASS/accessible_output2/lib when frozen.
        "--collect-all", "prism", "--copy-metadata", "prismatoid",
        "--hidden-import", "_cffi_backend",
        "--add-binary", f"{prism_native / '_prism_cffi.pyd'};prism/_native",
        "--collect-submodules", "accessible_output2", "--copy-metadata", "accessible_output2",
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
    for module in EXCLUDED_MODULES:
        command.extend(["--exclude-module", module])
    for asset in asset_files:
        command.extend(["--add-data", f"{asset};perspective_meetings\\assets"])
    command.append(str(PACKAGING / "launcher.py"))
    subprocess.run(command, check=True, cwd=WINDOWS)
    application = output / "dist" / NAME
    # The local MCP server: a console program beside the app. It is built with
    # the same hooks and exclusions, so it carries nothing the app may not ship.
    mcp_command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--console",
        "--name", "Perspective Meetings MCP", "--paths", str(WINDOWS),
        "--version-file", str(version_file),
        "--distpath", str(output / "mcp-dist"), "--workpath", str(output / "mcp-work"),
        "--specpath", str(output / "mcp-work"),
        "--additional-hooks-dir", str(PACKAGING / "hooks"),
    ]
    for module in EXCLUDED_MODULES:
        mcp_command.extend(["--exclude-module", module])
    mcp_command.append(str(PACKAGING / "mcp_launcher.py"))
    subprocess.run(mcp_command, check=True, cwd=WINDOWS)
    shutil.copy2(output / "mcp-dist" / "Perspective Meetings MCP.exe",
                 application / "Perspective Meetings MCP.exe")
    check_release_contents(application)
    (application / "assets").mkdir()
    for asset in asset_files:
        shutil.copy2(asset, application / "assets" / asset.name)
    require_licenses(application / "licenses", output / "work" / NAME / "Analysis-00.toc")
    require_licenses(application / "licenses",
                     output / "mcp-work" / "Perspective Meetings MCP" / "Analysis-00.toc")
    add_speech_license_notes(application / "licenses")
    # Imported here: tests load this file with run_path, which does not put
    # packaging\ on sys.path.
    sys.path.insert(0, str(PACKAGING))
    from third_party_notices import write_third_party_notices
    write_third_party_notices(application, application / "licenses")
    copy_documentation(application)

    sign_env = os.environ.copy()
    sign_env.update(QUILL_SIGN_VERSION=app_version, QUILL_SIGN_DEV="0",
                    QUILL_SIGN="1", QUILL_SIGN_REQUIRED="1")
    if signer:
        # Every .exe and .dll we ship carries our signature, vendors' included
        # (Microsoft's runtime, Python's, wx, Prism, the NVDA client, pywin32),
        # as QUILL's own builds do. QuillVille refuses a portable ZIP in which any
        # .exe or .dll is unsigned or signed by anyone else: 2.1.1 signed only the
        # launcher and was refused. Signing happens before the portable copy and
        # the installer are made, so both editions carry the signed files.
        executable = application / f"{NAME}.exe"
        if not executable.is_file():
            raise RuntimeError("The application executable is missing before signing.")
        binaries = [str(path) for path in signable_binaries(application)]
        subprocess.run([sys.executable, str(signer), "sign", *binaries],
                       check=True, cwd=WINDOWS, env=sign_env)
        subprocess.run([sys.executable, str(signer), "verify", *binaries],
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
