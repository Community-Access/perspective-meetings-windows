import pytest


@pytest.fixture(autouse=True)
def _no_real_screen_reader_speech(monkeypatch):
    """Never speak test statuses through a running screen reader or raise real
    UIA notifications; announce() uses only the value-change fallback.

    tests/test_speech.py turns real output back on where it fakes the routes.
    """
    try:
        from perspective_meetings import speech
    except ImportError:  # wx missing: speech isn't importable, nothing to silence
        yield
        return
    monkeypatch.setattr(speech, "real_output_enabled", False)
    yield
