"""``okf-claude`` command line: setup/uninstall, and the hook entry points."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from okf_claude import episodes, hooks, installer, projects, summaries


def _target_args(p: argparse.ArgumentParser, required: bool) -> None:
    p.add_argument("--workspace", "-w", required=required, help="OKF workspace")


def _workspaces_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--workspace", "-w", dest="workspaces", action="append", required=True,
                   metavar="WORKSPACE",
                   help="OKF workspace; repeat for several (the first is the primary one)")
    p.add_argument("--episodes", metavar="WORKSPACE",
                   help="workspace that holds session episodes (default: the first --workspace)")


def _env_pairs(values: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in values:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise SystemExit(f"--server-env expects KEY=VALUE, got {item!r}")
        out[key] = value
    return out


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="okf-claude", description="Claude Code integration for OKF")
    sub = p.add_subparsers(dest="command", required=True)

    setup = sub.add_parser("setup", help="install MCP server(s), hooks, and slash commands")
    _workspaces_args(setup)
    setup.add_argument("--project", type=Path, default=Path.cwd(),
                       help="project directory (default: current directory)")
    setup.add_argument("--scope", choices=installer.SCOPES, default="local",
                       help="local (default): this project, just you; project: committed "
                            "project files; user: every project")
    setup.add_argument("--model", default="haiku", help="model that writes episode summaries")
    setup.add_argument("--recent", type=int, default=5,
                       help="recent episodes loaded at session start (0 disables)")
    setup.add_argument("--weeks", type=int, default=4,
                       help="weekly summaries loaded at session start (0 disables)")
    setup.add_argument("--server-env", action="append", default=[], metavar="KEY=VALUE",
                       help="extra env for the MCP server, e.g. OKF_EMBEDDING_URL=... (repeatable)")
    setup.add_argument("--no-create", action="store_true",
                       help="fail instead of creating a missing workspace")
    setup.add_argument("--no-mcp", action="store_true", help="skip registering the MCP server")

    rm = sub.add_parser("uninstall", help="remove what setup installed")
    rm.add_argument("--project", type=Path, default=Path.cwd())
    rm.add_argument("--scope", choices=installer.SCOPES, default="local")
    rm.add_argument("--no-mcp", action="store_true", help="leave the MCP server registered")

    hook = sub.add_parser("hook", help="Claude Code hook entry points (reads the event on stdin)")
    hook_sub = hook.add_subparsers(dest="event", required=True)
    start = hook_sub.add_parser("session-start")
    _workspaces_args(start)
    start.add_argument("--recent", type=int, default=5)
    start.add_argument("--weeks", type=int, default=4)
    end = hook_sub.add_parser("session-end")
    _target_args(end, required=True)
    end.add_argument("--model", default="haiku")

    sw = sub.add_parser("summarize-weeks", help="write missing or stale weekly episode summaries")
    _target_args(sw, required=True)
    which = sw.add_mutually_exclusive_group()
    which.add_argument("--project", help="project path (default: the git root of the current directory)")
    which.add_argument("--all-projects", action="store_true", help="every project with episodes")
    sw.add_argument("--max", type=int, default=None, help="at most N weeks per project")
    sw.add_argument("--force", action="store_true", help="rewrite summaries even if up to date")
    sw.add_argument("--dry-run", action="store_true", help="list what would be written")
    sw.add_argument("--model", default="haiku", help="model that writes the summaries")

    mig = sub.add_parser("migrate-episodes", help="move flat episodes into weekly folders")
    _target_args(mig, required=True)
    mig.add_argument("--dry-run", action="store_true", help="list moves without moving")

    ep = sub.add_parser("episode", help="summarize a transcript into an episode (used by session-end)")
    _target_args(ep, required=True)
    ep.add_argument("--transcript", required=True)
    ep.add_argument("--session-id", required=True)
    ep.add_argument("--cwd")
    ep.add_argument("--reason")
    ep.add_argument("--model", default="haiku")
    return p


def main(argv: list[str] | None = None) -> None:
    parser = _parser()
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        if args.command == "hook":
            # Hooks never fail a session: an install from before bundles were
            # removed still passes --bundle.
            episodes.log(f"ignoring stale hook arguments {unknown}; re-run okf-claude setup")
        else:
            parser.error(f"unrecognized arguments: {' '.join(unknown)}")

    if args.command == "setup":
        try:
            cfg = installer.InstallConfig(
                project=args.project, workspaces=args.workspaces, episodes=args.episodes,
                scope=args.scope, model=args.model, recent=args.recent, weeks=args.weeks,
                server_env=_env_pairs(args.server_env),
            )
            done = installer.install(cfg, create=not args.no_create, mcp=not args.no_mcp)
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            print(f"okf-claude setup: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc
        for line in done:
            print(f"✓ {line}")
        print("Restart Claude Code (or start a new session) to load the hooks.")
        return

    if args.command == "uninstall":
        cfg = installer.InstallConfig(project=args.project, scope=args.scope)
        for line in installer.uninstall(cfg, mcp=not args.no_mcp):
            print(f"✓ {line}")
        return

    if args.command == "hook":
        if args.event == "session-start":
            raise SystemExit(hooks.session_start(
                args.workspaces, episodes_workspace=args.episodes, recent=args.recent,
                weeks=args.weeks,
            ))
        raise SystemExit(hooks.session_end(args.workspace, model=args.model))

    if args.command in ("summarize-weeks", "migrate-episodes"):
        try:
            storage = episodes.workspace_storage(args.workspace)
        except Exception as exc:
            print(f"okf-claude {args.command}: {exc}", file=sys.stderr)
            raise SystemExit(1) from exc
        if args.command == "migrate-episodes":
            failed: list[tuple[str, str]] = []
            moves = summaries.migrate_flat_episodes(storage, dry_run=args.dry_run, failed=failed)
            prefix = "would move " if args.dry_run else ""
            for old, new in moves:
                print(f"{prefix}{old} -> {new}")
            verb = "would move" if args.dry_run else "moved"
            print(f"{verb} {len(moves)} episode{'s' if len(moves) != 1 else ''}")
            for old, err in failed:
                print(f"failed {old}: {err}", file=sys.stderr)
            if failed:
                raise SystemExit(1)
            return
        if args.all_projects:
            targets = summaries.projects_in(storage)
        else:
            targets = [projects.project_root(args.project or os.getcwd())]
        model = args.model
        for project in targets:
            for r in summaries.summarize_due(
                storage, project,
                summarize=lambda text: summaries.summarize_week_with_claude(text, model=model),
                limit=args.max, force=args.force, dry_run=args.dry_run,
            ):
                err = f": {r['error']}" if r.get("error") else ""
                print(f"{r['action']} {r['concept_id']}{err}")
        return

    if args.command == "episode":
        raise SystemExit(hooks.episode(
            workspace=args.workspace, transcript_path=args.transcript,
            session_id=args.session_id, cwd=args.cwd, reason=args.reason, model=args.model,
        ))
