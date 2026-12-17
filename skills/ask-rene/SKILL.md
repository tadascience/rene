---
name: ask-rene
description: Ask an independent AI reviewer, run with the `rene` command line, to review a pull request you worked on; present the review to the person you work for, publish only what they approve, and act on the findings. Use when they ask for René's review ("ask René", "get René to review this"), or when you finish work on a pull request and an independent review is due.
---

# Ask René for a review

`rene` runs an independent reviewer of pull requests: a separate
session, with the reviewer's own persona and methods (its persona
repository, named in `rene.toml`; René by default), that sees the
pushed commit and public context, never your reasoning. You run it and
handle the result for the person you work for. You never write, edit or
soften the reviewer's review.

`rene setup` says whether everything is in place. The repository's
README documents every option.

## 1. Before asking

- Commit and push the work, and open the pull request: the reviewer
  sees a pushed commit, never your working tree.
- Wait for CI. `rene` refuses a commit whose CI is failing or pending
  (exit status 3). `--ignore-ci` only if the person asks for it.
- Stacked pull requests need nothing special: `rene` finds the stack.
- A change across repositories (say a kernel and the package that wraps
  its API): review the pull requests jointly, with `--with
  owner/repo#number` for each other one. Each must pass CI. The review
  is published on the first, and the others get a link to it.

## 2. Run the review

From the project's checkout (`rene` resolves numbers there):

```sh
rene review NUMBER --dry-run
```

- **Method.** Let the reviewer choose, unless the person asked for one
  (`--casual`, `--deep`, `--ecosystem`). Use `--focus "..."` only for
  what the person asked to look at. The focus is printed in the
  published review: never put private context in it.
- **Provider.** `rene.toml` sets it. `--provider claude|codex|vibe`
  only if the person asks.
- **Time.** A review takes minutes. Run it in the background if you
  can, and do something else meanwhile.
- **Never on your own:**
  - `--allow-run COMMIT`. A deep review of code by an author not
    trusted in `rene.toml` first stops (exit status 5) after the
    reviewer's assessment of what installing, building and testing it
    would run. Give the person the assessment (`assessment.md` in the
    run) and the files it lists, and ask whether to run the code at
    that commit.
  - `--policy-confirmed`. The repository may decline AI reviews: show
    the person what `rene` printed, and ask.

Exit status: 0 done, 1 error, 2 usage, 3 CI failing or pending, 4 the
pull request moved while preparing (push finished? run again), 5 needs
`--allow-run COMMIT`, 6 not published, 7 setup incomplete (`rene
setup`).

## 3. Present the review

- Give the person the path of the run's `review.md`, and the review's
  summary and findings as the reviewer wrote them: quote, do not
  paraphrase them into your own judgement.
- If the review suggests contributions to issues (`Suggestion N:` in
  the output, `contributions.md` in the run), list each: its number,
  its target, and the reviewer's reason.
- Then say what you think of the findings, separately and marked as
  yours (step 5).

## 4. Publish only what the person approves

Publishing is speaking in public: ask first, naming the review and each
suggestion.

```sh
rene publish RUN                    # the review only
rene publish RUN --contribute 1,3   # and the suggestions they chose
```

When your shell is not a terminal, `rene publish` asks nothing: without
`--contribute`, it posts the review alone and lists the suggestions.
Pass `--contribute` only the numbers the person named, also later for a
review already published. Never `all` unless they say all.

If `rene publish` refuses (private content, the pull request moved, the
repository's policy), report why. Do not work around it.

## 5. Act on the findings

- Check each finding against the code before acting: the reviewer can
  be wrong. Say which you confirmed and which you think are mistaken,
  with your evidence.
- Fix confirmed defects in follow-up commits on the same pull request.
  Push, wait for CI, and ask for another review if the person wants:
  the reviewer sees its earlier reviews and says what changed.
- Take architectural questions and disagreements to the person. Do not
  argue with the reviewer on GitHub or reply to the review there unless
  they ask.

## Other commands

- `rene queue` (in a checkout): what is waiting for review, most urgent
  first.
- `rene log`: what the reviewer did, with links (`--json` for tools).
- `rene auth`: check the reviewer's token, if publishing fails on it.
