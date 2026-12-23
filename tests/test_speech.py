import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows speech routes")
wx = pytest.importorskip("wx")

from perspective_meetings import speech

WINDOWS = Path(__file__).resolve().parents[1]


@pytest.fixture
def routes(monkeypatch):
    """Real output on, with every route faked and recorded (nothing is spoken)."""
    monkeypatch.setattr(speech, "real_output_enabled", True)
    calls = []
    state = SimpleNamespace(direct=False, uia=False, calls=calls)

    def direct(text, braille=True):
        calls.append(("direct", text))
        if state.direct:
            speech.last_route = "prism:JAWS"
        return state.direct

    def uia(window, text, important=False):
        calls.append(("uia", text, important))
        return state.uia

    monkeypatch.setattr(speech, "_speak_direct", direct)
    monkeypatch.setattr(speech, "_speak_narrator", uia)
    return state


@pytest.fixture
def app():
    return wx.GetApp() or wx.App(False)


def test_no_hand_bundled_nvda_dll_and_bridges_are_dependencies():
    pyproject = (WINDOWS / "pyproject.toml").read_text(encoding="utf-8")
    assert "nvdaControllerClient" not in pyproject
    dependencies = pyproject.split("dependencies = [", 1)[1].split("]", 1)[0]
    for requirement in ("prismatoid>=0.18.2; sys_platform == 'win32'",
                        "accessible_output2>=0.17; sys_platform == 'win32'",
                        "comtypes>=1.4; sys_platform == 'win32'",
                        "pywin32>=306; sys_platform == 'win32'"):
        assert requirement in dependencies
    source = Path(speech.__file__).read_text(encoding="utf-8")
    assert "PERSPECTIVE_NVDA_CONTROLLER" not in source and "nvdaController_" not in source


def test_build_collects_bridge_libraries_and_licenses():
    build = (WINDOWS / "packaging" / "build.py").read_text(encoding="utf-8")
    assert 'glob("nvdaControllerClient*.dll")' not in build
    # accessible_output2 is collected without its reader DLLs (packaging/hooks keeps
    # only the NVDA client): see test_packaging.py.
    for flag in ('"--collect-all", "prism"',
                 '"--collect-submodules", "accessible_output2"',
                 '"--hidden-import", "_cffi_backend"', "_prism_cffi.pyd",
                 '"--collect-submodules", "comtypes"'):
        assert flag in build
    assert "add_speech_license_notes(" in build and "SPEECH_DISTRIBUTIONS" in build


def test_tests_never_reach_real_speech():
    # tests/conftest.py turns real output off for every test.
    assert speech.real_output_enabled is False


def test_bridge_success_skips_uia_and_value_change(routes):
    routes.direct = True
    fallbacks = []
    speech.announce("  Saved   contact.  ", object(), fallback=fallbacks.append)
    assert routes.calls == [("direct", "Saved contact.")]
    assert fallbacks == [] and speech.last_route == "prism:JAWS"


def test_uia_used_only_when_bridges_fail(routes):
    routes.uia = True
    fallbacks = []
    speech.announce("Saved.", object(), fallback=fallbacks.append)
    assert routes.calls == [("direct", "Saved."), ("uia", "Saved.", False)]
    assert fallbacks == [] and speech.last_route == "uia_notification"


def test_important_messages_ask_uia_to_interrupt(routes):
    routes.uia = True
    speech.announce("Sync failed.", object(), important=True)
    assert routes.calls[-1] == ("uia", "Sync failed.", True)


def test_value_change_is_the_last_resort(routes, app):
    frame = wx.Frame(None)
    status = wx.TextCtrl(frame)
    fallbacks = []
    try:
        speech.announce("Saved.", status, fallback=fallbacks.append)
        assert fallbacks == [status] and speech.last_route == "value_change"
    finally:
        frame.Destroy()


def test_no_speech_routes_when_real_output_is_off(monkeypatch):
    calls = []
    monkeypatch.setattr(speech, "_speak_direct", lambda text, braille=True: calls.append(text))
    monkeypatch.setattr(speech, "_speak_narrator",
                        lambda window, text, important=False: calls.append(text))
    assert speech.self_test() == "none" and calls == []


def test_delayed_announcement_keeps_the_output_decision(routes, app, monkeypatch):
    later = []
    monkeypatch.setattr(wx, "CallLater", lambda _ms, fn: later.append(fn))
    speech.announce("Editing contact.", delay_ms=150)
    monkeypatch.setattr(speech, "real_output_enabled", False)  # e.g. the test ended
    later[0]()
    assert ("direct", "Editing contact.") in routes.calls


def test_self_test_reports_route(routes):
    routes.direct = True
    assert speech.self_test() == "prism:JAWS"
    assert routes.calls == [("direct", speech.SELF_TEST_PHRASE)]


