import re
import shutil
import subprocess

import pytest

from okf_claude import projects

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@needs_git
def test_project_root_subdir_and_worktree(tmp_path):
    repo = (tmp_path / "repo").resolve()
    repo.mkdir()
    _git("init", "-q", cwd=repo)
    _git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "i", cwd=repo)
    (repo / "sub" / "deep").mkdir(parents=True)
    _git("worktree", "add", "-q", ".claude/worktrees/x", cwd=repo)
    assert projects.project_root(str(repo / "sub" / "deep")) == str(repo)
    assert projects.project_root(str(repo / ".claude" / "worktrees" / "x")) == str(repo)
    assert projects.project_root(str(repo)) == str(repo)


def test_project_root_falls_back(tmp_path):
    missing = str(tmp_path / "missing")
    assert projects.project_root(missing) == missing
    plain = tmp_path / "plain"
    plain.mkdir()
    assert projects.project_root(str(plain)) == str(plain)


def test_project_slug():
    assert re.fullmatch(r"okf-sdk-[0-9a-f]{6}", projects.project_slug("/Users/x/Programming/okf sdk!"))
    assert projects.project_slug("/a/app") != projects.project_slug("/b/app")
    assert re.fullmatch(r"project-[0-9a-f]{6}", projects.project_slug("/"))
