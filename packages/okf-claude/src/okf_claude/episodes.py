"""Episodes: one OKF concept per Claude Code session, under ``episodes/``.

An episode is written by the SessionEnd hook from a model-written summary of the
session transcript, and read back by the SessionStart hook so a new session
starts with recent history. Writes go through ``okf_backend.operations`` so they
reindex and log like any other producer write.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path

from okf_core import OKFDocument, Storage, WorkspaceRegistry, okf_home

from okf_backend import operations

from okf_claude import weeks

EPISODE_DIR = "episodes"
EPISODE_TYPE = "episode"
EPISODE_DIR_DESCRIPTION = (
    "Summaries of past Claude Code sessions, written automatically when a session ends."
)
# Set in the environment of the summarizer's own `claude -p` run so our hooks
# do nothing there (no recursive episodes).
CHILD_ENV = "OKF_CLAUDE_CHILD"


class SummaryError(RuntimeError):
    pass


@dataclass
class Summary:
    title: str
    description: str
    body: str
    tags: list[str] = field(default_factory=list)


def workspace_storage(workspace: str) -> Storage:
    return WorkspaceRegistry().get(workspace).storage


def legacy_episode_id(session_id: str, started: datetime | None) -> str:
    """The flat id episodes had before week folders: ``episodes/<date>-<short>``."""
    day = (started or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
    short = re.sub(r"[^A-Za-z0-9]", "", session_id)[:8] or "session"
    return f"{EPISODE_DIR}/{day.isoformat()}-{short}"


def episode_id(session_id: str, started: datetime | None) -> str:
    """``episodes/<monday>_<sunday>/<date>-<short>`` for the session's UTC start."""
    when = (started or datetime.now(timezone.utc)).astimezone(timezone.utc)
    flat = legacy_episode_id(session_id, when)
    return f"{EPISODE_DIR}/{weeks.week_folder(when)}/{flat.split('/', 1)[1]}"


def ensure_week_dir(storage: Storage, folder: str) -> None:
    """Give ``episodes/<folder>`` its week description unless it has one already."""
    bounds = weeks.parse_week_folder(folder)
    if bounds is None:
        return
    key = f"{EPISODE_DIR}/{folder}/_index.md"
    try:
        if storage.exists(key):
            fm = OKFDocument.parse(storage.read_text(key)).frontmatter or {}
            if str(fm.get("description") or "").strip():
                return  # authored already (synthesized captions are not stored)
        operations.describe_directory(storage, f"{EPISODE_DIR}/{folder}", weeks.week_description(bounds[0]))
    except Exception as exc:
        log(f"could not describe episodes/{folder}: {exc}")


