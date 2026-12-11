"""Who the reviewer is, and where things are: `rene.toml`.

The tool runs one reviewer. Its identity, persona and rules are not in
the code: they come from a configuration file, found at `RENE_CONFIG`,
or else `~/.config/rene/rene.toml`.

    [reviewer]
    name = "René"                   # how the reviewer is named in reviews
    organisation = "tada.science"   # who the reviewer works for
    account = "rene-tada"           # the GitHub account that publishes reviews
    persona = "tadascience/team"    # repository with the persona, methods and knowledge
    persona_ref = "main"            # its branch
    persona_dir = "rene"            # the reviewer's directory in it
    knowledge_dir = "knowledge"     # shared knowledge in it ("" for none)

    [publication]
    keychain_service = "tada.rene.github-token"  # where the reviewer's token is kept
    issue_comments = false          # may a review comment on issues it read?
    create_issues = false           # may a review open issues?

    [deep]
    # Authors whose code deep reviews may build and run without asking.
    trusted_authors = ["romainfrancois"]

    [privacy]
    # Patterns (regular expressions) that must never appear in a published review.
    forbidden = ['acme/private-repo\\b']

    [provider]
    name = "codex"                      # who runs sessions: codex, claude or vibe
    model = ""                          # "" for the provider's default

    [related]
    # Repositories whose issues a review of another should see (titles only).
    "jupyter-xeus/xeus-r" = ["tadascience/tada.shi"]

    [paths]
    workspace = "~/.local/share/rene"   # mirrors and runs
    codex_home = "~/.config/rene/codex" # the reviewer's own Codex home
    vibe_home = "~/.config/rene/vibe"   # the reviewer's own Vibe home

The persona directory holds `README.md`, `principles.md`,
`methods/{casual,deep,ecosystem}.md`, `review-format.md` and, optionally,
`stacks.md`.
"""

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from rene.providers import NAMES as PROVIDERS

DEFAULT_PATH = Path.home() / ".config" / "rene" / "rene.toml"


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    name: str
    organisation: str
    account: str
    persona: str  # owner/repo
    persona_ref: str = "main"
    persona_dir: str = "rene"
    knowledge_dir: str = "knowledge"
    keychain_service: str = "rene.github-token"
    trusted_authors: frozenset[str] = frozenset()
    forbidden: tuple[str, ...] = ()
    workspace: Path = field(default_factory=lambda: Path.home() / ".local" / "share" / "rene")
    codex_home: Path = field(default_factory=lambda: Path.home() / ".config" / "rene" / "codex")
    vibe_home: Path = field(default_factory=lambda: Path.home() / ".config" / "rene" / "vibe")
    provider: str = "codex"
    model: str | None = None
    related: dict[str, tuple[str, ...]] = field(default_factory=dict)  # repository -> related repositories
    issue_comments: bool = False
    create_issues: bool = False

    @property
    def contributes(self) -> bool:
        """Whether reviews may contribute to issues."""
        return self.issue_comments or self.create_issues

    def related_to(self, repository: str) -> tuple[str, ...]:
        for key, value in self.related.items():
            if key.lower() == repository.lower():
                return value
        return ()

    def provider_home(self, provider: str) -> Path | None:
        """The reviewer's own configuration directory for a provider, if it has one."""
        return {"codex": self.codex_home, "vibe": self.vibe_home}.get(provider)

    @property
    def persona_owner(self) -> str:
        return self.persona.split("/")[0]

    @property
    def persona_repo(self) -> str:
        return self.persona.split("/")[1]

    def persona_paths(self) -> list[str]:
        """What a review reads from the persona repository (git pathspecs)."""
        paths = [self.persona_dir]
        if self.knowledge_dir:
            paths.append(self.knowledge_dir)
        return paths + [f":(exclude){self.persona_dir}/avatar.*"]

    def persona_url(self, sha: str, path: str = "") -> str:
        url = f"https://github.com/{self.persona}/tree/{sha}"
        return f"{url}/{path}" if path else url


def _path(value: str) -> Path:
    return Path(os.path.expanduser(value))


def parse(text: str) -> Config:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"rene.toml is not valid TOML: {error}") from error
    reviewer = data.get("reviewer", {})
    missing = [key for key in ("name", "organisation", "account", "persona") if not reviewer.get(key)]
    if missing:
        raise ConfigError(f"rene.toml: [reviewer] needs {', '.join(missing)}")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", reviewer["persona"]):
        raise ConfigError("rene.toml: [reviewer] persona must be owner/repo")
    forbidden = tuple(data.get("privacy", {}).get("forbidden", []))
    for pattern in forbidden:
        try:
            re.compile(pattern)
        except re.error as error:
            raise ConfigError(f"rene.toml: [privacy] forbidden: {pattern!r}: {error}") from error
    provider = data.get("provider", {})
    if provider.get("name", "codex") not in PROVIDERS:
        raise ConfigError(f"rene.toml: [provider] name must be one of {', '.join(PROVIDERS)}")
    related = data.get("related", {})
    for key, value in related.items():
        slugs = [key] + (value if isinstance(value, list) else [None])
        if not all(isinstance(s, str) and re.fullmatch(r"[\w.-]+/[\w.-]+", s) for s in slugs):
            raise ConfigError(f"rene.toml: [related] {key!r} must be a list of owner/repo")
    publication = data.get("publication", {})
    for key in ("issue_comments", "create_issues"):
        if not isinstance(publication.get(key, False), bool):
            raise ConfigError(f"rene.toml: [publication] {key} must be true or false")
    paths = data.get("paths", {})
    defaults = Config("", "", "", "a/b")
    return Config(
        name=reviewer["name"],
        organisation=reviewer["organisation"],
        account=reviewer["account"],
        persona=reviewer["persona"],
        persona_ref=reviewer.get("persona_ref", defaults.persona_ref),
        persona_dir=reviewer.get("persona_dir", defaults.persona_dir),
        knowledge_dir=reviewer.get("knowledge_dir", defaults.knowledge_dir),
        keychain_service=data.get("publication", {}).get("keychain_service", defaults.keychain_service),
        trusted_authors=frozenset(data.get("deep", {}).get("trusted_authors", [])),
        forbidden=forbidden,
        workspace=_path(paths["workspace"]) if "workspace" in paths else defaults.workspace,
        codex_home=_path(paths["codex_home"]) if "codex_home" in paths else defaults.codex_home,
        vibe_home=_path(paths["vibe_home"]) if "vibe_home" in paths else defaults.vibe_home,
        provider=provider.get("name", "codex"),
        model=provider.get("model") or None,
        related={key: tuple(value) for key, value in related.items()},
        issue_comments=publication.get("issue_comments", False),
        create_issues=publication.get("create_issues", False),
    )


def default_path() -> Path:
    """Where the configuration is: `RENE_CONFIG`, or `~/.config/rene/rene.toml`."""
    return Path(os.environ.get("RENE_CONFIG") or DEFAULT_PATH)


def load(path: Path | None = None) -> Config:
    path = path or default_path()
    if not path.exists():
        raise ConfigError(f"No configuration at {path}. Run `rene setup`, or point RENE_CONFIG to one.")
    return parse(path.read_text())
