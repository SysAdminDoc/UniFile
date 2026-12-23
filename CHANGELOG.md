# Changelog

All notable changes to UniFile will be documented in this file.

## Unreleased

### Added
- Folder Rules (Settings > Folder Rules). Give a folder its own ordered rules and UniFile sorts it on request or whenever new files arrive. Conditions cover names, kinds, sizes, dates, text inside files, download sites and media details. Actions include move, copy, rename, category folders, Recycle Bin, shortcuts, open, print, run a program and notify. The idea comes from [RoboBasket](https://www.robobasket.com/) and [FolderFresh](https://github.com/Trihedron1240/FolderFresh).
- A live list beside each folder rule of the files it catches, plus a preview of the whole folder where you can untick files before running it.
- An activity log for Folder Rules with search, CSV export, and undo for a whole run or only the files you select.
- Your own tags for Folder Rules, made from part of a file name, with a live example.
- Saved folder layouts, so you can put every file back where it was.
- Seven sets of starter rules, plus import and export. Imported rules never start watching by themselves.
- The `folder-rules` command to preview, run, watch, undo, export and import the same rules without the window.
- `unifile undo` lists recent runs, and `unifile undo --last` puts the files of the newest one back. Moves made by `unifile scan` and `unifile watch` are in the undo history now, next to the ones from the window.
- If UniFile or the PC stops in the middle of a run, the next start says so, and everything that was already moved can be undone.
- Tools > Convert Photos to JPG turns HEIC and WebP photos into JPGs when you ask for it. It never replaces a file, leaves animated and transparent pictures alone, sends the originals to the Recycle Bin and can be undone.
- Projects and installed apps stay in one piece. A folder with a Git repository, a `package.json`, a Visual Studio, Python, Unity, Unreal, Godot or Blender project, or an uninstaller in it is never sorted file by file. Allow any of them one by one in Tools > Protected Paths > Projects and Apps.
- Every scan says what it left alone and why: links, protected folders, unfinished downloads, Office lock files, projects and apps. `unifile scan` prints it and has it in its `--json` output.
- Files that are only in the cloud (OneDrive, Dropbox, iCloud Drive and others) are sorted by name and date, and scans say how many there were. They stay online only. Moving one out of its sync folder is refused, with the reason. `unifile watch` tries such a file again once it's downloaded.
- Folder Rules waits for a drive that isn't connected. The files stay where they are, Activity says which drive they're waiting for, and they're sorted once it's back.
- A watched folder asks first when a run would change more than 25 files. The plan waits under Activity until you choose Run or Skip. You can change the number or turn it off.
- Lists and folders with a name that any folder rule can use. Change one and every rule follows. You can also replace a folder in all rules at once, see which rules it affects first, and undo it.
- Folder rules can use the date, total and vendor on a receipt or an invoice. If a date or total could be read two ways, or the answer could be in a part of the document that wasn't read, the file stays put and you're told why.
- Folder rules read the text in photos and scanned PDFs, right on your computer. Windows does the reading with the languages you've added in its settings, and RapidOCR does it on Linux and macOS. A file whose text can't be read stays put and you're told why.
- Each folder rule can set how many pages of a document it reads. The live list shows the text it found and whether it came from a scan.
- Folder rules can compress a file to a ZIP or extract an archive. Neither replaces a file, both can be undone, and the original stays unless the rule recycles it. Files from a downloaded archive keep Windows' warning.
- `--tray` starts UniFile in the system tray, and Folder Rules has a switch to start it there when you sign in to Windows.
- The duplicate finder follows your own Keep Rules to decide which copy stays, by folder, resolution, bitrate, format, size, date or path length. Every group shows the rule that decided.
- Saved Scans opens your last ten duplicate scans again with their ticks. Files that haven't changed since aren't read a second time.
- Folders that match all the way down show up as one duplicate. Compare with Library lists what a folder has that your library doesn't, what's different and what you already have.
- With FFmpeg installed, the duplicate finder spots re-encoded and trimmed copies of a video and shows their frames side by side. It never ticks them for you.
- Subtitles, `.nfo`, `.lrc`, `.xmp` and `.aae` files, the video half of a Live Photo and the picture folder of a saved web page move with their main file. They get its new name, and one undo brings them all back. This works in every sorting mode, Folder Rules, `unifile scan` and `unifile watch`. A subtitle on its own is still sorted by itself, and so is one that a folder rule asks for by its extension.
- Tools > AI & Intelligence > XMP Sidecars saves the category and tags of every file you organize in a small `.xmp` file next to it, and the names of people in a photo if you want. The files themselves never change, and one undo takes the sidecars back.
- When Windows, Qt or a photo library makes UniFile crash, the crash log gets the details and the next start tells you. Export Diagnostics includes them with your folder names taken out. Nothing is sent anywhere.

### Changed
- XMP Sidecars takes the place of the old Metadata Embedding window, whose switch did nothing.
- UniFile needs Python 3.11 or newer when you run it from source. The Windows app brings its own.
- The libraries that open photos, PDFs, archives and Photoshop files start at newer, fixed versions.
- The portable ZIP is about half the size, 325 MB instead of 627 MB.
- Face recognition uses two new models, YuNet and SFace, that anyone may use for anything. It mixes up far fewer people, takes about a quarter of the time and no longer needs dlib.
- People you've already named keep their names. The next photo scan learns their faces again, and the Face Library shows anyone it couldn't read.
- The packaged Windows app is under GPL v3 because it contains PyQt6. The source code is still MIT. The ZIP has a `licenses` folder with the license of everything inside it.
- The ZIP's checksum file has the same name as the ZIP, with `.sha256` at the end.
- The Ollama status is checked every 30 seconds while the window is open, also for Ollama in Docker or on another PC. Setting up Ollama and downloading a model only happen when you ask for it.
- With Docker, only UniFile and the computer it runs on can reach Ollama. Set `OLLAMA_BIND=0.0.0.0` if you want to share it. The Ollama version is fixed too, so it won't change by itself.

### Removed
- EasyOCR and PyTorch, along with the closed-source Intel libraries that came with them.
- The Nexa SDK backend. The package it needs changed and it could no longer load a model. If you had it turned on, UniFile tells you once and uses Ollama.

### Fixed
- Reading a file's Windows details (title, author, comments, tags and rating) no longer starts PowerShell. A file with an unusual name could make it run something else, so please update if you sort files from other people. Scans are also faster, since each file used to wait a second or two.
- Windows ratings show up as 1 to 5 stars.
- Tags, titles, names inside archives, AI answers and online results are shown letter for letter. UniFile used to treat HTML in them as HTML, so a picture tag could make it load a file from another computer.
- Names with `<` or `&` in them no longer break the exported HTML report.
- Protected folders with letters like `ë`, `Ł` or `写` in their name stay protected after a restart.
- If your list of protected folders is ever damaged, UniFile tells you and moves nothing until you've saved a new one. The damaged file is kept next to it as `protected_paths.json.bad`.
- The inbox, saved action plans, plugins and folder rules that waited for your answer check the protected list again right before they move something. Organize also skips a folder that has a protected one inside.
- Settings survive a power cut or a full disk. Categories, rules, profiles, corrections, watch jobs, server users and everything else you've set up are saved in one step with a spare copy beside them. If a file is ever damaged, UniFile loads the spare copy, tells you what it restored and keeps the damaged file with `.bad` at the end of its name.
- UniFile no longer says a profile or preset was saved when the save failed.
- Merging a tag keeps its rules, siblings, aliases and the tags under it, and the old name stays as an alias. Merging a tag that implied another one used to fail, and nothing in the tag library worked after that until a restart.
- A tag library change that fails is taken back completely and tells you why.
- If a lost file already has a new entry in the tag library, Relink offers to join the two, so its tags, rating and notes aren't lost. The Broken Links list has Relink in its menu now.
- Tags that start with a letter like `É` or `Ä` are found again. Each file used to get its own copy of the tag.
- A tag can't be renamed to a name that's taken. It used to make both of them unusable.
- Scheduled scans can use a named time zone like `America/New_York` on Windows. It used to be refused unless another program had installed the time zone data.
- Saving tags or a rating to an `.xmp` file keeps the color label and capture date that Lightroom wrote there. The old category goes away when you pick another one.
- An `.xmp` file that's damaged is left as it is. Saving tags used to replace it, along with everything another app had put in it.
- Tags saved after a scan go along when the file is moved. They used to stay behind in the old folder.
- The photo map works again, and it works offline. Scan a folder with geotagged photos and click Map to see where they were taken. Nearby photos share a marker, and clicking a photo opens it. The map comes with the app, the ZIP included, and it doesn't connect to anything.
- A folder rule that copies or zips a file and then recycles it checks that an earlier copy is still there, with the same content, before the original goes.
- Moving files out of the inbox and undoing it no longer leaves tag files behind.
- You can stop a duplicate scan at any point and keep what it found. Files another program has locked are listed as unreadable.
- A video with cover art shows its own size and format, not the picture's.
- Video details, Windows file properties and scheduled tasks keep letters from every alphabet. Some names used to come out garbled or left the details empty.
- Moving duplicates checks first that the copy you're keeping is still there and still the same.
- Messages at the start and after a scan show at the bottom of the page. In a short window they used to appear below the edge, where nobody saw them.
- The MusicBrainz tagger and Media Lookup share one connection that keeps to MusicBrainz's limit of one request per second. Songs by more than one artist show "Queen & David Bowie" and no longer "QueenDavid Bowie". A lookup that failed says why, where it used to say "No match".
- An error in a background task could crash UniFile while it was showing the error message.
- Export Diagnostics could leave part of a folder name in when a log was long.
- The main window fits a 1280x800 screen. Options, buttons and column titles that were cut off or on top of each other have their own room, and a short window scrolls instead of squeezing the results to a single row.
- After a scan, a short window moves down to the results by itself. The overview above them is readable again, and every second row is no longer white in the dark themes.
- "Scan & Categorize" and other names with "&" show it.
- The main window said "AI Ready" when Ollama was off or had no model. It shows the real state now, with what to do about it.
- Scanning a folder turned its HEIC and WebP photos into JPGs, deleted the originals and overwrote any JPG with the same name. Scans don't change files any more, and the two settings behind it are gone.
- `--dry-run` really moved folders in the Categorize and Smart Rename modes. It moves nothing in any mode now and prints what would go where. The files stay in the list, so you can still apply them.
- Moving several files with the same name into one folder kept only one of them. All of them are kept now, with a number added to the name. This affected Move to folder in the duplicate finder and scripts that move files.
- Merging two folders replaced the older of two files with the same name, and undo then moved files that had been there all along. Both versions stay now, identical files are kept once, and undo restores both folders exactly. Two After Effects folders renamed to the same name no longer lose a project.
- Replacing a duplicate with a hard link could lose the file when the link failed. The link is made and checked first now, only after comparing the files byte by byte, and look-alike photos are never linked. It can be undone.
- The duplicate finder listed a file as its own duplicate when a folder was also reachable through a junction or a mounted drive, so deleting the "copy" deleted the only one. Each file counts once now. Files that are already hard linked say so and no longer count as wasted space.
- Duplicates can't be deleted, moved or linked when every copy in a group is ticked. The group turns red so you can pick the one to keep. A copy also stays when the file you're keeping has changed or gone since the scan.
- Undo takes files back out of the Recycle Bin, both for duplicates and for folder rules.
- When a Natural Language Rules plan failed and some files couldn't go back, their holding folder was deleted with the files in it. It stays now, and the window has a button that opens it.
- Read-only files can be moved to another drive.
- Undo no longer moves a file that you changed after the move. It leaves that file where it is, lists the reason and undoes the rest. History from older versions opens and undoes too.
- Scans, duplicate checks, folder merges and previews no longer download files that are only in the cloud just to look at them.
- Moving a folder out of OneDrive or another sync folder could leave online-only files behind as empty shells that never open again. UniFile stops and tells you to make them available offline first.
- Every tool goes through folders the same way now. Unfinished downloads and Office lock files are never sorted, junctions and links to other folders are never followed, and protected folders are left out. Some tools used to miss one or more of these.
- PC Files listed a folder and also the files inside it when the scan depth was 1 or more. Applying moved the folder first and then failed on each file. A folder is only listed when nothing inside it is.
- A duplicate scan that failed said "No duplicates found". It shows the error now.
- The camera details and the rotation of a WebP photo survive the conversion to JPG, and so does the date the file was created. A picture that's too big no longer stops the rest.
- Saving a file at the very moment it's being moved to another drive no longer loses what you saved.
- Undo gets the right file back from the Recycle Bin when several files with the same name went there.
- Undo no longer moves a different folder that has since taken the same name.
- The first start after a crash no longer fails when one of the files is open in another program. It tries again at the next start.
- The Face Library opens again. It used to crash.
- Close-ups, small faces in group photos and photos lying on their side are recognized.
- Tools > OCR Indexer reads the files in your library, and you can search for the text it finds with `field:file_text=invoice`. Its button did nothing before.
- "Date taken" for JPEG photos now comes from the moment the photo was taken. It used to be the date the file was last edited.
- The "Auto-apply" box in Watch Mode now works. It had no effect before. It only moves high-confidence results.
- Watch Mode no longer cancels a scan that's already running, and it handles several changed folders one after another.
- Conditions in the classification rule editor can be changed after you add them, and four size and age comparisons and two list comparisons are now offered. Closing the editor keeps the rule you were editing.
- Seven command palette entries that never showed up are back: Tag Library, Media Lookup, Virtual Library, Statistics, Duplicates, Cleanup and Undo History.
- Media Lookup made the main window taller than a 1080p screen. Its details pane scrolls now.
- The AI, photo and undo history windows fit a 1280x720 screen. The AI settings used to draw controls on top of each other. They have two tabs now, Model and Options.
- Opening the AI settings and saving them replaced your own temperature, answer length and batch size with the preset's. Presets are only applied when you pick one.
- Saving the AI or photo settings only changes what you changed. A value the window can't show, such as a batch size over 25, was replaced, and place names were switched off for good while their package was missing.
- Downloading a model in the AI settings uses the server you typed in, shows how far it is and can be stopped. It goes on if you close the window. A download that broke off used to count as finished.
- The AI settings no longer freeze for a few seconds when Ollama is off. They say what to do and link to the Ollama download.
- An Ollama address works without `http://` in front.
- Labels inside cards no longer have a box drawn around each of them.
- Reading video details and adding the Send To shortcut no longer flash a console window.
- Exit in the tray menu always closes the app.
- Looking up where a photo was taken no longer starts a process for every processor core.
- Place names for photos and movie and show details from file names work in the portable app. Their data files were missing.
- Cleanup finds broken shortcuts after a normal install. It needed a package that was never installed.
- Files with an unknown extension are recognized by their content after a normal install on Python 3.12 or newer. That used to need a package nobody was told to install.
- Scanning in the Virtual Library always failed. It works now.
- The preview in the Tag Library shows a thumbnail of a picture and the start of a text file. It only ever showed the file type.
- One damaged or copy-protected book no longer stops the whole book scan.
- `unifile watch` keeps running when its folder goes away for a moment, such as a drive that's asleep. Everything in it used to count as new once it was back. It also leaves a new file alone when its folder turns out to be a project.
- Convert Photos, the book scan and the inbox say so when a folder can't be read, instead of finding nothing.
- PC Files no longer offers to move a folder that has a protected folder or an installed app in it.
- Protected folders are also left alone when you get to them through a junction, a mapped drive or another name for the same place.
- Cleanup listed working shortcuts as broken when their target was on a drive or share that wasn't connected, or had a Greek, Chinese or emoji name. Only shortcuts whose file is certainly gone are listed now, and each one is checked again before it's removed.
- Windows reads a name with a dot at the end, such as `notes.txt.`, as the name without it. UniFile leaves such files and folders alone now, so one of the two can't be taken for a copy of the other.
- The AI status said "AI ready" for a model name without a tag, such as `qwen2.5`, when only another version of it was installed. Ollama refuses that name, so the status now says the model is missing.
- An empty folder that got a file after the scan isn't removed by Cleanup.
- The archive index downloaded archives that were only in the cloud. It leaves them alone now and indexes them once they're on your PC.
- An archive that couldn't be read once was never tried again until it changed. Now it's read again on the next scan.
- Cleanup no longer lists a shortcut as broken when Windows can still find what it leads to after a move or a new name.
- Cleanup leaves a file alone that changed since the scan.
- `unifile watch` stops sorting when another drive takes the place of the one you're watching, and says so. Giving a folder a capital letter doesn't make the files in it new.
- A folder with an installed app in it is no longer moved because there's a project file next to the app.
- A small compressed tar file that unpacks to a huge size no longer holds up a scan.
- Text files saved as UTF-16 or UTF-32 are read correctly. They used to come out as gibberish.
- File Info works in the file organizer and opens with the selected file.
- A damaged or cut-off archive was indexed as if it were empty or complete. The archive index shows an error for it now and tries again next time.

## [v9.3.34] - Roadmap Drain

### Added
- A typed provider-adapter contract with named Ollama, OpenAI-compatible, Anthropic, and Gemini adapters plus an injectable deterministic offline test double.
- Tag Library XMP tag coexistence: standard `dc:subject` keywords are imported on reopen and UniFile-managed tags are updated without modifying source files or removing third-party keywords.

### Fixed
- Cron schedules now honor local/UTC/IANA time zones, Sunday `0`/`7` aliases, spring-forward gaps, and both fall-back occurrences.
- Desktop worker and panel ownership now runs through focused lifecycle, scan/apply, library/media, and cleanup controllers with a checked complexity budget.
- The release metadata/public scan contract and zero-finding Ruff gate are enforced in the checked-in developer commands.

## [v9.3.33] - Action Plan & Ecosystem Drain

### Security
- Tag Library search: FTS5 MATCH queries strip operator characters (*, OR, AND, NOT, NEAR); LIKE queries escape `%` and `_` wildcards.
- Profile/preset names sanitized to prevent path traversal via `../` components.
- Filesystem mount points (drive roots) are now always protected from scan-apply operations.
- Centralized media, AI-provider, Envato, AcoustID, and scheduler SMTP credentials in the OS keyring with environment precedence; legacy plaintext credentials migrate without backups, and jobs/settings never persist passwords.

### Fixed
- Rename templates now render media season/episode numbers with format specs, handle explicit extensions without duplication, use the same engine for live previews, and re-render immediately before file moves.
- Cleanup safe-delete operations now fail closed when `send2trash` is unavailable instead of permanently removing files or folders.
- Tag Library async search worker now creates its own SQLAlchemy Session per thread instead of sharing the GUI thread's Session, preventing crashes and corrupted results.
- ApplyFilesWorker undo log now records the actual destination path after collision renames, not the original (pre-suffix) path — fixes silent undo failures for renamed files.
- ApplyFilesWorker adds rollback on move failure and wraps `run()` in `try/finally` to guarantee the `finished` signal fires (prevents stuck progress dialogs).
- 7z archive peek uses `.list()` instead of `.read()` to prevent out-of-memory on large archives.
- Ratings module connection leak fixed with `try/finally` for close; `bulk_load` chunked to 500 to avoid SQLite variable limit.
- Watch jobs: files changed during RUNNING/FAILED state are re-queued instead of silently dropped; stale FAILED jobs are now purged alongside COMPLETED ones.
- Undo stack and corrections file writes now use atomic `save_json_safe` (tmp-then-rename) instead of raw `open('w')`.
- FTS5 migration detects availability before creating virtual tables; falls back to LIKE on SQLite builds without FTS5.
- Database backup cleans up partial files on failure to prevent corrupt backups from being restored.
- Windows verification now forces the declared PyQt6 offscreen backend, isolates each pytest temp tree, closes SQLite-backed UI resources before teardown, and reports environment cleanup locks separately.
- Release audit now scopes dependency evidence to the current ZIP/MSI/SDK artifacts, emits deterministic hashes and provenance, records purls/license relationships, and uses explicit severity-aware timeout/offline policies.
- Batch LLM classify `num_predict` capped to 16384 to prevent JSON truncation from unbounded token generation.
- Button text contrast fixed across all themes: light-background themes (Catppuccin, Dracula, Nord, High Contrast) now use dark text on accent/green buttons instead of invisible white-on-pastel.
- Danger button uses theme tokens instead of hardcoded dark-theme hex values.
- Theme/font/protected-paths saves converted to atomic `save_json_safe`.
- Ruff import ordering, redundant file-open mode, and late-import findings are
  resolved; `make lint` now exits cleanly across `unifile` and `tests`.
- Extension mismatch scanner expanded to cover `.jar`, `.apk`, `.epub`, `.pptx`, `.odt`, `.cbz` and other ZIP-based formats.
- Removed dead `_OLLAMA_DEFAULTS` / `_OLLAMA_SETTINGS_FILE` from classifier.py.
- Removed duplicate `_conn = None` assignment in semantic.py close().
- Headless scans now use the CLI's canonical action-plan contract, accept explicit
  destination/rule/dry-run/verification options, and keep default scans free of
  hidden file-health writes.
- Mobile and headless API exposure now defaults to loopback, rejects URL tokens,
  uses expiring header-only mobile sessions with rotation/revocation, redacts
  health paths, and enforces security headers and resource/rate limits.
- Outbound HTTP, Ollama, media, metadata, plugin, update, book, collaboration,
  installer, and SMTP calls now use one bounded policy with SSRF validation,
  safe-method retries, response limits, redacted diagnostics, normalized errors,
  and provider latency/failure counters.
- SQLite connections now share one explicit WAL, timeout, foreign-key,
  synchronous, checkpoint, thread-ownership, and disposal policy; tag-library
  migrations/backups and local indexes use the same configured connection path.
- Tag Library search now composes AND/OR/NOT predicates in SQL, uses explicit
  reverse-junction/field/metadata indexes, paginates with stable totals, reports
  FTS fallback/index errors, and cancels SQLite work without stale Qt results;
  `make benchmark-search` provides a reproducible 10,000-entry latency/memory
  and cancellation report.

### Added
- A `make release-contract` gate that synchronizes package, SDK, docs, working-note,
  changelog, launch, and frozen-smoke version surfaces and exercises the documented
  CLI/headless scan action-plan contract against a disposable fixture.
- Cron jobs now accept Sunday as either `0` or `7`, persist an explicit local/UTC/IANA
  timezone, and define spring-forward gaps and fall-back duplicate occurrences.
- Scan/apply worker ownership now sits behind lifecycle/controller facades, while
  library, media-apply, and cleanup panel boundaries have focused contract tests and
  a checked-in complexity budget.
- Pointer-free offscreen Qt regression coverage for the main window and major panels across all themes, 8–20 px fonts, RTL, accessibility metadata, geometry, rendering, and Qt-warning checks.
- Complete English and maintained Spanish Qt catalogs with `pylupdate6` extraction, `lrelease` packaging, runtime locale switching, plural handling, and a release validator for critical action labels and placeholders.
- Versioned tag-library recovery contract with metadata-rich manifests, streaming checksum/SQLite validation, traversal and symlink rejection, secret-redacted config payloads, schema-upgrading restores, atomic staging, rollback, and JSON `backup-verify`/`restore --dry-run` CLI flows.
- Manifest v2 plugin capability/resource contracts with capability-diff approval, contract-bound fingerprints, explicit v1 migration approval, spawn-isolated hooks, timeout/output limits, and high-risk in-process hook blocking.
- Shared JSON action-plan validation and transactional apply across natural-language
  rules and `scan --dry-run`, with a GUI diff loader for exported plans.
- YAML plugin manifests with trust-bound discovery, `unifile plugin create`
  scaffolding, and a bounded display-only community index browser.
- A per-module pytest-cov gate and targeted regression coverage keep the
  classifier, engine, adaptive learner, and tag-library modules above 60%.
- Expanded the strict PEP 484/mypy gate to the public classifier, adaptive
  learning, semantic-index, tag-library, and PyQt-free SDK contracts.
- Sphinx API reference and custom-classifier/S3 integration tutorials for the
  PyQt-free SDK, with a warning-clean local documentation build target.
- Strict mypy coverage for the public `unifile-sdk` embedding facade, with a
  dedicated `make typecheck` developer gate.
- Isolated `unifile-sdk` wheel build exposing `Classifier`, `TagLibrary`,
  `SemanticIndex`, and `PatternLearner` without a PyQt6 dependency.
- Background GitHub release checking with a persisted opt-out setting and a
  Download/Dismiss banner that never auto-installs updates.
- Portable ZIP release packaging with an adjacent marker that makes frozen
  builds keep configuration, caches, and databases beside `UniFile.exe`.
- WiX 5 Windows MSI packaging for the frozen build, including a per-machine
  Start Menu shortcut, system `PATH` entry, `.unifile` file association, and Explorer
  context-menu registration.
- Qt-free `unifile scan <path>` command with JSON plans, source-local rule evaluation,
  collision-safe category moves behind explicit `--apply-rules`, dry-run support,
  confidence filtering, and configurable destination roots.
- Qt-free `unifile tag --query` shell search with bare-term `AND`/`OR` tag syntax,
  advanced selector support, bounded results, and API-shaped JSON output for `jq`.
- Qt-free `unifile watch` recursively settles new arrivals for 500 ms before
  classification, supports review-only or collision-safe apply mode, and flushes
  pending work on `SIGINT`/`SIGTERM`.
- Qt-free `unifile report` exports category distributions and bounded file lists
  as escaped HTML, dependency-free PDF, or JSON with atomic output writes.
- File inspector Related Files panel now ranks shared tags, photographer, date
  range, and filename-pattern matches, with symmetric durable manual links.
- Large PC File Organizer results now use a paged `QAbstractTableModel`/`QTableView`, and the thumbnail grid uses fixed-size `QListView` delegates with visible-item thumbnail loading instead of one widget per result.
- Shared thumbnail previews now use a bounded SQLite-indexed filesystem cache with read-only `mmap` access, LRU eviction, and a configurable cap under Settings → All Settings → System → Thumbnail Cache; the PC grid, file preview, command palette, Tag Library, Collections, and Duplicate Finder share the store.
- Rule-based PC scans now fan out local classification across a bounded set of QThread workers while preserving result order, incremental-cache behavior, and cancellation; LLM requests remain on the serialized worker path.
- Background scanners now share a cancellation-aware I/O throttle with a 2 ms default yield and battery-power pause; pacing, power polling, and the battery policy are configurable in Settings → System.
- SQLite WAL transaction replay now journals every apply operation, supports newest-first last-N restoration, and exposes the replay control in Undo Timeline while keeping the legacy JSON history synchronized.
- Checkpointed PC scans now persist completed results to SQLite in 500-item batches, automatically resume matching interrupted scans, and discard the checkpoint after a successful run.
- Disk-space protection now preflights AEP renames, folder categorization, and PC file moves, reserves cross-volume copy bytes, and exposes a configurable 500 MB default floor in Settings → System.
- Cleanup Sweep: review empty folders, zero-byte files, and broken shortcuts in one pass, then move selected candidates into the existing Undo Timeline-backed UniFile Recovery quarantine.
- RAW photo families: recognize camera RAW formats, collapse same-stem RAW+JPEG captures into one logical scan item, move both members together with undo records, and use RAW EXIF first with JPEG fallback fields.
- Kodi/Plex NFO sidecars: save normalized movie, TV episode, music-video, and book metadata beside local media from the Media Lookup panel or the headless `nfo generate` command, with Tag Library field mapping and atomic writes.
- Subtitle and chapter sidecars: review OpenSubtitles `.srt`/`.ass` matches, download selected releases beside local media, and save atomic TMDb-derived `.chapters.json` metadata with explicit OpenSubtitles credential fields.
- Raw Metadata Inspector: enumerate EXIF, XMP, ID3, mutagen, and PDF fields, preview edits before writing, preserve source bytes with atomic format-specific updates, and restore the last write from a durable backup.
- Cover art fetcher: validate and cache TMDb, MusicBrainz Cover Art Archive, and OpenLibrary images, then atomically embed missing artwork into MP3, FLAC/Ogg, MP4/M4A, and EPUB files with backup restore.
- Custom Field Schemas: define per-library text, date, currency, status/enum, and checkbox fields with validated entry editing in the Tag Library.
- Media Lookup parity: add TVDB → TMDb → TVMaze TV fallback, OpenLibrary → Google Books book/audiobook lookup, and MusicBrainz audio search with normalized detail cards, artwork, IDs, and Tag Library payloads.
- Color Palette Search: index dominant image colors in each Tag Library and search them with `color:<name>` or natural “predominant … tones” phrases, with a reindex action and accessible dominant-color swatch picker for existing images.
- Multiple Libraries: switch registered Tag Libraries from the sidebar while keeping each library's Ollama settings, rules, and theme preference scoped to its own `.unifile` folder.
- Natural Language Rules: compile one plain-language routing request into a validated local action DAG, preview exact file moves, and apply only after explicit approval with collision-safe destinations and undo operations.
- Native Anthropic Messages and Google Gemini `generateContent` adapters with text/vision support, structured JSON requests, provider-specific authentication, and token accounting in the fallback chain.
- Provider adapters now share an explicit text/vision contract, named backend factories, and a deterministic `OfflineProvider`/`FakeAIProvider` test double that can be injected into `ProviderChain` without network access.
- AI Provider Health dashboard with local latency/error history, background reachability probes, token totals, optional estimated token cost, and per-provider latency sparklines.
- Batched vision inference now queues up to 32 images per multimodal request, preserves indexed result order, and retries failed images individually before rule fallback; the batch size is configurable in Ollama settings.
- Few-shot correction learning now keeps the 10 most recent manual folder/file category overrides in a local JSONL store, safely quotes them in Ollama/provider prompts, and includes them in rules-bundle export/import.
- Confidence tiers now label every classification as Auto-apply, Suggest, or Skip, support per-profile threshold overrides in Settings, and restrict scheduled unattended applies to the high-confidence tier.
- Batched LLM inference now uses a validated default batch size of 10, exposes the safe 1–25 range in Ollama settings, and preserves per-model overrides with chunk-level failure isolation.
- Voice Control: add an offline command grammar for tag, scan, and media-search actions, optional Whisper transcription for existing audio/video files, opt-in provider fallback, review-before-apply execution, and a configurable `Ctrl+Shift+V` activation shortcut.
- Existing Tag Library capabilities are now reflected as complete roadmap work: cached Smart Views, XMP sidecars, post-scan category auto-tagging, and persistent 1–5 star/review flags are all available in the live UI and APIs.
- Archive scans now best-effort populate the semantic embedding index with stable archive/member metadata, while semantic results remain read-only breadcrumbs; Extract + classify uses the configured AI provider chain before the local fallback and reports semantic-vector coverage.
- Tag implication and sibling rules now persist in the tag library, propagate through tag application and query-time search expansion, round-trip through tag packs, and are manageable from the Tag Library context menu.
- Batch Metadata Editor: review current XMP/EXIF values, edit checked rows with conflict highlighting, write safe UniFile XMP sidecars for RAW and other formats, and undo whole batches or the active field from the existing embedding log. The Raw Metadata Inspector adds format-level EXIF, XMP, ID3, mutagen, and PDF field editing with preview-first writes and backup-based undo.
- Tag Library tags now round-trip through adjacent XMP sidecars: standard `dc:subject` keywords are imported on reopen, UniFile-managed tags are updated without removing third-party keywords, and source files remain untouched.
- Collections / Visual Boards: durable non-hierarchical collection columns now show thumbnail and metadata cards, accept the Tag Library selection without moving files, and export collision-safe ZIPs or explicit symlink folders.
- Multi-root Tag Libraries: attach secondary drives and shares, see online/offline/read-only root status, relink moved secondary roots, and remove only empty roots without touching files.
- Cloud Remotes: optional rclone profiles provide read-only JSON listings, size/extension-filtered local downloads, and explicit non-overwriting XMP sidecar sync-back; native sync-folder scans report and skip non-hydrated placeholders.
- Semantic embeddings: add optional local ONNX Runtime backends with CUDA-to-CPU fallback, batched mean pooling, Auto/ONNX/Ollama selection, and persisted model/provider settings while preserving the existing Ollama path.
- Semantic duplicate detection: optionally batch-encode local CLIP/SigLIP-compatible ONNX image models, cluster cosine matches at a configurable threshold, and review them in a dedicated Duplicate Finder tab without replacing exact or perceptual-hash results.
- Workflow scripting: add a trusted, AST-validated `unifile.script` API with a child-process timeout watchdog, serializable tag/file-operation commands, and an embedded Plugin Manager editor with validation and live debugger output.
- YAML plugin manifests: discover validated `plugin.yaml` packages with manifest-bound trust fingerprints, generate scaffolds with `unifile plugin create`, and browse a bounded HTTPS community index from Settings → Plugins.
- Headless deployment: add a Qt-free Flask API with API-key auth, reviewable scan plans, tag/search/report routes, cron scan/tag jobs with optional change digests, an admin status page, and a Docker Compose + Ollama template.
- TagStudio interoperability: add read-only SQLite import, additive TagStudio-compatible export, field/tag hierarchy preservation, cached thumbnail transfer, CLI commands, and Tag Library panel actions without modifying source files.
- Book Library: add EPUB/PDF/MOBI/AZW3 scanning, local metadata extraction, optional cached OpenLibrary/Google Books enrichment, deterministic genre/language/series/reading tags, and non-destructive Calibre `metadata.opf` export.
- Video Project Awareness: add read-only `.aep`, `.prproj`, `.drp`, and `.fcpbundle` media-reference discovery, shared/orphan/missing Project Audit reporting, CLI output, and explicit project metadata/tag application to resolved library assets.
- Mobile Companion: add an on-demand token-protected read-only LAN PWA with tag-library browsing, search, relative paths, in-memory image previews, installable manifest, and service-worker shell caching.
- Collaborative LAN Tagging: add library-scoped hashed user tokens, admin/editor/viewer permissions, administrator-only confidential-tag visibility, per-field write conflicts, shared rule/tag management, audit events, and CLI/server workflows.
- File Health Monitor: add persistent streaming SHA-256 baselines, expected-change acknowledgement, changed/missing/unstable-file diffs, JSON/CSV/text log export, headless `/verify` and scheduled verify jobs, CLI verification, and a dashboard-integrated integrity diff dialog.
- PC File Organizer timeline: add a Created/Modified date histogram with accessible From/To scrub controls, combined text/face/date filtering, and safe visibility for undated files.
- Keyboard Shortcuts dialog: review and rebind every application action from Settings, persist custom bindings, disable entries by clearing them, and reject duplicate or Windows-reserved combinations before saving.
- Keyboard navigation now spans the main results, Tag Library, and Virtual Library surfaces; tree containers toggle with Space/Enter, leaf activation is routed to the owning panel, and arrow-key navigation remains native.
- Quick Capture inbox sync: a configured folder now receives the system `tag:inbox` in an open Tag Library without moving files; dashboard/sidebar counts and a filtered view expose pending files, and the Inbox panel can move selected files into a chosen library destination while clearing the inbox tag.
- Safe archive extraction/repackaging helpers with traversal, link, archive-size, and file-count guards; the Extract + classify profile mode always removes its temporary workspace.
- Tag Library filename search now includes indexed archive members with an `inner file (inside archive)` breadcrumb and read-only preview.
- Scan profiles now persist an archive-content mode: read-only listing index or temporary extraction/classification.
- Ctrl+K now searches current scan files, saved query history, profiles, categories, and commands; file results are capped at five and expose a hover thumbnail preview.
- Smart Views now materialize in the sidebar, cache result paths with update/change metadata, support optional in-app nightly refresh, and export cached results as JSON or CSV.
- Customizable sidebar: drag section headers to reorder Organize, Tools, Library, Smart Views, and Profile, collapse any section, and reset the saved layout from Settings.
- TagSpaces folder metadata (`.ts/tsm.json`) import/export with unsupported-field reporting.
- TagSpaces saved search import/export with round-trip support and unsupported-field warnings.
- Tag Library import/export now includes folder-level tags alongside file sidecars.
- Schema-validated structured outputs for all LLM classify calls (Ollama `format` + OpenAI `response_format`).
- Centralized `ai_request()` helper with retry, backoff, API key redaction, and normalized errors.
- Full tag library backup/restore with SHA-256 manifest (Settings Hub + CLI `unifile backup`/`restore`).
- TagSpaces sidecar import/export wired into the Tag Library GUI with dry-run preview.
- Windows Shell properties (title, author, keywords, rating) merged into file scan metadata.
- Qt translator installed at startup; language picker in Settings Hub System tab.
- RTL layout direction: Settings → Layout Direction now supports automatic Arabic/Hebrew-family locale detection plus explicit left-to-right or right-to-left Qt BiDi layout overrides, persisted across restarts.
- Accessible names and descriptions on major widgets for NVDA/JAWS screen readers.
- Async debounced Tag Library search (300ms settle, QThread worker, stale-query cancellation).
- Bad-extension cleanup analyzer (content/extension mismatch detection via magic bytes).
- Windows-friendly `python tools/dev_tasks.py` task runner mirroring Makefile.
- Frozen-build Qt-binding isolation preflight (fails before PyInstaller on conflicting bindings).

### Changed
- The Accessibility font-size control now enforces the documented 8–20 px range, including clamping older saved values.
- Main navigation and organizer controls now expose stable screen-reader names/descriptions and an explicit sidebar-to-workspace tab chain.
- `[full]` extra no longer pulls `cmake`, `dlib`, `face_recognition`, `nexaai`. Use `[face]` or `[nexa]` explicitly.
- Bootstrap no longer tries `--break-system-packages`; reports virtualenv/pipx guidance on failure.
- All SQLite connections (archive_indexer, ratings, semantic) consistently use WAL mode + busy_timeout.

- FTS5 virtual tables and sync triggers for tag name and entry filename search (migration v2).
- Zone.Identifier NTFS stream reader for download provenance (`source_url` auto-populated on Windows).
- Mark-of-the-Web risk label shown in Tag Library file preview for internet-downloaded files.
- Release audit tooling: `make release-audit` / `python tools/release_audit.py` generates SBOM, license inventory, vulnerability report, and checksums.
- Rendered UI smoke screenshot tests for Tag Library, Settings Hub, and Cleanup panels (3 new tests).

### Removed
- Tracked debug outputs (`audit2.txt`, `cats.txt`, `smoke86_out.txt`) from repo root.

## [v9.3.31] - Parser Dependency Audit

### Added
- Dependency-manifest regression tests for parser-heavy optional extras and audited minimum versions.
- Explicit `rarfile` and `py7zr` optional dependencies for archive metadata readers.

### Changed
- `[full]`, `[media]`, and `[ocr]` extras now require patched lower bounds for image, document, archive, media, OCR, and YAML parsers.
- Legacy opt-in dependency bootstrap now installs versioned package specs, detects case-sensitive imports such as `PyQt6`, and upgrades old installed parser packages below the audited floor.
- Replaced the invalid `acoustid` package requirement with `pyacoustid`, which provides the imported `acoustid` module.

## [v9.3.30] - Frozen Build Release Gate

### Added
- Checked-in PyInstaller runtime hook for frozen multiprocessing/startup safeguards.
- `tools/smoke_pyinstaller_build.py` to verify frozen `--version`, `classify --json`, GUI startup, and SHA-256 sidecar generation.
- `make build-smoke` and regression tests covering the frozen-build gate wiring.

### Changed
- `make build` now cleans stale artifacts, builds with PyInstaller, runs frozen smoke checks, and writes the checksum only after smoke passes.

## [v9.3.29] - Content Rules, Watch Jobs, TagSpaces Sidecars

### Added
- `content` and `has_ocr_text` rule condition fields in the classification rule engine.
- `extract_file_text()` helper for inline text extraction from plain text files and digital PDFs (pdfminer).
- Content rules resolve from OCR metadata (`ai_summary`), vision OCR text, or inline file reading — no LLM required.
- Rule editor dialog now exposes `content` and `has_ocr_text` fields for Paperless/Hazel-style document routing.
- Durable watch-mode job queue (`unifile/watch_jobs.py`) with file-settle checks (size/mtime stability before scan).
- Watch jobs persist across app restarts; stuck-in-running jobs recover on startup.
- Failed scan jobs retry up to 3 times before moving to failed state.
- Watch History dialog gains a Job Queue section with retry/dismiss controls for failed jobs.
- Duplicate Finder shows file count, skipped count, and scan criteria when no duplicates are found.
- Cleanup panel shows category-specific "appears clean" messages on empty scan results.
- TagSpaces `.ts` sidecar import/export module (`unifile/tagspaces.py`).
- Bidirectional TagSpaces sidecar support: read/write `.ts/*.json`, dry-run import preview, directory scanning, tag color mapping, and library import/export.
- Windows Property System metadata bridge (`unifile/win_properties.py`): reads Shell properties (title, author, subject, comment, keywords, rating) as read-only fields during scan via PowerShell.
- Conflict-safe metadata merge: shell properties that conflict with existing metadata are stored with `_shell_` prefix.
- Qt i18n infrastructure (`unifile/i18n.py`): locale loader, language switching via settings or `UNIFILE_LANG` env var, QTranslator integration, and `unifile/translations/` directory for `.qm` catalogs.
- 71 new regression tests across content rules, watch jobs, no-result outcomes, TagSpaces sidecars, Windows properties, and i18n.

### Changed
- SECURITY.md now references "latest release (currently 9.3.x)" instead of stale "9.0.x".
- CONTRIBUTING.md release section updated to local-build workflow (removed stale GitHub Actions reference).
- ROADMAP.md developer ecosystem section no longer references GitHub Actions CI matrix.
- Watch mode now uses settle-checked job queue instead of raw delay timers.

## [v9.3.28] - PyInstaller Build Smoke

### Added
- PyInstaller runtime hook and startup freeze guard before UniFile imports.
- `make build-smoke` to run frozen `--version`, `classify`, and GUI-start checks against `dist/UniFile/UniFile.exe`.
- SHA-256 sidecar generation for the frozen executable after build smoke passes.
- Regression tests for the PyInstaller runtime hook and frozen-smoke command coverage.

## [v9.3.27] - Redacted Diagnostics Bundle

### Added
- Redacted support diagnostics ZIP export from Settings > Tools.
- Diagnostics bundle with version/platform summary, AI/media provider status without key values, and recent crash/audit/watch logs.
- Redaction helpers for local paths, API keys/tokens/passwords, bearer tokens, and email addresses.
- Regression tests proving text, JSON, and ZIP exports redact sensitive values.

## [v9.3.26] - Dependency Manifest Convergence

### Added
- Dependency manifest validator for `pyproject.toml`, `requirements.txt`, and bootstrap package probes.
- `make deps-check` and `make audit` developer targets.

### Changed
- `requirements.txt` now delegates to pyproject extras instead of duplicating package lists.
- `make dev` installs runtime and dev extras, and `make test` runs manifest validation before pytest.
- Main-window Qt smoke tests now require `pytest-qt` instead of skipping when it is missing.

## [v9.3.25] - Versioned Tag Library Migrations

### Added
- Versioned tag-library SQLite migrations using `PRAGMA user_version`.
- Online SQLite backups before existing tag-library databases are migrated.
- Integrity checks before and after migration, with backup restore on migration failure.
- Regression tests for legacy database upgrades, new database stamping, and failed migration rollback.

### Changed
- Tag-library startup now runs deterministic migration steps instead of ignoring `ALTER TABLE` errors.

## [v9.3.24] - User-Owned Media API Keys

### Added
- Media Lookup provider key fields for saving TMDb and OMDb credentials in UniFile app data.
- Provider status reporting for missing, environment-sourced, settings-sourced, and rejected media API keys.
- Regression tests for media key env/config precedence, missing-key short-circuiting, invalid-key reporting, and TVMaze's no-key path.

### Changed
- TMDb and OMDb lookups no longer use embedded shared demo keys; users must configure their own keys or rely on TVMaze for no-key TV lookup.

## [v9.3.23] - Plugin Trust Gate

### Added
- Plugin trust store keyed by plugin path, size, mtime, and SHA-256 fingerprint.
- Plugin Manager trust/untrust controls with trust status and load-error reporting.
- Regression tests proving untrusted plugins are discovered but not executed, changed plugins are disabled, and load errors are surfaced.

### Changed
- Plugin loading now skips untrusted or changed `.py` files instead of executing every discovered plugin in app data.

## [v9.3.22] - Explicit Setup Opt-In

### Changed
- Runtime dependency bootstrap now requires `UNIFILE_INSTALL_DEPS=1` or `--install-deps`; importing UniFile no longer invokes pip by default.
- Startup and LLM scans no longer install Ollama or pull missing models automatically. Missing setup is reported with Settings/manual commands instead.
- Model routing now prefers installed models and only downloads when a caller explicitly opts in.

### Added
- Regression tests covering no-pip import behavior, opt-in bootstrap, no startup Ollama install, and no scan-time model auto-pull.

## [v9.3.21] — Shell Preview Launch

### Added
- `--show-preview` CLI flag for shell-launched scans. After the automatic source scan completes, UniFile opens the existing review preview or before/after comparison when results are available.
- Shell context menu and Send To registrations now launch folders with `--source "<path>" --show-preview`, matching the documented shell workflow.

### Changed
- Removed stale branding markers from the application entrypoint while preserving the existing icon lookup helper.
- Synchronized package, README, and working-note version strings to v9.3.21.

### Fixed
- Tag-library imports now fall back when `typing.override` is unavailable, keeping the test suite green on Python 3.10 and 3.11.
- Cleaned the current Ruff backlog so the configured linter passes across the full repository.

## [v9.3.20] — Force Rescan, XMP Sidecars, Disk Space Protection

### Added
- **Force full rescan checkbox** (`unifile/main_window.py`, `unifile/workers.py`):
  - New **"Force rescan"** checkbox in the scan options bar (files mode only)
  - When checked, bypasses the incremental scan cache — every file is reclassified from scratch
  - Threads through both `ScanFilesWorker` and `ScanFilesLLMWorker` (including LLM fallback)
  - Fresh classifications still update the cache, so subsequent scans remain incremental

- **`_ScanCache.count()` / `_ScanCache.clear()`** (`unifile/files.py`):
  - `count()` returns the number of cached entries
  - `clear()` wipes all entries and returns how many were removed

- **Clear File Scan Cache button** (Settings → Tools tab):
  - Shows the current entry count in a confirmation dialog before wiping
  - Uses direct SQLite access so no open scan worker is required

- **XMP sidecar writer** (`unifile/xmp_writer.py`):
  - `write_sidecar(path, category, tags, rating, flag)` — writes a `.xmp` sidecar alongside the original file
  - Uses only stdlib `xml.etree.ElementTree` (zero new dependencies)
  - If a sidecar already exists, only UniFile-managed fields are updated; third-party fields are preserved
  - Wrapped in standard `<?xpacket ...?>` processing instructions for compatibility with Lightroom, Adobe Bridge, etc.
  - `read_sidecar(path)` — reads back category, rating, tags, flag, and timestamps
  - Right-click any file in files mode → **"Write XMP Sidecar"** (shows "Update" if `.xmp` already present)

- **Disk space protection** (`unifile/apply_mixin.py`):
  - Before starting a file-move apply (not dry runs), checks free space on every destination volume
  - For cross-volume moves (copy+delete), sums file sizes against destination free space
  - For same-volume renames, enforces a minimum headroom threshold (default **512 MB**, configurable via `disk_protection/min_free_mb` QSettings key)
  - If any volume fails the check, shows a `QMessageBox.warning` listing the volume, current free, and required bytes — and aborts

### Changed
- Scan option bar now shows `Force rescan` checkbox alongside `Include Files` / `Include Folders` in files mode
- `ScanFilesWorker.__init__` and `ScanFilesLLMWorker.__init__` accept `force_rescan=False` keyword argument
- `_fallback_rule_based()` in `ScanFilesLLMWorker` forwards `force_rescan` to the fallback `ScanFilesWorker`



### Added
- **Per-file star ratings & review flags** (`unifile/ratings.py`):
  - Rate any file 1–5 stars via right-click context menu → **Rate ★★★☆☆**
  - Set a review flag (Pending / Approved / Rejected) from the same submenu
  - Ratings and flags persist in SQLite (`%APPDATA%\UniFile\ratings.sqlite`)
  - Current rating shown with checkmark highlighting in the Rate submenu
  - After a files scan, ratings bulk-loaded into `it.metadata['_rating']` / `it.metadata['_flag']`

- **`rating:` and `flag:` search tokens** (`unifile/search_parser.py`):
  - `rating:3` — exact match; `rating:>=4` — at least 4 stars; `rating:<=2` — 2 or fewer
  - `flag:approved` / `flag:pending` / `flag:rejected`
  - Tokens resolved against pre-loaded metadata for zero-overhead filtering

- **Keyboard shortcuts** (`unifile/main_window.py`):
  - **Ctrl+S** — start scan (when Scan button is enabled)
  - **Ctrl+T** — focus search bar and select all text
  - **Alt+1–9** — switch profile by index (maps to `cmb_profile` entries in order)

- **Extended tab order**:
  - Previous: source → scan → apply → table
  - Now: source → scan → apply → **search** → **confidence slider** → table

### Changed
- Right-click menu: rating/flag submenu added for all files-mode rows
- `_on_files_scan_done` overridden in `UniFile` (not `ScanMixin`) to call `_load_item_ratings()` post-scan

## [v9.3.18] — Chainable Search Syntax, Query History, Accessibility Annotations

### Added
- **Search query history** (`unifile/query_history.py`):
  - Persists last 20 unique queries to `%APPDATA%\UniFile\query_history.json`
  - Press **Up arrow** in the search bar to cycle backwards through history; **Down** to cycle forward or clear
  - `QCompleter` attached to the search bar — typing shows matching history entries as autocomplete suggestions
  - `add_to_history()` called on `returnPressed`; `clear_history()` exposed for future settings UI

- **Chainable search syntax** (`unifile/search_parser.py`):
  - Token grammar: `name:` `ext:` `cat:` `dir:` `folder:` `path:` `method:` `tag:` `size:` — multiple tokens combinable in one query
  - Example: `ext:pdf,docx cat:invoices dir:2024 size:>10kb`
  - `size:` supports operators (`>` / `<`) and units (`b` `kb` `mb` `gb`)
  - Non-token text remains a plain substring match (filename, path, category)
  - `parse_query(raw)` → `SearchSpec` dataclass; `item_matches(spec, item)` → bool

- **Improved `_apply_filter()`** (`unifile/filter_mixin.py`):
  - Now calls `parse_query()` to detect structured tokens
  - When tokens are present: matches against `FileItem`/`CategorizeItem` properties via `item_matches()`
  - Fixes face-filter row index bug: now uses `_item_idx_from_row()` instead of raw row index
  - Falls back to cell-text scan for rows without a mapped item (backward compatible)

- **Accessibility annotations** (`unifile/main_window.py`):
  - `setAccessibleName()` + `setAccessibleDescription()` on: search bar, confidence slider, file-type filter combo, Scan button, Apply Changes button, results table
  - All screen readers (NVDA, JAWS, Windows Narrator) can now identify and describe these widgets

### Changed
- Search bar placeholder updated to: `Filter… ext:pdf cat:Documents name:invoice size:>1mb`
- PC Files mode placeholder updated to hint at chainable tokens
- Search bar width increased from 280 → 300 px to accommodate longer token queries

---



### Added
- **High Contrast theme** (`config.py`):
  - New `THEME_HIGH_CONTRAST` palette: pure black/white with yellow accents, WCAG AA compliant
  - Registered in `THEMES` dict — automatically appears in the Theme Picker dialog
  - Subtitle added to the theme picker card: "WCAG AA compliant — pure black/white with yellow accents"

- **Configurable font size** (`config.py`):
  - `load_font_size()` / `save_font_size(size)` — persisted to `%APPDATA%\UniFile\accessibility.json`
  - `_build_theme_qss(t, font_size)` now scales base widget, input, button, table, and menu font sizes
  - `get_active_stylesheet()` automatically incorporates the saved font size
  - `_on_theme_changed()` in `theme_mixin.py` uses the active font size when regenerating QSS

- **Accessibility dialog** (`unifile/dialogs/accessibility.py`):
  - Font size slider (8–24 px) with live preview on the main window
  - "Reset to default" link; Apply / Cancel buttons
  - Accessible from: Settings Hub → System → `Accessibility…` and Ctrl+K "Accessibility"

- **Saved Searches / Smart Views** (`unifile/saved_searches.py`):
  - `SavedSearch` dataclass: name, query, category, conf_min, created_at, last_run, result_count
  - `load_saved_searches()`, `add_search()`, `delete_search()`, `update_run_stats()` API
  - Persisted to `%APPDATA%\UniFile\saved_searches.json`

- **Saved Searches dialog** (`unifile/dialogs/saved_searches_dialog.py`):
  - Name + save current filters in one row; list of all saved searches below
  - Apply: pushes query/category/confidence back to the main window; Delete: removes entry
  - Accessible from: Settings Hub → Tools → `Saved Searches…` and Ctrl+K "Saved Searches"
  - Command Palette "Smart View" section: each saved search appears as a runnable command

- **Inbox / Quick Capture** (`unifile/inbox.py`):
  - `load_inbox_config()`, `save_inbox_config()`, `get_inbox_path()`, `is_inbox_enabled()`, `get_inbox_count()` API
  - Persisted to `%APPDATA%\UniFile\inbox.json`

- **Inbox dialog** (`unifile/dialogs/inbox_dialog.py`):
  - Folder picker with live file count; Open Folder shortcut; Clear Inbox / Save buttons
  - Accessible from: Settings Hub → Tools → `Inbox / Quick Capture…` and Ctrl+K "Inbox"

### Changed
- `theme_mixin.py`: `_on_theme_changed()` now calls `load_font_size()` and passes it to `_build_theme_qss()`
- `settings_hub.py`:
  - System tab: added `Accessibility…` button; updated description to mention High Contrast
  - Tools tab: added `Saved Searches…` and `Inbox / Quick Capture…` buttons
- `dialogs_mixin.py`: added `_open_accessibility()`, `_open_saved_searches()`, `_open_inbox()` slots
- `dialogs/command_palette.py`: added Accessibility, Inbox, Saved Searches commands; new Smart View section for saved searches
- `dialogs/theme.py`: added subtitle for "High Contrast" theme in the picker dialog


## [v9.3.16] — Shell Integration, Ctrl+K Command Palette, Archive Indexer

### Added
- **Windows Shell Integration** (`unifile/shell_integration.py`):
  - `Organize with UniFile` context menu on folder right-click (HKCU, no admin required)
  - Background context menu entry (right-click on empty Explorer area)
  - Send To shortcut in `%APPDATA%\Microsoft\Windows\SendTo`
  - CLI: `python -m unifile install-shell` / `uninstall-shell`
  - Settings Hub → System tab → `Shell Integration…` button
  - New dialog (`dialogs/shell_integration_dialog.py`) with live install/uninstall status

- **Ctrl+K Command Palette** (`unifile/dialogs/command_palette.py`):
  - Spotlight-style floating launcher triggered by Ctrl+K or Settings → Command Palette
  - Real-time search across: built-in commands, saved profiles, all categories
  - Arrow-key navigation, Enter to execute, Escape to close
  - Rebuilds command list each open to pick up new profiles/categories

- **Archive Content Indexer** (`unifile/archive_indexer.py`):
  - Indexes files inside `.zip`, `.7z`, `.rar`, `.tar.*` without extraction
  - SQLite cache keyed by (path, mtime, size); only re-scans changed archives
  - `scan_file()`, `scan_directory()`, `search()`, `index_stats()`, `clear_index()` API
  - `ArchiveIndexWorker` QThread with progress/finished/error signals
  - New dialog (`dialogs/archive_indexer_dialog.py`) with directory picker, progress bar, search
  - Accessible via Settings Hub → Tools tab → `Archive Content Indexer…`

### Changed
- Settings Hub: added `Shell Integration…` to System tab; new `Tools` tab
- `main_window.py`: Ctrl+K shortcut + `_open_command_palette()` slot; `Command Palette` menu item
- `dialogs_mixin.py`: `_open_shell_integration()` and `_open_archive_indexer()` slots
- `__main__.py`: `install-shell` and `uninstall-shell` CLI subcommands



v9.3.14's release workflow failed with
`FileNotFoundError: Icon input file D:\a\UniFile\UniFile\icon.ico not found`
during the PyInstaller EXE-assembly step. `UniFile.spec` has declared
`icon='icon.ico'` from the start, but the file was never checked in —
only `icon.png` exists in the repo. Local builds on developer machines
had been succeeding because either an `icon.ico` had been generated
manually at some point, or PyInstaller had been launched from a spec
variant that pointed at the PNG.

Fixed:
- Generated a multi-size Windows `.ico` from `icon.png` using Pillow
  (256/128/64/48/32/24/16). Letterboxed because the source is 1024×516
  rather than square — fine for a first cut; a later pass can crop or
  resvg the source to a square if taskbar clarity suffers.
- Committed `icon.ico` alongside the existing `icon.png`.
- v9.3.14's tag remains on GitHub but has no release attached.
  v9.3.15 triggers the workflow with all assets now present.

## [v9.3.14] — Track `UniFile.spec` in git (v9.3.13 release workflow fix)

The v9.3.13 release workflow failed because `UniFile.spec` — the
PyInstaller entry point — wasn't actually checked into git. The
project's `.gitignore` inherited the generic Python `*.spec` pattern,
which was silently catching the only spec file the release pipeline
needs. The file existed locally across every machine that built a
release manually, but never made it into the repo.

Fixed:
- `.gitignore` — added `!UniFile.spec` negation so the one tracked
  spec file is never re-ignored, even if someone else drops more
  `.spec` files into the repo root.
- `UniFile.spec` — tracked for the first time, carrying the mixin-aware
  `hiddenimports` list staged in v9.3.13.

v9.3.13's tag still exists on GitHub but has no release attached. A
fresh v9.3.14 tag triggers the same workflow with the spec file now
actually present on checkout.

## [v9.3.13] — Release packaging: PyInstaller spec refreshed for new mixins

`UniFile.spec` was last updated before the mixin sweep that started in
v9.3.7. PyInstaller's static analyzer normally picks up
`from unifile.xxx_mixin import XxxMixin` in `main_window.py`, but
explicit `hiddenimports` are the fail-safe — missing entries cause
`ImportError` at first launch of the frozen exe, not at build time.

Added to `hiddenimports`:
- `unifile.theme_mixin`, `unifile.undo_mixin`, `unifile.filter_mixin`,
  `unifile.tray_mixin`, `unifile.watch_mixin`, `unifile.dialogs_mixin`
  — the six mixins extracted between v9.3.7 and v9.3.11.
- `unifile.ui_helpers` (added in v9.3.0).
- `unifile.dialogs.advanced_settings`, `unifile.dialogs.settings_hub`
  — the modules `DialogsMixin` imports lazily inside its methods.
- `unifile.semantic`, `unifile.embedding` — referenced through lazy
  imports in several dialogs.

No code changes. No test changes. Pure packaging metadata catch-up.

## [v9.3.12] — Tab-order / initial-focus audit (keyboard UX)

### Accessibility
Three of the most-visited dialogs got explicit `setTabOrder(...)` chains
and `setFocus()` on the widget a keyboard user is most likely to use
first:

- `ProtectedPathsDialog` — enable toggle → custom list → add-folder →
  add-file → protect-by-name → remove → Save/Cancel. Initial focus on
  the master enable toggle so `Space` immediately locks/unlocks the
  protection layer.
- `PhotoSettingsDialog` — master enable → folder preset → geocoding →
  blur + threshold → scene → face + library button → enhanced
  descriptions → Save/Cancel. Focus on the master toggle.
- `OllamaSettingsDialog` — URL input → model list. Focus on the URL
  input so users can immediately paste / edit the endpoint.

Widget creation order already matched visual order in all three
dialogs, so the explicit `setTabOrder` calls are redundant *today*. The
value is defensive: future layout refactors can shuffle widget creation
without accidentally breaking keyboard nav.

### Tests
- `tests/test_tab_order.py` — three source-level parametrized assertions
  that each audited dialog retains its expected `setTabOrder` and
  `setFocus` calls. Grep-based rather than Qt-live because the
  pytest-qt suite already covers live instantiation; adding another
  expensive per-dialog fixture would just slow the suite down.

### Impact
| Metric | Before | After |
|--------|--------|-------|
| Tests | 354 | **359** |
| Dialogs with explicit tab order | 0 | 3 |
| Ruff violations | 0 | 0 |
| Pyflakes undefined-name | 0 | 0 |

## [v9.3.11] — DialogsMixin: 13 dialog-launcher methods out of main_window.py

### Architecture
Every `_open_*_settings` / `_open_*_dialog` in `main_window.py` had the
same shape: instantiate dialog, exec, optionally log. Thirteen of the
most-self-contained ones are now in a single place:

- `unifile/dialogs_mixin.py` — `DialogsMixin`:
  - Settings & model dialogs: `_open_custom_cats`, `_open_ollama_settings`,
    `_open_ai_providers`, `_open_whisper_settings`, `_open_semantic_settings`,
    `_open_semantic_search`, `_open_settings_hub`, `_open_embedding_settings`,
    `_open_learning_stats`.
  - Rule / plugin / schedule / theme: `_open_schedule_dialog`,
    `_open_plugin_manager`, `_open_protected_paths`, `_open_sort_rules`,
    `_open_theme_picker`.

All the lazy imports (pandas-heavy `CsvRulesDialog`, embeddings-heavy
`SemanticSearchDialog`, etc.) survive the move intact — the mixin keeps
them inside the methods to preserve fast cold-start.

Also caught and cleaned up a stale duplicate of `_open_watch_history`
that was still present in `main_window.py` even though v9.3.10 had
already put the canonical copy on `WatchMixin`. Python's MRO resolved
the main_window copy first, making the WatchMixin version dead code.
Now only the mixin version exists.

### Mixin roster (current)
`UniFile(ScanMixin, ApplyMixin, ThemeMixin, UndoMixin, FilterMixin,`
`       TrayMixin, WatchMixin, DialogsMixin, QMainWindow)` — **8 mixins**.

### Metrics
| File | Lines (before extractions started) | Lines now |
|------|------------------------------------|-----------|
| `main_window.py` | 4121 | **3827** (−294 / −7%) |

### Tests (351 → 354)
`tests/test_main_window_smoke.py`:
- MRO check extended to `DialogsMixin`.
- Method-resolution parametrize covers five representative dialog
  openers: `_open_custom_cats`, `_open_ollama_settings`,
  `_open_settings_hub`, `_open_theme_picker`, `_open_sort_rules`.

Ruff: 0 violations. Pyflakes: 0 undefined names. All tests passing.

## [v9.3.10] — TrayMixin + WatchMixin + `validate-rules` CLI

### Architecture — two more mixins extracted
Continues the mixin sweep. Two more modules:

- `unifile/tray_mixin.py` — `TrayMixin` owns the `QSystemTrayIcon`
  lifecycle: `_setup_tray`, `_on_tray_activated`, `_tray_show`,
  `_tray_exit` (~40 lines).
- `unifile/watch_mixin.py` — `WatchMixin` owns watch-mode toggling:
  `_watch_pause`, `_toggle_watch_mode`, `_open_watch_history`
  (~60 lines). Reads `self._tray` (provided by `TrayMixin`) but never
  mutates it.

`UniFile(ScanMixin, ApplyMixin, ThemeMixin, UndoMixin, FilterMixin,
TrayMixin, WatchMixin, QMainWindow)` — seven mixins now (was three
before v9.3.7). `main_window.py` is down another ~105 lines.

### CLI — `validate-rules <dir>` (new subcommand)
Users can now validate a directory's `.unifile_rules.json` without
launching the GUI:

```
$ python -m unifile validate-rules ./client-project
rules file:  ./client-project/.unifile_rules.json
base rules:  3
include:     pdf-rule, img-rule
inline:      1
effective:   3 rule(s)
names:
  - pdf-rule
  - img-rule
  - local-custom
```

Emits JSON with `--json`. Exit codes are contract:
- `0` — valid (parsed, all `include`/`exclude` names match globals)
- `2` — missing file (or non-directory path)
- `3` — malformed / not a JSON object
- `4` — references an unknown global rule name

Handy for CI of a team's shared project directory: a CI job can run
`validate-rules` on every folder with a `.unifile_rules.json` after a
rule refactor, catching stale `include`/`exclude` entries before they
silently drop rules at scan time.

### Tests — 14 new (337 → 351)
- `tests/test_cli_validate_rules.py` — 8 tests via `subprocess.run`
  covering missing / malformed / ok / unknown-name / non-directory
  / JSON and human output. Uses a tolerant JSON extractor (stdout
  has a `face_recognition_models` import-time banner that can't be
  suppressed without patching the library; the test isolates the
  JSON payload).
- `tests/test_main_window_smoke.py` — parametrize updated to cover
  the three tray methods and three watch methods; MRO assertion
  extended to `TrayMixin` and `WatchMixin`.

### Status
Ruff: 0 violations. Pyflakes: 0 undefined names. All 351 tests
passing.

## [v9.3.9] — FilterMixin extracted (3 more methods out of main_window.py)

### Architecture
Continuing the mixin sweep started in v9.3.7. New module:

- `unifile/filter_mixin.py` — `FilterMixin` with three tightly-coupled
  methods moved together because they share state
  (`txt_search` / `cmb_face_filter` / `sld_conf` → `tbl`):
  - `_populate_face_filter` — builds the face filter dropdown from
    scanned metadata, auto-hides when empty or out of PC Files mode.
  - `_apply_filter` — search + face filter row-visibility pass.
  - `_on_conf_changed` — confidence slider handler; auto-selects/
    deselects rows based on the threshold, sort-safe via
    `_item_idx_from_row`.

- `UniFile(ScanMixin, ApplyMixin, ThemeMixin, UndoMixin, FilterMixin, QMainWindow)`
  — mixin order preserved.
- `main_window.py` shrank by another 70+ lines.

### Tests
`tests/test_main_window_smoke.py`:
- MRO assertion extended to include `FilterMixin`.
- Method-resolution parametrization covers the three filter slots.
- Total slow-suite tests now **14**.

**Total: 337 tests passing** (up from 334).

### Status
Ruff: still 0 violations across `unifile/` and `tests/`.
Pyflakes undefined-name set: still empty.

Three mixins extracted so far (UndoMixin, FilterMixin, and the pre-existing
trio of ScanMixin/ApplyMixin/ThemeMixin). Next candidates from the
continuation prompt: TrayMixin, WatchMixin.

## [v9.3.8] — Per-folder rule overrides

### Feature
A single user can have opinions that differ per-subtree — work clients
with their own filing conventions, a scratch folder where only local
inline rules apply, etc. The existing `.unifile.conf` already handles
per-folder category *mappings*; v9.3.8 adds the missing piece: per-folder
overrides for the **rule engine**.

New optional file: `.unifile_rules.json` in the scan root:

```json
{
    "include": ["rule-name", "..."],   // optional allow-list; if present,
                                       // only globals with matching names survive
    "exclude": ["rule-name", "..."],   // drop globals by name (wins over include)
    "inline":  [                       // extra rules merged in — same schema as
        { "name": "local-pdf",         // the global rules.json
          "priority": 1, "enabled": true,
          "conditions": [{"field": "extension", "op": "eq", "value": ".pdf"}],
          "action_category": "Local-Docs", "confidence": 95 }
    ]
}
```

Malformed JSON or non-dict top-level → silently falls back to the
global rule set. No error. No surprises. Unknown top-level keys are
ignored so the schema can grow.

### API
- `unifile/files.py::load_directory_rules(directory) -> dict | None` —
  file loader with input sanitation. Drops non-string names in
  `include`/`exclude`, drops dicts without `name` in `inline`.
- `unifile/engine.py::apply_rule_delta(base, delta) -> list` — pure
  function that produces a merged rule list. Semantics documented in
  the docstring and pinned by tests. Never mutates the input.

### Worker integration
`ScanFilesWorker.run` calls `load_directory_rules()` once at scan
start, caches the delta on `self._rule_delta`, and logs a summary
(`"Found .unifile_rules.json — include=…, exclude=…, inline=…"`).
The per-item RuleEngine evaluation now goes through
`apply_rule_delta(RuleEngine.load_rules(), self._rule_delta)` so each
file gets the effective rule set.

### Tests — 15 new (319 → 334 total)
`tests/test_per_folder_rules.py`:
- `load_directory_rules` — missing, malformed JSON, non-dict top-level,
  full schema, invalid-entry strip, empty object.
- `apply_rule_delta` — no-delta, empty-delta, include-as-allow-list,
  exclude, exclude-wins-over-include, inline-appended,
  inline-replaces-global-by-name, non-mutation guarantee.
- Loader-to-merger integration round trip.

### Deferred
The continuation prompt called for a "Per-folder rules" tab in the
Rules editor dialog. That's a dedicated UI pass — the backend is
in place and fully tested; a future session can wire the editor to
read/write `.unifile_rules.json` for the currently-selected source.

### Impact
| Metric | Before | After |
|--------|--------|-------|
| Tests | 319 | **334** |
| Ruff violations | 0 | 0 |
| Pyflakes undefined-name | 0 | 0 |
| New modules | — | two new functions in existing modules |

## [v9.3.7] — pytest-qt smoke suite + first mixin extraction; one real bug caught

### Architecture — UndoMixin extracted
`main_window.py` was 4121 lines. The continuation plan called for
extracting self-contained methods into dedicated mixins, starting with
`_on_undo` (~40 lines, few shared attrs — just `self.btn_undo` and
`self._log`). New module:

- `unifile/undo_mixin.py` — `UndoMixin` class with `_on_undo`. Moves the
  orphaned `shutil` / `_save_undo_stack` / `UndoBatchDialog` imports with
  it and leaves a one-line comment pointer in `main_window.py`.
- `UniFile(ScanMixin, ApplyMixin, ThemeMixin, UndoMixin, QMainWindow)` —
  mixin order preserved so `QMainWindow` stays at the end of the MRO.
- `main_window.py` shrank by 43 lines.

### Tests — smoke suite via pytest-qt
New `tests/test_main_window_smoke.py` (11 tests, all `@pytest.mark.slow`):

- Instantiates the full `UniFile` window with `QT_QPA_PLATFORM=offscreen`
  — catches any regression where `__init__` can't complete end-to-end.
- Asserts each extracted mixin (`ScanMixin`, `ApplyMixin`, `ThemeMixin`,
  `UndoMixin`) stays in the MRO. Protects future refactors from silently
  dropping a base.
- Parametrizes the seven most-called methods (`_on_scan`, `_scan_aep`,
  `_scan_cat`, `_scan_files`, `_on_undo`, `_show_empty_state`,
  `_hide_empty_state`) and confirms each resolves on the composed class.
- Round-trips the empty-state overlay with the v9.3.5 recovery-action
  kwargs, including the click handler.
- Exercises the undo no-op path with `_load_undo_stack` monkeypatched to
  return `[]`.
- Skips cleanly if `pytest-qt` isn't installed (it's now in the `dev`
  extra).

