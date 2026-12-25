# Third-party notices

Perspective Meetings is licensed under the MIT License; its text is in licenses/Perspective-Meetings-MIT.txt.

It is distributed together with the third-party components listed below. Each component remains under its own licence, which neither changes nor is changed by the MIT License of Perspective Meetings. The full licence texts are in the licenses folder beside the application.

Source code for the LGPL libraries (the NVDA Controller Client, libheif and libde265) is in Perspective-Meetings-2.1.2-lgpl-sources.zip, published with this release at https://github.com/Community-Access/perspective-meetings-windows/releases/tag/v2.1.2 . If it is ever unavailable, write to support@community-access.org and the same source will be sent to you, for at least three years after this release. The LGPL Python modules recurring-ical-events and x_wr_timezone are shipped as their own .py source files in _internal.

This file was generated from a release build by `packaging/third_party_notices.py`.

## Native components

- **Python runtime** 3.14.8: PSF-2.0. Files: `_internal/_asyncio.pyd`, `_internal/_ctypes.pyd`, `_internal/_decimal.pyd`, `_internal/_elementtree.pyd`, `_internal/_hashlib.pyd`, `_internal/_lzma.pyd`, `and 14 more`. Licence text: `licenses/Python-LICENSE.txt`. Includes bzip2, liblzma (xz), zstd, Expat, mpdecimal, zlib and HACL*; the full list of their licences is at https://docs.python.org/3/license.html Source: <https://www.python.org/downloads/source/>
- **Microsoft Visual C++ runtime** 14.51.36247.0: LicenseRef-Microsoft-VC-Redistributable. Files: `_internal/MSVCP140.dll`, `_internal/VCRUNTIME140.dll`, `_internal/VCRUNTIME140_1.dll`. Licence text: `licenses/Python-LICENSE.txt`. Microsoft Distributable Code, redistributed unmodified; see the "Additional Conditions for this Windows binary build" section of the Python licence file.
- **OpenSSL (Python ssl/hashlib)** 3.5.9: Apache-2.0. Files: `_internal/libcrypto-3.dll`, `_internal/libssl-3.dll`. Licence text: `licenses/Python-LICENSE.txt`. Source: <https://github.com/openssl/openssl>
- **OpenSSL (statically linked in cryptography)**: Apache-2.0. Files: `_internal/cryptography/hazmat/bindings/_rust.pyd`. Licence text: `licenses/cryptography-50.0.2/cryptography-50.0.2.dist-info/licenses/LICENSE`, `licenses/cryptography-50.0.2/cryptography-50.0.2.dist-info/licenses/LICENSE.APACHE`, `licenses/cryptography-50.0.2/cryptography-50.0.2.dist-info/licenses/LICENSE.BSD`. Source: <https://github.com/openssl/openssl>
- **libffi**: MIT. Files: `_internal/libffi-8.dll`. Licence text: `licenses/Python-LICENSE.txt`. Source: <https://github.com/libffi/libffi>
- **SQLite** 3.50.4.0: blessing. Files: `_internal/sqlite3.dll`. Licence text: none included. Public domain; no licence text is required. Source: <https://sqlite.org/copyright.html>
- **NVDA Controller Client**: LGPL-2.1-only. Files: `_internal/accessible_output2/lib/nvdaControllerClient64.dll`. Licence text: `licenses/accessible-output2-0.17/nvdaControllerClient-LGPL-2.1.txt`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/nvdaController/lgpl-2.1.txt`. Shipped by accessible_output2 as a separate, replaceable DLL (64-bit only). Its source is in the LGPL sources ZIP (see the start of this file). Source: <https://github.com/nvaccess/nvda>
- **libheif** 1.23.0: LGPL-3.0-or-later. Files: `_internal/libheif-75127e764628a95f6db9f5070bfc87cb.dll`. Licence text: `licenses/pi_heif-1.4.0/pi_heif-1.4.0.dist-info/licenses/LICENSES_bundled.txt`, `licenses/recurring-ical-events-3.10.3/recurring_ical_events-3.10.3.dist-info/licenses/LICENSE`. Bundled by the pi-heif wheel as a separate, replaceable DLL. Its source and build recipe are in the LGPL sources ZIP (see the start of this file). Source: <https://github.com/strukturag/libheif>
- **libde265** 1.1.1: LGPL-3.0-or-later. Files: `_internal/libde265-0-aa0625e0aec56a9d4310a2447674dd8a.dll`. Licence text: `licenses/pi_heif-1.4.0/pi_heif-1.4.0.dist-info/licenses/LICENSES_bundled.txt`, `licenses/recurring-ical-events-3.10.3/recurring_ical_events-3.10.3.dist-info/licenses/LICENSE`. Bundled by the pi-heif wheel as a separate, replaceable DLL. Its source and build recipe are in the LGPL sources ZIP (see the start of this file). Source: <https://github.com/strukturag/libde265>
- **MinGW-w64 runtime (libgcc, libstdc++, libwinpthread)** 1.0.0.0: GPL-3.0-or-later WITH GCC-exception-3.1 AND MIT. Files: `_internal/libgcc_s_seh-1-70f48b1fbf7790872df2fde4b79a7c3b.dll`, `_internal/libstdc++-6-110c9d51f08f0d1d0f38fa2f49cf7128.dll`, `_internal/libwinpthread-1-1be1ab2940d5d04137beed0ce27c7f8a.dll`. Licence text: `licenses/MinGW-w64-gcc-runtime-exception.txt`, `licenses/MinGW-w64-winpthreads.txt`. Bundled by the pi-heif wheel. Source: <https://sourceforge.net/p/mingw-w64/mingw-w64/>
- **libxml2, libxslt, libiconv and zlib (statically linked in lxml)**: MIT AND LGPL-2.1-or-later AND Zlib. Files: `_internal/lxml/etree.cp314-win_amd64.pyd`. Licence text: `licenses/lxml-6.1.3/lxml-6.1.3.dist-info/licenses/LICENSES.txt`. libiconv (LGPL-2.1) is statically linked into lxml's etree extension, itself a separate file built from public sources (https://github.com/lxml/lxml) that can be replaced. Source: <https://lxml.de/>
- **wxWidgets** 3.3.4: LGPL-2.0-or-later WITH WxWindows-exception-3.1. Files: `_internal/wx/wxbase334u_net_vc140_x64.dll`, `_internal/wx/wxbase334u_vc140_x64.dll`, `_internal/wx/wxmsw334u_core_vc140_x64.dll`, `_internal/wx/wxmsw334u_html_vc140_x64.dll`. Licence text: `licenses/wxPython-4.3.2/wxpython-4.3.2.dist-info/licenses/LICENSE.txt`. Source: <https://github.com/wxWidgets/wxWidgets>
- **PyInstaller bootloader** 6.22.3: GPL-2.0-or-later WITH Bootloader-exception. Files: `Perspective Meetings.exe`. Licence text: `licenses/pyinstaller-6.22.3/pyinstaller-6.22.3.dist-info/licenses/COPYING.txt`. The launcher executable; the bootloader exception allows the bundled application to be distributed under its own licence. Source: <https://github.com/pyinstaller/pyinstaller>

## Python distributions

- **accessible-output2** 0.17: MIT License. Licence text: `licenses/accessible-output2-0.17/accessible_output2-0.17.dist-info/LICENSE`, `licenses/accessible-output2-0.17/nvdaControllerClient-LGPL-2.1.txt`.
- **anyio** 4.15.1: MIT. Licence text: `licenses/anyio-4.15.1/anyio-4.15.1.dist-info/licenses/LICENSE`.
- **bcrypt** 5.0.0: Apache-2.0. Licence text: `licenses/bcrypt-5.0.0/bcrypt-5.0.0.dist-info/LICENSE`.
- **beautifulsoup4** 4.15.0: MIT License. Licence text: `licenses/beautifulsoup4-4.15.0/beautifulsoup4-4.15.0.dist-info/licenses/AUTHORS`, `licenses/beautifulsoup4-4.15.0/beautifulsoup4-4.15.0.dist-info/licenses/LICENSE`.
- **brotli** 1.2.0: MIT. Licence text: `licenses/brotli-1.2.0/brotli-1.2.0.dist-info/licenses/LICENSE`.
- **caldav** 3.7.0: GPL-3.0-or-later OR Apache-2.0. Licence text: `licenses/caldav-3.7.0/caldav-3.7.0.dist-info/licenses/COPYING.APACHE`, `licenses/caldav-3.7.0/caldav-3.7.0.dist-info/licenses/COPYING.GPL`. Dual licensed; distributed here under Apache-2.0.
- **calendaring-config** 0.5.0: GPL-3.0-or-later OR Apache-2.0. Licence text: `licenses/calendaring-config-0.5.0/calendaring_config-0.5.0.dist-info/licenses/COPYING.APACHE`, `licenses/calendaring-config-0.5.0/calendaring_config-0.5.0.dist-info/licenses/COPYING.GPL`. Dual licensed; distributed here under Apache-2.0.
- **certifi** 2026.10.23: MPL-2.0. Licence text: `licenses/certifi-2026.10.23/certifi-2026.10.23.dist-info/licenses/LICENSE`. MPL-2.0 source: https://github.com/certifi/python-certifi
- **cffi** 2.1.1: MIT-0. Licence text: `licenses/cffi-2.1.1/cffi-2.1.1.dist-info/licenses/LICENSE`.
- **chardet** 7.6.0: 0BSD. Licence text: `licenses/chardet-7.6.0/chardet-7.6.0.dist-info/licenses/LICENSE`.
- **charset-normalizer** 3.5.2: MIT. Licence text: `licenses/charset-normalizer-3.5.2/charset_normalizer-3.5.2.dist-info/licenses/LICENSE`.
- **comtypes** 1.4.17: MIT. Licence text: `licenses/comtypes-1.4.17/comtypes-1.4.17.dist-info/licenses/LICENSE.txt`.
- **cryptography** 50.0.2: Apache-2.0 OR BSD-3-Clause. Licence text: `licenses/cryptography-50.0.2/cryptography-50.0.2.dist-info/licenses/LICENSE`, `licenses/cryptography-50.0.2/cryptography-50.0.2.dist-info/licenses/LICENSE.APACHE`, `licenses/cryptography-50.0.2/cryptography-50.0.2.dist-info/licenses/LICENSE.BSD`.
- **defusedxml** 0.7.1: PSFL. Licence text: `licenses/defusedxml-0.7.1/defusedxml-0.7.1.dist-info/LICENSE`.
- **dnspython** 2.9.0: ISC. Licence text: `licenses/dnspython-2.9.0/LICENSE-SPDX.txt`.
- **google-auth** 2.61.0: Apache 2.0. Licence text: `licenses/google-auth-2.61.0/google_auth-2.61.0.dist-info/licenses/LICENSE`.
- **h11** 0.16.0: MIT. Licence text: `licenses/h11-0.16.0/h11-0.16.0.dist-info/licenses/LICENSE.txt`.
- **h2** 4.4.1: MIT. Licence text: `licenses/h2-4.4.1/h2-4.4.1.dist-info/licenses/LICENSE`.
- **hpack** 4.2.0: MIT. Licence text: `licenses/hpack-4.2.0/hpack-4.2.0.dist-info/licenses/LICENSE`.
- **httpcore2** 2.13.1: BSD-3-Clause. Licence text: `licenses/httpcore2-2.13.1/httpcore2-2.13.1.dist-info/licenses/LICENSE.md`.
- **httpx2** 2.13.1: BSD-3-Clause. Licence text: `licenses/httpx2-2.13.1/httpx2-2.13.1.dist-info/licenses/LICENSE.md`.
- **hyperframe** 6.1.0: MIT License. Licence text: `licenses/hyperframe-6.1.0/hyperframe-6.1.0.dist-info/LICENSE`.
- **icalendar** 6.3.2: BSD-2-Clause. Licence text: `licenses/icalendar-6.3.2/icalendar-6.3.2.dist-info/licenses/LICENSE.rst`.
- **icalendar-searcher** 1.4.0: GPL-3.0-or-later OR Apache-2.0. Licence text: `licenses/icalendar-searcher-1.4.0/icalendar_searcher-1.4.0.dist-info/licenses/COPYING.APACHE`, `licenses/icalendar-searcher-1.4.0/icalendar_searcher-1.4.0.dist-info/licenses/COPYING.GPL`. Dual licensed; distributed here under Apache-2.0.
- **idna** 3.20: BSD-3-Clause. Licence text: `licenses/idna-3.20/idna-3.20.dist-info/licenses/LICENSE.md`.
- **jaraco.classes** 3.4.0: MIT License. Licence text: `licenses/jaraco.classes-3.4.0/jaraco.classes-3.4.0.dist-info/LICENSE`.
- **jaraco.context** 6.1.2: MIT. Licence text: `licenses/jaraco.context-6.1.2/jaraco_context-6.1.2.dist-info/licenses/LICENSE`.
- **jaraco.functools** 4.6.0: MIT. Licence text: `licenses/jaraco.functools-4.6.0/jaraco_functools-4.6.0.dist-info/licenses/LICENSE`.
- **jh2** 5.0.15: MIT. Licence text: `licenses/jh2-5.0.15/jh2-5.0.15.dist-info/licenses/LICENSE`.
- **keyring** 25.7.0: MIT. Licence text: `licenses/keyring-25.7.0/keyring-25.7.0.dist-info/licenses/LICENSE`.
- **libloader** 1.4.3: MIT License. Licence text: `licenses/libloader-1.4.3/libloader-1.4.3.dist-info/licenses/LICENSE`.
- **lxml** 6.1.3: BSD-3-Clause. Licence text: `licenses/lxml-6.1.3/lxml-6.1.3.dist-info/licenses/LICENSE.txt`, `licenses/lxml-6.1.3/lxml-6.1.3.dist-info/licenses/LICENSES.txt`.
- **lxml_html_clean** 0.4.5: BSD-3-Clause. Licence text: `licenses/lxml_html_clean-0.4.5/lxml_html_clean-0.4.5.dist-info/licenses/LICENSE.txt`.
- **more-itertools** 11.1.0: MIT. Licence text: `licenses/more-itertools-11.1.0/more_itertools-11.1.0.dist-info/licenses/LICENSE`.
- **msal** 1.39.0: MIT. Licence text: `licenses/msal-1.39.0/msal-1.39.0.dist-info/LICENSE`.
- **msal-extensions** 1.3.1: MIT License. Licence text: `licenses/msal-extensions-1.3.1/msal_extensions-1.3.1.dist-info/LICENSE`.
- **niquests** 3.21.5: Apache-2.0. Licence text: `licenses/niquests-3.21.5/niquests-3.21.5.dist-info/licenses/LICENSE`.
- **olefile** 0.47: BSD. Licence text: `licenses/olefile-0.47/olefile-0.47.dist-info/LICENSE.txt`.
- **pi_heif** 1.4.0: BSD-3-Clause. Licence text: `licenses/pi_heif-1.4.0/pi_heif-1.4.0.dist-info/licenses/LICENSE.txt`, `licenses/pi_heif-1.4.0/pi_heif-1.4.0.dist-info/licenses/LICENSES_bundled.txt`. Its own code is BSD-3-Clause; its binary wheel bundles libheif and libde265 (LGPL-3.0), listed under native components. It decodes only: it carries no HEVC encoder.
- **pillow** 13.0.0: MIT-CMU. Licence text: `licenses/pillow-13.0.0/pillow-13.0.0.dist-info/licenses/LICENSE`.
- **platform_utils** 1.6.3: MIT License. Licence text: `licenses/platform_utils-1.6.3/platform_utils-1.6.3.dist-info/licenses/LICENSE`.
- **platformdirs** 4.13.0: MIT. Licence text: `licenses/platformdirs-4.13.0/platformdirs-4.13.0.dist-info/licenses/LICENSE`.
- **prismatoid** 0.18.3: MPL-2.0. Licence text: `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSE`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/concurrentqueue/LICENSE.md`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/djinni/LICENSE`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/dr_wav/LICENSE`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/fmt/LICENSE`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/highway/LICENSE`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/moderncom/AUTHORS.md`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/moderncom/LICENSE`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/nvdaController/lgpl-2.1.txt`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/nvgt/LICENSE.md`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/prism/mpl-2.0.txt`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/LICENSES/simdutf/apache-2.0.txt`, `licenses/prismatoid-0.18.3/prismatoid-0.18.3.dist-info/licenses/NOTICE`. Includes prism.dll; MPL-2.0 source: https://github.com/ethindp/prism
- **pyasn1** 0.6.4: BSD-2-Clause. Licence text: `licenses/pyasn1-0.6.4/pyasn1-0.6.4.dist-info/licenses/LICENSE.rst`.
- **pyasn1_modules** 0.4.2: BSD. Licence text: `licenses/pyasn1_modules-0.4.2/pyasn1_modules-0.4.2.dist-info/licenses/LICENSE.txt`.
- **pycparser** 3.11: BSD-3-Clause. Licence text: `licenses/pycparser-3.11/pycparser-3.11.dist-info/licenses/LICENSE`.
- **pyinstaller** 6.22.3: GNU General Public License v2 (GPLv2). Licence text: `licenses/pyinstaller-6.22.3/pyinstaller-6.22.3.dist-info/licenses/COPYING.txt`. Only the bootloader ships (see native components).
- **PyJWT** 2.15.1: MIT. Licence text: `licenses/PyJWT-2.15.1/pyjwt-2.15.1.dist-info/licenses/AUTHORS.rst`, `licenses/PyJWT-2.15.1/pyjwt-2.15.1.dist-info/licenses/LICENSE`.
- **python-dateutil** 2.9.0.post0: Dual License. Licence text: `licenses/python-dateutil-2.9.0.post0/python_dateutil-2.9.0.post0.dist-info/LICENSE`.
- **pytz** 2026.5: MIT. Licence text: `licenses/pytz-2026.5/pytz-2026.5.dist-info/LICENSE.txt`.
- **pywin32** 312: PSF. Licence text: `licenses/pywin32-312/pywin32-312.dist-info/licenses/adodbapi/license.txt`, `licenses/pywin32-312/pywin32-312.dist-info/licenses/com/License.txt`, `licenses/pywin32-312/pywin32-312.dist-info/licenses/com/win32comext/mapi/src/MAPIStubLibrary/LICENSE`, `licenses/pywin32-312/pywin32-312.dist-info/licenses/isapi/README.txt`, `licenses/pywin32-312/pywin32-312.dist-info/licenses/pythonwin/License.txt`, `licenses/pywin32-312/pywin32-312.dist-info/licenses/pythonwin/pywin/idle/LICENSE.txt`, `licenses/pywin32-312/pywin32-312.dist-info/licenses/pythonwin/Scintilla/License.txt`, `licenses/pywin32-312/pywin32-312.dist-info/licenses/win32/License.txt`.
- **pywin32-ctypes** 0.2.3: BSD-3-Clause. Licence text: `licenses/pywin32-ctypes-0.2.3/pywin32_ctypes-0.2.3.dist-info/LICENSE.txt`.
- **PyYAML** 6.0.3: MIT. Licence text: `licenses/PyYAML-6.0.3/pyyaml-6.0.3.dist-info/licenses/LICENSE`.
- **qh3** 2.1.2: BSD License. Licence text: `licenses/qh3-2.1.2/qh3-2.1.2.dist-info/licenses/LICENSE`.
- **recurring-ical-events** 3.10.3: LGPL-3.0-or-later. Licence text: `licenses/recurring-ical-events-3.10.3/recurring_ical_events-3.10.3.dist-info/licenses/LICENSE`.
- **requests** 2.34.2: Apache-2.0. Licence text: `licenses/requests-2.34.2/requests-2.34.2.dist-info/licenses/LICENSE`, `licenses/requests-2.34.2/requests-2.34.2.dist-info/licenses/NOTICE`.
- **six** 1.17.0: MIT. Licence text: `licenses/six-1.17.0/six-1.17.0.dist-info/LICENSE`.
- **sniffio** 1.3.1: MIT OR Apache-2.0. Licence text: `licenses/sniffio-1.3.1/sniffio-1.3.1.dist-info/LICENSE`, `licenses/sniffio-1.3.1/sniffio-1.3.1.dist-info/LICENSE.APACHE2`, `licenses/sniffio-1.3.1/sniffio-1.3.1.dist-info/LICENSE.MIT`.
- **soupsieve** 3.0.3: MIT. Licence text: `licenses/soupsieve-3.0.3/soupsieve-3.0.3.dist-info/licenses/LICENSE.md`.
- **truststore** 0.10.4: MIT. Licence text: `licenses/truststore-0.10.4/truststore-0.10.4.dist-info/licenses/LICENSE`.
- **typing_extensions** 4.16.0: PSF-2.0. Licence text: `licenses/typing_extensions-4.16.0/typing_extensions-4.16.0.dist-info/licenses/LICENSE`.
- **tzdata** 2026.5: Apache-2.0. Licence text: `licenses/tzdata-2026.5/tzdata-2026.5.dist-info/licenses/LICENSE`, `licenses/tzdata-2026.5/tzdata-2026.5.dist-info/licenses/licenses/LICENSE_APACHE`.
- **tzlocal** 5.4.4: MIT. Licence text: `licenses/tzlocal-5.4.4/tzlocal-5.4.4.dist-info/licenses/LICENSE.txt`.
- **urllib3** 2.8.0: MIT. Licence text: `licenses/urllib3-2.8.0/urllib3-2.8.0.dist-info/licenses/LICENSE.txt`.
- **urllib3-future** 2.25.911: MIT. Licence text: `licenses/urllib3-future-2.25.911/urllib3_future-2.25.911.dist-info/licenses/LICENSE.txt`.
- **vobject** 0.9.12: Apache. Licence text: `licenses/vobject-0.9.12/vobject-0.9.12.dist-info/licenses/LICENSE`.
- **wassima** 2.1.5: MIT. Licence text: `licenses/wassima-2.1.5/wassima-2.1.5.dist-info/licenses/LICENSE`.
- **websockets** 17.2: BSD-3-Clause. Licence text: `licenses/websockets-17.2/websockets-17.2.dist-info/licenses/LICENSE`.
- **wxPython** 4.3.2: LGPL-2.0-or-later WITH WxWindows-exception-3.1. Licence text: `licenses/wxPython-4.3.2/wx/lib/pubsub/LICENSE_BSD_Simple.txt`, `licenses/wxPython-4.3.2/wxpython-4.3.2.dist-info/licenses/LICENSE.txt`.
- **x_wr_timezone** 3.0.0: LGPL-3.0-or-later. Licence text: `licenses/x_wr_timezone-3.0.0/x_wr_timezone-3.0.0.dist-info/licenses/LICENSE`.
- **zstandard** 0.25.0: BSD-3-Clause. Licence text: `licenses/zstandard-0.25.0/zstandard-0.25.0.dist-info/licenses/LICENSE`.
