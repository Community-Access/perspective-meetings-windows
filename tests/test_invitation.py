from datetime import date, datetime, timedelta

import pytest

from perspective_meetings.invitation import (
    MAX_INVITATION_LENGTH,
    Occurrence,
    Repeat,
    parse_invitation,
)


def test_zoom_invitation_preserves_private_links_and_wrapped_markdown_labels():
    result = parse_invitation(
        "**Topic:**\nPlanning\n**Time:** Dec 19, 2026 10:30 AM Arizona\n"
        "Join meeting\n[Join](https://us02.zoom.us/j/123?pwd=a%2Bb&amp;x=2)\n"
        "Alternative host start meeting\nhttps://us02.zoom.us/s/456?token=private)"
    )
    assert result.title == "Planning"
    assert [link.url for link in result.links] == [
        "https://us02.zoom.us/j/123?pwd=a%2Bb&x=2",
        "https://us02.zoom.us/s/456?token=private)",
    ]
    assert [link.kind for link in result.links] == [
        "Join/meeting link", "Alternative host/start link"]
    assert result.occurrences[0].start == datetime(2026, 12, 19, 10, 30)
    assert result.occurrences[0].zone == "America/Phoenix"
    assert "private" not in repr(result)


def test_html_href_is_decoded_without_fetching():
    result = parse_invitation(
        '<p>Topic: Demo</p><p>Join: <a href="https://zoom.us/j/2?pwd=a&amp;b=c">'
        "Join</a></p>"
    )
    assert result.links[0].url == "https://zoom.us/j/2?pwd=a&b=c"
    assert result.title == "Demo"


@pytest.mark.parametrize("host", [
    "teams.microsoft.com", "teams.live.com", "teams.cloud.microsoft", "teams.microsoft.us",
])
def test_teams_meeting_links_only(host):
    meeting = f"https://{host}/l/meetup-join/19%3ameeting_abc%40thread.v2/0?context=%7B%22Tid%22%3A%22secret%22%7D&anon=true"
    result = parse_invitation(
        "Subject: Planning\nMicrosoft Teams Need help?\n"
        f"https://{host}/support\nJoin the meeting now\n{meeting}\n"
    )
    assert [link.url for link in result.links] == [meeting]
    assert "secret" not in repr(result)


def test_sovereign_teams_meeting_path_excludes_support():
    result = parse_invitation(
        "https://teams.microsoft.us/privacy\n"
        "[Join](https://teams.microsoft.us/meet/123?p=private%2Btoken)"
    )
    assert [link.url for link in result.links] == [
        "https://teams.microsoft.us/meet/123?p=private%2Btoken"]


def test_teams_markdown_and_html_links():
    result = parse_invitation(
        "[Join the meeting](https://teams.microsoft.com/meet/123?p=private%2Btoken)\n"
        '<a href="https://teams.cloud.microsoft/meet/456?p=a&amp;key=b">Join</a>\n'
        "https://teams.microsoft.com/privacy"
    )
    assert [link.url for link in result.links] == [
        "https://teams.microsoft.com/meet/123?p=private%2Btoken",
        "https://teams.cloud.microsoft/meet/456?p=a&key=b",
    ]


@pytest.mark.parametrize(("link", "kind"), [
    ("https://arizona.zoom.us/s/123?token=alpha%2Bbeta%29", "Alternative host/start link"),
    ("https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc/0?context=%7B%22x%22%3A%22y%22%7D",
     "Join/meeting link"),
])
def test_wrapped_mail_fields_and_url_as_markdown_label(link, kind):
    prefix = "Start meeting\n" if "zoom.us" in link else "Join meeting\n"
    result = parse_invitation(
        "Meeting Topic: | Sample Workspace and Captioning\n"
        "          Planning Meeting\n"
        "Meeting Time: | Jan\n"
        "          7, 2027 03:00 PM Arizona\n"
        f"{prefix}[{link}]({link})"
    )
    assert result.title == "Sample Workspace and Captioning Planning Meeting"
    assert [(item.start, item.zone) for item in result.occurrences] == [
        (datetime(2027, 1, 7, 15), "America/Phoenix")]
    assert [(item.url, item.kind) for item in result.links] == [(link, kind)]


