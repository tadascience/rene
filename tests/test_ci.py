from rene import ci


def run(name, conclusion="SUCCESS", status="COMPLETED", started="2026-12-10T10:00:00Z", workflow="CI"):
    return {
        "__typename": "CheckRun",
        "workflowName": workflow,
        "name": name,
        "status": status,
        "conclusion": conclusion if status == "COMPLETED" else "",
        "startedAt": started,
        "detailsUrl": f"https://example.org/{name}",
    }


def test_no_checks_allows_review():
    status = ci.summarize([])
    assert status.overall == ci.NONE
    assert ci.allows_review(status)


def test_passing_neutral_and_skipped_runs_pass():
    status = ci.summarize([run("a"), run("b", "NEUTRAL"), run("c", "SKIPPED")])
    assert status.overall == ci.PASSED
    assert ci.allows_review(status)


def test_cancelled_run_blocks():
    # As on tadascience/shi#45, where a macOS job was cancelled after 30 minutes.
    status = ci.summarize([run("pixi (ubuntu-latest)"), run("pixi (macos-latest)", "CANCELLED")])
    assert status.overall == ci.FAILED
    assert not ci.allows_review(status)
    assert [c.name for c in status.blocking()] == ["CI / pixi (macos-latest)"]
    assert status.blocking()[0].detail == "CANCELLED"


def test_a_run_with_a_conclusion_has_finished():
    # GitHub sometimes keeps a finished run IN_PROGRESS, with its conclusion set.
    stale = run("ci-filter", status="IN_PROGRESS") | {"conclusion": "SUCCESS"}
    assert ci.summarize([stale]).overall == ci.PASSED


def test_failure_wins_over_pending():
    status = ci.summarize([run("a", "FAILURE"), run("b", status="IN_PROGRESS")])
    assert status.overall == ci.FAILED


def test_in_progress_run_is_pending():
    status = ci.summarize([run("a"), run("b", status="QUEUED")])
    assert status.overall == ci.PENDING
    assert not ci.allows_review(status)


def test_only_the_latest_run_of_a_check_counts():
    rerun = [
        run("a", "FAILURE", started="2026-12-10T10:00:00Z"),
        run("a", "SUCCESS", started="2026-12-10T11:00:00Z"),
    ]
    assert ci.summarize(rerun).overall == ci.PASSED
    assert ci.summarize(list(reversed(rerun))).overall == ci.PASSED


def test_same_job_name_in_two_workflows_are_two_checks():
    status = ci.summarize([run("test", workflow="A"), run("test", "FAILURE", workflow="B")])
    assert len(status.checks) == 2
    assert status.overall == ci.FAILED


def test_commit_statuses():
    def context(name, state):
        return {"__typename": "StatusContext", "context": name, "state": state, "targetUrl": ""}

    assert ci.summarize([context("lint", "SUCCESS")]).overall == ci.PASSED
    assert ci.summarize([context("lint", "PENDING")]).overall == ci.PENDING
    # A required check that has not reported yet.
    assert ci.summarize([context("lint", "EXPECTED")]).overall == ci.PENDING
    assert ci.summarize([context("lint", "ERROR")]).overall == ci.FAILED
