"""An independent AI reviewer of pull requests.

The command line interface lives in `rene.cli`. Each module does one
thing:

- `rene.log`: `rene log`, what the reviewer did, from the runs.
- `rene.setup`: `rene setup`, the checklist to set up a reviewer.
- `rene.config`: who the reviewer is, from `rene.toml`.
- `rene.github`: read pull requests through the GitHub CLI (`gh`).
- `rene.ci`: summarise the CI checks of a commit.
- `rene.git`: mirror repositories and create worktrees.
- `rene.runs`: where runs, mirrors and worktrees live on disk.
- `rene.context`: write what a review session gets to read.
- `rene.joint`: review pull requests of several repositories as one change.
- `rene.prompt`: compose the reviewer's instructions from its persona repository.
"""
