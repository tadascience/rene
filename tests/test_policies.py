import pytest

from conftest import FakeGh, pr_json
from rene import cli, policies
from test_cli import FakeProvider, environment, run_dirs

CONTRIBUTING = """# Contributing

xeus-r is subject to [Jupyter governance](https://github.com/jupyter/governance) and its
[Code of conduct](https://github.com/jupyter/governance/blob/master/conduct/code_of_conduct.md).
See the [contributor documentation](https://jupyter.readthedocs.io/en/latest/contributor/content-contributor.html#start).
![badge](https://img.shields.io/badge/x-y-green)
Also https://example.org/missing.
"""

PAGE = """<html><head><style>p {}</style><script>var x;</script></head>
<body><nav>Menu</nav><h1>Contributor guide</h1><p>Be   kind.</p><p>AI tools are welcome.</p></body></html>"""


def listing(*names, directory=""):
    return [{"type": "file", "name": n, "path": f"{directory}/{n}".lstrip("/")} for n in names]


CONTENTS = {
    "acme/widget:": listing("README.md", "CONTRIBUTING.md", "setup.py"),
    "acme/widget:CONTRIBUTING.md": CONTRIBUTING,
    "acme/.github:": listing("CODE_OF_CONDUCT.md", "README.md"),
    "acme/.github:CODE_OF_CONDUCT.md": "Be respectful.\n",
    "jupyter/governance:README.md": "# Governance\n",
    "jupyter/governance:": listing("governance.md", "README.md"),
    "jupyter/governance:conduct/code_of_conduct.md": "# Code of conduct\n",
    "jupyter/governance:conduct": listing("code_of_conduct.md", directory="conduct"),
}


def fake_http(pages):
    def get(url):
        if url not in pages:
            raise OSError("HTTP Error 404: Not Found")
        return pages[url]

    return get


def test_gather_follows_links_one_level():
    gh = FakeGh(pr_json("1" * 40), contents=CONTENTS)
    http = fake_http({"https://jupyter.readthedocs.io/en/latest/contributor/content-contributor.html": ("text/html", PAGE)})
    gathered = policies.gather("acme/widget", "main", gh, http)

    sources = [d.source for d in gathered.documents]
    assert sources == [
        "acme/widget:CONTRIBUTING.md",
        "acme/.github:CODE_OF_CONDUCT.md",
        "jupyter/governance:README.md",
        "jupyter/governance:conduct/code_of_conduct.md",
        "https://jupyter.readthedocs.io/en/latest/contributor/content-contributor.html",
    ]
    page = gathered.documents[-1].text
    assert "AI tools are welcome." in page and "Be kind." in page
    assert "Menu" not in page and "var x" not in page
    assert gathered.unread == [("https://example.org/missing", "HTTP Error 404: Not Found")]
    # The base branch is read, not the pull request's head.
    assert any("contents/CONTRIBUTING.md?ref=main" in args[1] for args, _ in gh.calls)


def test_links():
    text = "[a](https://a.org/x#y) <https://b.org> plain https://c.org/z. [a again](https://a.org/x)"
    assert policies.links(text) == ["https://a.org/x", "https://b.org", "https://c.org/z"]


def test_non_text_pages_are_not_read():
    with pytest.raises(LookupError, match="not text"):
        policies.read_link("https://example.org/a.pdf", FakeGh("{}"), fake_http({"https://example.org/a.pdf": ("application/pdf", "")}))


def test_write_lists_documents_and_unread_links(tmp_path):
    gathered = policies.Gathered(
        [policies.Document("acme/widget:CONTRIBUTING.md", "Hello")], [("https://x.org", "timed out")]
    )
    policies.write(tmp_path / "policies", gathered)
    index = (tmp_path / "policies" / "README.md").read_text()
    assert "`01-acme-widget-CONTRIBUTING.md.txt`: acme/widget:CONTRIBUTING.md" in index
    assert "- https://x.org: timed out" in index
    assert (tmp_path / "policies" / "01-acme-widget-CONTRIBUTING.md.txt").read_text().startswith("Source: acme/widget:")


def test_review_context_holds_the_policies(remotes, tmp_path):
    messages: list[str] = []
    gh = FakeGh(pr_json(remotes["head"]), contents=CONTENTS)
    env = environment(remotes, tmp_path, gh, messages)
    env.http = fake_http({})
    env.provider = FakeProvider()
    assert cli.main(["review", "7", "--casual", "--context-only"], env) == cli.OK
    [run] = run_dirs(tmp_path)
    index = (run / "context" / "policies" / "README.md").read_text()
    assert "jupyter/governance:README.md" in index
    assert "Linked, but not read" in index
    assert "context/policies/" in (run / "prompt.md").read_text()
    assert any(m.startswith("Policies: 4 documents, 2 linked not read") for m in messages)


def test_github_links_to_a_renamed_branch_fall_back_to_the_default():
    calls = []

    def gh(args, cwd=None):
        calls.append(args[1])
        if args[1] == "repos/jupyter/governance/contents/conduct/code_of_conduct.md":
            return "# Code of conduct\n"
        raise policies.CommandError("`gh api` failed: gh: Not Found (HTTP 404)")

    url = "https://github.com/jupyter/governance/blob/master/conduct/code_of_conduct.md"
    [document] = policies.read_link(url, gh, fake_http({}))
    assert document.text == "# Code of conduct\n"
    assert calls[0].endswith("?ref=master")

    with pytest.raises(LookupError, match="broken link"):
        policies.read_link("https://github.com/jupyter/governance/blob/master/gone.md", gh, fake_http({}))


def test_moved_pages_are_followed():
    files = {
        "conduct/code_of_conduct.md": "# Page moved\n\nNow at [the new page](../docs/conduct/code_of_conduct.md).\n",
        "docs/conduct/code_of_conduct.md": "# Code of conduct\n\nThe real text.\n",
    }

    def gh(args, cwd=None):
        path = args[1].split("/contents/")[1].split("?")[0]
        if path in files:
            return files[path]
        raise policies.CommandError("`gh api` failed: gh: Not Found (HTTP 404)")

    documents = policies.read_link("https://github.com/jupyter/governance/blob/main/conduct/code_of_conduct.md", gh, fake_http({}))
    assert [d.source for d in documents] == [
        "jupyter/governance:conduct/code_of_conduct.md",
        "jupyter/governance:docs/conduct/code_of_conduct.md",
    ]
    assert "The real text." in documents[1].text
