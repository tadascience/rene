"""Publish a review on GitHub, under the reviewer's own account.

The reviewer's token is a classic GitHub token of its account
(`rene.toml`: `[reviewer] account`) with only the `public_repo` scope,
kept in the macOS Keychain under `[publication] keychain_service`:

    security add-generic-password -a ACCOUNT -s SERVICE -w

(`-w` last: `security` asks for the token, so that it stays out of the
shell history.) `RENE_GH_TOKEN` overrides it, for other systems.

The token is read only here, at publication, and passed to `gh` alone.
Review sessions never see it: it is not in their environment, and the
provider sandbox cannot read the Keychain.

The reviewer publishes on any public repository, unless the repository
declines AI reviews. Publication is refused unless:

- the run holds a review, not yet published;
- the repository is public and not archived;
- the reviewer found no policy of the repository declining AI reviews,
  or the person publishing read the policies and confirmed;
- the review has no privacy problems;
- the pull request's head is still the reviewed commit;
- the token belongs to the reviewer's account.

A joint review (`rene review A --with B`) is published on A. Once it
is, each joint pull request gets a short review comment linking to it
(see `rene.joint`), under the same conditions: public repository, no
privacy problem, head still the reviewed commit.

A review may also suggest comments on issues and new issues (see
`rene.contributions`). They are posted only once someone chooses them,
each checked again, and never twice.
"""

import json
import os
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from rene import contributions as contributing
from rene import github, joint, review, shell
from rene.config import Config

class Refused(RuntimeError):
    """Publication was refused; the message says why."""


class PolicyUnclear(Refused):
    """The reviewer found, or could not rule out, a policy declining AI reviews.

    The person publishing may read the evidence and confirm."""


def check_repository(repository: str, gh: github.GhRunner) -> None:
    """The reviewer publishes only on public, active repositories."""
    data = json.loads(gh(["api", f"repos/{repository}"], None))
    if data.get("private") or data.get("visibility", "public") != "public":
        raise Refused(f"{repository} is not public")
    if data.get("archived"):
        raise Refused(f"{repository} is archived")


def read_token(config: Config) -> str:
    if os.environ.get("RENE_GH_TOKEN"):
        return os.environ["RENE_GH_TOKEN"]
    account, service = config.account, config.keychain_service
    try:
        token = shell.run_text(["security", "find-generic-password", "-a", account, "-s", service, "-w"]).strip()
    except (shell.CommandError, FileNotFoundError) as error:
        raise Refused(
            f"{config.name}'s GitHub token is not in the Keychain. Store it with:\n"
            f"  security add-generic-password -a {account} -s {service} -w"
        ) from error
    if not token:
        raise Refused(f"{config.name}'s GitHub token in the Keychain is empty.")
    return token


# The only GitHub calls made with the reviewer's token: who it is, which
# repositories it could push to (to report them), posting a review, and,
# when the configuration allows them, commenting on an issue and opening
# one. Never editing, closing or labelling; never pushing code.
_ALLOWED_CALLS = [
    re.compile(r"^api user$"),
    re.compile(r"^api --include user$"),
    re.compile(r"^api --paginate --slurp user/repos\?per_page=100$"),
    re.compile(r"^api --method POST repos/[\w.-]+/[\w.-]+/pulls/\d+/reviews --input \S+$"),
]
_ISSUE_COMMENT = re.compile(r"^api --method POST repos/[\w.-]+/[\w.-]+/issues/\d+/comments --input \S+$")
_NEW_ISSUE = re.compile(r"^api --method POST repos/[\w.-]+/[\w.-]+/issues --input \S+$")


def gh_as_reviewer(token: str, config: Config | None = None) -> github.GhRunner:
    """A gh runner authenticated as the reviewer, limited to reading who it
    is, posting reviews and, if `config` allows them, issue comments and
    new issues."""
    allowed = list(_ALLOWED_CALLS)
    if config is not None and config.issue_comments:
        allowed.append(_ISSUE_COMMENT)
    if config is not None and config.create_issues:
        allowed.append(_NEW_ISSUE)

    def run(args: list[str], cwd: Path | None = None) -> str:
        command = " ".join(args)
        if not any(pattern.match(command) for pattern in allowed):
            raise Refused(f"the reviewer's token is only used to post reviews, not for `gh {command}`")
        env = shell.english_env()
        env["GH_TOKEN"] = token
        env.pop("GITHUB_TOKEN", None)
        env["GH_PROMPT_DISABLED"] = "1"
        result = subprocess.run(["gh", *args], cwd=cwd, capture_output=True, env=env)
        if result.returncode != 0:
            raise shell.CommandError(f"`gh {' '.join(args)}` failed: {result.stderr.decode(errors='replace').strip()}")
        return result.stdout.decode()

    return run


def login(gh: github.GhRunner) -> str:
    return json.loads(gh(["api", "user"], None))["login"]


def resolve_run(name: str, runs_dir: Path) -> Path:
    """A run, by path or by directory name under the runs directory."""
    path = Path(name).expanduser()
    if not path.is_dir():
        path = runs_dir / name
    if not (path / "run.json").exists():
        raise Refused(f"no run at {name}")
    return path


