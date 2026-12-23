import sys
from concurrent.futures import Future
from datetime import datetime
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows wx shell")
wx = pytest.importorskip("wx")
pytest.importorskip("caldav")

from perspective_meetings import context_help, icloud_ui, invitation_ui
from perspective_meetings.app import MainFrame, MeetingDialog, recognized_clipboard_invitation
from pathlib import Path

from perspective_meetings.invitation import Occurrence, Repeat, parse_invitation
from perspective_meetings.library import Library
from perspective_meetings.settings import Preferences


def test_clipboard_recognizes_full_zoom_and_teams_invitations():
    assert recognized_clipboard_invitation(
        "Subject: Planning\n"
        "https://teams.microsoft.com/l/meetup-join/19%3ameeting_123/0"
    )
    assert recognized_clipboard_invitation(
        "Topic: Daily\nhttps://zoom.us/j/123?pwd=private"
    )
    assert not recognized_clipboard_invitation("https://example.org/meeting")
    assert not recognized_clipboard_invitation("ordinary text")


@pytest.fixture
def frame():
    app = wx.GetApp() or wx.App(False)
    window = MainFrame(Library(":memory:"))
    window.Show()
    app.Yield()
    yield window
    window.Destroy()
    app.ProcessPendingEvents()


def test_preview_is_explicit_and_choices_preserve_link(frame, monkeypatch):
    meeting = MeetingDialog(frame)
    preview = invitation_ui.InvitationDialog(meeting)
    try:
        meeting.name.SetValue("Existing")
        meeting.url.SetValue("https://example.test/old")
        preview.text.SetValue(
            "Topic: Planning\nTime: Arizona\nEvery day\n"
            "Jan 01, 2026 10:00 AM\nJan 02, 2026 09:00 AM\n"
            "https://teams.microsoft.com/meet/123?p=private%2Btoken"
        )
        preview.on_preview(None)
        preview.future.result(timeout=10)
        preview.on_finished(None)
        assert meeting.name.GetValue() == "Existing"
        assert meeting.url.GetValue() == "https://example.test/old"
        assert preview.occurrences.GetSelection() == 0
        assert "one occurrence" in preview.summary.GetValue()
        assert preview.selected_link.GetValue().endswith("private%2Btoken")
        preview.occurrences.SetSelection(2)
        ended = []
        monkeypatch.setattr(preview, "EndModal", ended.append)
        preview.on_apply(None)
        assert ended == [wx.ID_OK]
        assert preview.selection[2].start == datetime(2026, 1, 2, 9)
        preview.text.SetValue("Changed")
        assert not preview.apply_button.IsEnabled()
        assert not preview.selected_link.GetValue()
    finally:
        preview.Destroy()
        meeting.Destroy()


def test_wrapped_invitation_preview_passes_exact_values_for_apply(frame, monkeypatch):
    preview = invitation_ui.InvitationDialog(frame)
    link = "https://teams.microsoft.com/meet/123?p=a%2Bb%29"
    try:
        preview.text.SetValue(
            "Meeting Topic: | Sample Workspace\n"
            "          Planning Meeting\n"
            "Meeting Time: | Jan\n"
            "          7, 2027 03:00 PM Arizona\n"
            f"[{link}]({link})"
        )
        preview.on_preview(None)
        preview.future.result(timeout=10)
        preview.on_finished(None)
        assert preview.selected_link.GetValue() == link
        assert "Sample Workspace Planning Meeting" in preview.summary.GetValue()
        assert preview.occurrences.GetSelection() == 1
        monkeypatch.setattr(preview, "EndModal", lambda _result: None)
        preview.on_apply(None)
        assert preview.selection == (
            "Sample Workspace Planning Meeting", link,
            Occurrence(datetime(2027, 1, 7, 15), "America/Phoenix"))
    finally:
        preview.Destroy()


