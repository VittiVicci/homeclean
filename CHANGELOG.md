# Changelog

All notable changes to `homeclean` are documented in this file.

## [0.3.4] - 2027-01-01

### Added
- **Inline Double-Click to Rename:** Double-click any filename in **Duplicates & Oddballs**, **Visual Sorter Grid**, **Speed-Sort**, or the **Lightbox** header to rename files in place (`POST /api/rename`). Pre-selects the filename stem, preserves the existing extension automatically when omitted, refuses overwrites (`409`), and logs every rename for one-click Undo.
- **System Cache Thumbnail Detector (`Thumb::URI`):** Detects genuine GNOME/FreeDesktop thumbnail cache PNGs (strictly requiring `.png`, 32-character lowercase hex MD5 filename, ≤512px dimensions, and embedded `Thumb::URI` PNG metadata), separates them out of duplicate scans into a dedicated **System Cache Thumbnails** section (with clickable `cache` filter pill, sample metadata preview, and one-click move to `_TrashReview`), and adds a `System Cache Thumbnails` bucket to **Quick-Slice → Smart Image Buckets**.

## [0.3.3] - 2027-01-01

### Added
- **Persistent "Not Duplicates" Dismissal:** Added a **Not Duplicates** button on every duplicate group card that removes the group in place and saves it locally (`~/.local/share/homeclean/ignored_duplicates.json`) so dismissed file sets won't reappear on future scans (while still surfacing any newly added matching file).
- **Ignored Groups Drawer & Undo:** Added an **Ignored Groups (N)** drawer in **Duplicates & Oddballs** to inspect and **Restore** dismissed groups anytime, plus an instant **Undo** toast right after dismissing.

## [0.3.2] - 2027-01-01

### Added
- **Per-group Keep All & Mark All buttons:** Flip every file in a duplicate group to `Keep` or `Move → _Duplicates` in one click while preserving default smart suggestions on scan.
- **Collapsible Duplicate Groups:** Click the `▾` / `▸` toggle next to each group's file count (or **Collapse All / Expand All**) to collapse large groups cleanly while reviewing.
- **Lightbox Left/Right Comparison Arrows:** Added `‹` / `›` buttons and `←` / `→` keyboard navigation inside the enlarged preview modal (plus a live **Keep / Move** toggle in the Lightbox header) for comparing subtle differences between images.

### Improved
- **Smarter Visual Near-Duplicate Matching:** Upgraded visual fingerprinting (`dhash_cache_v2.json`) with alpha-safe neutral-gray compositing for transparent PNGs, `16×16` global RGB color and `12×12` center-crop RGB verification (separating mockups with identical outlines but different front designs), and non-chaining leader clustering to prevent giant transitive false-match clusters.

## [0.3.1] - 2027-01-01

### Changed
- **Unified `_Duplicates` per top-level directory:** Quarantining duplicates from any nested subfolder (and Quick-Slice collision duplicates) now consolidates into one `_Duplicates` folder per top-level home directory (e.g., `Pictures/_Duplicates`, `Documents/_Duplicates`), matching `_TrashReview`.
- **Clickable Duplicate Filter Pills & Split Bulk Actions:** Made the `All`, `exact`, `visual near`, and `no-ext` badges interactive category filters, and split bulk quarantine into separate **Move All Exact** and **Move Marked Near** buttons so 100%-identical copies can be cleared in one click while near-matches remain separate for case-by-case review.

## [0.3.0] - 2026-12-31

### Added
- **Quick-Slice Folder Presets:** Preview-first one-click organizer drawer inside any browsed folder with four presets (**Smart Image Buckets**, **By File Category**, **By Year**, and **By Year / Month**) and clickable destination bucket pills so you can cherry-pick which buckets to move—all logged for one-click Undo.
- **Deeper Duplicate Detection:** Upgraded **Duplicates & Oddballs** to scan any folder or subfolder (with optional recursion, skipping `_Duplicates` and `_TrashReview`) and compare two folders side by side to spot cross-folder overlaps.
- **Visual Near-Duplicates (`dHash`):** Cached 64-bit perceptual image hashing catches visually similar resized or re-encoded copies, recommends keeping the highest-resolution version, shows similarity `%` and dimensions, and lets you zoom thumbnails or flip individual **Keep** / **Move** badges before moving.
- **One-click jump from Visual Sorter:** Added **Find Duplicates** in the Visual Sorter toolbar and dynamic **Select Filtered** counts when searching filenames.

### Fixed
- Moving a single duplicate group, bulk-moving marked duplicates, or renaming an extensionless file now updates the Duplicates view cleanly in place without re-scanning, jumping scroll position, or resetting the selected subfolder.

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
