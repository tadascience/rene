"""The issues behind a pull request, gathered before the session.

Sessions have no network, so the tool reads, into `context/issues/`:

- the issues the pull request closes, and the issues and pull requests
  its description, its discussion and its stack refer to, in any
  repository, open or closed, with their comments;
- the reviewer's own earlier reviews of the pull request, so that a
  follow-up says what changed since, whichever provider ran them;
- the issues of the repositories the configuration relates to this one
  (`[related]` in rene.toml): titles, states and labels.

Only public repositories are read. A reference to a private repository
is counted, never named: the session only sees public material.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from rene import github
from rene.shell import CommandError

MAX_ISSUES = 12  # issues and pull requests read in full
MAX_COMMENTS = 40  # the latest comments of each
MAX_CHARS = 40_000  # of one issue's file
MAX_RELATED = 100  # issues listed per related repository

_URL = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/(?:issues|pull)/(\d+)")
_FULL = re.compile(r"(?<![\w/.-])([\w-]+)/([\w.-]+)#(\d+)\b")
_SHORT = re.compile(r"(?<![\w/&#])#(\d+)\b")
_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)


@dataclass(frozen=True)
class Ref:
    owner: str
    repo: str
    number: int

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.repo}"

    def __str__(self) -> str:
        return f"{self.slug}#{self.number}"

    @property
    def file(self) -> str:
        return f"{self.owner}-{self.repo}-{self.number}.md"


@dataclass
class Issue:
    ref: Ref
    why: list[str]  # "closed by this pull request", "the description", ...
    title: str = ""
    state: str = ""
    is_pull_request: bool = False
    url: str = ""
    text: str = ""  # the Markdown written for the session


@dataclass
class Gathered:
    issues: list[Issue] = field(default_factory=list)
    private: int = 0  # references to private repositories, not read
    missing: list[str] = field(default_factory=list)  # references that could not be read
    beyond: int = 0  # references past MAX_ISSUES
    previous_reviews: int = 0
    related: dict[str, int] = field(default_factory=dict)  # repository -> issues listed

    def summary(self) -> str:
        closes = sum(1 for i in self.issues if "closed by this pull request" in i.why[0])
        parts = [f"{len(self.issues)} read" + (f" ({closes} closed by it)" if closes else "")]
        if self.private:
            parts.append(f"{self.private} private not read")
        if self.missing:
            parts.append(f"{len(self.missing)} not found")
        if self.beyond:
            parts.append(f"{self.beyond} more not read")
        if self.related:
            parts.append(f"related: {', '.join(self.related)}")
        if self.previous_reviews:
            parts.append(f"{self.previous_reviews} earlier review(s) of yours")
        return ", ".join(parts)


def references(text: str, owner: str, repo: str) -> list[Ref]:
    """The issues and pull requests a text refers to, in order, outside code."""
    text = _CODE.sub(" ", text or "")
    found: list[tuple[int, Ref]] = []
    for pattern in (_URL, _FULL):
        for m in pattern.finditer(text):
            found.append((m.start(), Ref(m.group(1), m.group(2), int(m.group(3)))))
    covered = [m.span() for p in (_URL, _FULL) for m in p.finditer(text)]
    for m in _SHORT.finditer(text):
        if not any(start <= m.start() < end for start, end in covered):
            found.append((m.start(), Ref(owner, repo, int(m.group(1)))))
    return list(dict.fromkeys(ref for _, ref in sorted(found, key=lambda x: x[0])))


def collect(
    pr: github.PullRequest,
    closing: list[dict],
    stack_bodies: list[tuple[int, str]],
    joint: list[github.PullRequest] = (),
) -> dict[Ref, list[str]]:
    """Every reference, with why it is there, most direct first. The pull
    requests reviewed jointly are not listed: the session has them in full,
    and their own references are."""
    found: dict[Ref, list[str]] = {}
    reviewed = {(p.slug.lower(), p.number) for p in [pr, *joint]}

    def add(ref: Ref, why: str) -> None:
        if (ref.slug.lower(), ref.number) in reviewed:
            return
        found.setdefault(ref, [])
        if why not in found[ref]:
            found[ref].append(why)

    def add_closing(raws: list[dict], why: str) -> None:
        for raw in raws:
            repository = raw.get("repository") or {}
            owner = (repository.get("owner") or {}).get("login")
            if owner and repository.get("name") and raw.get("number"):
                add(Ref(owner, repository["name"], int(raw["number"])), why)

    add_closing(closing, "closed by this pull request")
    for other in joint:
        add_closing(other.closing, f"closed by {other.slug}#{other.number}, reviewed jointly")
    for ref in references(pr.body, pr.owner, pr.repo):
        add(ref, "referred to by the description")
    for other in joint:
        for ref in references(other.body, other.owner, other.repo):
            add(ref, f"referred to by {other.slug}#{other.number}, reviewed jointly")
    for number, body in stack_bodies:
        for ref in references(body, pr.owner, pr.repo):
            add(ref, f"referred to by #{number}, below in the stack")
    for comment in pr.comments + pr.reviews:
        for ref in references(comment.get("body", ""), pr.owner, pr.repo):
            add(ref, "referred to in the discussion")
    for other in joint:
        for comment in other.comments + other.reviews:
            for ref in references(comment.get("body", ""), other.owner, other.repo):
                add(ref, f"referred to in the discussion of {other.slug}#{other.number}")
    return found


class Visibility:
    """Which repositories are public, asked once each."""

    def __init__(self, gh: github.GhRunner):
        self.gh = gh
        self.known: dict[str, bool | None] = {}

    def public(self, slug: str) -> bool | None:
        """True if public, False if private, None if not found."""
        key = slug.lower()
        if key not in self.known:
            try:
                data = json.loads(self.gh(["api", f"repos/{slug}"], None))
                self.known[key] = not data.get("private", True) and data.get("visibility", "public") == "public"
            except CommandError:
                self.known[key] = None
        return self.known[key]


def _labels(raw: dict) -> str:
    names = [label.get("name", "") for label in raw.get("labels") or [] if isinstance(label, dict)]
    return ", ".join(n for n in names if n)


def read(ref: Ref, why: list[str], gh: github.GhRunner) -> Issue:
    raw = json.loads(gh(["api", f"repos/{ref.slug}/issues/{ref.number}"], None))
    pages = json.loads(
        gh(["api", f"repos/{ref.slug}/issues/{ref.number}/comments?per_page=100", "--paginate", "--slurp"], None)
    )
    comments = [c for page in pages for c in page][-MAX_COMMENTS:]
    is_pull_request = "pull_request" in raw
    kind = "Pull request" if is_pull_request else "Issue"
    state = raw.get("state", "")
    if raw.get("state_reason"):
        state += f" ({raw['state_reason']})"
    if (raw.get("pull_request") or {}).get("merged_at"):
        state = "merged"
    lines = [
        f"# {ref}: {raw.get('title', '')}\n",
        f"- {kind}: {raw.get('html_url', '')}",
        f"- Why it is here: {'; '.join(why)}",
        f"- State: {state}",
        f"- Author: @{(raw.get('user') or {}).get('login', '')}, {raw.get('created_at', '')}",
    ]
    if _labels(raw):
        lines.append(f"- Labels: {_labels(raw)}")
    lines += ["", "## Description", "", (raw.get("body") or "(none)").strip(), "", "## Comments", ""]
    if not comments:
        lines.append("(none)")
    if len(comments) == MAX_COMMENTS:
        lines.append(f"(the latest {MAX_COMMENTS})\n")
    for c in comments:
        lines += [f"### @{(c.get('user') or {}).get('login', '')}, {c.get('created_at', '')}", "", (c.get("body") or "").strip(), ""]
    text = "\n".join(lines) + "\n"
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + f"\n\n(truncated: the full text is at {raw.get('html_url', '')})\n"
    return Issue(ref, why, raw.get("title", ""), state, is_pull_request, raw.get("html_url", ""), text)


def own_reviews(pr: github.PullRequest, account: str) -> list[dict]:
    return [r for r in pr.reviews if (r.get("author") or {}).get("login") == account]


def previous_reviews(pr: github.PullRequest, account: str) -> str | None:
    """The reviewer's own earlier reviews of this pull request."""
    mine = own_reviews(pr, account)
    if not mine:
        return None
    lines = [
        "# Your earlier reviews of this pull request\n",
        "You reviewed this pull request before, perhaps run by another agent. "
        "Say what changed since: which of your findings were addressed, and which still stand. "
        "Do not repeat a finding that still stands in full: refer to it. "
        "If one was of the commit under review, look first at what it did not cover.\n",
    ]
    for r in mine:
        sha = (r.get("commit") or {}).get("oid", "")
        same = " (the commit under review)" if sha == pr.head_sha else ""
        lines.append(f"## {r.get('submittedAt', '')}, commit {sha[:7]}{same}\n\n{(r.get('body') or '').strip()}\n")
    return "\n".join(lines)


