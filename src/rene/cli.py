"""The reviewer's command line.

    rene setup [--write-persona DIR]
    rene queue [REPOSITORY]
    rene log [--since YYYY-MM-DD] [--repository OWNER/REPO] [--all] [--json]
    rene publish RUN
    rene auth
    rene review [TARGET] [--with TARGET]... [--deep | --ecosystem] [--focus TEXT]
                [--ignore-ci] [--allow-run COMMIT] [--persona-ref REF]
                [--provider codex|claude|vibe] [--model MODEL]
                (--context-only | --dry-run)

`rene setup` checks, step by step, what a reviewer needs (tools,
configuration, GitHub account, persona, token), and says what to do next.

`rene queue` lists the open pull requests of a repository (by default,
the one checked out in the current directory) in the order the reviewer
should review them, with a suggested method and command for each.

TARGET is a pull request URL, a number, or `owner/repo#number`. Without
it, the reviewer reviews the pull request of the branch checked out in the
current directory. `--with` names pull requests of other repositories to
review jointly with it, as one change (see `rene/joint.py`).

`rene review` prepares, reviews and publishes under the reviewer's
account: running it is the approval to publish. Who the reviewer is
comes from `rene.toml` (see `rene/config.py`).
`--context-only` stops before the session, `--dry-run` before
publication; `rene publish` then publishes a dry run.
"""

import argparse
import dataclasses
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from rene import ci, context, critical, git, github, issues, policies, prompt, providers, publish, queue, runs, setup, stack
from rene import contributions as contributing
from rene import log as runlog
from rene import assessment, environment, joint, related
from rene import review as reviews
from rene.config import Config, ConfigError
from rene.config import load as load_config
from rene.shell import CommandError
from rene.terminal import Progress, Style

# Exit statuses.
OK = 0
ERROR = 1
USAGE = 2
CI_BLOCKED = 3
HEAD_MOVED = 4
RUN_NOT_ALLOWED = 5
NOT_PUBLISHED = 6
NOT_READY = 7  # `rene setup`: a step is not done yet

EFFORT = {"casual": "medium", "deep": "high", "ecosystem": "high"}


def github_url(owner: str, repo: str) -> str:
    return f"https://github.com/{owner}/{repo}.git"


@dataclass
class Environment:
    """What the CLI talks to. Tests replace parts of it."""

    config: Config = field(default_factory=load_config)
    gh: github.GhRunner = github.run_gh
    layout: runs.Layout | None = None  # default: the configured workspace
    remote_url: Callable[[str, str], str] = github_url
    provider: Callable[[str], providers.Provider] = providers.get
    # Installs the reviewed project's environment before a deep session.
    install_environment: Callable[[Path, Path], "environment.Installation | None"] = environment.install
    # gh authenticated as the reviewer, created only when publishing.
    reviewer_gh: Callable[[], github.GhRunner] | None = None
    caller_dir: Path = field(default_factory=lambda: Path(os.environ.get("RENE_CALLER_DIR", os.getcwd())))
    http: policies.HttpGet = policies.http_get
    style: Style = field(default_factory=Style.detect)
    # A status line updated in place, only when standard error is a terminal.
    live: bool = field(default_factory=lambda: sys.stderr.isatty())
    out: Callable[[str], None] = print
    err: Callable[[str], None] = lambda message: print(message, file=sys.stderr)
    # Asks the person running rene a question; None when nobody can answer.
    ask: Callable[[str], str] | None = field(
        default_factory=lambda: input if sys.stdin.isatty() and sys.stdout.isatty() else None
    )

    def __post_init__(self):
        if self.layout is None:
            self.layout = runs.Layout.for_workspace(self.config.workspace)
        if self.reviewer_gh is None:
            self.reviewer_gh = lambda: publish.gh_as_reviewer(publish.read_token(self.config), self.config)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="rene", description="An independent AI reviewer of pull requests.")
    commands = p.add_subparsers(dest="command", required=True)

    st = commands.add_parser("setup", help="check what the reviewer needs, and say what to do next")
    st.add_argument("--write-persona", metavar="DIR", type=Path, help="write a starter persona in DIR")

    q = commands.add_parser("queue", help="suggest which pull requests to review, in order")
    q.add_argument("repository", nargs="?", help="owner/repo (default: the repository of the current directory)")

    pub = commands.add_parser("publish", help="publish the review of a dry run")
    pub.add_argument("run", help="run directory, or its name under the runs directory")
    pub.add_argument(
        "--policy-confirmed",
        action="store_true",
        help="you read the policies of the repository, and of those reviewed jointly: they do not decline AI reviews",
    )
    pub.add_argument(
        "--contribute",
        metavar="N[,N...]|all",
        help="also post these suggested contributions to issues (numbers as listed); "
        "without it, a terminal asks for each",
    )

    log = commands.add_parser("log", help="what the reviewer did: reviews, outcomes, links")
    log.add_argument(
        "--since", type=date.fromisoformat, metavar="YYYY-MM-DD", help="runs started on or after this day (UTC)"
    )
    log.add_argument("--repository", metavar="OWNER/REPO", help="only this repository")
    log.add_argument("--all", action="store_true", help="also runs that only prepared the context")
    log.add_argument("--json", action="store_true", help="as JSON, for other tools (versioned format)")

    commands.add_parser("auth", help="check the reviewer's GitHub token")

    review = commands.add_parser("review", help="review a pull request")
    review.add_argument("target", nargs="?", help="pull request URL, number, or owner/repo#number")
    review.add_argument(
        "--with",
        dest="joint",
        metavar="TARGET",
        action="append",
        default=[],
        help="a pull request to review jointly with TARGET, as one change (URL or owner/repo#number); "
        "the review is published on TARGET, and this one gets a link to it. Repeat for several",
    )
    mode = review.add_mutually_exclusive_group()
    for method in critical.METHODS:
        mode.add_argument(f"--{method}", dest="mode", action="store_const", const=method, help=f"{method} review")
    review.set_defaults(mode=None)  # None: the reviewer decides
    review.add_argument("--focus", help="what the review should look at first")
    review.add_argument("--ignore-ci", action="store_true", help="review even if CI is failing or pending")
    review.add_argument(
        "--allow-run",
        metavar="COMMIT",
        help="let a deep review run the code of an author not trusted in rene.toml, "
        "at this commit (the one assessed, at least 7 characters)",
    )
    review.add_argument("--persona-ref", help="branch of the persona repository to use (default: rene.toml's)")
    review.add_argument(
        "--provider", choices=providers.NAMES, help="who runs the session (default: rene.toml's, or codex)"
    )
    review.add_argument("--model", help="model to use (default: rene.toml's, or the provider's)")
    stage = review.add_mutually_exclusive_group()
    stage.add_argument("--context-only", action="store_true", help="prepare the session's workspace, without starting it")
    stage.add_argument("--dry-run", action="store_true", help="run the review and show it, without publishing it")
    return p