def test_markdown_uses_only_destination_and_preserves_url_punctuation():
    destination = "https://teams.live.com/meet/123?p=private(foo).&x=%2B"
    result = parse_invitation(
        f"[https://zoom.us/j/987?pwd=display]({destination})\n"
        "[Join](https://zoom.us/s/123?pwd=private%29)"
    )
    assert [item.url for item in result.links] == [
        destination, "https://zoom.us/s/123?pwd=private%29"]


def test_piped_empty_wrapped_fields_and_unlabelled_join_heading():
    result = parse_invitation(
        "**Meeting Topic:** |\n"
        "          Synthetic Planning\n"
        "          Join Zoom Meeting\n"
        "**Meeting Time:** |\n"
        "          Jan\n"
        "          7, 2027 03:00 PM Arizona\n"
        "https://zoom.us/j/123?pwd=private"
    )
    assert result.title == "Synthetic Planning"
    assert result.occurrences[0].start == datetime(2027, 1, 7, 15)
    assert result.occurrences[0].zone == "America/Phoenix"


def test_literal_entity_like_query_is_not_changed_in_plain_text():
    link = "https://zoom.us/j/123?pwd=private&copy;=literal&amp;=token"
    assert parse_invitation(link).links[0].url == link
    html_link = '<a href="https://zoom.us/j/123?pwd=a&amp;copy;=b">Join</a>'
    assert parse_invitation(html_link).links[0].url.endswith("?pwd=a&copy;=b")
    markdown_link = "[Join](https://zoom.us/j/123?pwd=a&amp;copy;=b)"
    assert parse_invitation(markdown_link).links[0].url.endswith("?pwd=a&copy;=b")


def test_malformed_markdown_is_not_treated_as_a_partial_link():
    result = parse_invitation(
        "[https://zoom.us/j/123?pwd=private](https://zoom.us/j/123?pwd=incomplete"
    )
    assert not result.links
    assert any("incomplete" in warning for warning in result.warnings)


def test_nested_markdown_label_and_unbalanced_punctuation():
    result = parse_invitation(
        "[Join [this meeting]](https://teams.live.com/meet/123?p=a(b)c)\n"
        "[Join](https://zoom.us/j/123?pwd=bad\\)escape)"
    )
    assert [item.url for item in result.links] == ["https://teams.live.com/meet/123?p=a(b)c"]
    assert any("incomplete" in warning for warning in result.warnings)
    assert not parse_invitation("[" * 30_000).links


def test_registration_title_requires_complete_specific_sentence_and_conflicts_are_ambiguous():
    text = ("Thank you for registering for Sample Community Session. You can find\n"
            " information about this meeting below.")
    assert parse_invitation(text).title == "Sample Community Session"
    assert parse_invitation("Thank you for registering for Sample Community Session.").title is None
    result = parse_invitation("Meeting Topic: Another Session\n" + text)
    assert result.title is None
    assert any("ambiguous" in warning for warning in result.warnings)


def test_large_daily_list_preserves_each_displayed_time_without_recurrence():
    first = datetime(2026, 1, 1)
    lines = []
    for day in range(365):
        current = first + timedelta(days=day)
        hour = 9 if 70 <= day < 300 else 10
        lines.append(current.strftime("%b %d, %Y") + f" {hour}:00 AM")
    result = parse_invitation("Topic: Daily\nTime: Arizona\nEvery day, 365 occurrences\n"
                              + "\n".join(lines))
    assert len(result.occurrences) == 365
    assert result.occurrences[0].start.hour == 10
    assert result.occurrences[100].start.hour == 9
    assert all(item.zone == "America/Phoenix" for item in result.occurrences)
    assert any("one occurrence" in warning for warning in result.warnings)


def test_ambiguous_information_is_not_guessed():
    result = parse_invitation(
        "Topic: First\nTopic: Second\nTime: 01/02/2026 10:00 AM\n"
        "Join: https://zoom.us.evil.test/j/123\n"
        "https://zoom.us/j/123?pwd=one\nhttps://zoom.us/j/123?pwd=two"
    )
    assert result.title is None
    assert len(result.links) == 2
    assert not result.occurrences
    assert "ambiguous" in result.warnings[0]


