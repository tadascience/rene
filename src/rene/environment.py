"""The reviewed project's environment, installed before a deep session.

Deep sessions build and run the code, but have no network: installing
the tools a project needs must happen before. Projects declare them in
a pixi environment (`pixi.toml` and `pixi.lock`); the tool installs it
in the worktree, as locked, with the network and without the reviewer's
credentials. This only happens once running the code is allowed: an
installation may build packages from source.
"""

import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from rene.shell import english_env

TIMEOUT = 30 * 60
LOG = "environment.log"
# The installation runs code from the pull request (build backends of
# source packages), outside any sandbox: it gets only what installing
# needs, never credentials.
PASSED = {
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "TERM", "LANG", "LANGUAGE",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
    "PIXI_HOME", "PIXI_CACHE_DIR", "RATTLER_CACHE_DIR", "XDG_CACHE_HOME", "XDG_DATA_HOME",
}  # fmt: skip


def install_env() -> dict[str, str]:
    return {k: v for k, v in english_env().items() if k in PASSED or k.startswith("LC_")}


@dataclass
class Installation:
    tool: str
    command: list[str]
    ok: bool
    detail: str  # why it failed, or how long it took

    def as_record(self) -> dict:
        return {"tool": self.tool, "command": " ".join(self.command), "ok": self.ok, "detail": self.detail}


def declared(worktree: Path) -> list[str] | None:
    """The command installing the declared environment, if any."""
    if (worktree / "pixi.lock").exists() and (
        (worktree / "pixi.toml").exists() or "[tool.pixi" in _read(worktree / "pyproject.toml")
    ):
        return ["pixi", "install", "--frozen"]
    return None


def _read(path: Path) -> str:
    try:
        return path.read_text()
    except OSError:
        return ""


def install(
    worktree: Path, run_dir: Path, runner=subprocess.run, which=shutil.which, timeout: int = TIMEOUT
) -> Installation | None:
    command = declared(worktree)
    if command is None:
        return None
    if which(command[0]) is None:
        return Installation(command[0], command, False, f"{command[0]} is not installed on this machine")
    env = install_env()
    started = time.monotonic()
    with open(run_dir / LOG, "w") as log:
        try:
            result = runner(command, cwd=worktree, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
        except subprocess.TimeoutExpired:
            return Installation(command[0], command, False, f"stopped after {timeout // 60} minutes")
        except OSError as error:
            return Installation(command[0], command, False, str(error))
    seconds = round(time.monotonic() - started)
    if result.returncode != 0:
        return Installation(command[0], command, False, f"failed (exit status {result.returncode}), see {LOG}")
    return Installation(command[0], command, True, f"{seconds} s")


NOT_INSTALLED = "the context was only prepared"


def markdown(installed: Installation | None, not_installed: str | None = None) -> str:
    lines = ["# Environment\n"]
    if not_installed:
        lines.append(f"Not installed: {not_installed}.\n")
    elif installed is None:
        lines.append(
            "The project declares no environment the tool knows how to install (a pixi `pixi.toml` "
            "with its `pixi.lock`). There is no network: build and test with what is available, and "
            "report what could not run.\n"
        )
    elif installed.ok:
        lines.append(
            f"Installed before the session, with `{' '.join(installed.command)}` in `worktree/` "
            f"({installed.detail}). There is no network now: run the project's tasks with "
            "`pixi run --frozen <task>`, which uses the installed environment as it is.\n"
        )
    else:
        lines.append(
            f"Installing it with `{' '.join(installed.command)}` did not succeed: {installed.detail}. "
            f"`{LOG}` has its output. There is no network: say in the review what could not run because "
            "of it, and do not report it as a defect of the pull request unless its own changes cause it.\n"
        )
    return "\n".join(lines)
