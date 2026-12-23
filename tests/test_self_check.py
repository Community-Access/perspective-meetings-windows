import json
import sys

import pytest

pytest.importorskip("wx")
pytest.importorskip("pi_heif")
pytest.importorskip("recurring_ical_events")

from perspective_meetings import self_check


def test_self_check_passes_from_source_without_speaking(tmp_path, monkeypatch):
    spoken = []
    monkeypatch.setattr("perspective_meetings.speech.self_test",
                        lambda *_args: spoken.append(True) or "none")
    target = tmp_path / "report.json"
    code = self_check.write_self_check_report(target)
    report = json.loads(target.read_text(encoding="utf-8"))
    for name in ("modules", "libraries", "calendar", "vcard", "heic"):
        assert report[name]["ok"], (name, report[name])
    assert report["modules"]["count"] > 50
    assert report["calendar"]["occurrences"] == 3
    assert report["heic"]["result"] == ["JPEG", 48, 32]
    assert set(report["libraries"]["lgpl_modules"]) == {"recurring_ical_events",
                                                        "x_wr_timezone"}
    assert spoken == []
    if sys.platform == "win32":
        assert "NVDA" in report["speech"]["accessible_output2"]
        assert code == (0 if report["ok"] else 1)


def test_self_check_reports_a_failure_without_hiding_the_rest(monkeypatch):
    monkeypatch.setattr(self_check, "_vcard", lambda: 1 / 0)
    report = self_check.run()
    assert report["vcard"]["ok"] is False
    assert "ZeroDivisionError" in report["vcard"]["error"]
    assert report["calendar"]["ok"] and not report["ok"]


def test_main_runs_the_self_check_without_a_window(tmp_path, monkeypatch):
    from perspective_meetings import app

    target = tmp_path / "report.json"
    calls = []
    monkeypatch.setattr(self_check, "write_self_check_report",
                        lambda path, speak=False: calls.append((path, speak)) or 0)
    monkeypatch.setattr(sys, "argv", ["pm", "--self-check-report", str(target), "--speak"])
    monkeypatch.setattr(app.wx, "App", lambda *_a: pytest.fail("a window was opened"))
    with pytest.raises(SystemExit) as stop:
        app.main()
    assert stop.value.code == 0 and calls == [(target, True)]