### Bug fix — caught by the new smoke test on first run
`unifile/dialogs/cleanup.py:624` referenced `self.lbl_progress` inside
`CleanupPanel._build_ui` but never created the widget. Every UniFile
startup therefore tried to instantiate `CleanupPanel` → raised
`AttributeError: 'CleanupPanel' object has no attribute 'lbl_progress'`.
The dialog was reachable only via the Cleanup menu entry, so it didn't
surface in headless test runs or in the minimal pytest-qt fixture
before v9.3.7. Added the missing `self.lbl_progress = QLabel("")`
definition above its first use.

### Dev deps
- `pyproject.toml` — added `pytest-qt>=4` to the `dev` optional
  dependencies so `pip install .[dev]` now wires the smoke tests.

### Impact
| Metric | Before | After |
|--------|--------|-------|
| `main_window.py` lines | 4121 | 4078 |
| Extracted mixins | 3 | 4 |
| Tests | 308 | 319 |
| Smoke-test suite | — | 11 `@slow` tests |
| Bugs caught by new suite | — | 1 (CleanupPanel AttributeError) |

pyflakes undefined-name set still empty; ruff still 0 violations across
both `unifile/` and `tests/`.

## [v9.3.6] — Ruff-clean across the codebase; CI flips to hard-fail

