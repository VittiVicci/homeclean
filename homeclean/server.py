"""Local-only HTTP server and JSON API for the homeclean dashboard."""

from __future__ import annotations

import json
import mimetypes
import os
import threading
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
from .planner import (
    build_overview,
    build_profile_audit,
    build_profile_plan,
    list_loose_files,
    list_subfolders,
)
from .thumbs import get_or_create_thumbnail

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

    def reload_config(self) -> dict[str, Any]:
        with self.config_lock:
            self.config, self.resolved_config_path = load_config(self.config_path)
            return self.config

    def get_config(self) -> dict[str, Any]:
        with self.config_lock:
            return self.config


class HomecleanHandler(BaseHTTPRequestHandler):
    server: HomecleanServer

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
            elif route == "/api/audit":
                self._handle_audit(query)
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
            elif route == "/api/audit/rename-ext":
                self._handle_rename_ext(body)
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
        self._send_json(receipt)

    def _handle_undo(self, body: dict[str, Any]) -> None:
        run_id = body.get("run_id", "")
        if not run_id:
            self._send_json({"error": "run_id is required."}, status=400)
            return
        cfg = self.server.get_config()
        allowed = get_allowed_roots(cfg)
        result = undo_run(run_id, allowed_roots=allowed, data_dir=self.server.data_dir)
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

    def _handle_visual_list(self, query: dict[str, list[str]]) -> None:
        cfg = self.server.get_config()
        source_id = query.get("source_id", [""])[0]
        include_all = query.get("include_all", ["0"])[0] == "1"

        matches = [s for s in cfg.get("visual_sources", []) if s["id"] == source_id]
        if not matches:
            self._send_json({"error": "Visual source not found."}, status=404)
            return

        src_cfg = matches[0]
        src_path = expand_path(src_cfg["source_path"])
        dest_root = expand_path(src_cfg.get("destination_root") or src_cfg["source_path"])
        settings = cfg.get("settings", {})
        ign_ext = set(settings.get("ignore_extensions", []))
        ign_names = set(settings.get("ignore_names", []))

        files = list_loose_files(src_path, ign_ext, ign_names)
        items: list[dict[str, Any]] = []
        for f in files:
            kind = classify_media_kind(f)
            if not include_all and kind not in {"image", "video"}:
                continue
            st = f.stat(follow_symlinks=False)
            dims = None
            if kind == "image" and f.suffix.lower() != ".svg":
                dims = get_image_dimensions(f)
            items.append({
                "path": str(f),
                "name": f.name,
                "ext": f.suffix.lower() or "(none)",
                "kind": kind,
                "size": st.st_size,
                "mtime": st.st_mtime,
                "dimensions": list(dims) if dims else None,
            })

        # Sort newest first or alphabetically; default alphabetical for predictable triage
        subdirs = list_subfolders(dest_root)
        # Don't offer the source folder itself as a destination when sorting inside it
        subdirs = [d for d in subdirs if Path(d["path"]).resolve() != src_path]

        self._send_json({
            "source": {
                "id": src_cfg["id"],
                "name": src_cfg["name"],
                "source_path": str(src_path),
                "destination_root": str(dest_root),
                "pinned_folders": src_cfg.get("pinned_folders", []),
            },
            "items": items,
            "destinations": subdirs,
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
        self._send_json({"name": new_dir.name, "path": str(new_dir)})

    def _handle_audit(self, query: dict[str, list[str]]) -> None:
        cfg = self.server.get_config()
        settings = cfg.get("settings", {})
        profile_id = query.get("profile", [""])[0]

        if profile_id and profile_id != "all":
            matches = [p for p in cfg.get("profiles", []) if p["id"] == profile_id]
            if not matches:
                self._send_json({"error": "Profile not found."}, status=404)
                return
            self._send_json({"audits": [build_profile_audit(matches[0], settings)]})
            return

        audits = [build_profile_audit(p, settings) for p in cfg.get("profiles", [])]
        self._send_json({"audits": audits})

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

        dest_dir = root / dup_folder
        moves = [
            {"source": str(Path(p).expanduser()), "destination": str(dest_dir / Path(p).name)}
            for p in file_paths
        ]
        receipt = execute_moves(
            moves,
            label=f"Move {len(moves)} duplicate copy(ies) → {dup_folder}",
            kind="duplicates",
            allowed_roots=allowed,
            data_dir=self.server.data_dir,
        )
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
        self._send_json(receipt)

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
