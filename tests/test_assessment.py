import json

import pytest

from conftest import pr_json
from rene import assessment, github


def test_parse_and_markdown():
    pr = github.parse_pull_request(json.loads(pr_json("a" * 40, author={"login": "someone"})))
    found = assessment.parse(
        {
            "summary": "Builds with CMake; the tests download a file.",
            "would_run": [
                {"what": "cmake --build build", "defined_in": "CMakeLists.txt", "changed_by_this_pull_request": False},
                {"what": "a post-install hook", "defined_in": "scripts/hook.sh:3", "changed_by_this_pull_request": True},
            ],
            "network": ["test/fetch.R downloads https://example.org/data"],
            "outside_worktree": [],
            "suspicious": [{"location": "scripts/hook.sh:3", "concern": "decodes and runs a base64 string"}],
            "recommendation": "do_not_run",
            "not_checked": ["Windows-only scripts."],
        }
    )
    text = assessment.markdown(found, pr, "René")
    assert "**Recommendation: do not run** (should not be run)." in text
    assert "a post-install hook (`scripts/hook.sh:3`) **(changed by this pull request)**" in text
    assert "## Outside the worktree\n\n- Nothing identified." in text
    assert "`scripts/hook.sh:3`: decodes and runs a base64 string" in text
    assert "## Not checked\n\n- Windows-only scripts." in text
    assert "does not replace reading the files below" in text


def test_invalid():
    with pytest.raises(ValueError):
        assessment.parse({"summary": "x", "recommendation": "maybe"})


def test_executed_files():
    changed = ["src/a.cpp", "pixi.lock", "dev/build.sh", ".github/workflows/main.yml", "R/x.R", "src/Makevars.win",
               "tests/testthat/helper-x.R", ".git/hooks/pre-commit", "docs/index.md"]  # fmt: skip
    assert assessment.executed_files(changed) == [
        "pixi.lock", "dev/build.sh", ".github/workflows/main.yml", "src/Makevars.win",
        "tests/testthat/helper-x.R", ".git/hooks/pre-commit",
    ]  # fmt: skip
