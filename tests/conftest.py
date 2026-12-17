"""Shared fixtures: small local Git repositories standing in for GitHub."""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from rene.shell import CommandError

FIXTURES = Path(__file__).parent / "fixtures"

TEST_CONFIG = """
[reviewer]
name = "René"
organisation = "tada.science"
account = "rene-tada"
persona = "tadascience/team"

[deep]
trusted_authors = ["romainfrancois"]

[privacy]
forbidden = ['acme/secret\\b']
"""


@pytest.fixture(autouse=True)
def config_file(tmp_path, monkeypatch):
    """Every test runs with the test configuration, never the user's."""
    path = tmp_path / "rene.toml"
    path.write_text(TEST_CONFIG)
    monkeypatch.setenv("RENE_CONFIG", str(path))
    monkeypatch.delenv("RENE_WORKSPACE", raising=False)
    return path


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        # A neutral HOME keeps the user's Git configuration (signing, hooks) out.
        env=dict(os.environ, LANGUAGE="en", HOME=str(cwd), GIT_CONFIG_NOSYSTEM="1"),
    )
    return result.stdout.strip()


def make_repo(path: Path, files: dict[str, str]) -> str:
    """A repository with one commit holding `files`. Returns its SHA."""
    path.mkdir(parents=True)
    git(path, "init", "--quiet", "--initial-branch=main")
    for name, text in files.items():
        file = path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
    git(path, "add", "-A")
    git(path, "commit", "--quiet", "-m", "Initial commit")
    return git(path, "rev-parse", "HEAD")


TEAM_FILES = {
    "README.md": "# The team\n",
    "rene/README.md": "# René\n\nThe reviewer.\n",
    "rene/principles.md": "# Principles\n\nDoubt, then verify.\n",
    "rene/methods/casual.md": "# Casual review\n",
    "rene/methods/deep.md": "# Deep review\n",
    "rene/methods/ecosystem.md": "# Ecosystem review\n",
    "rene/review-format.md": "# Review format\n",
    "rene/stacks.md": "# Reviewing within a stack\n\nDo not report as missing what a later step does.\n",
    "rene/avatar.svg": "<svg/>\n",
    "knowledge/ecosystem.md": "# The ecosystem\n",
}


@pytest.fixture
def remotes(tmp_path: Path) -> dict:
    """A project with pull request 7, and tadascience/team, as local repositories."""
    project = tmp_path / "remotes" / "acme" / "widget"
    make_repo(project, {"AGENTS.md": "# Agent instructions\n", "src/a.c": "int a;\n"})
    git(project, "switch", "--quiet", "-c", "feature")
    (project / "src" / "a.c").write_text("int a = 1;\n")
    git(project, "commit", "--quiet", "-am", "Initialise a")
    head = git(project, "rev-parse", "HEAD")
    git(project, "update-ref", "refs/pull/7/head", head)

    team = tmp_path / "remotes" / "tadascience" / "team"
    persona_sha = make_repo(team, TEAM_FILES)
    return {"root": tmp_path / "remotes", "head": head, "persona_sha": persona_sha}


def pr_json(head: str, rollup: list[dict] | None = None, **overrides) -> str:
    data = json.loads((FIXTURES / "pr.json").read_text())
    data["headRefOid"] = head
    if rollup is not None:
        data["statusCheckRollup"] = rollup
    data.update(overrides)
    return json.dumps(data)


class FakeGh:
    """Answers the gh commands the CLI runs, and records them."""

    def __init__(
        self,
        view: str | list[str],
        diff: str = "diff --git a/src/a.c b/src/a.c\n",
        inline: str = "[[]]",
        critical: str | None = None,  # .github/review.toml on the base branch; None: no file
        repository: dict | None = None,  # `gh api repos/OWNER/REPO`
        contents: dict[str, object] | None = None,  # "owner/repo:path" -> text, or a directory listing
        pull_requests: list[dict] | None = None,  # answers to `gh pr list --head/--base BRANCH`
        others: dict[str, str | list[str]] | None = None,  # `gh pr view URL` of other pull requests, by URL
    ):
        # Successive answers for each, the last one repeated.
        self.others = {url: v if isinstance(v, list) else [v] for url, v in (others or {}).items()}
        self.pull_requests = pull_requests or []
        self.critical = critical
        self.contents = contents or {}
        self.repository = repository or {"private": False, "visibility": "public", "archived": False}
        # Several views: successive answers to `gh pr view`, the last one repeated.
        self.views = view if isinstance(view, list) else [view]
        self.diff, self.inline = diff, inline
        self.calls: list[tuple[list[str], Path | None]] = []

    def __call__(self, args: list[str], cwd: Path | None) -> str:
        self.calls.append((args, cwd))
        if args[:2] == ["pr", "view"] and len(args) > 2 and args[2] in self.others:
            answers = self.others[args[2]]
            return answers.pop(0) if len(answers) > 1 else answers[0]
        if args[:2] == ["pr", "view"]:
            return self.views.pop(0) if len(self.views) > 1 else self.views[0]
        if args[:2] == ["pr", "list"]:
            for flag, key in (("--head", "headRefName"), ("--base", "baseRefName")):
                if flag in args:
                    branch = args[args.index(flag) + 1]
                    return json.dumps([p for p in self.pull_requests if p[key] == branch])
            return json.dumps(self.pull_requests)
        if args[:2] == ["pr", "diff"]:
            return self.diff
        if args[0] == "api" and re.fullmatch(r"repos/[^/]+/[^/]+", args[1]):
            return json.dumps(self.repository)
        if args[0] == "api" and "/contents/" in args[1]:
            m = re.fullmatch(r"repos/([^/]+/[^/]+)/contents/?(.*?)(\?ref=.*)?", args[1])
            key = f"{m.group(1)}:{m.group(2)}"
            if key in self.contents:
                value = self.contents[key]
                return value if isinstance(value, str) else json.dumps(value)
            if not args[1].split("?")[0].endswith("review.toml") or self.critical is None:
                raise CommandError("`gh api` failed: gh: Not Found (HTTP 404)")
            return self.critical
        if args[0] == "api" and re.fullmatch(r"repos/[^/]+/[^/]+/issues\?.*", args[1]):
            return "[]"  # a repository's recent issues
        if args[0] == "api":
            return self.inline
        raise AssertionError(f"unexpected gh call: {args}")
