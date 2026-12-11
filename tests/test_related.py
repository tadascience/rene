import subprocess

from rene import related
from rene.runs import Layout


def source_repository(path, text):
    path.mkdir(parents=True)
    run = lambda *args: subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)  # noqa: E731
    run("init", "--quiet", "--initial-branch=trunk")
    (path / "README.md").write_text(text)
    run("add", ".")
    run("-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "--quiet", "-m", "first")
    return path


def test_candidates():
    issues_read = ["Acme/Hera#2", "acme/widget#1", "acme/x#3", "stranger/huge#1", "friend/y#4"]
    assert related.candidates("acme/widget", ("acme/shi", "acme/hera", "friend/z"), issues_read) == [
        "acme/shi",
        "acme/hera",
        "friend/z",
        "acme/x",
        "friend/y",
    ]


def test_checkout(tmp_path, monkeypatch):
    sources = tmp_path / "sources"
    source_repository(sources / "acme" / "shi", "shi")
    source_repository(sources / "acme" / "hera", "hera")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    monkeypatch.setattr(related, "MAX_CHECKOUTS", 2)
    done, skipped = related.checkout(
        run_dir,
        ["acme/secret", "acme/shi", "acme/gone", "acme/hera", "acme/more"],
        Layout(tmp_path / "workspace"),
        lambda owner, repo: str(sources / owner / repo),
        lambda slug: "trunk",
        lambda slug: {"acme/secret": False, "acme/gone": True}.get(slug, True),
    )
    assert [c.repository for c in done] == ["acme/shi", "acme/hera"]
    assert (run_dir / "related" / "acme-shi" / "README.md").read_text() == "shi"
    assert done[0].branch == "trunk" and len(done[0].sha) == 40
    # Private: silently left out. Missing: said why. Past the limit: said so.
    assert skipped[0].startswith("acme/gone: ") and skipped[1] == "acme/more: more than 2 repositories"
    text = related.markdown(done, skipped)
    assert "`related/acme-shi/`: acme/shi, `trunk` at" in text and "secret" not in text
