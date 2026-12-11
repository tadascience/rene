"""Run a review session with OpenAI Codex (`codex exec`).

Uses the existing Codex subscription login, but the reviewer's own Codex
home (`rene.toml`: `[paths] codex_home`, or `RENE_CODEX_HOME`), which
holds only a link to the login. The user's own Codex configuration and global
instructions are not loaded: they point at private material.

The session is fresh and not saved (`--ephemeral`), has no web search,
apps, plugins or memories, and runs in Codex's sandbox: read-only, or
writable in the run directory only for deep reviews. The sandbox has no
network access.
"""

import json
import os
import re
from pathlib import Path

from rene.providers import AGENTS, Event, ProviderError, Result, Session, stream
from rene.shell import english_env

DEFAULT_MODEL = "gpt-6.2-sol"


def codex_home(configured: Path | None = None) -> Path:
    default = configured or Path.home() / ".config" / "rene" / "codex"
    return Path(os.environ.get("RENE_CODEX_HOME") or default)


def ensure_home(home: Path, user_home: Path = Path.home() / ".codex") -> Path:
    """Create the reviewer's Codex home, linked to the existing login."""
    home.mkdir(parents=True, exist_ok=True)
    auth = home / "auth.json"
    if not auth.exists():
        login = user_home / "auth.json"
        if not login.exists():
            raise ProviderError("Codex is not logged in: run `codex login` first.")
        auth.symlink_to(login)
    return home


def command(session: Session, schema_path: Path, last_message: Path) -> list[str]:
    return [
        "codex", "exec",
        "--cd", str(session.run_dir),
        "--sandbox", "workspace-write" if session.writable else "read-only",
        "--ephemeral",
        "--skip-git-repo-check",
        "--ignore-user-config",
        "--model", session.model or DEFAULT_MODEL,
        "--config", f'model_reasoning_effort="{session.effort}"',
        "--config", 'approval_policy="never"',
        "--config", 'web_search="disabled"',
        "--disable", "apps",
        "--disable", "plugins",
        "--disable", "memories",
        "--disable", "goals",
        "--output-schema", str(schema_path),
        "--output-last-message", str(last_message),
        "--json",
        "-",  # the prompt comes from standard input
    ]  # fmt: skip


def run(session: Session) -> Result:
    home = ensure_home(codex_home(session.provider_home))
    work = session.run_dir / "provider" / session.name
    work.mkdir(parents=True, exist_ok=True)
    schema_path = work / "schema.json"
    schema_path.write_text(json.dumps(session.schema, indent=2))
    last_message = work / "last-message.json"

    env = english_env()
    env["CODEX_HOME"] = str(home)

    def on_line(line: bytes) -> None:
        # Codex writes one JSON event per line.
        if session.progress and (event := progress_event(line)):
            session.progress(event)

    stream(command(session, schema_path, last_message), env, work, "Codex", on_line, session.prompt.encode())
    try:
        output = json.loads(last_message.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise ProviderError(f"Codex returned no valid JSON; see {last_message}") from error
    model = session.model or DEFAULT_MODEL
    return Result(output=output, provider="Codex", model=model, agent=AGENTS["codex"])


_SHELL_WRAPPER = re.compile(r"""^/bin/(?:ba|z)?sh -lc (['"])(.*)\1$""", re.DOTALL)


def progress_event(line: bytes) -> Event | None:
    """A Codex JSON event, as a provider-neutral progress event."""
    try:
        data = json.loads(line)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    item = data.get("item") or {}
    kind = item.get("type")
    if data.get("type") == "item.completed" and kind == "agent_message":
        return Event("message", item.get("text", "").strip())
    if kind == "command_execution":
        text = item.get("command", "")
        if m := _SHELL_WRAPPER.match(text):
            text = m.group(2)
        if data.get("type") == "item.started":
            return Event("command", text)
        if data.get("type") == "item.completed":
            return Event("command_done", text, item.get("exit_code"))
    return None
