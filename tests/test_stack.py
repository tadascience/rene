import json

from conftest import FakeGh, pr_json
from rene import cli, github, queue, stack
from test_cli import FakeProvider, environment, run_dirs


def entry(number, head, base, state="OPEN", draft=False, owner="acme", body=""):
    return {
        "number": number,
        "title": f"PR {number}",
        "url": f"https://github.com/acme/widget/pull/{number}",
        "state": state,
        "isDraft": draft,
        "headRefName": head,
        "baseRefName": base,
        "headRepositoryOwner": {"login": owner},
        "body": body,
    }


PLAN = "Integration branch.\n\n## Steps\n\n1. Move the code.\n2. Drop the old package.\n"
# #7 (fixture: `feature` into `main`) is retargeted below as a step into dev/big.
STACK = [
    entry(5, "dev/big", "main", draft=True, body=PLAN),
    entry(7, "feature", "dev/big", owner="someone"),
    entry(6, "earlier", "dev/big", state="MERGED"),
    entry(8, "dev/big", "main", state="CLOSED"),  # an older, closed attempt with the same branch
]


def step_pr(head):
    return github.parse_pull_request(json.loads(pr_json(head, baseRefName="dev/big", isCrossRepository=True)))


def test_a_step_sees_its_integration_pull_request():
    gh = FakeGh(pr_json("1" * 40), pull_requests=STACK, repository={"default_branch": "main"})
    found = stack.find(step_pr("1" * 40), gh)
    assert [e.number for e in found.below] == [5]
    assert found.integration.number == 5
    assert [e.number for e in found.siblings] == [6]
    assert found.steps == []  # a fork's branch cannot be another pull request's base
    assert found.summary() == "step into #5 (integration into `main`)"

    text = stack.markdown(found, step_pr("1" * 40))
    assert "This pull request is a step" in text
    assert "#5 PR 5 (draft, `dev/big` into `main`)" in text
    assert "#6 PR 6 (merged, `earlier` into `dev/big`)" in text
    assert "2. Drop the old package." in text  # the plan
    assert "Reviewing within a stack" in text


def test_an_integration_pull_request_sees_its_steps():
    pr = github.parse_pull_request(json.loads(pr_json("1" * 40, number=5, headRefName="dev/big")))
    gh = FakeGh(pr_json("1" * 40), pull_requests=STACK, repository={"default_branch": "main"})
    found = stack.find(pr, gh)
    assert found.below == []
    assert [e.number for e in found.steps] == [7, 6]
    assert found.summary() == "integrates #7, #6"
    assert "integrates the pull requests into its branch `dev/big`" in stack.markdown(found, pr)


def test_not_a_stack():
    pr = github.parse_pull_request(json.loads(pr_json("1" * 40)))
    found = stack.find(pr, FakeGh(pr_json("1" * 40), repository={"default_branch": "main"}))
    assert not found and found.summary() == ""
    assert "not part of a stack" in stack.markdown(found, pr)


def test_review_states_the_stack(remotes, tmp_path):
    messages: list[str] = []
    view = pr_json(remotes["head"], baseRefName="dev/big", isCrossRepository=True)
    gh = FakeGh(view, pull_requests=STACK, repository={"default_branch": "main", "visibility": "public"})
    env = environment(remotes, tmp_path, gh, messages)
    env.provider = FakeProvider()
    assert cli.main(["review", "7", "--casual", "--dry-run"], env) == cli.OK, messages
    [run] = run_dirs(tmp_path)
    assert "2. Drop the old package." in (run / "context" / "stack.md").read_text()
    instructions = (run / "prompt.md").read_text()
    assert "context/stack.md" in instructions
    assert "<!-- tadascience/team: rene/stacks.md -->" in instructions
    assert "Do not report as missing" in instructions
    assert "| Stack | step into #5 (integration into `main`) |" in (run / "review.md").read_text()
    assert any(m.startswith("Stack: step into #5") for m in messages)


def raw(number, head, base, cross=False, draft=False):
    return {
        "number": number,
        "title": f"PR {number}",
        "headRefOid": str(number) * 40,
        "headRefName": head,
        "baseRefName": base,
        "isCrossRepository": cross,
        "isDraft": draft,
        "additions": 1,
        "deletions": 0,
    }


def test_queue_marks_steps_and_integration():
    items = queue.prioritize(
        [raw(316, "r-runtime/src-r", "dev/r-runtime", cross=True), raw(315, "dev/r-runtime", "main", draft=True)],
        lambda base: [],
        set(),
        "rene-tada",
    )
    text = queue.render("jupyter-xeus/xeus-r", items, local=True)
    assert "#316 PR 316 (@, 1 lines, step of #315)" in text
    assert "#315 PR 315 (draft; integrates #316)" in text


def test_methodology_only_for_stacks(remotes, tmp_path):
    env = environment(remotes, tmp_path, FakeGh(pr_json(remotes["head"]), repository={"default_branch": "main"}), [])
    env.provider = FakeProvider()
    assert cli.main(["review", "7", "--casual", "--context-only"], env) == cli.OK
    [run] = run_dirs(tmp_path)
    assert "rene/stacks.md" not in (run / "prompt.md").read_text()
