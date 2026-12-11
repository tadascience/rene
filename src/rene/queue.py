"""Which open pull requests of a repository the reviewer should review, in order.

Each open pull request falls into one group:

- to review: CI passed (or there is none), and the reviewer has not published a
  review of its current head. New pull requests come before ones the reviewer
  already reviewed at an earlier commit; within each, the smallest first
  (quick wins), then the longest waiting.
- waiting: CI still running.
- blocked: CI failing. the reviewer does not review it (unless --ignore-ci).
- up to date: the reviewer has published a review of the current head.
- draft.

For each pull request to review, a method is suggested from what the
repository declares critical (`rene.critical`) and the size of the
change. At review time, the reviewer decides (`rene review` without a method).
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from rene import ci, critical
from rene.terminal import Style


LIST_FIELDS = [
    "number",
    "title",
    "url",
    "author",
    "isDraft",
    "headRefOid",
    "baseRefName",
    "headRefName",
    "isCrossRepository",
    "updatedAt",
    "additions",
    "deletions",
    "files",
    "reviews",
    "statusCheckRollup",
]

TO_REVIEW, WAITING, BLOCKED, UP_TO_DATE, DRAFT = "to review", "waiting", "blocked", "up to date", "draft"


@dataclass
class Item:
    number: int
    title: str
    author: str
    head_sha: str
    updated_at: str
    changed_lines: int
    group: str
    reason: str  # why it is in its group
    reviewed_before: bool = False  # the reviewer reviewed an earlier commit
    dry_run_at_head: bool = False  # a local dry run exists for the current head
    mode: str = "casual"
    mode_reasons: list[str] = field(default_factory=list)
    step_of: int | None = None  # the open pull request whose branch this one targets
    integrates: list[int] = field(default_factory=list)  # open pull requests into this one's branch

    def stack_note(self) -> str:
        notes = []
        if self.step_of:
            notes.append(f"step of #{self.step_of}")
        if self.integrates:
            notes.append("integrates " + ", ".join(f"#{n}" for n in self.integrates))
        return "; ".join(notes)

    def command(self, repository: str | None) -> str:
        """The review to run. No method: the reviewer decides when reviewing.

        Without a repository, the number alone: `rene review` finds the
        repository from the current directory."""
        target = f"{repository}#{self.number}" if repository else str(self.number)
        return f"rene review {target} --dry-run"


def reviewed_commits(reviews: list[dict], login: str) -> list[str]:
    """The commits the reviewer's account published reviews of."""
    return [(r.get("commit") or {}).get("oid", "") for r in reviews if (r.get("author") or {}).get("login") == login]


def classify(raw: dict, rules: list[critical.Rule], dry_run_heads: set[str], login: str) -> Item:
    head = raw["headRefOid"]
    changed = raw.get("additions", 0) + raw.get("deletions", 0)
    reviewed = reviewed_commits(raw.get("reviews") or [], login)
    item = Item(
        number=raw["number"],
        title=raw.get("title", ""),
        author=(raw.get("author") or {}).get("login", ""),
        head_sha=head,
        updated_at=raw.get("updatedAt", ""),
        changed_lines=changed,
        group=TO_REVIEW,
        reason="",
        reviewed_before=bool(reviewed) and head not in reviewed,
        dry_run_at_head=head in dry_run_heads,
    )
    status = ci.summarize(raw.get("statusCheckRollup") or [])
    if raw.get("isDraft"):
        item.group, item.reason = DRAFT, "draft"
    elif head in reviewed:
        item.group, item.reason = UP_TO_DATE, f"reviewed at {head[:7]}"
    elif status.overall == ci.FAILED:
        names = ", ".join(c.name for c in status.blocking() if c.state == ci.FAILED)
        item.group, item.reason = BLOCKED, f"CI failed: {names}"
    elif status.overall == ci.PENDING:
        item.group, item.reason = WAITING, "CI running"
    else:
        item.reason = "new commits since the last review" if item.reviewed_before else "not reviewed yet"
    paths = [f.get("path", "") for f in raw.get("files") or []]
    item.mode, item.mode_reasons = critical.suggest(critical.match(rules, paths), changed)
    return item


