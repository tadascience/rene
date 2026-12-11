import json
import os
from pathlib import Path

import pytest

from rene.providers import Event, ProviderError, Session, vibe


def session(writable=False, model=None, run_dir=Path("/runs/x"), progress=None, home=None):
    return Session(
        run_dir=run_dir, prompt="Review it.", schema={"type": "object"}, writable=writable, effort="medium",
        model=model, progress=progress, provider_home=home,
    )  # fmt: skip


def test_command_only_reads():
    args = vibe.command(session(model="devstral"), Path("/p.md"), Path("/export"))
    assert args[0] == "vibe"
    assert args[args.index("--workdir") + 1] == "/runs/x"
    assert args[args.index("--output") + 1] == "streaming"
    assert [args[i + 1] for i, a in enumerate(args) if a == "--enabled-tools"] == ["read_file", "grep"]
    assert args[args.index("--model") + 1] == "devstral"
    assert "--trust" not in args and "--auto-approve" not in args


def test_home_configuration(tmp_path):
    user = tmp_path / "user"
    user.mkdir()
    (user / ".env").write_text("MISTRAL_API_KEY=x")
    home = vibe.ensure_home(tmp_path / "home", user)
    config = (home / "config.toml").read_text()
    for line in ["include_project_context = false", 'outside_workdir = "deny"', 'enabled_tools = ["read_file", "grep"]']:
        assert line in config
    assert "[session_logging]\nenabled = false" in config
    assert (home / ".env").resolve() == (user / ".env").resolve()
    vibe.ensure_home(tmp_path / "home", user)  # again: nothing to do


def test_the_prompt_carries_the_schema():
    text = vibe.prompt(session())
    assert text.startswith("Review it.") and '"type": "object"' in text


@pytest.mark.parametrize(
    "message",
    ['{"ok": true}', 'Done.\n```json\n{"ok": true}\n```', 'Here it is: {"ok": true} as asked.'],
)
def test_answer(message):
    assert vibe.answer(message) == {"ok": True}


def test_no_answer():
    with pytest.raises(ValueError):
        vibe.answer("I could not finish.")


def test_progress_events():
    seen = []
    transcript = vibe.Transcript(seen.append)
    for message in [
        {"role": "user", "content": "Review it."},
        {"role": "assistant", "content": "Reading.", "tool_calls": [
            {"id": "a", "function": {"name": "read_file", "arguments": '{"path": "src/a.c"}'}},
        ]},
        {"role": "tool", "tool_call_id": "a", "content": "..."},
        {"role": "assistant", "content": [{"type": "text", "text": '{"ok": true}'}]},
    ]:  # fmt: skip
        transcript(json.dumps(message).encode() + b"\n")
    assert seen == [Event("message", "Reading."), Event("command", "read src/a.c"), Event("command_done", "read src/a.c")]
    assert transcript.last == '{"ok": true}'


def test_deep_reviews_are_refused():
    with pytest.raises(ProviderError, match="no sandbox"):
        vibe.run(session(writable=True))


def test_run(tmp_path, monkeypatch):
    fake = tmp_path / "bin" / "vibe"
    fake.parent.mkdir()
    fake.write_text(
        "#!/bin/sh\n"
        'env > "$RENE_TEST_ENV"\n'
        "echo '{\"role\": \"assistant\", \"content\": \"{\\\"ok\\\": true}\"}'\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("RENE_TEST_ENV", str(tmp_path / "env"))
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setattr(vibe, "ensure_home", lambda home: home)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    result = vibe.run(session(run_dir=run_dir, home=tmp_path / "home"))
    assert result.output == {"ok": True} and result.provider == "Mistral Vibe" and result.agent == "Mistral"
    env = (tmp_path / "env").read_text()
    assert f"VIBE_HOME={tmp_path / 'home'}" in env and "GH_TOKEN" not in env
    assert "JSON Schema" in (run_dir / "provider" / "review" / "prompt.md").read_text()
