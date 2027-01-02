"""Dry-run scanner and move planner for loose top-level files."""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import expand_path, is_hidden_name
from .detector import (
    AUDIO_EXTENSIONS,
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    detect_cache_thumbnail,
    detect_magic_type,
    find_exact_duplicates,
    find_visual_near_duplicates,
    get_image_meta,
    sha256_file,
)
from .ignores import is_group_ignored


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


def list_files_in_folder(
    folder: Path,
    *,
    recursive: bool = False,
    ignore_extensions: set[str] | None = None,
    ignore_names: set[str] | None = None,
    skip_dirs: set[str] | None = None,
) -> list[Path]:
    """Return non-hidden, non-symlink files in folder (optionally recursing into subfolders)."""
    if not recursive:
        return list_loose_files(folder, ignore_extensions, ignore_names)

    if not folder.is_dir():
        return []

    ign_ext = {e.lower() for e in (ignore_extensions or set())}
    ign_names = set(ignore_names or set())
    skip_dir_names = set(skip_dirs or set())
    results: list[Path] = []

    stack = [folder]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    name = entry.name
                    if is_hidden_name(name) or name in ign_names or entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if name not in skip_dir_names:
                            stack.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        ext = Path(name).suffix.lower()
                        if ext and ext in ign_ext:
                            continue
                        results.append(Path(entry.path))
        except OSError:
            continue

    results.sort(key=lambda p: str(p).lower())
    return results