def link_stacks(items: list[Item], pull_requests: list[dict]) -> None:
    """Mark steps and integration pull requests: a pull request targeting
    the branch of another one (of the same repository) is one of its steps."""
    by_branch = {
        raw.get("headRefName"): raw["number"] for raw in pull_requests if not raw.get("isCrossRepository")
    }
    by_number = {item.number: item for item in items}
    for raw in pull_requests:
        parent = by_branch.get(raw.get("baseRefName"))
        if parent and parent != raw["number"]:
            by_number[raw["number"]].step_of = parent
            by_number[parent].integrates.append(raw["number"])


def prioritize(
    pull_requests: list[dict],
    rules_for: Callable[[str], list[critical.Rule]],
    dry_run_heads: set[str],
    login: str,
) -> list[Item]:
    """All open pull requests, in the order the reviewer should consider them.

    `rules_for(base_branch)` gives the repository's declared critical
    paths on that branch; `login` is the reviewer's GitHub account.
    """
    items = [classify(raw, rules_for(raw.get("baseRefName", "")), dry_run_heads, login) for raw in pull_requests]
    link_stacks(items, pull_requests)
    group_order = [TO_REVIEW, WAITING, BLOCKED, UP_TO_DATE, DRAFT]
    # Within "to review": new before re-reviews, smallest first, then the longest waiting.
    return sorted(
        items,
        key=lambda i: (group_order.index(i.group), i.reviewed_before, i.changed_lines, i.updated_at),
    )


def local_dry_run_heads(runs_dir: Path, repository: str) -> set[str]:
    """Head commits of this repository that the reviewer reviewed in a local dry run."""
    heads = set()
    for record_file in runs_dir.glob("*/run.json"):
        try:
            record = json.loads(record_file.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if record.get("repository") == repository and record.get("stage") == "reviewed":
            heads.add(record.get("head_sha", ""))
    return heads


def render(repository: str, items: list[Item], style: Style | None = None, local: bool = False) -> str:
    """The queue, as text. `local`: shown inside a checkout of the repository,
    so the suggested commands need only the number."""
    s = style or Style()
    if not items:
        return f"{s(repository, 'bold')}: no open pull requests."
    lines = [f"{s(repository, 'bold')}: {len(items)} open pull request{'s' if len(items) > 1 else ''}"]
    to_review = [i for i in items if i.group == TO_REVIEW]
    if to_review:
        lines.append("\n" + s("To review, in order:", "bold"))
        for rank, item in enumerate(to_review, start=1):
            number = s(f"#{item.number}", "bold", "cyan")
            stacked = f", {item.stack_note()}" if item.stack_note() else ""
            details = s(f"(@{item.author}, {item.changed_lines} lines{stacked})", "dim")
            lines.append(s.wrap(f"{item.title} {details}", indent=" " * 5, first=f"  {rank}. {number} "))
            note = item.reason + ("; a local dry run exists for this commit" if item.dry_run_at_head else "")
            lines.append(s.wrap(s(note, "dim"), indent=" " * 5, first=" " * 5))
            # The listing names what is touched, not which files: those are in the review's context.
            reasons = [r.split(": ", 1)[-1] for r in item.mode_reasons]
            why = f". {'; '.join(reasons)}" if reasons else ""
            lines.append(s.wrap(f"likely: {s.mode(item.mode)}{why}", indent=" " * 5, first=" " * 5))
            lines.append(f"     {s.command(item.command(None if local else repository))}")
    for group in (WAITING, BLOCKED, UP_TO_DATE, DRAFT):
        members = [i for i in items if i.group == group]
        if members:
            lines.append("\n" + s(f"{group.capitalize()}:", "bold"))
            lines += [
                f"  {s(f'#{i.number}', 'cyan')} {i.title} "
                + s(f"({'; '.join(filter(None, [i.reason, i.stack_note()]))})", "dim")
                for i in members
            ]
    return "\n".join(lines)
