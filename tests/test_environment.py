import subprocess

from rene import environment


def project(tmp_path, *files):
    worktree = tmp_path / "worktree"
    worktree.mkdir(parents=True)
    for name, text in files:
        (worktree / name).write_text(text)
    return worktree


def test_declared(tmp_path):
    assert environment.declared(project(tmp_path / "a", ("pixi.toml", ""))) is None  # no lock
    assert environment.declared(project(tmp_path / "b", ("pixi.toml", ""), ("pixi.lock", ""))) == [
        "pixi", "install", "--frozen",
    ]  # fmt: skip
    assert environment.declared(project(tmp_path / "c", ("pyproject.toml", "[tool.pixi.workspace]"), ("pixi.lock", "")))
    assert environment.declared(project(tmp_path / "d", ("pyproject.toml", "[project]"), ("pixi.lock", ""))) is None


def test_install(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setenv("CONDA_PREFIX", "/somewhere")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    monkeypatch.setenv("LC_ALL", "C")
    worktree = project(tmp_path, ("pixi.toml", ""), ("pixi.lock", ""))
    seen = {}

    def runner(command, cwd, env, stdout, stderr, timeout):
        seen.update(command=command, cwd=cwd, env=env)
        stdout.write("installed\n")
        return subprocess.CompletedProcess(command, 0)

    found = environment.install(worktree, tmp_path, runner=runner, which=lambda _: "/bin/pixi")
    assert found.ok and seen["cwd"] == worktree
    passed = seen["env"]
    assert not {"GH_TOKEN", "CONDA_PREFIX", "ANTHROPIC_API_KEY"} & set(passed)
    assert passed["LANGUAGE"] == "en" and passed["LC_ALL"] == "C" and "PATH" in passed
    assert (tmp_path / environment.LOG).read_text() == "installed\n"
    assert "`pixi run --frozen <task>`" in environment.markdown(found)

    failing = environment.install(
        worktree, tmp_path, runner=lambda c, **_: subprocess.CompletedProcess(c, 1), which=lambda _: "/bin/pixi"
    )
    assert not failing.ok and "exit status 1" in failing.detail
    assert "did not succeed" in environment.markdown(failing)

    def slow(command, **_):
        raise subprocess.TimeoutExpired(command, 1)

    assert "stopped after" in environment.install(worktree, tmp_path, runner=slow, which=lambda _: "/bin/pixi").detail
    missing = environment.install(worktree, tmp_path, which=lambda _: None)
    assert not missing.ok and missing.detail == "pixi is not installed on this machine"
    assert environment.install(project(tmp_path / "none"), tmp_path) is None
    assert "declares no environment" in environment.markdown(None)
