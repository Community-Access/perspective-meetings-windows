# Third-party licence review: Perspective Meetings 2.1.0

First reviewed 2026-12-23 against the signed release build
`pm-2.1.0-20261223-final` (one-folder PyInstaller app) and its `work` folder
(`PYZ-00.toc`, `COLLECT-00.toc`, `xref-Perspective Meetings.html`), which show
what code actually ships. Jeff approved every recommendation the same day; the
release build `pm-2.1.0-20261223-licensed` carries them out, and this document
now describes that build. What changed, and how each change is enforced, is in
[Decisions and how they were carried out](#decisions-and-how-they-were-carried-out).

Decision of record: Perspective Meetings' own code stays MIT (`LICENSE`); every
third-party component keeps its own licence. The generated notice is
`THIRD-PARTY-NOTICES.md` (from `packaging/third_party_notices.py`).

"Shipped" means the code is in the bundle (a file in `_internal`, or modules in
the PYZ archive inside the exe), not only that a licence text was collected.
Guesses are marked **(guess)**.

## Native binaries

| Component | Version | What ships | Licence (SPDX) | Redistribute? | Obligations | Source of finding |
|---|---|---|---|---|---|---|
| PyInstaller bootloader | 6.22.3 | `Perspective Meetings.exe` | GPL-2.0-or-later WITH Bootloader-exception | Yes | Notice. The exception frees the bundled app from the GPL | pyinstaller COPYING.txt |
| Python runtime | 3.14.8 | `python314.dll`, `python3.dll`, stdlib `.pyd` files, `base_library.zip` | PSF-2.0 | Yes | Notice. Its bundled Expat, mpdecimal, HACL* and zlib notices are **not** in Python-LICENSE.txt, so the generated notice links to docs.python.org/3/license.html | Python-LICENSE.txt |
| OpenSSL (Python) | 3.5.9 | `libcrypto-3.dll`, `libssl-3.dll` | Apache-2.0 | Yes | Notice | file version resource, Python-LICENSE.txt |
| OpenSSL (cryptography) | 4.0.3 | statically linked in `cryptography/hazmat/bindings/_rust.pyd` | Apache-2.0 | Yes | Notice | `backend.openssl_version_text()` |
| libffi, SQLite, bzip2, liblzma, zstd | Python's | `libffi-8.dll`, `sqlite3.dll` (3.50.4), `_bz2`/`_lzma`/`_zstd.pyd` | MIT; blessing; bzip2-1.0.6; 0BSD; BSD-3-Clause | Yes | Notice (none for SQLite) | Python-LICENSE.txt |
| MS Visual C++ runtime | 14.51.36247 | `VCRUNTIME140.dll`, `VCRUNTIME140_1.dll`, `MSVCP140.dll` | Microsoft Distributable Code | Yes, unmodified, Windows only | No changes to the files' notices, no use of Microsoft trademarks | "Additional Conditions" in Python-LICENSE.txt |
| wxWidgets (wxPython) | 3.3.4 / 4.3.2 | `wx/*.dll`, `wx/*.pyd` | LGPL-2.0-or-later WITH WxWindows-exception-3.1 | Yes | Notice. The exception lifts the LGPL binary conditions | wxPython dist-info |
| NVDA Controller Client | not versioned (linked 2010-02-19) | `accessible_output2/lib/nvdaControllerClient64.dll` only | LGPL-2.1 | Yes | Licence text (included), separate replaceable DLL (met), source (met: the LGPL sources ZIP) | prismatoid LICENSES/nvdaController, PE header, NVDA history |
| Prism native | 0.18.3 | `prism/_native/prism.dll`, `_prism_cffi.pyd` | MPL-2.0 (bundles simdutf Apache-2.0, fmt/moderncom MIT, concurrentqueue BSD, dr_wav PD; NVDA RPC stubs relicensed MPL-2.0) | Yes | Notice plus telling users where the MPL source is (the generated notice links it) | prismatoid NOTICE |
| JAWS client (jfwapi) | - | not shipped (accessible_output2 and Prism use JAWS's COM API) | - | - | - | file inventory |
| libheif | 1.23.0 | `libheif-*.dll` (from pi-heif 1.4.0, built with x265 and every encoder off) | LGPL-3.0-or-later | Yes | Licence text (LGPL-3 and GPL-3 texts are in licenses, via recurring-ical-events and caldav), replaceable DLL (met), source and build recipe (met: the LGPL sources ZIP) | `pi_heif.libheif_info()`; pi-heif's `LICENSES_bundled.txt` still says 1.18.1 and is out of date |
| libde265 | 1.1.1 | `libde265-*.dll` (from pi-heif 1.4.0, the MSYS2 package) | LGPL-3.0-or-later | Yes | Same as libheif | `pi_heif.libheif_info()` |
| MinGW-w64 runtime | - | `libgcc_s_seh-1`, `libstdc++-6`, `libwinpthread-1` DLLs (from pi-heif) | GPL-3.0-or-later WITH GCC-exception-3.1; MIT | Yes | Notice: the GCC runtime exception and the winpthreads licence are in `licenses` (`packaging/licenses`) | upstream COPYING.RUNTIME, winpthreads COPYING |
| lxml's libxml2 2.11.9, libxslt 1.1.45, libiconv, zlib | lxml 6.1.3 | statically linked in `lxml/etree.pyd` | MIT, MIT, **LGPL-2.1**, Zlib | Yes | Notice. Accepted (decision 5): the `.pyd` is a separate, replaceable file built from public sources | lxml LICENSES.txt; GNU-libiconv-only strings (`UCS-4-INTERNAL`) in the pyd |
| Pillow's bundled codecs | 13.0.0 | `PIL/*.pyd` (libjpeg-turbo, libpng, libtiff, libwebp, libavif/aom/dav1d, FreeType, HarfBuzz, lcms2, OpenJPEG, xz, zlib) | MIT-CMU plus their own (FreeType under FTL) | Yes | Notice, which Pillow's LICENSE carries. FTL asks for a credit in the docs | Pillow LICENSE |
| pywin32 | 312 | `pywin32_system32/*.dll`, `win32/*.pyd`, `pythonwin/win32ui.pyd` | PSF-2.0 | Yes | Notice | dist-info |

No longer shipped (2.1.0 final build only): x265 4.3 (GPL-2.0), the Dolphin,
System Access, PC-Talker and ZDSR client DLLs (proprietary, no grant), the
32-bit NVDA client, numpy's OpenBLAS and second `msvcp140`, and pythonnet's
`Python.Runtime.dll` and `ClrLoader.dll`.

## Python distributions (all shipped unless noted; all redistributable)

| Licence | Distributions |
|---|---|
| MIT / MIT-0 / 0BSD / ISC | accessible_output2 0.17, anyio, beautifulsoup4, brotli, cffi (MIT-0), chardet 7.6.0 (0BSD), charset-normalizer, comtypes, dnspython (ISC), h11, h2, hpack, hyperframe, jaraco.\*, jh2, keyring, libloader, more-itertools, msal, msal-extensions, platform_utils, platformdirs, PyJWT, pytz, PyYAML, six, soupsieve, truststore, tzlocal, urllib3 2.8.0, urllib3-future, wassima |
| BSD-2/3-Clause | httpcore2, httpx2, icalendar, idna, lxml, lxml_html_clean, olefile, pi-heif 1.4.0 (its own code; its DLLs are above), pyasn1, pyasn1_modules, pycparser, pywin32-ctypes, qh3 (**(guess)** its Rust `_hazmat.pyd` statically links crypto crates under their own permissive licences, which its LICENSE file does not list), websockets, zstandard |
| Apache-2.0 | bcrypt, cryptography (or BSD-3), google-auth, niquests, requests, tzdata, vobject, python-dateutil (or BSD-3), sniffio (or MIT) |
| GPL-3.0-or-later OR Apache-2.0 | caldav, calendaring-config, icalendar-searcher. Taken under Apache-2.0 (the notice says so) |
| PSF-2.0 | defusedxml, typing_extensions, pywin32 |
| MIT-CMU | Pillow |
| MPL-2.0 | certifi (unmodified `cacert.pem`; notice plus a source link), prismatoid |
| **LGPL-3.0-or-later** | **recurring-ical-events 3.10.3, x_wr_timezone 3.0.0**: pure Python, shipped as their own `.py` files in `_internal` (decision 4) |

The licence folders for code that does not ship (the Google Cloud packages and
protobuf, which share the `google` namespace with google-auth; altgraph and
pyinstaller-hooks-contrib, which are build tools; tomli, attrs, colorama,
MarkupSafe and packaging, which nothing in the bundle imports) are no longer
collected.

## Decisions and how they were carried out

Approved by Jeff on 2026-12-23.

1. **x265 (GPL-2.0) via pillow_heif: replaced by pi-heif.** Perspective Meetings
   only *decodes* HEIC (`icloud_contacts.py` opens the image and re-saves it as
   JPEG or PNG). pi-heif 1.4.0 is pillow-heif's decode-only build with the same
   `register_heif_opener()` API. Its Windows wheel was checked before the
   switch: it carries `libheif`, `libde265`, the MinGW-w64 runtime and
   `_pi_heif.pyd`, no `libx265`, and no file mentions x265; at run time
   `libheif_info()` lists libde265 as the only decoder and no HEVC encoder.
   `tests/test_icloud_contacts.py` decodes a HEIC fixture through the real code
   path, and the frozen self-check decodes one inside the built app. pillow-heif
   is still installed on the build machine (other projects use it), so
   `build.py` excludes it and refuses a build that contains `libx265*.dll` or
   `_pillow_heif*.pyd`.
2. **Proprietary reader DLLs: dropped.** `packaging/hooks/hook-accessible_output2.py`
   overrides the contrib hook and bundles only `nvdaControllerClient64.dll`; the
   build refuses `dolapi.dll`, `SAAPI32.dll`, `PCTKUSR*.dll`, `ZDSRAPI*.dll`
   and the 32-bit NVDA client. accessible_output2's own `Auto` would lose
   *every* output when one DLL is missing (it catches only `OutputError`, and a
   missing DLL raises `OSError`), so `speech.py` now builds the output list
   itself and skips the ones that fail. Checked in the frozen build with JAWS
   running: Prism reports JAWS running and NVDA not available (NVDA was not
   running; it was not started beside JAWS), accessible_output2 loads its NVDA
   output from the remaining DLL and reports JAWS running, and the test phrase
   was spoken through Prism. Prism's SAPI and OneCore backends load too; the app
   deliberately never self-voices with them (its fallbacks are the UI
   Automation notification and the status box), so SAPI is not a speech route.
3. **LGPL sources: published.** `packaging/lgpl_sources.py` makes
   `Perspective-Meetings-2.1.0-lgpl-sources.zip`, a release asset listed in
   `SHA256SUMS.txt`: NVDA at commit `afa2f0679a90` (the last controller-client
   change before the DLL's 2010-02-19 link date), libheif 1.23.0, libde265
   1.1.1, the MSYS2 libde265 recipe, and the pi-heif 1.4.0 source, whose
   `libheif/windows/mingw-w64-libheif/PKGBUILD` built the shipped libheif.
   Every download is pinned by SHA-256, and the zip is refused if the build's
   pi-heif, libheif or libde265 version differs from the one it describes.
   THIRD-PARTY-NOTICES names the zip and its release page and adds a written
   offer (support@community-access.org, at least three years). **(guess)** The
   NVDA commit is inferred from dates; accessible_output2 does not say which
   source its DLL was built from.
4. **recurring-ical-events and x_wr_timezone: plain `.py` files.**
   `packaging/hooks` sets `module_collection_mode = "py"` for both; the build
   refuses to finish without `_internal/recurring_ical_events/__init__.py` and
   `_internal/x_wr_timezone.py`, and the frozen self-check confirms they load
   from source files.
5. **libiconv in lxml: accepted** with its notice, which now says why.
6. **Signing: every `.exe` and `.dll` (since 2.1.2).** Up to 2.1.1, `build.py`
   signed only `Perspective Meetings.exe`, and QuillVille refused the portable
   ZIP because 22 of its 108 programs were unsigned or signed by their makers.
   From 2.1.2 `build.py` signs every `.exe` and `.dll` in the build, third-party
   ones included, as QUILL's own builds do, and Inno Setup signs the installer
   and its uninstaller. `.pyd` files ship as their makers left them.

## Unused code removed

`build.py`'s `EXCLUDED_MODULES`, each one reached only through an optional or
development import. The build refuses to finish if one of them ships. Proved
with the frozen self-check (every Perspective Meetings module and every library
it reaches for imports; a repeating invitation expands; a vCard parses; a HEIC
photo decodes; the speech bridges load), the frozen update check (a real HTTPS
request) and the full test suite.

- **pytest, _pytest, pluggy, iniconfig, py**, `tests`, `recurring_ical_events.test`
  and `comtypes.test`: swept in by `--collect-submodules`.
- **numpy** (about 27 MB with OpenBLAS), **psutil**, **threadpoolctl**: optional
  imports in Pillow, comtypes and pytest. wxPython still needs numpy installed
  to build; it is not bundled.
- **pythonnet, clr_loader, pyreadline3, readline**: `pdb` and `site` reach
  pyreadline3, which reaches the .NET bridge.
- **setuptools, pkg_resources, _distutils_hack, wheel**: PyInstaller's
  setuptools runtime hook and cffi's distutils shim.
- **rich, Pygments, markdown-it-py, mdurl, click**: httpx2's command line.
- **Werkzeug**: websockets' router.
- **tkinter, PIL._imagingtk, PIL.ImageTk**: tkinter is not bundled.

The application folder went from 177 MB to 116 MB, and the portable ZIP from
81.4 MB to about 57 MB.
