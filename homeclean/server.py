"""Local-only HTTP server and JSON API for the homeclean dashboard."""

from __future__ import annotations

import json
import mimetypes
import os
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .config import (
    REPO_ROOT,
    expand_path,
    get_allowed_roots,
    is_within_allowed_roots,
    load_config,
    save_config,
    validate_safe_folder_name,
)
from .detector import (
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    classify_media_kind,
    detect_magic_type,
    get_image_dimensions,
)
from .executor import execute_moves, list_history, undo_run
from .ignores import add_ignored_group, load_ignored_groups, remove_ignored_group
from .planner import (
    build_folder_audit,
    build_overview,
    build_profile_audit,
    build_profile_plan,
    build_quick_slice_plan,
    list_loose_files,
    list_subfolders,
)
from .thumbs import get_or_create_thumbnail, prewarm_thumbnails

WEB_DIR = REPO_ROOT / "web"


class HomecleanServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        config_path: Path | None = None,
        data_dir: Path | None = None,
        cache_dir: Path | None = None,
    ) -> None:
        super().__init__(server_address, HomecleanHandler)
        self.config_path = config_path
        self.data_dir = data_dir
        self.cache_dir = cache_dir
        self.config_lock = threading.Lock()
        self.config, self.resolved_config_path = load_config(config_path)
        self._sub_cache_lock = threading.Lock()
        self._sub_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}

    def get_subfolders_cached(self, folder: Path, sort_by: str = "name", ttl: float = 6.0) -> list[dict[str, Any]]:
        key = (str(folder), sort_by)
        now = time.monotonic()
        with self._sub_cache_lock:
            hit = self._sub_cache.get(key)
            if hit and (now - hit[0]) < ttl:
                return hit[1]
        result = list_subfolders(folder, sort_by=sort_by)
        with self._sub_cache_lock:
            self._sub_cache[key] = (now, result)
        return result

    def invalidate_caches(self) -> None:
        with self._sub_cache_lock:
            self._sub_cache.clear()

    def reload_config(self) -> dict[str, Any]:
        with self.config_lock:
            self.config, self.resolved_config_path = load_config(self.config_path)
            return self.config

    def get_config(self) -> dict[str, Any]:
        with self.config_lock:
            return self.config


