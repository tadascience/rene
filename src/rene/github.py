"""Read pull requests through the GitHub CLI (`gh`).

Reading uses whatever account `gh` is logged in with. Publishing
reviews under the reviewer's own account is a separate step, not done here.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from rene import shell

# Runs a gh command (without the leading "gh") in a directory, and
# returns its standard output. Tests replace it with a fake.
GhRunner = Callable[[list[str], Path | None], str]


def run_gh(args: list[str], cwd: Path | None = None) -> str:
    return shell.run_text(["gh", *args], cwd=cwd)


PR_FIELDS = [
    "number",
    "url",
    "title",
    "body",
    "author",
    "state",
    "isDraft",
    "headRefOid",
    "headRefName",
    "baseRefName",
    "isCrossRepository",
    "statusCheckRollup",
    "comments",
    "reviews",
    "closingIssuesReferences",
    "files",
    "additions",
    "deletions",
]

_PR_URL = re.compile(r"^https://github\.com/([^/]+)/([^/]+)/pull/(\d+)")
_SHORT_REF = re.compile(r"^([^/\s]+)/([^/#\s]+)#(\d+)$")


@dataclass
class PullRequest:
    owner: str
    repo: str
    number: int
    url: str
    title: str
    body: str
    author: str
    state: str  # OPEN, CLOSED or MERGED
    is_draft: bool
    head_sha: str
    head_ref: str
    base_ref: str
    is_cross_repository: bool
    checks: list[dict] = field(default_factory=list)  # raw statusCheckRollup
    comments: list[dict] = field(default_factory=list)
    reviews: list[dict] = field(default_factory=list)
    closing: list[dict] = field(default_factory=list)  # raw closingIssuesReferences
    files: list[str] = field(default_factory=list)  # changed paths
    changed_lines: int = 0

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.repo}"


def normalize_target(target: str | None) -> str | None:
    """Accept a URL, a number, or `owner/repo#number`, as gh expects them.

    gh understands URLs and numbers. `owner/repo#number` is turned into
    a URL. None means "the pull request of the current branch".
    """
    if target is None:
        return None
    match = _SHORT_REF.match(target)
    if match:
        owner, repo, number = match.groups()
        return f"https://github.com/{owner}/{repo}/pull/{number}"
    return target


def parse_pull_request(data: dict) -> PullRequest:
    """Build a PullRequest from `gh pr view --json` output."""
    match = _PR_URL.match(data["url"])
    if not match:
        raise ValueError(f"not a GitHub pull request URL: {data['url']}")
    owner, repo, _ = match.groups()
    author = data.get("author") or {}
    return PullRequest(
        owner=owner,
        repo=repo,
        number=data["number"],
        url=data["url"],
        title=data.get("title", ""),
        body=data.get("body") or "",
        author=author.get("login", ""),
        state=data.get("state", ""),
        is_draft=data.get("isDraft", False),
        head_sha=data["headRefOid"],
        head_ref=data.get("headRefName", ""),
        base_ref=data.get("baseRefName", ""),
        is_cross_repository=data.get("isCrossRepository", False),
        checks=data.get("statusCheckRollup") or [],
        comments=data.get("comments") or [],
        reviews=data.get("reviews") or [],
        closing=data.get("closingIssuesReferences") or [],
        files=[f.get("path", "") for f in data.get("files") or []],
        changed_lines=(data.get("additions") or 0) + (data.get("deletions") or 0),
    )


def view_pull_request(target: str | None, cwd: Path | None, gh: GhRunner = run_gh) -> PullRequest:
    """Find a pull request: from a URL, a number, or the current branch.

    A number, or no target at all, is resolved by gh in the repository
    checked out in `cwd`.
    """
    args = ["pr", "view"]
    normalized = normalize_target(target)
    if normalized is not None:
        args.append(normalized)
    args += ["--json", ",".join(PR_FIELDS)]
    return parse_pull_request(json.loads(gh(args, cwd)))


def diff(pr: PullRequest, gh: GhRunner = run_gh) -> str:
    """The pull request's diff, as a patch."""
    return gh(["pr", "diff", str(pr.number), "--repo", pr.slug], None)


def review_comments(pr: PullRequest, gh: GhRunner = run_gh) -> list[dict]:
    """Inline review comments, which `gh pr view` does not include."""
    out = gh(
        ["api", f"repos/{pr.slug}/pulls/{pr.number}/comments", "--paginate", "--slurp"],
        None,
    )
    pages = json.loads(out)
    return [comment for page in pages for comment in page]


def current_repository(cwd: Path | None, gh: GhRunner = run_gh) -> str:
    """`owner/repo` of the checkout in `cwd`, as gh resolves it.

    For a fork whose pull requests target upstream, gh answers with the
    repository chosen by `gh repo set-default`.
    """
    data = json.loads(gh(["repo", "view", "--json", "nameWithOwner"], cwd))
    return data["nameWithOwner"]


def open_pull_requests(repository: str, fields: list[str], gh: GhRunner = run_gh, limit: int = 100) -> list[dict]:
    out = gh(
        ["pr", "list", "--repo", repository, "--state", "open", "--limit", str(limit), "--json", ",".join(fields)],
        None,
    )
    return json.loads(out)