@dataclass
class Prepared:
    pr: github.PullRequest
    status: ci.CiStatus
    run_dir: Path
    persona_sha: str
    persona_root: Path
    matches: list[critical.Match]
    record: dict
    jointly: list[joint.Joint] = field(default_factory=list)


def prepare(args: argparse.Namespace, env: Environment) -> Prepared | int:
    """Steps 1 to 5: everything up to starting the session."""
    # 1. The pull request and its head commit.
    pr = github.view_pull_request(args.target, env.caller_dir, env.gh)
    s = env.style
    env.out(f"{s(pr.title, 'bold')} {s(pr.url, 'dim')}")
    env.out(s.label("Head commit", f"{pr.head_sha[:7]} (by @{pr.author})"))
    if pr.state != "OPEN" or pr.is_draft:
        env.err(f"Note: the pull request is {'a draft' if pr.is_draft else pr.state.lower()}.")
    if args.target is None:
        local = git.head(env.caller_dir)
        if local and local != pr.head_sha:
            env.err(f"Note: this checkout is at {local[:7]}; {env.config.name} reviews the pushed head {pr.head_sha[:7]}.")

    # 2. CI of that commit.
    status = ci.summarize(pr.checks)
    env.out(f"{s('CI:', 'bold')} {s.ci(status.overall)}")
    if not ci.allows_review(status):
        for check in status.blocking():
            env.err(f"  {s.ci(check.state)}: {check.name} {s(f'({check.detail})', 'dim')}")
        if not args.ignore_ci:
            env.err(s.failure("Not reviewed", f"{env.config.name} does not review a commit whose CI is failing or pending. Use --ignore-ci to review anyway."))
            return CI_BLOCKED
        env.err("Reviewing anyway (--ignore-ci).")

    # The pull requests reviewed jointly, and their CI: the same rules.
    others: list[tuple[github.PullRequest, ci.CiStatus]] = []
    for target in args.joint:
        if not re.match(r"^(https://|[^/\s]+/[^#\s]+#\d+$)", target):
            env.err(s.failure("Not reviewed", f"--with {target}: name it by URL or owner/repo#number"))
            return USAGE
        other = github.view_pull_request(target, None, env.gh)
        if joint.same(other, pr) or any(joint.same(other, o) for o, _ in others):
            env.err(s.failure("Not reviewed", f"--with {target}: {other.slug}#{other.number} is already reviewed"))
            return USAGE
        other_status = ci.summarize(other.checks)
        env.out(
            s.label("Jointly with", f"{other.slug}#{other.number} at {other.head_sha[:7]} (by @{other.author})")
            + f", CI: {s.ci(other_status.overall)}"
        )
        if other.state != "OPEN" or other.is_draft:
            env.err(f"Note: {other.slug}#{other.number} is {'a draft' if other.is_draft else other.state.lower()}.")
        if not ci.allows_review(other_status):
            for check in other_status.blocking():
                env.err(f"  {s.ci(check.state)}: {check.name} {s(f'({check.detail})', 'dim')}")
            if not args.ignore_ci:
                env.err(s.failure("Not reviewed", f"the CI of {other.slug}#{other.number} is failing or pending. Use --ignore-ci to review anyway."))
                return CI_BLOCKED
        others.append((other, other_status))

    # Publishing: check the repositories before spending a review on them.
    if not (args.context_only or args.dry_run):
        for slug in [pr.slug] + [o.slug for o, _ in others]:
            try:
                publish.check_repository(slug, env.gh)
            except publish.Refused as error:
                env.err(s.failure("Not reviewed", f"{env.config.name} will not publish there: {error}. Use --dry-run to review without publishing."))
                return NOT_PUBLISHED

    # 3. The code at that commit, in its own worktree.
    layout = env.layout
    run_dir = layout.new_run(pr.owner, pr.repo, pr.number, pr.head_sha)
    mirror = git.ensure_mirror(layout.mirror(pr.owner, pr.repo))
    fetched = git.fetch(
        mirror,
        env.remote_url(pr.owner, pr.repo),
        f"refs/pull/{pr.number}/head",
        f"refs/rene/pull/{pr.number}",
    )
    if fetched != pr.head_sha:
        env.err(f"The pull request's head moved to {fetched[:7]} while preparing. Run again.")
        return HEAD_MOVED
    git.add_worktree(mirror, run_dir / "worktree", pr.head_sha)
    jointly: list[joint.Joint] = []
    for other, other_status in others:
        try:
            jointly.append(
                joint.check_out(
                    run_dir,
                    other,
                    other_status,
                    git.ensure_mirror(layout.mirror(other.owner, other.repo)),
                    env.remote_url(other.owner, other.repo),
                    env.gh,
                )
            )
        except joint.HeadMoved as error:
            env.err(f"{error}. Run again.")
            return HEAD_MOVED

    # 4. The reviewer's persona, methods and knowledge, at a recorded commit.
    cfg = env.config
    args.persona_ref = args.persona_ref or cfg.persona_ref
    persona_mirror = git.ensure_mirror(layout.mirror(cfg.persona_owner, cfg.persona_repo))
    persona_sha = git.fetch(
        persona_mirror,
        env.remote_url(cfg.persona_owner, cfg.persona_repo),
        f"refs/heads/{args.persona_ref}",
        "refs/rene/persona",
    )
    persona_root = run_dir / "context" / "persona"
    git.extract(persona_mirror, persona_sha, cfg.persona_paths(), persona_root)

    # 5. The pull request's public context: where it stands in a stack, and
    # what the repository declares critical (on the base branch, or else
    # on the default branch).
    found = stack.find(pr, env.gh)
    rules, rules_branch, _ = critical.for_base(pr.slug, pr.base_ref, lambda: found.default_branch, env.gh)
    matches = critical.match(rules, pr.files)
    (run_dir / "context").mkdir(parents=True, exist_ok=True)
    (run_dir / "context" / "critical.md").write_text(
        critical.markdown(rules, matches, source=rules_branch, base=pr.base_ref)
    )
    (run_dir / "context" / "stack.md").write_text(stack.markdown(found, pr))
    context.write_context(
        run_dir / "context",
        pr,
        status,
        github.diff(pr, env.gh),
        github.review_comments(pr, env.gh),
        args.focus,
    )
    gathered = policies.gather(pr.slug, pr.base_ref, env.gh, env.http)
    policies.write(run_dir / "context" / "policies", gathered)
    if jointly:
        (run_dir / "context" / "joint" / "README.md").write_text(joint.readme(pr, jointly))
        for other, _ in others:
            policies.write(
                run_dir / "context" / "policies" / "joint" / other.slug.replace("/", "-"),
                policies.gather(other.slug, other.base_ref, env.gh, env.http),
            )
    behind, files = issues.gather(
        pr,
        pr.closing,
        [(entry.number, entry.body) for entry in found.below],
        cfg.related_to(pr.slug),
        cfg.account,
        env.gh,
        joint=[other for other, _ in others],
    )
    issues.write(run_dir / "context" / "issues", files)
    # Where the review may contribute, and those repositories' policies.
    visibility = issues.Visibility(env.gh)
    targets = [slug for slug in contribution_targets(pr, behind, cfg) if visibility.public(slug)]
    for slug in targets[1:]:
        policies.write(
            run_dir / "context" / "policies" / "other" / slug.replace("/", "-"),
            policies.gather(slug, None, env.gh, env.http),
        )

    record = {
        "pull_request": pr.url,
        "repository": pr.slug,
        "number": pr.number,
        "head_sha": pr.head_sha,
        "author": pr.author,
        "mode": None,
        "focus": args.focus,
        "persona_ref": args.persona_ref,
        "persona_sha": persona_sha,
        "ci": status.overall,
        "ci_ignored": args.ignore_ci and not ci.allows_review(status),
        "stack": found.summary() or None,
        "joint": [j.to_json() for j in jointly],
        "issues": [str(issue.ref) for issue in behind.issues],
        "contribution_repositories": targets,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "stage": "context",
    }
    runs.write_record(run_dir, record)
    env.out(s.label("Methodology", f"{cfg.persona}@{persona_sha[:7]} ({args.persona_ref})"))
    unread = f", {len(gathered.unread)} linked not read" if gathered.unread else ""
    env.out(s.label("Policies", f"{len(gathered.documents)} documents{unread}"))
    env.out(s.label("Issues", behind.summary()))
    if found:
        env.out(s.label("Stack", found.summary().replace("`", "")))
    env.out(s.label("Prepared", str(run_dir), "dim"))
    _suggest_joint(pr, behind, args, env)
    return Prepared(pr, status, run_dir, persona_sha, persona_root, matches, record, jointly)