def test_missing_zone_and_dst_ambiguous_or_nonexistent_time():
    missing = parse_invitation("Time: Dec 19, 2026 10:00 AM")
    assert missing.occurrences[0].zone is None
    assert any("zone missing" in warning for warning in missing.warnings)
    bad = parse_invitation(
        "Time zone: America/New_York\n"
        "Mar 08, 2026 02:30 AM\nNov 01, 2026 01:30 AM"
    )
    assert not bad.occurrences
    assert any("safely" in warning for warning in bad.warnings)


def test_utc_offset_is_not_mistaken_for_utc_and_plain_query_is_unchanged():
    result = parse_invitation(
        "Topic: Sprint_01\nTime: 2026-12-19 10:30 (UTC-07:00)\n"
        "https://zoom.us/j/123?pwd=x&notit=private"
    )
    assert result.title == "Sprint_01"
    assert result.occurrences[0].zone is None
    assert result.links[0].url.endswith("?pwd=x&notit=private")


@pytest.mark.parametrize(("clock", "expected"), [
    ("03:00 PM", 15),
    ("03:00AM", 3),
    ("12:00 AM", 0),
    ("12:00 PM", 12),
    ("15:00", 15),
])
def test_iso_dates_preserve_am_pm(clock, expected):
    result = parse_invitation(f"Meeting Time: 2027-01-07 {clock} Arizona")
    assert [(item.start, item.zone) for item in result.occurrences] == [
        (datetime(2027, 1, 7, expected), "America/Phoenix")]


@pytest.mark.parametrize("clock", ["13:00 PM", "00:30 AM", "03:00 PMextra", "03:00 P.M."])
def test_invalid_iso_meridiem_is_not_interpreted_as_24_hour(clock):
    result = parse_invitation(f"Time: 2027-01-07 {clock} Arizona")
    assert not result.occurrences


def test_iso_24_hour_iana_zone_is_not_mistaken_for_meridiem():
    result = parse_invitation("Time: 2027-01-07 03:00 America/Phoenix")
    assert result.occurrences[0].start == datetime(2027, 1, 7, 3)
    assert result.occurrences[0].zone == "America/Phoenix"


@pytest.mark.parametrize("separator", ["T", "t"])
def test_iso_t_separator_and_lowercase_meridiem(separator):
    result = parse_invitation(f"Time: 2027-01-07{separator}03:00pm Arizona")
    assert result.occurrences[0].start == datetime(2027, 1, 7, 15)


@pytest.mark.parametrize("port", ["bad", "65536", "-1"])
def test_invalid_ports_are_not_accepted(port):
    result = parse_invitation(f"https://zoom.us:{port}/j/123?pwd=private")
    assert not result.links


@pytest.mark.parametrize("link", [
    "https://zoom.us:443/j/123?pwd=private==",
    "https://teams.microsoft.us:8443/meet/123?p=private'a;",
    "https://zoom.us/j/123?pwd=token.",
    "https://zoom.us/j/123?pwd=token)",
])
def test_valid_urls_keep_punctuation_exactly(link):
    assert parse_invitation(link).links[0].url == link


def test_html_and_markdown_url_punctuation_and_delimiters():
    result = parse_invitation(
        '<a href="https://zoom.us/j/123?pwd=private\'token==">Join</a>\n'
        "[Join](https://teams.microsoft.com/meet/123?p=private(foo).)"
    )
    assert [item.url for item in result.links] == [
        "https://teams.microsoft.com/meet/123?p=private(foo).",
        "https://zoom.us/j/123?pwd=private'token==",
    ]


def test_incomplete_wrapped_link_is_not_used_and_unrelated_utc_is_not_a_zone():
    result = parse_invitation(
        "Time: Dec 19, 2026 10:30 AM\n"
        "https://zoom.us/j/123?pwd=\n"
        "averylongcontinuationtoken\n"
        "Support information: UTC\n"
    )
    assert not result.links
    assert result.occurrences[0].zone is None
    assert any("incomplete" in warning for warning in result.warnings)


def test_short_wrapped_url_continuation_is_not_truncated():
    result = parse_invitation("https://zoom.us/j/123?pwd=private\nxyz")
    assert not result.links
    assert any("incomplete" in warning for warning in result.warnings)


def test_unknown_or_ambiguous_zones_are_not_inferred():
    for zone in ("PST", "Pacific Time", "America/Not_A_Real_Zone"):
        result = parse_invitation(
            "Time: Arizona\nDec 19, 2026 10:30 AM " + zone
        )
        assert result.occurrences[0].zone is None


