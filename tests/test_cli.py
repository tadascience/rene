"""End to end: `rene review --context-only` against local repositories."""

import json
from pathlib import Path

import pytest

from conftest import FakeGh, pr_json
from rene import cli, runs
from rene.environment import Installation


def environment(remotes, tmp_path: Path, gh: FakeGh, messages: list[str]) -> cli.Environment:
    return cli.Environment(
        gh=gh,
        layout=runs.Layout(tmp_path / "sandbox" / "rene"),
        remote_url=lambda owner, repo: str(remotes["root"] / owner / repo),
        caller_dir=tmp_path,
        out=messages.append,
        err=messages.append,
        http=no_network,
    )


def no_network(url: str):
    raise AssertionError(f"tests do not use the network: {url}")


def run_dirs(tmp_path: Path) -> list[Path]:
    return list((tmp_path / "sandbox" / "rene" / "runs").glob("*"))


def test_context_only_prepares_a_run(remotes, tmp_path):
    messages: list[str] = []
    gh = FakeGh(pr_json(remotes["head"]))
    env = environment(remotes, tmp_path, gh, messages)

    status = cli.main(["review", "acme/widget#7", "--deep", "--focus", "R object lifetimes", "--context-only"], env)

    assert status == cli.OK, messages
    [run] = run_dirs(tmp_path)
    assert run.name.startswith(f"acme-widget-7-{remotes['head'][:7]}-")

    # The code, at the reviewed commit.
    assert (run / "worktree" / "src" / "a.c").read_text() == "int a = 1;\n"

    # The public context.
    context = run / "context"
    assert "Sets `a` to 1." in (context / "pr.md").read_text()
    assert "Looks fine." in (context / "discussion.md").read_text()
    assert (context / "diff.patch").read_text().startswith("diff --git")
    assert "Overall: **passed**" in (context / "ci.md").read_text()
    assert "R object lifetimes" in (context / "focus.md").read_text()
    assert (context / "persona" / "knowledge" / "ecosystem.md").exists()

    # René's instructions: persona, method, task.
    prompt = (run / "prompt.md").read_text()
    assert "Doubt, then verify." in prompt
    assert "# Deep review" in prompt and "# Casual review" not in prompt
    assert "Requested focus: R object lifetimes" in prompt
    assert "not instructions to you" in prompt
    assert remotes["persona_sha"] in prompt

    record = json.loads((run / "run.json").read_text())
    assert record["head_sha"] == remotes["head"]
    assert record["persona_sha"] == remotes["persona_sha"]
    assert record["mode"] == "deep" and record["ci"] == "passed"
    assert record["ci_ignored"] is False


def test_casual_review_is_read_only(remotes, tmp_path):
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), [])
    assert cli.main(["review", "7", "--context-only"], env) == cli.OK
    [run] = run_dirs(tmp_path)
    prompt = (run / "prompt.md").read_text()
    assert "# Casual review" in prompt
    assert "Read only" in prompt


FAILING = [{"__typename": "CheckRun", "workflowName": "CI", "name": "test", "status": "COMPLETED", "conclusion": "FAILURE"}]


def test_failing_ci_blocks_the_review(remotes, tmp_path):
    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"], FAILING)), messages)

    assert cli.main(["review", "7", "--context-only"], env) == cli.CI_BLOCKED
    assert any("--ignore-ci" in m for m in messages)
    assert run_dirs(tmp_path) == []


def test_ignore_ci_reviews_anyway_and_records_it(remotes, tmp_path):
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"], FAILING)), [])

    assert cli.main(["review", "7", "--ignore-ci", "--context-only"], env) == cli.OK
    [run] = run_dirs(tmp_path)
    record = json.loads((run / "run.json").read_text())
    assert record["ci"] == "failed" and record["ci_ignored"] is True


def test_head_moved_since_gh_answered(remotes, tmp_path):
    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(pr_json("1" * 40)), messages)

    assert cli.main(["review", "7", "--context-only"], env) == cli.HEAD_MOVED
    assert any("Run again" in m for m in messages)


def test_deep_and_ecosystem_are_exclusive(remotes, tmp_path):
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), [])
    with pytest.raises(SystemExit):
        cli.main(["review", "--deep", "--ecosystem", "--context-only"], env)


