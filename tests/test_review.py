import dataclasses
import pytest

from conftest import TEST_CONFIG
from rene import config, review

CONFIG = config.parse(TEST_CONFIG)


def valid(**overrides):
    data = {
        "summary": "Fine.",
        "findings": [],
        "knowledge_proposals": [],
        "not_checked": [],
        "repository_policy": {"forbids_ai_reviews": False, "evidence": "none found"},
    }
    data.update(overrides)
    return data


def finding(**overrides):
    f = {
        "kind": "blocking",
        "title": "Leak",
        "location": "src/x.cpp:3",
        "problem": "Leaks on error.",
        "evidence": "No guard.",
        "confidence": "plausible",
        "suggestion": "",
    }
    f.update(overrides)
    return f


def test_no_findings_is_a_valid_review():
    assert review.parse(valid()).findings == []


@pytest.mark.parametrize(
    "data",
    [
        [],
        valid(summary=""),
        valid(findings="none"),
        valid(findings=[finding(kind="nit")]),
        valid(findings=[finding(confidence="certain")]),
        valid(findings=[{"kind": "blocking"}]),
        valid(not_checked=[1]),
        valid(repository_policy={"evidence": "missing the answer"}),
    ],
)
def test_invalid_reviews_are_rejected(data):
    with pytest.raises(review.InvalidReview):
        review.parse(data)


def test_relativize_removes_run_paths():
    parsed = review.parse(valid(findings=[finding(location="/runs/x/worktree/src/x.cpp:3", problem="See worktree/src/y.cpp.")]))
    clean = review.relativize(parsed, "/runs/x")
    assert clean.findings[0].location == "src/x.cpp:3"
    assert clean.findings[0].problem == "See src/y.cpp."


HEADER = review.Header(
    repository="acme/widget",
    head_sha="a" * 40,
    mode="deep",
    focus="lifetimes",
    mode_source="reviewer",
    provider="Codex",
    model="gpt-test",
    persona_sha="b" * 40,
    ci="failed",
    ci_ignored=True,
)


def test_render_orders_kinds_and_omits_empty_sections():
    parsed = review.parse(
        valid(
            findings=[finding(kind="cross_project", title="Tell shi"), finding(title="Leak")],
            not_checked=["Windows."],
        )
    )
    markdown = review.render(parsed, HEADER, CONFIG)
    assert markdown.index("### Blocking") < markdown.index("### Cross-project recommendations")
    assert "### Non-blocking" not in markdown and "### Knowledge proposals" not in markdown
    assert "deep (chosen by René), focus: lifetimes" in markdown
    assert "Codex, gpt-test" in markdown
    assert "failed (review requested anyway)" in markdown
    assert "tadascience/team/tree/" + "b" * 40 in markdown
    assert "1. **Leak** (`src/x.cpp:3`), plausible." in markdown


@pytest.mark.parametrize(
    "text, problem",
    [
        ("token ghp_" + "a" * 36, "GitHub token"),
        ("github_pat_" + "a" * 30, "GitHub token"),
        ("sk-" + "a" * 30, "API key"),
        ("in " + "/".join(["", "Users", "me", "work"]), "local home path"),
        ("in ~/.codex/auth.json", "provider configuration"),
    ],
)
def test_privacy_problems(text, problem):
    assert problem in review.privacy_problems(text)


def test_configured_privacy_patterns_and_workspace():
    assert review.privacy_problems("see acme/secret", ("acme/secret\\b",)) == ["forbidden pattern 'acme/secret\\\\b'"]
    assert review.privacy_problems("see acme/secrets", ("acme/secret\\b",)) == []
    assert review.privacy_problems("in /work/space/runs/x", workspace="/work/space") == ["workspace path"]


def test_public_text_has_no_privacy_problems():
    assert review.privacy_problems("See tadascience/shi#1 and tadascience/team.") == []


def test_signature_names_the_agents_that_ran():
    assert review.signature("René", ("Claude",)) == "— René ⬢ Co-authored with Claude"
    assert review.signature("René", ("Claude", "Codex")) == "— René ⬢ Co-authored with Claude and Codex"
    assert review.signature("René", ("Claude", "Codex", "Mistral", "Codex")).endswith("Claude, Codex and Mistral")
    assert review.signature("René", ()) == "— René"


def test_render_ends_with_the_signature():
    parsed = review.parse(valid())
    markdown = review.render(parsed, dataclasses.replace(HEADER, agents=("Codex",)), CONFIG)
    assert markdown.rstrip().endswith("\n— René ⬢ Co-authored with Codex")


def test_requirements():
    parsed = review.parse(
        valid(requirements=[{"issue": "acme/widget#12", "status": "partly_met", "note": "Windows is missing."}])
    )
    markdown = review.render(parsed, HEADER, CONFIG)
    assert "### Requirements\n\n- [acme/widget#12](https://github.com/acme/widget/issues/12): **partly met**. Windows" in markdown
    assert markdown.index("### Summary") < markdown.index("### Requirements") < markdown.index("— René")


def test_invalid_requirements():
    for bad in [{"issue": "#12", "status": "met", "note": ""}, {"issue": "a/b#1", "status": "done", "note": ""}]:
        with pytest.raises(review.InvalidReview):
            review.parse(valid(requirements=[bad]))
