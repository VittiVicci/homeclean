# Changelog

All notable changes to `homeclean` are documented in this file.

## [0.2.0] - 2026-12-31

### Added
- **Drill-in Folder Browser:** Navigate into any subfolder inside configured home directories using root pills, clickable breadcrumbs, **Up**, and a collapsible subfolder strip showing file counts and sizes (sortable by most files, largest size, or A–Z).
- **Flexible 3-Way Destination Switcher:** Route files into **This folder**, **Parent** (sibling folders), or **Other** (another configured home root) from the Visual Sorter sidebar.
- **Hover Preview & Quick Look:** Hover over any thumbnail (500 ms delay) for a larger floating preview card, or press `Space` / double-click for a full-size Quick Look lightbox supporting both images and videos.
- **Non-Destructive Trash Review (`_TrashReview`):** Pinned action at the top of the Visual Sorter sidebar (and `X` / `Delete` hotkey in Grid & Speed-Sort) with a live item counter and one-click **Open** to review files before deleting them yourself.
- **Server-side Search, Sorting & Pagination:** Filter filenames, sort by name/date/size, and load large folders smoothly in 120-item batches.

### Performance
- Switched image dimension inspection to header-only EXIF reads (avoiding full pixel decoding during folder scans).
- Added `libjpeg` draft-mode downscaling, faster resampling, thread-safe atomic thumbnail writes, and a bounded background thumbnail pre-warmer.
- Enabled HTTP/1.1 keep-alive connections, short-TTL subfolder stat caching, and instant optimistic UI updates when moving or trashing files.

## [0.1.0] - 2026-12-31

### Added
- Initial non-destructive home directory organizer and local web dashboard (`127.0.0.1`).
- Dry-run preview, collision-safe moves, and full per-run Undo history (`--preview`, `--undo`).
- Visual Sorter with Grid bulk-select and keyboard-driven Speed-Sort mode (`1`–`9`, `S`, `Z`).
- Exact duplicate finder (`_Duplicates`) and magic-byte extensionless file detector.
- Separate local configuration at `~/.config/homeclean/config.json` with generic `config.example.json`.
