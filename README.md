# rene

A command line for an independent AI reviewer of pull requests.

The reviewer is a persona: a name, a GitHub account, principles,
review methods and knowledge, kept in a public repository. `rene` runs
reviews with it. Each review is a fresh, isolated session that sees
public material only, and is published as a comment under the
reviewer's own GitHub account, which can post reviews and nothing else.

The first reviewer is René, tada.science's AI team member, whose
persona lives in [`tadascience/team`](https://github.com/tadascience/team).
The name and persona are tada.science's: another organisation runs its
own reviewer, with its own persona repository and account.

## Setup

```sh
git clone https://github.com/tadascience/rene && cd rene
ln -s "$PWD/bin/rene" ~/.local/bin/rene   # any directory on your PATH; needs pixi
rene setup
```

`rene setup` is a checklist. It checks each step and, for the first one
not done yet, says exactly what to do; run it again after each step:

1. **Tools**: `git`, and `gh` logged in as you.
2. **Configuration**: if there is none, a few questions (name,
   organisation, account, persona repository, provider, trusted authors)
   write `rene.toml`.
3. **The provider**: the CLI that runs review sessions, `codex`,
   `claude` or `vibe`, installed and logged in with your own
   subscription (see [Providers](#providers)).
4. **The reviewer's GitHub account**: their own user account, not
   yours, with its own email (for example a group address), two-factor
   authentication, a profile that says it is an AI reviewer and who
   maintains it, and no write access anywhere.
5. **The persona repository**: public, with the reviewer's files.
   `rene setup --write-persona DIR` writes a starter persona to adapt
   and push.
6. **The reviewer's token**: a classic token of the reviewer's account,
   with only the `public_repo` scope, stored in the Keychain; `rene
   setup` gives the link to create it and the command to store it.

Exit status 0 when ready, 7 when a step is not done.

## Configuration

`rene` reads `rene.toml` from `RENE_CONFIG`, or else
`~/.config/rene/rene.toml`. `rene setup` writes one; all settings:

```toml
[reviewer]
name = "René"                   # how the reviewer is named in reviews
organisation = "tada.science"   # who the reviewer works for
account = "rene-tada"           # the GitHub account that publishes reviews
persona = "tadascience/team"    # repository with the persona, methods and knowledge
persona_ref = "main"
persona_dir = "rene"            # the reviewer's directory in it
knowledge_dir = "knowledge"     # shared knowledge in it ("" for none)

[publication]
keychain_service = "tada.rene.github-token"
issue_comments = false                 # may a review comment on issues it read?
create_issues = false                  # may a review open issues?

[deep]
trusted_authors = ["romainfrancois"]   # whose code deep reviews run without asking

[privacy]
forbidden = ['acme/private-repo\b']    # never in a published review

[provider]
name = "codex"                         # codex, claude or vibe
model = ""                             # "" for the provider's default

[related]
# Repositories whose issues a review of another should see (titles only).
"jupyter-xeus/xeus-r" = ["tadascience/shi", "tadascience/hera"]

[paths]
workspace = "~/.local/share/rene"      # mirrors and runs
codex_home = "~/.config/rene/codex"
vibe_home = "~/.config/rene/vibe"
```

The persona directory holds `README.md`, `principles.md`,
`methods/casual.md`, `methods/deep.md`, `methods/ecosystem.md`,
`review-format.md` and, optionally, `stacks.md`.

## Use

### What to review

```sh
cd xeus-r && rene queue          # the repository of the current directory
rene queue tadascience/shi
```

`rene queue` lists the open pull requests in the order the reviewer
should review them, each with a suggested method and the command to run:

1. **To review**: CI passed (or there is none) and the reviewer has not
   published a review of the current head. Pull requests never reviewed
   come first, then those with new commits since the last review;
   within each, the smallest first (quick wins), then the longest
   waiting. A local dry run of the head is noted, since it is not
   published.
2. **Waiting**: CI running. **Blocked**: CI failing. **Up to date**:
   the reviewer reviewed the current head. **Draft**.

Each comes with the method that is likely, from what the repository
declares critical in `.github/review.toml` (see
[`critical-paths.md`](https://github.com/tadascience/team/blob/main/critical-paths.md))
on the base branch, or on the default branch when the base branch has
none, as for a step of a stack whose integration branch predates the
file, and from the size of the change (500 lines or more: at least
deep). The suggested command has no method: the reviewer chooses it
when reviewing.

### Review

```sh
rene review tadascience/shi#45 --dry-run
rene review https://github.com/tadascience/shi/pull/45 --deep --focus "R object lifetimes" --dry-run
cd shi && rene review --dry-run                # the pull request of the current branch
rene review tadascience/shi#45 --context-only   # prepare only, no model
```

`bin/rene` runs the tool in its pixi environment from any directory. To
type `rene` alone, link it from a directory on your `PATH`, for example
`ln -s "$PWD/bin/rene" ~/.local/bin/rene`.

| Option | Effect |
| --- | --- |
| `TARGET` | A pull request URL, number, or `owner/repo#number`. Default: the pull request of the current branch |
| `--casual`, `--deep`, `--ecosystem` | Review method. Default: the reviewer chooses, in a short read-only session, from the declared critical paths, the changed files and the knowledge. With `--context-only`, the likely method from `rene queue` is used |
| `--with TARGET` | A pull request of another repository to review jointly, as one change (URL or `owner/repo#number`; repeat for several). See Joint reviews |
| `--focus TEXT` | What the review should look at first |
| `--ignore-ci` | Review even if CI is failing or pending (recorded in the run) |
| `--persona-ref REF` | Branch of the persona repository to use, for trying a change to a method |
| `--allow-run COMMIT` | Let a deep review install, build and run the code of an author not in `trusted_authors`, at the commit assessed (see Deep reviews) |
| `--provider NAME` | Who runs the session: `codex`, `claude` or `vibe`. Default: `rene.toml`'s |
| `--model MODEL` | Model to use. Default: the provider's default |
| `--context-only` | Prepare the session's workspace, without starting it |
| `--dry-run` | Run the review and show it, without publishing it |

Without `--context-only` or `--dry-run`, `rene review` publishes the
review: running it is the approval to publish. An agent that runs
`rene` on someone's behalf should use `--dry-run`, show the review, and
ask before `rene publish`.

### Publish

```sh
rene publish <run>    # a run directory, or its name under the runs directory
rene publish <run> --contribute 1,3   # also post these suggested contributions to issues
rene auth             # check the reviewer's token: login, scopes, push access
```

Publication posts one review comment (`event=COMMENT`, never approve or
request changes) on the reviewed commit (`commit_id`). The reviewer
publishes on any public repository, unless the repository declines AI
reviews. Publication is refused, and the run kept for later, unless:

- the repository is public and not archived (checked before the
  session, too);
- the reviewer found no policy of the repository declining AI reviews:
  each review reports it, quoting the contribution guidelines or code of
  conduct, and "unsure" counts as declining;
- the review has no privacy problems;
- the pull request is open and still at the reviewed commit;
- the token belongs to the reviewer's account;
- the run was not published already.

Before each review, `rene` gathers the repository's contribution
policies (on the base branch), those of its owner's `.github`
repository, and the documents they link to, one level deep: GitHub
files and repositories through the API, other pages over HTTPS as text
(`src/rene/policies.py`). The reviewer reads them in
`context/policies/`.

When the reviewer is unsure about a repository's policy, the review is
not published. You may read the evidence the reviewer quotes and the
policies themselves, then confirm: `rene publish <run>
--policy-confirmed`. The confirmation is recorded in `run.json`.

The reviewer's token is a classic GitHub token of its account, with
only the `public_repo` scope. It lives in the macOS Keychain
(`RENE_GH_TOKEN` overrides it on other systems):

```sh
security add-generic-password -a ACCOUNT -s KEYCHAIN_SERVICE -w
```

It is read only at publication and never passed to a review session;
no provider's sandbox is given access to the Keychain. The tool uses it for nothing
but reading who the reviewer is and posting reviews: any other `gh`
call with it is refused. Give the reviewer's account no write access to
any repository, so that GitHub itself refuses a push; `rene auth`
fails if it could push anywhere.

Exit status: 0 done, 1 error, 2 usage, 3 CI failing or pending, 4 the
pull request's head moved while preparing, 5 a deep review would run
another author's code: the reviewer assessed it, and it needs
`--allow-run COMMIT`, 6 not published, 7 `rene setup`: a step
is not done yet.

### Deep reviews

A deep review builds the reviewed commit and runs its tests, in the
run's own worktree: it runs whatever the pull request's author wrote.
For an author not in `trusted_authors`, `rene review --deep` (or a
review for which the reviewer chooses deep) first runs a read-only
session in which the reviewer assesses what installing the environment,
building and testing would execute, where it is defined and whether
this pull request changes it, what reaches the network or outside the
worktree, and anything suspicious, with a recommendation (`run`, `run
with care`, `do not run`) and what it could not check. It prints the
assessment (`assessment.md` in the run), with the changed files that
installing, building or testing execute or read, listed from the diff
rather than by the model, and stops with exit status 5.

The assessment is advice, from reading code its author may have
written to mislead a reviewer: read those files too. To approve, run
again with `--allow-run COMMIT`, the commit assessed, which `rene`
prints. If the pull request has moved since, `rene` assesses the new
commit instead of running it.

The session has no network. Once running the code is allowed, if the
reviewed commit declares a pixi environment (`pixi.toml`, or
`pyproject.toml` with `[tool.pixi]`, and `pixi.lock`), `rene` installs
it first in the worktree with `pixi install --frozen` (output in
`environment.log`), and tells the session to use it with `pixi run
--frozen`. The installation runs outside any sandbox, with the network
and the user's home directory, since it downloads packages: it may run
code from the pull request (build backends of source packages). It gets
only the environment variables installing needs (`PATH`, `HOME`, locale,
proxies, pixi's cache), never tokens or keys.
`context/environment.md` says what was installed, or why not.

### Stacks

When a pull request is a step of a stack (it targets another pull
request's branch, down to an integration pull request into the default
branch), or integrates one, `rene` says so (`Stack:` in the output, a
`Stack` row in the published header, `step of` / `integrates` in
`rene queue`), and gives the reviewer `context/stack.md`: the pull
requests below, beside and into it, and the integration pull request's
description, which usually holds the plan. The instructions then
include the persona's `stacks.md`: how to review a step against the
plan, not for what later steps will do.

### Joint reviews

Some changes span repositories: a kernel adds a capability, and the
package that wraps its API adds the function that uses it. Reviewed one
at a time, each review sees only its own diff, and the contract between
them goes unchecked.

```sh
rene review jupyter-xeus/xeus-r#359 --with r-jupyter/hera#31 --dry-run
```

reviews them as one change. Each pull request named with `--with` must
pass the same checks as the reviewed one (CI, unless `--ignore-ci`; a
public repository, when publishing), is checked out at its head commit
in `joint/<owner>-<repo>-<number>/`, and has its description,
discussion, CI and diff in `context/joint/<owner>-<repo>-<number>/` and
its repository's policies in `context/policies/joint/`. Issues it
closes or refers to are read too. The reviewer looks first at the
contract between them, and locates a finding in a joint pull request as
`owner/repo#number:path:line`. The persona's `joint.md`, if any, says
how to review them.

The review is published on the reviewed pull request, with a `Jointly
with` row in its header. Each joint pull request then gets a short
review comment that links to it and says how many findings are about
it. If one has moved since the review, or cannot be posted, `rene
publish RUN` tries it again later, without posting the review twice.
The reviewer's policy check covers every repository: if any declines AI
reviews, nothing is posted.

A deep joint review runs the code of every pull request, so all their
authors must be trusted (`trusted_authors`): `--allow-run` approves
only the reviewed one.

When a pull request refers to an open pull request of another
repository, `rene review` suggests reviewing them jointly.

### Issues

A review is of a change in the context of its project, not only of its
diff. Before the session (which has no network), `rene` gathers into
`context/issues/`:

- the issues the pull request closes, and the issues and pull requests
  that its description, its discussion and the pull requests below it
  in a stack refer to (`#12`, `owner/repo#12` or a link), in any
  repository, open or closed, with their comments (at most 12);
- the reviewer's own earlier reviews of the pull request, whichever
  agent ran them, so that a follow-up says what changed since;
- the most recently updated issues of the repositories `[related]`
  relates to this one, titles only.

Only public repositories are read: a reference to a private one is
counted, never named. The output shows what was gathered (`Issues:`),
and the review gains a *Requirements* section: for each issue behind
the change, whether it is met, partly met, not met or unclear.

### Related repositories

An ecosystem review asks how a change affects the projects that use
what it touches. Before an ecosystem session, `rene` checks out, under
`related/<owner>-<repo>/`, the public repositories `[related]` relates
to the reviewed one, then those of the issues it read whose owner is
the reviewed repository's or a related one's (at most 6), at the head
of their default branch (only that commit), from mirrors in the
workspace. The
session reads them and cites their code with the commit; the output
shows them (`Related:`), and `run.json` records them
(`related_checkouts`).

### Contributions to issues

A review may find something that belongs elsewhere: an observation for
a design issue in another repository, or a problem that deserves its
own issue. With `issue_comments` or `create_issues` turned on, the
session may propose such contributions, and the persona's
`contributions.md`, if any, says how. Both are off by default.

`rene` keeps a contribution only if a comment targets an issue the
session read in full, a new issue goes to the reviewed repository, a
related one or the repository of an issue that was read, and the
target repository does not decline AI contributions (its policies are
gathered before the session, in `context/policies/other/`). A dry run
shows them and writes `contributions.md`: each as it would be posted,
or why it will not be.

They are suggestions: `rene publish` posts the review, then lists
them by number. In a terminal it shows each, as it would be posted, and
asks whether to post it (no by default); otherwise none is posted.
`--contribute 1,3` (or `all`) posts those, without asking, also for a
review published before. Each is checked again (public, not archived,
nothing private, not already posted), and the tool adds the reference
to the review, whether the finding is established or exploratory, and
the signature. The reviewer's token is allowed to comment on issues and
open them only when the configuration allows it, and never to edit,
close or label them. `run.json` lists every published contribution,
with its link (`published`).

### Log

```sh
rene log                       # what the reviewer did, oldest first
rene log --since 2026-12-01 --repository jupyter-xeus/xeus-r
rene log --json                # for other tools: a journal, a retrospective
```

GitHub shows what was published; the runs also record what it does
not: the agents and models that ran each review, the method and who
chose it, reviews never published (dry runs, refusals, and why), the
issues read, and the suggested contributions to issues, posted or not.
`rene log` lists them from the workspace, without the runs that only
prepared the context (`--all` includes them). The JSON format carries a
`version`: fields may be added, but a field's meaning changes only with
a new version.

### Output

In a terminal, `rene` uses colours and wraps text to its width (at
most 100 columns), and shows the review as text rather than Markdown.
While a session runs, the reviewer's narration is printed as it comes,
and a status line, updated in place, shows the elapsed time, the
number of commands and the current one; a summary follows when the
session ends. The session's full log stays in
`provider/<name>/events.jsonl`. `NO_COLOR=1` turns colours off,
`FORCE_COLOR=1` keeps them when the output is piped. The review
published on GitHub, and `review.md`, stay Markdown.

## Providers

A provider runs one review session. The reviewer, their persona and
their reviews are the same whichever runs it: the header of every review
names the provider and model that did, and the review is signed by the
reviewer, naming the agents that ran it, for example
"— René ⬢ Co-authored with Claude". The tool writes both from the run
itself, never the model; `run.json` keeps them as `contributors`. Each uses the subscription its
CLI is logged in with, and none of your own instructions, memories,
plugins or MCP servers. Sessions never see the reviewer's token, nor
`GH_TOKEN` or `GITHUB_TOKEN`. R started in a session reads neither
`~/.Renviron` nor `~/.Rprofile`, where R users keep API keys:
`R_ENVIRON_USER` and `R_PROFILE_USER` point to an empty file. A library
path set only in `~/.Renviron` is then not used; export `R_LIBS_USER`
instead.

| | Codex | Claude Code | Mistral Vibe |
| --- | --- | --- | --- |
| `--provider` | `codex` | `claude` | `vibe` |
| Login | `codex login` | `claude auth login` | `MISTRAL_API_KEY`, `~/.vibe/.env` or the keyring |
| Isolation | own Codex home (`codex_home`), `--ignore-user-config` | `--safe-mode`, `--restricted` | own Vibe home (`vibe_home`), no project instructions |
| Read-only reviews | read-only sandbox | Read, Grep and Glob, in the run directory | `read_file` and `grep`, in the run directory |
| Deep reviews | sandbox writable in the run directory, no network | sandboxed commands: writable in the run directory, no network, provider and credential directories, `~/.Renviron` and `~/.Rprofile` unreadable | not supported: Vibe has no sandbox |
| Answer | `--output-schema` | `--json-schema` | schema in the prompt; JSON read from the last message |

All three: the session is not saved, and has no web access.

- **Codex** (`providers/codex.py`): the reviewer's Codex home
  (`codex_home`, or `RENE_CODEX_HOME`) is created on first use with a
  link to your login. Its sandboxes, read-only or writable, still let the
  session read files elsewhere on the machine, `~/.Renviron` included: R
  does not load it, but a command could print it.
- **Claude Code** (`providers/claude.py`): `ANTHROPIC_API_KEY` is not
  passed on, so a review never switches to per-token billing unnoticed.
  Claude Code tells the model the email of the account it is logged in
  with: a review that contains it is not published.
- **Mistral Vibe** (`providers/vibe.py`): the reviewer's Vibe home
  (`vibe_home`, or `RENE_VIBE_HOME`) holds a configuration written by
  `rene`, and a link to `~/.vibe/.env` if you have one. The reviewed
  repository's own `.vibe/` is not loaded: its directory is not
  trusted.

Whatever the provider, the instructions forbid reading outside the run
directory, and the tool checks every review for private paths, tokens
and the configured `forbidden` patterns before it may be published.

## What a run contains

Runs live in the workspace (`workspace`, or `RENE_WORKSPACE`), in
`runs/<owner>-<repo>-<number>-<sha>-<time>/`:

- `worktree/`: the code at the reviewed commit, a detached worktree of a
  bare mirror in `mirrors/`. Never your own checkout.
- `context/`: the pull request, its discussion, diff and CI checks, the
  repository's policies, its critical paths, its stack, the issues
  behind it (`context/issues/`), and the
  reviewer's files from the persona repository at a recorded commit
  (`context/persona/`).
- `joint/`: for a joint review, the other pull requests' code at
  their head commits, one worktree each.
- `prompt.md`: the reviewer's instructions for the session.
- `run.json`: what was reviewed, with which method, and the revisions
  used.
- After a review: `review.json` (the session's output), `review.md` (the
  comment as it would be published), and `provider/` (the session's
  events and errors).

Only public material goes into a run.

## For coding agents

`skills/ask-rene/SKILL.md` teaches a coding agent (Claude Code, Codex
or any other reading skills) to ask the reviewer for a review of a pull
request it worked on, and to handle it: present it as written, publish
only what the person approves, check the findings before acting. Link
it into the agent's skill directory:

```sh
ln -s "$PWD/skills/ask-rene" ~/.claude/skills/ask-rene
ln -s "$PWD/skills/ask-rene" ~/.codex/skills/ask-rene
```

## Develop

```sh
pixi run test
```

The code is plain Python, standard library only. `src/rene/__init__.py`
lists the modules. Tests use local Git repositories in place of GitHub,
a fake `gh` (`tests/conftest.py`) and their own configuration.