class HomecleanHandler(BaseHTTPRequestHandler):
    server: HomecleanServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # Keep terminal clean unless verbose mode is enabled
        if os.environ.get("HOMECLEAN_VERBOSE") == "1":
            super().log_message(format, *args)

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data: bytes, content_type: str, cache_control: str = "no-store") -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path: Path, content_type: str | None = None, cache_control: str = "no-store") -> None:
        if not path.is_file():
            self._send_json({"error": "File not found."}, status=404)
            return
        ctype = content_type or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        size = path.stat().st_size
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", cache_control)
        self.end_headers()
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except BrokenPipeError:
                    break

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 10 * 1024 * 1024))
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        try:
            if route == "/api/overview":
                self._handle_overview()
            elif route == "/api/plan":
                self._handle_plan(query)
            elif route == "/api/history":
                runs = list_history(limit=50, data_dir=self.server.data_dir)
                self._send_json({"runs": runs})
            elif route == "/api/visual/sources":
                self._handle_visual_sources()
            elif route == "/api/visual/list":
                self._handle_visual_list(query)
            elif route == "/api/browse":
                self._handle_browse(query)
            elif route == "/api/quick-slice/plan":
                self._handle_quick_slice_plan(query)
            elif route == "/api/audit":
                self._handle_audit(query)
            elif route == "/api/audit/ignores":
                ignores = load_ignored_groups(data_dir=self.server.data_dir)
                self._send_json({"ignores": ignores})
            elif route == "/api/thumb":
                self._handle_thumb(query)
            elif route == "/api/media":
                self._handle_media(query)
            elif route == "/api/config":
                self._send_json({
                    "config_path": str(self.server.resolved_config_path),
                    "config": self.server.get_config(),
                })
            else:
                self._serve_static(route)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=500)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        route = parsed.path

        try:
            body = self._read_json_body()
            if route == "/api/apply":
                self._handle_apply(body)
            elif route == "/api/undo":
                self._handle_undo(body)
            elif route == "/api/visual/move":
                self._handle_visual_move(body)
            elif route == "/api/visual/mkdir":
                self._handle_visual_mkdir(body)
            elif route == "/api/audit/quarantine-duplicates":
                self._handle_quarantine_duplicates(body)
            elif route == "/api/audit/trash-cache-thumbs":
                self._handle_trash_cache_thumbs(body)
            elif route == "/api/audit/ignore":
                self._handle_audit_ignore(body)
            elif route == "/api/audit/unignore":
                self._handle_audit_unignore(body)
            elif route == "/api/audit/rename-ext":
                self._handle_rename_ext(body)
            elif route == "/api/rename":
                self._handle_rename(body)
            elif route == "/api/config/toggle":
                self._handle_config_toggle(body)
            elif route == "/api/shutdown":
                self._send_json({"ok": True, "message": "Shutting down homeclean server."})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self._send_json({"error": "Unknown API route."}, status=404)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, status=404)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=500)

    def _serve_static(self, route: str) -> None:
        if route in {"", "/"}:
            rel = "index.html"
        else:
            rel = route.lstrip("/")
        target = (WEB_DIR / rel).resolve()
        try:
            target.relative_to(WEB_DIR.resolve())
        except ValueError:
            self._send_json({"error": "Forbidden."}, status=403)
            return
        if not target.is_file():
            self._send_json({"error": "Not found."}, status=404)
            return
        self._send_file(target)

    def _handle_overview(self) -> None:
        cfg = self.server.get_config()
        profiles = build_overview(cfg)
        runs = list_history(limit=8, data_dir=self.server.data_dir)
        self._send_json({
            "config_path": str(self.server.resolved_config_path),
            "profiles": profiles,
            "recent_runs": runs,
            "visual_sources": self._build_visual_sources_list(cfg),
        })

    def _handle_plan(self, query: dict[str, list[str]]) -> None:
        cfg = self.server.get_config()
        settings = cfg.get("settings", {})
        profile_id = query.get("profile", [""])[0]
        overrides_raw = query.get("overrides", [""])[0]
        overrides: dict[str, bool] = {}
        if overrides_raw:
            try:
                overrides = json.loads(overrides_raw)
            except json.JSONDecodeError:
                overrides = {}

        if profile_id and profile_id != "all":
            matches = [p for p in cfg.get("profiles", []) if p["id"] == profile_id]
            if not matches:
                self._send_json({"error": f"Profile '{profile_id}' not found."}, status=404)
                return
            plan = build_profile_plan(matches[0], settings, overrides)
            self._send_json({"plans": [plan]})
            return

        plans = [
            build_profile_plan(p, settings, overrides)
            for p in cfg.get("profiles", [])
            if p.get("enabled", True)
        ]
        self._send_json({"plans": plans})

    def _handle_apply(self, body: dict[str, Any]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        moves = body.get("moves", [])
        label = body.get("label", "Auto-Sort")
        profile_id = body.get("profile_id", "")

        if not isinstance(moves, list) or not moves:
            self._send_json({"error": "No moves provided."}, status=400)
            return

        receipt = execute_moves(
            moves,
            label=label,
            kind="auto_sort",
            allowed_roots=allowed,
            profile_id=profile_id,
            data_dir=self.server.data_dir,
        )
        self.server.invalidate_caches()
        self._send_json(receipt)

    def _handle_undo(self, body: dict[str, Any]) -> None:
        run_id = body.get("run_id", "")
        if not run_id:
            self._send_json({"error": "run_id is required."}, status=400)
            return
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        result = undo_run(run_id, allowed_roots=allowed, data_dir=self.server.data_dir)
        self.server.invalidate_caches()
        self._send_json(result)

    def _build_visual_sources_list(self, cfg: dict[str, Any]) -> list[dict[str, Any]]:
        sources = []
        settings = cfg.get("settings", {})
        ign_ext = set(settings.get("ignore_extensions", []))
        ign_names = set(settings.get("ignore_names", []))

        for src in cfg.get("visual_sources", []):
            src_path = expand_path(src["source_path"])
            dest_root = expand_path(src.get("destination_root") or src["source_path"])
            files = list_loose_files(src_path, ign_ext, ign_names)
            media_files = [f for f in files if classify_media_kind(f) in {"image", "video"}]
            sources.append({
                "id": src["id"],
                "name": src["name"],
                "source_path": str(src_path),
                "destination_root": str(dest_root),
                "exists": src_path.is_dir(),
                "media_count": len(media_files),
                "total_loose": len(files),
                "pinned_folders": src.get("pinned_folders", []),
            })
        return sources

    def _handle_visual_sources(self) -> None:
        cfg = self.server.get_config()
        self._send_json({"sources": self._build_visual_sources_list(cfg)})

    def _build_breadcrumbs(self, target: Path, cfg: dict[str, Any]) -> tuple[list[dict[str, str]], Path | None, str]:
        """Return (breadcrumbs, parent_path_within_roots, owning_root_name)."""
        resolved = target.resolve()
        owning_root: Path | None = None
        owning_name = resolved.name

        for profile in cfg.get("profiles", []):
            p_root = expand_path(profile["path"])
            try:
                resolved.relative_to(p_root)
                if owning_root is None or len(str(p_root)) > len(str(owning_root)):
                    owning_root = p_root
                    owning_name = profile["name"]
            except ValueError:
                continue

        if owning_root is None:
            for root in get_allowed_roots(cfg):
                try:
                    resolved.relative_to(root)
                    owning_root = root
                    owning_name = root.name
                    break
                except ValueError:
                    continue

        if owning_root is None:
            return [{"name": resolved.name, "path": str(resolved)}], None, resolved.name

        crumbs = [{"name": owning_name, "path": str(owning_root)}]
        rel = resolved.relative_to(owning_root)
        cur = owning_root
        for part in rel.parts:
            cur = cur / part
            crumbs.append({"name": part, "path": str(cur)})

        parent_path = resolved.parent if resolved != owning_root else None
        return crumbs, parent_path, owning_name

    def _build_root_options(self, cfg: dict[str, Any]) -> list[dict[str, Any]]:
        roots: list[dict[str, Any]] = []
        seen: set[str] = set()
        for profile in cfg.get("profiles", []):
            p = expand_path(profile["path"])
            key = str(p)
            if key in seen:
                continue
            seen.add(key)
            roots.append({
                "id": profile["id"],
                "name": profile["name"],
                "path": key,
                "exists": p.is_dir(),
            })
        return roots

    def _handle_browse(self, query: dict[str, list[str]]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        raw_path = query.get("path", [""])[0]
        sub_sort = query.get("sub_sort", ["count"])[0]

        if not raw_path:
            roots = self._build_root_options(cfg)
            if not roots:
                self._send_json({"error": "No configured folders."}, status=404)
                return
            target = Path(roots[0]["path"])
        else:
            target = Path(raw_path).expanduser().resolve()

        if not target.is_dir() or not is_within_allowed_roots(target, allowed):
            self._send_json({"error": "Directory not found or outside allowed roots."}, status=403)
            return

        settings = cfg.get("settings", {})
        files = list_loose_files(
            target,
            set(settings.get("ignore_extensions", [])),
            set(settings.get("ignore_names", [])),
        )
        loose_bytes = 0
        for f in files:
            try:
                loose_bytes += f.stat(follow_symlinks=False).st_size
            except OSError:
                pass

        crumbs, parent_path, root_name = self._build_breadcrumbs(target, cfg)
        subdirs = self.server.get_subfolders_cached(target, sort_by=sub_sort)
        self._send_json({
            "path": str(target),
            "name": target.name,
            "root_name": root_name,
            "parent_path": str(parent_path) if parent_path else None,
            "breadcrumbs": crumbs,
            "roots": self._build_root_options(cfg),
            "subfolders": subdirs,
            "loose_count": len(files),
            "loose_bytes": loose_bytes,
        })

    def _handle_quick_slice_plan(self, query: dict[str, list[str]]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        raw_path = query.get("path", [""])[0]
        preset = query.get("preset", ["by_image_smart"])[0]

        if not raw_path:
            self._send_json({"error": "path is required."}, status=400)
            return

        target = Path(raw_path).expanduser().resolve()
        if not target.is_dir() or not is_within_allowed_roots(target, allowed):
            self._send_json({"error": "Directory not found or outside allowed roots."}, status=403)
            return

        crumbs, _, _ = self._build_breadcrumbs(target, cfg)
        owning_root = Path(crumbs[0]["path"]) if crumbs else target
        try:
            plan = build_quick_slice_plan(
                target,
                preset,
                cfg.get("settings", {}),
                duplicates_root=owning_root,
            )
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=400)
            return

        self._send_json(plan)

    def _handle_visual_list(self, query: dict[str, list[str]]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        source_id = query.get("source_id", [""])[0]
        raw_path = query.get("path", [""])[0]
        raw_dest_root = query.get("dest_root", [""])[0]
        include_all = query.get("include_all", ["0"])[0] == "1"
        sort_by = query.get("sort", ["name"])[0]
        sub_sort = query.get("sub_sort", ["count"])[0]
        search_q = query.get("search", [""])[0].strip().lower()
        offset = max(0, int(query.get("offset", ["0"])[0] or 0))
        limit = max(1, min(int(query.get("limit", ["120"])[0] or 120), 500))

        src_cfg: dict[str, Any] | None = None
        if raw_path:
            src_path = Path(raw_path).expanduser().resolve()
            if not src_path.is_dir() or not is_within_allowed_roots(src_path, allowed):
                self._send_json({"error": "Folder not found or outside allowed roots."}, status=403)
                return
            # Match a configured visual source if one points to this path (for pinned folders & smart defaults)
            for s in cfg.get("visual_sources", []):
                if expand_path(s["source_path"]) == src_path:
                    src_cfg = s
                    break
        else:
            matches = [s for s in cfg.get("visual_sources", []) if s["id"] == source_id]
            if not matches:
                self._send_json({"error": "Visual source not found."}, status=404)
                return
            src_cfg = matches[0]
            src_path = expand_path(src_cfg["source_path"])

        crumbs, parent_path, root_name = self._build_breadcrumbs(src_path, cfg)

        # Resolve destination root
        if raw_dest_root:
            dest_root = Path(raw_dest_root).expanduser().resolve()
            if not dest_root.is_dir() or not is_within_allowed_roots(dest_root, allowed):
                self._send_json({"error": "Destination root outside allowed roots."}, status=403)
                return
        elif src_cfg and src_cfg.get("destination_root"):
            dest_root = expand_path(src_cfg["destination_root"])
        else:
            # Smart default: if this folder has its own subfolders, sort inside it; else if it has a parent in roots, use parent
            own_subs = self.server.get_subfolders_cached(src_path, sort_by="name")
            if own_subs:
                dest_root = src_path
            elif parent_path:
                dest_root = parent_path
            else:
                dest_root = src_path

        settings = cfg.get("settings", {})
        ign_ext = set(settings.get("ignore_extensions", []))
        ign_names = set(settings.get("ignore_names", []))

        files = list_loose_files(src_path, ign_ext, ign_names)
        records: list[tuple[Path, str, int, float]] = []
        for f in files:
            if search_q and search_q not in f.name.lower():
                continue
            kind = classify_media_kind(f)
            if not include_all and kind not in {"image", "video"}:
                continue
            try:
                st = f.stat(follow_symlinks=False)
                records.append((f, kind, st.st_size, st.st_mtime))
            except OSError:
                continue

        if sort_by == "newest":
            records.sort(key=lambda r: (-r[3], r[0].name.lower()))
        elif sort_by == "oldest":
            records.sort(key=lambda r: (r[3], r[0].name.lower()))
        elif sort_by == "largest":
            records.sort(key=lambda r: (-r[2], r[0].name.lower()))
        elif sort_by == "smallest":
            records.sort(key=lambda r: (r[2], r[0].name.lower()))
        else:
            records.sort(key=lambda r: r[0].name.lower())

        total_count = len(records)
        page = records[offset : offset + limit]

        items: list[dict[str, Any]] = []
        prewarm_list: list[Path] = []
        for f, kind, size, mtime in page:
            dims = None
            if kind == "image" and f.suffix.lower() != ".svg":
                dims = get_image_dimensions(f)
                prewarm_list.append(f)
            items.append({
                "path": str(f),
                "name": f.name,
                "ext": f.suffix.lower() or "(none)",
                "kind": kind,
                "size": size,
                "mtime": mtime,
                "dimensions": list(dims) if dims else None,
            })

        # Kick off multi-threaded thumbnail pre-warming for this page in the background
        if prewarm_list:
            prewarm_thumbnails(prewarm_list, size=260, cache_dir=self.server.cache_dir)

        subfolders = self.server.get_subfolders_cached(src_path, sort_by=sub_sort)
        dest_subdirs = self.server.get_subfolders_cached(dest_root, sort_by="name")
        dest_subdirs = [d for d in dest_subdirs if Path(d["path"]).resolve() != src_path]

        # Non-destructive Trash / Review folder pinned inside the owning root
        trash_name = settings.get("trash_folder", "_TrashReview")
        owning_root = Path(crumbs[0]["path"]) if crumbs else src_path
        trash_path = (owning_root / trash_name).resolve()
        trash_count = 0
        if trash_path.is_dir():
            try:
                with os.scandir(trash_path) as t_it:
                    for t_entry in t_it:
                        if not t_entry.name.startswith("."):
                            trash_count += 1
            except OSError:
                pass
        # Hide the trash folder from the regular destination list so it isn't duplicated
        dest_subdirs = [d for d in dest_subdirs if Path(d["path"]).resolve() != trash_path]

        # Pinned folders: use configured pinned_folders when destination root matches
        pinned_folders: list[str] = []
        if src_cfg and expand_path(src_cfg.get("destination_root") or src_cfg["source_path"]) == dest_root:
            pinned_folders = list(src_cfg.get("pinned_folders", []))
        if not pinned_folders:
            for s in cfg.get("visual_sources", []):
                if expand_path(s.get("destination_root") or s["source_path"]) == dest_root and s.get("pinned_folders"):
                    pinned_folders = list(s["pinned_folders"])
                    break

        self._send_json({
            "source": {
                "id": src_cfg["id"] if src_cfg else "",
                "name": src_cfg["name"] if src_cfg else src_path.name,
                "source_path": str(src_path),
                "destination_root": str(dest_root),
                "parent_path": str(parent_path) if parent_path else None,
                "root_name": root_name,
                "breadcrumbs": crumbs,
                "pinned_folders": pinned_folders,
            },
            "trash": {
                "name": trash_name,
                "path": str(trash_path),
                "count": trash_count,
                "exists": trash_path.is_dir(),
                "is_current": src_path == trash_path,
            },
            "roots": self._build_root_options(cfg),
            "subfolders": subfolders,
            "items": items,
            "total_count": total_count,
            "offset": offset,
            "limit": limit,
            "has_more": (offset + len(items)) < total_count,
            "destinations": dest_subdirs,
        })

    def _handle_visual_move(self, body: dict[str, Any]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        file_paths = body.get("files", [])
        dest_dir_raw = body.get("destination_dir", "")

        if not file_paths or not dest_dir_raw:
            self._send_json({"error": "files and destination_dir are required."}, status=400)
            return

        dest_dir = Path(dest_dir_raw).expanduser().resolve()
        if not is_within_allowed_roots(dest_dir, allowed):
            self._send_json({"error": "Destination directory outside allowed roots."}, status=403)
            return

        moves = [
            {"source": str(Path(p).expanduser()), "destination": str(dest_dir / Path(p).name)}
            for p in file_paths
        ]
        label = f"Visual Sort → {dest_dir.name} ({len(moves)} file{'s' if len(moves) != 1 else ''})"
        receipt = execute_moves(
            moves,
            label=label,
            kind="visual_sort",
            allowed_roots=allowed,
            data_dir=self.server.data_dir,
        )
        self.server.invalidate_caches()
        self._send_json(receipt)

    def _handle_visual_mkdir(self, body: dict[str, Any]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        parent_raw = body.get("parent_dir", "")
        folder_name = validate_safe_folder_name(body.get("name", ""))

        parent = Path(parent_raw).expanduser().resolve()
        if not parent.is_dir() or not is_within_allowed_roots(parent, allowed):
            self._send_json({"error": "Parent directory is invalid or outside allowed roots."}, status=403)
            return

        new_dir = (parent / folder_name).resolve()
        if not is_within_allowed_roots(new_dir, allowed):
            self._send_json({"error": "Target folder outside allowed roots."}, status=403)
            return

        new_dir.mkdir(exist_ok=True)
        self.server.invalidate_caches()
        self._send_json({"name": new_dir.name, "path": str(new_dir)})

    def _handle_audit(self, query: dict[str, list[str]]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        settings = cfg.get("settings", {})

        raw_path = query.get("path", [""])[0]
        raw_compare = query.get("compare_path", [""])[0]
        profile_id = query.get("profile", [""])[0]
        recursive = query.get("recursive", ["0"])[0] == "1"
        near_enabled = query.get("near", ["1"])[0] == "1"
        threshold = max(0, min(int(query.get("threshold", ["6"])[0] or 6), 14))
        compare_recursive = query.get("compare_recursive", ["1"])[0] == "1"

        compare_path: Path | None = None
        if raw_compare:
            compare_path = Path(raw_compare).expanduser().resolve()
            if not compare_path.is_dir() or not is_within_allowed_roots(compare_path, allowed):
                self._send_json({"error": "Compare folder not found or outside allowed roots."}, status=403)
                return

        ignored_groups = load_ignored_groups(data_dir=self.server.data_dir)

        if raw_path:
            target = Path(raw_path).expanduser().resolve()
            if not target.is_dir() or not is_within_allowed_roots(target, allowed):
                self._send_json({"error": "Folder not found or outside allowed roots."}, status=403)
                return
            crumbs, _, root_name = self._build_breadcrumbs(target, cfg)
            owning_root = Path(crumbs[0]["path"]) if crumbs else target
            dup_folder = settings.get("duplicates_folder", "_Duplicates")
            trash_folder = settings.get("trash_folder", "_TrashReview")
            label = " / ".join(c["name"] for c in crumbs)
            audit = build_folder_audit(
                target,
                settings,
                label=label,
                recursive=recursive,
                near_duplicates=near_enabled,
                max_distance=threshold,
                compare_folder=compare_path,
                compare_recursive=compare_recursive,
                cache_dir=self.server.cache_dir,
                ignored_groups=ignored_groups,
            )
            audit["duplicates_root"] = str(owning_root)
            audit["duplicates_label"] = f"{root_name}/{dup_folder}"
            audit["trash_label"] = f"{root_name}/{trash_folder}"
            self._send_json({"audits": [audit], "total_ignored_rules": len(ignored_groups)})
            return

        if profile_id and profile_id != "all":
            matches = [p for p in cfg.get("profiles", []) if p["id"] == profile_id]
            if not matches:
                self._send_json({"error": "Profile not found."}, status=404)
                return
            dup_folder = settings.get("duplicates_folder", "_Duplicates")
            trash_folder = settings.get("trash_folder", "_TrashReview")
            audit = build_profile_audit(
                matches[0],
                settings,
                recursive=recursive,
                near_duplicates=near_enabled,
                max_distance=threshold,
                compare_folder=compare_path,
                compare_recursive=compare_recursive,
                cache_dir=self.server.cache_dir,
                ignored_groups=ignored_groups,
            )
            audit["duplicates_root"] = audit["root"]
            audit["duplicates_label"] = f"{matches[0]['name']}/{dup_folder}"
            audit["trash_label"] = f"{matches[0]['name']}/{trash_folder}"
            self._send_json({"audits": [audit], "total_ignored_rules": len(ignored_groups)})
            return

        dup_folder = settings.get("duplicates_folder", "_Duplicates")
        trash_folder = settings.get("trash_folder", "_TrashReview")
        audits = []
        for p in cfg.get("profiles", []):
            a = build_profile_audit(
                p,
                settings,
                recursive=recursive,
                near_duplicates=near_enabled,
                max_distance=threshold,
                cache_dir=self.server.cache_dir,
                ignored_groups=ignored_groups,
            )
            a["duplicates_root"] = a["root"]
            a["duplicates_label"] = f"{p['name']}/{dup_folder}"
            a["trash_label"] = f"{p['name']}/{trash_folder}"
            audits.append(a)
        self._send_json({"audits": audits, "total_ignored_rules": len(ignored_groups)})

    def _handle_trash_cache_thumbs(self, body: dict[str, Any]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        file_paths = body.get("files", [])
        root_raw = body.get("root", "")
        trash_folder = cfg.get("settings", {}).get("trash_folder", "_TrashReview")

        if not file_paths or not root_raw:
            self._send_json({"error": "files and root are required."}, status=400)
            return

        root = Path(root_raw).expanduser().resolve()
        if not is_within_allowed_roots(root, allowed):
            self._send_json({"error": "Root outside allowed directories."}, status=403)
            return

        crumbs, _, root_name = self._build_breadcrumbs(root, cfg)
        owning_root = Path(crumbs[0]["path"]) if crumbs else root
        dest_dir = owning_root / trash_folder

        # Re-verify every file is genuinely a FreeDesktop cache thumbnail before moving
        from .detector import detect_cache_thumbnail
        verified_moves = []
        for p_raw in file_paths:
            p = Path(p_raw).expanduser().resolve()
            if p.is_file() and is_within_allowed_roots(p, allowed) and detect_cache_thumbnail(p) is not None:
                verified_moves.append({
                    "source": str(p),
                    "destination": str(dest_dir / p.name),
                })

        if not verified_moves:
            self._send_json({"error": "No verified cache thumbnail files found to move."}, status=400)
            return

        receipt = execute_moves(
            verified_moves,
            label=f"Move {len(verified_moves)} cache thumbnail(s) → {root_name}/{trash_folder}",
            kind="cache_thumbnails",
            allowed_roots=allowed,
            data_dir=self.server.data_dir,
        )
        self.server.invalidate_caches()
        self._send_json(receipt)

    def _handle_audit_ignore(self, body: dict[str, Any]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        files = body.get("files", [])
        label = str(body.get("label", "")).strip()
        if not isinstance(files, list) or len(files) < 2:
            self._send_json({"error": "At least two files are required."}, status=400)
            return
        record = add_ignored_group(files, allowed_roots=allowed, label=label, data_dir=self.server.data_dir)
        self._send_json({"ok": True, "ignore": record})

    def _handle_audit_unignore(self, body: dict[str, Any]) -> None:
        ignore_id = str(body.get("id", "")).strip()
        if not ignore_id:
            self._send_json({"error": "id is required."}, status=400)
            return
        removed = remove_ignored_group(ignore_id, data_dir=self.server.data_dir)
        self._send_json({"ok": True, "removed": removed, "id": ignore_id})

    def _handle_quarantine_duplicates(self, body: dict[str, Any]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        file_paths = body.get("files", [])
        profile_root_raw = body.get("root", "")
        dup_folder = cfg.get("settings", {}).get("duplicates_folder", "_Duplicates")

        if not file_paths or not profile_root_raw:
            self._send_json({"error": "files and root are required."}, status=400)
            return

        root = Path(profile_root_raw).expanduser().resolve()
        if not is_within_allowed_roots(root, allowed):
            self._send_json({"error": "Root outside allowed directories."}, status=403)
            return

        # Always consolidate duplicates into the owning top-level directory (e.g. Pictures/_Duplicates)
        crumbs, _, root_name = self._build_breadcrumbs(root, cfg)
        owning_root = Path(crumbs[0]["path"]) if crumbs else root
        dest_dir = owning_root / dup_folder
        moves = [
            {"source": str(Path(p).expanduser()), "destination": str(dest_dir / Path(p).name)}
            for p in file_paths
        ]
        receipt = execute_moves(
            moves,
            label=f"Move {len(moves)} duplicate copy(ies) → {root_name}/{dup_folder}",
            kind="duplicates",
            allowed_roots=allowed,
            data_dir=self.server.data_dir,
        )
        self.server.invalidate_caches()
        self._send_json(receipt)

    def _handle_rename_ext(self, body: dict[str, Any]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        src_raw = body.get("path", "")
        ext = body.get("ext", "").strip()

        if not src_raw or not ext or not ext.startswith(".") or "/" in ext or "\\" in ext:
            self._send_json({"error": "Valid file path and extension (e.g. '.png') required."}, status=400)
            return

        src = Path(src_raw).expanduser().resolve()
        if not src.is_file() or not is_within_allowed_roots(src, allowed):
            self._send_json({"error": "File not found or outside allowed roots."}, status=403)
            return

        dest = src.with_name(src.name + ext)
        receipt = execute_moves(
            [{"source": str(src), "destination": str(dest)}],
            label=f"Add extension: {src.name} → {dest.name}",
            kind="rename_ext",
            allowed_roots=allowed,
            data_dir=self.server.data_dir,
        )
        self.server.invalidate_caches()
        self._send_json(receipt)

    def _handle_rename(self, body: dict[str, Any]) -> None:
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        src_raw = str(body.get("path", "")).strip()
        raw_new_name = str(body.get("new_name", "")).strip()

        if not src_raw or not raw_new_name:
            self._send_json({"error": "path and new_name are required."}, status=400)
            return

        new_name = validate_safe_folder_name(raw_new_name)
        src = Path(src_raw).expanduser().resolve()
        if src.is_symlink() or not src.is_file() or not is_within_allowed_roots(src, allowed):
            self._send_json({"error": "File not found or outside allowed roots."}, status=403)
            return

        # Auto-preserve existing file extension if user only typed a new stem
        if src.suffix and Path(new_name).suffix == "":
            new_name = new_name + src.suffix

        dest = src.with_name(new_name)
        if dest == src:
            self._send_json({
                "ok": True,
                "unchanged": True,
                "old_path": str(src),
                "path": str(src),
                "name": src.name,
            })
            return

        if dest.exists():
            self._send_json({"error": f"A file named '{new_name}' already exists in this folder."}, status=409)
            return

        receipt = execute_moves(
            [{"source": str(src), "destination": str(dest)}],
            label=f"Rename: {src.name} → {dest.name}",
            kind="rename",
            allowed_roots=allowed,
            data_dir=self.server.data_dir,
        )
        self.server.invalidate_caches()
        if receipt["move_count"] != 1:
            msg = receipt["errors"][0]["error"] if receipt["errors"] else "Rename failed."
            self._send_json({"error": msg}, status=400)
            return

        final_path = Path(receipt["moves"][0]["destination"])
        self._send_json({
            "ok": True,
            "unchanged": False,
            "old_path": str(src),
            "path": str(final_path),
            "name": final_path.name,
            "run_id": receipt["run_id"],
        })

    def _handle_config_toggle(self, body: dict[str, Any]) -> None:
        profile_id = body.get("profile_id", "")
        rule_id = body.get("rule_id")
        enabled = bool(body.get("enabled", True))

        with self.server.config_lock:
            cfg = self.server.config
            for profile in cfg.get("profiles", []):
                if profile["id"] != profile_id:
                    continue
                if rule_id is None:
                    profile["enabled"] = enabled
                else:
                    for rule in profile.get("rules", []):
                        if rule["id"] == rule_id:
                            rule["enabled"] = enabled
                            break
                save_config(cfg, self.server.resolved_config_path)
                self._send_json({"ok": True, "profile_id": profile_id, "rule_id": rule_id, "enabled": enabled})
                return

        self._send_json({"error": "Profile not found."}, status=404)

    def _handle_thumb(self, query: dict[str, list[str]]) -> None:
        raw_path = query.get("path", [""])[0]
        size = int(query.get("size", ["360"])[0])
        if not raw_path:
            self._send_json({"error": "path is required."}, status=400)
            return
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        target = Path(raw_path).expanduser().resolve()
        if not is_within_allowed_roots(target, allowed):
            self._send_json({"error": "Forbidden path."}, status=403)
            return

        thumb_path, mime = get_or_create_thumbnail(target, size=size, cache_dir=self.server.cache_dir)
        if not thumb_path:
            self._send_json({"error": "Thumbnail unavailable."}, status=404)
            return
        self._send_file(thumb_path, content_type=mime, cache_control="private, max-age=3600")

    def _handle_media(self, query: dict[str, list[str]]) -> None:
        raw_path = query.get("path", [""])[0]
        if not raw_path:
            self._send_json({"error": "path is required."}, status=400)
            return
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        target = Path(raw_path).expanduser().resolve()
        if not target.is_file() or not is_within_allowed_roots(target, allowed):
            self._send_json({"error": "Forbidden or missing file."}, status=403)
            return

        ctype = mimetypes.guess_type(str(target))[0]
        if not ctype:
            detected = detect_magic_type(target)
            ext = detected.get("suggested_ext", "")
            if ext:
                ctype = mimetypes.guess_type("file" + ext)[0]
        self._send_file(target, content_type=ctype or "application/octet-stream", cache_control="private, max-age=600")
