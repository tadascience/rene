import json

from conftest import TEST_CONFIG
from rene import cli, config, setup
from rene.shell import CommandError

NOT_FOUND = CommandError("`gh api` failed: gh: Not Found (HTTP 404)")
PERSONA_FILES = {f"rene/{name}" for name in setup.REQUIRED_PERSONA_FILES}


class World:
    """GitHub as setup sees it, and what is installed."""

    def __init__(self, you="romainfrancois", accounts=None, persona=None, files=PERSONA_FILES):
        self.you = you
        self.accounts = {"rene-tada": "User"} if accounts is None else accounts
        self.persona = {"private": False, "visibility": "public"} if persona is None else persona
        self.files = files

    def gh(self, args, cwd=None):
        path = args[1]
        if path == "user":
            if self.you is None:
                raise CommandError("`gh api user` failed: not logged in")
            return json.dumps({"login": self.you})
        if path.startswith("users/"):
            kind = self.accounts.get(path.split("/")[1])
            if kind is None:
                raise NOT_FOUND
            return json.dumps({"type": kind, "name": "René"})
        if path == "repos/tadascience/team":
            return json.dumps(self.persona)
        if path.startswith("repos/") and "/contents/" not in path:
            raise NOT_FOUND
        if "/contents/" in path:
            if path.split("/contents/")[1].split("?")[0] in self.files:
                return "ok"
            raise NOT_FOUND
        raise AssertionError(args)


class Token:
    def __init__(self, login="rene-tada", scopes="public_repo", push=()):
        self.login, self.scopes, self.push = login, scopes, push

    def __call__(self, args, cwd=None):
        if args == ["api", "user"]:
            return json.dumps({"login": self.login})
        if args == ["api", "--include", "user"]:
            return f"HTTP/2.0 200 OK\nX-Oauth-Scopes: {self.scopes}\n\n{{}}"
        if any(a.startswith("user/repos") for a in args):
            return json.dumps([[{"full_name": r, "permissions": {"push": True}} for r in self.push]])
        raise AssertionError(args)


def environment(tmp_path, world, token=None, installed=("git", "gh", "codex"), logged_in=True, config_text=TEST_CONFIG):
    path = tmp_path / "conf" / "rene.toml"
    if config_text is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(config_text)
    login = tmp_path / "auth.json"
    if logged_in:
        login.write_text("{}")

    def reviewer_gh(cfg):
        if token is None:
            raise setup.publish.Refused("not in the Keychain")
        return token

    out: list[str] = []
    env = setup.SetupEnv(
        gh=world.gh,
        which=lambda tool: f"/bin/{tool}" if tool in installed else None,
        config_path=path,
        codex_login=login,
        reviewer_gh=reviewer_gh,
        out=out.append,
    )
    return env, out


def text(out):
    return "\n".join(out)


def test_ready(tmp_path):
    env, out = environment(tmp_path, World(), Token())
    assert setup.run(env)
    assert "René is ready." in text(out)
    assert text(out).count("✓") == 6


def test_missing_tools_come_first(tmp_path):
    env, out = environment(tmp_path, World(), installed=("git", "codex"))
    assert not setup.run(env)
    assert "✗ Tools: missing: gh" in out
    assert "https://cli.github.com" in text(out)


def test_codex_login(tmp_path):
    env, out = environment(tmp_path, World(), Token(), logged_in=False)
    assert not setup.run(env)
    assert "Next: Provider codex" in text(out) and "codex login" in text(out)


def with_provider(name):
    return TEST_CONFIG + f'\n[provider]\nname = "{name}"\n'


def test_claude_provider(tmp_path):
    claude_config = with_provider("claude")
    env, out = environment(tmp_path, World(), Token(), installed=("git", "gh"), config_text=claude_config)
    assert not setup.run(env)
    assert "✗ Provider claude: Claude Code is not installed" in out

    env, out = environment(tmp_path, World(), Token(), installed=("git", "gh", "claude"), config_text=claude_config)
    env.run = lambda args: '{"loggedIn": false}'
    assert not setup.run(env)
    assert "claude auth login" in text(out)

    env, out = environment(tmp_path, World(), Token(), installed=("git", "gh", "claude"), config_text=claude_config)
    env.run = lambda args: '{"loggedIn": true}'
    assert setup.run(env)
    assert "✓ Provider claude: Claude Code, logged in" in out