def _suggest_joint(pr: github.PullRequest, behind: issues.Gathered, args: argparse.Namespace, env: Environment) -> None:
    """Open pull requests of other repositories the pull request refers to, or
    that refer to it, may be the other side of one change: say how to review
    them jointly. A suggestion only: the person decides."""
    if args.joint:
        return
    candidates = [
        i.ref
        for i in behind.issues
        if i.is_pull_request and i.state == "open" and i.ref.slug.lower() != pr.slug.lower()
    ]
    if candidates:
        target = f"{pr.slug}#{pr.number}"
        refs = " ".join(f"--with {ref}" for ref in candidates)
        env.err(
            env.style.wrap(
                f"Note: this pull request refers to {', '.join(map(str, candidates))}, open in another repository. "
                f"If they are one change, review them jointly: {env.style.command(f'rene review {target} {refs}')}"
            )
        )


MAX_OTHER_REPOSITORIES = 6


def contribution_targets(pr: github.PullRequest, behind: issues.Gathered, cfg: Config) -> list[str]:
    """The repositories a review may contribute to: the reviewed one, then
    those of the issues it read and the related ones (at most
    MAX_OTHER_REPOSITORIES). None if reviews do not contribute."""
    if not cfg.contributes:
        return []
    others = [issue.ref.slug for issue in behind.issues] + list(cfg.related_to(pr.slug))
    others = [slug for slug in dict.fromkeys(others) if slug.lower() != pr.slug.lower()]
    return [pr.slug] + others[:MAX_OTHER_REPOSITORIES]


