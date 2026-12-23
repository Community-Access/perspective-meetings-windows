"""Speak short status messages through the running screen reader.

Value-change events on a status box are only spoken by NVDA, JAWS and Narrator
while that box has focus. Moving focus there to make a message heard costs the
user their place, so ``announce`` asks the screen reader to speak instead. The
first route that works wins, so a message is never spoken twice:

1. **Prism** (``prismatoid`` wheel, import name ``prism``): a live JAWS, NVDA,
   System Access, ZDSR, ZoomText, ... backend. The wheel carries its own native
   library, including NVDA's controller client, so nothing is bundled by hand.
2. **accessible_output2**: the first *screen reader* output whose
   ``is_active()`` is true (its SAPI voice is never used; we don't self-voice).
   Its wheel ships the NVDA client DLL in ``accessible_output2/lib``; the release
   build bundles only that one (the other readers' client DLLs carry no
   redistribution grant, and Prism reaches those readers itself).
3. **UI Automation notification** (``UiaRaiseNotificationEvent``) while a screen
   reader is running. This is Narrator's channel; NVDA and JAWS also speak it.
   The event is raised on a small server-side provider whose host is the status
   box (or the focused control): a bare ``UiaHostProviderFromHwnd`` provider is
   accepted (S_OK) but never reaches out-of-process UIA clients.
4. Otherwise a value-change event on ``status_window``. Users can still read the
   status with View > Read Status (F6).

Routes 1 and 2 also flash the message on a braille display when the reader
supports it. A braille failure never costs the speech.

``self_test()`` speaks a fixed test phrase and returns the route used, for a
future Help > "Test screen reader speech" item.

Never pass meeting links, passcodes or other private values to ``announce``.
Message text is never logged.
"""

from __future__ import annotations

import collections
import ctypes
import logging
import sys
import threading
import time
from typing import Any

import wx

_log = logging.getLogger(__name__)  # never log message text
_lock = threading.Lock()

#: Tests set this False (see tests/conftest.py) so no real speech or UIA event
#: leaves the test process; only the value-change fallback runs.
real_output_enabled = True
#: Route used by the last announcement: "prism:<reader>", "accessible_output2:<reader>",
#: "uia_notification", "value_change" or "none". Diagnostics only; never the text.
last_route = ""

# --------------------------------------------------------------------- Prism
# Screen-reader backends only, in preference order. SAPI / OneCore / UIA are
# left out: they would self-voice or duplicate route 3.
_PRISM_READERS = ("JAWS", "NVDA", "SYSTEM_ACCESS", "ZDSR", "ZOOM_TEXT", "SENSE_READER",
                  "PC_TALKER", "BOY_PC_READER", "WINDOW_EYES")
_REPROBE_SECONDS = 2.0
# One Context per process, never freed: a Prism Backend borrows from its Context
# and crashes if the Context is freed first.
_prism_context: Any = None
_prism_backend: Any = None
_prism_probed_at = float("-inf")
_prism_missing = False


def _prism_live_backend() -> Any:
    """The cached live Prism screen-reader backend, re-probing when none is live."""
    global _prism_context, _prism_backend, _prism_probed_at, _prism_missing
    backend = _prism_backend
    if backend is not None:
        try:
            if backend.features.is_supported_at_runtime:
                return backend
        except Exception:  # noqa: BLE001 - treat as gone
            _log.debug("Prism backend check failed", exc_info=True)
        _prism_backend = None
    if _prism_missing or time.monotonic() - _prism_probed_at < _REPROBE_SECONDS:
        return None
    _prism_probed_at = time.monotonic()
    try:
        import prism  # type: ignore[import-not-found]

        if _prism_context is None:
            _prism_context = prism.Context()
    except Exception:  # noqa: BLE001 - not installed or native load failed
        _prism_missing = True
        return None
    for name in _PRISM_READERS:
        member = getattr(prism.BackendId, name, None)
        if member is None:
            continue
        try:
            backend = _prism_context.acquire(member)
            if backend.features.is_supported_at_runtime:
                _prism_backend = backend
                return backend
        except Exception:  # noqa: BLE001 - reader absent: try the next
            _log.debug("Prism backend %s unavailable", name, exc_info=True)
    return None


