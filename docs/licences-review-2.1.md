# Third-party licence review: Perspective Meetings 2.1.0

Reviewed 2026-12-23 against the signed release build
`C:\code\pm\builds\pm-2.1.0-20261223-final\dist\Perspective Meetings` (one-folder
PyInstaller app) and its `work` folder (`PYZ-00.toc`, `COLLECT-00.toc`,
`xref-Perspective Meetings.html`), which show what code actually ships.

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
| MS Visual C++ runtime | 14.51.36247 (+14.40 copy) | `VCRUNTIME140.dll`, `VCRUNTIME140_1.dll`, `MSVCP140.dll`, `numpy.libs/msvcp140-*.dll` | Microsoft Distributable Code | Yes, unmodified, Windows only | No changes to the files' notices, no use of Microsoft trademarks | "Additional Conditions" in Python-LICENSE.txt |
| wxWidgets (wxPython) | 3.3.4 / 4.3.2 | `wx/*.dll`, `wx/*.pyd` | LGPL-2.0-or-later WITH WxWindows-exception-3.1 | Yes | Notice. The exception lifts the LGPL binary conditions | wxPython dist-info |
| NVDA Controller Client | not versioned | `accessible_output2/lib/nvdaControllerClient32.dll`, `...64.dll` | LGPL-2.1 | Yes | Licence text (included), separate replaceable DLL (met), **source availability (not met)** | prismatoid LICENSES/nvdaController, build.py note |
| Prism native | 0.18.3 | `prism/_native/prism.dll`, `_prism_cffi.pyd` | MPL-2.0 (bundles simdutf Apache-2.0, fmt/moderncom MIT, concurrentqueue BSD, dr_wav PD; NVDA RPC stubs relicensed MPL-2.0) | Yes | Notice plus telling users where the MPL source is (the generated notice links it) | prismatoid NOTICE |
| Dolphin API client | 1228 | `accessible_output2/lib/dolapi.dll` | Proprietary (Dolphin Oceanic Ltd) | **Unclear** | No licence or redistribution grant found | version resource; web search found no terms |
| System Access API client | not versioned | `accessible_output2/lib/SAAPI32.dll` | Proprietary (Serotek) | **Unclear** | None found | same |
| PC-Talker API client | 10.0 | `accessible_output2/lib/PCTKUSR.dll`, `PCTKUSR64.dll` | Proprietary (Kochi System Development) | **Unclear** | None found | same |
| ZDSR API client | 1.0.0.0 | `accessible_output2/lib/ZDSRAPI.dll`, `ZDSRAPI_x64.dll` | Proprietary (ZDSR.COM) | **Unclear** | None found | same |
| JAWS client (jfwapi) | - | not shipped (accessible_output2 and Prism use JAWS's COM API) | - | - | - | file inventory |
| libheif | 1.23.6 | `libheif-*.dll` | LGPL-3.0-or-later | Yes | Licence text (LGPL-3 and GPL-3 texts are in licenses, via recurring-ical-events and caldav), replaceable DLL (met), **source availability (not met)** | pillow_heif LICENSES_bundled.txt |
| libde265 | 1.1.3 | `libde265-*.dll` | LGPL-3.0-or-later | Yes | Same as libheif | same |
| **x265** | 4.3 | `libx265-*.dll` (HEVC *encoder*; libheif links to it at load time) | **GPL-2.0-or-later** | Yes, but only under the GPL | GPL-2 source offer. Whether the GPL reaches the combined work is disputed. pillow_heif itself says its binary wheel licence is "GPLv2" | LICENSES_bundled.txt, version resource ("GPLv2 or commercial") |
| MinGW-w64 runtime | - | `libgcc_s_seh-1`, `libstdc++-6`, `libwinpthread-1` DLLs | GPL-3.0-or-later WITH GCC-exception-3.1; MIT/BSD | Yes | Notice | LICENSES_bundled.txt |
| OpenBLAS + LAPACK + gfortran runtime | numpy 2.5.4's | `numpy.libs/libscipy_openblas64_-*.dll` | BSD-3-Clause, BSD-3-Clause-Open-MPI, GPL-3.0+ WITH GCC-exception | Yes | Notice | numpy LICENSE.txt |
| lxml's libxml2 2.11.9, libxslt 1.1.45, libiconv, zlib | lxml 6.1.3 | statically linked in `lxml/etree.pyd` | MIT, MIT, **LGPL-2.1**, Zlib | Yes | Notice. LGPL relinking for a statically linked libiconv is **unclear** (see below) | lxml LICENSES.txt; GNU-libiconv-only strings (`UCS-4-INTERNAL`) in the pyd |
| Pillow's bundled codecs | 13.0.0 | `PIL/*.pyd` (libjpeg-turbo, libpng, libtiff, libwebp, libavif/aom/dav1d, FreeType, HarfBuzz, lcms2, OpenJPEG, xz, zlib) | MIT-CMU plus their own (FreeType under FTL) | Yes | Notice, which Pillow's LICENSE carries. FTL asks for a credit in the docs | Pillow LICENSE |
| pywin32 | 312 | `pywin32_system32/*.dll`, `win32/*.pyd`, `pythonwin/win32ui.pyd` | PSF-2.0 | Yes | Notice | dist-info |
| pythonnet / clr_loader | 3.2.1 / 0.3.1 | `pythonnet/runtime/Python.Runtime.dll`, `clr_loader/ffi/dlls/*/ClrLoader.dll` | MIT | Yes | Notice (unused, see below) | dist-info |

## Python distributions (all shipped unless noted; all redistributable)

| Licence | Distributions |
|---|---|
| MIT / MIT-0 / 0BSD / ISC | accessible_output2 0.17, anyio, attrs, beautifulsoup4, brotli, cffi (MIT-0), chardet 7.6.0 (0BSD), charset-normalizer, comtypes, dnspython (ISC), h11, h2, hpack, hyperframe, jaraco.\*, jh2, keyring, libloader, markdown-it-py, mdurl, more-itertools, msal, msal-extensions, platform_utils, platformdirs, pluggy, PyJWT, pytest, pytz, PyYAML, rich, setuptools, six, soupsieve, truststore, tzlocal, urllib3 2.8.0, urllib3-future, wassima, wheel, iniconfig, pythonnet, clr_loader, **tomli 2.5.0 (ships, but its licence text was not collected: build.py gap)** |
| BSD-2/3-Clause | click, colorama, httpcore2, httpx2, icalendar, idna, lxml, lxml_html_clean, MarkupSafe, olefile, pillow_heif (source only, see x265), psutil, pyasn1, pyasn1_modules, pycparser, Pygments, pyreadline3, pywin32-ctypes, qh3 (**(guess)** its Rust `_hazmat.pyd` statically links crypto crates under their own permissive licences, which its LICENSE file does not list), threadpoolctl, websockets, Werkzeug, zstandard, numpy (BSD-3 AND 0BSD AND MIT AND Zlib AND CC0) |
| Apache-2.0 | bcrypt, cryptography (or BSD-3), google-auth, niquests, packaging (or BSD-2), requests, tzdata, vobject, python-dateutil (or BSD-3), sniffio (or MIT) |
| GPL-3.0-or-later OR Apache-2.0 | caldav, calendaring-config, icalendar-searcher. Taken under Apache-2.0 (the notice says so) |
| PSF-2.0 | defusedxml, typing_extensions, pywin32 |
| MIT-CMU | Pillow |
| MPL-2.0 | certifi (unmodified `cacert.pem`; notice plus a source link), prismatoid |
| **LGPL-3.0-or-later** | **recurring-ical-events 3.10.3, x_wr_timezone 3.0.0**: pure Python, compiled into the PYZ archive inside the exe |
| Licence text collected, code **not** shipped | google-api-core, google-cloud-core, google-cloud-firestore, google-cloud-storage, google-resumable-media, googleapis-common-protos, protobuf (`packages_distributions()` maps the `google` namespace to all of them; only `google.auth`/`google.oauth2` are in the PYZ), altgraph and pyinstaller-hooks-contrib (build-time only) |

## Needs Jeff's decision

1. **x265 (GPL-2.0) via pillow_heif.** This is the one real conflict with "MIT app, proprietary reader DLLs alongside". Perspective Meetings only *decodes* HEIC (`icloud_contacts.py` opens the image and re-saves it as JPEG or PNG), so it needs no encoder. **Recommended:** replace `pillow-heif` with `pi-heif`, its decode-only sibling. Its wheels are described as shipping libheif and libde265 without x265 **(guess: verify the wheel contents before switching)**. It has the same `register_heif_opener()` API. Or drop HEIC support. Deleting the DLL after the build does not work, because libheif imports it at load time.
2. **Proprietary reader DLLs in accessible_output2** (dolapi, SAAPI32, PCTKUSR/PCTKUSR64, ZDSRAPI/ZDSRAPI_x64). No licence or redistribution grant was found locally or on the web. **Recommended:** stop bundling them, and keep `nvdaControllerClient*.dll`. Prism is the primary route and lists these readers itself. accessible_output2's outputs fail to load and get skipped when their DLL is missing **(guess: test each reader's fallback)**. Otherwise, get written permission from each vendor. System Access is discontinued.
3. **LGPL source availability is not yet met** for the NVDA Controller Client (LGPL-2.1), libheif and libde265 (LGPL-3.0), and x265 if it stays. Notices and replaceable DLLs are in place; the source obligation is not. **Recommended:** attach the exact upstream source archives to the GitHub release ("same place" distribution), or add a written offer to the notices.
4. **recurring-ical-events and x_wr_timezone (LGPL-3.0) are frozen into the PYZ.** Users cannot easily replace them. **Recommended:** collect them as plain `.py` files (PyInstaller `module_collection_mode="py"` for both, which needs a spec file or hook). Alternatively, rely on the public MIT source and reproducible build as "Corresponding Application Code" **(guess: weaker position)**.
5. **libiconv (LGPL-2.1) statically linked in lxml's Windows wheel.** Every app that ships lxml has this. The `.pyd` is itself a replaceable file built from public sources. **Recommended:** accept it with the notice (low risk), or ask upstream lxml. caldav requires lxml, so it cannot be dropped.
6. **Third-party binaries carry Jeff's Authenticode signature.** That includes the Dolphin, PC-Talker, ZDSR and x265 DLLs and numpy's copy of msvcp140. The signing step signs every payload `.exe`/`.dll`. The signature presents Jeff as the publisher of other vendors' code. **Recommended:** sign only Perspective Meetings' own exe, and leave vendor binaries with their original signatures, or unsigned.

## Bundled but apparently unused

Found through PyInstaller's xref. Exclude them, then smoke-test the build.

- **pytest, _pytest, pluggy, iniconfig, py** and test suites (`recurring_ical_events.test`, `comtypes.test`, vobject's `tests`): `--collect-submodules recurring_ical_events` and `comtypes` sweep in their test packages.
- **numpy + numpy.libs (about 27 MB, including OpenBLAS and a second msvcp140)**: reached only through optional imports (`PIL._typing`, `comtypes._npsupport`, `_pytest`). build.py also forces its licence. psutil and threadpoolctl are reached only through numpy.
- **pythonnet, clr_loader, Python.Runtime.dll, ClrLoader.dll**: reached only through pyreadline3's IronPython modules. pyreadline3 comes in via `readline` from `pdb`/`site`.
- **setuptools, wheel, jaraco.\*, tomli**: PyInstaller's setuptools runtime hook and cffi's distutils shim.
- **rich, Pygments, markdown-it-py, mdurl, click**: httpx2's command-line `_main`.
- **Werkzeug**: websockets' router module.
- **PIL/_imagingtk.pyd**: tkinter is not bundled.
- The Google Cloud, protobuf, altgraph and hooks-contrib licence folders are listed although their code does not ship.
