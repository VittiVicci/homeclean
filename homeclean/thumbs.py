"""Fast on-demand cached thumbnail generation with libjpeg draft scaling & background pre-warming."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .config import ensure_dirs
from .detector import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, detect_magic_type

try:
    from PIL import Image
    HAS_PILLOW = True
except ImportError:
    HAS_PILLOW = False

FFMPEG_BIN = shutil.which("ffmpeg")

# Bounded worker pool for background pre-warming (Pillow C codecs release the GIL)
_PREWARM_POOL = ThreadPoolExecutor(
    max_workers=min(4, max(2, (os.cpu_count() or 2) // 2)),
    thread_name_prefix="hc-thumb",
)
_IN_FLIGHT_LOCK = threading.Lock()
_IN_FLIGHT: set[str] = set()


def _thumb_cache_path(source: Path, size: int, cache_dir: Path | None = None) -> Path:
    _, c_dir = ensure_dirs(cache_dir=cache_dir)
    st = source.stat(follow_symlinks=False)
    key = f"{source}:{st.st_mtime_ns}:{st.st_size}:{size}".encode("utf-8")
    digest = hashlib.sha256(key).hexdigest()[:24]
    return c_dir / f"{digest}.jpg"


def _apply_exif_orientation(img: "Image.Image", orientation: int | None) -> "Image.Image":
    if not orientation or orientation == 1:
        return img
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
    return img.transpose(op) if op is not None else img


def get_or_create_thumbnail(
    source: Path,
    size: int = 260,
    cache_dir: Path | None = None,
) -> tuple[Path | None, str]:
    """Return (path_to_image_file, mime_type) for a thumbnail, or (None, '') if unsupported."""
    if not source.is_file() or source.is_symlink():
        return None, ""

    ext = source.suffix.lower()
    if ext == ".svg":
        return source, "image/svg+xml"

    kind = ""
    if ext in IMAGE_EXTENSIONS:
        kind = "image"
    elif ext in VIDEO_EXTENSIONS:
        kind = "video"
    elif not ext:
        detected = detect_magic_type(source)
        if detected["suggested_ext"] == ".svg":
            return source, "image/svg+xml"
        kind = detected["kind"]

    if kind not in {"image", "video"}:
        return None, ""

    size = max(120, min(int(size), 800))
    try:
        cached = _thumb_cache_path(source, size, cache_dir=cache_dir)
    except OSError:
        return None, ""

    if cached.is_file():
        return cached, "image/jpeg"

    tmp = cached.with_name(f"{cached.stem}.{threading.get_ident()}.tmp.jpg")

    if kind == "image":
        if not HAS_PILLOW:
            mime = {
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".png": "image/png",
                ".gif": "image/gif",
                ".webp": "image/webp",
            }.get(ext, "application/octet-stream")
            return source, mime
        try:
            with Image.open(source) as img:
                orientation = None
                try:
                    exif = img.getexif()
                    if exif:
                        orientation = exif.get(274)
                except Exception:
                    pass

                # Fast C-level 1/2, 1/4, or 1/8 DCT downscale for JPEGs before full decode
                if img.format == "JPEG":
                    img.draft("RGB", (size * 2, size * 2))

                resample = Image.Resampling.BILINEAR if size <= 400 else Image.Resampling.BICUBIC
                img.thumbnail((size, size), resample)
                img = _apply_exif_orientation(img, orientation)

                if img.mode in ("RGBA", "LA", "P"):
                    bg = Image.new("RGB", img.size, (26, 30, 38))
                    rgba = img.convert("RGBA")
                    bg.paste(rgba, mask=rgba.split()[3])
                    img = bg
                elif img.mode != "RGB":
                    img = img.convert("RGB")

                quality = 78 if size <= 360 else 84
                img.save(tmp, format="JPEG", quality=quality)
                os.replace(tmp, cached)
            return cached, "image/jpeg"
        except Exception:
            tmp.unlink(missing_ok=True)
            return None, ""

    if kind == "video" and FFMPEG_BIN:
        try:
            cmd = [
                FFMPEG_BIN,
                "-hide_banner",
                "-loglevel", "error",
                "-ss", "00:00:01",
                "-i", str(source),
                "-frames:v", "1",
                "-vf", f"scale='min({size},iw)':-2",
                "-q:v", "5",
                "-y",
                str(tmp),
            ]
            subprocess.run(cmd, check=True, timeout=6, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if tmp.is_file() and tmp.stat().st_size > 0:
                os.replace(tmp, cached)
                return cached, "image/jpeg"
        except Exception:
            try:
                cmd[4] = "00:00:00"
                subprocess.run(cmd, check=True, timeout=6, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if tmp.is_file() and tmp.stat().st_size > 0:
                    os.replace(tmp, cached)
                    return cached, "image/jpeg"
            except Exception:
                tmp.unlink(missing_ok=True)
                return None, ""

    return None, ""


def prewarm_thumbnails(paths: list[Path], size: int = 260, cache_dir: Path | None = None) -> None:
    """Queue uncached image thumbnails for background multi-threaded generation."""
    if not HAS_PILLOW:
        return

    def _job(p: Path, key: str) -> None:
        try:
            get_or_create_thumbnail(p, size=size, cache_dir=cache_dir)
        finally:
            with _IN_FLIGHT_LOCK:
                _IN_FLIGHT.discard(key)

    for p in paths[:80]:
        if p.suffix.lower() not in IMAGE_EXTENSIONS or p.suffix.lower() == ".svg":
            continue
        key = f"{p}:{size}"
        with _IN_FLIGHT_LOCK:
            if key in _IN_FLIGHT:
                continue
            _IN_FLIGHT.add(key)
        _PREWARM_POOL.submit(_job, p, key)
