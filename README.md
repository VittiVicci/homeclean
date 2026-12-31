# homeclean

A lightweight, non-destructive organizer and visual media sorter for personal home directories.

## Design principles
- **Non-destructive by default:** Never deletes files and never overwrites existing files. Name collisions are safely renamed (or skipped), and every batch move or rename writes an undo manifest.
- **Loose top-level files only:** Existing manually organized subfolders are never modified or crawled during auto-sorting.
- **Strict boundaries:** Only touches directories explicitly listed in your local config (`~/.config/homeclean/config.json`). Hidden dotfiles, symlinks, and system folders are ignored.
- **On-demand & low usage:** Runs only when you launch it and exits cleanly when you press `Ctrl+C` or click **Quit Server**.

## Requirements
- Python 3.10+
- Optional: `Pillow` (faster cached image thumbnails & EXIF orientation) and `ffmpeg` (video thumbnails).

## Quick start
```bash
python3 homeclean.py            # Launch local dashboard (127.0.0.1)
python3 homeclean.py --preview  # Dry-run summary in terminal
python3 homeclean.py --undo     # Undo the most recent run
```

## Configuration
Personal folder mappings live outside the repository at `~/.config/homeclean/config.json` (auto-created from `config.example.json` on first run).

- **History manifests:** `~/.local/share/homeclean/history/`
- **Thumbnail cache:** `~/.cache/homeclean/thumbs/`
