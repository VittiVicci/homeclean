"""File inspection: magic-byte type detection, image dimensions, and duplicate hashing."""

from __future__ import annotations

import hashlib
import os
import struct
from collections import defaultdict
from pathlib import Path
from typing import Any

try:
    from PIL import Image, ImageOps
    HAS_PILLOW = True
except ImportError:
    HAS_PILLOW = False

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


def find_exact_duplicates(files: list[Path]) -> list[dict[str, Any]]:
    """Find groups of byte-identical files using fast size bucketing + partial hash + full SHA-256."""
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
        by_full: dict[str, list[Path]] = defaultdict(list)
        for f in candidates:
            try:
                by_full[sha256_file(f)].append(f)
            except OSError:
                continue

        for digest, dupes in by_full.items():
            if len(dupes) < 2:
                continue
            # Sort so the "original" (shortest name, oldest mtime) comes first
            dupes.sort(key=lambda p: (len(p.name), p.stat().st_mtime, p.name.lower()))
            items = []
            for idx, p in enumerate(dupes):
                st = p.stat(follow_symlinks=False)
                ext = p.suffix.lower()
                dims = get_image_dimensions(p) if ext in IMAGE_EXTENSIONS else None
                items.append({
                    "path": str(p),
                    "name": p.name,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                    "is_image": ext in IMAGE_EXTENSIONS,
                    "dimensions": list(dims) if dims else None,
                    "keep_suggested": idx == 0,
                })
            groups.append({
                "hash": digest[:16],
                "size": size,
                "wasted_bytes": size * (len(items) - 1),
                "files": items,
            })

    groups.sort(key=lambda g: g["wasted_bytes"], reverse=True)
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
