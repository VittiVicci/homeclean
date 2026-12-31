# homeclean

A lightweight, non-destructive organizer and visual media sorter for personal home directories (`Downloads`, `Pictures`, `Documents`, `Videos`, etc.).

It runs strictly on demand from your terminal, opens a local browser dashboard (`127.0.0.1`), and shuts down cleanly when you're done—no background daemon, no cloud uploads, and no silent deletions.

## What it does
- **Safe Auto-Sort (Preview → Apply → Undo):** Scans loose top-level files only—existing subfolders and hidden dotfiles are never touched. Every batch move is previewed first, never overwrites existing files, and logs an undo receipt so you can roll back in one click.
- **Visual Media Sorter:** Thumbnail grid with Shift+Click bulk selection plus a keyboard-driven **Speed-Sort** mode (`1`–`9` hotkeys for pinned folders, `S`/`→` skip, `Z` undo) for sorting images and videos into your existing folders.
- **Duplicates & Oddballs:** Finds exact byte-identical loose files (moving extra copies to `_Duplicates` instead of deleting) and identifies extensionless files by their file signature so you can add the right extension safely.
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
MIT — see [LICENSE](LICENSE).
