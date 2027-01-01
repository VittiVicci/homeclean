"""Persistent storage for user-dismissed ('Not Duplicates') groups."""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DEFAULT_DATA_DIR, is_within_allowed_roots

_IGNORES_LOCK = threading.Lock()


def _ignores_file(data_dir: Path | None = None) -> Path:
    d = data_dir or DEFAULT_DATA_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d / "ignored_duplicates.json"


def load_ignored_groups(data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return all saved 'Not Duplicates' groups newest-first."""
    with _IGNORES_LOCK:
        path = _ignores_file(data_dir)
        if not path.is_file():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return []


def _save_ignored_groups(entries: list[dict[str, Any]], data_dir: Path | None = None) -> None:
    path = _ignores_file(data_dir)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def add_ignored_group(
    file_paths: list[str],
    *,
    allowed_roots: list[Path],
    label: str = "",
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Persist a set of file paths as intentionally distinct ('Not Duplicates')."""
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in file_paths:
        p = Path(raw).expanduser().resolve()
        if not is_within_allowed_roots(p, allowed_roots):
            raise ValueError("One or more paths are outside allowed directories.")
        s = str(p)
        if s not in seen:
            seen.add(s)
            normalized.append(s)

    if len(normalized) < 2:
        raise ValueError("At least two files are required to dismiss a duplicate group.")

    normalized.sort()
    norm_set = set(normalized)

    with _IGNORES_LOCK:
        entries = []
        path = _ignores_file(data_dir)
        if path.is_file():
            try:
                raw_data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw_data, list):
                    entries = raw_data
            except (OSError, json.JSONDecodeError):
                entries = []

        # Avoid duplicate identical rules
        for existing in entries:
            if set(existing.get("paths", [])) == norm_set:
                return existing

        names = [Path(p).name for p in normalized]
        auto_label = label or (
            ", ".join(names[:3]) + (f" (+{len(names) - 3} more)" if len(names) > 3 else "")
        )
        record = {
            "id": "ign-" + uuid.uuid4().hex[:10],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "label": auto_label,
            "count": len(normalized),
            "paths": normalized,
        }
        entries.insert(0, record)
        _save_ignored_groups(entries, data_dir=data_dir)
        return record


def remove_ignored_group(ignore_id: str, *, data_dir: Path | None = None) -> bool:
    """Remove a previously dismissed group so it can appear in scans again."""
    with _IGNORES_LOCK:
        path = _ignores_file(data_dir)
        if not path.is_file():
            return False
        try:
            entries = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(entries, list):
                return False
        except (OSError, json.JSONDecodeError):
            return False

        kept = [e for e in entries if e.get("id") != ignore_id]
        if len(kept) == len(entries):
            return False
        _save_ignored_groups(kept, data_dir=data_dir)
        return True


def is_group_ignored(group_paths: list[str], ignored_entries: list[dict[str, Any]]) -> bool:
    """Return True when every file in group_paths is covered by an ignored group."""
    if not ignored_entries or len(group_paths) < 2:
        return False
    target = {str(Path(p).resolve()) for p in group_paths}
    for entry in ignored_entries:
        ign_set = set(entry.get("paths", []))
        if len(ign_set) >= len(target) and target.issubset(ign_set):
            return True
    return False
