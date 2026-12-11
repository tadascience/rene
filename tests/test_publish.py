import dataclasses
import json

import pytest

from conftest import TEST_CONFIG, FakeGh, pr_json
from rene import cli, config, publish, runs
from test_cli import FakeProvider, environment, run_dirs

CONFIG = config.parse(TEST_CONFIG)


class FakeRene:
    """gh as René: answers who René is, and records the review posted."""

    def __init__(self, login="rene-tada", scopes="public_repo", repos=()):
        self.login, self.scopes, self.repos = login, scopes, repos
        self.calls: list[list[str]] = []
        self.created = 0
        self.posted: dict | None = None

    def factory(self):
        self.created += 1
        return self

    def __call__(self, args, cwd=None):
        self.calls.append(args)
        if args == ["api", "user"]:
            return json.dumps({"login": self.login})
        if args == ["api", "--include", "user"]:
            return f"HTTP/2.0 200 OK\nX-Oauth-Scopes: {self.scopes}\n\n" + json.dumps({"login": self.login})
        if args == ["api", "--paginate", "--slurp", "user/repos?per_page=100"]:
            return json.dumps([[{"full_name": name, "permissions": {"push": push}} for name, push in self.repos]])
        if args[:3] == ["api", "--method", "POST"]:
            with open(args[args.index("--input") + 1]) as f:
                self.posted = json.load(f)
            return json.dumps({"id": 99, "html_url": "https://github.com/acme/widget/pull/7#pullrequestreview-99"})
        raise AssertionError(args)


def dry_run(remotes, tmp_path, view=None):
    """A reviewed, unpublished run of acme/widget#7."""
    env = environment(remotes, tmp_path, FakeGh(view or pr_json(remotes["head"])), [])
    env.provider = FakeProvider()
    assert cli.main(["review", "7", "--casual", "--dry-run"], env) == cli.OK
    [run] = run_dirs(tmp_path)
    return run


def test_publish_posts_a_comment_on_the_reviewed_commit(remotes, tmp_path):
    run = dry_run(remotes, tmp_path)
    rene = FakeRene()
    url = publish.publish(run, FakeGh(pr_json(remotes["head"])), rene.factory, CONFIG)

    assert url.endswith("#pullrequestreview-99")
    assert rene.posted["event"] == "COMMENT"
    assert rene.posted["commit_id"] == remotes["head"]
    assert rene.posted["body"] == (run / "review.md").read_text()
    assert ["api", "--method", "POST", "repos/acme/widget/pulls/7/reviews", "--input", str(run / "publication.json")] in rene.calls
    record = json.loads((run / "run.json").read_text())
    assert record["stage"] == "published" and record["published_url"] == url

    with pytest.raises(publish.Refused, match="already published"):
        publish.publish(run, FakeGh(pr_json(remotes["head"])), rene.factory, CONFIG)


@pytest.mark.parametrize(
    "repository, reason",
    [
        ({"private": True, "visibility": "private"}, "not public"),
        ({"private": False, "visibility": "internal"}, "not public"),
        ({"private": False, "visibility": "public", "archived": True}, "archived"),
    ],
)
def test_only_public_active_repositories(remotes, tmp_path, repository, reason):
    run = dry_run(remotes, tmp_path)
    rene = FakeRene()
    with pytest.raises(publish.Refused, match=reason):
        publish.publish(run, FakeGh(pr_json(remotes["head"]), repository=repository), rene.factory, CONFIG)
    assert rene.created == 0  # René's token was not even read


def test_repository_declining_ai_reviews(remotes, tmp_path):
    from test_cli import VALID

    output = json.loads(json.dumps(VALID))
    output["repository_policy"] = {"forbids_ai_reviews": True, "evidence": "CONTRIBUTING.md: no AI-generated reviews."}
    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), messages)
    env.provider = FakeProvider(output)
    assert cli.main(["review", "7", "--casual", "--dry-run"], env) == cli.OK
    assert any("declines AI reviews" in m for m in messages)
    [run] = run_dirs(tmp_path)
    rene = FakeRene()
    with pytest.raises(publish.Refused, match="no AI-generated reviews"):
        publish.publish(run, FakeGh(pr_json(remotes["head"])), rene.factory, CONFIG)
    assert rene.created == 0


def test_moved_head_is_refused_before_reading_the_token(remotes, tmp_path):
    run = dry_run(remotes, tmp_path)
    rene = FakeRene()
    with pytest.raises(publish.Refused, match="moved"):
        publish.publish(run, FakeGh(pr_json("3" * 40)), rene.factory, CONFIG)
    assert rene.created == 0


def test_closed_pull_request_is_refused(remotes, tmp_path):
    run = dry_run(remotes, tmp_path)
    with pytest.raises(publish.Refused, match="merged"):
        publish.publish(run, FakeGh(pr_json(remotes["head"], state="MERGED")), FakeRene().factory, CONFIG)


def test_private_content_is_refused(remotes, tmp_path):
    run = dry_run(remotes, tmp_path)
    (run / "review.md").write_text("See acme/secret for details.\n")
    with pytest.raises(publish.Refused, match="forbidden pattern"):
        publish.publish(run, FakeGh(pr_json(remotes["head"])), FakeRene().factory, CONFIG)