def check_out_related(prepared: Prepared, env: Environment) -> list[related.Checkout]:
    """For an ecosystem review: the related repositories, checked out."""
    pr, cfg = prepared.pr, env.config
    slugs = related.candidates(pr.slug, cfg.related_to(pr.slug), prepared.record.get("issues", []))
    jointly = {j.repository.lower() for j in prepared.jointly}
    slugs = [slug for slug in slugs if slug.lower() not in jointly]
    if not slugs:
        return []
    visibility = issues.Visibility(env.gh)
    done, skipped = related.checkout(
        prepared.run_dir,
        slugs,
        env.layout,
        env.remote_url,
        lambda slug: stack.default_branch(slug, env.gh),
        visibility.public,
    )
    (prepared.run_dir / "related").mkdir(exist_ok=True)
    (prepared.run_dir / "related" / "README.md").write_text(related.markdown(done, skipped))
    prepared.record["related_checkouts"] = [dataclasses.asdict(c) for c in done]
    runs.write_record(prepared.run_dir, prepared.record)
    s = env.style
    env.out(s.label("Related", ", ".join(f"{c.repository}@{c.sha[:7]}" for c in done) or "none checked out"))
    return done


def install_environment(args: argparse.Namespace, env: Environment, prepared: Prepared) -> None:
    """For a deep review allowed to run code: the project's environment,
    installed before the session, which has no network."""
    context = prepared.run_dir / "context" / "environment.md"
    if args.context_only:
        context.write_text(environment.markdown(None, environment.NOT_INSTALLED))
        return
    s = env.style
    command = environment.declared(prepared.run_dir / "worktree")
    if command:
        env.out(s.progress(f"Installing the project's environment ({' '.join(command)})..."))
    installed = env.install_environment(prepared.run_dir / "worktree", prepared.run_dir)
    context.write_text(environment.markdown(installed))
    if installed is not None:
        prepared.record["environment"] = installed.as_record()
        runs.write_record(prepared.run_dir, prepared.record)
        status = "installed" if installed.ok else installed.detail
        color = "green" if installed.ok else "yellow"
        env.out(s.label("Environment", s(f"{' '.join(installed.command)}: {status}", color)))


def may_run(pr: github.PullRequest, args: argparse.Namespace, env: Environment) -> bool:
    """Deep reviews run code: trusted authors' (rene.toml), or that of the
    commit approved with --allow-run, the one assessed."""
    if pr.author in env.config.trusted_authors:
        return True
    approved = (args.allow_run or "").lower()
    if len(approved) >= 7 and pr.head_sha.startswith(approved):
        return True
    if approved:
        env.err(
            env.style.wrap(
                f"--allow-run {approved} approves another commit: the pull request is at {pr.head_sha[:7]}. "
                f"{env.config.name} assesses this one first."
            )
        )
    return False


