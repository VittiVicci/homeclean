"""Configuration loading, validation, and path safety helpers."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

APP_NAME = "homeclean"
DEFAULT_CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_NAME
DEFAULT_DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / APP_NAME
DEFAULT_CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / APP_NAME
DEFAULT_CONFIG_PATH = DEFAULT_CONFIG_DIR / "config.json"

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLE_CONFIG_PATH = REPO_ROOT / "config.example.json"

DEFAULT_IGNORE_EXTENSIONS = {".desktop", ".part", ".crdownload", ".tmp", ".download"}
DEFAULT_IGNORE_NAMES = {".DS_Store", "Thumbs.db", "desktop.ini"}


def expand_path(raw: str) -> Path:
    return Path(os.path.expanduser(raw)).resolve()


def is_hidden_name(name: str) -> bool:
    return name.startswith(".")


def ensure_dirs(data_dir: Path | None = None, cache_dir: Path | None = None) -> tuple[Path, Path]:
    d_dir = (data_dir or DEFAULT_DATA_DIR) / "history"
    c_dir = (cache_dir or DEFAULT_CACHE_DIR) / "thumbs"
    d_dir.mkdir(parents=True, exist_ok=True)
    c_dir.mkdir(parents=True, exist_ok=True)
    return d_dir, c_dir


def load_config(config_path: Path | None = None) -> tuple[dict[str, Any], Path]:
    path = Path(config_path).expanduser().resolve() if config_path else DEFAULT_CONFIG_PATH
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        if EXAMPLE_CONFIG_PATH.exists():
            data = json.loads(EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8"))
        else:
            data = {"version": 1, "settings": {}, "profiles": [], "visual_sources": []}
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return normalize_config(data), path

    data = json.loads(path.read_text(encoding="utf-8"))
    return normalize_config(data), path


def save_config(config: dict[str, Any], config_path: Path) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = config_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, config_path)


def normalize_config(raw: dict[str, Any]) -> dict[str, Any]:
    cfg = copy.deepcopy(raw)
    cfg.setdefault("version", 1)
    settings = cfg.setdefault("settings", {})
    settings.setdefault("collision_mode", "rename")  # "rename" or "skip"
    settings.setdefault("duplicates_folder", "_Duplicates")
    settings.setdefault("trash_folder", "_TrashReview")
    settings.setdefault("ignore_extensions", sorted(DEFAULT_IGNORE_EXTENSIONS))
    settings.setdefault("ignore_names", sorted(DEFAULT_IGNORE_NAMES))
    settings.setdefault("port", 8765)

    for profile in cfg.setdefault("profiles", []):
        profile.setdefault("enabled", True)
        profile.setdefault("ignore_extensions", [])
        profile.setdefault("ignore_names", [])
        for idx, rule in enumerate(profile.setdefault("rules", [])):
            rule.setdefault("id", f"{profile['id']}_rule_{idx}")
            rule.setdefault("enabled", True)
            rule.setdefault("extensions", [])
            rule.setdefault("filename_regex", "")
            rule.setdefault("exclude_regex", "")

    cfg.setdefault("visual_sources", [])
    return cfg


def get_allowed_roots(config: dict[str, Any]) -> list[Path]:
    """Return resolved root directories the app is allowed to read/sort within."""
    roots: list[Path] = []
    seen: set[Path] = set()

    def _add(raw_path: str | None) -> None:
        if not raw_path:
            return
        p = expand_path(raw_path)
        if p not in seen:
            seen.add(p)
            roots.append(p)

    for profile in config.get("profiles", []):
        _add(profile.get("path"))
    for src in config.get("visual_sources", []):
        _add(src.get("source_path"))
        _add(src.get("destination_root"))
    return roots


def is_within_allowed_roots(target: Path, allowed_roots: list[Path]) -> bool:
    """Strictly verify target resolves inside one of the configured roots."""
    try:
        resolved = target.resolve()
    except OSError:
        return False

    for root in allowed_roots:
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def validate_safe_folder_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned or cleaned in {".", ".."}:
        raise ValueError("Folder name cannot be empty or '.' / '..'.")
    if "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
        raise ValueError("Folder name cannot contain path separators.")
    if cleaned.startswith("."):
        raise ValueError("Hidden folder names starting with '.' are not allowed.")
    return cleaned