def test_iso_pm_preview_selects_afternoon_not_morning(frame, monkeypatch):
    preview = invitation_ui.InvitationDialog(frame)
    try:
        preview.text.SetValue(
            "Meeting Topic: Sample\nMeeting Time: 2027-01-07 03:00 PM Arizona\n"
            "https://zoom.us/j/123?pwd=private=="
        )
        preview.on_preview(None)
        preview.future.result(timeout=10)
        preview.on_finished(None)
        assert "2027-01-07 15:00" in preview.occurrences.GetStringSelection()
        monkeypatch.setattr(preview, "EndModal", lambda _result: None)
        preview.on_apply(None)
        assert preview.selection[2].start == datetime(2027, 1, 7, 15)
        assert preview.selection[1].endswith("private==")
    finally:
        preview.Destroy()


def test_parser_failure_shows_safe_error_and_unexpected_failure_propagates(frame):
    preview = invitation_ui.InvitationDialog(frame)
    try:
        for error, expected in ((ValueError("private invitation content"), True),
                                (RuntimeError("unexpected failure"), False)):
            preview.future = Future()
            preview.future.set_exception(error)
            preview.text.Enable(False)
            preview.preview_button.Enable(False)
            if expected:
                preview.on_finished(None)
                assert "could not parse" in preview.summary.GetValue().lower()
                assert "private invitation content" not in preview.summary.GetValue()
            else:
                with pytest.raises(RuntimeError, match="unexpected failure"):
                    preview.on_finished(None)
            assert preview.text.IsEnabled()
            assert preview.preview_button.IsEnabled()
            assert preview.future is None
    finally:
        preview.Destroy()


def test_new_meeting_f1_describes_invitation_and_single_occurrence(frame):
    with MeetingDialog(frame) as dialog:
        help_text = context_help.context_help_for(dialog, dialog.invitation_button)
        assert "preview" in help_text.lower()
        assert "single occurrence" in help_text.lower()
        assert "paste invitation" in dialog._context_help_fallback.lower()
        assert "single occurrence" in dialog._context_help_fallback.lower()


@pytest.mark.parametrize(("enabled", "connected", "answer"), [
    (False, True, wx.YES), (True, False, wx.YES),
    (True, True, wx.NO), (True, True, wx.YES),
])
def test_invitation_draft_requires_preference_session_and_consent(
        frame, monkeypatch, enabled, connected, answer):
    occurrence = Occurrence(datetime(2026, 12, 19, 10, 30), "America/Phoenix")
    link = "https://zoom.us/j/123?pwd=private"

    class NewMeeting:
        def __init__(self, parent):
            self.parent = parent
            self.invitation_used = True
            self.invitation_occurrence = occurrence
            self.invitation_link = link

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            self.saved_id = self.parent.library.add_meeting("Planning", link)
            return wx.ID_OK

    calls = []
    monkeypatch.setattr("perspective_meetings.app.MeetingDialog", NewMeeting)
    monkeypatch.setattr(icloud_ui, "open_icloud", lambda *args, **kwargs: calls.append((args, kwargs)))
    monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: answer)
    frame.preferences = Preferences(icloud_draft_after_meeting=enabled)
    if connected:
        frame.icloud_calendar_session = SimpleNamespace(close=lambda: None)
    frame.new_meeting()
    if enabled and connected and answer == wx.YES:
        assert calls == [((frame,), {"meeting": {
            "name": "Planning", "url": link, "occurrence": occurrence}, "require_session": True})]
    else:
        assert not calls
    assert any(item["name"] == "Planning" for item in frame.library.list_meetings())


def test_icloud_draft_contains_only_selected_start_and_never_repeats(frame):
    occurrence = Occurrence(datetime(2026, 12, 19, 10, 30), "America/Phoenix")
    dialog = icloud_ui.ICloudDialog(frame, meeting={
        "name": "Planning", "url": "https://zoom.us/j/123?pwd=private",
        "occurrence": occurrence})
    try:
        assert dialog.date_format.parse(dialog.inputs["start_date"].GetValue()) == occurrence.start.date()
        assert dialog.inputs["start_time"].GetValue() == "10:30"
        assert dialog.inputs["zone"].GetValue() == "America/Phoenix"
        assert not dialog.inputs["end_date"].GetValue()
        assert not dialog.inputs["end_time"].GetValue()
        assert dialog.repeat.GetStringSelection() == "None"
        assert not dialog.participants
        assert not dialog.invite_check.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()


