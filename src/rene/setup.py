"""`rene setup`: guide someone through setting up their reviewer.

The setup is a checklist. Each step is checked, in order; the first one
that is not done says exactly what to do. Run it again after each step:
it is safe to repeat, and changes nothing but the configuration file,
and only when there is none and you answer its questions.

1. Tools: git, gh (logged in).
2. Configuration: `rene.toml`, written from a few questions if missing.
3. Provider: the CLI that runs sessions (codex, claude or vibe), logged in.
4. The reviewer's GitHub account: it exists, is a user, and is not you.
5. The persona repository: public, with the files a review reads.
6. The reviewer's token: theirs, `public_repo` only, no push access.

`rene setup --write-persona DIR` writes a starter persona to adapt and
push as the persona repository.
"""

import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from rene import config as configuration
from rene import github, publish
from rene.config import Config, ConfigError
from rene.prompt import MODES
from rene.shell import CommandError, run_text
from rene.terminal import Style

TEMPLATE = Path(__file__).parent / "persona_template"
REQUIRED_PERSONA_FILES = ["README.md", "principles.md", "review-format.md"] + [f"methods/{m}.md" for m in MODES]


@dataclass
class Step:
    title: str
    done: bool
    detail: str = ""
    todo: list[str] = field(default_factory=list)  # what to do, when not done


@dataclass
class SetupEnv:
    """What setup talks to. Tests replace parts of it."""

    gh: github.GhRunner = github.run_gh
    which: Callable[[str], str | None] = shutil.which
    config_path: Path = field(default_factory=lambda: configuration.default_path())
    codex_login: Path = field(default_factory=lambda: Path.home() / ".codex" / "auth.json")
    vibe_login: Path = field(default_factory=lambda: Path.home() / ".vibe" / ".env")
    run: Callable[[list[str]], str] = run_text
    environ: dict[str, str] = field(default_factory=lambda: dict(os.environ))
    ask: Callable[[str], str] | None = None  # None: not interactive, ask nothing
    reviewer_gh: Callable[[Config], github.GhRunner] = lambda cfg: publish.gh_as_reviewer(publish.read_token(cfg))
    style: Style = field(default_factory=Style)
    out: Callable[[str], None] = print


# 1. Tools.


def check_tools(env: SetupEnv) -> tuple[Step, str | None]:
    """The tools, and the login of the person running setup."""
    missing = [tool for tool in ("git", "gh") if not env.which(tool)]
    if missing:
        return Step(
            "Tools",
            False,
            f"missing: {', '.join(missing)}",
            ["Install them:", "  git: https://git-scm.com", "  gh, the GitHub CLI: https://cli.github.com"],
        ), None
    try:
        you = json.loads(env.gh(["api", "user"], None))["login"]
    except (CommandError, KeyError, json.JSONDecodeError):
        return Step("Tools", False, "gh is not logged in", ["Log in to GitHub, as yourself: gh auth login"]), None
    return Step("Tools", True, f"git, gh (logged in as {you})"), you


PROVIDERS = {
    "codex": ("Codex", "https://github.com/openai/codex", "codex login"),
    "claude": ("Claude Code", "https://claude.com/claude-code", "claude auth login"),
    "vibe": ("Mistral Vibe", "https://github.com/mistralai/mistral-vibe", "vibe (it asks you to sign in)"),
}


def check_provider(env: SetupEnv, cfg: Config) -> Step:
    """The CLI that runs review sessions, logged in with your own subscription."""
    label, url, login = PROVIDERS[cfg.provider]
    title = f"Provider {cfg.provider}"
    if not env.which(cfg.provider):
        return Step(title, False, f"{label} is not installed", [
            f"Install {label}: {url}",
            "Or choose another provider in rene.toml ([provider] name: codex, claude or vibe).",
        ])
    log_in = [f"Log in to {label}, with your own subscription: {login}"]
    if cfg.provider == "codex" and not env.codex_login.exists():
        return Step(title, False, "Codex is not logged in", log_in)
    if cfg.provider == "claude":
        try:
            logged_in = json.loads(env.run(["claude", "auth", "status", "--json"])).get("loggedIn")
        except (CommandError, json.JSONDecodeError, AttributeError):
            logged_in = False
        if not logged_in:
            return Step(title, False, "Claude Code is not logged in", log_in)
    detail = f"{label}, logged in"
    if cfg.provider == "vibe":
        if not (env.environ.get("MISTRAL_API_KEY") or env.vibe_login.exists()):
            detail = f"{label} (its sign-in, if kept in the system keyring, is not checked)"
        detail += "; it has no sandbox, so deep reviews need codex or claude"
    return Step(title, True, detail)


# 2. Configuration.

