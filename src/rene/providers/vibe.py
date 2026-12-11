"""Run a review session with Mistral Vibe (`vibe --prompt-file`).

Uses the existing Mistral login: `MISTRAL_API_KEY`, the user's
`~/.vibe/.env` (linked into the reviewer's home) or the system keyring.
The reviewer's own Vibe home (`rene.toml`: `[paths] vibe_home`, or
`RENE_VIBE_HOME`) holds a configuration written by this module: no project
instructions, no telemetry, no updates, no saved sessions, nothing outside
the working directory, and only the tools that read files.

Vibe has no sandbox, so a session never gets tools that run commands or
write files: deep reviews, which may build and run code, need another
provider. The working directory is not trusted, so a reviewed
repository's own `.vibe/` configuration is not loaded.

Vibe has no option to validate a structured answer: the schema is part of
the prompt, and the answer is read from the last message. The tool then
validates it as it does every review.
"""

import json
import os
import re
from pathlib import Path

from rene.providers import AGENTS, Event, ProviderError, Result, Session, stream
from rene.shell import english_env

TOOLS = ["read_file", "grep"]
CONFIG = """\
# Written by rene: the reviewer's Vibe configuration. Changes are overwritten.
include_project_context = false
enable_telemetry = false
enable_update_checks = false
enable_auto_update = false
outside_workdir = "deny"
enabled_tools = [{tools}]

[session_logging]
enabled = false
"""


def vibe_home(configured: Path | None = None) -> Path:
    default = configured or Path.home() / ".config" / "rene" / "vibe"
    return Path(os.environ.get("RENE_VIBE_HOME") or default)


def ensure_home(home: Path, user_home: Path = Path.home() / ".vibe") -> Path:
    """Write the reviewer's Vibe configuration, and link the user's credentials."""
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text(CONFIG.format(tools=", ".join(f'"{t}"' for t in TOOLS)))
    credentials, login = home / ".env", user_home / ".env"
    if not credentials.exists() and not credentials.is_symlink() and login.exists():
        credentials.symlink_to(login)
    return home


def prompt(session: Session) -> str:
    return (
        f"{session.prompt}\n\n"
        "## Your answer\n\n"
        "End with your answer: a single JSON object that matches this JSON Schema, "
        "and nothing after it.\n\n"
        f"```json\n{json.dumps(session.schema, indent=2)}\n```\n"
    )


def command(session: Session, prompt_file: Path, export: Path) -> list[str]:
    args = [
        "vibe",
        "--prompt-file", str(prompt_file),
        "--workdir", str(session.run_dir),
        "--output", "streaming",
        "--output-dir", str(export),
        "--thinking", session.effort,
    ]  # fmt: skip
    for tool in TOOLS:
        args += ["--enabled-tools", tool]
    if session.model:
        args += ["--model", session.model]
    return args


def answer(text: str) -> object:
    """The JSON object a message ends with: the whole message, its last
    fenced block, or from its first `{` to its last `}`."""
    candidates = [text.strip()]
    candidates += reversed(re.findall(r"```(?:json)?\s*\n(.*?)```", text, re.DOTALL))
    if "{" in text:
        candidates.append(text[text.index("{") : text.rindex("}") + 1])
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise ValueError("no JSON object")


def text_of(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


class Transcript:
    """Follows Vibe's messages, one JSON object per line: progress, and the last answer."""

    def __init__(self, progress):
        self.progress = progress
        self.calls: dict[str, str] = {}  # tool call id -> what it does
        self.last: str | None = None

    def __call__(self, line: bytes) -> None:
        try:
            message = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if not isinstance(message, dict):
            return
        for event in self.events(message):
            if self.progress:
                self.progress(event)

    def events(self, message: dict) -> list[Event]:
        found = []
        if message.get("role") == "assistant":
            text = text_of(message.get("content")).strip()
            if text:
                self.last = text
                if not text.startswith(("{", "```")):
                    found.append(Event("message", text))
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                described = describe(function.get("name", ""), function.get("arguments"))
                self.calls[call.get("id", "")] = described
                found.append(Event("command", described))
        elif message.get("role") == "tool":
            described = self.calls.pop(message.get("tool_call_id", ""), None)
            if described:
                found.append(Event("command_done", described))
        return found


def describe(tool: str, arguments: object) -> str:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            arguments = {}
    arguments = arguments if isinstance(arguments, dict) else {}
    if tool == "read_file":
        return f"read {arguments.get('path') or arguments.get('file_path', '')}".strip()
    if tool == "grep":
        return f"grep {arguments.get('pattern', '')} {arguments.get('path', '')}".strip()
    return tool


def used_model(export: Path) -> str | None:
    """The model the session used, from Vibe's export, when it says."""
    try:
        data = json.loads((export / "export.json").read_text())
    except (OSError, json.JSONDecodeError):
        return None
    config = data.get("config") if isinstance(data, dict) else None
    model = config.get("active_model") if isinstance(config, dict) else None
    return model if isinstance(model, str) else None


def run(session: Session) -> Result:
    if session.writable:
        raise ProviderError(
            "Mistral Vibe has no sandbox, so it only runs reviews that read code. "
            "Deep reviews may build and run code: use --provider codex or claude."
        )
    home = ensure_home(vibe_home(session.provider_home))
    work = session.run_dir / "provider" / session.name
    work.mkdir(parents=True, exist_ok=True)
    prompt_file = work / "prompt.md"
    prompt_file.write_text(prompt(session))
    export = work / "export"

    env = english_env()
    env["VIBE_HOME"] = str(home)
    transcript = Transcript(session.progress)
    stream(command(session, prompt_file, export), env, work, "Mistral Vibe", transcript, cwd=session.run_dir)
    if transcript.last is None:
        raise ProviderError(f"Mistral Vibe gave no answer; see {work / 'events.jsonl'}")
    try:
        output = answer(transcript.last)
    except ValueError as error:
        (work / "last-message.txt").write_text(transcript.last)
        raise ProviderError(f"Mistral Vibe's answer is not JSON; see {work / 'last-message.txt'}") from error
    (work / "last-message.json").write_text(json.dumps(output, indent=2) + "\n")
    model = session.model or used_model(export)
    return Result(output=output, provider="Mistral Vibe", model=model, agent=AGENTS["vibe"])