def test_standalone_manual_link_still_works(frame):
    with MeetingDialog(frame) as dialog:
        dialog.url.SetValue("https://zoom.us/j/123?pwd=private")
        assert dialog.url.GetValue() == "https://zoom.us/j/123?pwd=private"
        assert dialog.provider.GetValue() == "Zoom"


def test_invitation_apply_and_cancel_are_explicit(frame, monkeypatch):
    occurrence = Occurrence(datetime(2026, 12, 19, 10, 30), "America/Phoenix")

    class Preview:
        outcome = wx.ID_CANCEL
        selection = ("Planning", "https://zoom.us/j/123?pwd=private", occurrence)

        def __init__(self, _parent):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            return self.outcome

    monkeypatch.setattr(invitation_ui, "InvitationDialog", Preview)
    with MeetingDialog(frame) as dialog:
        dialog.name.SetValue("Old")
        dialog.url.SetValue("https://example.test/old")
        dialog.on_invitation(None)
        assert dialog.name.GetValue() == "Old"
        assert dialog.url.GetValue() == "https://example.test/old"
        Preview.outcome = wx.ID_OK
        dialog.on_invitation(None)
        assert dialog.name.GetValue() == "Planning"
        assert dialog.url.GetValue() == Preview.selection[1]
        assert dialog.invitation_occurrence == occurrence


def test_require_session_never_starts_a_connection(frame, monkeypatch):
    frame.preferences = Preferences(icloud_draft_after_meeting=True)
    calls = []
    monkeypatch.setattr(icloud_ui, "ICloudDialog", lambda *_args, **_kwargs: calls.append(True))
    icloud_ui.open_icloud(frame, meeting={"name": "Planning"}, require_session=True)
    assert not calls


def test_expired_session_during_consent_does_not_open_draft(frame, monkeypatch):
    class NewMeeting:
        def __init__(self, parent):
            self.parent = parent
            self.invitation_used = True
            self.invitation_occurrence = None
            self.invitation_link = "https://zoom.us/j/123"

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            self.saved_id = self.parent.library.add_meeting("Planning", self.invitation_link)
            return wx.ID_OK

    frame.preferences = Preferences(icloud_draft_after_meeting=True)
    frame.icloud_calendar_session = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr("perspective_meetings.app.MeetingDialog", NewMeeting)
    calls = []
    monkeypatch.setattr(icloud_ui, "open_icloud", lambda *_args, **_kwargs: calls.append(True))

    def answer(*_args):
        frame.icloud_calendar_session = None
        return wx.YES

    monkeypatch.setattr(wx, "MessageBox", answer)
    frame.new_meeting()
    assert not calls


FIXTURES = Path(__file__).parent / "fixtures"


def _preview(parent, name):
    preview = invitation_ui.InvitationDialog(parent)
    preview.text.SetValue((FIXTURES / name).read_text(encoding="utf-8"))
    preview.on_preview(None)
    preview.future.result(timeout=10)
    preview.on_finished(None)
    return preview