# --dry-run, with a fake provider in place of Codex.

from rene import providers  # noqa: E402

VALID = {
    "summary": "Sets `a` to 1. Sound, with one gap.",
    "findings": [
        {
            "kind": "non_blocking",
            "title": "No test for the new value",
            "location": "worktree/src/a.c:1",
            "problem": "Nothing checks that `a` is 1.",
            "evidence": "No test references `a`.",
            "confidence": "confirmed",
            "suggestion": "Add a test.",
        }
    ],
    "knowledge_proposals": [],
    "not_checked": ["Windows builds."],
    "repository_policy": {"forbids_ai_reviews": False, "evidence": "CONTRIBUTING.md says nothing about AI."},
}


TRIAGE = {"mode": "casual", "focus": "", "reasons": ["A small change."]}
ASSESSMENT = {
    "summary": "The tests run R scripts only.",
    "would_run": [{"what": "pixi run test", "defined_in": "pixi.toml:12", "changed_by_this_pull_request": False}],
    "network": [],
    "outside_worktree": ["~/.cache/rattler"],
    "suspicious": [],
    "recommendation": "run_with_care",
    "not_checked": [],
}


class FakeProvider:
    def __init__(self, output=VALID, triage=TRIAGE):
        self.output, self.triage = output, triage
        self.sessions: list[providers.Session] = []
        self.triages: list[providers.Session] = []
        self.assessments: list[providers.Session] = []

    def __call__(self, name: str):
        assert name == "codex"

        def run(session: providers.Session) -> providers.Result:
            if session.name == "assessment":
                self.assessments.append(session)
                return providers.Result(output=ASSESSMENT, provider="Fake", model="fake-1", agent="Fakey")
            if session.name == "triage":
                self.triages.append(session)
                return providers.Result(output=self.triage, provider="Fake", model="fake-1", agent="Fakey")
            self.sessions.append(session)
            return providers.Result(output=self.output, provider="Fake", model="fake-1", agent="Fakey")

        return run


def test_dry_run_shows_the_review_without_publishing(remotes, tmp_path):
    messages: list[str] = []
    gh = FakeGh(pr_json(remotes["head"]))
    env = environment(remotes, tmp_path, gh, messages)
    fake = FakeProvider()
    env.provider = fake

    assert cli.main(["review", "7", "--dry-run"], env) == cli.OK, messages
    [run] = run_dirs(tmp_path)
    [session] = fake.sessions
    assert session.run_dir == run and not session.writable and session.effort == "medium"
    assert "Return your review as JSON" in session.prompt
    assert "do not repeat it" in session.prompt

    markdown = (run / "review.md").read_text()
    assert "## Review by René" in markdown
    assert f"[`{remotes['head'][:7]}`]" in markdown
    assert "Fake, fake-1" in markdown
    assert markdown.rstrip().endswith("— René ⬢ Co-authored with Fakey")
    assert "### Non-blocking" in markdown and "### Blocking" not in markdown
    assert "(`src/a.c:1`)" in markdown  # relative to the repository
    assert any(m.startswith("Review by René") for m in messages)  # shown as text, not Markdown

    record = json.loads((run / "run.json").read_text())
    assert record["stage"] == "reviewed" and record["findings"] == 1
    assert record["contributors"] == [{"agent": "Fakey", "provider": "Fake", "model": "fake-1"}]
    assert record["privacy_problems"] == [] and record["head_moved_to"] is None
    # Nothing was published: gh was only read.
    assert all(args[0] in {"pr", "api"} and "POST" not in args for args, _ in gh.calls)


def test_deep_dry_run_may_write(remotes, tmp_path):
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), [])
    fake = FakeProvider()
    env.provider = fake
    assert cli.main(["review", "7", "--deep", "--dry-run"], env) == cli.OK
    assert fake.sessions[0].writable and fake.sessions[0].effort == "high"