def test_vibe_provider_warns_about_deep_reviews(tmp_path):
    env, out = environment(
        tmp_path, World(), Token(), installed=("git", "gh", "vibe"), config_text=with_provider("vibe")
    )
    env.environ = {"MISTRAL_API_KEY": "x"}
    assert setup.run(env)
    assert "deep reviews need codex or claude" in text(out)


def test_account_to_create(tmp_path):
    env, out = environment(tmp_path, World(accounts={}))
    assert not setup.run(env)
    assert "✗ GitHub account rene-tada: does not exist yet" in out
    assert "https://github.com/signup" in text(out)
    assert "✗ Reviewer's token: after the account" in out


def test_your_own_account_is_refused(tmp_path):
    env, out = environment(tmp_path, World(you="rene-tada"), Token())
    assert not setup.run(env)
    assert "this is your own account" in text(out)


def test_persona_missing_files(tmp_path):
    env, out = environment(tmp_path, World(files={"rene/README.md"}), Token())
    assert not setup.run(env)
    assert "rene/principles.md" in text(out) and "--write-persona" in text(out)


def test_private_persona(tmp_path):
    env, out = environment(tmp_path, World(persona={"private": True, "visibility": "private"}), Token())
    assert not setup.run(env)
    assert "is not public" in text(out)


def test_token_steps(tmp_path):
    env, out = environment(tmp_path, World(), None)
    assert not setup.run(env)
    assert "tokens/new?scopes=public_repo" in text(out)
    assert "security add-generic-password -a rene-tada -s rene.github-token -w" in text(out)

    for token, message in [
        (Token(login="romainfrancois"), "belongs to romainfrancois"),
        (Token(scopes="public_repo, workflow"), "grants more than public_repo: workflow"),
        (Token(push=["acme/widget"]), "could push code to: acme/widget"),
    ]:
        env, out = environment(tmp_path, World(), token)
        assert not setup.run(env)
        assert message in text(out)


def test_questions_write_the_configuration(tmp_path):
    answers = iter(["Ada", "Acme Labs", "", "", "gemini", "claude", "romainfrancois, ada-lovelace"])
    env, out = environment(tmp_path, World(accounts={}), config_text=None)
    env.ask = lambda question: next(answers)
    setup.run(env)
    cfg = config.load(env.config_path)
    assert (cfg.name, cfg.organisation, cfg.account, cfg.persona) == ("Ada", "Acme Labs", "ada-bot", "acme-labs/ada")
    assert cfg.persona_dir == "ada" and cfg.trusted_authors == {"romainfrancois", "ada-lovelace"}
    assert cfg.provider == "claude" and cfg.model is None
    assert "✗ GitHub account ada-bot: does not exist yet" in out


def test_without_a_terminal_nothing_is_asked(tmp_path):
    env, out = environment(tmp_path, World(), config_text=None)
    assert not setup.run(env)
    assert "Run `rene setup` in a terminal" in text(out)
    assert not env.config_path.exists()


def test_write_persona(tmp_path):
    cfg = config.parse(TEST_CONFIG)
    written = setup.write_persona(tmp_path / "team", cfg)
    names = {p.relative_to(tmp_path / "team").as_posix() for p in written}
    assert PERSONA_FILES <= names and "rene/stacks.md" in names
    readme = (tmp_path / "team" / "rene" / "README.md").read_text()
    assert readme.startswith("# René\n") and "AI software reviewer of tada.science" in readme
    assert "{name}" not in readme
    # Nothing is overwritten.
    (tmp_path / "team" / "rene" / "README.md").write_text("mine")
    assert setup.write_persona(tmp_path / "team", cfg) == []
    assert (tmp_path / "team" / "rene" / "README.md").read_text() == "mine"


def test_cli_setup_works_without_configuration(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RENE_CONFIG", str(tmp_path / "none.toml"))
    args = cli.parser().parse_args(["setup", "--write-persona", str(tmp_path / "p")])
    assert cli.run_setup(args) == cli.USAGE
    assert "Run `rene setup`" in capsys.readouterr().out
