# UniFile

![Version](https://img.shields.io/badge/version-9.3.34-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey)
![Status](https://img.shields.io/badge/status-active-success)
![AI Powered](https://img.shields.io/badge/AI-Ollama%20LLM-e879f9)
![Tags](https://img.shields.io/badge/Tags-SQLAlchemy-orange)

<p align="center">
  <a href="https://ko-fi.com/X8K126YVER">
    <img height="42" src="https://storage.ko-fi.com/cdn/kofi2.png?v=3" alt="Buy me a coffee on Ko-fi" />
  </a>
</p>

<p align="center">
  <sub><em>If this project helps you, a coffee helps me keep working on it.</em></sub>
</p>

> A dark-themed desktop app for getting files in order. It sorts them by your own rules or with local AI, keeps a tag library, finds duplicates and junk, and looks up details for movies, books and music.

![Screenshot](screenshot.png)

## Overview

UniFile builds on ideas from these projects. [ATTRIBUTION.md](ATTRIBUTION.md) has the details.

| Source | What UniFile takes from it |
|--------|----------------------------|
| [TagStudio](https://github.com/TagStudioDev/TagStudio) | A tag library with nested tags, aliases, colors and fields |
| [FileOrganizer](https://github.com/SysAdminDoc/FileOrganizer) | The foundation, with its 7-level classification, Ollama support, PyQt6 interface and 384+ categories |
| [RoboBasket](https://www.robobasket.com/) and [FolderFresh](https://github.com/Trihedron1240/FolderFresh) | Folders with their own rules that stay sorted by themselves |
| [Local-File-Organizer](https://github.com/QiuYannnn/Local-File-Organizer) | File analysis with local vision models |
| [classifier](https://github.com/bhrigu123/classifier) | Sorting by extension, with importable presets |
| [mnamer](https://github.com/jkwill87/mnamer) | Media lookup patterns for TMDb, OMDb, TVMaze and `guessit` |

## Quick Start

```bash
git clone https://github.com/SysAdminDoc/UniFile.git
cd UniFile
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[full]"
.\.venv\Scripts\python run.py
```

Source imports do not install packages or download models. To opt in to the legacy dependency bootstrap for a source checkout, run:

```bash
python run.py --install-deps
```

Ollama is optional. Install it from [ollama.com](https://ollama.com), start it with `ollama serve`, then download a model manually (`ollama pull qwen2.5:7b`) or from **Settings > Ollama LLM**. UniFile falls back to rule-based classification when Ollama is unavailable.

## Features

### Folder Rules

Give a folder its own rules and UniFile keeps it sorted. Open **Settings > Folder Rules**, add a folder, then write a rule or start from one of the ready-made sets (tidy downloads, receipts by month, photos by date taken, music by artist and a few more).

A rule reads like a sentence. When all, any or none of its conditions match, and no exception does, it runs its actions in order. The first rule that matches a file wins, unless you tell it to keep checking the ones below.

| Part | What you can use |
|------|------------------|
| Conditions | Name, extension, kind, size, dates, text inside the file (scans and photos too), the date and total on a receipt or an invoice, the site it was downloaded from, its folder, and details such as artist, camera, author, pages or image size |
| Actions | Move, copy, rename, sort into category folders, compress to a ZIP, extract an archive, send to the Recycle Bin, create a shortcut, open, print, run a program, show a notification, or leave the file alone |
| Tags | Build folders and names from the file, as in `Invoices\{created:yyyy}` or `{taken:yyyy-MM-dd} {name}`. Receipts and invoices also have `{doc_date:yyyy-MM}`, `{amount}` and `{vendor}`. You can also make your own tags from part of a file name |
| Shared | Lists and folders with a name that any rule can use, as in `{list:clients}` or `{archive}`. Change one and every rule that uses it follows |

While you edit, the window lists the files in the folder that the rule would catch and what would happen to each. The Preview tab does the same for the whole folder and lets you untick files before you press Organize now.

Photos and scanned PDFs are read right on your computer, by Windows itself or by RapidOCR on other systems. Windows can read the languages you've added in its own settings. UniFile only reads a scan when a rule needs its text, and remembers the text until the file changes. A rule looks at the first three pages of a document, and you can raise that in the rule. Select a file in the list to see the text that was read. A scan that can't be read stays where it is, with the reason.

Tick **Watch this folder** and new files are sorted once they've finished arriving. UniFile can sit in the tray for that, and start there when you sign in to Windows. Rules about age ("older than 30 days") are checked on a schedule you pick. If a run would change more than 25 files at once, it waits under Activity until you choose Run or Skip. You can change that number or turn it off. Files headed for a drive that isn't connected stay put and go once it's back.

- Nothing is overwritten. A name that's already taken gets a number, or the file stays put. If you choose to replace, the old file goes to the Recycle Bin.
- If the date or the total on a document could be read two ways, the file stays put and the preview says why.
- Extracting never touches the archive unless the rule recycles it, and extracted files keep Windows' warning that they were downloaded.
- Every run is in the Activity tab, where you can undo all of it or only the files you select.
- You can save a folder's layout before a big change and put every file back later.
- If one of a folder's active rules has a mistake in it, the whole folder waits until you fix it.
- Rules can be exported and shared. Imported rules never start watching by themselves, and any that run a program arrive switched off.

The same rules work without the window:

```bash
python -m unifile folder-rules preview Downloads   # show what would happen
python -m unifile folder-rules run Downloads       # do it
python -m unifile folder-rules watch               # keep sorting until Ctrl+C
python -m unifile folder-rules undo                # take back the last run
```

### Tag Library

Full tag-based file management adapted from TagStudio's SQLAlchemy models:

| Feature | Description |
|---------|-------------|
| Hierarchical Tags | Parent-child tag relationships with unlimited nesting |
| Tag Aliases | Multiple names for the same tag |
| Color-Coded Tags | 20 color presets for visual organization |
| Category Tags | Distinguish organizational categories from descriptive tags |
| Quick Presets | One-click Favorite, Important, Review, Archive tags |
| Entry Fields | 32 built-in fields (title, author, file text, AI summary, TMDb ID, etc.) |
| Custom Field Schemas | Per-library currency, date, status/enum, checkbox, and text fields with validation |
| Auto-Tagging | Classification results automatically create and apply tags |
| Bulk Operations | Scan directories, bulk-add files, batch tag assignment |
| Tag Search | Real-time search across tags and entries |
| Text in Pictures and PDFs | **Tools > OCR Indexer** reads the files in the open library. After that `field:file_text=invoice` finds every file with that word in it |

The tag library stores data in `.unifile/unifile_tags.sqlite` within your library directory. Your files aren't modified.
When an adjacent `<filename>.<extension>.xmp` exists, its standard `dc:subject`
keywords are imported additively when an entry is opened. Tag assignments also
write the current UniFile tags back to that XMP sidecar without touching the
original file; third-party keywords remain intact across later updates.
Tag Library and local index databases share an explicit SQLite policy: WAL,
10-second busy timeout, foreign keys enabled, NORMAL synchronous mode, and
automatic checkpoints every 1,000 pages. ORM sessions are thread-owned;
long-lived direct connections declare whether they are thread-confined or
serialized behind a module lock, and all connections are disposed on close or
process exit. Keep WAL-backed libraries on local storage; UNC/network shares
are rejected for the Tag Library because their locking and WAL semantics are
not reliable. Backups use SQLite's online backup API and a DELETE-journal
snapshot, so restore never copies a live `-wal` file by hand.

TagStudio migration is available from the Tag Library panel and headless CLI. Import accepts a TagStudio library folder or `.TagStudio/ts_library.sqlite`/`.db` file and reads it in SQLite read-only mode. Export writes an additive TagStudio-compatible `.TagStudio/ts_library.sqlite`; existing TagStudio records are retained, and preserved `.TagStudio/thumbs` data is copied without changing the original files.

```bash
python -m unifile import-tagstudio /path/to/tagstudio /path/to/unifile-library --json
python -m unifile export-tagstudio /path/to/unifile-library /path/to/tagstudio-export --json
```

Use `--dry-run` with `import-tagstudio` to inspect counts without creating a UniFile database, or `--no-thumbnails` to omit cached thumbnail transfer.

### Book Library

The built-in **Book Library** profile narrows scans to `.epub`, `.pdf`, `.mobi`, and `.azw3` files. EPUB and PDF metadata is extracted locally; ISBNs are normalized with the optional `isbnlib2` package, while MOBI/AZW3 files fall back safely to filename metadata. When a Tag Library is open, a Book Library scan adds title, author, ISBN, language, genre, series, publisher, synopsis, and reading-status fields plus deterministic `book`, `genre:*`, `language:*`, `series:*`, and `reading:*` tags.

Remote enrichment is explicit and cached. OpenLibrary is queried first and Google Books fills missing values; covers are downloaded only when `--download-covers` is requested. The API client uses a one-request-per-second default interval and an identifying User-Agent. Use the headless commands for repeatable workflows:

```bash
python -m unifile books scan /path/to/ebooks --library /path/to/unifile-library --lookup --download-covers --json
python -m unifile books export-opf /path/to/unifile-library --output /path/to/calibre-metadata --json
```

OPF export is non-destructive: each book gets a deterministic folder containing a Calibre-compatible `metadata.opf`, and cached cover art is copied when available. Generated metadata defaults to `.unifile/calibre-opf` when `--output` is omitted.

### Video Project Awareness

**Project Audit** reads `.aep`, `.prproj`, `.drp`, and `.fcpbundle` projects without opening or modifying them. It resolves referenced media, reports assets shared by multiple projects, lists media files with no project reference, and separates missing paths. Open **Ctrl+K → Project Audit** from the desktop UI, or use the read-only CLI report:

```bash
python -m unifile projects audit /path/to/projects --json
python -m unifile projects audit /path/to/projects --library /path/to/unifile-library --apply
```

`--apply` is explicit: resolved assets receive `project:*` and `project-reference` tags plus project names, project modified timestamps, and reference counts in the tag library. Binary project formats use bounded string extraction, while Final Cut bundles also inspect FCPXML/SQLite content and managed media.

### Media Lookup

Look up movies, TV shows, books, audiobooks and music on TMDb, TVDB, TVMaze, OMDb, OpenLibrary, Google Books and MusicBrainz.
TMDb, TVDB, OMDb, and OpenSubtitles use your own API keys via the Media Lookup panel or `API_KEY_TMDB`, `API_KEY_TVDB`, `API_KEY_OMDB`, and `API_KEY_OPENSUBTITLES`; TVDB can also use `API_KEY_TVDB_PIN`. TVMaze, OpenLibrary, Google Books, and MusicBrainz work without a key. OpenSubtitles downloads additionally require the user account credentials accepted by its API.

Saved media, AI-provider, Envato, AcoustID, and OpenSubtitles credentials are stored in the operating-system keyring; environment variables take precedence. UniFile migrates supported legacy plaintext credential files into the keyring and removes the plaintext source without creating a backup copy. If the keyring is unavailable, UniFile does not read or persist plaintext secrets and reports that saving is unavailable.

| Feature | Description |
|---------|-------------|
| Video Search | TMDb → OMDb movie fallback and TVDB → TMDb → TVMaze TV fallback with full details and episode lists |
| Book Search | OpenLibrary → Google Books fallback for books and audiobooks, including authors, ISBN, covers, and publication data |
| Audio Search | MusicBrainz recording lookup with artist, album, release, and Cover Art Archive metadata |
| Provider Key Status | Missing or rejected credentials are shown before and after searches, with environment-variable precedence |
| guessit Parser | Parse video, book, audiobook, and audio filenames to auto-detect title, year, season, and episode |
| Artwork Preview | Full poster or cover-art display with synopsis, genres, and external IDs |
| Cover Art Embedding | Select a local MP3, FLAC/Ogg, MP4/M4A, or EPUB file and fetch missing artwork from the reviewed provider result; writes are atomic, cached, and undoable |
| Apply to Tags | Push normalized media metadata into matching Tag Library fields and genre tags |
| Copy Metadata | One-click copy of all metadata fields to clipboard |
| Subtitle + Chapter Sidecars | Review `.srt`/`.ass` OpenSubtitles matches and save TMDb-derived `.chapters.json` metadata beside a local video |
| NFO Sidecars | Save reviewed movie, TV, music, or book metadata as Kodi/Plex-compatible `.nfo` XML beside local media; the headless CLI also accepts Tag Library field JSON |
| RAW Photo Families | Recognize CR2, CR3, NEF, ARW, ORF, DNG, and related RAW files; collapse same-stem RAW+JPEG captures into one move item and prefer RAW EXIF before filling gaps from the JPEG |
| Cached Requests | API responses cached for 6 days to reduce API calls |
| XMP Sidecars | Save the category and tags of each organized file in a `.xmp` file next to it (**Tools → AI & Intelligence → XMP Sidecars**), without touching the file itself |
| Companion Files | Move and rename subtitles, `.nfo`, `.lrc`, `.xmp` and `.aae` files, Live Photo videos and the folder of a saved web page together with their main file, and undo them in one step |

For format-level metadata work, select a file, open **Tools → Batch Metadata Editor**, and choose **Inspect Raw Metadata**. The inspector enumerates EXIF, XMP sidecar, ID3, mutagen audio, and PDF fields, lets you edit writable values in a proposed-value column, and requires an explicit preview before applying. JPEG/TIFF EXIF, ID3, mutagen, and PDF writes are atomic and backed up for undo; XMP changes remain non-destructive adjacent `.xmp` sidecars.

### AI Classification

| Feature | Description |
|---------|-------------|
| Ollama LLM | Local AI-powered category + name inference via Ollama |
| Ollama Status | Shows whether Ollama is on and has your model, checked every 30 seconds, with what to do when it isn't |
| 384+ Built-in Categories | Covers design, video, audio, print, web, 3D, photography |
| 7-Level Pipeline | Extension > Keyword > Fuzzy > Metadata > Composition > Context > LLM |
| Multiple Profiles | Design Assets, Book Library, PC Files, Photo Library, and custom profiles |
| Multiple Libraries | Switch registered Tag Libraries from the sidebar with scoped AI, rules, and theme preferences |
| Color Palette Search | Index dominant image colors and search with `color:blue` or natural color-tone phrases |
| Rules Editor | Custom if/then rules with condition builder UI |
| Natural Language Rules | Compile one routing request into a local, reviewable action plan |
| Rename Templates | Token-based rename templates with live preview and move-time rendering, including media season/episode tokens |

### Natural Language Rules

Open **Settings → Natural Language Rules**, describe one routing request, and
choose the source folder. UniFile asks the configured provider for one
structured rule, evaluates matching files locally, and previews the resulting
action DAG with exact source and destination paths. Click **Apply approved
plan** only after reviewing the rows; the apply step makes no further AI calls,
never overwrites an existing file, and records successful moves for undo. The
same dialog can open a JSON plan exported by the headless scan command, so CLI
dry runs and provider proposals use the same validated action-list contract.

### Multiple Libraries

Register existing library folders with the **+** control in the sidebar's
**LIBRARY** section. The active selector switches the open Tag Library and
keeps each library's Ollama model/settings, classification rules, and theme in
its own `.unifile` folder. Opening a folder directly from the Tag Library also
registers it automatically; forgetting a registration never deletes its files.

### Color Palette Search

Images added or scanned into a Tag Library receive a small, deterministic
dominant-color palette index. Use **Index Colors** in the Tag Library header to
rebuild the index for existing images, then click a **Dominant color** swatch or
search with `color:blue` or phrases such as `show me files with predominant blue
tones`. Swatches select rank-zero palette entries; searches remain local and
read-only, and unsupported or unreadable images are simply left without palette rows.

### Timeline Filtering

The PC File Organizer shows a date histogram above scan results. Choose file
creation or modification dates, then adjust the From/To range handles to narrow
the results without changing the scan or hiding files whose dates are unknown.
Use **Reset** to restore the full result set.

### Keyboard Shortcuts

Open **Settings → Keyboard Shortcuts…** to review every application binding and
replace any shortcut in place. Duplicate bindings and Windows shell shortcuts
are rejected before saving; clear a field to disable a binding, or use **Reset
defaults** to restore the shipped set. The Tools menu shows the active bindings
for the command palette and voice control.

### Custom Field Schemas

Open **Field Schemas** in the Tag Library header to add fields scoped to the
active library. Currency fields support optional minimum and maximum values;
status fields use a fixed choice list; dates normalize to `YYYY-MM-DD`; and
checkboxes accept true/false values. Select one file and choose **Edit Fields**
to update built-in or custom metadata. Invalid values are rejected before they
reach the library database, and blank values clear the stored field.

### Voice Control

Open **Settings → Voice Control** or press `Ctrl+Shift+V` to type a command or
transcribe an existing audio/video file with the configured offline Whisper
model. Local grammar handles scan, tag, and search actions (including phrases
such as `show me large video files`); an optional AI fallback is explicit and
disabled by default. Every command is previewed before it runs, and tag writes
require the dialog's review button.

### Organization Modes

| Mode | Description |
|------|-------------|
| Categorize Folders | Sort folders into category groups using AI + rules |
| Categorize + Smart Rename | Full AI rename + categorization in one pass |
| PC File Organizer | Sort individual files by extension/type with per-category output paths |
| Rename .aep Folders | Rename After Effects project folders by their largest `.aep` filename |

### Cleanup Tools

| Tool | Description |
|------|-------------|
| Empty Folders | Find and delete empty directories |
| Empty Files | Find zero-byte files |
| Sweep | Review empty folders, zero-byte files, and broken shortcuts in one pass; move selected results to undoable UniFile Recovery |
| Temp / Junk Files | Find `.tmp`, `.bak`, `Thumbs.db`, etc. |
| Broken Files | Detect corrupt/truncated files |
| Big Files | Find files above a configurable size threshold |
| Old Downloads | Find stale files in download folders |

### Duplicate Finder

- Progressive hash-based detection: Size > Prefix hash > Suffix hash > Full SHA-256
- Perceptual image hashing for near-duplicate photos
- Similar videos, including trimmed and re-encoded copies (needs FFmpeg and FFprobe on your PATH)
- Keep Rules that pick the copy to keep, with the deciding rule shown on every group
- Identical folders shown as one duplicate, and a comparison that lists what's missing from your library
- Your last ten scans saved with their ticks
- Side-by-side comparison dialog
- Configurable similarity tolerance

### Photo Organization

- EXIF metadata extraction (date, camera, GPS)
- HEIC and WebP photos become JPGs only when you ask, under Tools > Convert Photos to JPG. The originals go to the Recycle Bin and undo brings them back.
- Photo map that works offline. A scan with geotagged photos adds a Map button. Photos taken near each other share a marker, and clicking a photo's marker opens it. UniFile draws the map itself from [Natural Earth](https://www.naturalearthdata.com) outlines that come with the app, so looking at it never sends your photo locations anywhere.
- AI event grouping, which clusters photos by what a vision model sees in them
- Face recognition that groups photos by person, once you turn it on in the photo settings. It runs on your PC with OpenCV and two small models, [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) and [SFace](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface). Both come with the packaged app. If you run UniFile from source, the first photo scan downloads SFace (11 MB) from OpenCV's GitHub page.
- Virtualized thumbnail grid with fixed-size item delegates and visible-item loading; large PC result tables use a lazy `QAbstractTableModel`/`QTableView` surface instead of one widget per result
- Shared thumbnail cache stores encoded previews in a bounded SQLite-indexed filesystem cache with read-only `mmap` reads and LRU eviction; configure or clear it at Settings → All Settings → System → Thumbnail Cache

### Watch Mode

- Scan folders with the PC File Organizer whenever new files arrive, and optionally move the high-confidence results without asking
- Folders that have their own watched [Folder Rules](#folder-rules) are left to those rules
- System tray integration with minimize-to-tray
- Watch history log with timestamps

### Windows Shell Integration

- `unifile install-shell` adds "Organize with UniFile" to folder context menus and the Send To menu.
- Explorer launches include `--source <folder> --show-preview`, so a shell-opened folder is scanned and the review preview opens automatically.

### UI & UX

| Feature | Description |
|---------|-------------|
| 7 Color Themes | Steam Dark, Catppuccin Mocha, OLED Black, GitHub Dark, Nord, Dracula, and WCAG AA High Contrast |
| Accessibility Font Size | Settings → Accessibility adjusts the base UI size from 8 to 20 px with a live preview |
| Screen Reader Support | Major controls expose Qt accessible names and descriptions for NVDA, JAWS, and Windows Narrator |
| RTL Layout Support | Settings → Layout Direction supports automatic locale detection plus explicit left-to-right and right-to-left Qt BiDi layouts |
| Live Theme Preview | See themes applied instantly before committing |
| Customizable Sidebar | Drag section headers to reorder Organize, Tools, Library, Smart Views, and Profile; click a header to collapse it; state persists in QSettings |
| Before/After Preview | Visual directory tree comparison |
| Dashboard Chart | Interactive category distribution with drag-reassign |
| File Preview Panel | Split-view with image preview, text excerpt, metadata |
| Drag & Drop | Drop folders onto the window to set source |
| Undo Timeline | Visual timeline of all operations with one-click rollback |
| Trusted Plugin System | Python plugins are discovered but disabled until explicitly trusted; manifest capabilities and resource limits are reviewed before approval |

### Safety

- You see the full destination tree before any file moves.
- System folders are protected when scanning, applying and deleting.
- Projects and installed apps stay in one piece. That covers Git repositories, Visual Studio, Python and Node projects, Unity, Unreal, Godot and Blender folders, and anything with an uninstaller in it. Tools → Protected Paths lets you allow one.
- Links to other folders are never followed, and unfinished downloads are left alone. Every scan says what it skipped and why.
- Nothing gets overwritten. A file that arrives where its name is taken gets a number added.
- Merging into a folder that already exists keeps every file. Identical ones are kept once.
- Each move is written to the undo history before it happens. If UniFile or the PC stops halfway, the next start tells you, and you can still undo what was done.
- Undo Timeline takes back whole runs or the last few files, from the window or with `unifile undo`. A file you changed after the move stays where it is, and you're told which one.
- Bulk moves and renames stop before they start if the destination would drop below the free space floor (500 MB by default). Change it in Settings → All Settings → System.
- PC scans save finished results in batches of 500 and pick up where they stopped, without reclassifying files that haven't changed.
- Scans yield between items and pause on battery power by default. Pacing and battery behavior are in Settings → All Settings → System.
- Every classification is logged to CSV with its time, method and confidence.
- Results are labeled Auto-apply (90% and up), Suggest (70 to 89%) or Skip (under 70%). Scheduled applies only use the first group. Each profile can have its own limits in Settings → All Settings → Confidence Tiers.
- Errors and crashes go to a crash log on your PC, and UniFile tells you about them.
- Settings > Tools can export a support ZIP with paths, emails and API keys removed.
- Local Python plugins are fingerprinted and don't run until you trust them.

## Architecture

```
unifile/
├── __init__.py          # Package version
├── __main__.py          # Entry point
├── crash_log.py         # Local log of errors and crashes
├── bootstrap.py         # Optional dependency probes + explicit opt-in installer
├── config.py            # Settings, themes, protected paths
├── categories.py        # 384+ category definitions
├── classifier.py        # 7-level classification engine
├── engine.py            # Rule engine, scheduler, templates
├── folder_rules/        # Folder Rules engine: conditions, tags, planner, runner, undo, watcher
├── cli_folder_rules.py  # The folder-rules command
├── folder_rules_mixin.py # Folder Rules in the main window and tray
├── naming.py            # Smart rename logic
├── metadata.py          # File metadata extraction
├── thumbnail_cache.py   # Shared mmap-backed thumbnail cache with LRU eviction
├── virtualized_view.py  # Paged PC results model and thumbnail-grid delegates
├── ollama.py            # Ollama LLM integration
├── ocr.py               # Text in pictures and scanned PDFs, with its cache
├── ocr_indexer.py       # OCR Indexer for the tag library
├── photos.py            # Photo/EXIF/face processing
├── convert_photos.py    # HEIC and WebP to JPG, on request only
├── files.py             # PC file organizer logic
├── cache.py             # Classification cache, undo history
├── fileops.py           # The move, copy, link and Recycle Bin code everything shares
├── companions.py        # Which subtitles, sidecars and folders go with which file
├── journal.py           # Undoable runs, undo and crash recovery
├── cli_undo.py          # The undo command
├── models.py            # Data models (ScanItem, etc.)
├── workers.py           # QThread workers for scanning/applying
├── plugins.py           # Plugin system, profiles, presets
├── profiles.py          # Scan profile management
├── confidence.py        # Per-profile confidence tiers and auto-apply policy
├── cleanup.py           # Cleanup scanners (6 types)
├── duplicates.py        # Duplicate detection engine
├── keep_rules.py        # Which copy of a duplicate to keep
├── similar_videos.py    # Finds re-encoded and trimmed videos
├── folder_compare.py    # Identical folders and files missing from a library
├── duplicate_store.py   # Saved duplicate scans
├── widgets.py           # Custom Qt widgets (charts, preview)
├── photo_map.py         # Offline photo map drawn with Qt
├── main_window.py       # Main application window (UniFile class)
├── scan_mixin.py        # Scan pipeline + auto-tag integration
├── apply_mixin.py       # Apply/move operations
├── tagging/
│   ├── db.py            # SQLAlchemy engine, Base, PathType
│   ├── models.py        # Tag, Entry, Folder, ValueType ORM models
│   └── library.py       # TagLibrary CRUD API
├── media/
│   └── providers.py     # Video, book, audiobook, and audio APIs + guessit parser
├── models/              # YuNet face detector and the licenses of both face models
└── dialogs/
    ├── tag_library.py   # Tag Library browser panel
    ├── media_lookup.py  # Media Lookup panel (video/book/audio search)
    ├── cleanup.py       # Cleanup results dialog
    ├── duplicates.py    # Duplicate comparison dialog
    ├── editors.py       # Rules/category editors
    ├── folder_rules.py  # Folder Rules window
    ├── folder_rule_editor.py # Editor for one folder rule
    ├── settings.py      # Settings dialog
    ├── theme.py         # Theme preview dialog
    └── tools.py         # Tool dialogs
```

## Configuration

### Ollama Settings

Click **Settings > Ollama LLM** to configure:

| Setting | Default | Description |
|---------|---------|-------------|
| URL | `http://localhost:11434` | Ollama server address |
| Model | `qwen2.5:7b` | Model for classification |
| Timeout | 30s | Per-item LLM timeout |
| Vision batch size | 32 | Images grouped into one multimodal request; failed images retry individually |

### Provider Health

Open **Settings > AI & Intelligence > Provider Health** to review local request
history for configured AI providers. The dashboard shows average latency, error
rate, input/output token totals, optional estimated token cost, and a compact
latency sparkline. **Probe Enabled Providers** runs reachability checks in the
background; history is stored locally in `ai_provider_health.json` and errors
are redacted before storage.

The **AI Providers** settings also support native Anthropic Messages and
Google Gemini `generateContent` adapters. They use the configured API key from
the operating-system keyring or provider environment variables, send
structured-output requests where supported, and keep the existing
priority-based fallback chain.

### Confidence Tiers

Each result gets a label from its confidence, which is **Auto-apply** (90% or higher), **Suggest** (70 to 89%) or **Skip** (below 70%). Scheduled `--auto-apply` jobs select only Auto-apply rows; interactive scans keep Suggest rows available for review. Open **Settings → All Settings → Confidence Tiers** to override the thresholds for each built-in scan profile.

Manual category corrections are retained as local few-shot examples and the 10 most recent examples are supplied to later AI classifications as quoted hints. They are included in rules-bundle export/import and never require a remote learning service.

**Recommended models:**

| Model | Size | Speed | Accuracy | Install |
|-------|------|-------|----------|---------|
| `qwen2.5:7b` | 4.7 GB | Medium | Best | `ollama pull qwen2.5:7b` |
| `llama3.2:3b` | 2.0 GB | Fastest | Good | `ollama pull llama3.2:3b` |
| `gemma3:4b` | 3.3 GB | Fast | Good | `ollama pull gemma3:4b` |
| `mistral:7b` | 4.1 GB | Medium | Good | `ollama pull mistral:7b` |

### Themes

Seven themes with live preview: **Steam Dark** (default), **Catppuccin Mocha**, **OLED Black**, **GitHub Dark**, **Nord**, **Dracula** and **High Contrast**.

## CLI Usage

```bash
python run.py                                          # Launch GUI
python run.py --tray                                   # Start in the system tray
python run.py --install-deps                           # Opt in to dependency bootstrap
python run.py --source "C:/Users/You/Downloads"        # Auto-scan a folder
python run.py --profile MyProfile --auto-apply         # Automated profile scan
python run.py --dry-run --profile MyProfile            # Move nothing, print what would go where
python run.py --source DIR --output-json plan.json     # Export scan plan as JSON
python -m unifile                                      # Alternative launch
python -m unifile --version                            # Print version

# Headless classification (no GUI, no Qt)
python -m unifile classify path/to/file.pdf --json
python -m unifile classify path/to/folder --json
python -m unifile scan path/to/inbox --json --destination path/to/organized
python -m unifile scan path/to/inbox --apply-rules --destination path/to/organized
python -m unifile scan path/to/inbox --apply-rules --dry-run --output-json plan.json
python -m unifile watch path/to/inbox --apply-rules --destination path/to/organized
python -m unifile watch path/to/inbox --once --include-existing --json
python -m unifile undo                                 # List recent runs
python -m unifile undo --last                          # Put the files of the newest run back
python -m unifile tag --library path/to/unifile-library --query "cat AND outdoor" --json | jq '.entries[]'
python -m unifile report --library path/to/unifile-library --format html --output report.html
python -m unifile report --library path/to/unifile-library --format pdf --output report.pdf
python -m unifile verify path/to/library --json --output health.json
python -m unifile backup path/to/unifile-library --dest path/to/backups --json
python -m unifile backup-verify path/to/backups/unifile-backup-YYYYMMDD-HHMMSS.zip --json
python -m unifile restore path/to/backup.zip path/to/new-library --dry-run --json
python -m unifile restore path/to/backup.zip path/to/new-library --json
python -m unifile nfo generate path/to/movie.mkv --metadata-json metadata.json --json
python -m unifile nfo generate path/to/episode.mkv --kind episode --no-overwrite

# Inventory subcommands (no GUI)
python -m unifile list-profiles --json
python -m unifile list-models --url http://localhost:11434 --json

# Manifest-backed plugin scaffolding (no GUI required)
python -m unifile plugin create --name "My Plugin"
python -m unifile plugin create --name "My Plugin" --output C:/path/to/plugins --json

# Qt-free Flask API (set UNIFILE_API_KEY for non-health routes)
python -m unifile serve --host 127.0.0.1 --port 8787
curl http://127.0.0.1:8787/health
```

Loopback is the default. Binding `serve` to a LAN or wildcard address requires
`--allow-remote` and TLS termination at a trusted reverse proxy.

The `classify` subcommand is safe to use in cron jobs and CI. It loads no Qt
modules and uses only the rule-based classifier.
`scan` is also Qt-free and review-first: it prints or exports a versioned move
plan, and only `--apply-rules` performs collision-safe moves. Use
`--destination` to place category folders beneath an explicit root; without it,
the command uses the same configured category destinations as the desktop app.
Only results at or above the default 80% confidence floor are candidates, and
`--min-confidence` can adjust that threshold.
With `--dry-run`, the exported scan envelope includes a canonical `action_plan`
JSON object. Open that file from **Settings → Natural Language Rules → Open JSON
plan…** to review the source/destination diff and approve the same transactional
apply path used by natural-language rules.
`watch` polls recursively without importing Qt, establishes the current folder as
the baseline, then classifies files only after their size and modification time
remain stable for 500 ms. Use `--apply-rules` to enable collision-safe moves;
without it, arrivals are reported for review. `--once --include-existing` is
useful for scripts, and `SIGINT`/`SIGTERM` trigger a bounded graceful flush.
`tag --query` maps bare terms and `AND`/`OR` expressions to tag predicates,
while selectors such as `tag:`, `ext:`, `rating:`, and `field:` remain available.
The JSON response contains `query`, `normalized_query`, `count`, and `entries`
so it can be piped directly to `jq`.
`report` exports the category-tag distribution and bounded file inventory from a
Tag Library as a self-contained HTML, dependency-free text PDF, or JSON file;
use `--limit` when generating a report for a very large library.
`backup` writes a versioned SQLite snapshot and a SHA-256 manifest. Config JSON
is allowlisted and credential-like keys are omitted; secrets remain in the OS
keyring or environment. `backup-verify --json` validates archive member paths,
checksums, SQLite integrity, and supported schema metadata without writing.
`restore --dry-run --json` performs the same recovery checks without creating a
library. A real restore stages all payloads, upgrades supported older schemas,
and creates a pre-restore snapshot before any replacement; failed DB/config
writes roll back to that snapshot.
The file inspector also shows ranked Related Files matches for shared tags,
photographer, date range, or filename pattern. Enter another path in the Link
field to save a symmetric manual relationship in UniFile app data.

### Headless Docker deployment

`docker-compose.yml` starts `unifile-api` and Ollama with separate library,
SQLite, and model volumes. Configure a non-empty `UNIFILE_API_KEY`,
`SCAN_INTERVAL` (seconds, rounded to a cron minute), and `OLLAMA_URL` before
running:

```bash
docker compose up -d --build
curl -H "X-API-Key: $UNIFILE_API_KEY" http://127.0.0.1:8787/health
```

The API exposes authenticated `/scan`, `/tag`, `/search`, `/report`, and
scheduled-job routes plus a small `/admin` status page. It is review-first:
scans return the same versioned JSON plan shape used by `--output-json`, while
tag writes are explicit. `/scan` accepts the same destination, apply-rules,
dry-run, confidence, and limit options as the CLI. Verification is opt-in with
`{"verify": true}`; ordinary scans do not write the file-health ledger.
Leave `UNIFILE_ALLOW_UNAUTHENTICATED=0` in shared deployments.
The container acknowledges its wildcard bind explicitly, but UniFile does not
terminate TLS; expose it through an HTTPS reverse proxy. API request bodies default to 1 MiB,
responses to 2 MiB, and each client to 120 requests per 60 seconds. Set
`MAX_CONTENT_LENGTH`, `MAX_RESPONSE_BYTES`, `RATE_LIMIT_REQUESTS`, and
`RATE_LIMIT_WINDOW_SECONDS` to tighten those limits.

Ollama has no login, so only UniFile and the computer running Docker can reach
it. To let other computers use it too, set `OLLAMA_BIND=0.0.0.0` the same way
you set `UNIFILE_API_KEY`, then run `docker compose up -d` again. Anyone who can
reach that computer can then use your models, so only do this on a network you
trust.

`unifile verify` and the authenticated `/verify` endpoint maintain a
library-local `.unifile/file_health.json` ledger. The first verification
establishes SHA-256 baselines; later runs report changed, missing, and unstable
files without modifying the source tree. Export a JSON, CSV, or text diff with
`--output`, or schedule a `verify` job through `/jobs` (for example `0 3 * * 0`
for weekly checks) and set its `health_log` path for persistent log export.
Scheduled jobs use local wall time by default; set the job's `timezone` to
`UTC` or an IANA name such as `America/New_York` when the schedule must be
portable. Sunday accepts both cron aliases `0` and `7`, and restricted
day-of-month/day-of-week fields retain standard OR semantics. During daylight
saving changes, nonexistent spring-forward wall times are skipped, while
ambiguous fall-back times are evaluated once per actual offset-aware
occurrence.

### Mobile Companion

Start the read-only companion on demand. UniFile defaults to loopback and
prints a URL with a short-lived bootstrap fragment. Open it from a phone on
the same network and optionally install it as a PWA:

```bash
python -m unifile mobile --library /path/to/unifile-library
```

The bootstrap fragment is exchanged once for a short-lived header-only
session, then removed from the browser address/history. API requests reject
credential-bearing query URLs; sessions can be rotated or revoked by the
client. The companion browses entries, tags, fields, search results, and image
previews. Mobile mode does not expose tag/scan/job writes, keeps paths relative
to the configured library, and generates thumbnails in memory when Pillow is
available. Use `--host 127.0.0.1` for local-only access. LAN binding requires
an explicit acknowledgement and HTTPS reverse proxy:

~~~bash
python -m unifile mobile --library /path/to/unifile-library \
  --host 0.0.0.0 --allow-remote
~~~

`UNIFILE_MOBILE_HOST`, `UNIFILE_MOBILE_PORT`, and
`UNIFILE_MOBILE_SESSION_TTL` configure the bind and session lifetime.

### Collaborative LAN Tagging

For a shared library, initialize a library-scoped administrator and create role-limited tokens locally:

```bash
python -m unifile collab init --library /path/to/unifile-library --user-id admin
python -m unifile collab add-user --library /path/to/unifile-library --user-id editor --role editor
python -m unifile collab add-user --library /path/to/unifile-library --user-id viewer --role viewer
python -m unifile serve --library /path/to/unifile-library --collaborative --host 0.0.0.0 --port 8787
python -m unifile collab search http://server:8787 --user viewer --token TOKEN --query "tag:important"
python -m unifile collab tag http://server:8787 --user editor --token TOKEN --entry-id 42 --tag important
```

The server stores only SHA-256 token hashes in `.unifile/collaboration.json`. Viewers can search, editors can apply existing tags, and administrators can manage tags, per-tag role ACLs, rules, users, and the audit log. `tag:confidential` is administrator-only by default. Tag writes use per-field timestamps and return a `409` conflict with the current version when a stale client write loses.

### JSON scan plan format

`--output-json <path>` writes a plan file after the scan completes. Use it
to integrate UniFile with other tooling (e.g. feed plans into `jq` / an
approval queue / a CI job):

```json
{
  "version": "1",
  "timestamp": "2026-04-22T14:30:00",
  "source": "C:/Users/You/Downloads",
  "mode": "PC File Organizer",
  "items": [
    { "name": "invoice.pdf", "src": "...", "dst": "...",
      "category": "Documents", "confidence": 90, "method": "extension",
      "size": 45312, "selected": true, "status": "Pending" }
  ]
}
```

## Prerequisites

- **Python 3.11+** (the portable ZIP brings its own)
- **8 GB RAM** minimum (for Ollama LLM models)
- **~5 GB disk space** for the default `qwen2.5:7b` model
- **Internet connection** only when you choose to install dependencies, download AI models or, from source, turn on face recognition
- Works without Ollama by falling back to the rule-based engine

Install optional dependencies with `pip install -e ".[full]"`. Missing optional packages disable their related feature instead of triggering runtime installs. `pyproject.toml` is the dependency source of truth; parser-heavy optional packages use audited lower bounds and `requirements.txt` delegates to the runtime/dev extras.

On Linux and macOS the `full` and `ocr` extras bring RapidOCR, with its models in the package, so nothing is downloaded later. It reads Latin and Greek letters, Chinese and Japanese. For other scripts, install Tesseract with the languages you need and pick it in the OCR Indexer.

For local semantic embeddings, install `pip install -e ".[onnx]"` (or `.[onnx-gpu]` instead for the CUDA runtime) and place an exported `all-MiniLM-L6-v2` ONNX graph (`model.onnx`) plus `tokenizer.json` under `%APPDATA%\UniFile\models\all-MiniLM-L6-v2` (or select another folder in Semantic Search Settings). Auto mode prefers CUDA when available, falls back to the ONNX CPU provider, and then uses Ollama when no local graph is present.

For optional semantic duplicate detection, use the same ONNX extra and select the **Semantic duplicates (CLIP/SigLIP)** option in Duplicate Finder. Choose a local exported image graph named `model.onnx` or `vision_model.onnx`; it must accept NCHW float32 `pixel_values` and return one `[batch, embedding]` vector per image. The default cosine threshold is `0.92` and can be changed in the dialog. UniFile never downloads the image model or requires PyTorch for this feature.

For workflow scripts, open **Tools → Plugins**, create or edit a script in the embedded editor, validate it, and explicitly choose **Trust & Enable** before it can run. Scripts live under `%APPDATA%\UniFile\plugins` and declare `Workflow-Hook: on_scan_item` or `Workflow-Hook: on_apply` in their module docstring. The restricted `unifile.script` API exposes `item`, `classifier`, `tag_library`/`library`, `file_ops`, and `log`; imports and arbitrary standard-library access are rejected, and each hook runs in a bounded child process. Tag commands are applied only when a Tag Library is open; file-operation commands remain disabled by default unless a host supplies explicit allowed roots.

Manifest-backed plugins live in a folder containing `plugin.yaml` and a Python entrypoint. Manifest v2 declares a stable `id`, display name/version, a list or mapping of supported hooks to public function names, bounded `capabilities`, `resources` (`timeout_ms`, `max_output_bytes`, and `max_items`), and an `isolation` mode. v2 entrypoints default to a spawn-isolated process; the supervisor bounds JSON payloads, reaps timed-out children, and keeps high-risk hooks out of in-process execution. **Tools → Plugins** shows the capability/resource contract and the capability diff before Trust & Enable. v1 or unversioned manifests remain readable, but previously trusted packages require an explicit migration approval and high-risk hooks remain disabled unless moved to process isolation. UniFile validates the YAML and entrypoint path before discovery and includes the declared contract in the trust fingerprint. **Tools → Plugins → Community Plugin Index** reads a bounded HTTPS JSON catalog for browsing only; it never downloads or executes catalog entries.

Outbound provider calls share the bounded `unifile.network` policy: HTTP(S) URLs are validated, responses are size-limited, only safe methods retry, and diagnostics redact credentials and payloads. Provider health counters expose request, failure, timeout, cancellation, and latency totals without retaining URLs or request bodies. Local Ollama endpoints are explicitly scoped to the configured local service.

Provider integrations use the `ProviderAdapter` text/vision contract. The built-in
Ollama, OpenAI-compatible, Anthropic, and Gemini adapters are selected from the
provider configuration, while `OfflineProvider` (also exported as
`FakeAIProvider`) lets tests and embedded callers inject deterministic responses
without network access. `ProviderChain(..., adapters={...})` is the supported
injection point for custom or offline adapters.

Developer checks:

```bash
make dev         # install runtime + dev extras
make deps-check  # verify pyproject/requirements/bootstrap alignment
make test        # deps-check + isolated full pytest; cleans its owned temp tree
python tools/run_tests.py  # direct Windows-safe pytest run (forces Qt offscreen)
python -m pytest tests/test_ui_matrix.py -q  # 206-case pointer-free Qt theme/font/RTL matrix
make cov         # pytest-cov gate: >=60% in classifier, engine, learning, and tag library
make lint        # Ruff
make typecheck   # strict mypy check for public SDK/core engine contracts
make docs        # build SDK API and tutorial docs under build/docs
make translations # extract en.ts, compile maintained .qm catalogs, and validate safety labels
make audit       # pip-audit --local
make release-audit  # artifact-scoped SBOM/license/vulnerability gate for current ZIP/MSI/SDK outputs
make release-contract  # synchronized version surfaces + live CLI/API scan contract
make complexity  # bounded orchestration-module complexity budgets
make benchmark-search  # reproducible disposable-library search and cancellation benchmark
make lock        # refresh requirements-windows.lock, the exact packages in the Windows app (needs uv)
make build       # build the Windows app in a fresh environment from the lock file, then smoke-test it (needs uv)
make build-smoke # rerun frozen smoke/checksum against an existing dist/UniFile/UniFile.exe
python tools/build_msi.py  # build the unsigned per-machine WiX MSI from dist/UniFile
python tools/build_portable_zip.py  # build UniFile-portable-vX.Y.Z.zip and its .sha256 file
make sdk  # build the PyQt-free unifile-sdk wheel under dist/sdk
```

Translation contributors edit the maintained non-English `.ts` catalog under
`unifile/translations/`, then run `make translations`. The command regenerates
the English baseline with `pylupdate6`, compiles `.qm` files with `lrelease`,
and fails on missing/unfinished critical actions, lost placeholders, missing
plural forms, or suspiciously long labels. If Qt tools are not on `PATH`, set
`PYLUPDATE6` and `LRELEASE` to their executable paths before running the
command. The package-data and PyInstaller rules include both `.ts` and `.qm`
files in release artifacts; the offscreen i18n tests also verify Spanish
runtime switching, plural output, and RTL direction handling.

The Windows MSI installs the frozen application under `Program Files`, creates
a Start Menu shortcut, adds the install directory to the system `PATH`,
associates `.unifile` library files, and registers the Explorer context-menu
actions. Windows may request administrator approval for this machine-wide
installation. It is intentionally unsigned; release signing is outside this
project.

The portable ZIP is self-contained and does not install anything. Extract it
and launch `UniFile.exe`; its adjacent `portable.flag` makes the app store
configuration, caches, and databases in `unifile-data` beside the executable.

When enabled, UniFile checks the GitHub Releases API in a background thread
after startup. A newer stable release appears as a Download/Dismiss banner;
UniFile never installs updates automatically. Toggle **Settings → Check for
Updates on Startup** to disable the check; the `disable_update_check` setting
is persisted with the rest of the application configuration.

Embedding hosts can use the isolated `unifile-sdk` project for the core
engine without installing PyQt6:

```python
from unifile_sdk import Classifier, PatternLearner, SemanticIndex, TagLibrary
```

Build it locally with `make sdk` (or `python tools/build_sdk.py`). The wheel
exposes the classification, tag-library, semantic-index, and learning APIs;
desktop UI modules are not part of its public surface.

## Related Tools

[FileOrganizer](https://github.com/SysAdminDoc/FileOrganizer) is the lighter option if you only need folder sorting and cleanup. UniFile is built on it and adds the tag library, folder rules, media lookup and the rest.

## License

UniFile's source code is under the MIT License. See [LICENSE](LICENSE).

The packaged Windows app is under GPL v3, because it contains PyQt6. The ZIP has
a `licenses` folder with that license and the license of every package inside.