def _speak_prism(text: str, braille: bool) -> str:
    """Speak through Prism; returns "prism:<reader>" or ""."""
    global _prism_backend
    backend = _prism_live_backend()
    if backend is None:
        return ""
    try:
        backend.speak(text, False)
        name = backend.name
    except Exception:  # noqa: BLE001 - reader went away: next route
        _prism_backend = None
        return ""
    if braille:
        try:
            if backend.features.supports_braille:
                backend.braille(text)
        except Exception:  # noqa: BLE001 - braille must never cost speech
            _log.debug("braille output failed", exc_info=True)
    return f"prism:{name}"


# -------------------------------------------------------- accessible_output2
_AO2_SELF_VOICES = {"sapi4", "sapi5", "e_speak", "speech_dispatcher", "voiceover"}
_ao2_auto: Any = None
_ao2_missing = False


class _Outputs:
    """Stands in for accessible_output2's Auto: just its list of outputs."""

    def __init__(self, outputs: list) -> None:
        self.outputs = outputs


def _ao2_outputs() -> _Outputs:
    """Every accessible_output2 output whose client library loads.

    Auto() only skips an output that raises OutputError; a client DLL that is not
    there raises OSError instead and would cost every output. The build leaves
    out the reader DLLs it has no right to redistribute (Dolphin, System Access,
    PC-Talker, ZDSR: Prism covers those readers), so build the list here.
    """
    import accessible_output2  # type: ignore[import-not-found]

    outputs = []
    for output_class in accessible_output2.get_output_classes():
        try:
            outputs.append(output_class())
        except Exception:  # noqa: BLE001 - library absent or refused: skip it
            _log.debug("accessible_output2 output %s unavailable", output_class.__name__)
    return _Outputs(outputs)


def _ao2_live_output() -> Any:
    """The first active accessible_output2 *screen reader* output, or None."""
    global _ao2_auto, _ao2_missing
    if _ao2_missing:
        return None
    if _ao2_auto is None:
        try:
            _ao2_auto = _ao2_outputs()
        except Exception:  # noqa: BLE001 - not installed or failed to load
            _ao2_missing = True
            return None
    for output in list(getattr(_ao2_auto, "outputs", ())):
        if type(output).__module__.rsplit(".", 1)[-1] in _AO2_SELF_VOICES:
            continue
        try:
            if output.is_active():
                return output
        except Exception:  # noqa: BLE001 - probe the next output
            _log.debug("accessible_output2 probe failed", exc_info=True)
    return None


def _speak_ao2(text: str, braille: bool) -> str:
    """Speak through the concrete accessible_output2 output (never Auto, which
    can pick its SAPI voice); returns "accessible_output2:<reader>" or ""."""
    output = _ao2_live_output()
    if output is None:
        return ""
    try:
        output.speak(text, interrupt=False)
    except Exception:  # noqa: BLE001
        return ""
    if braille and callable(getattr(output, "braille", None)):
        try:
            output.braille(text)
        except Exception:  # noqa: BLE001 - braille must never cost speech
            _log.debug("braille output failed", exc_info=True)
    return f"accessible_output2:{getattr(output, 'name', '') or type(output).__name__}"


def _speak_direct(text: str, braille: bool = True) -> bool:
    """Routes 1 and 2. Kept as one function so tests can switch both off."""
    global last_route
    with _lock:
        route = _speak_prism(text, braille) or _speak_ao2(text, braille)
    if route:
        last_route = route
    return bool(route)


# ------------------------------------------------------ UIA notification event
_NOTIFICATION_KIND_ACTION_COMPLETED = 2
# NVDA cancels its current speech for (Important)MostRecent, which would cut off
# the focus announcement callers wait for with ``delay_ms``; CurrentThenMostRecent
# lets it finish. ``important=True`` interrupts.
_PROCESSING_IMPORTANT_MOST_RECENT = 1
_PROCESSING_CURRENT_THEN_MOST_RECENT = 2
_ACTIVITY_ID = "PerspectiveMeetingsStatus"
_SPI_GETSCREENREADER = 0x0046
_TH32CS_SNAPPROCESS = 0x00000002
_provider_class: Any = None
# Keep recent providers alive while UIA clients may still call back into them.
_recent_providers: collections.deque = collections.deque(maxlen=8)