def assess(args: argparse.Namespace, env: Environment, prepared: Prepared) -> None:
    """The reviewer's read-only assessment of what running the code would do."""
    s, cfg = env.style, env.config
    env.out(s.progress(f"A deep review would run the code of @{prepared.pr.author}: {cfg.name} assesses it first..."))
    persona = [
        prompt._persona_section(prepared.persona_root, cfg, name)
        for name in ("README.md", "principles.md", "methods/deep.md")
    ]
    progress = Progress(s, env.out, env.live, name=cfg.name)
    try:
        result = env.provider(args.provider)(
            providers.Session(
                run_dir=prepared.run_dir,
                prompt=assessment.compose(persona, prepared.persona_sha, prepared.pr, cfg),
                schema=assessment.SCHEMA,
                writable=False,
                effort="medium",
                model=args.model,
                name="assessment",
                progress=progress,
                provider_home=cfg.provider_home(args.provider),
            )
        )
    finally:
        env.out(s.progress(progress.finish()))
    found = assessment.parse(result.output)
    (prepared.run_dir / "assessment.json").write_text(json.dumps(found, indent=2) + "\n")
    text = assessment.markdown(found, prepared.pr, cfg.name)
    path = assessment.write(prepared.run_dir, text)
    prepared.record.update(
        stage="assessed", assessment=found["recommendation"], contributors=[result.contributor()]
    )
    runs.write_record(prepared.run_dir, prepared.record)
    env.out("")
    env.out(s.markdown(text))
    env.out(s.label("Saved", str(path), "dim"))
    target = f"{prepared.pr.slug}#{prepared.pr.number}"
    env.err(
        s.wrap(
            f"Not run: {cfg.name} runs @{prepared.pr.author}'s code only once you approve it. If you do, "
            "after reading the assessment: "
            + s.command(f"rene review {target} --deep --allow-run {prepared.pr.head_sha[:12]}")
        )
    )


@dataclass
class Method:
    mode: str
    focus: str | None
    source: str  # "requested", "reviewer" or "suggested"
    reasons: list[str]


def choose_method(args: argparse.Namespace, env: Environment, prepared: Prepared) -> Method:
    """The method of the review: as requested, or chosen by the reviewer.

    Without a session (--context-only), the suggestion from the declared
    critical paths and the size of the change stands in for the reviewer's choice.
    """
    if args.mode:
        return Method(args.mode, args.focus, "requested", [])
    if args.context_only:
        mode, reasons = critical.suggest(prepared.matches, prepared.pr.changed_lines)
        return Method(mode, args.focus, "suggested", reasons)

    env.out(env.style.progress(f"{env.config.name} is choosing the method..."))
    progress = Progress(env.style, env.out, env.live, narrate=False)
    try:
        result = env.provider(args.provider)(
            providers.Session(
                run_dir=prepared.run_dir,
                prompt=prompt.compose_triage(
                    prepared.persona_root, prepared.persona_sha, prepared.pr, args.focus, env.config, prepared.jointly
                ),
                schema=prompt.TRIAGE_SCHEMA,
                writable=False,
                effort="low",
                model=args.model,
                name="triage",
                progress=progress,
                provider_home=env.config.provider_home(args.provider),
            )
        )
    finally:
        progress.finish()
    (prepared.run_dir / "triage.json").write_text(json.dumps(result.output, indent=2) + "\n")
    choice = prompt.parse_triage(result.output)
    focus = args.focus or choice["focus"] or None
    return Method(choice["mode"], focus, "reviewer", choice["reasons"])


