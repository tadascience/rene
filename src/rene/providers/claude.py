"""Run a review session with Claude Code (`claude -p`).

Uses the existing Claude subscription login. `ANTHROPIC_API_KEY` is not
passed on, so that a review never switches to per-token billing unnoticed.

The session is fresh and not saved (`--no-session-persistence`), and
loads none of the user's customisations (`--safe-mode`: no CLAUDE.md,
memories, skills, plugins, hooks or MCP servers). It is restricted
(`--restricted`): its file tools are confined to the run directory, and it
has only the tools named here, never web access. Read-only sessions have
Read, Grep and Glob. Deep sessions may also edit files and run commands,
which run in Claude Code's sandbox: writable only in the run directory,
with no network, and no access to provider configurations or credentials.
"""

import json

from rene.providers import AGENTS, Event, ProviderError, Result, Session, stream
from rene.shell import english_env, run_text

READ_TOOLS = ["Read", "Grep", "Glob"]
WRITE_TOOLS = ["Bash", "Edit", "Write"]
# What sandboxed commands may not read, besides the credentials Claude Code
# already protects.
PRIVATE_DIRECTORIES = ["~/.claude", "~/.codex", "~/.vibe", "~/.config", "~/.ssh", "~/.gnupg", "~/.aws"]
# R's user startup files, where R users keep API keys.
PRIVATE_FILES = ["~/.Renviron", "~/.Rprofile"]


def settings(writable: bool) -> dict:
    result: dict = {"permissions": {"deny": ["WebFetch", "WebSearch"]}}
    if writable:
        result["sandbox"] = {
            "enabled": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
            "network": {"allowedDomains": []},
            "filesystem": {"denyRead": PRIVATE_DIRECTORIES + PRIVATE_FILES},
        }
    return result


def command(session: Session) -> list[str]:
    tools = READ_TOOLS + (WRITE_TOOLS if session.writable else [])
    args = [
        "claude", "-p",
        "--safe-mode",
        "--restricted",
        "--strict-mcp-config",
        "--tools", ",".join(tools),
        "--settings", json.dumps(settings(session.writable)),
        # Read-only: anything not allowed is refused, nobody is asked.
        # Deep: edits in the run directory, and sandboxed commands, are allowed.
        "--permission-mode", "acceptEdits" if session.writable else "dontAsk",
        "--no-session-persistence",
        "--effort", session.effort,
        "--output-format", "stream-json",
        "--verbose",
        "--json-schema", json.dumps(session.schema),
    ]  # fmt: skip
    if session.model:
        args += ["--model", session.model]
    return args


def account_email(run=run_text) -> str | None:
    """The email of the account Claude Code is logged in with: Claude Code
    tells it to the model, so a review must not repeat it."""
    try:
        return json.loads(run(["claude", "auth", "status", "--json"])).get("email")
    except Exception:  # noqa: BLE001 - only a safeguard; the review runs without it
        return None


class Transcript:
    """Follows Claude Code's stream-json events: progress, and the result."""

    def __init__(self, progress):
        self.progress = progress
        self.tools: dict[str, str] = {}  # tool_use id -> what it does
        self.result: dict | None = None
        self.model: str | None = None

    def __call__(self, line: bytes) -> None:
        try:
            data = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        kind = data.get("type")
        if kind == "system" and data.get("model"):
            self.model = data["model"]
        elif kind == "result":
            self.result = data
        for event in self.events(data):
            if self.progress:
                self.progress(event)

    def events(self, data: dict) -> list[Event]:
        content = (data.get("message") or {}).get("content")
        if not isinstance(content, list):
            return []
        found = []
        for block in content:
            if data.get("type") == "assistant" and block.get("type") == "text" and block.get("text", "").strip():
                found.append(Event("message", block["text"].strip()))
            elif data.get("type") == "assistant" and block.get("type") == "tool_use":
                text = describe(block.get("name", ""), block.get("input") or {})
                if text:
                    self.tools[block.get("id", "")] = text
                    found.append(Event("command", text))
            elif data.get("type") == "user" and block.get("type") == "tool_result":
                text = self.tools.pop(block.get("tool_use_id", ""), None)
                if text:
                    found.append(Event("command_done", text, 1 if block.get("is_error") else 0))
        return found


def describe(tool: str, args: dict) -> str | None:
    """A tool call, as a command line, for progress."""
    if tool == "Bash":
        return args.get("command")
    if tool == "Read":
        return f"read {args.get('file_path', '')}"
    if tool in ("Grep", "Glob"):
        return f"{tool.lower()} {args.get('pattern', '')} {args.get('path', '')}".strip()
    if tool in ("Edit", "Write"):
        return f"{tool.lower()} {args.get('file_path', '')}"
    return None  # the structured output, and anything else


def run(session: Session) -> Result:
    work = session.run_dir / "provider" / session.name
    work.mkdir(parents=True, exist_ok=True)
    env = english_env()
    env.pop("ANTHROPIC_API_KEY", None)

    transcript = Transcript(session.progress)
    stream(command(session), env, work, "Claude Code", transcript, session.prompt.encode(), cwd=session.run_dir)
    result = transcript.result
    if result is None:
        raise ProviderError(f"Claude Code reported no result; see {work / 'events.jsonl'}")
    if result.get("is_error"):
        raise ProviderError(f"Claude Code failed: {result.get('result') or result.get('subtype')}")
    output = result.get("structured_output")
    if output is None:
        raise ProviderError(f"Claude Code returned no structured output; see {work / 'events.jsonl'}")
    (work / "last-message.json").write_text(json.dumps(output, indent=2) + "\n")
    used = list(result.get("modelUsage") or {})
    model = session.model or (used[0] if used else transcript.model)
    email = account_email()
    private = [email] if email else []
    return Result(output=output, provider="Claude Code", model=model, private=private, agent=AGENTS["claude"])
