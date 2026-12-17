"""Joint reviews: `rene review A --with B`, one change across repositories."""

import json

import pytest

from conftest import TEST_CONFIG, FakeGh, git, make_repo, pr_json
from rene import cli, config, github, issues, joint, publish
from test_cli import VALID, FakeProvider, environment, run_dirs
from test_publish import FakeRene

CONFIG = config.parse(TEST_CONFIG)
GADGET = "https://github.com/acme/gadget/pull/3"


@pytest.fixture
def gadget(remotes):
    """acme/gadget, with pull request 3: the other side of acme/widget#7."""
    path = remotes["root"] / "acme" / "gadget"
    make_repo(path, {"README.md": "# Gadget\n", "R/g.R": "g <- function() NULL\n"})
    git(path, "switch", "--quiet", "-c", "wrap")
    (path / "R" / "g.R").write_text("g <- function() a()\n")
    git(path, "commit", "--quiet", "-am", "Wrap a")
    head = git(path, "rev-parse", "HEAD")
    git(path, "update-ref", "refs/pull/3/head", head)
    return head


def gadget_json(head: str, **overrides) -> str:
    return pr_json(
        head,
        number=3,
        url=GADGET,
        title="Wrap a",
        headRefName="wrap",
        **{"body": "The wrapper of the change in widget.", **overrides},
    )


def joint_gh(remotes, gadget, **gadget_overrides) -> FakeGh:
    return FakeGh(pr_json(remotes["head"]), others={GADGET: gadget_json(gadget, **gadget_overrides)})


def test_context_holds_the_joint_pull_request(remotes, gadget, tmp_path):
    messages: list[str] = []
    env = environment(remotes, tmp_path, joint_gh(remotes, gadget), messages)

    assert cli.main(["review", "7", "--with", "acme/gadget#3", "--casual", "--context-only"], env) == cli.OK, messages
    [run] = run_dirs(tmp_path)

    # Its code at its head commit, and its context, as for the reviewed one.
    assert (run / "joint" / "acme-gadget-3" / "R" / "g.R").read_text() == "g <- function() a()\n"
    context = run / "context" / "joint" / "acme-gadget-3"
    assert "The wrapper of the change in widget." in (context / "pr.md").read_text()
    assert (context / "diff.patch").exists() and (context / "ci.md").exists()
    assert "`joint/acme-gadget-3/`" in (run / "context" / "joint" / "README.md").read_text()
    assert (run / "context" / "policies" / "joint" / "acme-gadget").is_dir()

    prompt = (run / "prompt.md").read_text()
    assert f"jointly with {GADGET}" in prompt
    assert "contract between them" in prompt
    assert "`acme/gadget#3:src/x.cpp:42`" in prompt
    assert "`context/policies/joint/`" in prompt

    record = json.loads((run / "run.json").read_text())
    [entry] = record["joint"]
    assert entry["repository"] == "acme/gadget" and entry["head_sha"] == gadget and entry["path"] == "joint/acme-gadget-3"
    assert any("Jointly with" in m and "acme/gadget#3" in m for m in messages)


def test_its_issues_are_read_but_not_itself():
    widget = github.parse_pull_request(json.loads(pr_json("0" * 40, body="See acme/gadget#3.")))
    gadget = github.parse_pull_request(json.loads(gadget_json("1" * 40, body="Wraps acme/widget#7. Closes #1.")))
    found = issues.collect(widget, [], [], [gadget])
    assert issues.Ref("acme", "gadget", 1) in found
    assert found[issues.Ref("acme", "gadget", 1)] == ["referred to by acme/gadget#3, reviewed jointly"]
    assert issues.Ref("acme", "gadget", 3) not in found
    assert issues.Ref("acme", "widget", 7) not in found


def test_findings_name_the_joint_pull_request(remotes, gadget, tmp_path):
    output = json.loads(json.dumps(VALID))
    output["findings"].append(dict(output["findings"][0], title="The wrapper", location="joint/acme-gadget-3/R/g.R:1"))
    messages: list[str] = []
    env = environment(remotes, tmp_path, joint_gh(remotes, gadget), messages)
    env.provider = FakeProvider(output)

    assert cli.main(["review", "7", "--with", GADGET, "--casual", "--dry-run"], env) == cli.OK, messages
    [run] = run_dirs(tmp_path)
    markdown = (run / "review.md").read_text()
    assert "(`acme/gadget#3:R/g.R:1`)" in markdown and "(`src/a.c:1`)" in markdown
    assert f"| Jointly with | [acme/gadget#3]({GADGET}) at [`{gadget[:7]}`]" in markdown
    record = json.loads((run / "run.json").read_text())
    assert record["joint_findings"] == {"acme/gadget#3": 1}


def test_failing_ci_of_a_joint_pull_request_blocks(remotes, gadget, tmp_path):
    failing = [{"__typename": "CheckRun", "workflowName": "CI", "name": "test", "status": "COMPLETED", "conclusion": "FAILURE"}]
    messages: list[str] = []
    env = environment(remotes, tmp_path, joint_gh(remotes, gadget, statusCheckRollup=failing), messages)

    assert cli.main(["review", "7", "--with", GADGET, "--context-only"], env) == cli.CI_BLOCKED
    assert any("CI of acme/gadget#3" in m for m in messages)
    assert run_dirs(tmp_path) == []