def test_oversized_input_is_rejected():
    with pytest.raises(ValueError):
        parse_invitation("x" * (MAX_INVITATION_LENGTH + 1))


def test_zoom_recurring_invitation_forwarded_from_outlook():
    """Sanitized real-world format: Outlook headers, Zoom topic, notes and .ics links."""
    from pathlib import Path

    text = (Path(__file__).parent / "fixtures" / "zoom_recurring_outlook_forward.txt").read_text(
        encoding="utf-8")
    invitation = parse_invitation(text)
    # Zoom's Topic names the meeting; the email Subject only names the message.
    assert invitation.title == "BITS Chat Discussion"
    # The "Sent:" header is not a meeting time; "Eastern Time (US and Canada)" is one zone.
    assert [(o.start.isoformat(), o.zone) for o in invitation.occurrences] == [
        ("2026-12-20T16:00:00", "America/New_York")]
    # "Join and take notes" is the same meeting; .ics, insights and invitation pages
    # are not join links and don't raise an "incomplete link" warning.
    assert [link.url for link in invitation.links] == [
        "https://us06web.zoom.us/j/81234567890?pwd=SECRETPWD.1"]
    assert not any("incomplete" in warning for warning in invitation.warnings)
    # Zoom states the repeat explicitly, so it is offered for review.
    assert invitation.repeat == Repeat("daily", 1, count=365)
    assert ("Repeat found: every day, 365 occurrences. The repeat check "
            "box below is checked; uncheck it to use only the chosen date.") in invitation.warnings
    assert not any("Repeating schedules" in warning for warning in invitation.warnings)


def test_bare_regional_time_names_stay_ambiguous():
    from perspective_meetings.invitation import _zone

    assert _zone("9:00 AM Eastern time") is None
    assert _zone("9:00 AM EST") is None
    assert _zone("Pacific Time (US & Canada)") == "America/Los_Angeles"


FIXTURES = __import__("pathlib").Path(__file__).parent / "fixtures"


def _fixture(name):
    return parse_invitation((FIXTURES / name).read_text(encoding="utf-8"))


def _zoom(repeat_line, time="Jan 5, 2027 10:00 AM Arizona"):
    return parse_invitation(f"Topic: Sample\nTime: {time}\n        {repeat_line}\n"
                            "https://zoom.us/j/1?pwd=private\n")


@pytest.mark.parametrize(("name", "expected", "described"), [
    ("zoom_weekly_two_days_count.txt", Repeat("weekly", 1, (0, 2), count=10),
     "every week on Monday and Wednesday, 10 occurrences"),
    ("zoom_weekly_until.txt",
     Repeat("weekly", 1, (1,), count=9, until=date(2027, 3, 2)),
     "every week on Tuesday, 9 occurrences (until March 2, 2027)"),
    ("zoom_monthly_day.txt", Repeat("monthly", 1, month_day=5, count=12),
     "every month on the 5th of the month, 12 occurrences"),
    # Outlook's "Occurs" line and Zoom's line state the same schedule.
    ("outlook_forward_zoom_occurs.txt",
     Repeat("weekly", 1, (1,), count=9, until=date(2027, 3, 2)),
     "every week on Tuesday, 9 occurrences (until March 2, 2027)"),
])
def test_explicit_repeat_fixtures(name, expected, described):
    invitation = _fixture(name)
    assert invitation.repeat == expected
    assert invitation.repeat.describe() == described
    found = [warning for warning in invitation.warnings if warning.startswith("Repeat found")]
    assert len(found) == 1
    assert found[0].startswith(
        f"Repeat found: {described}. The repeat check box below is "
        "checked; uncheck it to use only the chosen date.")
    # Only the two-weekday repeat cannot be filled in by the event form.
    by_hand = ("The event form cannot fill in this repeat because this form repeats only on "
               "the start's weekday or day of the month, up to 366 times; set it by hand in "
               "the event form.")
    assert (by_hand in found[0]) == (name == "zoom_weekly_two_days_count.txt")
    assert "couldn't" not in found[0]
    assert not any("Repeating schedules" in warning for warning in invitation.warnings)
    assert len(invitation.occurrences) == 1
    assert "SECRET" not in repr(invitation) and "pwd" not in repr(invitation)


