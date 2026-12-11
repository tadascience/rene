"""Summarise the CI checks of a pull request's head commit.

GitHub reports two kinds of checks in a pull request's
`statusCheckRollup`:

- check runs (GitHub Actions jobs and other apps), with a `status` and,
  once completed, a `conclusion`;
- commit statuses (older integrations), with a single `state`.

Both are reduced here to one of three states: passed, failed or
pending.
"""

from dataclasses import dataclass

PASSED = "passed"
FAILED = "failed"
PENDING = "pending"
NONE = "none"  # overall status when a commit has no checks at all

# Conclusions of a completed check run that do not block a review.
_PASSING_CONCLUSIONS = {"SUCCESS", "NEUTRAL", "SKIPPED"}


@dataclass(frozen=True)
class Check:
    name: str
    state: str  # PASSED, FAILED or PENDING
    detail: str  # GitHub's own conclusion or state, for example CANCELLED
    url: str


@dataclass(frozen=True)
class CiStatus:
    overall: str  # PASSED, FAILED, PENDING or NONE
    checks: list[Check]

    def blocking(self) -> list[Check]:
        """The checks that keep the overall status from passing."""
        return [check for check in self.checks if check.state != PASSED]


def classify(raw: dict) -> Check:
    """Turn one entry of `statusCheckRollup` into a Check."""
    if raw.get("__typename") == "StatusContext":
        name = raw.get("context", "")
        detail = raw.get("state", "")
        if detail == "SUCCESS":
            state = PASSED
        elif detail in {"PENDING", "EXPECTED"}:
            state = PENDING
        else:  # FAILURE, ERROR
            state = FAILED
        url = raw.get("targetUrl") or ""
    else:  # CheckRun
        workflow = raw.get("workflowName") or ""
        name = f"{workflow} / {raw.get('name', '')}" if workflow else raw.get("name", "")
        # A conclusion means the run has finished, even when GitHub still
        # reports it as in progress (seen on jupyter-xeus/xeus-r#316).
        conclusion = raw.get("conclusion") or ""
        if conclusion:
            detail = conclusion
            state = PASSED if conclusion in _PASSING_CONCLUSIONS else FAILED
        else:
            state = PENDING
            detail = raw.get("status", "")
        url = raw.get("detailsUrl") or ""
    return Check(name=name, state=state, detail=detail, url=url)


def _started(raw: dict) -> str:
    # ISO 8601 timestamps in UTC compare correctly as strings.
    return raw.get("startedAt") or raw.get("createdAt") or ""


def latest_only(rollup: list[dict]) -> list[dict]:
    """Keep only the most recent run of each check.

    A re-run job appears again under the same name. Only its latest run
    says whether the commit passes.
    """
    latest: dict[tuple, dict] = {}
    for raw in rollup:
        key = (raw.get("__typename"), raw.get("workflowName"), raw.get("name"), raw.get("context"))
        if key not in latest or _started(raw) >= _started(latest[key]):
            latest[key] = raw
    return list(latest.values())


def summarize(rollup: list[dict]) -> CiStatus:
    """The overall CI status of a commit, from its `statusCheckRollup`."""
    checks = [classify(raw) for raw in latest_only(rollup)]
    states = {check.state for check in checks}
    if not checks:
        overall = NONE
    elif FAILED in states:
        overall = FAILED
    elif PENDING in states:
        overall = PENDING
    else:
        overall = PASSED
    return CiStatus(overall=overall, checks=checks)


def allows_review(status: CiStatus) -> bool:
    """Whether the reviewer reviews a commit with this CI status.

    A commit without any checks can be reviewed: the review says so.
    """
    return status.overall in {PASSED, NONE}
