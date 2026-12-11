"""Where the reviewer keeps mirrors and runs on disk.

Everything lives under the workspace (`rene.toml`: `[paths] workspace`,
overridden by `RENE_WORKSPACE`):

    <workspace>/mirrors/<owner>/<repo>.git   bare mirrors
    <workspace>/runs/<run id>/               one directory per review
        worktree/    the code at the reviewed commit
        context/     what the review session reads besides the code
        prompt.md    the reviewer's instructions for the session
        run.json     what was reviewed, how, and with which revisions
"""

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


@dataclass(frozen=True)
class Layout:
    root: Path  # the workspace

    @classmethod
    def for_workspace(cls, workspace: Path) -> "Layout":
        return cls(Path(os.environ.get("RENE_WORKSPACE") or workspace))

    def mirror(self, owner: str, repo: str) -> Path:
        return self.root / "mirrors" / owner / f"{repo}.git"

    def new_run(self, owner: str, repo: str, number: int, sha: str, now: datetime | None = None) -> Path:
        now = now or datetime.now(UTC)
        run_id = f"{owner}-{repo}-{number}-{sha[:7]}-{now:%Y%m%dT%H%M%SZ}"
        (self.root / "runs").mkdir(parents=True, exist_ok=True)
        # Runs started within the same second get a suffix: -2, -3, ...
        path, n = self.root / "runs" / run_id, 1
        while True:
            try:
                path.mkdir()
                return path
            except FileExistsError:
                n += 1
                path = self.root / "runs" / f"{run_id}-{n}"


def write_record(run_dir: Path, record: dict) -> Path:
    path = run_dir / "run.json"
    path.write_text(json.dumps(record, indent=2) + "\n")
    return path
