import json
import os
from pathlib import Path

import pytest

from rene.providers import Event, ProviderError, Session, claude


def session(writable=False, model=None, run_dir=Path("/runs/x"), progress=None):
    return Session(
        run_dir=run_dir, prompt="p", schema={"type": "object"}, writable=writable, effort="high", model=model,
        progress=progress,
    )  # fmt: skip


def value(args, flag):
    return args[args.index(flag) + 1]


def test_read_only_sessions_only_read():
    args = claude.command(session())
    assert args[:2] == ["claude", "-p"]
    for flag in ["--safe-mode", "--restricted", "--strict-mcp-config", "--no-session-persistence", "--verbose"]:
        assert flag in args
    assert value(args, "--tools") == "Read,Grep,Glob"
    assert value(args, "--permission-mode") == "dontAsk"
    assert value(args, "--output-format") == "stream-json"
    assert json.loads(value(args, "--json-schema")) == {"type": "object"}
    settings = json.loads(value(args, "--settings"))
    assert "sandbox" not in settings and "WebFetch" in settings["permissions"]["deny"]
    assert "--model" not in args


def test_deep_sessions_run_commands_in_the_sandbox():
    args = claude.command(session(writable=True, model="opus"))
    assert value(args, "--tools") == "Read,Grep,Glob,Bash,Edit,Write"
    assert value(args, "--permission-mode") == "acceptEdits"
    sandbox = json.loads(value(args, "--settings"))["sandbox"]
    assert sandbox["enabled"] and not sandbox["allowUnsandboxedCommands"]
    assert sandbox["network"]["allowedDomains"] == []
    assert "~/.claude" in sandbox["filesystem"]["denyRead"]
    assert "~/.Renviron" in sandbox["filesystem"]["denyRead"]
    assert "~/.Rprofile" in sandbox["filesystem"]["denyRead"]
    assert value(args, "--model") == "opus"


def lines(*events):
    return [json.dumps(e).encode() + b"\n" for e in events]


def test_progress_events():
    seen = []
    transcript = claude.Transcript(seen.append)
    for line in lines(
        {"type": "system", "subtype": "init", "model": "claude-x"},
        {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Reading the diff."},
            {"type": "tool_use", "id": "1", "name": "Bash", "input": {"command": "git diff"}},
            {"type": "tool_use", "id": "2", "name": "Read", "input": {"file_path": "src/a.c"}},
            {"type": "tool_use", "id": "3", "name": "StructuredOutput", "input": {}},
        ]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "1", "is_error": True},
            {"type": "tool_result", "tool_use_id": "3"},
        ]}},
        {"type": "result", "structured_output": {"ok": True}},
    ):  # fmt: skip
        transcript(line)
    transcript(b"not json\n")
    assert seen == [
        Event("message", "Reading the diff."),
        Event("command", "git diff"),
        Event("command", "read src/a.c"),
        Event("command_done", "git diff", 1),
    ]
    assert transcript.model == "claude-x" and transcript.result["structured_output"] == {"ok": True}


def fake_claude(tmp_path, monkeypatch, result):
    """A stand-in for claude: prints stream-json events, and its account."""
    fake = tmp_path / "bin" / "claude"
    fake.parent.mkdir()
    events = "\n".join(json.dumps(e) for e in [
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Hello"}]}}, result,
    ])  # fmt: skip
    fake.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = auth ]; then echo \'{"email": "me@example.org"}\'; exit 0; fi\n'
        'pwd > "$RENE_TEST_PWD"; env > "$RENE_TEST_ENV"\n'
        "cat > /dev/null\n"
        f"cat <<'EOF'\n{events}\nEOF\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("RENE_TEST_PWD", str(tmp_path / "pwd"))
    monkeypatch.setenv("RENE_TEST_ENV", str(tmp_path / "env"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret")
    monkeypatch.setenv("GH_TOKEN", "secret")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    return run_dir


def test_run(tmp_path, monkeypatch):
    result = {"type": "result", "structured_output": {"ok": True}, "modelUsage": {"claude-y": {}}}
    run_dir = fake_claude(tmp_path, monkeypatch, result)
    seen = []
    out = claude.run(session(run_dir=run_dir, progress=seen.append))
    assert out.output == {"ok": True}
    assert (out.provider, out.model, out.private) == ("Claude Code", "claude-y", ["me@example.org"])
    assert out.contributor() == {"agent": "Claude", "provider": "Claude Code", "model": "claude-y"}
    assert seen == [Event("message", "Hello")]
    assert Path((tmp_path / "pwd").read_text().strip()).resolve() == run_dir.resolve()
    env = (tmp_path / "env").read_text()
    assert "ANTHROPIC_API_KEY" not in env and "GH_TOKEN" not in env and "LANGUAGE=en" in env
    empty = run_dir / "provider" / "review" / "empty-r-startup"
    assert f"R_ENVIRON_USER={empty}" in env and f"R_PROFILE_USER={empty}" in env
    assert empty.read_text() == ""


def test_run_errors(tmp_path, monkeypatch):
    run_dir = fake_claude(tmp_path, monkeypatch, {"type": "result", "is_error": True, "result": "Not logged in"})
    with pytest.raises(ProviderError, match="Not logged in"):
        claude.run(session(run_dir=run_dir))