def _narrator_running() -> bool:
    """True when Narrator.exe is running (Toolhelp process snapshot)."""
    if sys.platform != "win32":
        return False
    try:
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                        ("szExeFile", ctypes.c_wchar * 260)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if not snapshot or snapshot == wintypes.HANDLE(-1).value:
            return False
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while ok:
                if entry.szExeFile.lower() == "narrator.exe":
                    return True
                ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
    except (OSError, AttributeError, ValueError):
        return False
    return False


def _screen_reader_running() -> bool:
    """True when Windows reports a screen reader (SPI_GETSCREENREADER) or Narrator runs."""
    if sys.platform != "win32":
        return False
    try:
        flag = ctypes.c_int(0)
        if ctypes.windll.user32.SystemParametersInfoW(_SPI_GETSCREENREADER, 0,
                                                      ctypes.byref(flag), 0) and flag.value:
            return True
    except (OSError, AttributeError):
        pass
    return _narrator_running()


def _make_provider_class() -> Any:
    """A minimal IRawElementProviderSimple hosted on an HWND (needs comtypes).

    It holds only the window handle, never a wx object, so a UIA client calling
    back after the window is destroyed gets "no host" rather than a dead object.
    """
    global _provider_class
    if _provider_class is None:
        import comtypes
        import comtypes.client

        uia = comtypes.client.GetModule("UIAutomationCore.dll")
        core = ctypes.WinDLL("uiautomationcore")

        class _HostedProvider(comtypes.COMObject):
            _com_interfaces_ = [uia.IRawElementProviderSimple]  # noqa: RUF012 - comtypes API

            def __init__(self, hwnd: int):
                super().__init__()
                self.hwnd = hwnd

            @property
            def ProviderOptions(self):
                return uia.ProviderOptions_ServerSideProvider | uia.ProviderOptions_UseComThreading

            def GetPatternProvider(self, _pattern_id):
                return None

            def GetPropertyValue(self, _property_id):
                return None  # the host (MSAA proxy) supplies name, role, value

            @property
            def HostRawElementProvider(self):
                host = ctypes.POINTER(uia.IRawElementProviderSimple)()
                if not ctypes.windll.user32.IsWindow(ctypes.c_void_p(self.hwnd)):
                    return host
                core.UiaHostProviderFromHwnd(ctypes.c_void_p(self.hwnd), ctypes.byref(host))
                return host

        _HostedProvider.interface = uia.IRawElementProviderSimple
        _provider_class = _HostedProvider
    return _provider_class


def _live(window: Any) -> bool:
    """A window a UIA client can still resolve: not being deleted, real HWND, and
    a shown top-level that isn't queued for destruction (wx defers a top-level
    Destroy to idle time and leaves it shown until then)."""
    try:
        if not window or window.IsBeingDeleted() or not window.GetHandle():
            return False
        top = window.GetTopLevelParent()
        if not top or top.IsBeingDeleted() or not top.IsShown():
            return False
        app = wx.GetApp()
        if app is not None and app.IsScheduledForDestruction(top):
            return False
        return bool(ctypes.windll.user32.IsWindow(ctypes.c_void_p(window.GetHandle())))
    except (RuntimeError, AttributeError, OSError):
        return False


def _uia_target(status_window: wx.Window | None) -> wx.Window | None:
    """The status box if it is on screen, else the focused control or active window."""
    try:
        if _live(status_window) and status_window.IsShownOnScreen():
            return status_window
        if wx.GetApp() is None:
            return None
        for window in (wx.Window.FindFocus(), wx.GetActiveWindow()):
            if _live(window):
                return window
    except RuntimeError:
        pass
    return None


