"""Non-destructive move execution and reversible transaction history."""

from __future__ import annotations

import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DEFAULT_DATA_DIR, ensure_dirs, is_within_allowed_roots
from .planner import resolve_destination_path


def _history_dir(data_dir: Path | None = None) -> Path:
    h_dir, _ = ensure_dirs(data_dir=data_dir)
    return h_dir


def execute_moves(
    moves: list[dict[str, str]],
    *,
    label: str,
    kind: str,
    allowed_roots: list[Path],
    profile_id: str = "",
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute a batch of safe, non-destructive moves and persist an undo manifest."""
    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    timestamp = datetime.now(timezone.utc).isoformat()

    completed: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    created_dirs: list[str] = []
    planned_targets: set[Path] = set()

    for item in moves:
        src = Path(item["source"]).expanduser().resolve()
        raw_dest = Path(item["destination"]).expanduser()
        dest_dir = raw_dest.parent.resolve()

        # Strict boundary validation
        if not is_within_allowed_roots(src, allowed_roots):
            errors.append({"source": str(src), "error": "Source outside allowed directories."})
            continue
        if not is_within_allowed_roots(dest_dir, allowed_roots):
            errors.append({"source": str(src), "error": "Destination outside allowed directories."})
            continue
        if src.is_symlink() or not src.is_file():
            errors.append({"source": str(src), "error": "Source file missing or is not a regular file."})
            continue

        # Never overwrite an existing destination at apply time
        final_dest = dest_dir / raw_dest.name
        if final_dest == src:
            continue
        if final_dest.exists() or final_dest in planned_targets:
            resolved_dest, _status = resolve_destination_path(
                src, dest_dir, planned_targets, collision_mode="rename", duplicates_dir=None
            )
            if resolved_dest is None:
                errors.append({"source": str(src), "error": "Could not resolve non-colliding destination."})
                continue
            final_dest = resolved_dest

        # Track newly created directories so undo can tidy them up if empty
        if not dest_dir.exists():
            # Record every missing ancestor inside allowed roots (deepest last)
            missing_chain: list[Path] = []
            cur = dest_dir
            while not cur.exists() and is_within_allowed_roots(cur, allowed_roots):
                missing_chain.append(cur)
                cur = cur.parent
            dest_dir.mkdir(parents=True, exist_ok=True)
            for created in reversed(missing_chain):
                s_created = str(created)
                if s_created not in created_dirs:
                    created_dirs.append(s_created)

        try:
            size = src.stat(follow_symlinks=False).st_size
            shutil.move(str(src), str(final_dest))
            planned_targets.add(final_dest)
            completed.append({
                "source": str(src),
                "destination": str(final_dest),
                "name": src.name,
                "dest_name": final_dest.name,
                "size": size,
            })
        except OSError as exc:
            errors.append({"source": str(src), "error": str(exc)})

    manifest: dict[str, Any] = {
        "run_id": run_id,
        "timestamp": timestamp,
        "label": label,
        "kind": kind,
        "profile_id": profile_id,
        "undone": False,
        "undone_at": None,
        "move_count": len(completed),
        "error_count": len(errors),
        "created_dirs": created_dirs,
        "moves": completed,
        "errors": errors,
    }

    if completed:
        h_dir = _history_dir(data_dir)
        manifest_path = h_dir / f"{run_id}.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    return manifest


def list_history(limit: int = 40, data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return recent runs newest-first."""
    h_dir = _history_dir(data_dir)
    files = sorted(h_dir.glob("*.json"), reverse=True)[:limit]
    runs: list[dict[str, Any]] = []
    for f in files:
        try:
            runs.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return runs


def undo_run(
    run_id: str,
    *,
    allowed_roots: list[Path],
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Reverse all moves in a previously recorded run without overwriting anything."""
    h_dir = _history_dir(data_dir)
    safe_id = Path(run_id).name
    manifest_path = h_dir / f"{safe_id}.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Run '{run_id}' not found.")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("undone"):
        return {"run_id": run_id, "already_undone": True, "restored": 0, "errors": []}

    restored = 0
    errors: list[dict[str, str]] = []

    # Undo in reverse order
    for move in reversed(manifest.get("moves", [])):
        src = Path(move["source"]).resolve()
        dest = Path(move["destination"]).resolve()

        if not is_within_allowed_roots(src, allowed_roots) or not is_within_allowed_roots(dest, allowed_roots):
            errors.append({"destination": str(dest), "error": "Path outside allowed directories."})
            continue
        if not dest.exists():
            errors.append({"destination": str(dest), "error": "Moved file no longer exists at destination."})
            continue
        if src.exists():
            errors.append({"destination": str(dest), "error": "Original path is already occupied."})
            continue

        try:
            src.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dest), str(src))
            restored += 1
        except OSError as exc:
            errors.append({"destination": str(dest), "error": str(exc)})

    # Remove empty directories that were created by this run (deepest first)
    for d_str in sorted(manifest.get("created_dirs", []), key=len, reverse=True):
        d = Path(d_str)
        try:
            if d.is_dir() and is_within_allowed_roots(d, allowed_roots) and not any(d.iterdir()):
                d.rmdir()
        except OSError:
            pass

    if restored > 0 and not errors:
        manifest["undone"] = True
        manifest["undone_at"] = datetime.now(timezone.utc).isoformat()
    elif restored > 0:
        manifest["undone"] = True
        manifest["partial_undo"] = True
        manifest["undone_at"] = datetime.now(timezone.utc).isoformat()

    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return {
        "run_id": run_id,
        "restored": restored,
        "errors": errors,
        "undone": bool(manifest.get("undone")),
    }
