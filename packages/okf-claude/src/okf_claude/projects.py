"""The project an episode belongs to: the git repository root of a session's cwd.

A session can end in a subdirectory or a worktree of a repo; all of those map to
the main repo's root so one repo is one project. Outside a repo (or when git is
unavailable) the path itself is the project.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path


def _git(path: str, *args: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", path, *args], capture_output=True, text=True, timeout=5, check=False
        )
    except Exception:
        return None
    out = proc.stdout.strip()
    return out if proc.returncode == 0 and out else None


def project_root(path: str) -> str:
    """Main repo root for ``path``; ``path`` unchanged on any failure."""
    try:
        common = _git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if common and Path(common).name == ".git":
            return str(Path(common).parent.resolve())
        top = _git(path, "rev-parse", "--show-toplevel")
        if top:
            return str(Path(top).resolve())
    except Exception:
        pass
    return path


def project_slug(project: str) -> str:
    """``<basename>-<sha1[:6]>``, safe as an OKF path segment."""
    base = re.sub(r"[^A-Za-z0-9_.-]", "-", Path(project).name)
    base = re.sub(r"-{2,}", "-", base).strip("-.") or "project"
    return f"{base}-{hashlib.sha1(project.encode()).hexdigest()[:6]}"