@pytest.mark.parametrize("name", [
    "teams_occurs_without_start.txt",  # Start only in "effective 1/4/2027": two readings.
    "teams_occurs_ambiguous_start.txt",  # "effective 1/6/2027": two readings.
    "zoom_unsupported_monthly_weekday.txt",  # "First Tue" is not supported.
])
def test_unusable_repeat_fixtures_keep_the_warning(name):
    invitation = _fixture(name)
    assert invitation.repeat is None
    assert any("Repeating schedules are not imported" in warning
               for warning in invitation.warnings)


@pytest.mark.parametrize(("name", "warning"), [
    ("teams_occurs_without_start.txt",
     "The start date 1/4/2027 could mean January 4 or April 1; enter the date yourself."),
    ("teams_occurs_ambiguous_start.txt",
     "The start date 1/6/2027 could mean January 6 or June 1; enter the date yourself."),
])
def test_ambiguous_effective_date_is_not_used_and_explained(name, warning):
    invitation = _fixture(name)
    assert invitation.occurrences == ()
    assert invitation.warnings[0] == warning
    assert ("No unambiguous supported date and time recognized; enter them yourself."
            in invitation.warnings)
    assert not any("taken from the invitation's repeat line" in item
                   for item in invitation.warnings)
    assert "SECRET" not in repr(invitation)


@pytest.mark.parametrize(("name", "start", "zone", "expected", "described"), [
    # One part above 12: only month/day works.
    ("teams_occurs_unambiguous_start.txt", datetime(2027, 1, 13, 9, 0), "America/New_York",
     Repeat("weekly", 1, (2,), until=date(2027, 2, 24)),
     "every week on Wednesday, until February 24, 2027"),
    # Same number twice reads one way; "until 5/26" has only one possible reading.
    ("teams_occurs_same_number_start.txt", datetime(2027, 5, 5, 14, 0), "Europe/London",
     Repeat("weekly", 1, (2,), until=date(2027, 5, 26)),
     "every week on Wednesday, until May 26, 2027"),
    # Day first (13/01/2027), 24-hour clock and a European Outlook zone name.
    ("outlook_occurs_day_first_start.txt", datetime(2027, 1, 13, 8, 30), "Europe/Paris",
     Repeat("daily", 1, until=date(2027, 1, 22)), "every day, until January 22, 2027"),
])
def test_start_taken_from_unambiguous_occurs_line(name, start, zone, expected, described):
    invitation = _fixture(name)
    assert invitation.occurrences == (Occurrence(start, zone),)
    assert invitation.repeat == expected
    assert invitation.repeat.describe() == described
    assert invitation.warnings[0] == ("Start date and time taken from the invitation's "
                                      "repeat line; check them.")
    assert any(item.startswith(f"Repeat found: {described}.") for item in invitation.warnings)
    assert not any("Time zone missing" in item or "Repeating schedules" in item
                   or "could mean" in item for item in invitation.warnings)
    assert "SECRET" not in repr(invitation)


def test_occurs_line_start_without_stated_zone_keeps_zone_warning():
    invitation = parse_invitation(
        "Subject: Sample\nWhen: Occurs every day effective 1/13/2027 until 1/20/2027 "
        "from 9:00 AM to 9:30 AM\n")
    assert invitation.occurrences == (Occurrence(datetime(2027, 1, 13, 9, 0), None),)
    assert invitation.repeat == Repeat("daily", 1, until=date(2027, 1, 20))
    assert "Time zone missing or ambiguous; enter it yourself." in invitation.warnings


@pytest.mark.parametrize("text", [
    # A separately stated start wins; the Occurs line is only checked against it.
    "Topic: Sample\nTime: Jan 13, 2027 09:00 AM Arizona\n"
    "When: Occurs every day effective 1/13/2027 until 1/20/2027 from 9:00 AM to 9:30 AM\n",
])
def test_stated_start_is_not_replaced_by_occurs_line(text):
    invitation = parse_invitation(text)
    assert invitation.occurrences == (Occurrence(datetime(2027, 1, 13, 9, 0), "America/Phoenix"),)
    assert not any("repeat line" in item for item in invitation.warnings)