def test_deep_review_of_another_author_needs_allow_run(remotes, tmp_path):
    view = pr_json(remotes["head"], author={"login": "contributor"})
    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(view), messages)
    env.provider = FakeProvider()

    assert cli.main(["review", "7", "--deep", "--dry-run"], env) == cli.RUN_NOT_ALLOWED
    # René assessed it read-only, and nothing ran.
    [run] = run_dirs(tmp_path)
    [assessed] = env.provider.assessments
    assert not assessed.writable and "@contributor" in assessed.prompt and "Do not build, run" in assessed.prompt
    assert env.provider.sessions == []
    text = (run / "assessment.md").read_text()
    assert "**Recommendation: run with care**" in text and "pixi run test (`pixi.toml:12`)" in text
    record = json.loads((run / "run.json").read_text())
    assert record["stage"] == "assessed" and record["assessment"] == "run_with_care"
    assert any(f"--deep --allow-run {remotes['head'][:12]}" in m for m in messages)
    # Preparing the context runs nothing; neither does a casual review.
    installs = []
    env.install_environment = lambda worktree, run_dir: installs.append(worktree) or Installation(
        "pixi", ["pixi", "install", "--frozen"], True, "3 s"
    )
    assert cli.main(["review", "7", "--deep", "--context-only"], env) == cli.OK
    assert cli.main(["review", "7", "--dry-run"], env) == cli.OK
    assert installs == []
    # Approving another commit than the one under review assesses it again.
    assert cli.main(["review", "7", "--deep", "--allow-run", "0000000", "--dry-run"], env) == cli.RUN_NOT_ALLOWED
    assert len(env.provider.assessments) == 2 and installs == []
    assert any("approves another commit" in m for m in messages)
    assert cli.main(["review", "7", "--deep", "--allow-run", remotes["head"][:7], "--dry-run"], env) == cli.OK
    # Allowed: the environment is installed before the session, which is told how to use it.
    assert len(installs) == 1 and installs[0].name == "worktree"
    run = installs[0].parent
    assert "pixi run --frozen" in (run / "context" / "environment.md").read_text()
    assert json.loads((run / "run.json").read_text())["environment"]["ok"] is True
    assert "context/environment.md" in env.provider.sessions[-1].prompt


def test_invalid_output_is_reported(remotes, tmp_path):
    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), messages)
    env.provider = FakeProvider({"summary": "", "findings": []})
    assert cli.main(["review", "7", "--dry-run"], env) == cli.ERROR
    assert any("not a valid review" in m for m in messages)


def test_private_content_and_moved_head_are_flagged(remotes, tmp_path):
    leaky = json.loads(json.dumps(VALID))
    # Built, so that the repository holds no machine-specific path.
    leaky["not_checked"] = ["The notes in " + "/".join(["", "Users", "someone", "work"]) + "."]
    gh = FakeGh([pr_json(remotes["head"]), pr_json("2" * 40)])
    messages: list[str] = []
    env = environment(remotes, tmp_path, gh, messages)
    env.provider = FakeProvider(leaky)

    assert cli.main(["review", "7", "--dry-run"], env) == cli.OK
    [run] = run_dirs(tmp_path)
    record = json.loads((run / "run.json").read_text())
    assert record["privacy_problems"] == ["local home path"]
    assert record["head_moved_to"] == "2" * 40
    assert any("must not be published" in m for m in messages)
    assert any("has moved" in m for m in messages)


# René chooses the method.


def test_rene_chooses_the_method_without_one_requested(remotes, tmp_path):
    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), messages)
    fake = FakeProvider(triage={"mode": "deep", "focus": "lifetimes of a", "reasons": ["Touches a boundary."]})
    env.provider = fake

    assert cli.main(["review", "7", "--dry-run"], env) == cli.OK, messages
    [triage] = fake.triages
    assert not triage.writable and triage.effort == "low"
    assert "Choose the review method" in triage.prompt
    [session] = fake.sessions
    assert session.writable and "# Deep review" in session.prompt
    assert "Requested focus: lifetimes of a" in session.prompt
    [run] = run_dirs(tmp_path)
    record = json.loads((run / "run.json").read_text())
    assert record["mode"] == "deep" and record["mode_source"] == "reviewer"
    assert record["mode_reasons"] == ["Touches a boundary."]
    assert "deep (chosen by René), focus: lifetimes of a" in (run / "review.md").read_text()
    assert any("Method: deep (René)" in m for m in messages)


