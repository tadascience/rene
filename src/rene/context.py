"""Write what a review session reads besides the code.

Only public material goes here: the pull request, its discussion, its
CI results, and the reviewer's files from the persona repository.
Nothing from the private agents repository, and nothing from the
implementing agent's conversation.
"""

from pathlib import Path

from rene.ci import CiStatus
from rene.github import PullRequest



def pr_markdown(pr: PullRequest) -> str:
    draft = " (draft)" if pr.is_draft else ""
    return (
        f"# {pr.title}\n\n"
        f"- Pull request: {pr.url}\n"
        f"- Author: @{pr.author}\n"
        f"- State: {pr.state}{draft}\n"
        f"- Branches: {pr.head_ref} into {pr.base_ref}\n"
        f"- Reviewed commit: {pr.head_sha}\n\n"
        "## Description\n\n"
        f"{pr.body.strip() or '(none)'}\n"
    )


def discussion_markdown(pr: PullRequest, inline_comments: list[dict]) -> str:
    """Comments, reviews and inline review comments, oldest first in each part."""
    parts = ["# Discussion\n"]

    parts.append("## Comments\n")
    if not pr.comments:
        parts.append("(none)\n")
    for comment in pr.comments:
        login = (comment.get("author") or {}).get("login", "")
        parts.append(f"### @{login}, {comment.get('createdAt', '')}\n\n{comment.get('body', '').strip()}\n")

    parts.append("## Reviews\n")
    if not pr.reviews:
        parts.append("(none)\n")
    for review in pr.reviews:
        login = (review.get("author") or {}).get("login", "")
        state = review.get("state", "")
        body = review.get("body", "").strip() or "(no summary)"
        parts.append(f"### @{login}, {state}, {review.get('submittedAt', '')}\n\n{body}\n")

    parts.append("## Inline review comments\n")
    if not inline_comments:
        parts.append("(none)\n")
    for comment in inline_comments:
        login = (comment.get("user") or {}).get("login", "")
        where = f"{comment.get('path', '')}:{comment.get('line') or comment.get('original_line') or ''}"
        parts.append(f"### @{login} on `{where}`, {comment.get('created_at', '')}\n\n{comment.get('body', '').strip()}\n")

    return "\n".join(parts)


def ci_markdown(status: CiStatus, sha: str) -> str:
    lines = [f"# CI of {sha}\n", f"Overall: **{status.overall}**\n"]
    if status.checks:
        lines.append("| Check | State | GitHub | Link |")
        lines.append("| --- | --- | --- | --- |")
        for check in sorted(status.checks, key=lambda c: c.name):
            lines.append(f"| {check.name} | {check.state} | {check.detail} | {check.url} |")
    else:
        lines.append("This commit has no CI checks.")
    return "\n".join(lines) + "\n"


def write_context(
    context_dir: Path,
    pr: PullRequest,
    ci: CiStatus,
    diff: str,
    inline_comments: list[dict],
    focus: str | None,
) -> None:
    """Write the context files of a run. The team files are extracted separately."""
    context_dir.mkdir(parents=True, exist_ok=True)
    (context_dir / "pr.md").write_text(pr_markdown(pr))
    (context_dir / "discussion.md").write_text(discussion_markdown(pr, inline_comments))
    (context_dir / "diff.patch").write_text(diff)
    (context_dir / "ci.md").write_text(ci_markdown(ci, pr.head_sha))
    if focus:
        (context_dir / "focus.md").write_text(f"# Requested focus\n\n{focus}\n")
