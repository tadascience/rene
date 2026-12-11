"""`rene log`: what the reviewer did, from the runs in the workspace.

GitHub shows what was published. The runs also know what it does not:
the agents and models that ran each review, the method and who chose it,
reviews never published (dry runs, refusals), and the suggested
contributions to issues that were not posted. A journal, a retrospective
or another agent reads them with `rene log --json`.

The JSON format is versioned (`version`): fields may be added, but a
field's meaning only changes with a new version.
"""

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

VERSION = 1
# Runs recorded before contributors named their agent: the agent of each provider.
_AGENT_OF_PROVIDER = {"Codex": "Codex", "Claude Code": "Claude", "Mistral Vibe": "Mistral"}


def outcome(record: dict) -> str:
    """What became of a run."""
    if record.get("published_url"):
        return "published"
    if record.get("stage") == "reviewed":
        if record.get("privacy_problems"):
            return "reviewed, not publishable: private content"
        if record.get("head_moved_to"):
            return "reviewed, not published: the pull request moved on"
        if record.get("forbids_ai_reviews"):
            return "reviewed, not published: the repository may decline AI reviews"
        return "reviewed, not published"
    if record.get("stage") == "assessed":
        recommendation = (record.get("assessment") or "").replace("_", " ")
        return f"assessed before running the code, not run (recommendation: {recommendation})"
    return "context only"


def _suggestions(run_dir: Path) -> list[dict]:
    path = run_dir / "contributions.json"
    if not path.exists():
        return []
    found = []
    for number, c in enumerate(json.loads(path.read_text()), start=1):
        found.append(
            {
                "number": number,
                "kind": c.get("kind"),
                "target": c.get("target"),
                "title": c.get("title") or None,
                "status": c.get("status"),
                "reason": c.get("reason"),
                "offered": not c.get("problem"),
                "not_offered_because": c.get("problem"),
                "url": c.get("url"),
            }
        )
    return found


def entry(run_dir: Path) -> dict | None:
    """One run, as `rene log --json` gives it; None if it has no record."""
    try:
        record = json.loads((run_dir / "run.json").read_text())
    except (OSError, json.JSONDecodeError):
        return None
    published = record.get("published")
    if published is None and record.get("published_url"):  # runs from before `published`
        published = [{"kind": "review", "target": record.get("pull_request"), "url": record["published_url"]}]
    contributors = record.get("contributors")
    if contributors is None and record.get("provider"):
        provider = record["provider"]
        contributors = [{"agent": _AGENT_OF_PROVIDER.get(provider), "provider": provider, "model": record.get("model")}]
    return {
        "run": run_dir.name,
        "started_at": record.get("created_at"),
        "pull_request": record.get("pull_request"),
        "repository": record.get("repository"),
        "number": record.get("number"),
        "commit": record.get("head_sha"),
        "author": record.get("author"),
        "method": record.get("mode"),
        "method_chosen_by": record.get("mode_source"),  # "requested" or "reviewer"
        "focus": record.get("focus"),
        "stack": record.get("stack"),
        "ci": record.get("ci"),
        "contributors": contributors or [],
        "persona": {"ref": record.get("persona_ref"), "commit": record.get("persona_sha")},
        "issues_read": record.get("issues", []),
        "findings": record.get("findings"),
        "outcome": outcome(record),
        "published": published or [],
        "suggestions": _suggestions(run_dir),
    }


@dataclass
class Filter:
    since: date | None = None
    repository: str | None = None
    everything: bool = False  # include runs that only prepared the context

    def keeps(self, item: dict) -> bool:
        if not self.everything and item["outcome"] == "context only":
            return False
        if self.repository and (item["repository"] or "").lower() != self.repository.lower():
            return False
        if self.since:
            try:
                started = datetime.fromisoformat(item["started_at"]).date()
            except (TypeError, ValueError):
                return False
            if started < self.since:
                return False
        return True


def entries(runs_dir: Path, keep: Filter) -> list[dict]:
    """The runs, oldest first."""
    if not runs_dir.is_dir():
        return []
    found = [e for d in sorted(runs_dir.iterdir()) if d.is_dir() and (e := entry(d)) and keep.keeps(e)]
    return sorted(found, key=lambda e: e["started_at"] or "")


def as_json(items: list[dict]) -> str:
    return json.dumps({"version": VERSION, "runs": items}, indent=2, ensure_ascii=False) + "\n"


def as_text(items: list[dict], style) -> list[str]:
    s = style
    if not items:
        return ["No reviews."]
    lines = []
    for e in items:
        agents = ", ".join(
            (c.get("agent") or c.get("provider") or "?") + (f" ({c['model']})" if c.get("model") else "")
            for c in e["contributors"]
        )
        when = (e["started_at"] or "")[:16].replace("T", " ")
        target = f"{e['repository']}#{e['number']}@{(e['commit'] or '')[:7]}"
        method = f"{e['method']}" + (" (chosen)" if e["method_chosen_by"] == "reviewer" else "")
        lines.append(f"{s(when, 'dim')}  {s(target, 'bold')}  {method}  {agents or '-'}")
        color = "green" if e["outcome"] == "published" else "yellow"
        lines.append(f"    {s(e['outcome'], color)}")
        for p in e["published"]:
            lines.append(f"    {p['kind']}: {p['url']}")
        offered = [x for x in e["suggestions"] if x["offered"] and not x["url"]]
        if offered:
            listed = ", ".join(f"{x['number']}. {x['target']}" for x in offered)
            lines.append(f"    {len(offered)} suggestion(s) not posted: {listed}")
    return lines
