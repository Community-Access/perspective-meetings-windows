import pytest

from perspective_meetings import folder_sync_group_conflicts as groups
from perspective_meetings import folder_sync_service as service
from perspective_meetings import folder_sync_setup as setup
from perspective_meetings.library import Library


def _folder_conflict(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    first, second = tmp_path / "first.db", tmp_path / "second.db"
    library = Library(first)
    folder = library.add_folder("Original")
    meeting = library.add_meeting("Meeting", "https://example.org/private", folder)
    library.close()
    setup.connect(first, tmp_path / "first.json", shared, setup.inspect(first, shared))
    library = Library(first)
    service.sync_once(library, shared)
    library.close()
    library = Library(second)
    library.close()
    setup.connect(second, tmp_path / "second.json", shared, setup.inspect(second, shared))
    left, right = Library(first), Library(second)
    left.delete_folder(folder)
    right.edit_folder(folder, "Renamed")
    service.sync_once(left, shared)
    service.sync_once(right, shared)
    left.close()
    right.close()
    return shared, first, second, folder, meeting


def test_group_resolution_preserves_related_records_and_reaches_other_device(tmp_path):
    shared, first, second, folder, meeting = _folder_conflict(tmp_path)
    group, = groups.read_groups(second)
    assert not group.blocked_reason
    assert "private" not in repr(group)
    assert {record.identifier for record in group.records} == {folder, meeting}
    selections = {}
    for record in group.records:
        if record.kind == "folder":
            choice = next(i for i, option in enumerate(record.options)
                          if option.value.get("name") == "Renamed")
        else:
            choice = next(i for i, option in enumerate(record.options)
                          if option.value.get("folderID") == folder)
        selections[(record.kind, record.identifier)] = choice
    groups.resolve_group(second, group, selections)
    with pytest.raises(ValueError, match="heads have changed"):
        groups.resolve_group(second, group, selections)
    right = Library(second)
    service.sync_once(right, shared)
    right.close()
    left = Library(first)
    service.sync_once(left, shared)
    assert left.list_folders()[0]["name"] == "Renamed"
    assert left.list_meetings()[0]["folder_id"] == folder
    left.close()


def test_invalid_group_choice_rolls_back_every_record(tmp_path):
    _shared, _first, second, folder, _meeting = _folder_conflict(tmp_path)
    group, = groups.read_groups(second)
    selections = {}
    for record in group.records:
        if record.kind == "folder":
            choice = next(i for i, option in enumerate(record.options)
                          if option.value["state"] == "deleted")
        else:
            choice = next(i for i, option in enumerate(record.options)
                          if option.value.get("folderID") == folder)
        selections[(record.kind, record.identifier)] = choice
    with pytest.raises(ValueError, match="invalid hierarchy"):
        groups.resolve_group(second, group, selections)
    assert groups.read_groups(second) == (group,)
    library = Library(second)
    assert library.list_folders()[0]["name"] == "Renamed"
    assert library.list_meetings()[0]["folder_id"] == folder
    library.close()


def _option(device, value, source="", loses=False):
    return groups.GroupOption(f"{device}: x", value, device, source, loses)


def test_recommend_edit_beats_delete_across_the_whole_group(tmp_path):
    _shared, _first, second, folder, meeting = _folder_conflict(tmp_path)
    group, = groups.read_groups(second)
    chosen = dict(group.recommendation)
    by_key = {(record.kind, record.identifier): record for record in group.records}
    folder_pick = by_key[("folder", folder)].options[chosen[("folder", folder)]]
    meeting_pick = by_key[("meeting", meeting)].options[chosen[("meeting", meeting)]]
    assert folder_pick.value["name"] == "Renamed"
    assert meeting_pick.value["folderID"] == folder
    assert "edit is kept over a delete" in group.recommendation_reason
    assert group.title == "Folder 'Renamed': edited on one device, deleted on another"
    # Read-only: the recommendation is not applied until someone resolves it.
    assert groups.read_groups(second) == (group,)
    groups.resolve_group(second, group, chosen)
    assert groups.read_groups(second) == ()


def test_recommend_complete_version_over_lost_data():
    meeting = {"id": "m", "state": "active", "name": "Standup", "link": "l", "folderID": None}
    emptied = dict(meeting, name="")
    record = groups.GroupRecord("meeting", "m", ("h1", "h2"), (
        _option("this PC", emptied, "h1", loses=True), _option("other device", meeting, "h2"),
    ))
    selections, reason = groups.recommend(groups.ConflictGroup((record,)))
    assert selections == {("meeting", "m"): 1}
    assert "complete version" in reason
    # Two complete versions: no recommendation.
    record = groups.GroupRecord("meeting", "m", ("h1", "h2"), (
        _option("this PC", dict(meeting, name="A"), "h1"), _option("other device", meeting, "h2"),
    ))
    assert groups.recommend(groups.ConflictGroup((record,))) == ({}, groups.NO_RECOMMENDATION)


def test_recommend_is_deterministic_and_ignores_option_order():
    meeting = {"id": "m", "state": "active", "name": "Standup", "link": "l", "folderID": None}
    trashed = dict(meeting, state="trashed")
    forward = groups.GroupRecord("meeting", "m", ("h1", "h2"), (
        _option("this PC", trashed, "h1"), _option("other device", meeting, "h2"),
    ))
    backward = groups.GroupRecord("meeting", "m", ("h1", "h2"), tuple(reversed(forward.options)))
    pick = groups.recommend(groups.ConflictGroup((forward,)))[0][("meeting", "m")]
    assert forward.options[pick].value == meeting
    pick = groups.recommend(groups.ConflictGroup((backward,)))[0][("meeting", "m")]
    assert backward.options[pick].value == meeting


def test_recommend_same_name_tie_goes_to_lowest_folder_id_not_this_device():
    def folder(identifier, created_here):
        value = {"id": identifier, "state": "active", "name": "Work", "parentID": None}
        return groups.GroupRecord(
            "folder", identifier, ("h",),
            (_option("now", value), _option("renamed", dict(value, name="Work 2"))),
            reason="duplicate-name", meetings=2, created_here=created_here)

    low = "0a000000-0000-4000-8000-000000000000"
    high = "f0000000-0000-4000-8000-000000000000"
    for here_low in (True, False):
        records = (folder(high, not here_low), folder(low, here_low))
        selections, reason = groups.recommend(groups.ConflictGroup(records, repair=True))
        assert selections == {("folder", low): 0, ("folder", high): 1}
        assert "same number of meetings" in reason and "this PC" not in reason


def test_invalid_recommendation_is_dropped(tmp_path, monkeypatch):
    _shared, _first, second, folder, _meeting = _folder_conflict(tmp_path)

    def bad(group):
        # Delete the folder but keep the meeting in it: an invalid hierarchy.
        picks = {}
        for record in group.records:
            picks[(record.kind, record.identifier)] = next(
                i for i, option in enumerate(record.options)
                if (option.value["state"] == "deleted") == (record.kind == "folder")
                and option.value.get("folderID", folder) == folder
            )
        return picks, "Recommended: something invalid."

    monkeypatch.setattr(groups, "recommend", bad)
    group, = groups.read_groups(second)
    assert group.recommendation == ()
    assert group.recommendation_reason.startswith("No recommendation")


def test_conflict_differences_never_show_links(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    first, second = tmp_path / "first.db", tmp_path / "second.db"
    for database, config in ((first, "first.json"), (second, "second.json")):
        Library(database).close()
        setup.connect(database, tmp_path / config, shared, setup.inspect(database, shared))
    left, right = Library(first), Library(second)
    try:
        folder = left.add_folder("Work")
        meeting = left.add_meeting("Budget review", "https://zoom.us/j/1?pwd=SECRET", folder)
        service.sync_once(left, shared)
        service.sync_once(right, shared)
        left.edit_meeting(meeting, "Budget review", "https://zoom.us/j/1?pwd=OTHER", folder)
        right.edit_meeting(meeting, "Budget meeting", "https://zoom.us/j/1?pwd=SECRET", None)
        service.sync_once(left, shared)
        service.sync_once(right, shared)
    finally:
        left.close()
        right.close()
    group, = groups.read_groups(second)
    record, = group.records
    assert record.differences == (
        "Name: this PC 'Budget meeting', other device 'Budget review'",
        "Folder: this PC top level, other device 'Work'",
        "Link: different (hidden)",
        "State: same (active)",
    )
    assert [option.label for option in record.options] == [
        "This PC: 'Budget meeting', at the top level",
        "Other device: 'Budget review', in 'Work'",
    ]
    assert group.title == "Meeting 'Budget meeting': edited on both devices"
    visible = repr((group.title, group.recommendation_reason, record.label,
                    record.differences, [option.label for option in record.options]))
    assert "SECRET" not in visible and "zoom" not in visible and "pwd" not in visible
