"""On-demand cached thumbnail generation for images and videos."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

from .config import DEFAULT_CACHE_DIR, ensure_dirs
from .detector import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, detect_magic_type

try:
    from PIL import Image, ImageOps
    HAS_PILLOW = True
except ImportError:
    HAS_PILLOW = False

FFMPEG_BIN = shutil.which("ffmpeg")


def _thumb_cache_path(source: Path, size: int, cache_dir: Path | None = None) -> Path:
    _, c_dir = ensure_dirs(cache_dir=cache_dir)
    st = source.stat(follow_symlinks=False)
    key = f"{source}:{st.st_mtime_ns}:{st.st_size}:{size}".encode("utf-8")
    digest = hashlib.sha256(key).hexdigest()[:24]
    return c_dir / f"{digest}.jpg"


def get_or_create_thumbnail(
    source: Path,
    size: int = 360,
    cache_dir: Path | None = None,
) -> tuple[Path | None, str]:
    """Return (path_to_image_file, mime_type) for a thumbnail, or (None, '') if unsupported."""
    if not source.is_file() or source.is_symlink():
        return None, ""

    ext = source.suffix.lower()
    if ext == ".svg":
        return source, "image/svg+xml"

    # Detect extensionless image files via magic bytes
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

    size = max(120, min(int(size), 720))
    cached = _thumb_cache_path(source, size, cache_dir=cache_dir)
    if cached.is_file():
        return cached, "image/jpeg"

    if kind == "image":
        if not HAS_PILLOW:
            # Serve original image directly if Pillow isn't installed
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
                img = ImageOps.exif_transpose(img)
                if img.mode in ("RGBA", "LA", "P"):
                    bg = Image.new("RGB", img.size, (32, 35, 42))
                    rgba = img.convert("RGBA")
                    bg.paste(rgba, mask=rgba.split()[3])
                    img = bg
                else:
                    img = img.convert("RGB")
                img.thumbnail((size, size), Image.Resampling.LANCZOS)
                tmp = cached.with_suffix(".tmp.jpg")
                img.save(tmp, format="JPEG", quality=82, optimize=True)
                tmp.replace(cached)
            return cached, "image/jpeg"
        except Exception:
            return None, ""

    if kind == "video" and FFMPEG_BIN:
        tmp = cached.with_suffix(".tmp.jpg")
        try:
            cmd = [
                FFMPEG_BIN,
                "-hide_banner",
                "-loglevel", "error",
                "-ss", "00:00:01",
                "-i", str(source),
                "-frames:v", "1",
                "-vf", f"scale='min({size},iw)':-2",
                "-q:v", "4",
                "-y",
                str(tmp),
            ]
            subprocess.run(cmd, check=True, timeout=6, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if tmp.is_file() and tmp.stat().st_size > 0:
                tmp.replace(cached)
                return cached, "image/jpeg"
        except Exception:
            # Retry at 0s for very short clips
            try:
                cmd[4] = "00:00:00"
                subprocess.run(cmd, check=True, timeout=6, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if tmp.is_file() and tmp.stat().st_size > 0:
                    tmp.replace(cached)
                    return cached, "image/jpeg"
            except Exception:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)
                return None, ""

    return None, ""
