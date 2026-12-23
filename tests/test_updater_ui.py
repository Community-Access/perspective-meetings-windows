import sys
import threading

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx dialog")
wx = pytest.importorskip("wx")

from perspective_meetings.context_help import context_help_for
from perspective_meetings.updater import Release, UpdateChecker, UpdateError
from perspective_meetings.updater_ui import UpdateCheckDialog


def make_release(version="2.2.0", current="2.1.0", notes="", size=1):
    return Release(edition="installer", channel="stable", version=version,
                   tag=f"v{version}", notes=notes, published_at="2026-12-30T00:00:00Z",
                   current_version=current,
                   artifact_name=f"Perspective-Meetings-{version}-setup.exe",
                   artifact_url="https://github.com/Community-Access/"
                                "perspective-meetings-windows/releases/download/"
                                f"v{version}/Perspective-Meetings-{version}-setup.exe",
                   artifact_size=size, artifact_sha256="a" * 64)


@pytest.fixture
def app():
    return wx.GetApp() or wx.App(False)


def test_unconfigured_dialog_is_offline_and_has_help(app, monkeypatch):
    checker = UpdateChecker(feed_url=None, pinned_key=None, edition=None, channel=None)
    monkeypatch.setattr(checker, "check", lambda: pytest.fail("unexpected check"))
    dialog = UpdateCheckDialog(None, checker)
    try:
        assert "not configured" in dialog.details.GetValue()
        assert not dialog.check_button.IsEnabled()
        assert "review" in context_help_for(dialog, dialog.details)
        assert "contact" in context_help_for(dialog, dialog.check_button)
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_explicit_check_runs_off_ui_thread_and_displays_result(app):
    calls = []
    ui_thread = threading.get_ident()

    class Checker:
        def check_configuration(self):
            pass

        def check(self):
            assert threading.get_ident() != ui_thread
            calls.append(True)
            return make_release(notes="Synthetic notes", size=123)

    dialog = UpdateCheckDialog(None, Checker())
    try:
        assert not calls
        dialog.on_check(None)
        dialog._future.result(timeout=5)
        assert not dialog.check_button.IsEnabled()
        dialog._on_timer(None)
        text = dialog.details.GetValue()
        for expected in ("2.2.0 is available", "You have 2.1.0", "123 bytes",
                         "Synthetic notes", "Perspective-Meetings-2.2.0-setup.exe"):
            assert expected in text
        assert dialog.check_button.IsEnabled()
        assert dialog.page_button.IsEnabled() and dialog.download_button.IsEnabled()
        assert not dialog.folder_button.IsEnabled()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_closed_dialog_discards_background_result(app):
    started = threading.Event()
    release_worker = threading.Event()

    class Checker:
        def check_configuration(self):
            pass

        def check(self):
            started.set()
            assert release_worker.wait(5)
            return make_release()

    dialog = UpdateCheckDialog(None, Checker())
    try:
        dialog.on_check(None)
        assert started.wait(5)
        future = dialog._future
        dialog.on_close(None)
        release_worker.set()
        future.result(timeout=5)
        assert dialog._future is None
        assert not dialog._timer.IsRunning()
        dialog._on_timer(None)
        app.ProcessPendingEvents()
    finally:
        release_worker.set()


@pytest.mark.parametrize(("failure", "message"), [
    (UpdateError("Update metadata has expired."), "Update metadata has expired."),
    (ValueError("private secret"), "failed unexpectedly"),
])
def test_check_failures_are_reported_without_private_details(app, failure, message):
    class Checker:
        def check_configuration(self):
            pass

        def check(self):
            raise failure

    dialog = UpdateCheckDialog(None, Checker())
    try:
        dialog.on_check(None)
        with pytest.raises(type(failure)):
            dialog._future.result(timeout=5)
        dialog._on_timer(None)
        assert message in dialog.details.GetValue()
        assert "private" not in dialog.details.GetValue()
        assert dialog.check_button.IsEnabled()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_worker_start_failure_is_reported(app, monkeypatch):
    class Checker:
        def check_configuration(self):
            pass

        def check(self):
            pytest.fail("worker should not start")

    class Executor:
        def __init__(self, **kwargs):
            pass

        def submit(self, check):
            raise RuntimeError("private thread error")

        def shutdown(self, **kwargs):
            pass

    monkeypatch.setattr("perspective_meetings.updater_ui.ThreadPoolExecutor", Executor)
    dialog = UpdateCheckDialog(None, Checker())
    try:
        dialog.on_check(None)
        assert "Could not start" in dialog.details.GetValue()
        assert dialog.check_button.IsEnabled()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_monitor_start_failure_is_reported(app):
    class Checker:
        def check_configuration(self):
            pass

        def check(self):
            return None

    class Timer:
        def Start(self, interval):
            return False

        def Stop(self):
            pass

    dialog = UpdateCheckDialog(None, Checker())
    dialog._timer = Timer()
    try:
        dialog.on_check(None)
        assert "Could not monitor" in dialog.details.GetValue()
        assert dialog.check_button.IsEnabled()
        assert dialog._future is None
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_deferred_destroy_stops_the_timer_and_check(app):
    """Destroy() of a top-level window is deferred; the timer must stop at once anyway."""
    entered, release = threading.Event(), threading.Event()

    class Checker:
        def check_configuration(self):
            pass

        def check(self):
            entered.set()
            release.wait(5)
            raise UpdateError("late")

    dialog = UpdateCheckDialog(None, Checker())
    try:
        dialog.on_check(None)
        assert entered.wait(5)
        assert dialog._timer.IsRunning()
        timer = dialog._timer
        dialog.Destroy()
        assert dialog._closed and not timer.IsRunning() and dialog._future is None
    finally:
        release.set()
        app.ProcessPendingEvents()
        app.Yield()