### Cleanup — 379 → 0 ruff violations
Continuing the sweep from v9.3.4 (942 → 379). All remaining categories
addressed:

- **I001** (97): isort-style import reordering — applied via `ruff --fix`.
- **F401** (257): unused imports. 243 auto-fixed. Manual pass for the
  14 that ruff left alone:
  - `unifile/duplicates.py` — removed dead `_PILImage` / `_cv2` probes;
    availability is tracked via the `HAS_PILLOW` flag imported from
    `bootstrap.py`, so the local try/imports never set a flag and went
    unreferenced for several releases.
  - `unifile/widgets.py` — same treatment.
  - `unifile/files.py`, `unifile/ollama.py` — kept `import magic as _magic`
    behind `# noqa: F401` (these are meaningful availability probes used
    elsewhere in each module).
  - `unifile/metadata.py` — removed dead aliases
    (`_GPS_TAGS`, `_EasyID3`, `_FLAC`, `_MP3`, `_MP4`, `_OggVorbis`) and
    kept `_PILImage` / `_EXIF_TAGS` / `_exifread` / `_mutagen` (used at
    lines 428, 623, 656). `_EXIF_TAGS` was flagged by ruff but is
    genuinely referenced through a late try/except path — pyflakes caught
    that during regression, prompting the restore.
  - `unifile/nexa_backend.py`, `unifile/whisper_backend.py` — legitimate
    availability probes; added targeted `# noqa: F401` with a comment
    explaining the intent.
