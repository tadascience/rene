import pytest

from rene import critical

TOML = """
[[critical]]
paths = ["src/xr_safe.hpp", "src/r/api*"]
reason = "boundaries"
review = "deep"

[[critical]]
paths = ["hera/"]
reason = "used by the widget packages"
review = "ecosystem"
"""


def test_parse_and_match():
    rules = critical.parse(TOML)
    assert [r.review for r in rules] == ["deep", "ecosystem"]
    found = critical.match(rules, ["src/xr_safe.hpp", "src/r/api.R", "hera/R/comm.R", "README.md"])
    assert [m.paths for m in found] == [("src/xr_safe.hpp", "src/r/api.R"), ("hera/R/comm.R",)]


def test_directory_patterns_cover_only_their_subtree():
    [rule] = critical.parse('[[critical]]\npaths = ["hera/"]\n')
    assert rule.matches("hera/R/x.R") and not rule.matches("src/hera/x.R")
    assert rule.review == "deep"  # the default


@pytest.mark.parametrize(
    "text",
    ["[[critical]]\nreason = 'no paths'\n", "[[critical]]\npaths = ['a']\nreview = 'thorough'\n", "not toml ["],
)
def test_invalid_declarations(text):
    with pytest.raises(critical.InvalidDeclaration):
        critical.parse(text)


def test_suggest_takes_the_most_thorough_method():
    rules = critical.parse(TOML)
    assert critical.suggest(critical.match(rules, ["README.md"]), 10) == ("casual", [])
    mode, reasons = critical.suggest(critical.match(rules, ["src/xr_safe.hpp", "hera/x"]), 10)
    assert mode == "ecosystem" and reasons == ["src/xr_safe.hpp: boundaries", "hera/x: used by the widget packages"]
    assert critical.suggest([], 800) == ("deep", ["large change (800 lines)"])


def test_fetch_without_a_file_means_no_rules():
    from rene.shell import CommandError

    def gh(args, cwd):
        raise CommandError("`gh api` failed: gh: Not Found (HTTP 404)")

    assert critical.fetch("acme/widget", "main", gh) == []


def test_markdown_without_declaration():
    assert "declares none" in critical.markdown([], [])


def test_steps_fall_back_to_the_default_branch():
    from rene.shell import CommandError

    declaration = '[[critical]]\npaths = ["src/"]\nreason = "core"\nreview = "deep"\n'
    asked = []

    def gh(args, cwd=None):
        asked.append(args[1])
        if args[1].endswith("?ref=main"):
            return declaration
        raise CommandError("`gh api` failed: gh: Not Found (HTTP 404)")

    rules, source, found = critical.for_base("acme/widget", "dev/big", lambda: "main", gh)
    assert [r.reason for r in rules] == ["core"] and source == "main" and found
    text = critical.markdown(rules, critical.match(rules, ["src/a.c"]), source=source, base="dev/big")
    assert "on `main` (the base branch, `dev/big`, has none)" in text

    # The base branch's own declaration wins, and the default branch is not looked up.
    asked.clear()
    rules, source, found = critical.for_base("acme/widget", "main", lambda: 1 / 0, gh)
    assert source == "main" and len(asked) == 1

    # No file anywhere.
    rules, source, found = critical.for_base("acme/widget", "dev/big", lambda: "dev/big", gh)
    assert rules == [] and not found
