import sys
import subprocess
from uuid import uuid4

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop")
wx = pytest.importorskip("wx")

from perspective_meetings.single_instance import SingleInstance


def test_second_launch_signals_existing_hidden_window(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    user = f"test-{uuid4()}"
    monkeypatch.setattr(wx, "GetUserId", lambda: user)
    first = SingleInstance()
    frame = wx.Frame(None)
    calls = []
    try:
        assert not first.is_another_running()
        first.start(frame)
        monkeypatch.setattr(wx, "GetTopLevelWindows", lambda: [frame])
        monkeypatch.setattr(frame, "restore_from_tray", lambda: calls.append("restore"),
                            raising=False)
        code = (
            "import sys, wx; from perspective_meetings.single_instance import SingleInstance; "
            "app = wx.App(False); wx.GetUserId = lambda: sys.argv[1]; "
            "instance = SingleInstance(); assert instance.is_another_running(); "
            "instance.activate_existing(timeout=2)"
        )
        subprocess.run([sys.executable, "-c", code, user], check=True, timeout=10)
        first._on_timer(None)
        assert calls == ["restore"]
        first._on_timer(None)
        assert calls == ["restore"]
    finally:
        first.close()
        frame.Destroy()
        del app


def test_activation_targets_open_modal_without_changing_draft(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    user = f"test-{uuid4()}"
    monkeypatch.setattr(wx, "GetUserId", lambda: user)
    instance = SingleInstance()
    frame = wx.Frame(None)
    modal = wx.Dialog(frame)
    calls = []
    try:
        instance.start(frame)
        monkeypatch.setattr(wx, "GetTopLevelWindows", lambda: [frame, modal])
        monkeypatch.setattr(modal, "IsShown", lambda: True)
        monkeypatch.setattr(modal, "IsModal", lambda: True)
        monkeypatch.setattr(modal, "Raise", lambda: calls.append("modal"))
        monkeypatch.setattr(frame, "Show", lambda: calls.append("show"))
        monkeypatch.setattr(frame, "Iconize", lambda _value: calls.append("restore"))
        instance.activate_existing(timeout=1)
        instance._on_timer(None)
        assert calls == ["show", "modal"]
    finally:
        instance.close()
        modal.Destroy()
        frame.Destroy()
        del app


def test_missing_running_window_reports_timeout(monkeypatch):
    app = wx.GetApp() or wx.App(False)
    user = f"test-{uuid4()}"
    monkeypatch.setattr(wx, "GetUserId", lambda: user)
    instance = SingleInstance()
    try:
        with pytest.raises(RuntimeError, match="did not respond"):
            instance.activate_existing(timeout=0)
    finally:
        instance.close()
        del app
