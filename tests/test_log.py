import json
from datetime import date

from rene import cli, log
from rene.terminal import Style


def make_run(runs, name, record, suggestions=None):
    d = runs / name
    d.mkdir(parents=True)
    (d / "run.json").write_text(json.dumps(record))
    if suggestions is not None:
        (d / "contributions.json").write_text(json.dumps(suggestions))
    return d


BASE = {
    "pull_request": "https://github.com/acme/widget/pull/7", "repository": "acme/widget", "number": 7,
    "head_sha": "c" * 40, "author": "ada", "mode": "casual", "mode_source": "reviewer", "persona_ref": "main",
    "persona_sha": "b" * 40, "ci": "passed", "issues": ["acme/widget#3"],
}  # fmt: skip


def workspace(tmp_path):
    runs = tmp_path / "runs"
    make_run(runs, "a-context", dict(BASE, created_at="2026-12-09T10:00:00+00:00", stage="context"))
    make_run(
        runs,
        "b-old-published",
        dict(BASE, created_at="2026-12-10T10:00:00+00:00", stage="published", provider="Codex", model="gpt",
             published_url="https://github.com/acme/widget/pull/7#r1", findings=2),
    )  # fmt: skip
    make_run(
        runs,
        "c-new",
        dict(BASE, created_at="2026-12-11T09:00:00+00:00", stage="published", repository="acme/other",
             contributors=[{"agent": "Claude", "provider": "Claude Code", "model": "m"}],
             published_url="https://x/r2",
             published=[{"kind": "review", "target": "p", "url": "https://x/r2"},
                        {"kind": "comment", "target": "acme/shi#12", "url": "https://x/c1"}]),
        [
            {"kind": "comment", "target": "acme/shi#12", "title": "", "status": "established", "reason": "r",
             "problem": None, "url": "https://x/c1"},
            {"kind": "issue", "target": "acme/shi", "title": "T", "status": "exploratory", "reason": "r",
             "problem": None, "url": None},
            {"kind": "comment", "target": "acme/shi#9", "title": "", "status": "exploratory", "reason": "r",
             "problem": "the session did not read this issue", "url": None},
        ],
    )  # fmt: skip
    make_run(runs, "d-refused", dict(BASE, created_at="2026-12-11T10:00:00+00:00", stage="reviewed", forbids_ai_reviews=True))
    (runs / "e-broken").mkdir()
    return runs


def test_entries_and_filters(tmp_path):
    runs = workspace(tmp_path)
    found = log.entries(runs, log.Filter())
    assert [e["run"] for e in found] == ["b-old-published", "c-new", "d-refused"]  # no context-only, no broken
    assert len(log.entries(runs, log.Filter(everything=True))) == 4
    assert [e["run"] for e in log.entries(runs, log.Filter(since=date(2026, 12, 11)))] == ["c-new", "d-refused"]
    assert [e["run"] for e in log.entries(runs, log.Filter(repository="ACME/other"))] == ["c-new"]

    old, new, refused = found
    assert old["contributors"] == [{"agent": "Codex", "provider": "Codex", "model": "gpt"}]
    assert old["published"] == [{"kind": "review", "target": BASE["pull_request"], "url": "https://github.com/acme/widget/pull/7#r1"}]
    assert old["outcome"] == "published" and old["method_chosen_by"] == "reviewer" and old["issues_read"] == ["acme/widget#3"]
    assert [p["kind"] for p in new["published"]] == ["review", "comment"]
    posted, pending, unoffered = new["suggestions"]
    assert posted["url"] and pending["offered"] and not pending["url"] and pending["title"] == "T"
    assert not unoffered["offered"] and unoffered["not_offered_because"] == "the session did not read this issue"
    assert refused["outcome"] == "reviewed, not published: the repository may decline AI reviews"


def test_formats(tmp_path):
    items = log.entries(workspace(tmp_path), log.Filter())
    data = json.loads(log.as_json(items))
    assert data["version"] == log.VERSION and len(data["runs"]) == 3
    text = "\n".join(log.as_text(items, Style()))
    assert "acme/other#7@ccccccc  casual (chosen)  Claude (m)" in text
    assert "comment: https://x/c1" in text and "1 suggestion(s) not posted: 2. acme/shi" in text
    assert log.as_text([], Style()) == ["No reviews."]


def test_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("RENE_WORKSPACE", str(tmp_path))
    workspace(tmp_path)
    out = []
    env = cli.Environment(out=out.append, style=Style())
    assert cli.main(["log", "--json", "--since", "2026-12-11"], env) == cli.OK
    assert [r["run"] for r in json.loads(out[0])["runs"]] == ["c-new", "d-refused"]
