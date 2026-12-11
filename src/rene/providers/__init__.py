"""Providers run a review session. The reviewer depends on none of them.

A provider takes a prepared run directory and the reviewer's instructions, runs
one fresh, isolated session in it, and returns the session's JSON
output. Validation, rendering and publication stay in the tool.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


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


# Runs a session; raises ProviderError on failure.
Provider = Callable[[Session], Result]


class ProviderError(RuntimeError):
    pass


def get(name: str) -> Provider:
    if name == "codex":
        from rene.providers import codex

        return codex.run
    raise ProviderError(f"unknown provider: {name}")