def publish(
    run_dir: Path,
    gh: github.GhRunner,
    reviewer_gh: Callable[[], github.GhRunner],
    config: Config,
    policy_confirmed: bool = False,
    workspace: str | None = None,
) -> str:
    """Publish the review of a run. Returns the review's URL.

    `gh` reads as the user; `reviewer_gh()` gives the reviewer's runner,
    only once every other check has passed.
    """
    record = json.loads((run_dir / "run.json").read_text())
    repository, number, sha = record["repository"], record["number"], record["head_sha"]

    if record.get("published_url"):
        raise Refused(f"already published: {record['published_url']}")
    if record.get("stage") != "reviewed" or not (run_dir / "review.md").exists():
        raise Refused("this run has no review to publish")
    if record.get("forbids_ai_reviews") is not False and not policy_confirmed:
        evidence = record.get("policy_evidence") or f"{config.name} did not report on the repository's policy"
        raise PolicyUnclear(f"{repository} declines AI reviews, or {config.name} is unsure: {evidence}")
    check_repository(repository, gh)

    body = (run_dir / "review.md").read_text()
    forbidden = config.forbidden + tuple(record.get("private_patterns", []))
    problems = review.privacy_problems(body, forbidden, workspace)
    if problems:
        raise Refused(f"the review contains {', '.join(problems)}")

    now = github.view_pull_request(record["pull_request"], None, gh)
    if now.head_sha != sha:
        raise Refused(
            f"the pull request moved to {now.head_sha[:7]} since {config.name} reviewed {sha[:7]}. Review it again."
        )
    if now.state != "OPEN":
        raise Refused(f"the pull request is {now.state.lower()}")

    as_reviewer = reviewer_gh()
    who = login(as_reviewer)
    if who != config.account:
        raise Refused(f"the token belongs to {who}, not {config.account}")

    request = run_dir / "publication.json"
    request.write_text(json.dumps({"commit_id": sha, "event": "COMMENT", "body": body}, indent=2) + "\n")
    response = json.loads(
        as_reviewer(
            ["api", "--method", "POST", f"repos/{repository}/pulls/{number}/reviews", "--input", str(request)],
            None,
        )
    )
    url = response.get("html_url", "")
    record.update(stage="published", published_url=url, published_review_id=response.get("id"))
    record["published"] = [{"kind": "review", "target": record["pull_request"], "url": url}]
    if policy_confirmed and record.get("forbids_ai_reviews") is not False:
        record["policy_confirmed_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    (run_dir / "run.json").write_text(json.dumps(record, indent=2) + "\n")
    return url


def joint_pending(record: dict) -> list[joint.Joint]:
    """The joint pull requests of a run not yet given their notice."""
    return [j for j in map(joint.Joint.from_json, record.get("joint", [])) if not j.published_url]


def publish_joint(
    run_dir: Path,
    gh: github.GhRunner,
    reviewer_gh: Callable[[], github.GhRunner],
    config: Config,
    workspace: str | None = None,
) -> list[tuple[joint.Joint, str | None]]:
    """Post, on each joint pull request of a published review, a short
    review comment that links to it. Returns each with the reason it was
    not posted, or None. Those not posted are tried again next time."""
    record = json.loads((run_dir / "run.json").read_text())
    review_url = record.get("published_url")
    pending = joint_pending(record)
    if not review_url or not pending:
        return []
    reviewed_ref = f"{record['repository']}#{record['number']}"
    agents = tuple(c.get("agent", "") for c in record.get("contributors", []))
    forbidden = config.forbidden + tuple(record.get("private_patterns", []))
    as_reviewer = None
    results = []
    for j in pending:
        try:
            check_repository(j.repository, gh)
            now = github.view_pull_request(j.url, None, gh)
            if now.head_sha != j.head_sha:
                raise Refused(f"it moved to {now.head_sha[:7]} since {config.name} reviewed {j.head_sha[:7]}")
            if now.state != "OPEN":
                raise Refused(f"it is {now.state.lower()}")
            findings = record.get("joint_findings", {}).get(j.ref, 0)
            body = joint.notice(j, reviewed_ref, review_url, findings, agents, config, record["persona_sha"])
            problems = review.privacy_problems(body, forbidden, workspace)
            if problems:
                raise Refused(f"it contains {', '.join(problems)}")
            if as_reviewer is None:
                as_reviewer = reviewer_gh()
                if login(as_reviewer) != config.account:
                    raise Refused(f"the token does not belong to {config.account}")
            request = run_dir / f"publication-{j.name}.json"
            request.write_text(json.dumps({"commit_id": j.head_sha, "event": "COMMENT", "body": body}, indent=2) + "\n")
            response = as_reviewer(
                ["api", "--method", "POST", f"repos/{j.repository}/pulls/{j.number}/reviews", "--input", str(request)],
                None,
            )
            j.published_url = json.loads(response).get("html_url", "")
            results.append((j, None))
        except (Refused, shell.CommandError, json.JSONDecodeError) as error:
            results.append((j, str(error)))

    # Save what was posted, so that nothing is posted twice.
    posted = {j.ref: j.published_url for j, _ in results if j.published_url}
    every = [joint.Joint.from_json(data) for data in record.get("joint", [])]
    for j in every:
        j.published_url = j.published_url or posted.get(j.ref)
    record["joint"] = [j.to_json() for j in every]
    record.setdefault("published", [])
    record["published"] += [{"kind": "joint_review", "target": j.url, "url": j.published_url} for j, why in results if not why]
    (run_dir / "run.json").write_text(json.dumps(record, indent=2) + "\n")
    return results


def offered(run_dir: Path) -> dict[int, contributing.Contribution]:
    """The suggestions of a run that may still be posted, by number (from 1)."""
    path = run_dir / "contributions.json"
    if not path.exists():
        return {}
    items = contributing.load(json.loads(path.read_text()))
    return {i: c for i, c in enumerate(items, start=1) if not c.problem and not c.url}


def already_posted(c: contributing.Contribution, mark: str, account: str, gh: github.GhRunner) -> str | None:
    """The URL of this contribution if the reviewer already posted it."""
    if c.kind == "comment":
        path = f"repos/{c.repository}/issues/{c.number}/comments?per_page=100"
    else:
        path = f"repos/{c.repository}/issues?creator={account}&state=all&per_page=100"
    pages = json.loads(gh(["api", path, "--paginate", "--slurp"], None))
    for item in (i for page in pages for i in page):
        if (item.get("user") or {}).get("login") == account and mark in (item.get("body") or ""):
            if c.kind == "comment" or item.get("title") == c.title:
                return item.get("html_url")
    return None


def publish_contributions(
    run_dir: Path,
    gh: github.GhRunner,
    reviewer_gh: Callable[[], github.GhRunner],
    config: Config,
    chosen: set[int],
    workspace: str | None = None,
) -> list[tuple[contributing.Contribution, str | None]]:
    """Post the suggestions someone chose (numbers from `offered`) of a
    published review: comments on issues, new issues. Returns each with the
    reason it was not posted, or None. Those not posted can be chosen again."""
    record = json.loads((run_dir / "run.json").read_text())
    review_url = record.get("published_url")
    pending = [c for i, c in offered(run_dir).items() if i in chosen]
    if not review_url or not pending:
        return []
    as_reviewer = reviewer_gh()
    if login(as_reviewer) != config.account:
        raise Refused(f"the token does not belong to {config.account}")
    mark = contributing.marker(record["pull_request"], record["head_sha"])
    forbidden = config.forbidden + tuple(record.get("private_patterns", []))
    results = []
    for i, c in enumerate(pending, start=1):
        try:
            check_repository(c.repository, gh)
            body = contributing.render_for(c, config, record, review_url)
            problems = review.privacy_problems(body, forbidden, workspace)
            if problems:
                raise Refused(f"it contains {', '.join(problems)}")
            c.url = already_posted(c, mark, config.account, gh)
            if c.url is None:
                request = run_dir / f"contribution-{i}.json"
                if c.kind == "comment":
                    request.write_text(json.dumps({"body": body}, indent=2) + "\n")
                    endpoint = f"repos/{c.repository}/issues/{c.number}/comments"
                else:
                    request.write_text(json.dumps({"title": c.title, "body": body}, indent=2) + "\n")
                    endpoint = f"repos/{c.repository}/issues"
                response = as_reviewer(["api", "--method", "POST", endpoint, "--input", str(request)], None)
                c.url = json.loads(response).get("html_url")
            results.append((c, None))
        except (Refused, shell.CommandError, json.JSONDecodeError) as error:
            results.append((c, str(error)))

    # Save what was posted, so that nothing is posted twice.
    every = contributing.load(json.loads((run_dir / "contributions.json").read_text()))
    posted = {(c.kind, c.target, c.title): c.url for c, _ in results if c.url}
    for c in every:
        c.url = c.url or posted.get((c.kind, c.target, c.title))
    (run_dir / "contributions.json").write_text(json.dumps([c.to_json() for c in every], indent=2) + "\n")
    record.setdefault("published", [])
    known = {p["url"] for p in record["published"]}
    record["published"] += [
        {"kind": c.kind, "target": c.target, "url": c.url} for c, _ in results if c.url and c.url not in known
    ]
    (run_dir / "run.json").write_text(json.dumps(record, indent=2) + "\n")
    return results


def scopes(gh: github.GhRunner) -> list[str]:
    """The OAuth scopes of the token behind `gh`, from GitHub's response headers."""
    out = gh(["api", "--include", "user"], None)
    for line in out.splitlines():
        if line.lower().startswith("x-oauth-scopes:"):
            return [s.strip() for s in line.split(":", 1)[1].split(",") if s.strip()]
    return []


def pushable_repositories(gh: github.GhRunner) -> list[str]:
    """Repositories the reviewer's account could push code to. Should be empty."""
    pages = json.loads(gh(["api", "--paginate", "--slurp", "user/repos?per_page=100"], None))
    return [repo["full_name"] for page in pages for repo in page if (repo.get("permissions") or {}).get("push")]
