import json

from rene import github, issues
from rene.issues import Ref
from rene.shell import CommandError


def test_references():
    text = (
        "Fixes #12 and acme/other#3, see https://github.com/acme/third/issues/7 "
        "and https://github.com/acme/widget/pull/9.\n"
        "Not these: `#99`, colour #fff, x#5, &#38;\n"
        "```\n#100\n```\n"
        "Again #12."
    )
    assert issues.references(text, "acme", "widget") == [
        Ref("acme", "widget", 12),
        Ref("acme", "other", 3),
        Ref("acme", "third", 7),
        Ref("acme", "widget", 9),
    ]


def pull_request(**changes):
    data = dict(
        owner="acme", repo="widget", number=9, url="https://github.com/acme/widget/pull/9", title="t",
        body="Part of #12. Also acme/secret#1 and acme/gone#2.", author="ada", state="OPEN", is_draft=False,
        head_sha="c" * 40, head_ref="h", base_ref="dev", is_cross_repository=False,
        comments=[{"body": "Relates to acme/other#3"}],
        reviews=[
            {"author": {"login": "rene-tada"}, "commit": {"oid": "b" * 40}, "submittedAt": "2026-12-10", "body": "## Review by René\n\nOld findings."},
            {"author": {"login": "someone"}, "body": "Looks fine, #9"},
        ],
    )  # fmt: skip
    data.update(changes)
    return github.PullRequest(**data)


CLOSING = [{"number": 11, "repository": {"name": "widget", "owner": {"login": "acme"}}}]


def test_collect_orders_by_relevance_and_skips_itself():
    found = issues.collect(pull_request(), CLOSING, [(8, "Integration for #10 and #12")])
    assert list(found) == [
        Ref("acme", "widget", 11),
        Ref("acme", "widget", 12),
        Ref("acme", "secret", 1),
        Ref("acme", "gone", 2),
        Ref("acme", "widget", 10),
        Ref("acme", "other", 3),
    ]
    assert found[Ref("acme", "widget", 12)] == ["referred to by the description", "referred to by #8, below in the stack"]


class FakeGitHub:
    def __init__(self):
        self.calls = []
        self.repositories = {"acme/widget": False, "acme/other": False, "acme/shi": False, "acme/secret": True}

    def __call__(self, args, cwd=None):
        self.calls.append(args)
        path = args[1]
        parts = path.split("?")[0].split("/")
        slug = f"{parts[1]}/{parts[2]}"
        if slug not in self.repositories:
            raise CommandError("Not Found")
        if len(parts) == 3:
            private = self.repositories[slug]
            return json.dumps({"private": private, "visibility": "private" if private else "public"})
        if slug == "acme/secret":
            raise AssertionError("a private repository was read")
        if parts[3] == "issues" and len(parts) == 4:
            return json.dumps([
                {"number": 5, "title": "Design | API", "state": "open", "html_url": "u5", "labels": [{"name": "design"}]},
                {"number": 6, "title": "A PR", "state": "open", "pull_request": {}},
            ])  # fmt: skip
        number = int(parts[4])
        if len(parts) == 6:
            return json.dumps([[{"user": {"login": "bob"}, "created_at": "d", "body": f"comment on {number}"}]])
        merged = {"pull_request": {"merged_at": "x"}} if number == 3 else {}
        return json.dumps({
            "title": f"Issue {number}", "state": "closed" if number == 11 else "open",
            "state_reason": "completed" if number == 11 else None, "html_url": f"https://github.com/{slug}/issues/{number}",
            "user": {"login": "ada"}, "body": f"Body of {number}", "labels": [{"name": "bug"}], **merged,
        })  # fmt: skip


def test_gather_reads_public_issues_only():
    gh = FakeGitHub()
    gathered, files = issues.gather(pull_request(), CLOSING, [], ("acme/shi", "acme/secret"), "rene-tada", gh)
    assert [str(i.ref) for i in gathered.issues] == ["acme/widget#11", "acme/widget#12", "acme/other#3"]
    assert gathered.private == 1 and gathered.missing == ["acme/gone#2"]
    assert gathered.related == {"acme/shi": 1}
    # Visibility is asked once per repository.
    assert sum(1 for c in gh.calls if c == ["api", "repos/acme/widget"]) == 1

    eleven = files["acme-widget-11.md"]
    assert "State: closed (completed)" in eleven and "closed by this pull request" in eleven
    assert "Body of 11" in eleven and "comment on 11" in eleven and "Labels: bug" in eleven
    assert "State: merged" in files["acme-other-3.md"] and "Pull request" in files["acme-other-3.md"]

    readme = files["README.md"]
    assert "acme-widget-11.md" in readme and "1 reference(s) to private repositories" in readme
    assert "secret" not in "".join(files.values())

    assert "Design \\| API" in files["related.md"] and "A PR" not in files["related.md"]
    assert "Old findings." in files["previous-reviews.md"] and "commit bbbbbbb" in files["previous-reviews.md"]
    assert gathered.summary() == (
        "3 read (1 closed by it), 1 private not read, 1 not found, related: acme/shi, 1 earlier review(s) of yours"
    )


def test_gather_caps_what_it_reads(monkeypatch):
    monkeypatch.setattr(issues, "MAX_ISSUES", 1)
    gathered, files = issues.gather(pull_request(), CLOSING, [], (), "nobody", FakeGitHub())
    assert len(gathered.issues) == 1 and gathered.beyond == 2
    assert "previous-reviews.md" not in files and "related.md" not in files


def test_nothing_referred_to():
    gathered, files = issues.gather(pull_request(body="", comments=[], reviews=[]), [], [], (), "x", FakeGitHub())
    assert gathered.summary() == "0 read" and "None was referred to." in files["README.md"]
