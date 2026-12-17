import shutil
import subprocess

import pytest

from rene.providers import R_STARTUP_VARIABLES, hide_r_startup_files


def test_r_startup_files_point_to_an_empty_file(tmp_path):
    env = {"R_ENVIRON_USER": "/home/me/.Renviron", "R_LIBS_USER": "/home/me/R"}
    hide_r_startup_files(env, tmp_path)
    empty = tmp_path / "empty-r-startup"
    assert empty.read_text() == ""
    assert all(env[name] == str(empty) for name in R_STARTUP_VARIABLES)
    assert env["R_LIBS_USER"] == "/home/me/R"


@pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
def test_r_does_not_read_the_users_startup_files(tmp_path):
    """R started as a session would start it sees no key from ~/.Renviron,
    and runs nothing from ~/.Rprofile."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".Renviron").write_text("RENE_TEST_KEY=secret\n")
    (home / ".Rprofile").write_text('Sys.setenv(RENE_TEST_PROFILE = "ran")\n')
    work = tmp_path / "work"
    work.mkdir()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/local/bin:" + shutil.which("Rscript").rsplit("/", 1)[0]}

    def seen(env):
        out = subprocess.run(
            ["Rscript", "-e", 'cat(Sys.getenv(c("RENE_TEST_KEY", "RENE_TEST_PROFILE")), sep = "|")'],
            env=env,
            cwd=work,
            capture_output=True,
            text=True,
            check=True,
        )
        return out.stdout

    # Without the change, R reads both files.
    assert seen(dict(env)) == "secret|ran"
    hide_r_startup_files(env, work)
    assert seen(env) == "|"
