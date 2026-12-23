"""Bundle only the NVDA controller client from accessible_output2's reader DLLs.

This overrides the contrib hook, which collects every DLL in accessible_output2/lib.
The Dolphin, System Access, PC-Talker and ZDSR client DLLs come with no licence
or redistribution grant, and Prism reaches those readers itself; the 32-bit NVDA
client is never loaded by this 64-bit app. speech.py skips outputs whose DLL is
missing. JAWS needs no DLL (accessible_output2 talks to it through COM).
"""

import os

from PyInstaller.utils.hooks import get_package_paths

_, _package = get_package_paths("accessible_output2")
binaries = [(os.path.join(_package, "lib", "nvdaControllerClient64.dll"),
             os.path.join("accessible_output2", "lib"))]
