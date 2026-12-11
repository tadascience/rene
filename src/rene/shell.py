"""Run external commands (git, gh) and report their failures clearly."""

import os
import subprocess
from pathlib import Path


class CommandError(RuntimeError):
    """An external command exited with a non-zero status."""


def english_env() -> dict[str, str]:
    """The current environment, with messages in English.

    Tools such as git translate their messages. English keeps output,
    logs and error messages quotable as they are.
    """
    env = dict(os.environ)
    env["LANGUAGE"] = "en"
    return env


def run(args: list[str], cwd: Path | None = None, input: bytes | None = None) -> bytes:
    """Run a command and return its standard output as bytes.

    Raises CommandError, with the command's standard error, when it fails.
    """
    result = subprocess.run(
        args,
        cwd=cwd,
        input=input,
        capture_output=True,
        env=english_env(),
    )
    if result.returncode != 0:
        message = result.stderr.decode(errors="replace").strip()
        raise CommandError(f"`{' '.join(args)}` failed: {message}")
    return result.stdout


def run_text(args: list[str], cwd: Path | None = None) -> str:
    """Run a command and return its standard output as text."""
    return run(args, cwd=cwd).decode()
