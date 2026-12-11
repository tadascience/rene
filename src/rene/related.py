"""Checkouts of related repositories, for ecosystem reviews.

An ecosystem review asks how a change affects the projects that use
what it touches. Sessions have no network, so before an ecosystem
session the tool checks out, under `related/<owner>-<repo>/`, the
public repositories related to the reviewed one (`[related]` in
rene.toml) and those of the issues it read, at the head of their
default branch. The session reads them; it never changes them.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from rene import git
from rene.runs import Layout
from rene.shell import CommandError

MAX_CHECKOUTS = 6


@dataclass
class Checkout:
    repository: str
    branch: str
    sha: str
    path: str  # relative to the run directory


def candidates(reviewed: str, related: tuple[str, ...], issues_read: list[str]) -> list[str]:
    """Related repositories first, then those of the issues read, if their
    owner is the reviewed repository's or a related one's: the pull request's
    author chooses which issues it references, not which code is checked out.
    Never the reviewed repository itself."""
    owners = {s.split("/")[0].lower() for s in (reviewed, *related)}
    from_issues = [i.split("#")[0] for i in issues_read if i.split("/")[0].lower() in owners]
    found: dict[str, str] = {}
    for slug in [*related, *from_issues]:
        if slug.lower() != reviewed.lower():
            found.setdefault(slug.lower(), slug)
    return list(found.values())


def checkout(
    run_dir: Path,
    slugs: list[str],
    layout: Layout,
    remote_url: Callable[[str, str], str],
    default_branch: Callable[[str], str],
    is_public: Callable[[str], bool | None],
) -> tuple[list[Checkout], list[str]]:
    """Check out each public repository (at most MAX_CHECKOUTS). Returns the
    checkouts, and what could not be checked out, with why."""
    done: list[Checkout] = []
    skipped: list[str] = []
    for slug in slugs:
        if len(done) >= MAX_CHECKOUTS:
            skipped.append(f"{slug}: more than {MAX_CHECKOUTS} repositories")
            continue
        if is_public(slug) is not True:
            continue  # private or missing: never named in the session's context
        owner, repo = slug.split("/")
        try:
            branch = default_branch(slug)
            mirror = git.ensure_mirror(layout.mirror(owner, repo))
            sha = git.fetch(mirror, remote_url(owner, repo), f"refs/heads/{branch}", "refs/rene/default", depth=1)
            path = Path("related") / f"{owner}-{repo}"
            git.add_worktree(mirror, run_dir / path, sha)
        except (CommandError, OSError, ValueError) as error:
            skipped.append(f"{slug}: {str(error).splitlines()[0][:200]}")
            continue
        done.append(Checkout(slug, branch, sha, str(path)))
    return done, skipped


def markdown(done: list[Checkout], skipped: list[str]) -> str:
    lines = [
        "# Related repositories\n",
        "Checked out before the session, at the head of their default branch, "
        "to see how they use what the pull request changes. Read them; do not change them.\n",
    ]
    if not done:
        lines.append("None could be checked out.\n")
    for c in done:
        lines.append(f"- `{c.path}/`: {c.repository}, `{c.branch}` at {c.sha}")
    if skipped:
        lines.append("\nNot checked out:\n")
        lines += [f"- {s}" for s in skipped]
    return "\n".join(lines) + "\n"