def related_issues(slug: str, gh: github.GhRunner) -> list[dict]:
    raw = json.loads(gh(["api", f"repos/{slug}/issues?state=all&sort=updated&per_page={MAX_RELATED}"], None))
    return [i for i in raw if "pull_request" not in i]


def gather(
    pr: github.PullRequest,
    closing: list[dict],
    stack_bodies: list[tuple[int, str]],
    related: tuple[str, ...],
    account: str,
    gh: github.GhRunner,
    joint: list[github.PullRequest] = (),
) -> tuple[Gathered, dict[str, str]]:
    """What to write, by file name in `context/issues/`, and a summary of it."""
    visibility = Visibility(gh)
    gathered = Gathered()
    files: dict[str, str] = {}
    for ref, why in collect(pr, closing, stack_bodies, joint).items():
        public = visibility.public(ref.slug)
        if public is False:
            gathered.private += 1
            continue
        if public is None:
            gathered.missing.append(str(ref))
            continue
        if len(gathered.issues) >= MAX_ISSUES:
            gathered.beyond += 1
            continue
        try:
            issue = read(ref, why, gh)
        except (CommandError, json.JSONDecodeError):
            gathered.missing.append(str(ref))
            continue
        gathered.issues.append(issue)
        files[ref.file] = issue.text

    if text := previous_reviews(pr, account):
        gathered.previous_reviews = len(own_reviews(pr, account))
        files["previous-reviews.md"] = text

    listed = []
    for slug in related:
        if visibility.public(slug) is not True:
            continue
        try:
            found = related_issues(slug, gh)
        except (CommandError, json.JSONDecodeError):
            continue
        gathered.related[slug] = len(found)
        listed.append(f"## {slug}\n")
        listed.append("| Issue | State | Title | Labels |\n| --- | --- | --- | --- |")
        for i in found:
            title = (i.get("title") or "").replace("|", "\\|")
            listed.append(f"| [#{i.get('number')}]({i.get('html_url', '')}) | {i.get('state', '')} | {title} | {_labels(i)} |")
        listed.append("")
    if listed:
        files["related.md"] = (
            "# Issues of related repositories\n\n"
            f"The most recently updated issues (at most {MAX_RELATED} each) of the repositories related to "
            f"{pr.slug}. Only their titles are here: cite one only when its title makes it clearly relevant, "
            "and say that you did not read it.\n\n" + "\n".join(listed)
        )

    files["README.md"] = index(gathered)
    return gathered, files


