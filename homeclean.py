#!/usr/bin/env python3
"""homeclean CLI — Launch the on-demand dashboard or run quick dry-run/undo commands."""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

from homeclean.config import get_allowed_roots, load_config
from homeclean.executor import list_history, undo_run
from homeclean.planner import build_profile_plan
from homeclean.server import HomecleanServer


def format_bytes(num: int) -> str:
    val = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{num} B"


def cmd_preview(config_path: Path | None, profile_filter: str | None) -> int:
    cfg, resolved = load_config(config_path)
    settings = cfg.get("settings", {})
    print(f"Config: {resolved}")
    total_moves = 0

    for profile in cfg.get("profiles", []):
        if profile_filter and profile["id"] != profile_filter:
            continue
        if not profile_filter and not profile.get("enabled", True):
            continue
        plan = build_profile_plan(profile, settings)
        print(f"\n[{plan['profile_name']}] {plan['root']}")
        print(
            f"  Loose files: {plan['total_loose']} | Planned moves: {plan['move_count']} "
            f"({format_bytes(plan['total_move_bytes'])}) | Unmatched: {plan['unmatched_count']}"
        )
        for dest, count in sorted(plan["by_destination"].items()):
            print(f"    -> {dest}/  ({count} file{'s' if count != 1 else ''})")
        total_moves += plan["move_count"]

    print(f"\nDry-run only — no files were moved. Total planned moves: {total_moves}")
    return 0


def cmd_undo(config_path: Path | None, run_id: str | None) -> int:
    cfg, _ = load_config(config_path)
    allowed = get_allowed_roots(cfg)
    if not run_id:
        runs = [r for r in list_history(limit=20) if not r.get("undone")]
        if not runs:
            print("No undoable runs found.")
            return 0
        run_id = runs[0]["run_id"]
        print(f"Undoing most recent run: {run_id} ({runs[0].get('label', '')})")

    res = undo_run(run_id, allowed_roots=allowed)
    if res.get("already_undone"):
        print(f"Run {run_id} was already undone.")
        return 0
    print(f"Restored {res['restored']} file(s) from run {run_id}.")
    if res.get("errors"):
        for err in res["errors"]:
            print(f"  Warning: {err['destination']} — {err['error']}", file=sys.stderr)
        return 1
    return 0


def cmd_serve(config_path: Path | None, port: int | None, open_browser: bool) -> int:
    cfg, resolved = load_config(config_path)
    listen_port = port or int(cfg.get("settings", {}).get("port", 8765))

    # Try requested port; fall back to an ephemeral port if busy
    try:
        server = HomecleanServer(("127.0.0.1", listen_port), config_path=config_path)
    except OSError:
        server = HomecleanServer(("127.0.0.1", 0), config_path=config_path)

    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}"
    print(f"homeclean dashboard running at {url}")
    print(f"Using config: {resolved}")
    print("Press Ctrl+C (or click 'Quit' in the dashboard) to stop.")

    if open_browser:
        threading.Timer(0.35, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping homeclean...")
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="homeclean",
        description="Non-destructive home directory organizer & visual sorter.",
    )
    parser.add_argument("--config", type=Path, default=None, help="Path to config.json")
    parser.add_argument("--port", type=int, default=None, help="Local port (default from config)")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open the browser")
    parser.add_argument("--preview", action="store_true", help="Print a dry-run summary in the terminal and exit")
    parser.add_argument("--profile", type=str, default=None, help="Limit --preview to a single profile ID")
    parser.add_argument("--undo", nargs="?", const="LATEST", default=None, help="Undo latest run or a specific run ID")

    args = parser.parse_args(argv)

    if args.preview:
        return cmd_preview(args.config, args.profile)
    if args.undo is not None:
        return cmd_undo(args.config, None if args.undo == "LATEST" else args.undo)
    return cmd_serve(args.config, args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    raise SystemExit(main())
