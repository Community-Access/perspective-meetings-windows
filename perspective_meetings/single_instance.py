"""Coordinate launches in the current Windows user session."""

import ctypes
import hashlib
import time
from ctypes import wintypes

import wx


_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_user = ctypes.WinDLL("user32", use_last_error=True)
_kernel.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel.CreateEventW.restype = wintypes.HANDLE
_kernel.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel.OpenEventW.restype = wintypes.HANDLE
_kernel.SetEvent.argtypes = [wintypes.HANDLE]
_kernel.SetEvent.restype = wintypes.BOOL
_kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel.WaitForSingleObject.restype = wintypes.DWORD
_kernel.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel.CloseHandle.restype = wintypes.BOOL
_user.SetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.HANDLE]
_user.SetPropW.restype = wintypes.BOOL
_user.GetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
_user.GetPropW.restype = wintypes.HANDLE
_user.RemovePropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
_user.RemovePropW.restype = wintypes.HANDLE
_enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user.EnumWindows.argtypes = [_enum_callback, wintypes.LPARAM]
_user.EnumWindows.restype = wintypes.BOOL
_user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user.GetWindowThreadProcessId.restype = wintypes.DWORD
_user.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
_user.AllowSetForegroundWindow.restype = wintypes.BOOL


class SingleInstance:
    def __init__(self):
        user = hashlib.sha256(wx.GetUserId().encode("utf-8")).hexdigest()[:20]
        self.name = f"PerspectiveMeetings-{user}"
        self.event_name = f"Local\\{self.name}-Activate"
        self.property_name = f"{self.name}-Window"
        self.checker = wx.SingleInstanceChecker()
        if not self.checker.Create(self.name):
            raise RuntimeError("Could not check whether Perspective Meetings is already running.")
        self.event = None
        self.frame = None
        self.hwnd = None
        self.timer = None

    def is_another_running(self):
        return self.checker.IsAnotherRunning()

    def start(self, frame):
        self.event = _kernel.CreateEventW(None, False, False, self.event_name)
        if not self.event:
            raise ctypes.WinError(ctypes.get_last_error())
        self.frame = frame
        self.hwnd = frame.GetHandle()
        if not _user.SetPropW(self.hwnd, self.property_name, 1):
            error = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(error)
        self.timer = wx.Timer(frame)
        # A top-level frame's deferred delete reports a new wrapper, so compare ids too.
        self._frame_id = frame.GetId()
        frame.Bind(wx.EVT_TIMER, self._on_timer, self.timer)
        frame.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)
        if not self.timer.Start(150):
            self.close()
            raise RuntimeError("Could not start the window activation listener.")

    def activate_existing(self, timeout=15):
        deadline = time.monotonic() + timeout
        windows = []

        @_enum_callback
        def find_window(hwnd, _param):
            if _user.GetPropW(hwnd, self.property_name):
                windows.append(hwnd)
                return False
            return True

        while time.monotonic() < deadline:
            windows.clear()
            _user.EnumWindows(find_window, 0)
            if windows:
                event = _kernel.OpenEventW(0x0002, False, self.event_name)
                if event:
                    try:
                        pid = wintypes.DWORD()
                        if not _user.GetWindowThreadProcessId(windows[0], ctypes.byref(pid)):
                            raise ctypes.WinError(ctypes.get_last_error())
                        _user.AllowSetForegroundWindow(pid.value)
                        if not _kernel.SetEvent(event):
                            raise ctypes.WinError(ctypes.get_last_error())
                        return
                    finally:
                        _kernel.CloseHandle(event)
            time.sleep(0.1)
        raise RuntimeError("The running instance did not respond. Close it and try again.")

    def _on_timer(self, _event):
        result = _kernel.WaitForSingleObject(self.event, 0)
        if result == 0x102:
            return
        if result != 0:
            self.timer.Stop()
            wx.MessageBox("Could not receive requests to reopen the running window.",
                          "Perspective Meetings", wx.OK | wx.ICON_ERROR, self.frame)
            return
        modal = next((window for window in reversed(wx.GetTopLevelWindows())
                      if isinstance(window, wx.Dialog) and window.IsShown() and window.IsModal()),
                     None)
        if modal is None and (not self.frame.IsShown() or self.frame.IsIconized()):
            self.frame.restore_from_tray()
        else:
            if not self.frame.IsShown():
                self.frame.Show()
            if self.frame.IsIconized():
                self.frame.Iconize(False)
            (modal or self.frame).Raise()

    def _on_destroy(self, event):
        if self.frame is not None and (event.GetEventObject() is self.frame
                                       or event.GetId() == getattr(self, "_frame_id", None)):
            self.close()
        event.Skip()

    def close(self):
        if self.timer is not None:
            self.timer.Stop()
            self.timer = None
        if self.hwnd is not None:
            _user.RemovePropW(self.hwnd, self.property_name)
            self.hwnd = None
        self.frame = None
        if self.event:
            _kernel.CloseHandle(self.event)
            self.event = None