def test_destroy_event_matches_stored_window_id(app):
    """A destroy event whose object is a new wrapper still shuts the dialog down."""
    checker = UpdateChecker(feed_url=None, pinned_key=None, edition=None, channel=None)
    dialog = UpdateCheckDialog(None, checker)
    try:
        dialog._timer.Start(1000)
        event = wx.WindowDestroyEvent()
        event.SetId(dialog.GetId())
        event.SetEventObject(None)  # Not "self", as for a deferred top-level delete.
        dialog.on_destroy(event)
        assert dialog._closed and not dialog._timer.IsRunning()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


class ReadyChecker:
    def __init__(self, release):
        self.release = release
        self.staged = []

    def check_configuration(self):
        pass

    def check(self):
        return self.release

    def stage_artifact(self, release, destination):
        assert release is self.release
        self.staged.append(destination)
        with open(destination, "xb") as stream:
            stream.write(b"x")

    def verify_artifact(self, release, path):
        assert open(path, "rb").read() == b"x"


def run_task(dialog, start):
    start(None)
    dialog._future.exception(timeout=10)
    dialog._on_timer(None)


def test_up_to_date_offers_the_page_but_not_a_download(app):
    dialog = UpdateCheckDialog(None, ReadyChecker(make_release("2.1.0", "2.1.0")))
    try:
        run_task(dialog, dialog.on_check)
        assert "You have the newest version, 2.1.0" in dialog.details.GetValue()
        assert dialog.page_button.IsEnabled() and not dialog.download_button.IsEnabled()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_release_page_opens_the_tag_page(app):
    opened = []
    dialog = UpdateCheckDialog(None, ReadyChecker(make_release()),
                               open_page=lambda url: opened.append(url) or True)
    try:
        dialog.on_page(None)
        run_task(dialog, dialog.on_check)
        dialog.on_page(None)
        assert opened == [
            "https://github.com/Community-Access/perspective-meetings-windows/releases",
            "https://github.com/Community-Access/perspective-meetings-windows/releases/tag/v2.2.0",
        ]
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_download_stages_privately_then_saves_a_verified_copy(app, tmp_path, monkeypatch):
    monkeypatch.setattr("perspective_meetings.updater_ui.downloads_folder", lambda: tmp_path)
    (tmp_path / "Perspective-Meetings-2.2.0-setup.exe").write_bytes(b"older copy")
    checker = ReadyChecker(make_release())
    dialog = UpdateCheckDialog(None, checker)
    try:
        run_task(dialog, dialog.on_check)
        run_task(dialog, dialog.on_download)
        saved = tmp_path / "Perspective-Meetings-2.2.0-setup (2).exe"
        assert dialog.saved_path == saved and saved.read_bytes() == b"x"
        assert (tmp_path / "Perspective-Meetings-2.2.0-setup.exe").read_bytes() == b"older copy"
        assert tmp_path not in checker.staged[0].parents
        assert not checker.staged[0].parent.exists()  # the private staging folder is gone
        assert "Downloaded and verified" in dialog.details.GetValue()
        assert dialog.folder_button.IsEnabled() and not dialog.download_button.IsEnabled()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_failed_verification_leaves_no_file(app, tmp_path, monkeypatch):
    monkeypatch.setattr("perspective_meetings.updater_ui.downloads_folder", lambda: tmp_path)

    class Tampered(ReadyChecker):
        def verify_artifact(self, release, path):
            raise UpdateError("Update artifact integrity verification failed.")

    dialog = UpdateCheckDialog(None, Tampered(make_release()))
    try:
        run_task(dialog, dialog.on_check)
        run_task(dialog, dialog.on_download)
        assert list(tmp_path.iterdir()) == []
        assert "integrity" in dialog.details.GetValue()
        assert dialog.saved_path is None and dialog.download_button.IsEnabled()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()


def test_shipped_build_is_configured(app, monkeypatch):
    monkeypatch.delenv("PERSPECTIVE_MEETINGS_UPDATE_FEED_URL", raising=False)
    from perspective_meetings.updater import build_checker

    dialog = UpdateCheckDialog(None, build_checker())
    try:
        assert dialog.check_button.IsEnabled()
        assert "not configured" not in dialog.details.GetValue()
    finally:
        dialog.Destroy()
        app.ProcessPendingEvents()
