"""What a repository declares critical, in `.github/review.toml`.

A repository says which of its paths need a closer review, why, and
which method suits them:

    [[critical]]
    paths = ["src/xr_safe.hpp", "src/xr_runtime.cpp"]
    reason = "R execution and exception boundaries"
    review = "deep"

    [[critical]]
    paths = ["hera/", "src/r/api*"]
    reason = "the kernel API, used by hera and the widget packages"
    review = "ecosystem"

A path ending in `/` covers everything under it; other paths are shell
patterns (`*` matches any characters, `/` included).

The file is read from the pull request's base branch, so that a pull
request cannot lower its own scrutiny.
"""

import fnmatch
import tomllib
from collections.abc import Callable
from dataclasses import dataclass

from rene import github
from rene.shell import CommandError

FILE = ".github/review.toml"
METHODS = ("casual", "deep", "ecosystem")
LARGE_CHANGE = 500  # changed lines from which a deep review is suggested


class InvalidDeclaration(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    paths: tuple[str, ...]
    reason: str
    review: str  # casual, deep or ecosystem

    def matches(self, path: str) -> bool:
        return any(
            path.startswith(pattern) if pattern.endswith("/") else fnmatch.fnmatchcase(path, pattern)
            for pattern in self.paths
        )


def parse(text: str) -> list[Rule]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise InvalidDeclaration(f"{FILE}: {error}") from error
    rules = []
    for i, raw in enumerate(data.get("critical", []), start=1):
        paths = raw.get("paths")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
            raise InvalidDeclaration(f"{FILE}: critical entry {i} needs a list of paths")
        review = raw.get("review", "deep")
        if review not in METHODS:
            raise InvalidDeclaration(f"{FILE}: critical entry {i}: review must be one of {', '.join(METHODS)}")
        rules.append(Rule(paths=tuple(paths), reason=str(raw.get("reason", "")), review=review))
    return rules


def fetch(repository: str, ref: str, gh: github.GhRunner = github.run_gh) -> list[Rule]:
    """The rules declared on `ref`, or none if the repository has no file."""
    return declared(repository, ref, gh) or []


def for_base(
    repository: str, base: str, default_branch: Callable[[], str], gh: github.GhRunner
) -> tuple[list[Rule], str, bool]:
    """The rules that apply to a pull request into `base`: (rules, the branch
    they come from, whether there is a file at all).

    A pull request into another branch than the default one, a step of a
    stack, reads them from its base branch; if that branch has no file,
    for example because it was created before the file reached the
    default branch, the default branch's declaration applies."""
    rules = declared(repository, base, gh)
    if rules is None and base != (default := default_branch()):
        rules, base = declared(repository, default, gh), default
    return rules or [], base, rules is not None


def declared(repository: str, ref: str, gh: github.GhRunner = github.run_gh) -> list[Rule] | None:
    """The rules declared on `ref`; None if there is no file there."""
    try:
        text = gh(
            ["api", f"repos/{repository}/contents/{FILE}?ref={ref}", "-H", "Accept: application/vnd.github.raw"],
            None,
        )
    except CommandError as error:
        if "404" in str(error) or "Not Found" in str(error):
            return None
        raise
    return parse(text)


@dataclass(frozen=True)
class Match:
    rule: Rule
    paths: tuple[str, ...]  # the changed paths it covers


def match(rules: list[Rule], changed: list[str]) -> list[Match]:
    found = []
    for rule in rules:
        covered = tuple(p for p in changed if rule.matches(p))
        if covered:
            found.append(Match(rule, covered))
    return found


def suggest(matches: list[Match], changed_lines: int) -> tuple[str, list[str]]:
    """A method and its reasons, without asking the reviewer: for listings and
    for preparing a run without a session.

    The most thorough method any matched rule asks for wins: ecosystem
    over deep over casual. Large changes get at least a deep review.
    """
    order = {"casual": 0, "deep": 1, "ecosystem": 2}
    mode = "casual"
    reasons = []
    for m in matches:
        reasons.append(f"{', '.join(m.paths[:3])}{', ...' if len(m.paths) > 3 else ''}: {m.rule.reason or 'critical'}")
        if order[m.rule.review] > order[mode]:
            mode = m.rule.review
    if changed_lines >= LARGE_CHANGE:
        reasons.append(f"large change ({changed_lines} lines)")
        if mode == "casual":
            mode = "deep"
    return mode, reasons


def markdown(rules: list[Rule], matches: list[Match], source: str | None = None, base: str | None = None) -> str:
    """The declaration, for the review session's context.

    `source`: the branch the rules come from, when it is not the base
    branch `base` (see `for_base`)."""
    where = "the base branch"
    if source and base and source != base:
        where = f"`{source}` (the base branch, `{base}`, has none)"
    if not rules:
        return f"# Critical paths\n\nThe repository declares none (no `{FILE}` on {where}).\n"
    lines = [f"# Critical paths\n\nDeclared by the repository in `{FILE}` on {where}.\n"]
    for rule in rules:
        lines.append(f"- `{'`, `'.join(rule.paths)}`: {rule.reason or 'critical'} (suggests a {rule.review} review)")
    lines.append("\n## Touched by this pull request\n")
    if matches:
        lines += [f"- {m.rule.reason or 'critical'}: `{'`, `'.join(m.paths)}`" for m in matches]
    else:
        lines.append("None.")
    return "\n".join(lines) + "\n"
