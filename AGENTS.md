# Agent instructions for rene

`rene` is a command line that runs an independent AI reviewer of pull
requests. Who the reviewer is comes from a persona repository named in
`rene.toml`; this repository holds only the tool.

## Build and test

```sh
pixi run test
```

Run with English messages (`LANGUAGE=en`). Tests must not use the
network, the user's `gh` login, or the user's configuration: they use
local Git repositories, a fake `gh` and the configuration in
`tests/conftest.py`.

## Conventions

- Plain Python, standard library only. Readable over clever: the code
  is meant to be read by people learning Python.
- One module, one job (`src/rene/__init__.py` lists them). Docstrings
  say why, not only what.
- Nothing specific to one organisation in the code: names, accounts,
  repositories and paths come from `rene.toml`.
- Everything here is public.

## Invariants

- A review session sees public material only, gathered before it
  starts. It gets no credentials: the reviewer's token is read only in
  `publish.py`, at publication, and passed to `gh` alone.
- The reviewer's token is used for nothing but reading who it is and
  posting a review comment. The reviewer never pushes code, approves or
  requests changes.
- A review is published only if it passes the privacy scan, the pull
  request has not moved since the review, and the repository is public
  and does not decline AI reviews.
- Runs never touch the user's own checkouts: code is reviewed in a
  detached worktree of a bare mirror in the workspace.

Changes to these invariants, and to `.github/review.toml`, need a
maintainer's review.
