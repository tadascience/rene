from rene import git


def test_mirror_fetch_worktree_and_extract(remotes, tmp_path):
    mirror = git.ensure_mirror(tmp_path / "mirrors" / "widget.git")
    # Creating it again is harmless.
    assert git.ensure_mirror(mirror) == mirror

    url = str(remotes["root"] / "acme" / "widget")
    sha = git.fetch(mirror, url, "refs/pull/7/head", "refs/rene/pull/7")
    assert sha == remotes["head"]

    worktree = git.add_worktree(mirror, tmp_path / "run" / "worktree", sha)
    assert (worktree / "src" / "a.c").read_text() == "int a = 1;\n"
    assert git.head(worktree) == sha

    team_mirror = git.ensure_mirror(tmp_path / "mirrors" / "team.git")
    persona_sha = git.fetch(team_mirror, str(remotes["root"] / "tadascience" / "team"), "refs/heads/main", "refs/rene/team")
    dest = tmp_path / "team"
    git.extract(team_mirror, persona_sha, ["rene", "knowledge", ":(exclude)rene/avatar.*"], dest)
    assert (dest / "rene" / "methods" / "deep.md").exists()
    assert (dest / "knowledge" / "ecosystem.md").exists()
    assert not (dest / "rene" / "avatar.svg").exists()
    assert not (dest / "README.md").exists()
    assert not (dest / ".git").exists()


def test_head_outside_a_repository(tmp_path):
    assert git.head(tmp_path) is None