def _uia_notify(window: wx.Window | None, text: str, important: bool = False) -> bool:
    """Raise a UIA notification hosted on ``window``. True when raised (S_OK)."""
    if sys.platform != "win32" or not _live(window):
        return False
    display = activity = None
    oleaut32 = None
    try:
        core = ctypes.WinDLL("uiautomationcore")
        if not core.UiaClientsAreListening():
            return False
        provider_class = _make_provider_class()
        provider = provider_class(int(window.GetHandle()))
        pointer = provider.QueryInterface(provider_class.interface)
        oleaut32 = ctypes.WinDLL("oleaut32")
        oleaut32.SysAllocString.restype = ctypes.c_void_p
        oleaut32.SysAllocString.argtypes = [ctypes.c_wchar_p]
        oleaut32.SysFreeString.argtypes = [ctypes.c_void_p]
        display = oleaut32.SysAllocString(text)  # the API takes BSTRs
        activity = oleaut32.SysAllocString(_ACTIVITY_ID)
        core.UiaRaiseNotificationEvent.restype = ctypes.c_long
        core.UiaRaiseNotificationEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                                   ctypes.c_void_p, ctypes.c_void_p]
        result = core.UiaRaiseNotificationEvent(
            ctypes.cast(pointer, ctypes.c_void_p), _NOTIFICATION_KIND_ACTION_COMPLETED,
            _PROCESSING_IMPORTANT_MOST_RECENT if important
            else _PROCESSING_CURRENT_THEN_MOST_RECENT,
            display, activity)
    except Exception:  # noqa: BLE001 - comtypes missing, pre-1709 Windows, COM error
        return False
    finally:
        if oleaut32 is not None:
            for bstr in (display, activity):
                if bstr:
                    oleaut32.SysFreeString(bstr)
    _recent_providers.append((provider, pointer))
    return result == 0


def _speak_narrator(window: wx.Window | None, text: str, important: bool = False) -> bool:
    """Route 3 (historical name: Narrator was its first user). Any running reader."""
    if not _screen_reader_running():
        return False
    return _uia_notify(_uia_target(window), text, important)


# ------------------------------------------------------------------ public API
def _deliver(text: str, status_window: wx.Window | None, fallback, important: bool,
             braille: bool, real_output: bool) -> str:
    global last_route
    last_route = ""
    if real_output:
        if _speak_direct(text) if braille else _speak_direct(text, False):
            return last_route or "direct"
        if (_speak_narrator(status_window, text, True) if important
                else _speak_narrator(status_window, text)):
            last_route = "uia_notification"
            return last_route
    if status_window is not None:
        try:
            if status_window.IsBeingDeleted():
                last_route = "none"
                return last_route
            if fallback is not None:
                fallback(status_window)
            else:
                wx.Accessible.NotifyEvent(wx.ACC_EVENT_OBJECT_VALUECHANGE, status_window,
                                          wx.OBJID_CLIENT, wx.ACC_SELF)
            last_route = "value_change"
            return last_route
        except RuntimeError:
            pass
    last_route = "none"
    return last_route


def announce(text: str, status_window: wx.Window | None = None, *, delay_ms: int = 0,
             fallback=None, important: bool = False, braille: bool = True) -> None:
    """Speak ``text`` without moving focus. Set the status box text first.

    Use ``delay_ms`` (about 150) when the message accompanies a focus change, so
    the screen reader's own focus announcement doesn't cut it off. ``important``
    lets the message interrupt the reader (UIA route only; bridges never do).
    """
    text = " ".join(str(text).split())
    if not text:
        return

    # Decided now, not when a delayed call fires (possibly after a test ended).
    real_output = real_output_enabled

    def speak():
        _deliver(text, status_window, fallback, important, braille, real_output)

    if delay_ms > 0 and wx.GetApp() is not None:
        wx.CallLater(delay_ms, speak)
    else:
        speak()


SELF_TEST_PHRASE = "Perspective Meetings screen reader speech test."


def self_test(status_window: wx.Window | None = None) -> str:
    """Speak a fixed test phrase now and return the route used.

    One of "prism:<reader>", "accessible_output2:<reader>", "uia_notification",
    "value_change" or "none". Meant for a Help > "Test screen reader speech" item,
    which should also show the result in the status box.
    """
    return _deliver(SELF_TEST_PHRASE, status_window, None, False, True,
                    real_output_enabled)
