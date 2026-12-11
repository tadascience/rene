"""Comments on issues, and new issues, that a review contributes.

A review may find something that belongs elsewhere: an observation for a
design issue in another repository, or a problem that deserves its own
issue. The session proposes these contributions; the tool decides.

At review time, `check` keeps a contribution only if:

- its kind is enabled (`[publication] issue_comments`, `create_issues`);
- a comment targets an issue the session read in full (`context/issues/`);
- a new issue goes to the reviewed repository, a related one, or the
  repository of an issue the session read;
- the session reports that the target repository does not decline AI
  contributions (its policies are gathered before the session).

They are suggestions. `rene publish` posts the review, then only the
suggestions someone chooses (asked in a terminal, or `--contribute`),
after checking again: public and not archived, nothing private, not
already posted. The tool, not the model, adds the
reference to the review, the status and the signature.
"""

import re
from dataclasses import asdict, dataclass

KINDS = ("comment", "issue")
STATUS = {"established": "Established finding", "exploratory": "Exploratory suggestion"}
_ISSUE = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")
_REPOSITORY = re.compile(r"^[\w.-]+/[\w.-]+$")
_FIELDS = ["kind", "target", "title", "body", "status", "reason", "forbids_ai_contributions", "policy_evidence"]

SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": _FIELDS,
        "properties": {
            "kind": {"type": "string", "enum": list(KINDS)},
            # owner/repo#number for a comment, owner/repo for a new issue
            "target": {"type": "string"},
            "title": {"type": "string"},  # of a new issue; "" for a comment
            "body": {"type": "string"},
            "status": {"type": "string", "enum": list(STATUS)},
            "reason": {"type": "string"},  # why it belongs there; not published
            "forbids_ai_contributions": {"type": "boolean"},  # the target repository's policy
            "policy_evidence": {"type": "string"},
        },
    },
}


class Invalid(ValueError):
    pass


@dataclass
class Contribution:
    kind: str
    target: str
    title: str
    body: str
    status: str
    reason: str
    forbids_ai_contributions: bool
    policy_evidence: str
    problem: str | None = None  # why the tool will not publish it
    url: str | None = None  # once published

    @property
    def repository(self) -> str:
        return self.target.split("#")[0]

    @property
    def number(self) -> int | None:
        m = _ISSUE.match(self.target)
        return int(m.group(2)) if m else None

    def describe(self) -> str:
        what = f"comment on {self.target}" if self.kind == "comment" else f"new issue in {self.target}: {self.title}"
        return f"{what} ({self.status})"

    def to_json(self) -> dict:
        return asdict(self)


def parse(data: object) -> list[Contribution]:
    if not isinstance(data, list):
        raise Invalid("contributions must be a list")
    found = []
    for i, raw in enumerate(data, start=1):
        if not isinstance(raw, dict):
            raise Invalid(f"contribution {i} must be an object")
        for name in _FIELDS:
            expected = bool if name == "forbids_ai_contributions" else str
            if not isinstance(raw.get(name), expected):
                raise Invalid(f"contribution {i}: {name} must be a {expected.__name__}")
        if raw["kind"] not in KINDS:
            raise Invalid(f"contribution {i}: unknown kind {raw['kind']!r}")
        if raw["status"] not in STATUS:
            raise Invalid(f"contribution {i}: unknown status {raw['status']!r}")
        target = raw["target"].strip()
        if not (_ISSUE if raw["kind"] == "comment" else _REPOSITORY).match(target):
            form = "owner/repo#number" if raw["kind"] == "comment" else "owner/repo"
            raise Invalid(f"contribution {i}: target must be {form}, not {target!r}")
        if not raw["body"].strip():
            raise Invalid(f"contribution {i}: body is empty")
        if raw["kind"] == "issue" and not raw["title"].strip():
            raise Invalid(f"contribution {i}: a new issue needs a title")
        values = {name: raw[name].strip() if isinstance(raw[name], str) else raw[name] for name in _FIELDS}
        values["target"] = target
        found.append(Contribution(**values))
    return found


def load(data: list[dict]) -> list[Contribution]:
    return [Contribution(**item) for item in data]


def check(
    contributions: list[Contribution],
    *,
    comments: bool,
    issues: bool,
    read: set[str],
    repositories: set[str],
) -> list[Contribution]:
    """Set `problem` on each contribution the tool will not publish."""
    read = {r.lower() for r in read}
    repositories = {r.lower() for r in repositories}
    seen = set()
    for c in contributions:
        key = (c.kind, c.target.lower(), c.title.lower())
        if c.kind == "comment" and not comments:
            c.problem = "comments on issues are turned off ([publication] issue_comments)"
        elif c.kind == "issue" and not issues:
            c.problem = "opening issues is turned off ([publication] create_issues)"
        elif c.kind == "comment" and c.target.lower() not in read:
            c.problem = "the session did not read this issue"
        elif c.kind == "issue" and c.target.lower() not in repositories:
            c.problem = "not a repository of this review: the reviewed one, a related one, or one whose issue was read"
        elif c.forbids_ai_contributions:
            c.problem = f"{c.repository} declines AI contributions, or the reviewer is unsure: {c.policy_evidence}"
        elif key in seen:
            c.problem = "proposed twice"
        seen.add(key)
    return contributions


def render_for(c: Contribution, config, record: dict, review_url: str | None) -> str:
    """`render`, with what a run's record and the configuration say."""
    from rene.review import signature  # review imports this module

    agents = tuple(x.get("agent") for x in record.get("contributors", []) if x.get("agent"))
    return render(
        c,
        name=config.name,
        organisation=config.organisation,
        who=config.persona_url(record["persona_sha"], f"{config.persona_dir}/README.md"),
        pull_request=record["pull_request"],
        sha=record["head_sha"],
        review_url=review_url,
        signature=signature(config.name, agents),
    )


def preview(items: list[Contribution], config, record: dict) -> str:
    """What `rene publish` would post, for the run directory."""
    if not items:
        return "No contributions.\n"
    parts = []
    for number, c in enumerate(items, start=1):
        state = f"not offered: {c.problem}" if c.problem else "suggested: posted only if you choose it"
        title = f"\n\n**{c.title}**" if c.kind == "issue" else ""
        parts.append(
            f"# {number}. {c.describe()}: {state}\n\nWhy: {c.reason}{title}\n\n{render_for(c, config, record, None)}"
        )
    return "\n\n".join(parts)


def marker(pull_request: str, sha: str) -> str:
    """A hidden mark, so that the same contribution is never posted twice."""
    return f"<!-- rene: {pull_request}@{sha[:12]} -->"


def render(
    c: Contribution,
    *,
    name: str,
    organisation: str,
    who: str,
    pull_request: str,
    sha: str,
    review_url: str | None,
    signature: str,
) -> str:
    """The comment or issue body, as published."""
    review = f"[{name}'s review]({review_url})" if review_url else f"{name}'s review"
    m = re.match(r"^https://github\.com/([^/]+/[^/]+)/pull/(\d+)", pull_request)
    reviewed = f"{m.group(1)}#{m.group(2)}" if m else pull_request
    return (
        f"{c.body}\n\n"
        "---\n\n"
        f"*{STATUS[c.status]}*, from {review} of {reviewed} at commit `{sha[:7]}`. "
        f"{name} is an AI agent of {organisation} ([who {name} is]({who})).\n\n"
        f"{signature}\n\n"
        f"{marker(pull_request, sha)}\n"
    )
