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
"""

import json
import os
import re
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from rene import github, review, shell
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
# repositories it could push to (to report them), and posting a review.
# The reviewer never pushes code.
_ALLOWED_CALLS = [
    re.compile(r"^api user$"),
    re.compile(r"^api --include user$"),
    re.compile(r"^api --paginate --slurp user/repos\?per_page=100$"),
    re.compile(r"^api --method POST repos/[\w.-]+/[\w.-]+/pulls/\d+/reviews --input \S+$"),
]


def gh_as_reviewer(token: str) -> github.GhRunner:
    """A gh runner authenticated as the reviewer, limited to reading who it
    is and posting reviews."""

    def run(args: list[str], cwd: Path | None = None) -> str:
        command = " ".join(args)
        if not any(pattern.match(command) for pattern in _ALLOWED_CALLS):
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
    if policy_confirmed and record.get("forbids_ai_reviews") is not False:
        record["policy_confirmed_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    (run_dir / "run.json").write_text(json.dumps(record, indent=2) + "\n")
    return url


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