- **B905** (4): `zip()` without explicit `strict=`. All four sites
  reviewed and annotated:
  - `duplicates.py:126` and `semantic.py:20`: length-equality is asserted
    immediately above → `strict=True`.
  - `photos.py:233`: face_recognition returns parallel `locations` and
    `encodings` arrays → `strict=True`.
  - `workers.py:1034`: a malformed LLM response can return fewer results
    than the batch size → `strict=False` with an explanatory comment.
- **F841** (10): unused-variable. Each reviewed; mostly stale scratch
  names from earlier refactors (`gf`, `waste`, `dst`, `paths`, `uncat`,
  `mt`, `top_ext`, `appeared`, `ext`). Removed.
- **F811** (1): `unifile/categories.py:661` redefined
  `_CUSTOM_CATS_FILE` that was already imported from `unifile.config`.
  Removed the redefinition.
- **E402** (6): module-level import after code. Four sites kept behind
  `# noqa: E402` because ordering is meaningful (sentinel/logger set up
  first, then dependent imports).
- **E731** (3): my own `action_cb = lambda:` assignments from v9.3.5.
  Converted each to a named inner `def` for readability.
- **E741** (1): `main_window.py:2554` used `l = QHBoxLayout(...)`
  (ambiguous name). Renamed to `lay`.