@pytest.mark.parametrize("text", [
    # No "from <time>": no start time.
    "Subject: S\nOccurs every day effective 1/13/2027 until 1/20/2027\n",
    # Unsupported pattern.
    "Subject: S\nOccurs the first Monday of every month effective 1/13/2027 until "
    "6/1/2027 from 9:00 AM to 9:30 AM\n",
    # Two lines that disagree.
    "Subject: S\nOccurs every day effective 1/13/2027 until 1/20/2027 from 9:00 AM to 9:30 AM\n"
    "Occurs every day effective 1/14/2027 until 1/20/2027 from 9:00 AM to 9:30 AM\n",
    # Impossible date.
    "Subject: S\nOccurs every day effective 2/30/2027 until 3/20/2027 from 9:00 AM to 9:30 AM\n",
])
def test_occurs_line_start_needs_one_clear_reading(text):
    assert parse_invitation(text).occurrences == ()


@pytest.mark.parametrize(("text", "zone"), [
    ("(UTC-05:00) Eastern Time (US & Canada)", "America/New_York"),
    ("(UTC-08:00) Pacific Time (US and Canada)", "America/Los_Angeles"),
    ("(UTC-07:00) Arizona", "America/Phoenix"),
    ("(UTC-04:00) Atlantic Time (Canada)", "America/Halifax"),
    ("(UTC-03:30) Newfoundland", "America/St_Johns"),
    ("(UTC) Coordinated Universal Time", "UTC"),
    ("(UTC+00:00) Dublin, Edinburgh, Lisbon, London", "Europe/London"),
    ("(UTC+01:00) Amsterdam, Berlin, Bern, Rome, Stockholm, Vienna", "Europe/Berlin"),
    ("(UTC+02:00) Helsinki, Kyiv, Riga, Sofia, Tallinn, Vilnius", "Europe/Helsinki"),
    # Wrong offset for the name, or a name not in the table: unknown.
    ("(UTC-06:00) Eastern Time (US & Canada)", None),
    ("(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi", None),
    ("(UTC-05:00) Eastern Time (US & Canada) and (UTC+01:00) Brussels, Copenhagen, "
     "Madrid, Paris", None),
])
def test_outlook_zone_display_names(text, zone):
    invitation = parse_invitation(
        f"Subject: S\nWhen: Occurs every day effective 1/13/2027 until 1/20/2027 "
        f"from 9:00 AM to 9:30 AM {text}.\n")
    assert invitation.occurrences[0].zone == zone


@pytest.mark.parametrize(("line", "expected"), [
    ("Every day, 365 occurrence(s)", Repeat("daily", 1, count=365)),
    ("Every 2 days, 10 occurrence(s)", Repeat("daily", 2, count=10)),
    ("Every day, until Jan 9, 2027, 5 occurrence(s)",
     Repeat("daily", 1, count=5, until=date(2027, 1, 9))),
    ("Every 2 weeks on Tue, 5 occurrence(s)", Repeat("weekly", 2, (1,), count=5)),
    ("Every week on Tue, Thu, 10 occurrence(s)", Repeat("weekly", 1, (1, 3), count=10)),
    ("Every week on Tuesday, until Mar 2, 2027", Repeat("weekly", 1, (1,), until=date(2027, 3, 2))),
    ("Every 3 months on the 5th, 4 occurrence(s)", Repeat("monthly", 3, month_day=5, count=4)),
    ("When: Occurs every Tuesday effective 1/5/2027 until 3/2/2027 from 10:00 AM to "
     "11:00 AM (UTC-07:00) Arizona.", Repeat("weekly", 1, (1,), until=date(2027, 3, 2))),
    ("Occurs every day effective 1/5/2027 until 1/31/2027 from 10:00 AM to 11:00 AM",
     Repeat("daily", 1, until=date(2027, 1, 31))),
    ("Occurs every 2 days effective 1/5/2027 until 1/31/2027",
     Repeat("daily", 2, until=date(2027, 1, 31))),
    ("Occurs every weekday effective 1/5/2027 until 1/15/2027 from 10:00 AM to 11:00 AM",
     Repeat("weekly", 1, (0, 1, 2, 3, 4), until=date(2027, 1, 15))),
    ("Occurs every 2 weeks on Tuesday and Thursday effective 1/5/2027 until 2/28/2027",
     Repeat("weekly", 2, (1, 3), until=date(2027, 2, 28))),
    ("Occurs every Monday, Tuesday, and Friday effective 1/5/2027 until 2/28/2027",
     Repeat("weekly", 1, (0, 1, 4), until=date(2027, 2, 28))),
    ("Occurs day 5 of every month effective 1/5/2027 until 6/5/2027",
     Repeat("monthly", 1, month_day=5, until=date(2027, 6, 5))),
    # Day/month order: only the reading that gives the start date (5 January) is used.
    ("Occurs day 5 of every 2 months effective 5/1/2027 until 1/5/2028",
     Repeat("monthly", 2, month_day=5, until=date(2028, 5, 1))),
])
def test_supported_repeat_phrasings(line, expected):
    invitation = _zoom(line)
    assert invitation.repeat == expected
    assert invitation.repeat.source_text == line


