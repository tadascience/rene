"""The reviewer's review: its structure, validation and Markdown rendering.

A review session returns JSON that follows SCHEMA. The tool, not the
model, checks it and turns it into the comment published on GitHub, so
that every review has the same header and layout
(the persona's `review-format.md`).
"""

import dataclasses
import re
from dataclasses import dataclass, field

from rene import contributions as contributing
from rene.config import Config

KINDS = {
    "blocking": "Blocking",
    "non_blocking": "Non-blocking",
    "architectural_question": "Architectural questions",
    "cross_project": "Cross-project recommendations",
}
CONFIDENCE = ("confirmed", "plausible")
REQUIREMENT_STATUS = {"met": "met", "partly_met": "partly met", "not_met": "not met", "unclear": "unclear"}
_ISSUE = re.compile(r"^([\w.-]+)/([\w.-]+)#(\d+)$")

_FINDING_FIELDS = ["kind", "title", "location", "problem", "evidence", "confidence", "suggestion"]

# JSON Schema given to the provider. Every property is required, as
# structured outputs expect: empty strings and lists stand for "none".
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "summary", "findings", "requirements", "contributions", "knowledge_proposals", "not_checked",
        "repository_policy",
    ],  # fmt: skip
    "properties": {
        "summary": {"type": "string"},
        # Whether the repository declines AI reviews. Not published.
        "repository_policy": {
            "type": "object",
            "additionalProperties": False,
            "required": ["forbids_ai_reviews", "evidence"],
            "properties": {
                "forbids_ai_reviews": {"type": "boolean"},
                "evidence": {"type": "string"},
            },
        },
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": _FINDING_FIELDS,
                "properties": {
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "title": {"type": "string"},
                    "location": {"type": "string"},
                    "problem": {"type": "string"},
                    "evidence": {"type": "string"},
                    "confidence": {"type": "string", "enum": list(CONFIDENCE)},
                    "suggestion": {"type": "string"},
                },
            },
        },
        # Whether the change meets what the issues behind it ask.
        "requirements": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["issue", "status", "note"],
                "properties": {
                    "issue": {"type": "string"},
                    "status": {"type": "string", "enum": list(REQUIREMENT_STATUS)},
                    "note": {"type": "string"},
                },
            },
        },
        # Comments on issues, and new issues: checked by the tool, published separately.
        "contributions": contributing.SCHEMA,
        "knowledge_proposals": {"type": "array", "items": {"type": "string"}},
        "not_checked": {"type": "array", "items": {"type": "string"}},
    },
}


class InvalidReview(ValueError):
    """The session's output does not follow SCHEMA."""


@dataclass
class Finding:
    kind: str
    title: str
    location: str
    problem: str
    evidence: str
    confidence: str
    suggestion: str


@dataclass
class Requirement:
    issue: str  # owner/repo#number
    status: str  # a key of REQUIREMENT_STATUS
    note: str

    @property
    def url(self) -> str:
        owner, repo, number = _ISSUE.match(self.issue).groups()
        return f"https://github.com/{owner}/{repo}/issues/{number}"


@dataclass
class Review:
    summary: str
    findings: list[Finding] = field(default_factory=list)
    requirements: list[Requirement] = field(default_factory=list)
    contributions: list[contributing.Contribution] = field(default_factory=list)
    knowledge_proposals: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)
    forbids_ai_reviews: bool = True  # unknown counts as forbidden
    policy_evidence: str = ""


