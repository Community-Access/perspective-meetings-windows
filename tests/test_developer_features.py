import pytest

from perspective_meetings.features import load_developer_features


def test_developer_override_is_explicit_and_optional(tmp_path):
    path = tmp_path / "developer-features.json"
    assert not load_developer_features(tmp_path)
    path.write_text('{"google_integrations": true}', encoding="utf-8")
    assert load_developer_features(tmp_path)
    path.write_text('{"google_integrations": false}', encoding="utf-8")
    assert not load_developer_features(tmp_path)


@pytest.mark.parametrize("contents", ['not json', '{}', '{"google_integrations": "true"}'])
def test_invalid_developer_override_is_reported(tmp_path, contents):
    (tmp_path / "developer-features.json").write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError, match="(?i)developer feature configuration"):
        load_developer_features(tmp_path)
