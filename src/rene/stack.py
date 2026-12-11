"""Stacks of pull requests, and integration pull requests.

Large changes are often split into steps: each step is a pull request
into an integration branch, and an integration pull request merges that
branch into the default branch once every step is in. xeus-r's
`dev/r-runtime` is one: #316 (step 1) targets `dev/r-runtime`, and #315
merges `dev/r-runtime` into `main`, with the plan in its description.

A review must know where its pull request stands: a step's diff is only
that step, later steps may do what it leaves out, and the integration
pull request's description says what the whole is meant to do. How to
review then is methodology, in the persona repository: `stacks.md`.
"""

import json
from dataclasses import dataclass, field

from rene import github

FIELDS = ["number", "title", "url", "state", "isDraft", "baseRefName", "headRefName", "headRepositoryOwner", "body"]
MAX_DEPTH = 10


@dataclass
class Entry:
    number: int
    title: str
    url: str
    state: str  # OPEN, CLOSED or MERGED
    is_draft: bool
    base: str
    head: str
    head_owner: str
    body: str = ""

    def describe(self) -> str:
        state = "draft" if self.is_draft and self.state == "OPEN" else self.state.lower()
        return f"#{self.number} {self.title} ({state}, `{self.head}` into `{self.base}`)"


@dataclass
class Stack:
    default_branch: str
    below: list[Entry] = field(default_factory=list)  # what this pull request targets, down to the integration one
    siblings: list[Entry] = field(default_factory=list)  # other pull requests into the same branch
    steps: list[Entry] = field(default_factory=list)  # pull requests into this one's branch

    @property
    def integration(self) -> Entry | None:
        return self.below[-1] if self.below else None

    def __bool__(self) -> bool:
        return bool(self.below or self.steps)

    def summary(self) -> str:
        """One line, for the review's header."""
        parts = []
        if self.below:
            chain = " → ".join(f"#{e.number}" for e in self.below)
            parts.append(f"step into {chain} (integration into `{self.default_branch}`)")
        if self.steps:
            parts.append("integrates " + ", ".join(f"#{e.number}" for e in self.steps))
        return "; ".join(parts)


def _entry(raw: dict) -> Entry:
    return Entry(
        number=raw["number"],
        title=raw.get("title", ""),
        url=raw.get("url", ""),
        state=raw.get("state", ""),
        is_draft=bool(raw.get("isDraft")),
        base=raw.get("baseRefName", ""),
        head=raw.get("headRefName", ""),
        head_owner=(raw.get("headRepositoryOwner") or {}).get("login", ""),
        body=raw.get("body") or "",
    )


def _list(repository: str, flag: str, branch: str, gh: github.GhRunner) -> list[Entry]:
    out = gh(
        ["pr", "list", "--repo", repository, "--state", "all", flag, branch, "--limit", "50", "--json", ",".join(FIELDS)],
        None,
    )
    return [_entry(raw) for raw in json.loads(out)]


def default_branch(repository: str, gh: github.GhRunner) -> str:
    return json.loads(gh(["api", f"repos/{repository}"], None)).get("default_branch") or "main"


def find(pr: github.PullRequest, gh: github.GhRunner) -> Stack:
    """Where `pr` stands: the pull requests below it, beside it and into it."""
    stack = Stack(default_branch(pr.slug, gh))

    # Below: the open pull request whose branch this one targets, and so on.
    base, seen = pr.base_ref, {pr.number}
    while base != stack.default_branch and len(stack.below) < MAX_DEPTH:
        candidates = [
            e for e in _list(pr.slug, "--head", base, gh) if e.head_owner == pr.owner and e.number not in seen
        ]
        candidates.sort(key=lambda e: e.state != "OPEN")
        if not candidates:
            break
        stack.below.append(candidates[0])
        seen.add(candidates[0].number)
        base = candidates[0].base

    if stack.below:
        stack.siblings = [e for e in _list(pr.slug, "--base", pr.base_ref, gh) if e.number != pr.number]

    # Into: only a branch of the repository itself can be another pull request's base.
    if not pr.is_cross_repository:
        stack.steps = [e for e in _list(pr.slug, "--base", pr.head_ref, gh) if e.number != pr.number]
    return stack


def markdown(stack: Stack, pr: github.PullRequest) -> str:
    """`context/stack.md`: where the pull request stands, for the reviewer."""
    if not stack:
        return (
            "# Stack\n\n"
            f"This pull request is not part of a stack: it targets `{pr.base_ref}`, "
            "and no pull request targets its branch.\n"
        )
    lines = ["# Stack\n"]
    if stack.below:
        integration = stack.integration
        lines += [
            f"This pull request is a step: it targets `{pr.base_ref}`, which is not the default branch "
            f"(`{stack.default_branch}`). Its diff is this step only.\n",
            "Below it, down to the integration pull request into the default branch:\n",
            *[f"- {e.describe()}" for e in stack.below],
            "",
        ]
        if stack.siblings:
            lines += [
                f"Other steps into `{pr.base_ref}`:\n",
                *[f"- {e.describe()}" for e in stack.siblings],
                "",
            ]
        lines += [
            f"## The integration pull request: #{integration.number}\n",
            integration.body.strip() or "(no description)",
            "",
        ]
    if stack.steps:
        lines += [
            f"This pull request integrates the pull requests into its branch `{pr.head_ref}`. "
            "Its diff is all of them together, against the default branch.\n",
            "Steps:\n",
            *[f"- {e.describe()}" for e in stack.steps],
            "",
        ]
    lines.append("Review it as *Reviewing within a stack* says, in your instructions.")
    return "\n".join(lines) + "\n"
