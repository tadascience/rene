"""Mirror repositories and check out exact commits, away from any
working directory a person or another agent is using.

Each repository has one bare mirror. A review fetches the commit it
needs into the mirror, then adds a detached worktree at that commit.
"""

import io
import tarfile
from pathlib import Path

from rene import shell


def git(args: list[str], git_dir: Path | None = None, cwd: Path | None = None) -> str:
    prefix = ["git"] if git_dir is None else ["git", "--git-dir", str(git_dir)]
    return shell.run_text([*prefix, *args], cwd=cwd).strip()


def ensure_mirror(path: Path) -> Path:
    """Create an empty bare repository at `path`, unless it exists."""
    if not (path / "HEAD").exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        git(["init", "--quiet", "--bare", str(path)])
    return path


def fetch(mirror: Path, url: str, ref: str, local_ref: str, depth: int | None = None) -> str:
    """Fetch `ref` from `url` into the mirror as `local_ref` (only its last
    `depth` commits, if given).

    Returns the commit SHA that `local_ref` now points to.
    """
    shallow = [f"--depth={depth}"] if depth else []
    git(["fetch", "--quiet", "--force", *shallow, url, f"{ref}:{local_ref}"], git_dir=mirror)
    return git(["rev-parse", f"{local_ref}^{{commit}}"], git_dir=mirror)


def add_worktree(mirror: Path, path: Path, sha: str) -> Path:
    """Check out `sha` in a new, detached worktree at `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    git(["worktree", "add", "--quiet", "--detach", str(path), sha], git_dir=mirror)
    return path


def extract(mirror: Path, sha: str, paths: list[str], dest: Path) -> None:
    """Write the files under `paths` at commit `sha` into `dest`.

    Unlike a worktree, this leaves no Git metadata behind: only the
    files themselves.
    """
    archive = shell.run(["git", "--git-dir", str(mirror), "archive", "--format=tar", sha, *paths])
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(dest, filter="data")


def head(checkout: Path) -> str | None:
    """The commit checked out in a working directory, if it is a Git one."""
    try:
        return git(["rev-parse", "HEAD"], cwd=checkout)
    except shell.CommandError:
        return None