def _strings(value, what: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise InvalidReview(f"{what} must be a list of strings")
    return value


def parse(data: object) -> Review:
    """Check the session's JSON output and turn it into a Review."""
    if not isinstance(data, dict):
        raise InvalidReview("the review must be a JSON object")
    if not isinstance(data.get("summary"), str) or not data["summary"].strip():
        raise InvalidReview("summary must be a non-empty string")
    if not isinstance(data.get("findings"), list):
        raise InvalidReview("findings must be a list")

    findings = []
    for i, raw in enumerate(data["findings"], start=1):
        if not isinstance(raw, dict):
            raise InvalidReview(f"finding {i} must be an object")
        for name in _FINDING_FIELDS:
            if not isinstance(raw.get(name), str):
                raise InvalidReview(f"finding {i}: {name} must be a string")
        if raw["kind"] not in KINDS:
            raise InvalidReview(f"finding {i}: unknown kind {raw['kind']!r}")
        if raw["confidence"] not in CONFIDENCE:
            raise InvalidReview(f"finding {i}: unknown confidence {raw['confidence']!r}")
        findings.append(Finding(**{name: raw[name].strip() for name in _FINDING_FIELDS}))

    requirements = []
    raw_requirements = data.get("requirements", [])
    if not isinstance(raw_requirements, list):
        raise InvalidReview("requirements must be a list")
    for i, raw in enumerate(raw_requirements, start=1):
        if not isinstance(raw, dict) or not all(isinstance(raw.get(k), str) for k in ("issue", "status", "note")):
            raise InvalidReview(f"requirement {i}: issue, status and note must be strings")
        if not _ISSUE.match(raw["issue"].strip()):
            raise InvalidReview(f"requirement {i}: issue must be owner/repo#number, not {raw['issue']!r}")
        if raw["status"] not in REQUIREMENT_STATUS:
            raise InvalidReview(f"requirement {i}: unknown status {raw['status']!r}")
        requirements.append(Requirement(raw["issue"].strip(), raw["status"], raw["note"].strip()))

    try:
        contributions = contributing.parse(data.get("contributions", []))
    except contributing.Invalid as error:
        raise InvalidReview(str(error)) from error

    policy = data.get("repository_policy")
    if not isinstance(policy, dict) or not isinstance(policy.get("forbids_ai_reviews"), bool):
        raise InvalidReview("repository_policy.forbids_ai_reviews must be true or false")

    return Review(
        summary=data["summary"].strip(),
        findings=findings,
        requirements=requirements,
        contributions=contributions,
        knowledge_proposals=_strings(data.get("knowledge_proposals", []), "knowledge_proposals"),
        not_checked=_strings(data.get("not_checked", []), "not_checked"),
        forbids_ai_reviews=policy["forbids_ai_reviews"],
        policy_evidence=str(policy.get("evidence", "")).strip(),
    )


def relativize(review: Review, run_dir: str, joint: list[tuple[str, str]] = ()) -> Review:
    """Make paths relative to the repository, as readers of the PR see them.

    The session sees the code under `<run dir>/worktree/`. Those
    prefixes mean nothing on GitHub, and would reveal local paths. The
    code of pull requests reviewed jointly (`joint`: each checkout's
    prefix, and what replaces it) is named `owner/repo#number:` instead.
    """
    replacements = list(joint) + [(f"{run_dir}/worktree/", ""), (f"{run_dir}/", ""), ("worktree/", "")]

    def clean(text: str) -> str:
        for prefix, replacement in replacements:
            text = text.replace(prefix, replacement)
        return text

    return Review(
        summary=clean(review.summary),
        findings=[
            Finding(**{name: clean(getattr(f, name)) for name in _FINDING_FIELDS}) for f in review.findings
        ],
        requirements=[Requirement(r.issue, r.status, clean(r.note)) for r in review.requirements],
        contributions=[
            dataclasses.replace(c, body=clean(c.body), title=clean(c.title), reason=clean(c.reason))
            for c in review.contributions
        ],
        knowledge_proposals=[clean(p) for p in review.knowledge_proposals],
        not_checked=[clean(n) for n in review.not_checked],
        forbids_ai_reviews=review.forbids_ai_reviews,
        policy_evidence=clean(review.policy_evidence),
    )


# What must never appear in a published review, besides the patterns the
# configuration forbids.
_PRIVATE = {
    "GitHub token": re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,})"),
    "API key": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    "local home path": re.compile(r"/(Users|home)/[\w.-]+"),
    "provider configuration": re.compile(r"\.(codex|claude|vibe)/|\.config/rene"),
}


def privacy_problems(text: str, forbidden: tuple[str, ...] = (), workspace: str | None = None) -> list[str]:
    """Names of the private patterns found in `text`: the built-in ones, the
    workspace's path, and the patterns the configuration forbids."""
    found = [name for name, pattern in _PRIVATE.items() if pattern.search(text)]
    if workspace and workspace in text:
        found.append("workspace path")
    found += [f"forbidden pattern {p!r}" for p in forbidden if re.search(p, text)]
    return found


