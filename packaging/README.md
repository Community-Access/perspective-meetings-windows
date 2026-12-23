# Windows release build groundwork

The Windows companion is developed in partnership with Techopolis, whose
original work and innovation made it possible. See the
[partnership and Techopolis attribution](../USER-GUIDE.md#partnership-and-techopolis).

The build produces unsigned development artifacts by default. An optional
release build uses QUILL's Azure Trusted Signing script, signs and verifies
the application binaries before packaging, and uses Inno Setup to sign the
installer and uninstaller. A signature does not establish release acceptance.
The release owner must review dependencies, verify hashes and signatures, and
perform clean-machine, upgrade and accessibility acceptance tests before
publication. Never place signing credentials in source or artifacts.
Builds read the family's signed release list (see
`perspective_meetings/update_config.py`): Help > Check for Updates says whether
a newer version is listed and can download and verify it. Nothing installs
itself.

## Prerequisites and build

Use Windows with a supported Python (3.10 or later), wxPython, its numpy
dependency, tzdata, msal, requests, pywin32, google-auth, caldav, icalendar,
recurring-ical-events, vobject, PyInstaller and their dependencies in the **same**
environment. Install or provision them separately; this script never downloads
anything. For an installer, install Inno Setup 6 separately and put `ISCC.exe`
on PATH or pass its full path. The Python and package distributions must include
their license files. Pin and audit exact versions for a release; the project
currently does not provide a release lock file. The supplied
`perspective_meetings\assets\perspective-meetings.ico` is required. PNG and ICO
files in that directory are included in PyInstaller's internal
`perspective_meetings\assets` package directory for runtime lookup, and in
`assets` beside the executable.

From the repository root:

```powershell
python packaging\build.py --output packaging\build-output
python packaging\build.py --output packaging\installer-output --installer --iscc "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
python packaging\build.py --output packaging\signed-output --installer --iscc "C:\path\to\ISCC.exe" --signer "C:\QUILL\scripts\code_signing.py"
```

Run the first command for the portable and one-folder development builds.
Run the second only if you also need an installer and have Inno Setup at
the supplied path; adjust that path for your machine. The third uses the
existing QUILL signer and requires an authorized Azure Trusted Signing
credential and its toolchain. It fails if signing or verification fails.
Use separate, new
output directories as shown. If a command reports a missing dependency or
license, correct the named prerequisite in the same Python environment and
choose a new output directory before retrying.

Each output directory must not already exist. The script fails if prerequisites
are missing and never removes or overwrites an existing output. It produces a
PyInstaller one-folder build in `dist\Perspective Meetings`, a self-contained
portable ZIP, and, when requested, a per-user Inno Setup installer. Files under
`work` and `portable` are build intermediates. License notices for the app,
Python, wxPython, numpy, PyInstaller and distributions detected in PyInstaller's
analysis are included with both editions. Build in an isolated environment to
avoid unintentionally bundling unrelated installed packages, and review all
third-party attribution and dependency licenses before publishing.

Bundled dependencies include `recurring-ical-events` and `x-wr-timezone`,
licensed under the GNU Lesser General Public License, version 3 or later.
Their license texts and a copy of the GNU GPL are in the `licenses` directory.
The [application source](https://github.com/Community-Access/perspective-meetings-windows)
and the build instructions above can be used to rebuild with modified library
versions. The libraries' source is available from
[recurring-ical-events](https://pypi.org/project/recurring-ical-events/) and
[x-wr-timezone](https://pypi.org/project/x-wr-timezone/).

## Release assets

Every name comes from `__version__` in `perspective_meetings\__init__.py`;
nothing in the packaging carries a hard-coded version. A signed build writes
`Perspective-Meetings-<version>-setup.exe` and
`Perspective-Meetings-<version>-portable.zip` (unsigned builds add
`-UNSIGNED`). The application executable and the installer carry the same
version in their Windows file properties.

After a signed build, make the documentation ZIP and checksums in the same
output folder:

```powershell
python packaging\release_assets.py --output packaging\signed-output
```

It renders each user-facing Markdown document with pandoc as accessible HTML
and EPUB into `Perspective-Meetings-<version>-documentation.zip`, then writes
`SHA256SUMS.txt` for the setup, portable ZIP and documentation ZIP. Pandoc
must be installed separately; the script downloads and uploads nothing, and
it refuses to overwrite existing files.

## Validate before distributing

1. In an isolated test environment, extract the portable ZIP to a writable
   folder and start the executable. Create a synthetic meeting, exit and
   reopen to check that data persists beside the executable.
2. Separately test the installer, app launch, upgrade and both data-retaining
   and explicitly confirmed data-removing uninstall paths. Check the actual
   remaining data; do not test destructive paths against important data.
3. Complete keyboard and screen-reader testing, manual integration tests,
   license review, signing and signature/hash verification. Record results
   and unresolved failures. Neither signing nor an automated test pass alone
   is evidence of release acceptance.

The installed/source edition uses `%LOCALAPPDATA%\Perspective Meetings`.
Only a frozen executable with `perspective-meetings.portable` **beside the
executable** selects portable mode; the working directory is irrelevant. The
portable `data` directory is created beside the executable and tested for
write access. If that fails, the app reports an error rather than writing
elsewhere; move the whole extracted folder to a writable location and retry.
Core portable use does not require installation or registry registration.

## Data and upgrades

The installer installs for the current user, makes a Start menu shortcut, and
offers an optional desktop shortcut. It does not replace the per-user database.
Uninstall retains it by default. Interactive uninstall separately asks twice
before deleting the current user's known meeting and calendar database files;
other files and backups are not removed. Silent uninstall always retains data.
Close the app before upgrading or uninstalling. Outlook's protected token cache
and preferences are retained even when database deletion is selected; use
Outlook's Disconnect command before uninstalling to remove local tokens.

For a portable upgrade, close the app and copy the entire `data` directory to a
secure backup: it can contain private links and calendar information and is not
encrypted. Extract the new ZIP to a **new** folder, verify it, then copy your
backed-up `data` into that folder without overwriting unrelated files. Keep the
old folder and backup until the new version is verified. Do not copy a portable
marker into an installed edition or install over a portable directory. No
automatic backup, migration, update verification or rollback is provided.
