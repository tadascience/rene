import os
from pathlib import Path

import pytest

from rene.providers import Event, ProviderError, Session, codex


def session(writable=False, model=None, run_dir=Path("/runs/x"), progress=None):
    return Session(
        run_dir=run_dir, prompt="p", schema={}, writable=writable, effort="high", model=model, progress=progress
    )


def test_command_isolates_the_session():
    args = codex.command(session(), Path("/s.json"), Path("/o.json"))
    assert args[:2] == ["codex", "exec"]
    for flag in ["--ephemeral", "--ignore-user-config", "--skip-git-repo-check", "--json"]:
        assert flag in args
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert args[args.index("--cd") + 1] == "/runs/x"
    assert args[args.index("--model") + 1] == codex.DEFAULT_MODEL
    for feature in ["apps", "plugins", "memories", "goals"]:
        assert feature in args
    assert 'web_search="disabled"' in args
    assert 'model_reasoning_effort="high"' in args
    assert args[-1] == "-"


def test_deep_sessions_may_write_in_the_run_directory():
    args = codex.command(session(writable=True, model="other"), Path("/s.json"), Path("/o.json"))
    assert args[args.index("--sandbox") + 1] == "workspace-write"
    assert args[args.index("--model") + 1] == "other"


def test_ensure_home_links_the_existing_login(tmp_path):
    user = tmp_path / "user-codex"
    user.mkdir()
    (user / "auth.json").write_text("{}")
    home = codex.ensure_home(tmp_path / "rene-codex", user)
    assert (home / "auth.json").resolve() == (user / "auth.json").resolve()
    assert not (home / "AGENTS.md").exists()
    codex.ensure_home(home, user)  # idempotent


def test_ensure_home_without_login(tmp_path):
    with pytest.raises(ProviderError, match="codex login"):
        codex.ensure_home(tmp_path / "rene-codex", tmp_path / "nowhere")


def test_progress_events():
    from rene.providers.codex import progress_event

    started = b'{"type":"item.started","item":{"type":"command_execution","command":"/bin/zsh -lc \'rg --files context\'","exit_code":null}}'
    done = b'{"type":"item.completed","item":{"type":"command_execution","command":"/bin/zsh -lc \'make\'","exit_code":2}}'
    said = b'{"type":"item.completed","item":{"type":"agent_message","text":" Reading the diff. "}}'
    assert progress_event(started) == Event("command", "rg --files context")
    assert progress_event(done) == Event("command_done", "make", 2)
    assert progress_event(said) == Event("message", "Reading the diff.")
    assert progress_event(b'{"type":"turn.started"}') is None
    assert progress_event(b"not json") is None


def test_run_streams_progress(tmp_path, monkeypatch):
    """A stand-in for codex: prints events, writes the last message."""
    fake = tmp_path / "codex"
    fake.write_text(
        "#!/bin/sh\n"
        "cat > /dev/null\n"
        'env > "$RENE_TEST_ENV"\n'
        'while [ "$1" != "--output-last-message" ]; do shift; done\n'
        "echo '{\"type\":\"item.completed\",\"item\":{\"type\":\"agent_message\",\"text\":\"Hello\"}}'\n"
        "echo '{\"type\":\"item.started\",\"item\":{\"type\":\"command_execution\",\"command\":\"ls\"}}'\n"
        'echo \'{"ok": true}\' > "$2"\n'
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("RENE_CODEX_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RENE_TEST_ENV", str(tmp_path / "env"))
    monkeypatch.setattr(codex, "ensure_home", lambda home: home)
    seen = []
    result = codex.run(session(run_dir=tmp_path / "run", progress=seen.append))
    assert result.output == {"ok": True} and result.agent == "Codex"
    assert seen == [Event("message", "Hello"), Event("command", "ls")]
    assert (tmp_path / "run" / "provider" / "review" / "events.jsonl").read_text().count("\n") == 2
    env = (tmp_path / "env").read_text()
    empty = tmp_path / "run" / "provider" / "review" / "empty-r-startup"
    assert f"R_ENVIRON_USER={empty}" in env and f"R_PROFILE_USER={empty}" in env