@dataclass
class Header:
    """What every review states, for transparency and reproducibility."""

    repository: str  # owner/repo
    head_sha: str
    mode: str
    focus: str | None
    mode_source: str  # "requested" or "reviewer"
    provider: str
    model: str | None
    persona_sha: str
    ci: str
    ci_ignored: bool
    stack: str | None = None  # where the pull request stands in a stack
    joint: tuple[str, ...] = ()  # the pull requests reviewed jointly, as Markdown
    agents: tuple[str, ...] = ()  # the agents that ran the review, from the run itself


def and_list(names: list[str] | tuple[str, ...]) -> str:
    """'Claude', 'Claude and Codex', 'Claude, Codex and Mistral'."""
    names = list(dict.fromkeys(names))
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def signature(name: str, agents: tuple[str, ...]) -> str:
    """The reviewer signs; the agents that ran the review are named. Never
    written by the model: the tool builds it from what actually ran."""
    agents = tuple(a for a in agents if a)
    return f"— {name}" + (f" ⬢ Co-authored with {and_list(agents)}" if agents else "")


def _finding_markdown(number: int, f: Finding) -> str:
    lines = [f"{number}. **{f.title}**" + (f" (`{f.location}`)" if f.location else "") + f", {f.confidence}."]
    lines.append(f"   {f.problem}")
    if f.evidence:
        lines.append(f"   *Evidence:* {f.evidence}")
    if f.suggestion:
        lines.append(f"   *Suggestion:* {f.suggestion}")
    return "\n".join(lines)


def render(review: Review, header: Header, config: Config) -> str:
    """The review comment, in Markdown."""
    persona = config.persona_url(header.persona_sha)
    who = config.persona_url(header.persona_sha, f"{config.persona_dir}/README.md")
    commit = f"https://github.com/{header.repository}/commit/{header.head_sha}"
    chosen = f" (chosen by {config.name})" if header.mode_source == "reviewer" else ""
    method = header.mode + chosen + (f", focus: {header.focus}" if header.focus else "")
    provider = header.provider + (f", {header.model}" if header.model else "")
    ci = header.ci + (" (review requested anyway)" if header.ci_ignored else "")

    parts = [
        f"## Review by {config.name}\n",
        f"{config.name} is an AI agent of {config.organisation} ([who {config.name} is]({who})). "
        "This review is a comment: it neither approves nor blocks the pull request.\n",
        "| | |\n| --- | --- |\n"
        f"| Method | {method} |\n"
        f"| Commit | [`{header.head_sha[:7]}`]({commit}) |\n"
        f"| Provider | {provider} |\n"
        f"| Methodology | [{config.persona}@`{header.persona_sha[:7]}`]({persona}) |\n"
        f"| CI | {ci} |\n"
        + (f"| Stack | {header.stack} |\n" if header.stack else "")
        + (f"| Jointly with | {', '.join(header.joint)} |\n" if header.joint else ""),
        f"### Summary\n\n{review.summary}\n",
    ]
    if review.requirements:
        items = "\n".join(
            f"- [{r.issue}]({r.url}): **{REQUIREMENT_STATUS[r.status]}**." + (f" {r.note}" if r.note else "")
            for r in review.requirements
        )
        parts.append(f"### Requirements\n\n{items}\n")

    for kind, heading in KINDS.items():
        found = [f for f in review.findings if f.kind == kind]
        if found:
            items = "\n\n".join(_finding_markdown(i, f) for i, f in enumerate(found, start=1))
            parts.append(f"### {heading}\n\n{items}\n")

    if review.knowledge_proposals:
        parts.append("### Knowledge proposals\n\n" + "\n".join(f"- {p}" for p in review.knowledge_proposals) + "\n")
    if review.not_checked:
        parts.append("### Not checked\n\n" + "\n".join(f"- {n}" for n in review.not_checked) + "\n")

    parts.append(signature(config.name, header.agents) + "\n")
    return "\n".join(parts)