def test_token_of_someone_else_is_refused(remotes, tmp_path):
    run = dry_run(remotes, tmp_path)
    rene = FakeRene(login="romainfrancois")
    with pytest.raises(publish.Refused, match="not rene-tada"):
        publish.publish(run, FakeGh(pr_json(remotes["head"])), rene.factory, CONFIG)
    assert rene.posted is None


def test_review_without_dry_run_publishes(remotes, tmp_path):
    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), messages)
    env.provider = FakeProvider()
    rene = FakeRene()
    env.reviewer_gh = rene.factory
    assert cli.main(["review", "7"], env) == cli.OK, messages
    assert rene.posted is not None
    assert any(m.startswith("Published: https://") for m in messages)


def test_review_of_a_private_repository_stops_before_the_session(remotes, tmp_path):
    messages: list[str] = []
    gh = FakeGh(pr_json(remotes["head"]), repository={"private": True, "visibility": "private"})
    env = environment(remotes, tmp_path, gh, messages)
    fake = FakeProvider()
    env.provider = fake
    assert cli.main(["review", "7"], env) == cli.NOT_PUBLISHED
    assert fake.sessions == [] and fake.triages == [] and run_dirs(tmp_path) == []
    assert any("not public" in m and "--dry-run" in m for m in messages)


def test_rene_publish_by_run_name(remotes, tmp_path):
    run = dry_run(remotes, tmp_path)
    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), messages)
    rene = FakeRene()
    env.reviewer_gh = rene.factory
    assert cli.main(["publish", run.name], env) == cli.OK, messages
    assert rene.posted is not None
    # Refusals keep the run for later.
    assert cli.main(["publish", run.name], env) == cli.NOT_PUBLISHED
    assert any("already published" in m for m in messages)


def test_resolve_run(tmp_path):
    with pytest.raises(publish.Refused, match="no run"):
        publish.resolve_run("missing", tmp_path)


def test_auth_reports_login_and_extra_scopes(tmp_path):
    messages: list[str] = []
    env = cli.Environment(layout=runs.Layout(tmp_path), out=messages.append, err=messages.append)
    env.reviewer_gh = FakeRene(scopes="public_repo, workflow").factory
    assert cli.main(["auth"], env) == cli.OK
    assert "Token of: rene-tada" in messages
    assert any("workflow" in m and "Warning" in m for m in messages)

    env.reviewer_gh = FakeRene(login="romainfrancois").factory
    assert cli.main(["auth"], env) == cli.NOT_PUBLISHED


def test_missing_token(monkeypatch):
    monkeypatch.delenv("RENE_GH_TOKEN", raising=False)
    missing = dataclasses.replace(CONFIG, keychain_service="rene.test-missing-item")
    with pytest.raises(publish.Refused, match="security add-generic-password"):
        publish.read_token(missing)


def test_auth_fails_if_rene_could_push_code(tmp_path):
    messages: list[str] = []
    env = cli.Environment(layout=runs.Layout(tmp_path), out=messages.append, err=messages.append)
    env.reviewer_gh = FakeRene(repos=[("tadascience/shi", False)]).factory
    assert cli.main(["auth"], env) == cli.OK
    assert any("Push access: none" in m for m in messages)

    env.reviewer_gh = FakeRene(repos=[("tadascience/shi", True)]).factory
    assert cli.main(["auth"], env) == cli.NOT_PUBLISHED
    assert any("could push code to: tadascience/shi" in m for m in messages)


@pytest.mark.parametrize(
    "args",
    [
        ["api", "--method", "PUT", "repos/a/b/contents/x"],
        ["api", "--method", "POST", "repos/a/b/git/refs"],
        ["pr", "merge", "1"],
        ["api", "--method", "POST", "repos/a/b/pulls/1/reviews", "--input", "x", "--field", "event=APPROVE"],
        ["repo", "create", "x"],
    ],
)
def test_renes_token_only_posts_reviews(args):
    run = publish.gh_as_reviewer("not-a-token")
    with pytest.raises(publish.Refused, match="only used to post reviews"):
        run(args)


def test_the_policy_can_be_confirmed(remotes, tmp_path):
    from test_cli import VALID

    output = json.loads(json.dumps(VALID))
    output["repository_policy"] = {"forbids_ai_reviews": True, "evidence": "Refers to external Jupyter policies."}
    messages: list[str] = []
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"])), messages)
    env.provider = FakeProvider(output)
    assert cli.main(["review", "7", "--casual", "--dry-run"], env) == cli.OK
    [run] = run_dirs(tmp_path)
    rene = FakeRene()
    env.reviewer_gh = rene.factory

    assert cli.main(["publish", run.name], env) == cli.NOT_PUBLISHED
    assert any("--policy-confirmed" in m for m in messages)
    assert rene.posted is None

    assert cli.main(["publish", run.name, "--policy-confirmed"], env) == cli.OK, messages
    assert rene.posted is not None
    record = json.loads((run / "run.json").read_text())
    assert record["policy_confirmed_at"]


def test_policy_confirmation_does_not_skip_other_checks(remotes, tmp_path):
    run = dry_run(remotes, tmp_path)
    with pytest.raises(publish.Refused, match="moved"):
        publish.publish(run, FakeGh(pr_json("3" * 40)), FakeRene().factory, CONFIG, policy_confirmed=True)