def test_stated_repeat_is_offered_checked_and_follows_the_occurrence(frame, monkeypatch):
    preview = _preview(frame, "zoom_recurring_outlook_forward.txt")
    try:
        check = preview.repeat_check
        assert check.IsShown()
        assert check.GetLabel() == "Use the invitation's &repeat: every day, 365 occurrences"
        assert check.IsEnabled() and check.GetValue()
        assert preview.occurrences.GetSelection() == 1
        assert preview.occurrences.GetString(0) == "Do not use a date (no repeat)"
        assert ("Repeat found: every day, 365 occurrences. The repeat "
                "check box below is checked; uncheck it to use only the chosen date."
                in preview.summary.GetValue())
        assert "by hand" not in preview.summary.GetValue()
        help_text = context_help.context_help_for(preview, preview.occurrences)
        assert "repeat" in help_text.lower() and "not imported" not in help_text
        assert "Some repeats must be set by hand in the event form." in help_text
        # "Do not use a date" turns the repeat off; choosing the date restores it.
        preview.occurrences.SetFocus()
        preview.occurrences.SetSelection(0)
        preview.on_occurrence(None)
        assert not check.IsEnabled() and not check.GetValue()
        preview.occurrences.SetSelection(1)
        preview.on_occurrence(None)
        assert check.IsEnabled() and check.GetValue()
        monkeypatch.setattr(preview, "EndModal", lambda _result: None)
        preview.on_apply(None)
        assert preview.selected_repeat == Repeat("daily", 1, count=365)
        assert len(preview.selection) == 3
        assert preview.selection[2].start == datetime(2026, 12, 20, 16)
        # Unchecking is remembered across occurrence changes and applies no repeat.
        check.SetValue(False)
        preview.on_repeat(None)
        preview.occurrences.SetSelection(0)
        preview.on_occurrence(None)
        preview.occurrences.SetSelection(1)
        preview.on_occurrence(None)
        assert not check.GetValue()
        preview.on_apply(None)
        assert preview.selected_repeat is None
        # Changing the text hides the stale repeat and restores the plain item.
        preview.text.SetValue("Changed")
        assert not check.IsShown()
        assert preview.occurrences.GetString(0) == "Do not use a date"
        assert preview.occurrences.GetSelection() == 1
    finally:
        preview.Destroy()


def test_repeat_the_form_cannot_hold_is_marked_for_setting_by_hand(frame):
    preview = _preview(frame, "zoom_weekly_two_days_count.txt")
    try:
        assert preview.repeat_check.GetLabel() == (
            "Use the invitation's &repeat: every week on Monday and Wednesday, "
            "10 occurrences (set it by hand in the event form)")
        assert "set it by hand in the event form." in preview.summary.GetValue()
    finally:
        preview.Destroy()


def test_preview_moves_focus_to_summary_before_disabling(frame):
    preview = invitation_ui.InvitationDialog(frame)
    try:
        preview.Show()
        preview.text.SetValue("Topic: Planning\nhttps://zoom.us/j/1")
        focused = []
        original = preview.preview_button.Enable

        def enable(value=True):
            if not value:
                focused.append(wx.Window.FindFocus())
            return original(value)

        preview.preview_button.Enable = enable
        preview.preview_button.SetFocus()
        wx.GetApp().Yield()
        preview.on_preview(None)
        assert focused and focused[0] is not preview.preview_button
        assert wx.Window.FindFocus() == preview.summary
        preview.future.result(timeout=10)
        preview.on_finished(None)
    finally:
        preview.Destroy()


def test_no_repeat_hides_check_box_and_keeps_help(frame, monkeypatch):
    preview = _preview(frame, "zoom_unsupported_monthly_weekday.txt")
    try:
        assert not preview.repeat_check.IsShown()
        assert preview.occurrences.GetString(0) == "Do not use a date"
        assert "Repeating schedules are not imported" in preview.summary.GetValue()
        assert "not imported" in context_help.context_help_for(preview, preview.occurrences)
        monkeypatch.setattr(preview, "EndModal", lambda _result: None)
        preview.on_apply(None)
        assert preview.selected_repeat is None
    finally:
        preview.Destroy()


def test_preview_access_keys_are_unique(frame):
    preview = _preview(frame, "zoom_recurring_outlook_forward.txt")
    try:
        keys = []
        for child in preview.GetChildren():
            label = child.GetLabel() if isinstance(
                child, (wx.StaticText, wx.Button, wx.CheckBox)) else ""
            if "&" in label.replace("&&", ""):
                keys.append(label[label.index("&") + 1].lower())
        assert "r" in keys
        assert len(keys) == len(set(keys))
    finally:
        preview.Destroy()