def build_folder_audit(
    folder: Path,
    settings: dict[str, Any],
    *,
    label: str | None = None,
    profile_id: str = "",
    recursive: bool = False,
    near_duplicates: bool = True,
    max_distance: int = 6,
    compare_folder: Path | None = None,
    compare_recursive: bool = True,
    ignore_extensions: set[str] | None = None,
    ignore_names: set[str] | None = None,
    cache_dir: Path | None = None,
    ignored_groups: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Audit any folder for exact duplicates, visual near-duplicates, and extensionless files."""
    root = folder.resolve()
    ign_ext = set(settings.get("ignore_extensions", [])) | set(ignore_extensions or set())
    ign_names = set(settings.get("ignore_names", [])) | set(ignore_names or set())
    skip_dirs = {
        settings.get("duplicates_folder", "_Duplicates"),
        settings.get("trash_folder", "_TrashReview"),
    }

    source_files = list_files_in_folder(
        root,
        recursive=recursive,
        ignore_extensions=ign_ext,
        ignore_names=ign_names,
        skip_dirs=skip_dirs,
    )

    # Separate verified FreeDesktop/GNOME cache thumbnails first so they don't pollute duplicate scans
    cache_thumbnails: list[dict[str, Any]] = []
    cache_thumb_paths: set[Path] = set()
    for f in source_files:
        c_info = detect_cache_thumbnail(f)
        if c_info is not None:
            cache_thumb_paths.add(f)
            try:
                st = f.stat(follow_symlinks=False)
                size = st.st_size
                mtime = st.st_mtime
            except OSError:
                size = 0
                mtime = 0.0
            cache_thumbnails.append({
                "path": str(f),
                "name": f.name,
                "rel_path": str(f.relative_to(root)) if recursive else f.name,
                "size": size,
                "mtime": mtime,
                "dimensions": c_info["dimensions"],
                "software": c_info["software"],
                "source_uri": c_info["uri"],
            })

    clean_source_files = [f for f in source_files if f not in cache_thumb_paths]

    side_map: dict[Path, str] | None = None
    scan_files = list(clean_source_files)
    compare_resolved: Path | None = None
    compare_count = 0

    if compare_folder is not None:
        compare_resolved = compare_folder.resolve()
        if compare_resolved != root and compare_resolved.is_dir():
            compare_files = list_files_in_folder(
                compare_resolved,
                recursive=compare_recursive,
                ignore_extensions=ign_ext,
                ignore_names=ign_names,
                skip_dirs=skip_dirs,
            )
            source_set = set(clean_source_files)
            compare_only = [f for f in compare_files if f not in source_set and detect_cache_thumbnail(f) is None]
            compare_count = len(compare_only)
            side_map = {f: "source" for f in clean_source_files}
            for f in compare_only:
                side_map[f] = "compare"
            scan_files = clean_source_files + compare_only

    exact_dupes = find_exact_duplicates(
        scan_files,
        base_root=root if compare_resolved is None else None,
        side_map=side_map,
    )

    # Exclude exact-duplicate extra copies from near-duplicate scan so the same pair isn't reported twice
    exact_extra_paths = {
        f["path"]
        for g in exact_dupes
        for f in g["files"]
        if not f["keep_suggested"]
    }

    near_dupes: list[dict[str, Any]] = []
    if near_duplicates:
        near_dupes = find_visual_near_duplicates(
            scan_files,
            max_distance=max_distance,
            exclude_paths=exact_extra_paths,
            base_root=root if compare_resolved is None else None,
            side_map=side_map,
            cache_dir=cache_dir,
        )

    # Filter out groups previously dismissed by the user as "Not Duplicates"
    ignored_hidden = 0
    if ignored_groups:
        kept_exact = []
        for g in exact_dupes:
            if is_group_ignored([f["path"] for f in g["files"]], ignored_groups):
                ignored_hidden += 1
            else:
                kept_exact.append(g)
        exact_dupes = kept_exact

        kept_near = []
        for g in near_dupes:
            if is_group_ignored([f["path"] for f in g["files"]], ignored_groups):
                ignored_hidden += 1
            else:
                kept_near.append(g)
        near_dupes = kept_near

    oddballs: list[dict[str, Any]] = []
    for f in source_files:
        if f.suffix == "":
            try:
                st = f.stat(follow_symlinks=False)
            except OSError:
                continue
            detected = detect_magic_type(f)
            oddballs.append({
                "path": str(f),
                "name": f.name,
                "rel_path": str(f.relative_to(root)) if recursive else f.name,
                "size": st.st_size,
                "mtime": st.st_mtime,
                "kind": detected["kind"],
                "label": detected["label"],
                "suggested_ext": detected["suggested_ext"],
            })

    return {
        "profile_id": profile_id,
        "profile_name": label or root.name,
        "root": str(root),
        "compare_root": str(compare_resolved) if compare_resolved else None,
        "recursive": recursive,
        "near_enabled": near_duplicates,
        "loose_count": len(source_files),
        "compare_count": compare_count,
        "ignored_hidden": ignored_hidden,
        "cache_thumbnails": cache_thumbnails,
        "cache_thumbnails_bytes": sum(c["size"] for c in cache_thumbnails),
        "duplicate_groups": exact_dupes,
        "near_duplicate_groups": near_dupes,
        "oddballs": oddballs,
    }


def build_profile_audit(profile: dict[str, Any], settings: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    """Find exact duplicates, optional near-duplicates, and extensionless files in a profile."""
    root = expand_path(profile["path"])
    return build_folder_audit(
        root,
        settings,
        label=profile["name"],
        profile_id=profile["id"],
        ignore_extensions=set(profile.get("ignore_extensions", [])),
        ignore_names=set(profile.get("ignore_names", [])),
        **kwargs,
    )


WALLPAPER_RESOLUTIONS = {
    (1920, 1080), (2560, 1440), (3840, 2160), (2560, 1080),
    (3440, 1440), (5120, 1440), (5120, 2880), (1366, 768),
    (1600, 900), (1920, 1200), (2560, 1600), (2880, 1800),
}

QUICK_SLICE_TYPE_BUCKETS = {
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".xls", ".xlsx", ".csv", ".ppt", ".pptx", ".epub"},
    "Archives": {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".zst"},
    "Installers": {".deb", ".rpm", ".appimage", ".flatpakref", ".iso", ".img", ".dmg", ".exe", ".msi", ".pkg"},
    "Code": {".py", ".js", ".ts", ".jsx", ".tsx", ".sh", ".zsh", ".bash", ".json", ".yaml", ".yml", ".toml", ".xml", ".html", ".css", ".sql", ".rs", ".go", ".c", ".cpp", ".h"},
    "Design": {".psd", ".xcf", ".ai", ".fig", ".sketch", ".blend", ".pat", ".abr", ".eps"},
}

SCREENSHOT_RE = re.compile(r"^(screenshot|screencast|capture|screen[_ -]?shot)", re.IGNORECASE)
CAMERA_NAME_RE = re.compile(r"^((IMG|PXL|DSC|DCIM|MVIMG)_\d|\d{8}_\d{6})", re.IGNORECASE)


def _extract_year_month(file_path: Path, exif_date: str | None) -> tuple[str, str]:
    if exif_date and len(exif_date) >= 7:
        parts = exif_date.replace("-", ":").split(":")
        if len(parts) >= 2 and parts[0].isdigit() and len(parts[0]) == 4 and parts[1].isdigit():
            y, m = parts[0], parts[1].zfill(2)
            if 1990 <= int(y) <= 2100 and 1 <= int(m) <= 12:
                return y, m
    dt = datetime.fromtimestamp(file_path.stat(follow_symlinks=False).st_mtime)
    return f"{dt.year:04d}", f"{dt.month:02d}"


def _classify_quick_slice(file_path: Path, preset: str) -> tuple[str | None, str]:
    """Return (relative_destination_folder, bucket_reason) for a loose file under a Quick-Slice preset."""
    ext = file_path.suffix.lower()
    name = file_path.name

    if preset == "by_type":
        if ext in IMAGE_EXTENSIONS:
            return "Images", "Image"
        if ext in VIDEO_EXTENSIONS:
            return "Videos", "Video"
        if ext in AUDIO_EXTENSIONS:
            return "Audio", "Audio"
        for bucket, exts in QUICK_SLICE_TYPE_BUCKETS.items():
            if ext in exts:
                return bucket, bucket
        if ext:
            return "Other", "Other extension"
        return None, "No extension"

    if preset == "by_image_smart":
        if ext in {".psd", ".xcf", ".ai", ".eps", ".pat", ".svg"}:
            return "Design & Vector", "Design/Vector format"
        if ext == ".gif":
            return "Animated", "Animated GIF"
        if ext == ".ico":
            return "Tiny & Icons", "Icon file"
        if ext not in IMAGE_EXTENSIONS:
            return None, "Non-image"

        if detect_cache_thumbnail(file_path) is not None:
            return "System Cache Thumbnails", "GNOME/FreeDesktop Thumb::URI cache"

        if SCREENSHOT_RE.search(name):
            return "Screenshots", "Screenshot filename"

        meta = get_image_meta(file_path)
        dims = meta["dimensions"]

        if CAMERA_NAME_RE.search(name) or meta["has_camera_exif"]:
            return "Camera Shots", "Camera EXIF / filename"

        if dims:
            w, h = dims
            if w <= 320 and h <= 320:
                return "Tiny & Icons", f"Small ({w}×{h})"
            if (w, h) in WALLPAPER_RESOLUTIONS:
                return "Wallpapers", f"Wallpaper ({w}×{h})"
            ratio = w / max(h, 1)
            if 0.9 <= ratio <= 1.1:
                return "Square", f"Square ({w}×{h})"
            if h > w * 1.15:
                return "Portrait", f"Portrait ({w}×{h})"
            return "Landscape", f"Landscape ({w}×{h})"

        return "Other Images", "Image"

    if preset in {"by_year", "by_year_month"}:
        exif_date = None
        if ext in IMAGE_EXTENSIONS and ext != ".svg":
            exif_date = get_image_meta(file_path).get("exif_date")
        year, month = _extract_year_month(file_path, exif_date)
        if preset == "by_year":
            return year, f"Year {year}"
        return f"{year}/{year}-{month}", f"{year}-{month}"

    raise ValueError(f"Unknown Quick-Slice preset: {preset}")


def build_quick_slice_plan(
    folder: Path,
    preset: str,
    settings: dict[str, Any],
    *,
    duplicates_root: Path | None = None,
) -> dict[str, Any]:
    """Generate a non-destructive dry-run Quick-Slice plan for loose files in any folder."""
    root = folder.resolve()
    dup_base = duplicates_root.resolve() if duplicates_root is not None else root
    ignore_ext = set(settings.get("ignore_extensions", []))
    ignore_names = set(settings.get("ignore_names", []))
    collision_mode = settings.get("collision_mode", "rename")
    duplicates_folder = settings.get("duplicates_folder", "_Duplicates")

    files = list_loose_files(root, ignore_ext, ignore_names)
    planned_targets: set[Path] = set()
    moves: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    by_destination: dict[str, int] = {}

    for f in files:
        st = f.stat(follow_symlinks=False)
        rel_dest, reason = _classify_quick_slice(f, preset)
        if not rel_dest:
            unmatched.append({
                "source": str(f),
                "name": f.name,
                "size": st.st_size,
                "ext": f.suffix.lower() or "(none)",
            })
            continue

        dest_dir = (root / rel_dest).resolve()
        try:
            dest_dir.relative_to(root)
        except ValueError:
            continue

        dup_dir = (dup_base / duplicates_folder).resolve()
        target_path, status = resolve_destination_path(
            f,
            dest_dir,
            planned_targets,
            collision_mode=collision_mode,
            duplicates_dir=dup_dir,
        )
        if target_path is None:
            continue

        planned_targets.add(target_path)
        try:
            rel_display = str(target_path.parent.relative_to(root))
        except ValueError:
            rel_display = f"{dup_base.name}/{duplicates_folder}"
        by_destination[rel_display] = by_destination.get(rel_display, 0) + 1

        moves.append({
            "source": str(f),
            "destination": str(target_path),
            "name": f.name,
            "dest_name": target_path.name,
            "dest_folder": rel_display,
            "dest_exists": target_path.parent.exists(),
            "rule_id": f"qs_{preset}",
            "rule_name": reason,
            "size": st.st_size,
            "status": status,
        })

    return {
        "folder": str(root),
        "folder_name": root.name,
        "preset": preset,
        "total_loose": len(files),
        "move_count": len(moves),
        "unmatched_count": len(unmatched),
        "total_move_bytes": sum(m["size"] for m in moves),
        "by_destination": by_destination,
        "moves": moves,
        "unmatched": unmatched,
    }
