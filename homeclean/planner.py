"""Dry-run scanner and move planner for loose top-level files."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from .config import expand_path, is_hidden_name
from .detector import (
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    detect_magic_type,
    find_exact_duplicates,
    sha256_file,
)


def list_loose_files(
    folder: Path,
    ignore_extensions: set[str] | None = None,
    ignore_names: set[str] | None = None,
) -> list[Path]:
    """Return non-hidden, non-symlink loose top-level files in folder."""
    if not folder.is_dir():
        return []

    ign_ext = {e.lower() for e in (ignore_extensions or set())}
    ign_names = set(ignore_names or set())
    results: list[Path] = []

    try:
        with os.scandir(folder) as it:
            for entry in it:
                name = entry.name
                if is_hidden_name(name) or name in ign_names:
                    continue
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    continue
                ext = Path(name).suffix.lower()
                if ext and ext in ign_ext:
                    continue
                results.append(Path(entry.path))
    except OSError:
        return []

    results.sort(key=lambda p: p.name.lower())
    return results


def list_subfolders(folder: Path, sort_by: str = "name") -> list[dict[str, Any]]:
    """Return non-hidden direct subdirectories of folder with loose file counts and sizes."""
    if not folder.is_dir():
        return []

    subdirs: list[dict[str, Any]] = []
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if is_hidden_name(entry.name) or entry.is_symlink():
                    continue
                if not entry.is_dir(follow_symlinks=False):
                    continue
                file_count = 0
                subdir_count = 0
                total_bytes = 0
                try:
                    with os.scandir(entry.path) as sub_it:
                        for sub in sub_it:
                            if is_hidden_name(sub.name) or sub.is_symlink():
                                continue
                            if sub.is_dir(follow_symlinks=False):
                                subdir_count += 1
                            elif sub.is_file(follow_symlinks=False):
                                file_count += 1
                                try:
                                    total_bytes += sub.stat(follow_symlinks=False).st_size
                                except OSError:
                                    pass
                except OSError:
                    pass
                subdirs.append({
                    "name": entry.name,
                    "path": entry.path,
                    "file_count": file_count,
                    "subdir_count": subdir_count,
                    "item_count": file_count + subdir_count,
                    "total_bytes": total_bytes,
                })
    except OSError:
        return []

    if sort_by == "count":
        subdirs.sort(key=lambda d: (-d["file_count"], -d["item_count"], d["name"].lower()))
    elif sort_by == "size":
        subdirs.sort(key=lambda d: (-d["total_bytes"], -d["file_count"], d["name"].lower()))
    else:
        subdirs.sort(key=lambda d: d["name"].lower())
    return subdirs


def _rule_matches(file_path: Path, rule: dict[str, Any]) -> bool:
    name = file_path.name
    ext = file_path.suffix.lower()

    extensions = [e.lower() for e in rule.get("extensions", [])]
    filename_regex = rule.get("filename_regex", "")
    exclude_regex = rule.get("exclude_regex", "")
    match_extensionless = bool(rule.get("match_extensionless", False))

    if exclude_regex and re.search(exclude_regex, name, re.IGNORECASE):
        return False

    if match_extensionless:
        return ext == ""

    if extensions and ext not in extensions:
        return False

    if filename_regex:
        if not re.search(filename_regex, name, re.IGNORECASE):
            return False
    elif not extensions:
        return False

    return True


def resolve_destination_path(
    source: Path,
    dest_dir: Path,
    planned_targets: set[Path],
    collision_mode: str = "rename",
    duplicates_dir: Path | None = None,
) -> tuple[Path | None, str]:
    """Resolve destination path without ever overwriting an existing file."""
    candidate = dest_dir / source.name
    if not candidate.exists() and candidate not in planned_targets:
        return candidate, "ok"

    # Check if an existing file at destination is byte-identical
    if candidate.exists() and candidate.is_file():
        try:
            if candidate.stat().st_size == source.stat().st_size:
                if sha256_file(candidate) == sha256_file(source):
                    if duplicates_dir is not None:
                        dup_candidate = _unique_name(duplicates_dir / source.name, planned_targets)
                        return dup_candidate, "duplicate_at_dest"
                    return None, "skip_duplicate"
        except OSError:
            pass

    if collision_mode == "skip":
        return None, "skip_collision"

    renamed = _unique_name(candidate, planned_targets)
    return renamed, "renamed_collision"


def _unique_name(target: Path, planned_targets: set[Path]) -> Path:
    stem = target.stem
    suffix = target.suffix
    parent = target.parent
    counter = 2
    while True:
        candidate = parent / f"{stem} ({counter}){suffix}"
        if not candidate.exists() and candidate not in planned_targets:
            return candidate
        counter += 1


def build_profile_plan(
    profile: dict[str, Any],
    settings: dict[str, Any],
    rule_overrides: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """Generate a complete dry-run plan for a single profile."""
    root = expand_path(profile["path"])
    ignore_ext = set(settings.get("ignore_extensions", [])) | set(profile.get("ignore_extensions", []))
    ignore_names = set(settings.get("ignore_names", [])) | set(profile.get("ignore_names", []))
    collision_mode = settings.get("collision_mode", "rename")
    duplicates_folder = settings.get("duplicates_folder", "_Duplicates")

    files = list_loose_files(root, ignore_ext, ignore_names)
    planned_targets: set[Path] = set()
    moves: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    by_destination: dict[str, int] = {}

    rules = profile.get("rules", [])
    overrides = rule_overrides or {}

    for f in files:
        st = f.stat(follow_symlinks=False)
        matched_rule = None
        for rule in rules:
            r_id = rule["id"]
            is_enabled = overrides[r_id] if r_id in overrides else bool(rule.get("enabled", True))
            if not is_enabled:
                continue
            if _rule_matches(f, rule):
                matched_rule = rule
                break

        if not matched_rule:
            unmatched.append({
                "source": str(f),
                "name": f.name,
                "size": st.st_size,
                "ext": f.suffix.lower() or "(none)",
            })
            continue

        rel_dest = matched_rule["destination"].strip("/")
        dest_dir = (root / rel_dest).resolve()
        # Safety check: destination must stay inside profile root
        try:
            dest_dir.relative_to(root)
        except ValueError:
            skipped.append({
                "source": str(f),
                "name": f.name,
                "reason": "destination_outside_profile",
            })
            continue

        dup_dir = (root / duplicates_folder).resolve()
        target_path, status = resolve_destination_path(
            f,
            dest_dir,
            planned_targets,
            collision_mode=collision_mode,
            duplicates_dir=dup_dir,
        )

        if target_path is None:
            skipped.append({
                "source": str(f),
                "name": f.name,
                "rule_name": matched_rule["name"],
                "reason": status,
            })
            continue

        planned_targets.add(target_path)
        rel_display = str(target_path.parent.relative_to(root))
        by_destination[rel_display] = by_destination.get(rel_display, 0) + 1

        moves.append({
            "source": str(f),
            "destination": str(target_path),
            "name": f.name,
            "dest_name": target_path.name,
            "dest_folder": rel_display,
            "dest_exists": target_path.parent.exists(),
            "rule_id": matched_rule["id"],
            "rule_name": matched_rule["name"],
            "size": st.st_size,
            "status": status,
        })

    return {
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "root": str(root),
        "exists": root.is_dir(),
        "total_loose": len(files),
        "move_count": len(moves),
        "unmatched_count": len(unmatched),
        "skipped_count": len(skipped),
        "total_move_bytes": sum(m["size"] for m in moves),
        "by_destination": by_destination,
        "moves": moves,
        "unmatched": unmatched,
        "skipped": skipped,
    }


def build_overview(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Return lightweight summary cards for all configured profiles."""
    settings = config.get("settings", {})
    overview: list[dict[str, Any]] = []

    for profile in config.get("profiles", []):
        root = expand_path(profile["path"])
        ignore_ext = set(settings.get("ignore_extensions", [])) | set(profile.get("ignore_extensions", []))
        ignore_names = set(settings.get("ignore_names", [])) | set(profile.get("ignore_names", []))

        files = list_loose_files(root, ignore_ext, ignore_names)
        subdirs = list_subfolders(root)

        total_bytes = 0
        extensionless_count = 0
        image_count = 0
        video_count = 0
        for f in files:
            try:
                total_bytes += f.stat(follow_symlinks=False).st_size
            except OSError:
                pass
            ext = f.suffix.lower()
            if not ext:
                extensionless_count += 1
            elif ext in IMAGE_EXTENSIONS:
                image_count += 1
            elif ext in VIDEO_EXTENSIONS:
                video_count += 1

        overview.append({
            "id": profile["id"],
            "name": profile["name"],
            "path": str(root),
            "exists": root.is_dir(),
            "enabled": bool(profile.get("enabled", True)),
            "description": profile.get("description", ""),
            "loose_count": len(files),
            "total_bytes": total_bytes,
            "subdir_count": len(subdirs),
            "extensionless_count": extensionless_count,
            "image_count": image_count,
            "video_count": video_count,
            "rules": [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "destination": r["destination"],
                    "enabled": bool(r.get("enabled", True)),
                }
                for r in profile.get("rules", [])
            ],
        })
    return overview


def build_profile_audit(profile: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    """Find exact duplicates and extensionless/oddball files in a profile's loose files."""
    root = expand_path(profile["path"])
    ignore_ext = set(settings.get("ignore_extensions", [])) | set(profile.get("ignore_extensions", []))
    ignore_names = set(settings.get("ignore_names", [])) | set(profile.get("ignore_names", []))

    files = list_loose_files(root, ignore_ext, ignore_names)
    duplicates = find_exact_duplicates(files)

    oddballs: list[dict[str, Any]] = []
    for f in files:
        if f.suffix == "":
            st = f.stat(follow_symlinks=False)
            detected = detect_magic_type(f)
            oddballs.append({
                "path": str(f),
                "name": f.name,
                "size": st.st_size,
                "mtime": st.st_mtime,
                "kind": detected["kind"],
                "label": detected["label"],
                "suggested_ext": detected["suggested_ext"],
            })

    return {
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "root": str(root),
        "loose_count": len(files),
        "duplicate_groups": duplicates,
        "oddballs": oddballs,
    }
