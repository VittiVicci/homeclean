"""File inspection: magic-byte type detection, image dimensions, and duplicate hashing."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import threading
from collections import defaultdict
from pathlib import Path
from typing import Any

from .config import DEFAULT_CACHE_DIR, is_hidden_name

try:
    from PIL import Image, ImageOps
    HAS_PILLOW = True
except ImportError:
    HAS_PILLOW = False

_DHASH_CACHE_LOCK = threading.Lock()

IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".ico",
    ".tif", ".tiff", ".heic", ".heif", ".avif", ".svg",
}
VIDEO_EXTENSIONS = {
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".mpeg", ".mpg",
}
AUDIO_EXTENSIONS = {
    ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus", ".wma",
}


def detect_magic_type(path: Path) -> dict[str, str]:
    """Inspect leading bytes of a file to identify its real format without trusting its extension."""
    try:
        with path.open("rb") as fh:
            head = fh.read(512)
    except OSError:
        return {"kind": "unreadable", "label": "Unreadable file", "suggested_ext": ""}

    if not head:
        return {"kind": "empty", "label": "Empty file (0 bytes)", "suggested_ext": ""}

    # Raster images
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return {"kind": "image", "label": "PNG image", "suggested_ext": ".png"}
    if head.startswith(b"\xff\xd8\xff"):
        return {"kind": "image", "label": "JPEG image", "suggested_ext": ".jpg"}
    if head.startswith((b"GIF87a", b"GIF89a")):
        return {"kind": "image", "label": "GIF image", "suggested_ext": ".gif"}
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return {"kind": "image", "label": "WebP image", "suggested_ext": ".webp"}
    if head.startswith(b"BM"):
        return {"kind": "image", "label": "BMP image", "suggested_ext": ".bmp"}
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return {"kind": "image", "label": "TIFF image", "suggested_ext": ".tiff"}
    if head.startswith(b"\x00\x00\x01\x00"):
        return {"kind": "image", "label": "ICO icon", "suggested_ext": ".ico"}

    # Design formats
    if head.startswith(b"8BPS"):
        return {"kind": "design", "label": "Photoshop PSD", "suggested_ext": ".psd"}
    if head.startswith(b"gimp xcf "):
        return {"kind": "design", "label": "GIMP XCF image", "suggested_ext": ".xcf"}
    if len(head) >= 24 and head[20:24] == b"GPAT":
        return {"kind": "design", "label": "GIMP pattern", "suggested_ext": ".pat"}

    # Documents & archives
    if head.startswith(b"%PDF-"):
        return {"kind": "document", "label": "PDF document", "suggested_ext": ".pdf"}
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return {"kind": "archive", "label": "ZIP archive (or Office/JAR)", "suggested_ext": ".zip"}
    if head.startswith(b"\x1f\x8b"):
        return {"kind": "archive", "label": "GZIP archive", "suggested_ext": ".gz"}
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return {"kind": "archive", "label": "7-Zip archive", "suggested_ext": ".7z"}
    if head.startswith(b"Rar!\x1a\x07"):
        return {"kind": "archive", "label": "RAR archive", "suggested_ext": ".rar"}
    if head.startswith(b"!<arch>\ndebian-binary"):
        return {"kind": "installer", "label": "Debian package", "suggested_ext": ".deb"}
    if head.startswith(b"\x7fELF"):
        return {"kind": "executable", "label": "Linux binary (ELF)", "suggested_ext": ""}

    # Video & Audio
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in {b"avif", b"avis"}:
            return {"kind": "image", "label": "AVIF image", "suggested_ext": ".avif"}
        if brand in {b"heic", b"heix", b"mif1"}:
            return {"kind": "image", "label": "HEIC image", "suggested_ext": ".heic"}
        if brand in {b"M4A ", b"M4B "}:
            return {"kind": "audio", "label": "M4A audio", "suggested_ext": ".m4a"}
        return {"kind": "video", "label": "MP4/MOV video", "suggested_ext": ".mp4"}
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        if b"webm" in head[:64].lower():
            return {"kind": "video", "label": "WebM video", "suggested_ext": ".webm"}
        return {"kind": "video", "label": "Matroska MKV video", "suggested_ext": ".mkv"}
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return {"kind": "audio", "label": "WAV audio", "suggested_ext": ".wav"}
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return {"kind": "audio", "label": "MP3 audio", "suggested_ext": ".mp3"}
    if head.startswith(b"fLaC"):
        return {"kind": "audio", "label": "FLAC audio", "suggested_ext": ".flac"}
    if head.startswith(b"OggS"):
        return {"kind": "audio", "label": "OGG audio", "suggested_ext": ".ogg"}

    # Text-based detection (SVG, HTML, JSON, Shell, Plain text)
    stripped = head.lstrip()
    low = stripped.lower()
    if b"<svg" in low[:256]:
        return {"kind": "image", "label": "SVG vector image", "suggested_ext": ".svg"}
    if low.startswith((b"<!doctype html", b"<html")):
        return {"kind": "code", "label": "HTML document", "suggested_ext": ".html"}
    if low.startswith(b"<?xml"):
        return {"kind": "code", "label": "XML document", "suggested_ext": ".xml"}
    if stripped.startswith(b"#!"):
        first_line = stripped.splitlines()[0].lower()
        if b"python" in first_line:
            return {"kind": "code", "label": "Python script", "suggested_ext": ".py"}
        return {"kind": "code", "label": "Shell script", "suggested_ext": ".sh"}
    if stripped.startswith((b"{", b"[")):
        try:
            text_sample = head.decode("utf-8")
            if '"' in text_sample or ":" in text_sample:
                return {"kind": "code", "label": "JSON / structured text", "suggested_ext": ".json"}
        except UnicodeDecodeError:
            pass

    # Generic UTF-8 plain text check
    if b"\x00" not in head:
        try:
            head.decode("utf-8")
            return {"kind": "text", "label": "Plain text file", "suggested_ext": ".txt"}
        except UnicodeDecodeError:
            pass

    return {"kind": "binary", "label": "Binary file (unknown)", "suggested_ext": ""}


_HEX32_CHARS = set("0123456789abcdef")


def detect_cache_thumbnail(path: Path) -> dict[str, Any] | None:
    """Identify genuine FreeDesktop/GNOME cache thumbnails via strict PNG metadata & naming checks.

    Requires: .png extension, 32-char lowercase hex MD5 filename, header dimensions <= 512px,
    and an embedded 'Thumb::URI' PNG tEXt tag (written exclusively by thumbnail factories).
    """
    if path.suffix.lower() != ".png":
        return None
    stem = path.stem
    if len(stem) != 32 or not all(c in _HEX32_CHARS for c in stem):
        return None
    if not HAS_PILLOW:
        return None
    try:
        with Image.open(path) as img:
            w, h = img.size
            if max(w, h) > 512:
                return None
            info = img.info or {}
            thumb_uri = info.get("Thumb::URI")
            if not isinstance(thumb_uri, str) or not thumb_uri:
                return None
            return {
                "uri": thumb_uri,
                "software": str(info.get("Software", "")),
                "dimensions": [int(w), int(h)],
            }
    except Exception:
        return None


def get_image_meta(path: Path) -> dict[str, Any]:
    """Read image dimensions, camera EXIF flag, and EXIF date from headers without decoding pixels."""
    info: dict[str, Any] = {"dimensions": None, "has_camera_exif": False, "exif_date": None}
    if HAS_PILLOW:
        try:
            with Image.open(path) as img:
                w, h = img.size
                try:
                    exif = img.getexif()
                    if exif:
                        if exif.get(274) in {5, 6, 7, 8}:
                            w, h = h, w
                        if exif.get(271) or exif.get(272):  # Make or Model
                            info["has_camera_exif"] = True
                        raw_date = exif.get(36867) or exif.get(306)  # DateTimeOriginal / DateTime
                        if isinstance(raw_date, str) and len(raw_date) >= 10:
                            info["exif_date"] = raw_date[:10]  # "YYYY:MM:DD"
                except Exception:
                    pass
                info["dimensions"] = (int(w), int(h))
                return info
        except Exception:
            pass

    dims = get_image_dimensions(path)
    info["dimensions"] = dims
    return info


def get_image_dimensions(path: Path) -> tuple[int, int] | None:
    """Return (width, height) from image headers without decoding pixel data."""
    if HAS_PILLOW:
        try:
            with Image.open(path) as img:
                w, h = img.size
                try:
                    exif = img.getexif()
                    if exif and exif.get(274) in {5, 6, 7, 8}:
                        w, h = h, w
                except Exception:
                    pass
                return int(w), int(h)
        except Exception:
            pass

    # Lightweight pure-Python fallback for PNG/GIF
    try:
        with path.open("rb") as fh:
            head = fh.read(32)
        if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
            w, h = struct.unpack(">II", head[16:24])
            return int(w), int(h)
        if head.startswith((b"GIF87a", b"GIF89a")) and len(head) >= 10:
            w, h = struct.unpack("<HH", head[6:10])
            return int(w), int(h)
    except OSError:
        pass
    return None


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def find_exact_duplicates(
    files: list[Path],
    *,
    base_root: Path | None = None,
    side_map: dict[Path, str] | None = None,
) -> list[dict[str, Any]]:
    """Find groups of byte-identical files using fast size bucketing + partial hash + full SHA-256.

    When side_map is provided (mapping file Path -> 'source' | 'compare'), only groups that contain
    at least one file from both sides are returned, and 'compare' (library) files are preferred to keep.
    """
    by_size: dict[int, list[Path]] = defaultdict(list)
    for f in files:
        try:
            st = f.stat(follow_symlinks=False)
            if st.st_size > 0:
                by_size[st.st_size].append(f)
        except OSError:
            continue

    # Quick first-64KB pre-hash for same-size candidates
    by_partial: dict[tuple[int, str], list[Path]] = defaultdict(list)
    for size, candidates in by_size.items():
        if len(candidates) < 2:
            continue
        if side_map is not None:
            sides = {side_map.get(c, "source") for c in candidates}
            if len(sides) < 2:
                continue
        for f in candidates:
            try:
                with f.open("rb") as fh:
                    sample = fh.read(65536)
                ph = hashlib.sha256(sample).hexdigest()
                by_partial[(size, ph)].append(f)
            except OSError:
                continue

    groups: list[dict[str, Any]] = []
    for (size, _), candidates in by_partial.items():
        if len(candidates) < 2:
            continue
        if side_map is not None:
            sides = {side_map.get(c, "source") for c in candidates}
            if len(sides) < 2:
                continue
        by_full: dict[str, list[Path]] = defaultdict(list)
        for f in candidates:
            try:
                by_full[sha256_file(f)].append(f)
            except OSError:
                continue

        for digest, dupes in by_full.items():
            if len(dupes) < 2:
                continue
            if side_map is not None:
                sides = {side_map.get(c, "source") for c in dupes}
                if len(sides) < 2:
                    continue
                # In cross-folder compare mode, keep 'compare' (reference library) copies first
                dupes.sort(key=lambda p: (0 if side_map.get(p) == "compare" else 1, len(p.name), p.stat().st_mtime, p.name.lower()))
            else:
                dupes.sort(key=lambda p: (len(p.name), p.stat().st_mtime, p.name.lower()))

            items = []
            for idx, p in enumerate(dupes):
                st = p.stat(follow_symlinks=False)
                ext = p.suffix.lower()
                dims = get_image_dimensions(p) if ext in IMAGE_EXTENSIONS and ext != ".svg" else None
                rel_path = _rel_display(p, base_root)
                side = side_map.get(p, "source") if side_map else "source"
                if side_map is not None:
                    keep = side == "compare"
                else:
                    keep = idx == 0
                items.append({
                    "path": str(p),
                    "name": p.name,
                    "rel_path": rel_path,
                    "side": side,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                    "is_image": ext in IMAGE_EXTENSIONS,
                    "dimensions": list(dims) if dims else None,
                    "keep_suggested": keep,
                })
            groups.append({
                "hash": digest[:16],
                "size": size,
                "wasted_bytes": size * max(1, sum(1 for it in items if not it["keep_suggested"])),
                "files": items,
            })

    groups.sort(key=lambda g: g["wasted_bytes"], reverse=True)
    return groups


def _rel_display(path: Path, base_root: Path | None) -> str:
    if base_root is not None:
        try:
            rel = path.relative_to(base_root)
            return str(rel)
        except ValueError:
            pass
    return f"{path.parent.name}/{path.name}"


def _load_dhash_cache(cache_dir: Path | None = None) -> tuple[dict[str, list[Any]], Path]:
    c_dir = (cache_dir or DEFAULT_CACHE_DIR)
    c_dir.mkdir(parents=True, exist_ok=True)
    cache_file = c_dir / "dhash_cache_v2.json"
    if cache_file.is_file():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data, cache_file
        except (OSError, json.JSONDecodeError):
            pass
    return {}, cache_file


def _save_dhash_cache(cache: dict[str, list[Any]], cache_file: Path) -> None:
    try:
        if len(cache) > 40000:
            cache = dict(list(cache.items())[-30000:])
        tmp = cache_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache), encoding="utf-8")
        os.replace(tmp, cache_file)
    except OSError:
        pass


def _rgb_mad(a: bytes, b: bytes) -> float:
    """Mean absolute per-channel difference (0..255) between two equal-length RGB byte buffers."""
    if not a or len(a) != len(b):
        return 255.0
    total = 0
    for x, y in zip(a, b):
        total += x - y if x >= y else y - x
    return total / len(a)


def compute_visual_fingerprint(path: Path) -> tuple[int, int, int, bytes, bytes] | None:
    """Compute alpha-safe 64-bit dHash, dimensions, 16x16 global RGB, and 12x12 center-crop RGB."""
    if not HAS_PILLOW:
        return None
    try:
        with Image.open(path) as img:
            w, h = img.size
            orientation = None
            try:
                exif = img.getexif()
                if exif:
                    orientation = exif.get(274)
                    if orientation in {5, 6, 7, 8}:
                        w, h = h, w
            except Exception:
                pass

            if img.format == "JPEG":
                img.draft("RGB", (96, 96))

            # Resize early to a compact working copy (fast & low memory), then composite alpha onto neutral gray
            work = img.copy()
            work.thumbnail((96, 96), Image.Resampling.BILINEAR)
            if work.mode in ("RGBA", "LA", "P") or "transparency" in work.info:
                rgba = work.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (128, 128, 128))
                bg.paste(rgba, mask=rgba.split()[3])
                work = bg
            elif work.mode != "RGB":
                work = work.convert("RGB")

            if orientation in {2, 3, 4, 5, 6, 7, 8}:
                ops = {
                    2: Image.Transpose.FLIP_LEFT_RIGHT,
                    3: Image.Transpose.ROTATE_180,
                    4: Image.Transpose.FLIP_TOP_BOTTOM,
                    5: Image.Transpose.TRANSPOSE,
                    6: Image.Transpose.ROTATE_270,
                    7: Image.Transpose.TRANSVERSE,
                    8: Image.Transpose.ROTATE_90,
                }
                op = ops.get(orientation)
                if op is not None:
                    work = work.transpose(op)

            # 1. Global 64-bit dHash (9x8 grayscale)
            gray_small = work.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
            pixels = list(gray_small.getdata())
            bits = 0
            for row in range(8):
                row_start = row * 9
                for col in range(8):
                    bits = (bits << 1) | (1 if pixels[row_start + col] > pixels[row_start + col + 1] else 0)

            # 2. Global 16x16 RGB color thumbnail (768 bytes)
            rgb16 = work.resize((16, 16), Image.Resampling.BILINEAR).tobytes()

            # 3. Center 56% crop 12x12 RGB thumbnail (catches different front graphics on identical mockups)
            ww, wh = work.size
            x0, y0 = int(ww * 0.22), int(wh * 0.22)
            x1, y1 = max(x0 + 1, int(ww * 0.78)), max(y0 + 1, int(wh * 0.78))
            center12 = work.crop((x0, y0, x1, y1)).resize((12, 12), Image.Resampling.BILINEAR).tobytes()

            return bits, int(w), int(h), rgb16, center12
    except Exception:
        return None


def compute_dhash(path: Path) -> tuple[int, int, int] | None:
    """Backwards-compatible wrapper returning (dhash, width, height)."""
    fp = compute_visual_fingerprint(path)
    if fp is None:
        return None
    return fp[0], fp[1], fp[2]


def find_visual_near_duplicates(
    files: list[Path],
    *,
    max_distance: int = 6,
    exclude_paths: set[str] | None = None,
    base_root: Path | None = None,
    side_map: dict[Path, str] | None = None,
    cache_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Find visually similar images via 64-bit dHash + global & center RGB verification (no transitive chaining)."""
    if not HAS_PILLOW:
        return []

    max_distance = max(0, min(int(max_distance), 14))
    max_global_mad = 3.5 + max_distance * 1.5   # Strict(3)=8.0, Balanced(6)=12.5, Loose(9)=17.0
    max_center_mad = 5.0 + max_distance * 1.85  # Strict(3)=10.55, Balanced(6)=16.1, Loose(9)=21.65
    skip_set = exclude_paths or set()

    img_files = [
        f for f in files
        if f.suffix.lower() in IMAGE_EXTENSIONS
        and f.suffix.lower() != ".svg"
        and str(f) not in skip_set
    ]
    if len(img_files) < 2:
        return []

    with _DHASH_CACHE_LOCK:
        cache, cache_file = _load_dhash_cache(cache_dir)

    dirty = False
    entries: list[dict[str, Any]] = []
    for f in img_files:
        try:
            st = f.stat(follow_symlinks=False)
        except OSError:
            continue
        cache_key = f"{f}:{st.st_mtime_ns}:{st.st_size}"
        cached = cache.get(cache_key)
        if cached and len(cached) == 5:
            dhash, w, h = int(cached[0]), int(cached[1]), int(cached[2])
            rgb16 = base64.b64decode(cached[3])
            center12 = base64.b64decode(cached[4])
        else:
            res = compute_visual_fingerprint(f)
            if res is None:
                continue
            dhash, w, h, rgb16, center12 = res
            cache[cache_key] = [
                dhash,
                w,
                h,
                base64.b64encode(rgb16).decode("ascii"),
                base64.b64encode(center12).decode("ascii"),
            ]
            dirty = True

        entries.append({
            "path": f,
            "dhash": dhash,
            "w": w,
            "h": h,
            "rgb16": rgb16,
            "center12": center12,
            "pixels": w * h,
            "aspect": w / max(h, 1),
            "size": st.st_size,
            "mtime": st.st_mtime,
            "side": side_map.get(f, "source") if side_map else "source",
        })

    if dirty:
        with _DHASH_CACHE_LOCK:
            _save_dhash_cache(cache, cache_file)

    n = len(entries)
    if n < 2:
        return []

    # Stage 1: fast candidate indexing via 8x8-bit dHash bands (guarantees all pairs with dist <= 7)
    candidate_pairs: set[tuple[int, int]] = set()
    if max_distance <= 7:
        bands: list[dict[int, list[int]]] = [defaultdict(list) for _ in range(8)]
        for idx, e in enumerate(entries):
            dh = e["dhash"]
            for b in range(8):
                chunk = (dh >> (b * 8)) & 0xFF
                bands[b][chunk].append(idx)
        for b in range(8):
            for bucket in bands[b].values():
                if len(bucket) < 2 or len(bucket) > 500:
                    continue
                for i in range(len(bucket)):
                    a = bucket[i]
                    for j in range(i + 1, len(bucket)):
                        c = bucket[j]
                        pair = (a, c) if a < c else (c, a)
                        candidate_pairs.add(pair)
    else:
        limit_n = min(n, 1500)
        for i in range(limit_n):
            for j in range(i + 1, limit_n):
                candidate_pairs.add((i, j))

    # Stage 2: verify candidates with aspect ratio, dHash, global RGB color MAD, and center-crop RGB MAD
    adj: dict[int, list[tuple[int, int, float]]] = defaultdict(list)
    for i, j in candidate_pairs:
        ea, eb = entries[i], entries[j]
        if side_map is not None and ea["side"] == eb["side"]:
            continue
        aspect_ratio = max(ea["aspect"], eb["aspect"]) / max(min(ea["aspect"], eb["aspect"]), 0.01)
        if aspect_ratio > 1.35:
            continue
        dist = (ea["dhash"] ^ eb["dhash"]).bit_count()
        if dist > max_distance:
            continue
        g_mad = _rgb_mad(ea["rgb16"], eb["rgb16"])
        if g_mad > max_global_mad:
            continue
        c_mad = _rgb_mad(ea["center12"], eb["center12"])
        if c_mad > max_center_mad:
            continue

        # Combined visual similarity score (0..100)
        dhash_sim = 1.0 - (dist / 64.0)
        color_sim = max(0.0, 1.0 - (max(g_mad, c_mad) / 255.0))
        sim_score = min(dhash_sim, color_sim)
        adj[i].append((j, dist, sim_score))
        adj[j].append((i, dist, sim_score))

    # Stage 3: non-chaining leader clustering (prevents A~B~C~D... mega-clusters)
    if side_map is not None:
        order = sorted(
            adj.keys(),
            key=lambda m: (0 if entries[m]["side"] == "compare" else 1, -entries[m]["pixels"], -entries[m]["size"]),
        )
    else:
        order = sorted(
            adj.keys(),
            key=lambda m: (-entries[m]["pixels"], -entries[m]["size"], len(entries[m]["path"].name)),
        )

    assigned: set[int] = set()
    groups: list[dict[str, Any]] = []

    for leader in order:
        if leader in assigned:
            continue
        direct_neighbors = [
            (nbr, dist, sim)
            for (nbr, dist, sim) in adj[leader]
            if nbr not in assigned
        ]
        if not direct_neighbors:
            continue

        members = [leader] + [nbr for (nbr, _, _) in direct_neighbors]
        if side_map is not None:
            sides = {entries[m]["side"] for m in members}
            if len(sides) < 2:
                continue

        for m in members:
            assigned.add(m)

        best_sim = max(sim for (_, _, sim) in direct_neighbors)
        min_dist = min(dist for (_, dist, _) in direct_neighbors)
        similarity_pct = min(99, max(1, round(best_sim * 100))) if min_dist > 0 or best_sim < 0.995 else 100

        if side_map is not None:
            members.sort(key=lambda m: (0 if entries[m]["side"] == "compare" else 1, -entries[m]["pixels"], -entries[m]["size"]))
        else:
            members.sort(key=lambda m: (-entries[m]["pixels"], -entries[m]["size"], len(entries[m]["path"].name)))

        group_files = []
        for rank, m in enumerate(members):
            e = entries[m]
            keep = (e["side"] == "compare") if side_map is not None else (rank == 0)
            group_files.append({
                "path": str(e["path"]),
                "name": e["path"].name,
                "rel_path": _rel_display(e["path"], base_root),
                "side": e["side"],
                "size": e["size"],
                "mtime": e["mtime"],
                "is_image": True,
                "dimensions": [e["w"], e["h"]],
                "keep_suggested": keep,
            })

        wasted = sum(it["size"] for it in group_files if not it["keep_suggested"])
        groups.append({
            "similarity_pct": similarity_pct,
            "distance": min_dist,
            "wasted_bytes": wasted,
            "files": group_files,
        })

    groups.sort(key=lambda g: (-g["similarity_pct"], -g["wasted_bytes"]))
    return groups


def classify_media_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    if not ext:
        detected = detect_magic_type(path)
        if detected["kind"] in {"image", "video", "audio"}:
            return detected["kind"]
    return "other"