def prompt_text(name: str) -> str:
    return files("okf_claude.prompts").joinpath(name).read_text(encoding="utf-8")


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_summary(text: str) -> Summary:
    """Parse the model's JSON answer (tolerating code fences and stray prose)."""
    cleaned = _FENCE_RE.sub("", text.strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise SummaryError(f"no JSON object in summary output: {text[:200]!r}")
    try:
        data = json.loads(cleaned[start : end + 1])
    except ValueError as exc:
        raise SummaryError(f"invalid JSON in summary output: {exc}") from exc
    title = str(data.get("title") or "").strip()
    body = str(data.get("body") or "").strip()
    if not title or not body:
        raise SummaryError("summary needs a non-empty 'title' and 'body'")
    tags = data.get("tags") or []
    if not isinstance(tags, list):
        tags = []
    return Summary(
        title=title[:200],
        description=str(data.get("description") or "").strip()[:500],
        body=body,
        tags=[str(t).strip() for t in tags if str(t).strip()][:8],
    )


def summarize_with_claude(
    transcript_text: str,
    *,
    model: str = "haiku",
    claude_bin: str = "claude",
    timeout: int = 300,
) -> Summary:
    """Ask a headless, tool-less ``claude -p`` run to summarize a transcript."""
    prompt = prompt_text("episode_summary.md").replace("{{transcript}}", transcript_text)
    return run_claude(prompt, model=model, claude_bin=claude_bin, timeout=timeout)


def run_claude(
    prompt: str, *, model: str = "haiku", claude_bin: str = "claude", timeout: int = 300
) -> Summary:
    """Run ``prompt`` through a headless, tool-less ``claude -p`` and parse its JSON."""
    workdir = okf_home()
    workdir.mkdir(parents=True, exist_ok=True)
    cmd = [
        claude_bin,
        "-p",
        "--model", model,
        "--tools", "",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--output-format", "text",
    ]
    try:
        proc = subprocess.run(
            cmd,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=workdir,
            env={**os.environ, CHILD_ENV: "1"},
        )
    except FileNotFoundError as exc:
        raise SummaryError(f"{claude_bin!r} not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise SummaryError(f"summarizer timed out after {timeout}s") from exc
    if proc.returncode != 0:
        raise SummaryError(f"summarizer exited {proc.returncode}: {proc.stderr.strip()[:500]}")
    return parse_summary(proc.stdout)


def write_episode(
    storage: Storage,
    summary: Summary,
    *,
    session_id: str,
    project: str | None,
    started: datetime | None,
    reason: str | None = None,
) -> dict:
    """Create the session's episode, or update it if the session was resumed."""
    concept_id = episode_id(session_id, started)
    frontmatter = {
        "type": EPISODE_TYPE,
        "title": summary.title,
        "description": summary.description or summary.title,
        "tags": summary.tags,
        "session_id": session_id,
    }
    if project:
        frontmatter["project"] = project
    if started:
        frontmatter["started"] = started.astimezone(timezone.utc).isoformat()
    if reason:
        frontmatter["end_reason"] = reason
    legacy_id = legacy_episode_id(session_id, started)
    for existing in (legacy_id, concept_id):
        if storage.exists(f"{existing}.md"):
            return operations.patch_concept(storage, existing, frontmatter, summary.body)
    first = not storage.is_dir(EPISODE_DIR)
    result = operations.add_concept(storage, concept_id, frontmatter, summary.body)
    if first:
        try:
            operations.describe_directory(storage, EPISODE_DIR, EPISODE_DIR_DESCRIPTION)
        except ValueError:
            pass  # cosmetic; the synthesized description is an acceptable fallback
    ensure_week_dir(storage, concept_id.split("/")[1])
    return result


def scan_dir(storage: Storage, directory: str, *, type_: str = EPISODE_TYPE) -> list[dict]:
    """Concepts of ``type_`` directly in ``directory``: ``[{id, title, ..., frontmatter}]``."""
    items: list[dict] = []
    for entry in storage.list_dir(directory):
        if entry.is_dir or not entry.name.endswith(".md") or entry.name.startswith("_"):
            continue
        key = f"{directory}/{entry.name}"
        try:
            doc = OKFDocument.parse(storage.read_text(key))
        except Exception:
            continue
        fm = doc.frontmatter or {}
        if fm.get("type") != type_:
            continue
        items.append(
            {
                "id": key.removesuffix(".md"),
                "title": str(fm.get("title") or entry.name),
                "description": str(fm.get("description") or ""),
                "timestamp": str(fm.get("timestamp") or ""),
                "project": fm.get("project"),
                "body": doc.body or "",
                "frontmatter": fm,
            }
        )
    return items


def week_dirs(storage: Storage) -> list[str]:
    """Valid week folder names under ``episodes/``, newest first."""
    if not storage.is_dir(EPISODE_DIR):
        return []
    names = [
        e.name
        for e in storage.list_dir(EPISODE_DIR)
        if e.is_dir and weeks.parse_week_folder(e.name) is not None
    ]
    return sorted(names, reverse=True)


def _legacy_episode_dirs(storage: Storage) -> list[str]:
    """``<d>/episodes`` for each visible top-level directory ``d``.

    Before bundles were removed, episodes lived inside a bundle; a migrated
    workspace still has them there. Only that one level is scanned.
    """
    dirs: list[str] = []
    for entry in storage.list_dir(""):
        if not entry.is_dir or entry.name.startswith((".", "_")) or entry.name == EPISODE_DIR:
            continue
        if storage.is_dir(f"{entry.name}/{EPISODE_DIR}"):
            dirs.append(f"{entry.name}/{EPISODE_DIR}")
    return dirs


def flat_episodes(storage: Storage) -> list[dict]:
    """Episodes outside week folders: root ``episodes/*.md`` and bundle-era ``<dir>/episodes/``."""
    items: list[dict] = []
    if storage.is_dir(EPISODE_DIR):
        items.extend(scan_dir(storage, EPISODE_DIR))
    try:
        for directory in _legacy_episode_dirs(storage):
            try:
                items.extend(scan_dir(storage, directory))
            except Exception as exc:
                log(f"skipping legacy episodes in {directory}: {exc}")
    except Exception as exc:
        log(f"legacy episode scan failed: {exc}")
    return items


def recent_episodes(
    storage: Storage, *, project: str | None = None, limit: int = 5
) -> list[dict]:
    """Newest episodes first: ``[{id, title, description, timestamp, body, ...}]``.

    Reads every week folder ``episodes/<monday>_<sunday>/``, the flat root
    ``episodes/`` and ``<dir>/episodes/`` of each top-level directory (episodes
    from before the migration to workspaces). When ``project`` is given,
    episodes from that project are returned; episodes from other projects are
    only used if the project has none.
    """
    if limit <= 0:
        return []
    items = flat_episodes(storage)
    for folder in week_dirs(storage):
        try:
            items.extend(scan_dir(storage, f"{EPISODE_DIR}/{folder}"))
        except Exception as exc:
            log(f"skipping episodes in {folder}: {exc}")
    if project:
        mine = [e for e in items if e["project"] == project]
        items = mine or items
    items.sort(key=lambda e: e["timestamp"], reverse=True)
    return items[:limit]


def log_path() -> Path:
    return okf_home() / "logs" / "okf-claude.log"


def log(message: str) -> None:
    """Append to the hook log; never raises (hooks must not break a session)."""
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {message}\n")
    except Exception:
        pass