QUESTIONS = [
    ("name", "The reviewer's name, as it appears in reviews", "Reviewer"),
    ("organisation", "Who the reviewer works for (your organisation)", None),
    ("account", "The reviewer's own GitHub account (to create, if it does not exist yet)", None),
    ("persona", "The public repository for their persona, as owner/repo", None),
    ("provider", "Who runs review sessions: codex, claude or vibe", None),
]


def write_config(env: SetupEnv, you: str | None) -> Path:
    """Ask the questions, and write `rene.toml`."""
    answers = {}
    env.out("No configuration yet. A few questions (Enter keeps the suggestion in brackets):")
    for key, question, default in QUESTIONS:
        if key == "account" and answers.get("name"):
            default = f"{answers['name'].lower()}-bot"
        if key == "provider":
            default = next((name for name in PROVIDERS if env.which(name)), "codex")
        if key == "persona" and answers.get("organisation"):
            default = f"{answers['organisation'].lower().replace(' ', '-')}/{answers['name'].lower()}"
        while True:
            suggestion = f" [{default}]" if default else ""
            answer = env.ask(f"{question}{suggestion}: ").strip() or (default or "")
            if key == "provider" and answer not in PROVIDERS:
                continue
            if answer:
                answers[key] = answer
                break
    trusted = env.ask(f"Authors whose code deep reviews may run without asking [{you or ''}]: ").strip() or (you or "")
    authors = ", ".join(f'"{a.strip()}"' for a in trusted.split(",") if a.strip())
    text = (
        "[reviewer]\n"
        f'name = "{answers["name"]}"\n'
        f'organisation = "{answers["organisation"]}"\n'
        f'account = "{answers["account"]}"\n'
        f'persona = "{answers["persona"]}"\n'
        'persona_ref = "main"\n'
        f'persona_dir = "{answers["name"].lower()}"\n'
        'knowledge_dir = ""\n\n'
        "[provider]\n"
        f'name = "{answers["provider"]}"\n'
        'model = ""  # the provider\'s default\n\n'
        "[publication]\n"
        f'keychain_service = "rene.{answers["account"]}.github-token"\n\n'
        "[deep]\n"
        f"trusted_authors = [{authors}]\n\n"
        "[privacy]\n"
        "# Regular expressions that must never appear in a published review,\n"
        "# for example the names of your private repositories.\n"
        "forbidden = []\n"
    )
    configuration.parse(text)  # refuse to write what could not be read back
    env.config_path.parent.mkdir(parents=True, exist_ok=True)
    env.config_path.write_text(text)
    return env.config_path


def check_config(env: SetupEnv, you: str | None) -> tuple[Step, Config | None]:
    if not env.config_path.exists():
        if env.ask is None:
            return Step(
                "Configuration",
                False,
                f"no {env.config_path}",
                ["Run `rene setup` in a terminal to answer a few questions, or write it (see the README)."],
            ), None
        write_config(env, you)
    try:
        cfg = configuration.load(env.config_path)
    except ConfigError as error:
        return Step("Configuration", False, str(error), [f"Fix {env.config_path} (see the README)."]), None
    return Step("Configuration", True, f"{env.config_path}: {cfg.name}, of {cfg.organisation}"), cfg


# 3. The reviewer's account.


def check_account(env: SetupEnv, cfg: Config, you: str | None) -> Step:
    title = f"GitHub account {cfg.account}"
    if cfg.account == you:
        return Step(title, False, "this is your own account", [
            "The reviewer needs an account of their own: reviews are published under it, and its",
            "token must not be able to do what yours can. Choose another `account` in rene.toml.",
        ])
    try:
        user = json.loads(env.gh(["api", f"users/{cfg.account}"], None))
    except CommandError:
        return Step(title, False, "does not exist yet", [
            "Create it (sign out first, or use a private browser window): https://github.com/signup",
            f"  - Username: {cfg.account}",
            "  - Email: one only for the reviewer, that your team can read, for example a group",
            "    address forwarding to the maintainers. Each GitHub account needs its own email.",
            "  - Turn on two-factor authentication (Settings → Password and authentication).",
            f"  - Profile: name {cfg.name}, a bio saying it is an AI reviewer of {cfg.organisation}",
            "    and who maintains it, and an avatar that makes clear it is a bot.",
            "  - Give it no write access to any repository: it only posts reviews. If it joins",
            "    your organisation, the organisation's base permission should be read.",
        ])
    if user.get("type") != "User":
        return Step(title, False, f"is a {user.get('type', 'non-user').lower()}, not a user account",
                    ["The reviewer's account must be a user account. Choose another `account`."])
    return Step(title, True, f"exists ({user.get('name') or 'no profile name yet'})")


# 4. The persona.