@pytest.mark.parametrize("target", ["3", "acme/widget#7"])
def test_with_needs_another_pull_request_by_full_name(remotes, gadget, tmp_path, target):
    env = environment(remotes, tmp_path, joint_gh(remotes, gadget), [])
    assert cli.main(["review", "7", "--with", target, "--context-only"], env) == cli.USAGE
    assert run_dirs(tmp_path) == []


def test_deep_joint_review_runs_only_trusted_code(remotes, gadget, tmp_path):
    messages: list[str] = []
    env = environment(remotes, tmp_path, joint_gh(remotes, gadget, author={"login": "contributor"}), messages)
    env.provider = FakeProvider()

    assert cli.main(["review", "7", "--with", GADGET, "--deep", "--dry-run"], env) == cli.USAGE
    assert env.provider.sessions == []
    assert any("acme/gadget#3 is by @contributor" in m for m in messages)


def dry_run(remotes, gadget, tmp_path):
    output = json.loads(json.dumps(VALID))
    output["findings"].append(dict(output["findings"][0], location="joint/acme-gadget-3/R/g.R:1"))
    env = environment(remotes, tmp_path, joint_gh(remotes, gadget), [])
    env.provider = FakeProvider(output)
    assert cli.main(["review", "7", "--with", GADGET, "--casual", "--dry-run"], env) == cli.OK
    [run] = run_dirs(tmp_path)
    return run, env


def test_publish_links_the_joint_pull_request_to_the_review(remotes, gadget, tmp_path):
    run, env = dry_run(remotes, gadget, tmp_path)
    rene = FakeRene()
    env.reviewer_gh = rene.factory
    messages: list[str] = []
    env.out = env.err = messages.append

    assert cli.publish_run(run, env) == cli.OK, messages
    posts = [c for c in rene.calls if c[:3] == ["api", "--method", "POST"]]
    assert [c[3] for c in posts] == ["repos/acme/widget/pulls/7/reviews", "repos/acme/gadget/pulls/3/reviews"]
    notice = json.loads((run / "publication-acme-gadget-3.json").read_text())
    assert notice["event"] == "COMMENT" and notice["commit_id"] == gadget
    assert "jointly with acme/widget#7" in notice["body"]
    assert "pullrequestreview-99" in notice["body"]  # the link to the review
    assert "One of its findings is about this pull request." in notice["body"]
    assert notice["body"].rstrip().endswith("— René ⬢ Co-authored with Fakey")

    record = json.loads((run / "run.json").read_text())
    assert record["joint"][0]["published_url"]
    assert [p["kind"] for p in record["published"]] == ["review", "joint_review"]
    # Nothing is posted twice.
    assert cli.publish_run(run, env) == cli.NOT_PUBLISHED  # already published
    assert len([c for c in rene.calls if c[:3] == ["api", "--method", "POST"]]) == 2


def test_a_moved_joint_pull_request_gets_its_notice_later(remotes, gadget, tmp_path):
    run, env = dry_run(remotes, gadget, tmp_path)
    rene = FakeRene()
    env.reviewer_gh = rene.factory
    messages: list[str] = []
    env.out = env.err = messages.append
    env.gh.others[GADGET] = [gadget_json("2" * 40)]

    assert cli.publish_run(run, env) == cli.NOT_PUBLISHED
    assert any("the notice on acme/gadget#3: it moved to 2222222" in m for m in messages)
    record = json.loads((run / "run.json").read_text())
    assert record["published_url"] and not record["joint"][0]["published_url"]

    # Back at the reviewed commit (a rebase undone, say): posted, the review not again.
    env.gh.others[GADGET] = [gadget_json(gadget)]
    assert cli.publish_run(run, env) == cli.OK, messages
    posts = [c[3] for c in rene.calls if c[:3] == ["api", "--method", "POST"]]
    assert posts == ["repos/acme/widget/pulls/7/reviews", "repos/acme/gadget/pulls/3/reviews"]


def test_notice_counts_findings():
    j = joint.Joint("acme/gadget", 3, GADGET, "Wrap a", "1" * 40, "someone", "passed", "joint/acme-gadget-3")
    url = "https://github.com/acme/widget/pull/7#pullrequestreview-1"
    assert "None of its findings" in joint.notice(j, "acme/widget#7", url, 0, (), CONFIG, "f" * 40)
    assert "2 of its findings are" in joint.notice(j, "acme/widget#7", url, 2, (), CONFIG, "f" * 40)
    assert joint.concerns("acme/gadget#3:R/g.R:1", j) and not joint.concerns("R/g.R:1", j)


def test_suggests_a_joint_review(remotes, tmp_path):
    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), messages)
    pr = github.parse_pull_request(json.loads(pr_json(remotes["head"])))
    behind = issues.Gathered(
        issues=[
            issues.Issue(issues.Ref("acme", "gadget", 3), ["referred to by the description"], state="open", is_pull_request=True),
            issues.Issue(issues.Ref("acme", "gadget", 4), ["referred to by the description"], state="closed", is_pull_request=True),
            issues.Issue(issues.Ref("acme", "widget", 5), ["referred to by the description"], state="open", is_pull_request=True),
        ]
    )
    args = cli.parser().parse_args(["review", "7"])
    cli._suggest_joint(pr, behind, args, env)
    [note] = messages
    assert "rene review acme/widget#7 --with acme/gadget#3" in note and "#4" not in note and "#5" not in note

    messages.clear()
    cli._suggest_joint(pr, behind, cli.parser().parse_args(["review", "7", "--with", GADGET]), env)
    assert messages == []
