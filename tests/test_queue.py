import json

from rene import cli, critical, queue, runs

PASSED = [{"__typename": "CheckRun", "name": "t", "status": "COMPLETED", "conclusion": "SUCCESS"}]
FAILED = [{"__typename": "CheckRun", "name": "t", "status": "COMPLETED", "conclusion": "FAILURE"}]
RUNNING = [{"__typename": "CheckRun", "name": "t", "status": "IN_PROGRESS", "conclusion": ""}]


def pr(number, head=None, updated="2026-12-10T10:00:00Z", checks=PASSED, draft=False, author="romainfrancois",
       lines=10, paths=("src/a.cpp",), reviews=()):
    return {
        "number": number,
        "title": f"PR {number}",
        "url": f"https://github.com/acme/widget/pull/{number}",
        "author": {"login": author},
        "isDraft": draft,
        "headRefOid": head or f"{number:040d}",
        "baseRefName": "main",
        "updatedAt": updated,
        "additions": lines,
        "deletions": 0,
        "files": [{"path": p} for p in paths],
        "reviews": [{"author": {"login": login}, "commit": {"oid": oid}} for login, oid in reviews],
        "statusCheckRollup": checks,
    }


def no_rules(base):
    return []


def groups(items):
    return [(i.number, i.group) for i in items]


def test_groups_and_order():
    prs = [
        pr(1, draft=True),
        pr(2, checks=FAILED),
        pr(3, checks=RUNNING),
        pr(4, head="a" * 40, reviews=[("rene-tada", "a" * 40)]),
        pr(5, updated="2026-12-09T10:00:00Z", reviews=[("rene-tada", "b" * 40)]),  # new commits since
        pr(6, updated="2026-12-10T12:00:00Z"),
        pr(7, updated="2026-12-08T12:00:00Z"),
        pr(8, checks=[]),  # no CI at all
    ]
    items = queue.prioritize(prs, no_rules, set(), "rene-tada")
    assert groups(items) == [
        (7, "to review"),  # new, same size: waiting longest first
        (8, "to review"),
        (6, "to review"),
        (5, "to review"),  # re-review after new commits comes after new ones
        (3, "waiting"),
        (2, "blocked"),
        (4, "up to date"),
        (1, "draft"),
    ]
    assert items[3].reason == "new commits since the last review"


def test_reviews_by_others_do_not_count():
    [item] = queue.prioritize([pr(1, head="a" * 40, reviews=[("someone", "a" * 40)])], no_rules, set(), "rene-tada")
    assert item.group == "to review" and not item.reviewed_before


def test_quick_wins_first():
    items = queue.prioritize([pr(1, lines=300), pr(2, lines=5), pr(3, lines=40)], no_rules, set(), "rene-tada")
    assert [i.number for i in items] == [2, 3, 1]


def test_likely_methods_come_from_declared_critical_paths():
    rules = critical.parse('[[critical]]\npaths = ["hera/"]\nreason = "used by the widgets"\nreview = "ecosystem"\n')
    seen = []

    def rules_for(base):
        seen.append(base)
        return rules

    big = pr(1, lines=800)
    hera = pr(2, paths=["hera/R/comm.R"])
    small = pr(3)
    items = {i.number: i for i in queue.prioritize([big, hera, small], rules_for, set(), "rene-tada")}
    assert items[1].mode == "deep" and items[1].mode_reasons == ["large change (800 lines)"]
    assert items[2].mode == "ecosystem" and items[2].mode_reasons == ["hera/R/comm.R: used by the widgets"]
    assert items[3].mode == "casual"
    assert items[3].command("acme/widget") == "rene review acme/widget#3 --dry-run"
    assert items[3].command(None) == "rene review 3 --dry-run"
    assert seen == ["main", "main", "main"]


def test_local_dry_runs(tmp_path):
    for name, record in {
        "a": {"repository": "acme/widget", "stage": "reviewed", "head_sha": "h1"},
        "b": {"repository": "acme/widget", "stage": "context", "head_sha": "h2"},
        "c": {"repository": "other/repo", "stage": "reviewed", "head_sha": "h3"},
    }.items():
        (tmp_path / name).mkdir()
        (tmp_path / name / "run.json").write_text(json.dumps(record))
    assert queue.local_dry_run_heads(tmp_path, "acme/widget") == {"h1"}


def test_rene_queue_from_a_checkout(tmp_path):
    answers = {
        ("repo", "view"): json.dumps({"nameWithOwner": "acme/widget"}),
        ("pr", "list"): json.dumps([pr(1), pr(2, checks=FAILED)]),
        ("api", "repos/acme/widget/contents/.github/review.toml?ref=main"): "",
    }
    calls = []

    def gh(args, cwd):
        calls.append((args, cwd))
        return answers[tuple(args[:2])]

    out: list[str] = []
    env = cli.Environment(gh=gh, layout=runs.Layout(tmp_path / "rene"), caller_dir=tmp_path, out=out.append, err=out.append)
    assert cli.main(["queue"], env) == cli.OK
    assert calls[0] == (["repo", "view", "--json", "nameWithOwner"], tmp_path)
    text = out[0]
    assert text.startswith("acme/widget: 2 open pull requests")
    # Inside the checkout, the number is enough.
    assert "1. #1 PR 1" in text and "$ rene review 1 --dry-run" in text
    assert "Blocked:\n  #2 PR 2 (CI failed: t)" in text

    # Another repository, named: the full reference.
    out.clear()
    assert cli.main(["queue", "acme/widget"], env) == cli.OK
    assert "$ rene review acme/widget#1 --dry-run" in out[0]


def test_empty_queue(tmp_path):
    out: list[str] = []
    env = cli.Environment(gh=lambda args, cwd: "[]", layout=runs.Layout(tmp_path), caller_dir=tmp_path, out=out.append)
    assert cli.main(["queue", "acme/widget"], env) == cli.OK
    assert out == ["acme/widget: no open pull requests."]