def run_session(args: argparse.Namespace, env: Environment, prepared: Prepared) -> int:
    """Steps 6 to 8: run the session, check its output, check the head again."""
    run_dir, record = prepared.run_dir, prepared.record

    # 6. A fresh, isolated session.
    provider = env.provider(args.provider)
    env.out(env.style.progress(f"Reviewing with {args.provider} ({args.mode})..."))
    session = providers.Session(
        run_dir=run_dir,
        prompt=(run_dir / "prompt.md").read_text(),
        schema=reviews.SCHEMA,
        writable=args.mode == "deep",
        effort=EFFORT[args.mode],
        model=args.model,
        name="review",
        progress=Progress(env.style, env.out, env.live, name=env.config.name),
        provider_home=env.config.provider_home(args.provider),
    )
    try:
        result = provider(session)
    finally:
        env.out(env.style.progress(session.progress.finish()))
    (run_dir / "review.json").write_text(json.dumps(result.output, indent=2) + "\n")

    # 7. Validate, render, and look for anything private.
    try:
        review = reviews.parse(result.output)
    except reviews.InvalidReview as error:
        env.err(f"The session's output is not a valid review: {error}. See {run_dir / 'review.json'}")
        return ERROR
    review = reviews.relativize(review, str(run_dir), joint.prefixes(prepared.jointly, str(run_dir)))
    record["joint_findings"] = {
        j.ref: sum(1 for f in review.findings if joint.concerns(f.location, j)) for j in prepared.jointly
    }
    header = reviews.Header(
        repository=prepared.pr.slug,
        head_sha=prepared.pr.head_sha,
        mode=args.mode,
        focus=args.focus,
        mode_source=record["mode_source"],
        provider=result.provider,
        model=result.model,
        agents=(result.agent,) if result.agent else (),
        persona_sha=prepared.persona_sha,
        ci=prepared.status.overall,
        ci_ignored=record["ci_ignored"],
        stack=record.get("stack"),
        joint=tuple(
            f"[{j.ref}]({j.url}) at [`{j.head_sha[:7]}`](https://github.com/{j.repository}/commit/{j.head_sha})"
            for j in prepared.jointly
        ),
    )
    markdown = reviews.render(review, header, env.config)
    (run_dir / "review.md").write_text(markdown)
    record["private_patterns"] = [re.escape(text) for text in result.private]
    forbidden = env.config.forbidden + tuple(record["private_patterns"])
    private = reviews.privacy_problems(markdown, forbidden, str(env.layout.root))

    # Contributions to issues: checked, previewed, published by `rene publish`.
    record["contributors"] = [result.contributor()]
    proposed = contributing.check(
        review.contributions,
        comments=env.config.issue_comments,
        issues=env.config.create_issues,
        read=set(record.get("issues", [])),
        repositories=set(record.get("contribution_repositories", [])),
    )
    for c in proposed:
        body = contributing.render_for(c, env.config, record, None)
        leaks = reviews.privacy_problems(body, forbidden, str(env.layout.root))
        if leaks and not c.problem:
            c.problem = f"it contains {', '.join(leaks)}"
    (run_dir / "contributions.json").write_text(json.dumps([c.to_json() for c in proposed], indent=2) + "\n")
    (run_dir / "contributions.md").write_text(contributing.preview(proposed, env.config, record))

    # 8. Has the pull request moved on during the review?
    now = github.view_pull_request(prepared.pr.url, None, env.gh)
    moved = now.head_sha != prepared.pr.head_sha
    joint_moved = []
    for j in prepared.jointly:
        sha = github.view_pull_request(j.url, None, env.gh).head_sha
        if sha != j.head_sha:
            joint_moved.append(f"{j.ref} has moved to {sha[:7]}")

    record.update(
        stage="reviewed",
        provider=result.provider,
        model=result.model,
        findings=len(review.findings),
        contributions=len([c for c in proposed if not c.problem]),
        privacy_problems=private,
        head_moved_to=now.head_sha if moved else None,
        forbids_ai_reviews=review.forbids_ai_reviews,
        policy_evidence=review.policy_evidence,
    )
    runs.write_record(run_dir, record)

    s = env.style
    env.out("")
    env.out(s.markdown(markdown))
    env.out("")
    if private:
        env.err(s.warning(f"the review contains {', '.join(private)}. It must not be published as is."))
    if moved:
        env.err(s.warning(f"the pull request has moved to {now.head_sha[:7]} since the review started."))
    for note in joint_moved:
        env.err(s.warning(f"{note} since the review started: its notice will not be posted."))
    if review.forbids_ai_reviews and args.dry_run:  # when publishing, the refusal says it
        env.err(s.warning(f"{prepared.pr.slug} declines AI reviews, or {env.config.name} is unsure: {review.policy_evidence}"))
    for number, c in enumerate(proposed, start=1):
        if c.problem:
            env.err(s.warning(f"not suggested: {c.describe()}: {c.problem}"))
        else:
            env.out(s(f"Suggestion {number}: ", "bold") + c.describe())
            env.out(s.wrap(s(c.reason, "dim"), indent="  ", first="  "))
    env.out(s.label("Saved", str(run_dir / "review.md"), "dim"))
    if proposed:
        env.out(s.label("Contributions", str(run_dir / "contributions.md"), "dim"))
    return OK


