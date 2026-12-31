# homeclean

A lightweight, non-destructive organizer and visual media sorter for personal home directories (`Downloads`, `Pictures`, `Documents`, `Videos`, etc.).

It runs strictly on demand from your terminal, opens a local browser dashboard (`127.0.0.1`), and shuts down cleanly when you're done—no background daemon, no cloud uploads, and no silent deletions.

## What it does
- **Safe Auto-Sort (Preview → Apply → Undo):** Scans loose top-level files only—existing subfolders and hidden dotfiles are never touched. Every batch move is previewed first, never overwrites existing files, and logs an undo receipt so you can roll back in one click.
- **Drill-In Folder Browser & Visual Sorter:** Browse into any subfolder inside your configured home folders (with file counts, sizes, breadcrumbs, and batched loading for large directories). Sort via thumbnail grid (Shift+Click bulk select, hover preview pop-up, `Space` Quick Look), **Quick-Slice Folder** presets (Smart Image Buckets, File Category, Year, Year/Month with toggleable buckets), or keyboard-driven **Speed-Sort** (`1`–`9` hotkeys, `S`/`→` skip, `X` non-destructive `_TrashReview`, `Z` undo), targeting the current folder, parent folder, or another home root.
- **Deeper Duplicates & Oddballs:** Scan any folder, recurse through subfolders, or compare two folders to catch both exact byte-identical copies and visually similar resized/re-encoded images (`dHash`), moving marked copies safely to `_Duplicates` with full Undo. Also identifies extensionless files by file signature so you can add the right extension in one click.
- **Zero-clutter local config:** Personal folder paths and sorting rules live outside the repo at `~/.config/homeclean/config.json`.

## Requirements
- Python 3.10+ (standard library only for core features)
- Optional: `Pillow` (faster cached image thumbnails) and `ffmpeg` (video thumbnails)

## Install & Run

1. Clone the repository:
   ```bash
   git clone https://github.com/VittiVicci/homeclean.git ~/Projects/homeclean
   ```

2. Add a terminal alias to your `~/.zshrc` or `~/.bashrc`:
   ```bash
   alias homeclean="python3 $HOME/Projects/homeclean/homeclean.py"
   ```
   Reload your shell (`source ~/.zshrc` or open a new terminal).

3. Launch it anytime:
   ```bash
   homeclean            # Open the local web dashboard
   homeclean --preview  # Print a read-only dry-run summary in the terminal
   homeclean --undo     # Undo the most recent run
   ```

On first run, `homeclean` automatically creates `~/.config/homeclean/config.json` from `config.example.json`. Edit that file anytime to match your own folders and sorting rules.

## Local Data Paths
- **Config:** `~/.config/homeclean/config.json`
- **Undo history:** `~/.local/share/homeclean/history/`
- **Thumbnail cache:** `~/.cache/homeclean/thumbs/`

## License
MIT — see [LICENSE](LICENSE). For release history, see [CHANGELOG.md](CHANGELOG.md).
