"""Providers run a review session. The reviewer depends on none of them.

A provider takes a prepared run directory and the reviewer's instructions, runs
one fresh, isolated session in it, and returns the session's JSON
output. Validation, rendering and publication stay in the tool.

- `codex`: OpenAI Codex (`codex exec`), in Codex's sandbox.
- `claude`: Claude Code (`claude -p`), restricted, in its sandbox.
- `vibe`: Mistral Vibe (`vibe --prompt-file`). Vibe has no sandbox, so its
  sessions only read files: deep reviews, which may run code, need another.

Every provider uses the subscription its CLI is logged in with, and none
of the user's own instructions, memories, plugins or MCP servers.
"""

import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

NAMES = ("codex", "claude", "vibe")
# The agent each provider runs, as reviews name it: "Co-authored with Claude".
AGENTS = {"codex": "Codex", "claude": "Claude", "vibe": "Mistral"}
TIMEOUT_SECONDS = 60 * 60
# Credentials a session must never see.
HIDDEN_VARIABLES = ("GH_TOKEN", "GITHUB_TOKEN", "RENE_GH_TOKEN")
# R reads the user's startup files when it starts, unless told otherwise.
# R users keep API keys in ~/.Renviron: a session that runs `Rscript -e ...`
# would load them all. These variables point R at an empty file instead.
R_STARTUP_VARIABLES = ("R_ENVIRON_USER", "R_PROFILE_USER")
R_STARTUP_FILE = "empty-r-startup"


@dataclass
class Event:
    """What a session is doing, as it runs: for progress, not for the review."""

    kind: str  # "message" (the reviewer's narration), "command" (started) or "command_done"
    text: str
    exit_code: int | None = None


@dataclass
class Session:
    """What a provider needs to run one review session."""

    run_dir: Path  # the session's working directory
    prompt: str
    schema: dict
    writable: bool  # deep reviews may write in the run directory
    effort: str  # "medium" or "high"
    model: str | None = None  # None: the provider's default
    name: str = "review"  # names the session's log directory: provider/<name>/
    progress: Callable[[Event], None] | None = None  # told what the session does, as it runs
    provider_home: Path | None = None  # the provider's configuration directory for the reviewer


@dataclass
class Result:
    output: object  # the JSON the session returned
    provider: str
    model: str | None
    # Strings the provider knows to be private (for example the email of the
    # account it is logged in with): a review that contains one is not published.
    private: list[str] = field(default_factory=list)
    agent: str | None = None  # the agent that ran the session (AGENTS), for the signature

    def contributor(self) -> dict:
        """Who contributed to the review, as run records keep it."""
        return {"agent": self.agent, "provider": self.provider, "model": self.model}


# Runs a session; raises ProviderError on failure.
Provider = Callable[[Session], Result]


class ProviderError(RuntimeError):
    pass


def get(name: str) -> Provider:
    if name == "codex":
        from rene.providers import codex

        return codex.run
    if name == "claude":
        from rene.providers import claude

        return claude.run
    if name == "vibe":
        from rene.providers import vibe

        return vibe.run
    raise ProviderError(f"unknown provider: {name} (one of {', '.join(NAMES)})")


def hide_r_startup_files(env: dict[str, str], work: Path) -> None:
    """Point R's user startup files (`~/.Renviron`, `~/.Rprofile`) at an
    empty file in the session's directory, so that R started by a session
    reads neither. Library paths already in the environment stay."""
    empty = work / R_STARTUP_FILE
    empty.write_text("")
    for name in R_STARTUP_VARIABLES:
        env[name] = str(empty)


def stream(
    args: list[str],
    env: dict[str, str],
    work: Path,
    label: str,
    on_line: Callable[[bytes], None],
    stdin: bytes | None = None,
    cwd: Path | None = None,
) -> None:
    """Run a provider's command, logging each line of its output to
    `work/events.jsonl` and passing it to `on_line`; its standard error goes
    to `work/stderr.txt`. Raises ProviderError if it fails or takes too long."""
    for name in HIDDEN_VARIABLES:
        env.pop(name, None)
    hide_r_startup_files(env, work)
    with open(work / "events.jsonl", "wb") as events, open(work / "stderr.txt", "wb") as stderr:
        try:
            process = subprocess.Popen(
                args,
                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=stderr,
                env=env,
                cwd=cwd,
            )
        except FileNotFoundError as error:
            raise ProviderError(f"{label} is not installed: `{args[0]}` was not found") from error
        timed_out = threading.Event()

        def stop():
            timed_out.set()
            process.kill()

        watchdog = threading.Timer(TIMEOUT_SECONDS, stop)
        watchdog.start()
        try:
            if stdin is not None:
                process.stdin.write(stdin)
                process.stdin.close()
            for line in process.stdout:
                events.write(line)
                events.flush()
                on_line(line)
            returncode = process.wait()
        finally:
            watchdog.cancel()
    if timed_out.is_set():
        raise ProviderError(f"{label} did not finish within {TIMEOUT_SECONDS // 60} minutes")
    if returncode != 0:
        raise ProviderError(f"{label} failed (exit {returncode}); see {work / 'stderr.txt'}")