def review(args: argparse.Namespace, env: Environment) -> int:
    args.provider = args.provider or env.config.provider
    args.model = args.model or env.config.model
    prepared = prepare(args, env)
    if isinstance(prepared, int):
        return prepared

    method = choose_method(args, env, prepared)
    s = env.style
    focus = f", focus: {method.focus}" if method.focus else ""
    source = env.config.name if method.source == "reviewer" else method.source
    env.out(s.wrap(f"{s.mode(method.mode)} ({source}){focus}", indent="  ", first=s("Method: ", "bold")))
    for reason in method.reasons:
        env.out(s.wrap(s(reason, "dim"), indent="    ", first=s("  - ", "dim")))
    if method.mode == "deep" and not args.context_only and args.provider == "vibe":
        env.err(s.failure("Not run", "Mistral Vibe has no sandbox, so it does not run deep reviews."))
        env.err("Run it with --provider codex or --provider claude, or ask for another method.")
        return USAGE
    untrusted = [j for j in prepared.jointly if j.author not in env.config.trusted_authors]
    if method.mode == "deep" and not args.context_only and untrusted:
        env.err(
            s.failure(
                "Not run",
                "a deep joint review runs the code of every pull request, and only trusted authors' "
                f"(rene.toml): {', '.join(f'{j.ref} is by @{j.author}' for j in untrusted)}.",
            )
        )
        env.err("Review them jointly with another method, or each on its own with --deep.")
        return USAGE
    if method.mode == "deep" and not args.context_only and not may_run(prepared.pr, args, env):
        # Another author's code: assess what running it would do, and stop.
        assess(args, env, prepared)
        return RUN_NOT_ALLOWED
    args.mode, args.focus = method.mode, method.focus
    checkouts = check_out_related(prepared, env) if method.mode == "ecosystem" else []
    if method.mode == "deep":
        install_environment(args, env, prepared)
    (prepared.run_dir / "prompt.md").write_text(
        prompt.compose(
            prepared.persona_root,
            prepared.persona_sha,
            prepared.pr,
            method.mode,
            method.focus,
            env.config,
            stacked=bool(prepared.record.get("stack")),
            related=[c.path for c in checkouts],
            joint=prepared.jointly,
        )
    )
    if method.focus and not (prepared.run_dir / "context" / "focus.md").exists():
        (prepared.run_dir / "context" / "focus.md").write_text(f"# Requested focus\n\n{method.focus}\n")
    prepared.record.update(mode=method.mode, focus=method.focus, mode_source=method.source, mode_reasons=method.reasons)
    runs.write_record(prepared.run_dir, prepared.record)

    if args.context_only:
        env.out("  " + s.label("Instructions", str(prepared.run_dir / "prompt.md"), "dim"))
        return OK
    status = run_session(args, env, prepared)
    if status != OK or args.dry_run:
        return status
    return publish_run(prepared.run_dir, env)


def publish_run(
    run_dir: Path, env: Environment, policy_confirmed: bool = False, contribute: str | None = None
) -> int:
    """Publish a run's review, then the suggested contributions someone chooses."""
    s = env.style
    record = json.loads((run_dir / "run.json").read_text())
    offers = publish.offered(run_dir)
    pending = publish.joint_pending(record)
    try:
        if record.get("published_url") and (offers or pending):
            env.out(s.label("Review", f"already published: {record['published_url']}", "dim"))
        else:
            url = publish.publish(
                run_dir, env.gh, env.reviewer_gh, env.config, policy_confirmed, workspace=str(env.layout.root)
            )
            env.out(s.success("Published", url))
        failed = False
        for j, why in publish.publish_joint(run_dir, env.gh, env.reviewer_gh, env.config, workspace=str(env.layout.root)):
            if why:
                failed = True
                env.err(s.failure("Not posted", f"the notice on {j.ref}: {why}"))
            else:
                env.out(s.success("Posted", f"the notice on {j.ref}: {j.published_url}"))
        if failed:
            env.err(f"To try again: {s.command(f'rene publish {run_dir.name}')}")
        if not offers:
            return NOT_PUBLISHED if failed else OK
        chosen = choose(offers, contribute, run_dir, record, env)
        if chosen is None:
            return USAGE
        results = publish.publish_contributions(
            run_dir, env.gh, env.reviewer_gh, env.config, chosen, workspace=str(env.layout.root)
        )
    except publish.PolicyUnclear as error:
        env.err(s.failure("Not published", str(error)))
        env.err(
            s.wrap(
                "The review is saved. If you read the repository's policies and they do not decline "
                f"AI reviews: {s.command(f'rene publish {run_dir.name} --policy-confirmed')}"
            )
        )
        return NOT_PUBLISHED
    except publish.Refused as error:
        env.err(s.failure("Not published", str(error)))
        env.err(f"The review is saved; once resolved: {s.command(f'rene publish {run_dir.name}')}")
        return NOT_PUBLISHED
    for c, why in results:
        if why:
            env.err(s.failure("Not posted", f"{c.describe()}: {why}"))
        else:
            env.out(s.success("Posted", f"{c.describe()}: {c.url}"))
    left = publish.offered(run_dir)
    if left:
        env.out(s.label("Not posted", ", ".join(f"{i}. {c.describe()}" for i, c in left.items()), "dim"))
        env.out(f"To post one later: {s.command(f'rene publish {run_dir.name} --contribute N')}")
    return NOT_PUBLISHED if any(why for _, why in results) else OK