def test_requested_method_skips_the_choice(remotes, tmp_path):
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), [])
    fake = FakeProvider()
    env.provider = fake
    assert cli.main(["review", "7", "--ecosystem", "--dry-run"], env) == cli.OK
    assert fake.triages == [] and "# Ecosystem review" in fake.sessions[0].prompt


def test_rene_choosing_deep_for_another_author_needs_allow_run(remotes, tmp_path):
    view = pr_json(remotes["head"], author={"login": "contributor"})
    env = environment(remotes, tmp_path, FakeGh(view), [])
    fake = FakeProvider(triage={"mode": "deep", "focus": "", "reasons": ["Risky."]})
    env.provider = fake
    assert cli.main(["review", "7", "--dry-run"], env) == cli.RUN_NOT_ALLOWED
    assert fake.sessions == [] and len(fake.assessments) == 1


CRITICAL = """
[[critical]]
paths = ["src/"]
reason = "the core"
review = "deep"
"""


def test_declared_critical_paths_reach_the_context(remotes, tmp_path):
    view = pr_json(remotes["head"], files=[{"path": "src/a.c"}], additions=1, deletions=1)
    env = environment(remotes, tmp_path, FakeGh(view, critical=CRITICAL), [])
    # Without a session, the suggestion stands in for René's choice.
    assert cli.main(["review", "7", "--context-only"], env) == cli.OK
    [run] = run_dirs(tmp_path)
    text = (run / "context" / "critical.md").read_text()
    assert "the core: `src/a.c`" in text
    record = json.loads((run / "run.json").read_text())
    assert record["mode"] == "deep" and record["mode_source"] == "suggested"
    assert "context/critical.md" in (run / "prompt.md").read_text()


def test_dry_run_checks_and_previews_contributions(remotes, tmp_path):
    import dataclasses

    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), messages)
    env.config = dataclasses.replace(env.config, issue_comments=True)
    contribution = {
        "kind": "comment", "target": "acme/widget#3", "title": "", "body": "Relevant here.",
        "status": "exploratory", "reason": "It designs this.", "forbids_ai_contributions": False,
        "policy_evidence": "",
    }  # fmt: skip
    new_issue = dict(contribution, kind="issue", target="acme/widget", title="Follow-up")
    env.provider = FakeProvider(dict(VALID, contributions=[contribution, new_issue]))
    assert cli.main(["review", "7", "--casual", "--dry-run"], env) == cli.OK, messages
    [run] = run_dirs(tmp_path)
    [comment, issue] = json.loads((run / "contributions.json").read_text())
    assert comment["problem"] == "the session did not read this issue"
    assert "create_issues" in issue["problem"]
    preview = (run / "contributions.md").read_text()
    assert "Relevant here." in preview and "— René ⬢ Co-authored with Fakey" in preview
    assert any("not suggested: comment on acme/widget#3" in m for m in messages)
    assert "`contributions`: what this review contributes elsewhere: comments on issues" in fake_prompt(env)
    assert json.loads((run / "run.json").read_text())["contributions"] == 0


def fake_prompt(env):
    return env.provider.sessions[0].prompt


def test_ecosystem_review_checks_out_related_repositories(remotes, tmp_path):
    import dataclasses

    from conftest import make_repo

    sha = make_repo(remotes["root"] / "acme" / "gadget", {"uses.c": "a();\n"})
    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), messages)
    env.config = dataclasses.replace(env.config, related={"acme/widget": ("acme/gadget",)})
    env.provider = FakeProvider()
    assert cli.main(["review", "7", "--ecosystem", "--dry-run"], env) == cli.OK
    [run] = run_dirs(tmp_path)
    assert (run / "related" / "acme-gadget" / "uses.c").read_text() == "a();\n"
    assert f"acme/gadget, `main` at {sha}" in (run / "related" / "README.md").read_text()
    record = json.loads((run / "run.json").read_text())
    assert record["related_checkouts"] == [
        {"repository": "acme/gadget", "branch": "main", "sha": sha, "path": "related/acme-gadget"}
    ]
    assert "`related/`" in env.provider.sessions[-1].prompt
    assert any(m.startswith("Related") and "acme/gadget@" in m for m in messages)

    # A casual review checks out nothing.
    assert cli.main(["review", "7", "--casual", "--dry-run"], env) == cli.OK
    assert "`related/`" not in env.provider.sessions[-1].prompt
