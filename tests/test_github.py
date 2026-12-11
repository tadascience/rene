import json

import pytest

from conftest import FIXTURES, FakeGh
from rene import github


def test_normalize_target():
    assert github.normalize_target(None) is None
    assert github.normalize_target("42") == "42"
    url = "https://github.com/tadascience/shi/pull/42"
    assert github.normalize_target(url) == url
    assert github.normalize_target("tadascience/shi#42") == url


def test_parse_pull_request():
    pr = github.parse_pull_request(json.loads((FIXTURES / "pr.json").read_text()))
    assert (pr.owner, pr.repo, pr.number) == ("acme", "widget", 7)
    assert pr.slug == "acme/widget"
    assert pr.author == "romainfrancois"
    assert pr.head_ref == "feature" and pr.base_ref == "main"
    assert len(pr.checks) == 2 and len(pr.comments) == 1


def test_parse_rejects_non_pull_request_urls():
    data = json.loads((FIXTURES / "pr.json").read_text())
    data["url"] = "https://github.com/acme/widget/issues/7"
    with pytest.raises(ValueError):
        github.parse_pull_request(data)


def test_view_without_target_asks_gh_about_the_current_branch(tmp_path):
    gh = FakeGh((FIXTURES / "pr.json").read_text())
    github.view_pull_request(None, tmp_path, gh)
    args, cwd = gh.calls[0]
    assert args[:2] == ["pr", "view"] and args[2] == "--json"
    assert cwd == tmp_path


def test_view_with_short_reference_passes_a_url(tmp_path):
    gh = FakeGh((FIXTURES / "pr.json").read_text())
    github.view_pull_request("acme/widget#7", tmp_path, gh)
    assert gh.calls[0][0][2] == "https://github.com/acme/widget/pull/7"


def test_review_comments_flattens_pages():
    pr = github.parse_pull_request(json.loads((FIXTURES / "pr.json").read_text()))
    gh = FakeGh("", inline=json.dumps([[{"id": 1}], [{"id": 2}]]))
    assert [c["id"] for c in github.review_comments(pr, gh)] == [1, 2]