@pytest.mark.parametrize("line", [
    "Every day",  # No end: unbounded.
    "Every week on Tue",  # No end.
    "Every day, 1 occurrence(s)",  # Not a repeat.
    "Every days, 5 occurrence(s)",
    "Every week on Wed, 5 occurrence(s)",  # Start is a Tuesday.
    "Every week on Tue, Funday, 5 occurrence(s)",
    "Every month on the 6th, 3 occurrence(s)",  # Start is the 5th.
    "Every month on the First Tue, 3 occurrence(s)",
    "Every year, 3 occurrence(s)",
    "Every other week on Tue, 3 occurrence(s)",
    "Every week on Tue, until Mar 2, 2027, 8 occurrence(s)",  # Count disagrees with end.
    "Every day, until Jan 1, 2027",  # Ends before the start.
    "Every day, until Feb 30, 2027",
    "Occurs every Tuesday effective 1/5/2027 from 10:00 AM to 11:00 AM",  # No end.
    "Occurs every Tuesday effective 1/12/2027 until 3/2/2027",  # Not the start date.
    "Occurs every Tuesday effective 1/5/2027 until 3/2/2027 from 9:00 AM to 10:00 AM",
    "Occurs the first Tuesday of every month effective 1/5/2027 until 6/1/2027",
    "Occurs every Wednesday effective 1/5/2027 until 3/2/2027",
])
def test_rejected_repeat_phrasings_keep_the_warning(line):
    invitation = _zoom(line)
    assert invitation.repeat is None
    assert any("Repeating schedules are not imported" in warning
               for warning in invitation.warnings)


def test_ambiguous_day_month_end_is_rejected():
    # Start 5 May 2027: "5/5/2027" reads the same both ways, so "6/7/2027" is ambiguous.
    invitation = _zoom("Occurs every day effective 5/5/2027 until 6/7/2027",
                       time="May 5, 2027 10:00 AM Arizona")
    assert invitation.repeat is None


def test_conflicting_or_extra_repeat_lines_are_rejected():
    for lines in ("Every day, 5 occurrence(s)\nEvery day, 6 occurrence(s)",
                  "Every day, 5 occurrence(s)\nEvery month on the First Tue, 3 occurrence(s)",
                  "Every day, 5 occurrence(s)\n"
                  "Occurs every 2 days effective 1/5/2027 until 1/13/2027"):
        assert _zoom(lines).repeat is None
    # Agreeing statements of the same schedule are combined.
    agreed = _zoom("Every day, 9 occurrence(s)\nOccurs every day effective 1/5/2027 until 1/13/2027")
    assert agreed.repeat == Repeat("daily", 1, count=9, until=date(2027, 1, 13))


def test_repeat_needs_exactly_one_start_and_is_never_inferred_from_dates():
    two_starts = parse_invitation(
        "Topic: Sample\nJan 5, 2027 10:00 AM Arizona\nJan 6, 2027 10:00 AM Arizona\n"
        "Every day, 5 occurrence(s)\nhttps://zoom.us/j/1")
    assert two_starts.repeat is None
    listed = parse_invitation(
        "Topic: Sample\n" + "\n".join(f"Jan {day}, 2027 10:00 AM Arizona" for day in range(5, 9))
        + "\nhttps://zoom.us/j/1")
    assert listed.repeat is None


