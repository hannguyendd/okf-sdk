"""Weekly summaries: one concept per project per finished week of episodes.

A summary lives beside the episodes it covers, at
``episodes/<monday>_<sunday>/summary-<slug>`` (type ``episode-week``), and is
matched to its project by the ``project`` frontmatter. It is rewritten when its
week changes after it was written (stale). Summaries are written lazily by the
SessionEnd job (at most ``MAX_SUMMARIES_PER_RUN`` per run) and by
``okf-claude summarize-weeks``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime, timezone

from okf_core import Storage

from okf_backend import operations

from okf_claude import episodes, projects, weeks
from okf_claude.episodes import EPISODE_DIR, Summary, log

WEEK_TYPE = "episode-week"
MAX_SUMMARIES_PER_RUN = 2


def _today() -> date:
    return datetime.now(timezone.utc).date()


def summary_id(folder: str, project: str) -> str:
    return f"{EPISODE_DIR}/{folder}/summary-{projects.project_slug(project)}"


def _week_items(storage: Storage, folder: str, type_: str) -> list[dict]:
    return episodes.scan_dir(storage, f"{EPISODE_DIR}/{folder}", type_=type_)


def week_summary(storage: Storage, folder: str, project: str) -> dict | None:
    for item in _week_items(storage, folder, WEEK_TYPE):
        if item["project"] == project:
            return item
    return None


def _project_episodes(storage: Storage, folder: str, project: str) -> list[dict]:
    eps = [e for e in _week_items(storage, folder, episodes.EPISODE_TYPE) if e["project"] == project]
    eps.sort(key=lambda e: (e["timestamp"], e["id"]))
    return eps


def is_stale(summary: dict | None, eps: list[dict]) -> bool:
    if summary is None:
        return True
    fm = summary["frontmatter"]
    covered = fm.get("episodes") or []
    if sorted(map(str, covered)) != sorted(e["id"] for e in eps):
        return True
    source = str(fm.get("source_timestamp") or "")
    return any(e["timestamp"] > source for e in eps)


def _candidates(storage: Storage, project: str, today: date, force: bool) -> list[tuple[str, list[dict]]]:
    """Finished weeks with episodes of ``project`` needing a summary, oldest first."""
    if not project:
        return []
    out: list[tuple[str, list[dict]]] = []
    for folder in reversed(episodes.week_dirs(storage)):
        start, _ = weeks.parse_week_folder(folder)
        if not weeks.is_finished(start, today):
            continue
        eps = _project_episodes(storage, folder, project)
        if eps and (force or is_stale(week_summary(storage, folder, project), eps)):
            out.append((folder, eps))
    return out


def due_weeks(storage: Storage, project: str, *, today: date | None = None) -> list[str]:
    return [f for f, _ in _candidates(storage, project, today or _today(), force=False)]


def render_week(eps: list[dict]) -> str:
    """The summarizer's input: the week's episodes, oldest first."""
    parts = []
    for e in eps:
        when = (e["frontmatter"].get("started") or e["timestamp"] or "")[:10]
        lines = [f"### {e['title']}", f"Date: {when}"]
        if e["description"]:
            lines.append(e["description"])
        lines += ["", e["body"].strip()]
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def write_week_summary(
    storage: Storage, folder: str, project: str, eps: list[dict], summary: Summary
) -> dict:
    start, end = weeks.parse_week_folder(folder)
    frontmatter = {
        "type": WEEK_TYPE,
        "title": summary.title,
        "description": summary.description or summary.title,
        "tags": summary.tags,
        "project": project,
        "week": weeks.iso_week(start),
        "week_start": start.isoformat(),
        "week_end": end.isoformat(),
        "episodes": [e["id"] for e in eps],
        "source_timestamp": max(e["timestamp"] for e in eps),
    }
    cid = summary_id(folder, project)
    if storage.exists(f"{cid}.md"):
        result = operations.patch_concept(storage, cid, frontmatter, summary.body)
    else:
        result = operations.add_concept(storage, cid, frontmatter, summary.body)
    episodes.ensure_week_dir(storage, folder)
    return result


def summarize_due(
    storage: Storage,
    project: str,
    *,
    summarize: Callable[[str], Summary],
    today: date | None = None,
    limit: int | None = MAX_SUMMARIES_PER_RUN,
    force: bool = False,
    dry_run: bool = False,
) -> list[dict]:
    """Summarize ``project``'s due weeks, oldest first; one result per week.

    ``limit`` caps successful writes; attempts are capped at ``limit + 1`` so
    weeks that keep failing cannot starve newer ones forever.
    """
    todo = _candidates(storage, project, today or _today(), force)
    results: list[dict] = []
    written = 0
    for folder, eps in todo:
        if limit is not None and (written >= limit or len(results) >= limit + 1):
            break
        cid = summary_id(folder, project)
        res = {"week": folder, "project": project, "action": "would-write", "concept_id": cid}
        if dry_run:
            written += 1
        else:
            try:
                out = write_week_summary(storage, folder, project, eps, summarize(render_week(eps)))
                res["action"] = out["action"]
                written += 1
            except Exception as exc:
                res.update(action="failed", error=str(exc))
                log(f"week summary {cid} failed: {exc!r}")
        results.append(res)
    return results


def summarize_week_with_claude(text: str, *, model: str = "haiku") -> Summary:
    prompt = episodes.prompt_text("week_summary.md").replace("{{episodes}}", text)
    return episodes.run_claude(prompt, model=model)


def projects_in(storage: Storage) -> list[str]:
    """Distinct non-empty ``project`` values of episodes in week folders."""
    found: set[str] = set()
    for folder in episodes.week_dirs(storage):
        for e in _week_items(storage, folder, episodes.EPISODE_TYPE):
            if e["project"]:
                found.add(str(e["project"]))
    return sorted(found)


def session_memory(
    storage: Storage, *, project: str | None, recent: int = 5, weeks: int = 4
) -> tuple[list[dict], list[dict]]:
    """What SessionStart shows: ``(raw_episodes, week_summaries)``, newest first.

    Summaries: up to ``weeks`` of ``project``'s weekly summaries. Raw episodes:
    ``project``'s episodes from weeks without an up-to-date summary (normally
    this week, and last week until its summary is written) plus unmigrated
    flat ones, capped at ``recent``. A project with neither falls back to the
    newest episodes of any project; ``weeks <= 0`` keeps the behaviour from
    before weekly summaries (newest raw episodes of the project).
    """
    if not project or weeks <= 0:
        return episodes.recent_episodes(storage, project=project, limit=recent), []
    flat = [e for e in episodes.flat_episodes(storage) if e["project"] == project]
    raw: list[dict] = []
    past: list[dict] = []
    for folder in episodes.week_dirs(storage):  # newest first
        # Older folders can only add older episodes and older summaries.
        if len(past) >= weeks and len(raw) >= recent:
            break
        try:
            eps = _project_episodes(storage, folder, project)
            if not eps:
                continue
            summary = week_summary(storage, folder, project)
            if summary is not None and len(past) < weeks:
                past.append(summary)
            if is_stale(summary, eps):
                raw.extend(eps)
        except Exception as exc:
            log(f"session memory: skipping {folder}: {exc}")
    raw.extend(flat)
    if not raw and not past:
        return episodes.recent_episodes(storage, project=project, limit=recent), []
    raw.sort(key=lambda e: e["timestamp"], reverse=True)
    return raw[: max(recent, 0)], past


_DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def _episode_day(item: dict) -> date | None:
    started = item["frontmatter"].get("started")
    if started:
        try:
            when = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
            return when.astimezone(timezone.utc).date() if when.tzinfo else when.date()
        except ValueError:
            pass
    m = _DATE_PREFIX.match(item["id"].rsplit("/", 1)[-1])
    if m:
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            return None
    return None


def migrate_flat_episodes(
    storage: Storage,
    *,
    dry_run: bool = False,
    failed: list[tuple[str, str]] | None = None,
) -> list[tuple[str, str]]:
    """Move flat ``episodes/*.md`` episodes into their week folders.

    The week comes from ``started``, else from the file name's date; episodes
    with neither stay put (logged). Bundle-era ``<dir>/episodes/`` is left
    alone. Running it again moves nothing. A move that fails is logged,
    appended to ``failed`` as ``(id, error)``, and skipped.
    """
    if not storage.is_dir(EPISODE_DIR):
        return []
    moved: list[tuple[str, str]] = []
    for item in episodes.scan_dir(storage, EPISODE_DIR):
        day = _episode_day(item)
        if day is None:
            log(f"migrate-episodes: no date for {item['id']}; left in place")
            continue
        folder = weeks.week_folder(day)
        new_id = f"{EPISODE_DIR}/{folder}/{item['id'].rsplit('/', 1)[-1]}"
        if not dry_run:
            try:
                operations.move_concept(storage, item["id"], new_id)
            except Exception as exc:
                log(f"migrate-episodes: {item['id']} -> {new_id} failed: {exc}")
                if failed is not None:
                    failed.append((item["id"], str(exc)))
                continue
            episodes.ensure_week_dir(storage, folder)
        moved.append((item["id"], new_id))
    return moved