def check_persona(env: SetupEnv, cfg: Config) -> Step:
    title = f"Persona {cfg.persona}"
    write = f"rene setup --write-persona DIR   # a starter persona, in DIR/{cfg.persona_dir}/"
    try:
        repo = json.loads(env.gh(["api", f"repos/{cfg.persona}"], None))
    except CommandError:
        return Step(title, False, "repository not found", [
            f"Create the public repository {cfg.persona}, then add the persona to it:",
            f"  {write}",
            "Adapt the files: they are who the reviewer is and how they review. For an example,",
            "see https://github.com/tadascience/team (René, tada.science's reviewer).",
        ])
    if repo.get("private") or repo.get("visibility", "public") != "public":
        return Step(title, False, "is not public", [
            "Make it public: every review links to it, so that readers can see who reviewed and how."
        ])
    missing = []
    for name in REQUIRED_PERSONA_FILES:
        path = f"{cfg.persona_dir}/{name}"
        try:
            env.gh(["api", f"repos/{cfg.persona}/contents/{path}?ref={cfg.persona_ref}", "--jq", ".path"], None)
        except CommandError:
            missing.append(path)
    if missing:
        return Step(title, False, f"missing on {cfg.persona_ref}: {', '.join(missing)}", [
            "Add them. For a starter persona to adapt:", f"  {write}",
        ])
    return Step(title, True, f"public, {cfg.persona_dir}/ complete on {cfg.persona_ref}")


def write_persona(directory: Path, cfg: Config) -> list[Path]:
    """Write the starter persona into `directory/<persona_dir>/`, without
    overwriting anything."""
    written = []
    for template in sorted(TEMPLATE.rglob("*.md")):
        target = directory / cfg.persona_dir / template.relative_to(TEMPLATE)
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        text = template.read_text().replace("{name}", cfg.name).replace("{organisation}", cfg.organisation)
        target.write_text(text)
        written.append(target)
    return written


# 5. The token.


def check_token(env: SetupEnv, cfg: Config) -> Step:
    title = "Reviewer's token"
    create = [
        f"Signed in as {cfg.account}, create a classic token with only the public_repo scope:",
        "  https://github.com/settings/tokens/new?scopes=public_repo&description=rene",
        "Then store it (the command asks for the token, so that it stays out of your shell history):",
        f"  security add-generic-password -a {cfg.account} -s {cfg.keychain_service} -w",
        "On other systems, set RENE_GH_TOKEN instead.",
    ]
    try:
        gh = env.reviewer_gh(cfg)
        who = publish.login(gh)
    except publish.Refused:
        return Step(title, False, "not stored yet", create)
    except CommandError as error:
        return Step(title, False, f"GitHub refused it: {error}", ["Create a new one:"] + create[1:])
    if who != cfg.account:
        return Step(title, False, f"belongs to {who}, not {cfg.account}", create)
    extra = [s for s in publish.scopes(gh) if s != "public_repo"]
    if extra:
        return Step(title, False, f"grants more than public_repo: {', '.join(extra)}",
                    ["Edit the token on GitHub and keep only public_repo, or create a new one:"] + create[1:])
    pushable = publish.pushable_repositories(gh)
    if pushable:
        return Step(title, False, f"{cfg.account} could push code to: {', '.join(pushable)}", [
            f"Remove {cfg.account}'s write access to these repositories: the reviewer only posts reviews.",
        ])
    return Step(title, True, f"{cfg.account}'s, public_repo only, no push access")


# All of it.


def run(env: SetupEnv) -> bool:
    """Check every step, show them, and say what to do next. True when ready."""
    steps: list[Step] = []
    tools, you = check_tools(env)
    steps.append(tools)
    cfg = None
    if tools.done:
        step, cfg = check_config(env, you)
        steps.append(step)
    if cfg:
        steps.append(check_provider(env, cfg))
        steps.append(check_account(env, cfg, you))
        steps.append(check_persona(env, cfg))
        steps.append(check_token(env, cfg) if steps[-2].done else Step("Reviewer's token", False, "after the account"))

    s = env.style
    for step in steps:
        mark = s("✓", "green") if step.done else s("✗", "red")
        env.out(f"{mark} {s(step.title, 'bold')}: {step.detail}")
    pending = next((step for step in steps if not step.done), None)
    if pending is None:
        env.out("")
        env.out(s(f"{cfg.name} is ready.", "bold", "green") + " Next: `rene queue` in a repository, then "
                "`rene review NUMBER --dry-run`.")
        env.out("Repositories can declare what is critical in .github/review.toml (see the README).")
        return True
    env.out("")
    env.out(s(f"Next: {pending.title}", "bold"))
    for line in pending.todo:
        env.out(f"  {line}")
    env.out(s("Then run `rene setup` again.", "dim"))
    return False