def test_prism_route_prefers_a_live_reader_and_brailles(monkeypatch):
    spoken, brailled = [], []

    class Backend:
        def __init__(self, name, live):
            self.name = name
            self.features = SimpleNamespace(is_supported_at_runtime=live, supports_braille=True)

        def speak(self, text, interrupt):
            spoken.append((self.name, text, interrupt))

        def braille(self, text):
            brailled.append(text)

    backends = {"JAWS": Backend("JAWS", False), "NVDA": Backend("NVDA", True)}

    class Context:
        def acquire(self, member):
            if member not in backends:
                raise RuntimeError("not available")
            return backends[member]

    fake = SimpleNamespace(Context=Context,
                           BackendId=SimpleNamespace(**{n: n for n in speech._PRISM_READERS}))
    monkeypatch.setitem(sys.modules, "prism", fake)
    monkeypatch.setattr(speech, "_prism_context", None)
    monkeypatch.setattr(speech, "_prism_backend", None)
    monkeypatch.setattr(speech, "_prism_missing", False)
    monkeypatch.setattr(speech, "_prism_probed_at", float("-inf"))
    assert speech._speak_prism("Saved.", True) == "prism:NVDA"
    assert spoken == [("NVDA", "Saved.", False)] and brailled == ["Saved."]
    assert speech._speak_prism("Again.", False) == "prism:NVDA" and brailled == ["Saved."]


def test_braille_failure_never_costs_speech(monkeypatch):
    class Output:
        name = "NVDA"

        def is_active(self):
            return True

        def speak(self, text, interrupt=False):
            self.spoken = text

        def braille(self, text):
            raise OSError("display unplugged")

    sapi = type("SAPI5", (), {"is_active": lambda self: True})()
    type(sapi).__module__ = "accessible_output2.outputs.sapi5"
    output = Output()
    monkeypatch.setattr(speech, "_ao2_auto", SimpleNamespace(outputs=[sapi, output]))
    monkeypatch.setattr(speech, "_ao2_missing", False)
    assert speech._speak_ao2("Saved.", True) == "accessible_output2:NVDA"
    assert output.spoken == "Saved."


def test_ao2_never_self_voices_with_sapi(monkeypatch):
    sapi = type("SAPI5", (), {"is_active": lambda self: True,
                              "speak": lambda self, *a, **k: pytest.fail("SAPI spoke")})()
    type(sapi).__module__ = "accessible_output2.outputs.sapi5"
    monkeypatch.setattr(speech, "_ao2_auto", SimpleNamespace(outputs=[sapi]))
    monkeypatch.setattr(speech, "_ao2_missing", False)
    assert speech._speak_ao2("Saved.", True) == ""


def test_ao2_keeps_the_outputs_whose_client_dll_is_present(monkeypatch):
    """The release leaves out Dolphin, System Access, PC-Talker and ZDSR client DLLs.

    A missing DLL raises OSError, which accessible_output2's Auto does not catch;
    the other outputs (NVDA, JAWS) must survive it.
    """
    accessible_output2 = pytest.importorskip("accessible_output2")

    class Missing:
        def __init__(self):
            raise FileNotFoundError("ZDSRAPI_x64.dll")

    class Present:
        name = "NVDA"

    monkeypatch.setattr(accessible_output2, "get_output_classes", lambda: [Missing, Present])
    outputs = speech._ao2_outputs().outputs
    assert [type(output) for output in outputs] == [Present]


def test_release_reader_dlls_are_only_the_redistributable_ones():
    """The real package still loads when only the NVDA client DLL is shipped."""
    accessible_output2 = pytest.importorskip("accessible_output2")
    from accessible_output2.outputs import jaws, nvda

    # NVDA's output needs only the shipped DLL, so it is built on any machine; JAWS's
    # needs JAWS's COM server, so it is built only where JAWS is installed.
    names = {type(output).__name__ for output in speech._ao2_outputs().outputs}
    assert "NVDA" in names
    assert jaws.Jaws in accessible_output2.get_output_classes()
    assert nvda.NVDA.lib64 == "nvdaControllerClient64.dll"
    assert jaws.Jaws.lib64 is None  # JAWS is reached through COM, not a DLL


def test_uia_route_needs_a_running_reader_and_a_live_window(monkeypatch):
    raised = []
    monkeypatch.setattr(speech, "_uia_notify",
                        lambda window, text, important=False: raised.append(text) or True)
    monkeypatch.setattr(speech, "_screen_reader_running", lambda: False)
    assert speech._speak_narrator(None, "Saved.") is False and raised == []
    monkeypatch.setattr(speech, "_screen_reader_running", lambda: True)
    assert speech._speak_narrator(None, "Saved.") is True and raised == ["Saved."]


def test_uia_notify_refuses_missing_hidden_or_destroyed_windows(app, monkeypatch):
    monkeypatch.setattr(speech, "_make_provider_class",
                        lambda: pytest.fail("a UIA event was about to be raised"))
    assert speech._uia_notify(None, "Test") is False
    frame = wx.Frame(None)
    status = wx.TextCtrl(frame)
    try:
        assert speech._uia_notify(status, "Test") is False  # never shown
        frame.Show()
        frame.Destroy()  # queued until idle; the frame stays shown meanwhile
        assert speech._uia_notify(status, "Test") is False
    finally:
        app.ProcessPendingEvents()
        wx.SafeYield()
    assert speech._uia_notify(frame, "Test") is False