### CI
- `.github/workflows/tests.yml` — dropped `continue-on-error: true` from
  the ruff step. Lint is now a hard gate: any new violation fails CI.

### Impact
| Metric | Before v9.3.4 | After v9.3.6 |
|--------|---------------|--------------|
| Ruff (unifile/) | 942 | **0** |
| Ruff (tests/) | 24 | **0** |
| CI lint gate | soft | **hard** |
| Tests passing | 302 | 308 |
| Pyflakes undefined-name | 0 | 0 |

### Tests
- All **308 tests passing** (unchanged count). No behavior change — every
  removal was of a genuinely unused name, every `strict=` decision was
  justified from context, every `noqa` annotates a deliberate pattern.
- The full-repo check ran successfully against a planted canary (unused
  variable added and then reverted) to confirm the hard-fail gate trips.

## [v9.3.5] — Accessible empty states: primary recovery action button

### UX
The three "nothing here" overlays in `scan_mixin.py` (AEP scan, Category
scan, PC Files scan) used to tell the user *what* went wrong but gave no
way to act on it — the user had to hunt through the sidebar for the right
control. Each path now offers a context-appropriate primary-action button
on the empty-state overlay itself:

| Scan mode | Empty-state condition | Recovery action |
|-----------|----------------------|-----------------|
| AEP Scan  | 0 eligible folders found | `Reset scan depth (N → 0)` — only shown when depth > 0 |
| Category Scan | 0 folders categorized | `Lower confidence filter (N% → 0%)` if filter > 0; else `Enable AI mode for next scan` |
| PC Files Scan | 0 files/folders found | `Reset filter (<type> → All Files)` — only shown when a non-default filter is active |

