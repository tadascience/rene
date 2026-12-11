import dataclasses
import json
from pathlib import Path

import pytest

from conftest import TEST_CONFIG
from rene import config, publish
from rene import contributions as contributing
from rene.shell import CommandError

CONFIG = dataclasses.replace(config.parse(TEST_CONFIG), issue_comments=True, create_issues=True)
SHA = "c" * 40
PR = "https://github.com/acme/widget/pull/7"


def raw(**changes):
    data = {
        "kind": "comment", "target": "acme/shi#12", "title": "", "body": "The new API needs `shi::scope`.",
        "status": "established", "reason": "#12 designs that API.", "forbids_ai_contributions": False,
        "policy_evidence": "CONTRIBUTING.md is silent on AI.",
    }  # fmt: skip
    data.update(changes)
    return data


def test_parse():
    [c] = contributing.parse([raw()])
    assert (c.repository, c.number) == ("acme/shi", 12)
    assert c.describe() == "comment on acme/shi#12 (established)"
    [new] = contributing.parse([raw(kind="issue", target="acme/shi", title="Scopes", status="exploratory")])
    assert new.number is None and new.describe() == "new issue in acme/shi: Scopes (exploratory)"


@pytest.mark.parametrize(
    "bad",
    [
        raw(kind="label"),
        raw(target="acme/shi"),
        raw(kind="issue", target="acme/shi#3", title="x"),
        raw(kind="issue", target="acme/shi", title=""),
        raw(body="  "),
        raw(status="certain"),
        raw(forbids_ai_contributions="no"),
    ],
)
def test_parse_refuses(bad):
    with pytest.raises(contributing.Invalid):
        contributing.parse([bad])


def check(items, comments=True, issues=True):
    return contributing.check(
        contributing.parse(items),
        comments=comments,
        issues=issues,
        read={"acme/shi#12"},
        repositories={"acme/widget", "acme/shi"},
    )


def test_check():
    kept, unread, elsewhere, declined, twice = check([
        raw(),
        raw(target="acme/shi#13"),
        raw(kind="issue", target="acme/other", title="x"),
        raw(target="ACME/shi#12", forbids_ai_contributions=True, policy_evidence="No AI, please."),
        raw(),
    ])  # fmt: skip
    assert kept.problem is None
    assert unread.problem == "the session did not read this issue"
    assert elsewhere.problem.startswith("not a repository of this review")
    assert "declines AI contributions" in declined.problem and "No AI, please." in declined.problem
    assert twice.problem == "proposed twice"


def test_check_settings():
    [comment, issue] = check([raw(), raw(kind="issue", target="acme/shi", title="x")], comments=False, issues=False)
    assert "issue_comments" in comment.problem and "create_issues" in issue.problem


RECORD = {
    "pull_request": PR, "head_sha": SHA, "persona_sha": "b" * 40,
    "contributors": [{"agent": "Claude", "provider": "Claude Code", "model": "m"}],
}  # fmt: skip


def test_render():
    [c] = contributing.parse([raw()])
    body = contributing.render_for(c, CONFIG, RECORD, "https://github.com/acme/widget/pull/7#pullrequestreview-1")
    assert body.startswith("The new API needs `shi::scope`.\n\n---\n\n")
    assert "*Established finding*, from [René's review](https://github.com/acme/widget/pull/7#pullrequestreview-1)" in body
    assert "of acme/widget#7 at commit `ccccccc`" in body
    assert "— René ⬢ Co-authored with Claude" in body
    assert body.rstrip().endswith(contributing.marker(PR, SHA))
    assert "from René's review of" in contributing.render_for(c, CONFIG, RECORD, None)


def test_the_token_comments_and_opens_issues_only_if_allowed():
    off = publish.gh_as_reviewer("t", config.parse(TEST_CONFIG))
    for args in (
        ["api", "--method", "POST", "repos/a/b/issues/1/comments", "--input", "x"],
        ["api", "--method", "POST", "repos/a/b/issues", "--input", "x"],
    ):
        with pytest.raises(publish.Refused):
            off(args)
    on = publish.gh_as_reviewer("t", CONFIG)
    for args in (
        ["api", "--method", "PATCH", "repos/a/b/issues/1", "--input", "x"],  # closing, editing
        ["api", "--method", "POST", "repos/a/b/issues/1/labels", "--input", "x"],
        ["api", "--method", "DELETE", "repos/a/b/issues/comments/1"],
    ):
        with pytest.raises(publish.Refused):
            on(args)


class Reader:
    """gh as the user: repositories and existing comments."""

    def __init__(self, existing=(), archived=()):
        self.existing, self.archived = list(existing), archived

    def __call__(self, args, cwd=None):
        path = args[1]
        if path.count("/") == 2:
            return json.dumps({"private": False, "visibility": "public", "archived": path[6:] in self.archived})
        if "/comments" in path or "creator=" in path:
            return json.dumps([self.existing])
        raise AssertionError(args)


class Rene:
    def __init__(self, fail=()):
        self.posted, self.fail = [], fail

    def factory(self):
        return self

    def __call__(self, args, cwd=None):
        if args == ["api", "user"]:
            return json.dumps({"login": "rene-tada"})
        endpoint = args[3]
        if any(f in endpoint for f in self.fail):
            raise CommandError("Server error")
        with open(args[-1]) as f:
            self.posted.append((endpoint, json.load(f)))
        return json.dumps({"html_url": f"https://github.com/{endpoint}/{len(self.posted)}"})


