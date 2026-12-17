"""Joint reviews: one change across repositories, reviewed together.

Some changes span pull requests in several repositories: a kernel adds a
capability, and the package that wraps its API adds the function that
uses it. Reviewed one at a time, each review sees only its own side, and
the contract between them goes unchecked. `rene review A --with B`
reviews them as one change.

Before the session, the tool checks out each joint pull request at its
head commit, under `joint/<owner>-<repo>-<number>/`, and writes its
description, discussion, CI and diff under
`context/joint/<owner>-<repo>-<number>/`, as it does for the reviewed
one. The session reviews them all, the contract between them first.

The full review is published on the reviewed pull request, A. Each joint
pull request gets a short review comment that links to it and says how
many of its findings concern that pull request, so that its maintainers
find the review from their own pull request.
"""

from dataclasses import asdict, dataclass
from pathlib import Path

from rene import context, git, github
from rene.ci import CiStatus
from rene.config import Config
from rene.review import signature


@dataclass
class Joint:
    """A pull request reviewed jointly with the reviewed one."""

    repository: str  # owner/repo
    number: int
    url: str
    title: str
    head_sha: str
    author: str
    ci: str  # overall CI status of its head commit
    path: str  # its checkout, relative to the run directory
    published_url: str | None = None  # the notice posted on it

    @property
    def ref(self) -> str:
        return f"{self.repository}#{self.number}"

    @property
    def name(self) -> str:
        """Its directory name, under `joint/` and `context/joint/`."""
        return self.repository.replace("/", "-") + f"-{self.number}"

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict) -> "Joint":
        return cls(**data)


class HeadMoved(RuntimeError):
    """A joint pull request moved while preparing."""


def same(a: github.PullRequest, b: github.PullRequest) -> bool:
    return (a.slug.lower(), a.number) == (b.slug.lower(), b.number)


def check_out(
    run_dir: Path,
    pr: github.PullRequest,
    status: CiStatus,
    mirror: Path,
    remote_url: str,
    gh: github.GhRunner,
) -> Joint:
    """Check out a joint pull request at its head commit, and write its
    public context. Raises HeadMoved if it moved since gh answered."""
    name = pr.slug.replace("/", "-") + f"-{pr.number}"
    fetched = git.fetch(mirror, remote_url, f"refs/pull/{pr.number}/head", f"refs/rene/pull/{pr.number}")
    if fetched != pr.head_sha:
        raise HeadMoved(f"{pr.slug}#{pr.number} moved to {fetched[:7]} while preparing")
    path = Path("joint") / name
    git.add_worktree(mirror, run_dir / path, pr.head_sha)
    context.write_context(
        run_dir / "context" / "joint" / name,
        pr,
        status,
        github.diff(pr, gh),
        github.review_comments(pr, gh),
        None,
    )
    return Joint(pr.slug, pr.number, pr.url, pr.title, pr.head_sha, pr.author, status.overall, str(path))


def readme(reviewed: github.PullRequest, joint: list[Joint]) -> str:
    """`context/joint/README.md`: what the session reviews besides the pull request."""
    lines = [
        "# Pull requests reviewed jointly\n",
        f"You review these pull requests together with {reviewed.slug}#{reviewed.number}, as one change "
        "across repositories. Each is checked out at its head commit, and its description, discussion, "
        "CI and diff are in its directory here, as for the reviewed pull request in `context/`.\n",
        "| Pull request | Commit | Checkout | Context | CI |",
        "| --- | --- | --- | --- | --- |",
    ]
    for j in joint:
        lines.append(f"| {j.ref}: {j.title} | {j.head_sha} | `{j.path}/` | `context/joint/{j.name}/` | {j.ci} |")
    return "\n".join(lines) + "\n"


def prefixes(joint: list[Joint], run_dir: str) -> list[tuple[str, str]]:
    """Paths of the joint checkouts, as the session may write them, and how a
    reader of the review names them: `owner/repo#number:`."""
    found = []
    for j in joint:
        found += [(f"{run_dir}/{j.path}/", f"{j.ref}:"), (f"{j.path}/", f"{j.ref}:")]
    return found


def concerns(location: str, j: Joint) -> bool:
    """Whether a finding's location is in a joint pull request."""
    return location.lower().startswith(j.ref.lower())


def notice(
    j: Joint,
    reviewed_ref: str,
    review_url: str,
    findings: int,
    agents: tuple[str, ...],
    config: Config,
    persona_sha: str,
) -> str:
    """The short review comment posted on a joint pull request."""
    who = config.persona_url(persona_sha, f"{config.persona_dir}/README.md")
    commit = f"https://github.com/{j.repository}/commit/{j.head_sha}"
    if findings == 0:
        count = "None of its findings is about this pull request."
    elif findings == 1:
        count = "One of its findings is about this pull request."
    else:
        count = f"{findings} of its findings are about this pull request."
    return (
        f"## Joint review by {config.name}\n\n"
        f"{config.name} is an AI agent of {config.organisation} ([who {config.name} is]({who})). "
        "This comment neither approves nor blocks the pull request.\n\n"
        f"{config.name} reviewed this pull request at commit [`{j.head_sha[:7]}`]({commit}) jointly with "
        f"{reviewed_ref}, as one change. The review is on that pull request: {review_url}\n\n"
        f"{count}\n\n"
        + signature(config.name, agents)
        + "\n"
    )