def test_meeting_dialog_keeps_repeat_only_with_an_occurrence(frame):
    occurrence = Occurrence(datetime(2027, 1, 5, 10), "America/Phoenix")
    repeat = Repeat("daily", 1, count=5)

    class Preview:
        selection = ("Planning", "https://zoom.us/j/123?pwd=private", occurrence)
        selected_repeat = repeat

        def __init__(self, _parent):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            return wx.ID_OK

    original = invitation_ui.InvitationDialog
    invitation_ui.InvitationDialog = Preview
    try:
        with MeetingDialog(frame) as dialog:
            assert dialog.invitation_repeat is None
            dialog.on_invitation(None)
            assert dialog.invitation_repeat == repeat
            Preview.selection = ("Planning", Preview.selection[1], None)
            dialog.on_invitation(None)
            assert dialog.invitation_repeat is None
    finally:
        invitation_ui.InvitationDialog = original


@pytest.mark.parametrize("same_link", [True, False])
def test_new_meeting_passes_repeat_with_the_occurrence(frame, monkeypatch, same_link):
    occurrence = Occurrence(datetime(2027, 1, 5, 10), "America/Phoenix")
    repeat = Repeat("daily", 1, count=5)
    link = "https://zoom.us/j/123?pwd=private"

    class NewMeeting:
        def __init__(self, parent):
            self.parent = parent
            self.invitation_used = True
            self.invitation_occurrence = occurrence
            self.invitation_repeat = repeat
            self.invitation_link = link if same_link else "https://zoom.us/j/999"

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def ShowModal(self):
            self.saved_id = self.parent.library.add_meeting("Planning", link)
            return wx.ID_OK

    calls = []
    monkeypatch.setattr("perspective_meetings.app.MeetingDialog", NewMeeting)
    monkeypatch.setattr(icloud_ui, "open_icloud", lambda *args, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(wx, "MessageBox", lambda *_args, **_kwargs: wx.YES)
    frame.preferences = Preferences(icloud_draft_after_meeting=True)
    frame.icloud_calendar_session = SimpleNamespace(close=lambda: None)
    frame.new_meeting()
    expected = {"name": "Planning", "url": link}
    if same_link:
        expected.update(occurrence=occurrence, repeat=repeat)
    assert calls == [{"meeting": expected, "require_session": True}]


def _draft(frame, fixture):
    invitation = parse_invitation((FIXTURES / fixture).read_text(encoding="utf-8"))
    return icloud_ui.ICloudDialog(frame, meeting={
        "name": "Planning", "url": invitation.links[0].url,
        "occurrence": invitation.occurrences[0], "repeat": invitation.repeat})


@pytest.mark.parametrize(("fixture", "choice", "interval", "count"), [
    ("zoom_recurring_outlook_forward.txt", "Daily", "1", "365"),
    ("zoom_weekly_until.txt", "Weekly", "1", "9"),
    ("zoom_monthly_day.txt", "Monthly", "1", "12"),
])
def test_icloud_draft_prefills_representable_repeat(frame, fixture, choice, interval, count):
    dialog = _draft(frame, fixture)
    try:
        assert dialog.repeat.GetStringSelection() == choice
        assert dialog.inputs["interval"].GetValue() == interval
        assert dialog.inputs["count"].GetValue() == count
        assert dialog.inputs["interval"].IsEnabled() and dialog.inputs["count"].IsEnabled()
        assert "with the invitation's repeat" in dialog.status.GetValue()
        assert not dialog.inputs["end_time"].GetValue()
        assert not dialog.invite_check.GetValue()
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()


def test_icloud_draft_explains_unrepresentable_repeat(frame):
    dialog = _draft(frame, "zoom_weekly_two_days_count.txt")
    try:
        assert dialog.repeat.GetStringSelection() == "None"
        assert ("The invitation's repeat (every week on Monday and Wednesday, "
                "10 occurrences) could not be filled in because this form repeats only on "
                "the start's weekday or day of the month, up to 366 times; set it yourself."
                in dialog.status.GetValue())
    finally:
        dialog.executor.shutdown(wait=False)
        dialog.Destroy()