def test_repeat_rule_mapping_for_single_day_targets():
    start = date(2027, 1, 5)  # Tuesday
    assert Repeat("daily", 1, count=365).simple_rule(start) == ("daily", 1, 365)
    assert Repeat("weekly", 1, (1,), until=date(2027, 3, 2)).simple_rule(start) == (
        "weekly", 1, 9)
    assert Repeat("weekly", 2, (1,), until=date(2027, 3, 2)).simple_rule(start) == (
        "weekly", 2, 5)
    assert Repeat("weekly", 1, (1, 3), count=10).simple_rule(start) is None
    assert Repeat("monthly", 1, month_day=5, count=12).simple_rule(start) == ("monthly", 1, 12)
    # Months without the 31st are skipped, as in iCalendar and the iCloud form.
    assert Repeat("monthly", 1, month_day=31, until=date(2027, 12, 31)).total(
        date(2027, 1, 31)) == 7


def test_ordinals_and_repeat_descriptions():
    from perspective_meetings.invitation import ordinal

    assert [ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 31, 101, 111, 112)] == [
        "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd", "31st",
        "101st", "111th", "112th"]
    assert Repeat("monthly", 2, month_day=15, count=4).describe() == (
        "every 2 months on the 15th of the month, 4 occurrences")
    assert Repeat("monthly", 1, month_day=1, until=date(2027, 6, 1)).describe() == (
        "every month on the 1st of the month, until June 1, 2027")
    assert Repeat("daily", 1, count=365, until=date(2027, 12, 19)).describe() == (
        "every day, 365 occurrences (until December 19, 2027)")


def test_repeat_fits_the_event_form_only_when_representable():
    start = datetime(2027, 1, 5, 10)  # Tuesday
    assert Repeat("daily", 1, count=365).fits_simple_form(start)
    assert Repeat("daily", 30, count=2).fits_simple_form(start.date())
    assert Repeat("weekly", 1, (1,), count=366).fits_simple_form(start)
    assert Repeat("monthly", 1, month_day=5, count=12).form_rule(start) == ("monthly", 1, 12)
    assert not Repeat("daily", 31, count=3).fits_simple_form(start)
    assert not Repeat("daily", 1, count=367).fits_simple_form(start)
    assert not Repeat("weekly", 1, (1, 3), count=10).fits_simple_form(start)
    assert not Repeat("weekly", 1, (0, 1, 2, 3, 4), count=10).fits_simple_form(start)
    assert not Repeat("monthly", 1, month_day=6, count=3).fits_simple_form(start)


def test_unfillable_repeat_is_still_offered_with_a_by_hand_note():
    invitation = _zoom("Every day, 400 occurrence(s)")
    assert invitation.repeat == Repeat("daily", 1, count=400)
    assert any(warning.startswith("Repeat found: every day, 400 occurrences.")
               and warning.endswith("set it by hand in the event form.")
               for warning in invitation.warnings)


def test_outlook_plain_text_angle_bracket_teams_link_is_kept():
    text = ("Microsoft Teams meeting\n"
            "Join on your computer, mobile app or room device\n"
            "Click here to join the meeting<https://teams.microsoft.com/l/meetup-join/"
            "19%3ameeting_ABC%40thread.v2/0?context=%7b%22Tid%22%3a%22x%22%7d>\n"
            "Meeting ID: 123 456 789 012\nPasscode: abc123\n")
    invitation = parse_invitation(text)
    assert [link.url.split("?")[0] for link in invitation.links] == [
        "https://teams.microsoft.com/l/meetup-join/19%3ameeting_ABC%40thread.v2/0"]
    assert not any("No supported" in warning for warning in invitation.warnings)


def test_html_tags_are_still_removed_around_links():
    invitation = parse_invitation(
        '<p>Join: <a href="https://zoom.us/j/81234567890?pwd=x">here</a></p>')
    assert [link.url for link in invitation.links] == ["https://zoom.us/j/81234567890?pwd=x"]


def test_iana_zone_names_must_use_their_canonical_case():
    """IANA names have one spelling; a miscased one is not guessed (see _ZONE)."""
    from perspective_meetings.invitation import _zone

    assert _zone("Time zone: America/New_York") == "America/New_York"
    assert _zone("Time zone: america/new_york") is None
    assert _zone("Time zone: AMERICA/NEW_YORK") is None
    # The plain words are mapped whatever their case.
    assert _zone("Time zone: arizona") == "America/Phoenix"
    assert _zone("Time: 10:00 utc") == "UTC"
