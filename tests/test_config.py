from pathlib import Path

import pytest

from conftest import TEST_CONFIG
from rene import config


def test_parse_with_defaults():
    cfg = config.parse(TEST_CONFIG)
    assert (cfg.name, cfg.account, cfg.persona) == ("René", "rene-tada", "tadascience/team")
    assert (cfg.persona_owner, cfg.persona_repo, cfg.persona_ref) == ("tadascience", "team", "main")
    assert cfg.trusted_authors == {"romainfrancois"}
    assert cfg.persona_paths() == ["rene", "knowledge", ":(exclude)rene/avatar.*"]
    assert cfg.persona_url("abc", "rene/README.md") == "https://github.com/tadascience/team/tree/abc/rene/README.md"


def test_paths_expand_the_home_directory():
    cfg = config.parse(TEST_CONFIG + '\n[paths]\nworkspace = "~/reviews"\n')
    assert cfg.workspace == Path.home() / "reviews"


def test_no_knowledge_directory():
    cfg = config.parse(TEST_CONFIG.replace('persona = "tadascience/team"', 'persona = "acme/bot"\nknowledge_dir = ""'))
    assert cfg.persona_paths() == ["rene", ":(exclude)rene/avatar.*"]


@pytest.mark.parametrize(
    "text, message",
    [
        ("[reviewer]\nname = 'X'\n", "needs organisation, account, persona"),
        ("[reviewer]\nname='X'\norganisation='o'\naccount='a'\npersona='nope'\n", "owner/repo"),
        (TEST_CONFIG + "\n[privacy]\n", "not valid TOML"),
        (TEST_CONFIG.replace("forbidden = ['acme/secret\\b']", "forbidden = ['(']"), "forbidden"),
    ],
)
def test_invalid(text, message):
    with pytest.raises(config.ConfigError, match=message):
        config.parse(text)


def test_load_needs_a_file(tmp_path, monkeypatch):
    monkeypatch.setenv("RENE_CONFIG", str(tmp_path / "missing.toml"))
    with pytest.raises(config.ConfigError, match="No configuration"):
        config.load()


def test_cli_without_configuration(tmp_path, monkeypatch, capsys):
    from rene import cli

    monkeypatch.setenv("RENE_CONFIG", str(tmp_path / "missing.toml"))
    assert cli.main(["queue", "acme/widget"]) == cli.USAGE
    assert "No configuration" in capsys.readouterr().err


def test_provider():
    cfg = config.parse(TEST_CONFIG)
    assert (cfg.provider, cfg.model) == ("codex", None)
    assert cfg.provider_home("codex") == cfg.codex_home and cfg.provider_home("claude") is None
    cfg = config.parse(TEST_CONFIG + '[provider]\nname = "vibe"\nmodel = "mistral-medium-3.5"\n')
    assert (cfg.provider, cfg.model) == ("vibe", "mistral-medium-3.5")
    with pytest.raises(config.ConfigError, match="codex, claude, vibe"):
        config.parse(TEST_CONFIG + '[provider]\nname = "gemini"\n')


def test_related():
    cfg = config.parse(TEST_CONFIG + '[related]\n"Acme/Widget" = ["acme/shi"]\n')
    assert cfg.related_to("acme/widget") == ("acme/shi",) and cfg.related_to("acme/other") == ()
    with pytest.raises(config.ConfigError, match="related"):
        config.parse(TEST_CONFIG + '[related]\n"acme/widget" = "acme/shi"\n')


def test_publication_settings():
    cfg = config.parse(TEST_CONFIG)
    assert not cfg.issue_comments and not cfg.create_issues and not cfg.contributes
    cfg = config.parse(TEST_CONFIG + "[publication]\nissue_comments = true\n")
    assert cfg.issue_comments and cfg.contributes
    with pytest.raises(config.ConfigError, match="create_issues"):
        config.parse(TEST_CONFIG + '[publication]\ncreate_issues = "yes"\n')