def run_with(tmp_path, items, published=True):
    run = tmp_path / "run"
    run.mkdir()
    record = dict(RECORD, published_url="https://github.com/acme/widget/pull/7#r" if published else None)
    record["published"] = [{"kind": "review", "target": PR, "url": record["published_url"]}]
    (run / "run.json").write_text(json.dumps(record))
    found = contributing.check(
        contributing.parse(items), comments=True, issues=True, read={"acme/shi#12"},
        repositories={"acme/widget", "acme/shi"},
    )  # fmt: skip
    (run / "contributions.json").write_text(json.dumps([c.to_json() for c in found]))
    return run


def test_publish_contributions(tmp_path):
    run = run_with(tmp_path, [raw(), raw(kind="issue", target="acme/shi", title="Scopes"), raw(target="acme/shi#99")])
    rene = Rene()
    assert list(publish.offered(run)) == [1, 2]  # the unread target is not offered
    results = publish.publish_contributions(run, Reader(), rene.factory, CONFIG, {1, 2, 3})
    assert [why for _, why in results] == [None, None]
    (comment_at, comment), (issue_at, issue) = rene.posted
    assert comment_at == "repos/acme/shi/issues/12/comments" and "— René ⬢ Co-authored with Claude" in comment["body"]
    assert "[René's review](https://github.com/acme/widget/pull/7#r)" in comment["body"]
    assert issue_at == "repos/acme/shi/issues" and issue["title"] == "Scopes"
    record = json.loads((run / "run.json").read_text())
    assert [p["kind"] for p in record["published"]] == ["review", "comment", "issue"]
    assert publish.offered(run) == {}
    # Nothing is left: a second run posts nothing.
    assert publish.publish_contributions(run, Reader(), rene.factory, CONFIG, {1, 2}) == []


def test_only_chosen_contributions_are_posted(tmp_path):
    run = run_with(tmp_path, [raw(), raw(kind="issue", target="acme/shi", title="Scopes")])
    rene = Rene()
    assert publish.publish_contributions(run, Reader(), rene.factory, CONFIG, set()) == []
    [(c, why)] = publish.publish_contributions(run, Reader(), rene.factory, CONFIG, {2})
    assert why is None and c.kind == "issue" and len(rene.posted) == 1
    assert list(publish.offered(run)) == [1]


def test_failed_contributions_stay_pending(tmp_path):
    run = run_with(tmp_path, [raw(), raw(kind="issue", target="acme/shi", title="Scopes")])
    rene = Rene(fail=("/comments",))
    results = publish.publish_contributions(run, Reader(), rene.factory, CONFIG, {1, 2})
    assert "Server error" in results[0][1] and results[1][1] is None
    assert [c.kind for c in publish.offered(run).values()] == ["comment"]
    results = publish.publish_contributions(run, Reader(), Rene().factory, CONFIG, {1})
    assert [why for _, why in results] == [None]


def test_already_posted_is_not_posted_again(tmp_path):
    run = run_with(tmp_path, [raw()])
    mark = contributing.marker(PR, SHA)
    existing = [{"user": {"login": "rene-tada"}, "body": f"earlier\n{mark}", "html_url": "https://x/1"}]
    rene = Rene()
    [(c, why)] = publish.publish_contributions(run, Reader(existing), rene.factory, CONFIG, {1})
    assert why is None and c.url == "https://x/1" and rene.posted == []


def test_archived_target_is_not_posted(tmp_path):
    run = run_with(tmp_path, [raw()])
    [(c, why)] = publish.publish_contributions(run, Reader(archived=("acme/shi",)), Rene().factory, CONFIG, {1})
    assert "archived" in why


def test_nothing_before_the_review_is_published(tmp_path):
    run = run_with(tmp_path, [raw()], published=False)
    assert publish.publish_contributions(run, Reader(), Rene().factory, CONFIG, {1}) == []


class Env:
    """Just what `cli.choose` needs."""

    def __init__(self, answers=None):
        from rene.terminal import Style

        self.config, self.style, self.messages = CONFIG, Style(), []
        self.out = self.err = self.messages.append
        self.ask = (lambda question: answers.pop(0)) if answers is not None else None


def offers():
    return dict(enumerate(contributing.parse([raw(), raw(kind="issue", target="acme/shi", title="Scopes")]), start=1))


def test_choose():
    from rene import cli

    assert cli.choose(offers(), "2", None, RECORD, Env()) == {2}
    assert cli.choose(offers(), "all", None, RECORD, Env()) == {1, 2}
    env = Env()
    assert cli.choose(offers(), "1,7", None, RECORD, env) is None
    assert "no suggestion 7 to post (available: 1, 2)" in "\n".join(env.messages)
    # In a terminal, one question each, no by default.
    env = Env(answers=["", "y"])
    assert cli.choose(offers(), None, None, RECORD, env) == {2}
    assert any("— René ⬢ Co-authored with Claude" in m for m in env.messages)
    # Nobody to ask: nothing is posted.
    env = Env()
    assert cli.choose(offers(), None, Path("/run"), RECORD, env) == set()
    assert any("1. comment on acme/shi#12" in m for m in env.messages)