def index(gathered: Gathered) -> str:
    lines = [
        "# Issues and pull requests behind this one\n",
        "Gathered before the session. Each file holds one, with its description and comments. "
        "Check the change against what those that motivated it ask for: requirements met, "
        "partly met or not met, and requirements the change contradicts.\n",
    ]
    if not gathered.issues:
        lines.append("None was referred to.\n")
    for i in gathered.issues:
        kind = "pull request" if i.is_pull_request else "issue"
        lines.append(f"- [`{i.ref.file}`]({i.ref.file}): {i.ref}, {kind}, {i.state}: {i.title} ({'; '.join(i.why)})")
    notes = []
    if gathered.private:
        notes.append(f"{gathered.private} reference(s) to private repositories were not read; do not mention them.")
    if gathered.missing:
        notes.append(f"Could not be read: {', '.join(gathered.missing)}.")
    if gathered.beyond:
        notes.append(f"{gathered.beyond} more reference(s) were not read (at most {MAX_ISSUES}).")
    if gathered.previous_reviews:
        notes.append("`previous-reviews.md`: your earlier reviews of this pull request.")
    if gathered.related:
        notes.append("`related.md`: issues of related repositories, titles only.")
    if notes:
        lines.append("")
        lines += [f"- {n}" for n in notes]
    return "\n".join(lines) + "\n"


def write(directory: Path, files: dict[str, str]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (directory / name).write_text(text)
