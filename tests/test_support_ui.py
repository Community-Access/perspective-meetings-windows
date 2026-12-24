from urllib.parse import parse_qs, urlsplit

import pytest

wx = pytest.importorskip("wx")
from perspective_meetings import support_ui


@pytest.fixture
def dialog():
    app = wx.GetApp() or wx.App(False)
    window = support_ui.SupportDialog(None)
    yield window
    window.Destroy()
    del app


def test_support_draft_encodes_user_text_and_requires_send_in_mail_app(dialog, monkeypatch):
    launched, notices, finished = [], [], []
    monkeypatch.setattr(support_ui.os, "startfile", launched.append)
    monkeypatch.setattr(wx, "MessageBox", lambda text, *_args: notices.append(text))
    monkeypatch.setattr(dialog, "EndModal", finished.append)
    dialog.summary.SetValue("Can't join & review")
    dialog.message.SetValue("The link won't open.\nWhat can I do?")
    dialog.reader.SetStringSelection("NVDA")

    dialog.on_send(None)

    parsed = urlsplit(launched[0])
    fields = parse_qs(parsed.query)
    assert parsed.path == support_ui.SUPPORT_EMAIL
    assert "Can't join & review" in fields["subject"][0]
    assert "The link won't open." in fields["body"][0]
    assert "Screen reader: NVDA" in fields["body"][0]
    assert "Nothing is sent" in notices[-1]
    assert finished == [wx.ID_OK]


def test_long_draft_requires_successful_clipboard_copy(dialog, monkeypatch):
    launched, copied = [], []
    monkeypatch.setattr(support_ui.os, "startfile", launched.append)
    monkeypatch.setattr(wx, "MessageBox", lambda *_args: wx.YES)
    monkeypatch.setattr(support_ui, "_copy", lambda text: copied.append(text) or True)
    monkeypatch.setattr(dialog, "EndModal", lambda _result: None)
    dialog.summary.SetValue("é" * 3000)
    dialog.message.SetValue("Very long message " * 300)

    dialog.on_send(None)

    assert len(launched[0]) <= support_ui.MAILTO_LIMIT
    assert "Very long message" in copied[0]
    assert "Paste it here" in parse_qs(urlsplit(launched[0]).query)["body"][0]


def test_mail_failure_keeps_draft_available(dialog, monkeypatch):
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda text, *_args: messages.append(text))
    monkeypatch.setattr(support_ui.os, "startfile",
                        lambda _url: (_ for _ in ()).throw(OSError("no handler")))
    monkeypatch.setattr(dialog, "EndModal", lambda _result: pytest.fail("Draft was closed"))
    dialog.summary.SetValue("Need help")
    dialog.message.SetValue("My unsent message")

    dialog.on_send(None)

    assert dialog.message.GetValue() == "My unsent message"
    assert "Nothing was sent" in messages[-1]
    assert support_ui.SUPPORT_EMAIL in messages[-1]


def test_cancelled_long_message_does_not_replace_clipboard_or_launch(dialog, monkeypatch):
    monkeypatch.setattr(wx, "MessageBox", lambda *_args: wx.NO)
    monkeypatch.setattr(support_ui, "_copy", lambda _text: pytest.fail("Clipboard overwritten"))
    monkeypatch.setattr(support_ui.os, "startfile", lambda _url: pytest.fail("Mail opened"))
    dialog.summary.SetValue("Need help")
    dialog.message.SetValue("x" * 3000)

    dialog.on_send(None)


def test_long_message_clipboard_failure_does_not_open_partial_draft(dialog, monkeypatch):
    messages = []
    monkeypatch.setattr(wx, "MessageBox", lambda text, *_args: messages.append(text) or wx.YES)
    monkeypatch.setattr(support_ui, "_copy", lambda _text: False)
    monkeypatch.setattr(support_ui.os, "startfile", lambda _url: pytest.fail("Mail opened"))
    dialog.summary.SetValue("Need help")
    dialog.message.SetValue("x" * 3000)

    dialog.on_send(None)

    assert "Could not copy" in messages[-1]
    assert dialog.message.GetValue() == "x" * 3000


def test_preview_is_exact_and_redacts_private_text(dialog):
    dialog.summary.SetValue("Meeting problem")
    dialog.message.SetValue(
        "password=hunter2 https://example.org/room?pwd=private "
        r"C:\Users\private-user\meeting.json"
    )

    subject, body = dialog._content()
    preview = dialog.preview.GetValue()
    assert subject == "[Perspective Meetings for Windows 2.1.1] Meeting problem"
    assert "[SECRET]" in body
    assert "[MEETING-LINK]" in body
    assert "[PATH]" in body
    assert "hunter2" not in preview
    assert "pwd=private" not in preview
    assert "private-user" not in preview