The button is only rendered when a meaningful recovery is available
(e.g. there's no point showing "Reset scan depth" when depth is already 0).
Clicking it mutates the relevant UI control; the user re-runs the scan.

### API
`UniFile._show_empty_state` grew two optional keyword-only arguments,
`action_label: str | None = None` and `action_callback: Callable | None = None`.
Passing both surfaces the primary-action button; omitting either keeps
the button hidden (backward-compatible with the existing
`tests/test_v91_features.py` etc. callers). Click dispatch goes through
the new `_on_empty_action_clicked` slot, which swallows exceptions from
user-supplied callbacks and routes them to `_log` so a broken recovery
handler can never crash the UI.

### Tests
- **+6 tests** in `tests/test_empty_state_action.py`:
  - `_show_empty_state` signature includes the two new kwargs (both optional).
  - Legacy `title`/`detail`/`kicker` kwargs still exist.
  - Click with no handler set is a no-op.
  - Click with a handler invokes it exactly once.
  - Click where the handler raises is swallowed and logged.
  - Source-level guard: `scan_mixin.py` keeps at least three
    `action_callback=` call sites (one per recovery path).
- **Total: 308 tests passing** (up from 302). pyflakes undefined-name
  set still empty.

## [v9.3.4] — Ruff cleanup pass: 942 → 379 violations, modernized annotations

### Correctness — safe auto-fixes (85 sites across 31 files)
- **`F541` (22 sites)** — `f"..."` strings that had no `{}` placeholders. Pure
  correctness: the `f` prefix was a no-op. Removed.
- **`UP015` (46 sites)** — `open(path, 'r')` is redundant; `'r'` is the
  default mode. Dropped the explicit mode argument.
- **`UP006` (9 sites)** — `List[X]` / `Dict[X,Y]` / `Tuple[…]` → built-in
  `list[X]` / `dict[X,Y]` / `tuple[…]` (PEP 585, available since Python 3.9
  and 3.10 is our min).
- **`UP045` (7 sites)** — `Optional[X]` → `X | None` (PEP 604, Python 3.10+).
- **`UP035`** — removed unused `typing.List/Optional` imports in cleanup.py
  (dead code, not used anywhere in the module).
- **`UP031`** — one remaining `%`-format sheet in `dialogs/duplicates.py`
  rewritten as an f-string.
- **`UP036`** — `bootstrap.py`'s Python-version gate bumped `< (3, 8)` →
  `< (3, 10)` to match `requires-python`. The check is kept behind a
  `noqa: UP036` because pip's `requires-python` only enforces on install;
  git-clone users hitting the wrong interpreter still benefit from the
  friendly error.

### Ruff config — align with "dense output" preference
Added to `[tool.ruff.lint].ignore` (matches the `CLAUDE.md` project rule):
  - `E701` — multiple-statements-on-one-line-colon  (e.g. `if x: return`)
  - `E702` — multiple-statements-on-one-line-semicolon  (e.g. `a = 1; b = 2`)
  - `E401` — multiple-imports-on-one-line  (e.g. `import os, sys, json`)
  - `B007` — unused-loop-control-variable  (noisy false-positives for
    intentional enumerate patterns)

These were the dominant stylistic noise (408 + 36 + 25 sites). They fight
the hand-crafted compact style in `bootstrap.py`, `scan_mixin.py`, and
friends. Ignoring them as policy is cleaner than per-line `noqa`.

### Impact
| Before | After |
|--------|-------|
| 942 violations | 379 violations (**-60%**) |
| 8 `invalid-syntax` diagnostics (v9.3.3 fixed) | 0 |
| UP category | clean |

**Remaining debt** is mostly `F401` unused imports (257) and `I001` import
ordering (97) — both are per-file fixes that deserve a dedicated pass.

### Tests
- All **302 tests passing** (unchanged). Pyflakes undefined-name set
  still empty. No behavior change — all fixes are semantic no-ops.

## [v9.3.3] — Python 3.10/3.11 f-string compat: three latent `SyntaxError`s

### Correctness
`pyproject.toml` declares `requires-python = ">=3.10"`, but three f-strings
in the codebase used PEP-701 relaxations that Python didn't ship until 3.12:
  - backslash inside an f-string expression (`\\`)
  - reuse of the outer quote character inside an expression (`\"`)

On 3.10 or 3.11 each of these raises `SyntaxError` at import time, so a
user on a compliant Python would find UniFile completely unable to start.
Ruff flagged all three as `invalid-syntax` against its configured
`target-version = "py310"`. The dev interpreter is 3.12, which is why none
of the prior test runs surfaced them.

**Fixed (v9.3.3)**:
- `unifile/classifier.py:479` — the "Context: …" debug log used
  `{clues['asset_detail'].split('\"')[1]}` inside a double-quoted f-string.
  Extracted the split to a local `_fn_hint` and flipped the outer quotes
  to single, so the expression is plain Python.
- `unifile/classifier.py:1001` — identical pattern, fixed the same way.
- `unifile/workers.py:2511` — the Ollama image-reclassification prompt
  built a regex literal `r'[{}\[\]<>]` *inside* an f-string expression.
  Hoisted the `re.sub` call to a local `_clean_name` and rebuilt the
  prompt with single-quoted outer f-strings (no quote reuse needed).

### Tests
- **+1 test** in `tests/test_py310_fstring_compat.py`. Runs
  `ruff check --output-format=json unifile/` and asserts zero
  `invalid-syntax` diagnostics. Skips cleanly if `ruff` isn't on `PATH`
  (optional dev dep). Verified against a canary file that carries the
  original violation — the test correctly fails on it.
- **Total: 302 tests passing** (up from 301). pyflakes undefined-name
  set still empty.

## [v9.3.2] — Per-file scan progress: `current_item` signal wired end-to-end

### UX
- **"Processing: <name>" now actually updates during a scan** — the
  infrastructure has been in place since v9.0 (`ScanMixin._set_current_scan_item`
  with a 100 ms throttle), but none of the workers were emitting anything
  into it. The progress panel's method label therefore stayed frozen on the
  boilerplate phase text ("Categorizing + extracting names…") for the
  entire duration of large scans, which looks like a hang.
- Added a new `current_item = pyqtSignal(str)` to `ScanAepWorker`,
  `ScanCategoryWorker`, and `ScanFilesWorker`, emitted exactly once per
  main-loop iteration alongside the existing `progress(idx, total)` tick.
  `_scan_aep`, `_scan_cat`, and `_scan_files` in `scan_mixin.py` each
  connect the signal through an `hasattr` guard, so LLM-backed workers
  that don't define the signal yet stay untouched.

### Tests
- **+7 tests** in `tests/test_current_item_signal.py` covering:
  - Signal is declared on each of the three workers (class-level hasattr).
  - Each worker emits the current folder/file name during its main loop
    (executed synchronously via `worker.run()` with a tmp-path fixture).
  - A worker cancelled before `run()` emits nothing.
  - An autouse monkeypatch disables the `is_protected()` path check for
    these tests, because pytest's `tmp_path` lives under
    `%USERPROFILE%\AppData\Local\Temp` on Windows, which the default
    protected-paths list treats as system-critical and would otherwise
    cause `_collect_scan_folders()` to filter out every subfolder.
- **Total: 301 tests passing** (up from 294). pyflakes undefined-name set
  still empty.

## [v9.3.1] — Test consolidation: smoke scripts → parameterized pytest

### Tests
- **Smoke scripts converted to pytest** — `tests/smoke_v86.py` through
  `tests/smoke_v89.py` were manual exit-code scripts: each wrote to stdout,
  tallied pass/fail counters, and returned a non-zero exit on failure. They
  never ran as part of `pytest`, so v8.6–v8.9 archive-inference coverage
  (marketplace rules, design-tool rules, Motion Array / Envato Elements /
  Shutterstock / UI8 rules, LUT extension fix, AI-art / 3D-marketplace /
  game-asset / music-production rules, plus extension maps) was effectively
  dead to CI. All 165 cases migrated to `tests/test_archive_inference.py`
  as `pytest.mark.parametrize` blocks with historical ID labels preserved
  so CHANGELOG refs stay greppable.
- **`tests/check_cats.py` formalized** — the debug utility that sanity-
  checked `EXTENSION_CATEGORY_MAP`, `FILENAME_ASSET_MAP`, and
  `archive_inference._RAW_RULES` against `get_all_category_names()` is now
  `tests/test_category_consistency.py`, three real assertions that fail CI
  if a rule ever points at a category that no longer exists.
- **Deleted**: `smoke_v86.py`, `smoke_v87.py`, `smoke_v88.py`,
  `smoke_v89.py`, `check_cats.py`, `audit_out.txt` (one-off debug dump).
- **Total: 294 tests passing** (up from 129).

### Build
- `pyproject.toml` — dropped the `python_files` smoke-script comment and
  the `tests/smoke_v*.py` / `tests/audit_out.txt` entries from
  `[tool.ruff].extend-exclude`, since those paths no longer exist.

## [v9.3.0] — Deferred-item pass: Settings Hub, Audio-Dup UX, helper extraction

### New features
- **Unified Settings Hub** — `Settings > All Settings…` opens one tabbed
  dialog covering every configurable surface in UniFile (AI, Photo & Media,
  Rules & Learning, System & Safety). Replaces the need to hunt through
  nested `Tools > AI & Intelligence` submenus. Each tab's buttons delegate
  to the existing individual settings dialogs, so no settings store is
  duplicated or forked.
- **Audio duplicates discoverability** — `DuplicateFinderDialog` and
  `DuplicatePanel` now:
  - Detect Chromaprint (`fpcalc`) at open time and grey-out the audio
    checkbox when it's not installed, with an explicit tooltip pointing
    to https://acoustid.org/chromaprint.
  - Expose a "Show: All / Exact / Visual / Audio" filter above the results
    tree so users can focus on a specific match type. Audio duplicates were
    always in the results — they're now easy to find.

### Architecture
- **`unifile/ui_helpers.py`** — new module holding pure, side-effect-free
  UI helpers. First migrations: `confidence_bg()` and `confidence_text_color()`
  (previously static methods on the `UniFile` class) and a new
  `truncate_middle()` utility for long-path labels. The legacy
  `UniFile._confidence_bg` / `UniFile._confidence_text_color` still exist
  as thin shims for backward compatibility. The rule for future migrations:
  a function belongs in `ui_helpers.py` iff it has no `self` and no Qt
  widget side effects.

### Tests
- **+11 regression tests** in `tests/test_v93_features.py` covering:
  - `ui_helpers.confidence_*` colour gradients, out-of-range clamping,
    alpha preservation
  - `truncate_middle` — short-string passthrough, ends preservation,
    pathological max_length
  - Backward-compat shims on `UniFile` still work
  - `SettingsHubDialog` is exported from the package
  - Settings Hub's `_call` routing gracefully handles missing parent slots
    (no raise, visible feedback via title change)
  - `_find_fpcalc()` always returns a string, never `None` (UI relies on `bool()`)
  - Static source-level lock that `ApplyAepWorker` rollback now logs
    failures instead of silently swallowing them
- **Total: 129 tests passing** (up from 118).

### Deferred (see CONTINUATION_PROMPT.md)
- Stale `screenshot.png` re-capture requires a running GUI on a 125%-DPI
  display — cannot be done in a headless session.
- Deeper `main_window.py` mixin extraction (UndoMixin, FilterMixin, etc.)
  awaits integration tests; see continuation prompt for the safe path.

## [v9.2.0] — Second hardening pass: latent NameError sweep, Semantic Search UI, CLI inventory

### Correctness — 97 latent undefined-name bugs fixed
Static analysis (`pyflakes`) surfaced 97 module-level references to names that
were never imported or defined. Each is a real `NameError` waiting to trigger
the first time the corresponding code path runs.

- **`unifile/workers.py`** (56 refs) — missing `subprocess`, `sys`,
  `MetadataExtractor`, `ArchivePeeker`, `_JUNK_SUFFIXES`, `_PHASH_IMAGE_EXTS`,
  `ModelRouter`, `_ollama_generate`, `_ollama_pull_model`, `_llm_cache_get`,
  `_llm_cache_set`, `HAS_PILLOW`, `_cv2`, `_face_recognition`,
  `check_corrections`, `_CategoryIndex`, `_is_id_only_folder`,
  `_extract_name_hints`, `ollama_test_connection`,
  `_EVIDENCE_CONFIDENCE_THRESHOLD`, `_escalate_classification`.
- **`unifile/metadata.py`** (9 refs) — missing `shutil`, `subprocess`,
  `Counter`, and the `_META_IMAGE_EXTS` / `_META_AUDIO_EXTS` /
  `_META_VIDEO_EXTS` / `_META_PDF_EXTS` / `_META_DOCX_EXTS` /
  `_META_XLSX_EXTS` / `_META_PPTX_EXTS` extension sets. The
  `MetadataExtractor.extract()` dispatcher would `NameError` on *any* file.
- **`unifile/classifier.py`** — missing `TOPIC_CATEGORIES`,
  `HAS_PSD_TOOLS`, `extract_psd_metadata`, `_envato_api_classify`.
- **`unifile/categories.py`** — `load_custom_categories` /
  `save_custom_categories` used `json` without importing it.
- **`unifile/photos.py`** — `_detect_faces_full` used `io.BytesIO` and
  `base64.b64encode` without importing them.
- **`unifile/plugins.py`** — removed a dead-code duplicate of
  `append_csv_log` that referenced undefined `_CSV_LOG_FILE` and `csv`.
- **`unifile/widgets.py`** — missing `QSystemTrayIcon` import.
- **`unifile/dialogs/virtual_library_panel.py`** — missing `QFrame`.
- **`unifile/dialogs/media_lookup.py`** + **`tag_library.py`** — `_build_ui`
  used `_t` but the `get_active_theme()` call was in a sibling function only.
- **`unifile/main_window.py`** — missing `MetadataExtractor`, `QThreadPool`,
  `_load_envato_api_key`, `_save_envato_api_key`.

After this pass, `python -m pyflakes unifile/ | grep "undefined name"` returns
zero results.

### New features
- **Semantic Search UI** — `SemanticSearchDialog` is a fully wired natural-
  language search panel accessible from **Tools > AI & Intelligence > Semantic
  Search…**. Previously the `SemanticIndex` class was API-only. The dialog:
  - Shows index status + installed file count up-front
  - Runs queries in a `QThread` so the UI stays responsive
  - Lets users tune similarity threshold and max-results per-query
  - Double-click a result to reveal the file in the OS file manager
    (Explorer on Windows, Finder on macOS, xdg-open on Linux)
- **`list-profiles` CLI subcommand** — print saved scan profiles (plain or
  `--json`). Useful for cron + CI scripts that need to know what profiles
  exist before invoking `--profile`.
- **`list-models` CLI subcommand** — print installed Ollama models, with
  `--url` override. Returns cleanly (exit 0, empty list) when Ollama is
  unreachable, rather than crashing.

### Reliability / hardening
- **Defensive JSON loader** — new `config.load_json_safe(path, default, *,
  expected_type=...)` helper handles missing files, corrupt JSON, encoding
  errors, *and* wrong-type payloads (file contains list when dict expected).
  Complementary `config.save_json_safe()` writes atomically via
  tmp-then-`os.replace` so a crash mid-write can't leave a half-written
  settings file. `load_ollama_settings()` now uses these helpers —
  corrupt `ollama_settings.json` no longer crashes the app.
- **Resource leak fixes** — four leaky `urllib.request.urlopen()` calls in
  `ai_providers.py` (ollama_chat, ollama_vision, openai_chat, openai_vision),
  one in `ollama.py` (`_ollama_pull_model_streaming`), and one in
  `semantic.py` (`_get_embedding`) now use context managers. The perceptual-
  hash function in `duplicates.py` now closes its `PIL.Image` handle inside a
  `with` block — critical on Windows where lingering file handles block
  subsequent move/rename operations.
- **`ApplyAepWorker` rollback** — rollback `shutil.move` failure now logs
  instead of silently swallowing; users learn when their "undo" also failed.

### Tests
- **+19 regression tests** in `tests/test_v92_features.py`:
  - `load_json_safe` / `save_json_safe` behaviour (missing, corrupt,
    type-mismatch, atomic write, non-serializable rejection).
  - `list-profiles` / `list-models` CLI (empty, JSON, unreachable).
  - 6 NameError regression locks that would have caught this pass's bugs:
    `categories.load_custom_categories`, `categories.save_custom_categories`,
    `metadata._META_*` extension sets, `photos.io`/`photos.base64`,
    `classifier.TOPIC_CATEGORIES`, end-to-end `main_window` import,
    and a spot-check of 20 workers.py imports.
  - Ollama settings round-trip through the corrupt-JSON recovery path.
  - `SemanticSearchDialog` export from `unifile.dialogs`.
- **Total: 118 tests passing** (up from 99).

## [v9.1.0] — Productization pass: packaging, CI release, CLI, observability

### New features
- **Headless `classify` subcommand** — classify a single file or folder without
  loading Qt at all: `python -m unifile classify path/to/file --json`. Useful
  in cron jobs, CI, and shell pipelines.
- **`--output-json` scan plan export** — after `--source` or
  `--profile --auto-apply` scans complete, the scan results can be written to
  a machine-readable JSON plan (version, timestamp, source, mode, per-item
  src/dst/category/confidence/size/selected/status).
- **`--version` flag** — `unifile --version` prints the installed version
  and exits cleanly.
- **Undo preview panel** — `UndoBatchDialog` now splits into a batch list +
  preview tree. Selecting a batch shows up to 10 sample from→to operations
  (first 5, last 5) so users can see what will be restored before they
  confirm. Dialog resized from 560×420 to 780×520.
- **Per-file progress label** — scan progress now shows the current file/
  folder name on `lbl_prog_method`, throttled to 100 ms (connect from worker
  `log` or `progress` signal via `_set_current_scan_item`).
- **Ollama batch chunking** — `ollama_classify_batch()` now splits
  >25-folder batches into independent chunks. A single chunk timeout or
  JSON parse error no longer wipes the whole request; failed chunks fall
  through per-folder so results stream in with partial-success semantics.
  Per-chunk timeout capped at 10 minutes.

### Correctness
- **`classifier.py` missing imports** — `detect_envato_item_code` and
  `extract_prproj_metadata` were referenced in `_extract_metadata_from_scan`
  but never imported. Any folder scan that reached the metadata phase would
  raise `NameError`. Caught by the new folder-classify test.
- **Connection registry / atexit cleanup** — all four long-lived SQLite
  databases (`classification_cache.db`, `scan_cache.db`,
  `semantic_embeddings.db`, virtual library `library.sqlite`) now register
  themselves with a central `weakref.WeakSet` and are closed on interpreter
  exit. Unclean shutdowns no longer leave WAL files in inconsistent state.
- **Silent-failure audit** — four `except Exception: pass` blocks in the
  LLM file-scan hot path (archive peek, rule engine, plugin classifiers,
  adaptive learning) now log the exception with the filename so users can
  see which signal failed on which file.
- **`VirtualLibrary.close()`** — now wraps `self._conn.close()` in try/except
  so a double-close can't propagate.

### Developer experience
- **`pyproject.toml`** (PEP 621) — `pip install -e .`, `pip install -e ".[dev]"`,
  `[project.scripts]` entrypoint (`unifile`), ruff + pytest + coverage config
  all live here.
- **`CONTRIBUTING.md`** — dev-loop docs covering setup, testing, linting,
  commit style, versioning, release process.
- **`SECURITY.md`** — private vulnerability reporting via GitHub Security
  Advisories; in-scope / out-of-scope clarification.
- **`ATTRIBUTION.md`** — explicit credit to the 5 upstream projects
  UniFile adapts from, with per-project license notes and a warning about
  TagStudio's GPL-3 license + the PyQt6 redistribution obligation.
- **`Makefile`** — `make test`, `make cov`, `make lint`, `make format`,
  `make build`, `make run`, `make clean`.
- **GitHub templates** — `ISSUE_TEMPLATE/bug_report.md`,
  `ISSUE_TEMPLATE/feature_request.md`, `ISSUE_TEMPLATE/config.yml`
  (disables blank issues, routes security to advisories),
  `PULL_REQUEST_TEMPLATE.md`.
- **Release workflow** — `.github/workflows/release.yml` builds a Windows
  PyInstaller exe on `v*` tag push, extracts the matching changelog entry
  as release notes, and attaches the zip to the GitHub Release.
- **CI expansion** — `tests.yml` adds macOS coverage (3.12 only to keep
  runtimes down), Python 3.10 support, `pytest-cov` XML upload, and a
  separate `lint` job running `ruff check` (report-only until the
  codebase is ruff-clean).
- **+23 new tests** (`test_critical.py` covers cache undo-log round-trip,
  folder fingerprint stability, hash_file, duplicate detection, virtual
  library lifecycle, profile save/load, classifier categorize_folder,
  classify_pc_item, broken-file scanner. `test_v91_features.py` covers
  connection registry, Ollama batch chunking, chunk-failure isolation,
  scan-plan JSON writer, classify subcommand). Total: 99 tests, all passing.

## [v9.0.1] — Deep hardening & correctness pass

### Latent-import NameError bugs (would crash under rarely-hit code paths)
- **`unifile/files.py`** — added missing `time`, `mimetypes` (`_mimetypes`), `HAS_RAPIDFUZZ`, and `_rfuzz` imports; previously the scan-cache write path (`time.time()`), MIME fallback detection (`_mimetypes.guess_type`), and fuzzy keyword signal (`_rfuzz.token_sort_ratio`) would `NameError` the first time they were exercised
- **`unifile/workers.py`** — added missing `HAS_CV2`, `HAS_FACE_RECOGNITION` (from `bootstrap`), `_PHOTO_SCENES` (from `photos`), and `_extract_file_content` (from `metadata`) imports; vision-eligible, face-detection, and content-extraction code paths in `ScanFilesLLMWorker` would previously raise `NameError`
- **`unifile/engine.py`** — imported `Counter` at module level; `EventGrouper.suggest_event_name()` was unusable
- **`unifile/ollama.py`** — imported `_ASSET_FOLDER_NAMES` from `unifile.naming`; `ollama_classify_folder()` raised `NameError` when filtering asset subfolders
- **`unifile/categories.py`** — `_score_aep()` referenced `_normalize` and `_ASSET_FOLDER_NAMES` directly; replaced with late-resolution helpers to break the circular import
- **`unifile/dialogs/__init__.py`** — exported the previously-missing `CsvRulesDialog` so `main_window.py` loads cleanly
- **`unifile/__main__.py`** — `--profile` CLI arg called `window._apply_profile()` (doesn't exist); now routes to `_apply_profile_config()`; `--auto-apply` polled `window._scan_worker` (wrong attribute) and only ever called `_apply_files`; now polls `window.worker` + `_scanning` flag, honors the active op mode, and adds a 30-minute deadline so a stuck scan can't pin the event loop forever; `import time` added

### Correctness & data-safety
- **`safe_merge_move()` backup collisions** — if `<dst>.bak` already existed from a prior aborted merge, `os.rename(dst, dst + '.bak')` raised on Windows and left the destination file gone. New `_unique_backup_path()` helper picks `.bak`, `.bak.1`, `.bak.2`… up to `.bak.<pid>`
- **`safe_merge_move()` source==dest** — added an early guard so merging a directory into itself returns `(0, 0)` instead of potentially wiping data as the walker recurses into the growing destination
- **`safe_merge_move()` duplicate-source cleanup** — `os.remove(src_file)` now wrapped in try/except; a read-only source no longer aborts the whole merge
- **`ApplyAepWorker`** — replaced bare `os.rename()` (which fails across drives / volumes on Windows with `[WinError 17]`) with `shutil.move()`; same-path case (case-only rename) detected and short-circuited to "Done"; rollback path also uses `shutil.move()`; destination parent directory now created with `os.makedirs(..., exist_ok=True)` before move
- **`config.is_protected()`** — rewrote:
  - returns `False` for empty / invalid paths instead of crashing on `normpath('')`
  - basename-only protection entries (e.g. `.git`, `node_modules`, `desktop.ini`) now also match when they appear as any parent segment of `path`, so `foo/.git/config` is correctly recognised as protected
  - wraps `normpath` calls in try/except to handle exotic path inputs
- **`PatternLearner.clear()`** — now holds `self._lock` during reset+save, matching `record_correction()`
- **`get_learner()` singleton** — added double-checked locking so concurrent scan threads can't each construct a `PatternLearner`
- **`SemanticIndex._ensure_db()`** — SQLite connection opens with `check_same_thread=False` so Qt worker threads don't get `ProgrammingError`; `close()` now clears `self._conn` so it can be safely re-opened
- **`unifile/photos.py`** — `face_recognition` calls `quit()` (raises `SystemExit`) at import when `face_recognition_models` is missing; the except now catches `SystemExit` alongside `ImportError`, matching the pattern already used in `bootstrap.py`

### UX / reliability
- **Drag-and-drop crash** — `dropEvent()` referenced `self.content_stack` (doesn't exist; the attribute is `self._content_stack`) and `self.tag_lib_panel` (actually `self._tag_panel`). Any file drop at all would `AttributeError`. Fixed + wrapped in try/except for a user-facing error message
- **`Ollama URL normalization`** — user-configured URLs with a trailing slash (`http://localhost:11434/`) are now normalised on load; prevents `//api/chat` double-slash requests that some proxies reject
- **`IgnoreFilter.is_ignored()`** — the `is_dir` parameter was documented but never used; gitignore-style directory-only patterns (`build/`) now actually match directories
- **`cleanup.scan_empty_folders()`** — O(n²) scan (`any(r.path == sub_path for r in results)` per directory entry) replaced with an O(1) `set` lookup; large directory trees now scan significantly faster. Also `(OSError)` added to the exception handler so disk errors don't silently abort the scan, and `is_symlink()` branches now correctly treat symlinks as non-empty

### Developer experience & tests
- New `tests/test_hardening.py` with 13 regression tests locking in the fixes above (backup collision avoidance, same-path merge guard, Ollama URL normalization, is_protected basename-in-parent, module-level imports, EventGrouper Counter, etc.)

## [v9.0.0] — Engineering hardening pass

### Bug fixes
- Fixed **data loss in `safe_merge_move()`** — destination file was permanently destroyed before the source move succeeded; now backs up destination to `.bak`, restores on failure, and deletes `.bak` on success
- Fixed **silent permanent deletion** — when `use_trash=True` but `send2trash` is missing, files were silently deleted permanently; now returns an error so the UI can surface it
- Fixed **SQLAlchemy thread-safety in `OcrWorker`** — OCR worker now opens its own `Session(engine)` instead of sharing the main-thread session
- Fixed **SQLAlchemy thread-safety in `_StatsWorker`** — statistics worker creates its own session rather than borrowing `lib._session`
- Fixed **N+1 query in Tag Library tree** — `_refresh_tags()` called `get_entries_by_tag()` once per tag; replaced with a single `get_tag_entry_counts()` GROUP BY query
- Fixed **cycle/infinite-loop in `get_tag_hierarchy()`** — recursive tree builder now carries a `visited` set to handle circular parent-child relationships safely
- Fixed **Python 3.10 `fromisoformat()` crash** — timezone-aware ISO timestamps (trailing `Z` or `±HH:MM`) now stripped before parsing via `_parse_naive_dt()` helper
- Fixed **invalid regex crash in rule engine** — `matches` condition now wraps `re.search` in `try/except re.error` via `_safe_regex_match()` helper
- Fixed **AcoustID hardcoded placeholder key** — `_MBWorker` now loads the key from `acoustid_key.txt`; dep-label warns when no key is configured; "Set API Key…" dialog added
- Fixed **OCR temp file at source location** — `_ocr_pdf()` now uses `tempfile.mkstemp()` so temp PNGs never land beside the original file
- Fixed **`update_tag()` sentinel ambiguity** — nullable fields (`namespace`, `description`, `icon`) now use an `_UNSET` sentinel so `None` means "clear" and absence means "leave unchanged"
- Fixed **SA2 SQLAlchemy comparison warnings** — `== True` / `== False` comparisons on Boolean columns replaced with `.is_(True)` / `.is_(False)`
- Fixed **`add_entries_bulk()` N+1** — pre-fetches all existing paths per batch with a single `IN` query before the insert loop
- Fixed **`scan_broken_links()` OOM** — rewrote to use paginated 1000-entry batches instead of loading all entries into memory at once
- Fixed **JSON fence stripping in `natural_language_to_rule()`** — regex now handles both `` ```json `` and `` ``` `` fences

### New library API
- Added `TagLibrary.get_tag_entry_counts()` — returns `{tag_id: count}` in one GROUP BY query
- Added `TagLibrary.set_entry_field_with_session(session, ...)` — static method for thread-safe field writes from worker threads

### Second hardening pass (audit pass 2)
- Fixed **hardcoded `id=1` in `_get_or_create_folder()`** — removed explicit PK value so SQLite autoincrement prevents potential primary-key collision when a second folder record is inserted
- Fixed **`ScheduleManager.create_task()` always returning `False`** — broken `'__file__' in dir()` check (which always evaluates `False` inside a method) replaced; scheduled tasks now use `python -m unifile` instead of a fragile script-path lookup
- Fixed **`-tag:` NOT search loading all entries into Python** — replaced `{e.id for e in get_entries_by_tag(...)}` with a SQL subquery so large libraries are not fully materialised
- Fixed **`add_entries_to_group()` N+1** — replaced per-entry SELECT + INSERT loop with a single bulk-existence check and `add_all()`
- Fixed **`remove_entries_from_group()` N+1** — replaced per-entry SELECT + DELETE loop with a single `DELETE … WHERE entry_id IN (…)` statement
- Fixed **`get_group_entries()` two-query pattern** — replaced load-member-ids + second query with a single JOIN query
- Fixed **`delete_entry_group()` N+1** — replaced per-member delete loop with a single `DELETE … WHERE group_id=X` statement
- Fixed **`import_tag_pack()` unhandled exception** — JSON fallback path now wrapped in `try/except`; returns `{'errors': 1}` instead of crashing
- Fixed **`Tag.parent_tags` self-referential `back_populates`** — removed incorrect `back_populates="parent_tags"` on the association relationship that would cause SAWarnings
- Fixed **`_card_frame` / `_section_frame` duplication** — merged the two identical 9-line functions into one; `_section_frame` is now an alias
- Fixed **`_TimelineChart` label comment** — comment said "MM-YY" but the slice produces "YY-MM" (last 5 chars of "YYYY-MM"); updated comment
- Expanded `requirements.txt` — added all optional dependencies (SQLAlchemy, send2trash, rapidfuzz, mutagen, acoustid, musicbrainzngs, pytesseract, easyocr, pdfminer.six, pymupdf, pdf2image, tomli, tomli-w, PyYAML) with section comments

### New tests (audit pass 2)
- Added 31 new tests in `tests/test_engine.py` covering `_parse_naive_dt` (8 cases), `_safe_regex_match` (6 cases), `RuleEngine.evaluate` (12 cases), and `RuleEngine.find_conflicts` (5 cases)

### Features (v9.0.0)
- Added: **Rule Engine — time & size operators** — new `older_than_days`, `newer_than_days`, `size_gt_mb`, `size_lt_mb`, `in_list`, and `not_in_list` conditions for richer automation rules
- Added: **Rule import/export (YAML)** — rules can now be exported to YAML (with JSON fallback) and imported from `.yaml`/`.yml`/`.json` files via the Settings menu
- Added: **Natural language rule creation** — describe a rule in plain English; Ollama converts it to a structured rule automatically
- Added: **Rule conflict detection** — `find_conflicts()` surfaces rules that share the same source/condition so overlaps are visible before running
- Added: **Content-based classifier (Level 8)** — extracts text from PDF, DOCX, TXT, CSV, PPTX, XLSX files and classifies by keyword matching for higher accuracy
- Added: **Archive inspector (Level 9)** — peeks inside ZIP/TAR archives and classifies by the extension mix of contained files
- Added: **Tag namespaces** — tags can be grouped under a namespace (e.g. `genre:Rock`, `project:Alpha`), filterable in the Tag Library panel
- Added: **Tag descriptions and icons** — every tag can have a freeform description and an icon glyph for quick visual identification
- Added: **Hidden tags** — tags can be marked hidden; toggle visibility with the new Hidden checkbox in the tag tree header
- Added: **Entry ratings** — 1–5 star rating per entry; searchable with `rating:3` syntax; displayed in the detail bar
- Added: **Inbox / Archive workflow** — every entry has an inbox/archive state (`inbox:true`); dedicated Inbox/Archive sidebar panel with tab split
- Added: **Source URL tracking** — record where a file was downloaded from; searchable with `source_url:` syntax
- Added: **Media properties** — width, height, duration, word count stored per entry; shown in the preview detail bar
- Added: **Entry groups** — logical groupings of entries independent of folder structure; create from selection, browse in context menu
- Added: **Tag merge** — merge any tag into another with one action; all entries on the source are re-tagged and the source is deleted
- Added: **Multiple library roots** — Tag Library now supports multiple root scan paths per library
- Added: **Tag Pack (TOML)** — export/import tag definitions as `.toml` files with namespace and description preserved; JSON fallback
- Added: **Broken links panel** — dedicated sidebar panel scans the library for missing files, shows results in a table with Relink and Remove actions
- Added: **Statistics dashboard** — sidebar panel with file/tag/entry totals, extension distribution, top tags, storage by category, and 12-month activity timeline
- Added: **MusicBrainz Tagger** — acoustID fingerprint + MusicBrainz lookup dialog for audio files; writes ID3/FLAC tags and suggests renames
- Added: **OCR Indexer** — indexes image and PDF text via pytesseract/easyocr; stores result in the entry's AI summary field for full-text search
- Added: **Portable mode** — pass `--portable` to `run.py` (or set `UNIFILE_PORTABLE=1`) to store all data beside the script instead of `%APPDATA%`

## [v8.9.4]

- Refined: **Niche helper dialogs now feel more review-first** — Before/After comparison, AI Event Grouping, and the rename-source file picker now provide clearer summaries, better empty/selection guidance, and calmer card-based layout treatment so these smaller decision points feel intentional instead of legacy
- Refined: **Comparison and rename trust signals** — source-vs-destination previews now explain what each side means more clearly, while rename-source selection now reports candidate counts, filtered results, and the currently selected cleaned filename more explicitly
- Fixed: **Thin selection feedback in helper flows** — event grouping now makes selection state and apply intent clearer, and the rename picker no longer leaves filtering or candidate availability ambiguous

## [v8.9.3]

- Refined: **Editor and rules workflows feel calmer and more deliberate** — Custom Categories, Destination Preview, Classification Rules, Plugin Manager, Watch History, and CSV Sort Rules now present stronger summaries, clearer helper copy, and better action emphasis so power-user setup screens feel consistent with the premium shell
- Refined: **Automation dialogs now communicate order and intent better** — rule-driven workflows now explain that first-match-wins logic more clearly, surface better empty states, and reduce silent or ambiguous editor states while creating, cloning, testing, and saving rules
- Fixed: **Thin utility-screen affordances** — destructive actions in supporting dialogs now read more clearly, list-heavy views provide stronger context before selection, and CSV rule editing now keeps its summary in sync with the current table state

## [v8.9.2]

- Refined: **Secondary workflow panels now match the premium shell** — Tag Library, Media Lookup, and Virtual Library now use stronger section hierarchy, calmer search and empty-state copy, more intentional cards, clearer review-first action emphasis, and better feedback after add/apply/export/search flows
- Refined: **Theme consistency inside inline content panels** — the remaining heavy inline panels now re-apply their custom header, preview, detail, and status styling when the active theme changes, preventing the shell from feeling cohesive while those panels drift
- Fixed: **Thin or silent panel states** — Media Lookup now disables metadata actions until detail is ready, Tag Library surfaces clearer no-selection and action feedback, and Virtual Library now reports invalid paths, zero-match searches, empty overlays, and completed scans more clearly

## [v8.9.1]

- Refined: **Premium shell polish across the main workspace** — upgraded the organizer shell with a stronger action hierarchy, richer workflow copy, trust badges, more spacious cards, clearer empty states, calmer progress feedback, and better status-bar defaults so the product feels more intentional at first glance and during long sessions
- Refined: **Shared dark-theme design system** — improved the global QSS for button emphasis, danger/success semantics, focus/disabled states, input surfaces, tabs, tables, scrollbars, and splitter affordances to make the entire application feel more cohesive and premium
- Refined: **Settings, cleanup, duplicate, and support dialogs** — introduced a consistent dialog-header pattern, normalized action emphasis, simplified status messaging, and improved review-first affordances across AI settings, advanced settings, cleanup tools, duplicate tools, protected paths, theme picker, and utility dialogs
- Fixed: **Stale version and trust surfaces** — the app window title, sidebar branding, launch/bootstrap metadata, and docs now all reflect the current release instead of showing outdated `v8.0.0` references

## [v8.9.0]

- Fixed: **`.cube`/`.3dl`/`.lut` extension mapping** — previously routed to `Premiere Pro - LUTs & Color`; corrected to `Color Grading & LUTs` since LUT files are app-agnostic (work in Resolve, FCPX, Premiere, Photoshop, etc.); confidence adjusted to 90/88
- Added: **AI art platform rules** in `archive_inference.py` — `civitai`/`civit.ai` with model/lora/checkpoint/merge sub-types (88), generic `\bcivitai\b` catch-all (82), and `hugging.face` model/lora/safetensor/checkpoint (85); placed before the existing `safetensor`/`stable.diffusion` generic rule
- Added: **3D marketplace archive rules** — TurboSquid (sub-typed character/vehicle/weapon/prop 88, generic 82), CGTrader (sub-typed model/character/scene 88, generic 80), Sketchfab (sub-typed model/scene/pack 85, generic 78), KitBash3D (kit/pack/model/bundle 88), Renderosity/Daz3D/Poser (sub-typed figure/character/prop 85, generic 78), Poly Haven/HDRI Haven/AmbientCG (→ `3D - Materials & Textures` 88), Substance Painter/Designer/SBSAR (material/texture/pack 88), HDRI pack keyword (85), Fab/Unreal marketplace (→ `Unreal Engine - Assets` 85)
- Added: **Game asset marketplace rules** — itch.io (asset/pack/tileset/sprite/game 85), OpenGameArt (85), Kenney (asset/pack/sprite 85), RPG Maker (asset/pack/tileset 83)
- Added: **Music production marketplace rules** — Loopmasters (sample/loop/pack/kit 85, generic 78), Native Instruments/NI Komplete (library/preset/pack/expansion 87), Spitfire Audio (library/pack/expansion/instrument 87), ADSR/ADSR Sounds (sample/preset/pack 82), Samples From Mars (85)
- Added: **10 new extension mappings** — `.cr3` → `Photography - RAW Files` (Canon CR3 RAW), `.exr` → `3D - Materials & Textures` (OpenEXR for HDRI/VFX renders), `.sbs`/`.sbsar` → `3D - Materials & Textures` (Substance Designer/Painter), `.ztl` → `3D` (ZBrush tool), `.usd`/`.usda`/`.usdc`/`.usdz` → `3D - Models & Objects` (Apple AR/USD scene files), `.sf2`/`.sfz` → `Music Production - Presets` (SoundFont), `.nki`/`.nkx`/`.nkc` → `Music Production - Presets` (Kontakt instruments), `.ptx` → `Music Production - DAW Projects` (Pro Tools session), `.cpr` → `Music Production - DAW Projects` (Cubase project), `.xcf` → `Clipart & Illustrations` (GIMP)
- Added: **Composition heuristics** — USD/USDZ detection (≥ 2 files at ≥ 30% → `3D - Models & Objects` 76), Substance material detection (≥ 2 `.sbs`/`.sbsar` at ≥ 30% → `3D - Materials & Textures` 78), OpenEXR detection (≥ 3 `.exr` at ≥ 30% → `3D - Materials & Textures` 72); `.cr3` added to `raw_exts` counter
- Added: **14 new FILENAME_ASSET_MAP entries** — TurboSquid, CGTrader, Sketchfab, KitBash3D, Poly Haven/HDRI Haven/AmbientCG, Substance material packs, Daz3D/Poser/Renderosity, Civitai, itch.io, OpenGameArt/Kenney, Loopmasters, Native Instruments/Kontakt/Spitfire Audio



- Fixed: **Duplicate `is_generic_aep` and `_score_aep` definitions** in `categories.py` — first copy (lines 26–143) was silently shadowed by an identical second copy (lines 150–267); removed the second (dead) copy; `CATEGORY ENGINE` header now appears once
- Removed: **Dead code in `classifier.py`** — `analyze_folder_composition()` (superseded by `_scan_folder_once()`), `_classify_by_composition()` (superseded by `_classify_composition_from_scan()`), and `find_near_duplicates()` (referenced undefined `IMAGE_EXTS` and `_compute_phash`; never called) — all three functions deleted
- Added: **`_PREMIERE_SUBCATEGORIES` frozenset + PR collapse logic** in `aggregate_archive_names()` — mirrors AE/PS collapse; when ≥ 2 Premiere Pro subcategories (`Premiere Pro - Transitions`, `- Titles & Text`, `- LUTs & Color`, `- Presets & Effects`, `- Sound Design`) each receive votes and PR votes dominate by 1.5× (≥ 3 total), result collapses to `Premiere Pro - Templates`
- Added: **Motion Array sub-typed rules** — 10 sub-type rules before the generic MotionArray catch-all: titles, transitions, logo reveals, slideshows, lower thirds, broadcast, social/Instagram, promo/explainer, mogrt/premiere (→ `Premiere Pro - Templates`), LUT/color grade (→ `Color Grading & LUTs`)
- Added: **Envato Elements marketplace block** — 10 sub-typed rules for `envato.elements` / `elements.envato`: mogrt/premiere, transitions, logo reveals, titles, slideshows, fonts, mockups, stock photos, stock music, generic catch-all
- Added: **Shutterstock / Getty Images / iStock archive rules** — footage sub-type (→ `Stock Footage - General`), music sub-type (→ `Stock Music & Audio`), generic (→ `Stock Photos - General`) for each platform
- Added: **UI8 / Gumroad / ArtStation / Iconscout archive rules** — UI8 (kit/template/component → `UI & UX Design`), Gumroad (font/brush/svg/action sub-typed + catch-all), Iconscout/Craftwork (icons), ArtStation (brush/texture/model sub-typed + catch-all)
- Added: **Standalone Premiere Pro sub-typed archive rules** — `premiere.*transition`, `handy.seamless`, `premiere.*title`, `premiere.*lower third`, `premiere.*lut`, `premiere.*preset`, `premiere.*sound` — all routed to appropriate `Premiere Pro - *` subcategories for the collapse to work correctly
- Added: **10 new extension mappings** — `.glb`/`.gltf` → `3D - Models & Objects`, `.otc`/`.ttc` → `Fonts & Typography` (font collections), `.lottie` → `Animated Icons`, `.bmpr` → `UI & UX Design` (Balsamiq), `.rp`/`.rplib` → `UI & UX Design` (Axure RP), `.vsdx`/`.vsd` → `Forms & Documents` (Visio), `.sla`/`.slaz` → `Flyers & Print` (Scribus), `.pxm`/`.pxd` → `Clipart & Illustrations` (Pixelmator), `.splinecode` → `UI & UX Design`
- Added: **Composition heuristics improvements** — mixed RAW+JPEG detection (≥ 2 RAW + ≥ 1 JPEG at ≥ 50% total → `Photography - RAW Files` 73), glTF/GLB detection (≥ 2 GLB/GLTF at ≥ 40% → `3D - Models & Objects` 78), Lottie animation detection (≥ 2 `.lottie` files → `Animated Icons` 72); `.rpp` added to DAW extensions; `.otc`/`.ttc` added to font extension counts
- Added: **17 new FILENAME_ASSET_MAP entries** — Motion Array, Envato Elements, Shutterstock, Getty/iStock, UI8, Iconscout/Craftwork/Flaticon, Lottie/Bodymovin, Balsamiq, Axure RP, Visio, Scribus, Spline, glTF/GLB, ArtStation assets, Gumroad, Premiere Pro mogrt/transitions, Handy Seamless Transitions



- Fixed: **`SystemExit` swallowed by `except ImportError`** in `bootstrap.py` — `face_recognition` module calls `quit()` when `face_recognition_models` is absent, raising `SystemExit`; changed to `except (ImportError, SystemExit)` so the missing-models case is handled gracefully without killing the process
- Fixed: **`"Calendars & Planners"`** in `FILENAME_ASSET_MAP` → corrected to `"Calendar"` to match actual category name; also added `monthly planner`, `wall calendar`, `desk calendar`, `editorial calendar` keywords
- Added: **3 new categories** — `Canva - Templates`, `Final Cut Pro - Templates`, `3D Printing - STL Files` (with rich keyword lists)
- Added: **11 new extension mappings** — `.rpp` → `Music Production - DAW Projects`, `.band`/`.bandproject` → `Music Production - DAW Projects`, `.fcpbundle`/`.fcpxml` → `Final Cut Pro - Templates`, `.aco` → `Photoshop - Gradients & Swatches`, `.brushset` → `Procreate - Brushes & Stamps`, `.hip`/`.hiplc`/`.hipnc` → `3D` (Houdini), `.ma`/`.mb` → `3D` (Maya), `.max` → `3D` (3ds Max), `.stl`/`.3mf` → `3D Printing - STL Files` (overrides `3D - Models & Objects` when STL-dominant); `.fcpbundle`/`.fcpxml` added to `DESIGN_TEMPLATE_EXTS`
- Added: **`_PS_SUBCATEGORIES` frozenset + PS collapse logic** in `aggregate_archive_names()` — mirrors the AE collapse pattern; when ≥ 2 PS subcategories (`Photoshop - Actions`, `Brushes`, `Styles & Effects`, `Gradients & Swatches`, `Patterns`, `Mockups`, `Overlays`) each receive votes and PS votes dominate by 1.5× (≥ 3 total PS votes), result collapses to `Photoshop - Templates & Composites`
- Added: **14 numeric Envato ID subcategory rules** — previously unhandled sub-types now classified instead of falling through to the generic AE catch-all: particle/FX, character animation, lyric video, HUD/UI, countdown/timer, mockup, font/typeface, flyer, business card, resume/CV, logo, presentation/PowerPoint
- Added: **4 GraphicRiver PS sub-rules** — `graphicriver.*(action|actions)` → `Photoshop - Actions`, `graphicriver.*(brush|brushes)` → `Photoshop - Brushes`, `graphicriver.*(style|styles|effect|effects)` → `Photoshop - Styles & Effects`, `graphicriver.*(pattern|patterns)` → `Photoshop - Patterns`
- Added: **New marketplace archive rules** — Final Cut Pro/FCPX (typed: title/transition/effect/template/plugin/generator + catch-all), Canva (typed: template/design/graphic/social/flyer/resume/presentation + catch-all), Filmora/Wondershare (typed + catch-all), Pond5 (typed: SFX/footage/motion/music), Storyblocks/Videoblocks (typed: footage/music/motion), Epidemic Sound, Looperman (typed + catch-all), Splice (typed), ZapSplat/SoundSnap (typed + catch-all), AEJuice (typed + catch-all), MotionBro, Mixkit (typed: footage/music/motion + catch-all)
- Added: **FILENAME_ASSET_MAP entries** — Canva, Final Cut Pro, 3D printing, Filmora, Pond5/Storyblocks/Videoblocks/Epidemic Sound (stock audio), Looperman/Splice/ZapSplat/SoundSnap (SFX/loops), AEJuice/MotionBro/Mixkit/Envato Elements
- Added: **Composition heuristics improvements** in `_classify_composition_from_scan()` — LUT packs (≥ 2 `.cube`/`.3dl`/`.lut` files at ≥ 30% ratio → `Color Grading & LUTs`), 3D printing packs (≥ 2 `.stl`/`.3mf` at ≥ 40% → `3D Printing - STL Files`), icon packs (≥ 8 PNG/SVG in `/icons/` subfolder → `Icons & Symbols`), texture packs (images in `/textures/` or `/materials/` subfolder → `3D - Materials & Textures`), large icon packs (≥ 20 PNG/SVG at ≥ 70% → `Icons & Symbols`)
- Rule ordering: FCPX, Canva, and Filmora rules placed in tool-specific section (before generic AE standalone subcategory rules) to prevent false matches on generic title/transition/social-media rules



- Added: **5 new tool-specific categories** — `Sketch - UI Resources`, `Adobe XD - Templates`, `Affinity - Designer Files`, `Affinity - Photo Edits`, `Affinity - Publisher Layouts`
- Added: **7 new extension mappings** — `.sketch` → `Sketch - UI Resources`, `.xd` → `Adobe XD - Templates`, `.afdesign` → `Affinity - Designer Files`, `.afphoto` → `Affinity - Photo Edits`, `.afpub` → `Affinity - Publisher Layouts`, `.kra`/`.clip` → `Clipart & Illustrations`; `.xd`, `.kra`, `.clip` added to `DESIGN_TEMPLATE_EXTS`
- Added: **26 new marketplace archive rules** — Creative Market (sub-typed: font/brush/mockup/logo/vector/action + catch-all), Creative Fabrica (SVG/craft + font), Design Bundles (SVG/craft), Font Bundles, Freepik (mockup/photo/vector), Vecteezy/VectorStock → `Vectors & SVG`, ArtGrid → `Stock Footage - General`, ArtList → `Stock Music & Audio`, Placeit/SmartMockups → `Photoshop - Mockups`, Pixabay/Unsplash/Pexels → `Stock Photos - General`
- Added: **Sketch/XD/Affinity archive rules** — archive names containing these tool names now route to the correct new categories
- Added: **`_AE_SUBCATEGORIES` collapse in `aggregate_archive_names()`** — when ≥ 2 After Effects subcategories each receive votes and AE votes dominate by 1.5× over non-AE votes (≥ 3 total AE votes), result collapses to `After Effects - Templates` instead of a single arbitrarily-winning subcategory
- Fixed: **Dead infographic rule** — standalone `(r'infographic', 'After Effects - Infographics & Data')` at position ~156 made the generic `(r'infographic', 'Infographic')` rule unreachable. Replaced with two motion-specific rules (`animated?.*infographic` / `infographic.*(animated?|motion|video)`); generic `Infographic` rule now fires for non-motion packs
- Added: **FILENAME_ASSET_MAP entries** — Sketch/XD/Affinity keyword entries; Cricut/SVG cut file / sublimation / vinyl cut → `Cutting Machine - SVG & DXF`; Shopify/WooCommerce themes → `Website Design`; sample/loop packs → `Stock Music & Audio`; MIDI pack → `Music Production - DAW Projects`



- Fixed: **Critical category name mismatches** — ~19 category names in `archive_inference.py` and `FILENAME_ASSET_MAP` didn't match actual category names in `categories.py`, causing files to land in wrong/nonexistent folders. All corrected:
  - `'YouTube & Streaming'` → `'YouTube & Video Platform'`; twitch/stream rules → `'Twitch & Streaming'`
  - `'Web Templates & HTML'` → `'Website Design'`
  - `'Email Templates'` → `'Email & Newsletter'`
  - `'Banners & Ads'` → `'Banners'`
  - `'Icons & Icon Packs'` → `'Icons & Symbols'`
  - `'Patterns & Seamless'` → `'Patterns - Seamless'`
  - `'Photo Effects & Overlays'` → `'Overlays & Effects'`
  - `'Infographics & Data Viz'` → `'Infographic'`
  - `'Illustrations & Clipart'` → `'Clipart & Illustrations'`
  - `'Coupons & Vouchers'` → `'Gift Voucher & Coupon'`
  - `'Apparel & Merchandise'` → `'Clothing & Apparel'`
  - `'Catalogs & Lookbooks'` → `'InDesign - Magazine & Editorial'`
  - `'Book Covers & eBook'` → `'Book & Literature'`
  - `'Logos & Branding'` → `'Logo & Identity'`
  - `'Mockups'` (generic) → `'Photoshop - Mockups'`; device/apparel/packaging/branding/print/signage → specific `Mockups - *` subcategories
  - `'Social Media Templates'` → `'Social Media'`
  - `'Certificates & Awards'` → `'Certificate'`
  - `'Resume & CV Templates'` → `'Resume & CV'`
  - `'Menus & Food Templates'` → `'Menu Design'`
  - `'Wedding & Events'` → `'Wedding'`
  - Letterhead/stationery rules → `'Letterhead & Stationery'`
  - Rollup banner rules → `'Rollup Banners & Signage'`
- Fixed: **Archive inference skipped on topic-named folders** — `_apply_context_from_scan()` exited early at `has_design_files=False` before archive inference could fire. Archive check now runs before that gate so folders like "Christmas" full of Videohive ZIPs classify correctly
- Fixed: **Archive threshold too strict** — changed from `>= 25%` to `>= 5 archives OR >= 15%` so preview images don't dilute the archive ratio
- Added: **AudioJungle marketplace rules** — `audiojungle` → `'Stock Music & Audio'`; sfx variants → `'Sound Effects & SFX'`
- Added: **ThemeForest/CodeCanyon rules** — `themeforest`/WordPress themes → `'Website Design'`
- Added: **Numeric Envato ID prefix rules** (7-9 digit IDs like `25461234-wedding-slideshow.zip`) — 12 specific AE subcategory rules + generic catch-all `'After Effects - Templates'`
- Added: WordPress/WooCommerce/Elementor template rules → `'Website Design'`



- Added: **Archive name inference engine** (`unifile/archive_inference.py`) — 140+ regex rules classify ZIP/RAR/7z folders by filename patterns (marketplace-aware: Videohive, GraphicRiver, MotionElements; AE subcategories, print, social, seasonal, audio, game dev, 3D, and more)
- Added: `aggregate_archive_names(stems)` voting system — samples all archive names in a folder, computes consensus category with confidence scaling
- Changed: `_scan_folder_once()` now collects archive stems; adds them to `all_filenames_clean` for keyword matching bonus
- Changed: `_classify_composition_from_scan()` — when a folder is ≥25% archives and has ≥2 archives, triggers archive name inference as highest-priority rule
- Added: 4 new categories — `CorelDRAW - Vectors & Assets`, `Apple Motion - Templates`, `Cutting Machine - SVG & DXF`, `After Effects - Cinematic & Trailers`
- Added: 9 new extension mappings — `.cdr` (CorelDRAW), `.motn` (Apple Motion), `.dxf` (cutting machine), `.dds/.tga` (3D textures), `.hdr` (3D HDR), `.fon` (bitmap fonts), `.ait` (Illustrator templates), `.pub` (Publisher)

## [v8.3.0]

- Fixed: **Critical NameError bug** — `DESIGN_TEMPLATE_EXTS`, `VIDEO_TEMPLATE_EXTS`, `FILENAME_ASSET_MAP`, `_GENERIC_DESIGN_CATEGORIES` were defined in `ollama.py` but referenced in `classifier.py` without import; any `tiered_classify()` call on a real folder path would crash
- Changed: Moved and expanded all four constants into `classifier.py` (their actual point of use); removed stale definitions from `ollama.py`
- Added: 10 new categories — `Figma - Templates & UI Kits`, `DaVinci Resolve - Templates`, `CapCut - Templates`, `Game Assets & Sprites`, `Unreal Engine - Assets`, `AI Art & Generative`, `Procreate - Brushes & Stamps`, `Music Production - Presets`, `Music Production - DAW Projects`, `Photography - RAW Files`
- Added: 20 new extension mappings in `EXTENSION_CATEGORY_MAP` covering `.fig`, `.drp/.drfx`, `.als/.flp/.logicx`, `.procreate`, `.nks/.nksn`, `.vstpreset/.fxp/.fxb`, `.unitypackage`, `.uproject/.uasset`, `.ase/.aseprite`, RAW camera formats (`.nef/.cr2/.arw` etc.), `.safetensors/.ckpt`, `.lora`, `.capcut`
- Added: Composition rules for RAW files (≥3 at ≥40% → Photography - RAW Files), DAW projects (any `.als/.flp/.logicx` → Music Production - DAW Projects), MIDI-only folders, and Lightroom preset heavy folders
- Added: Expanded `FILENAME_ASSET_MAP` from 35 → 45+ entries covering Procreate, game assets, music production, RAW photos, calendars, patterns, and more
- Added: `DESIGN_TEMPLATE_EXTS` now includes `.fig`, `.afdesign`, `.afphoto`, `.afpub`, `.sketch`
- Added: `VIDEO_TEMPLATE_EXTS` now includes `.drp`, `.drfx`
- Changed: Keyword expansions across 10 existing categories: After Effects, 3D/3D Materials, Motion Graphics, Backgrounds & Textures, Fonts & Typography, Sound Effects, Lightroom, DaVinci Resolve, CapCut



- Added: CSV sort rules engine (`unifile/csv_rules.py`) — user-editable regex patterns that classify folders without consuming AI tokens
- Added: `CsvRulesDialog` editor accessible via **Tools → Sort Rules...** — add/remove/test rules inline
- Added: CSV rules hooked into both `ScanSmartWorker` and `ScanLLMWorker` (priority: corrections → CSV rules → cache → AI)
- Added: `source_dir` and `mode` metadata stored in every undo batch for richer history display
- Added: Undo history limit increased from 10 → 50 batches
- Changed: Undo timeline now shows mode (categorize / aep / files) and source folder name per batch
- Changed: Undone batches are now archived with `status: 'undone'` instead of deleted from stack — full history preserved
- Changed: Undo logic moved into `UndoTimelineDialog._perform_undo()` — shows confirmation message, refreshes list inline

## [v8.1.0]

- Added: Route AI scans through ProviderChain (OpenAI, Groq, LM Studio, Ollama) — any enabled non-Ollama provider is now used automatically
- Added: `classify_folder_via_chain()` in `ai_providers.py` with full context-building, system/user prompt split, JSON parsing, and category validation
- Added: System message support (`system` param) on `AIProvider.classify()`, `ProviderChain.classify()`, `_openai_chat()`, and `_ollama_generate()`
- Fixed: `context_lines` initialization order bug in `ollama_classify_folder()` (ID-only hints were being overwritten)
- Changed: `_get_ai_backend()` now returns `'providers'` when any non-Ollama AI provider is enabled
- Changed: `ScanLLMWorker` skips Ollama connection check and batching when using provider chain



- docs: add Related Tools section clarifying relationship to FileOrganizer
- Fixed: Fix runtime bug, thread safety, and silent exception swallowing
- Added: Add 15 intelligence and architecture features
- Fixed: Fix NameError bugs found during code audit
- Added: Add search query language and file preview panel to Tag Library
- Added: Add classifier-compatible config import/export and per-directory overrides
- Added: Add Nexa SDK as alternative AI backend alongside Ollama
- Added: Add Media Lookup panel with TMDb, OMDb, and TVMaze providers
- UniFile v8.0.0 — unified AI-powered file organization platform

## Roadmap archive — 2026-08-10 — ROADMAP.md

<details>
<summary>Original roadmap snapshot</summary>

```markdown
# Roadmap

Forward-looking plans for UniFile — unified AI-powered file organizer (PyQt6 + SQLAlchemy + Ollama).  
Current version: **v9.3.33**. Merges TagStudio, FileOrganizer, Local-File-Organizer, classifier, and mnamer into one desktop app.

---

## Table of Contents

1. [Near-Term (v9.4 – v9.6)](#near-term-v94--v96)
2. [Medium-Term (v10.x)](#medium-term-v10x)
3. [Long-Term / Vision](#long-term--vision)
4. [AI & Inference](#ai--inference)
5. [Library & Tags](#library--tags)
6. [Media Metadata](#media-metadata)
7. [Cleanup & Safety](#cleanup--safety)
8. [Performance & Scale](#performance--scale)
9. [Automation & CLI](#automation--cli)
10. [UX & Accessibility](#ux--accessibility)
11. [Distribution & Packaging](#distribution--packaging)
12. [Developer Ecosystem](#developer-ecosystem)
13. [Competitive Research](#competitive-research)
14. [Open-Source Reference Projects](#open-source-reference-projects)

---

## Near-Term (v9.4 – v9.6)

High-impact, achievable improvements. Each item is scoped to a few days–one week of work.

---

## Medium-Term (v10.x)

Larger features requiring non-trivial architecture or multi-week effort.

---

## Long-Term / Vision

Strategic / aspirational features. Some require significant architecture changes or external dependencies.

---

## AI & Inference

---

## Library & Tags

---

## Media Metadata


---

## Cleanup & Safety


---

## Performance & Scale


---

## Automation & CLI


---

## UX & Accessibility


---

## Distribution & Packaging


---

## Developer Ecosystem

---

## Competitive Research

| Tool | Stars | What We Watch | Key Gap to Close |
|------|-------|---------------|-----------------|
| **TagStudio** | 42k | Tag-based library model, non-destructive philosophy | Library format import/export for cross-migration |
| **Hydrus Network** | ~12k | Tag implications/siblings, 500k+ scale, client-server | Tag graph at Hydrus scale (implications, siblings, DB layout) |
| **Eagle App** | commercial | Collections, boards, color palette search, fast thumbnails | Collections panel + color-based search |
| **Calibre** | 24k | Metadata-driven library, format conversion, ebook management | OpenLibrary/ebook mode; Calibre `.opf` sidecar compatibility |
| **digiKam** | KDE | Face recognition training, geolocation clustering, RAW pipeline | Trained face recognition; geolocation clustering from EXIF GPS |
| **FileBot** | commercial | Media renaming format grammar, multi-provider fallback, NFO gen | NFO generator; subtitle downloader; format string parity |
| **Adobe Bridge** | commercial | Batch metadata workflows, saved searches, collection sync | Batch metadata spreadsheet editor |
| **DEVONthink** | commercial | Smart groups, AI-assisted classification, bidirectional links | Bidirectional file relationships; smart groups |

---

## Open-Source Reference Projects

### Related OSS Projects
- https://github.com/hyperfield/ai-file-sorter — local+remote LLM file sorter, preview-before-apply, undo
- https://github.com/QiuYannnn/Local-File-Organizer — Llama3.2 + LLaVA dual-modal (text + vision)
- https://github.com/yousefebrahimi0/Offline-AI-File-Organizer — LM Studio + Mistral offline rename
- https://github.com/thebearwithabite/ai-file-organizer — 3-tier dedup (size → MD5 → SHA256)
- https://github.com/TagStudioDev/TagStudio — tag-based library UX for peer features
- https://github.com/tagspaces/tagspaces — filename-encoded tag interop pattern
- https://github.com/MrRajiii/file-organizer — PyQt5 threaded scanning reference
- https://github.com/lunagray932-ctrl/file-organizer-renamer — 150+ format recognition + RAW photos
- https://pypi.org/project/local-file-organizer/ — 307 tests, daemon/profiles/TUI — polished packaging
- https://github.com/XIVIX134/AI-File-Organizer — multi-provider LLM abstraction pattern

### Architectural Patterns Worth Studying
- **Provider-abstraction layer** — one interface, adapters for each LLM backend, test double for offline CI (already partially implemented in `ai_providers.py`)
- **Action DAG + dry-run renderer** — LLM produces proposed actions as JSON; GUI renders diff; user approves atomic apply
- **Checkpointed scans** — large library scans write progress to SQLite so crash/resume is clean
- **Hydrus tag-sibling/parent DB layout** — `tag_implications(antecedent, consequent)` + `tag_siblings(bad_tag, good_tag)` tables; query-time expansion
- **Sidecar-tag coexistence** — write `.xmp` sidecars in TagStudio format alongside originals; read them back on re-open so tags survive outside UniFile

## Research-Driven Additions

No actionable items remain. All research-driven additions have been implemented.

### 2026-08-08 Research Refresh

- [ ] P2 — Decompose the main window and worker orchestration behind stable facades
  Why: UniFile is concentrated in a 4,905-line, 175-method main window with a 1,346-line UI builder, while one LLM worker run method is 912 lines; this raises change and cancellation risk.
  Evidence: AST inventory of unifile/main_window.py and unifile/workers.py on 2026-08-08; existing UI tests cover only a small portion of these modules.
  Touches: scan/apply, library, media, cleanup, settings, worker lifecycle, public shims, contract tests, and module boundaries.
  Acceptance: Bounded domain controllers are extracted behind stable facades; public imports and user-visible behavior remain compatible; contract tests cover scan/apply/library/media/cleanup flows; every worker has explicit cancellation, close, and error ownership; module complexity thresholds are recorded and enforced without a rewrite.
  Complexity: XL

- [ ] P2 — Synchronize governing documentation and public contract metadata
  Why: CLAUDE.md reports v9.3.32 while source, README, SDK, Sphinx configuration, and changelog report v9.3.33; README API examples also drift from the live headless scan contract.
  Evidence: CLAUDE.md, pyproject.toml, sdk/pyproject.toml, unifile/__init__.py, README.md, docs/conf.py, CHANGELOG.md, and release metadata inspected on 2026-08-08.
  Touches: version checker, release audit, README examples/badges, CLAUDE.md status, SDK/docs metadata, API fixtures, and about/version surfaces.
  Acceptance: A single release check validates every supported version string and public schema; README/API examples execute or validate against fixtures; drift fails the release gate with file-specific output; stale documentation is updated in the same release batch.
  Complexity: S

- [ ] P2 — Restore a zero-finding repository lint gate
  Why: The configured ruff check reported six findings on 2026-08-08, including import ordering, unnecessary open mode, a late import, and an unused import.
  Evidence: ruff check unifile tests baseline output for tests/test_hardening.py, unifile/metadata.py, unifile/tagging/library.py, and unifile/workers.py.
  Touches: the four reported source/test files, ruff configuration if required, Makefile lint target, and contributor verification docs.
  Acceptance: ruff check unifile tests exits 0 without broad ignores; the lint target is included in the documented verification sequence; any intentional compatibility import has a narrow documented exemption and a regression test.
  Complexity: S

- [ ] P3 — Make cron scheduling interoperable across Sunday aliases and local-time edge cases
  Why: scheduler.py explicitly omits Sunday=7 and does not define timezone or DST behavior for local-time matching.
  Evidence: unifile/scheduler.py parser and matcher logic reviewed on 2026-08-08; standard cron compatibility expectations.
  Touches: cron parser/matcher, job schema, timezone handling, fixtures, scheduler diagnostics, and documentation.
  Acceptance: Sunday accepts both 0 and 7; standard OR semantics are preserved; timezone and DST behavior is explicit; Sunday-alias and DST-boundary fixtures pass; invalid expressions receive actionable diagnostics.
  Complexity: S

## Audit-Identified Hardening

No actionable hardening items remain.
```

</details>
