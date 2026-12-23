"""Help > Test Screen Reader Speech uses the shared speech route and explains it."""

import pytest
import wx

from perspective_meetings import app as app_module
from perspective_meetings import speech


class _Frame:
    def __init__(self):
        self.status = ""

    def __bool__(self):
        return True

    def GetStatusBar(self):
        return None

    def SetStatusText(self, text):
        self.status = text

    _run_speech_test = app_module.MainFrame._run_speech_test


@pytest.mark.parametrize(("route", "heard", "status"), [
    ("prism:JAWS", True, "JAWS"),
    ("accessible_output2:nvda", True, "nvda"),
    ("uia_notification", True, "Narrator"),
    ("value_change", False, "no direct speech"),
    ("none", False, "no screen reader"),
])
def test_test_speech_reports_route(monkeypatch, route, heard, status):
    wx.GetApp() or wx.App(False)
    shown, spoken = [], []
    monkeypatch.setattr(speech, "self_test", lambda window=None: spoken.append(1) or route)
    monkeypatch.setattr(wx, "CallLater", lambda _ms, fn: fn())
    monkeypatch.setattr(wx, "MessageBox", lambda message, *_a, **_k: shown.append(message))
    frame = _Frame()
    app_module.MainFrame.test_speech(frame)
    assert spoken == [1]
    assert ("You should have heard" in shown[0]) is heard
    assert status in frame.status