def choose(
    offers: dict[int, contributing.Contribution],
    contribute: str | None,
    run_dir: Path,
    record: dict,
    env: Environment,
) -> set[int] | None:
    """Which suggestions to post: those named by --contribute, or, in a
    terminal, those the person accepts one by one. None for an invalid choice."""
    s = env.style
    if contribute is not None:
        if contribute.strip().lower() == "all":
            return set(offers)
        try:
            numbers = {int(n) for n in contribute.split(",") if n.strip()}
        except ValueError:
            numbers = {0}
        unknown = sorted(numbers - set(offers))
        if unknown:
            available = ", ".join(map(str, offers)) or "none"
            env.err(s.failure("Not posted", f"no suggestion {unknown[0]} to post (available: {available})"))
            return None
        return numbers
    env.out("")
    env.out(s(f"{env.config.name} suggests {len(offers)} contribution(s) to issues.", "bold"))
    if env.ask is None:
        for i, c in offers.items():
            env.out(f"  {i}. {c.describe()}: {c.reason}")
        env.out(f"See them in {run_dir / 'contributions.md'}.")
        return set()
    chosen = set()
    for i, c in offers.items():
        env.out("")
        env.out(s(f"{i}. {c.describe()}", "bold"))
        env.out(s.wrap(s(f"Why: {c.reason}", "dim")))
        if c.kind == "issue":
            env.out(s(c.title, "bold"))
        env.out(s.markdown(contributing.render_for(c, env.config, record, None)))
        if env.ask("Post it? [y/N] ").strip().lower() in ("y", "yes"):
            chosen.add(i)
    return chosen


def show_log(args: argparse.Namespace, env: Environment) -> int:
    keep = runlog.Filter(since=args.since, repository=args.repository, everything=args.all)
    items = runlog.entries(env.layout.root / "runs", keep)
    if args.json:
        env.out(runlog.as_json(items).rstrip("\n"))
    else:
        for line in runlog.as_text(items, env.style):
            env.out(line)
    return OK


def show_auth(env: Environment) -> int:
    try:
        gh = env.reviewer_gh()
    except publish.Refused as error:
        env.err(str(error))
        return NOT_PUBLISHED
    who = publish.login(gh)
    granted = publish.scopes(gh)
    s = env.style
    env.out(s.label("Token of", who))
    env.out(s.label("Scopes", ", ".join(granted) or "(none reported)"))
    if who != env.config.account:
        env.err(s.failure("Wrong token", f"This token is not {env.config.account}'s."))
        return NOT_PUBLISHED
    extra = [scope for scope in granted if scope != "public_repo"]
    if extra:
        env.err(s.warning(f"more than public_repo is granted: {', '.join(extra)}. {env.config.name} needs only public_repo."))
    pushable = publish.pushable_repositories(gh)
    if pushable:
        env.err(s.warning(f"{env.config.name} could push code to: {', '.join(pushable)}. It should only post reviews."))
        return NOT_PUBLISHED
    env.out(s.label("Push access", f"none ({env.config.name} can only post reviews)", "green"))
    return OK


def show_queue(args: argparse.Namespace, env: Environment) -> int:
    repository = args.repository or github.current_repository(env.caller_dir, env.gh)
    pull_requests = github.open_pull_requests(repository, queue.LIST_FIELDS, env.gh)
    dry_runs = queue.local_dry_run_heads(env.layout.root / "runs", repository)
    rules: dict[str, list] = {}

    def rules_for(base: str) -> list:
        if base not in rules:
            rules[base] = critical.for_base(repository, base, lambda: stack.default_branch(repository, env.gh), env.gh)[0]
        return rules[base]

    items = queue.prioritize(pull_requests, rules_for, dry_runs, env.config.account)
    env.out(queue.render(repository, items, env.style, local=args.repository is None))
    return OK


def run_setup(args: argparse.Namespace, env: setup.SetupEnv | None = None) -> int:
    """`rene setup`: works without a configuration, since it helps write one."""
    env = env or setup.SetupEnv(ask=input if sys.stdin.isatty() else None, style=Style.detect())
    if args.write_persona:
        try:
            cfg = load_config(env.config_path)
        except ConfigError as error:
            env.out(f"rene: {error}")
            return USAGE
        written = setup.write_persona(args.write_persona, cfg)
        for path in written:
            env.out(f"Wrote {path}")
        if not written:
            env.out(f"Nothing written: {args.write_persona / cfg.persona_dir} already has every file.")
        env.out(f"Adapt them, then push them to {cfg.persona} ({cfg.persona_dir}/ on {cfg.persona_ref}).")
        return OK
    try:
        return OK if setup.run(env) else NOT_READY
    except (CommandError, ConfigError) as error:
        env.out(f"rene: {error}")
        return ERROR


def main(argv: list[str], env: Environment | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "setup":
        return run_setup(args)
    try:
        env = env or Environment()
    except ConfigError as error:
        print(f"rene: {error}", file=sys.stderr)
        return USAGE
    try:
        if args.command == "review":
            return review(args, env)
        if args.command == "log":
            return show_log(args, env)
        if args.command == "queue":
            return show_queue(args, env)
        if args.command == "publish":
            run_dir = publish.resolve_run(args.run, env.layout.root / "runs")
            return publish_run(run_dir, env, args.policy_confirmed, args.contribute)
        if args.command == "auth":
            return show_auth(env)
    except (CommandError, ValueError, providers.ProviderError, publish.Refused) as error:
        env.err(env.style.failure("rene", str(error)))
        return ERROR
    return USAGE
