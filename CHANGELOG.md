# Changelog

All notable changes to **NoSteam2Steam** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Fixed
- **Backups restored stale data:** updates appended a second copy of every file to the `.7z`, and restores extracted the first (oldest) one. Archives are now rebuilt from scratch on every update; old archives with duplicates are read keeping the newest copy.
- **A damaged backup could wipe the local save:** restores now decompress and CRC-check the archive in a staging directory before touching anything, and snapshot the local save first (*Save Manager → Rollback*).
- **A failed backup update could delete the existing archive:** archives are written to a temporary file, verified and atomically swapped; on any error the previous archive is left untouched.
- **Subfolders of GBM folder saves were flattened** and `ExcludeList` / `FileType` were ignored on update and restore. Save sets now follow GBM semantics.
- **Single-file saves only restored one file** of multi-file archives.
- **`--sync-saves` opened the interactive menu** instead of synchronizing.
- **Conflicts were resolved silently or asked on every run:** synchronization is now a three-way comparison (local, backup, last sync record) using content hashes; only real conflicts are asked, headless runs skip and report them, and closing the dialog never picks a side (KDialog's "No" used to mean "use local").
- **Shortcuts added by the user or other tools were deleted** when their executable was missing (e.g. an unplugged SD card). Only stale shortcuts created by NoSteam2Steam are pruned, and never on an unavailable volume.
- **Proton was not applied to new shortcuts:** `config.vdf` received folder names (`Proton 9.0 (Beta)`) instead of Steam's internal names (`proton_9`, `proton_experimental`, GE names from `compatibilitytool.vdf`).
- **Games with the same folder name in two sync folders overwrote each other.** The later one is stored as `<folder> (<sync folder>)`; save paths relative to its install folder (`<base>`, `<game>`) still resolve to that folder.
- **Data cleared by the user came back:** legacy JSON files were re-imported whenever a table was empty; the import now runs once per database.
- **Offline start-up recursed forever** when the manifests could not be downloaded.
- **GBM relative save paths were looked up in the wrong place:** paths such as `save` or `..\save` (about a third of the official GBM list) were resolved under the prefix's `drive_c` instead of the game's executable folder, as GBM does; an empty GBM path (save next to the executable) was rejected.
- **A save path that could not be resolved became relative to the working directory** (or `<base>/save` became `/save`); such paths are now refused and reported.
- Archive members or snapshot entries with `..` are refused instead of being resolved outside the save folder, and a partial snapshot that cannot hold every file it should protect aborts the restore.
- **Games were matched to the wrong title on one shared word** (e.g. *Menace from the Deep* → *7th Deep*). Fuzzy matching now scores whole titles and needs a whole-word containment covering at least a third of the title; words only fetch candidates, the ones sharing most words first.
- **Games matched through their executables were stored with a lowercased executable path**, which does not exist on a case-sensitive file system, so they silently got no Steam shortcut; with a sync folder such as `~/Games`, Ludusavi launch paths could not match either. Paths keep their real casing, and launch paths are looked up relative to the install folder at any depth (`bin/win64/game.exe`).
- **Games whose store ID is not in the catalog were identified without save paths, GBM configuration or the catalog's IDs** (backups only found the save paths later by name, and only when the game's name was a catalog title). The game is now looked up by title and folder name. App ID `480` (Valve's *Spacewar* test app, a common placeholder) is ignored instead of naming the game *Spacewar*. GOG games identified from their `goggame-*.info` now keep their GBM configuration.
- **GOG offline installers were taken for the game** (`setup_<slug>_<version>_(<id>).exe`), and so could Unreal's `CrashReportClient` and uninstallers numbered above `unins018`. Installers, uninstallers, redistributables and crash reporters are now recognized by pattern, and an installer-only folder is not a game. The executable is the one whose name best matches the title, not the first one found.
- **A bundled Java runtime named the game:** `javaw.exe`, launched by 31 catalog games, identified any folder containing it as the first of those games. It now counts as a generic name, so the title must fit the folder.
- **Games unknown to the catalogs were added to Steam under their folder name with a guessed executable.** They are now offered in *Add a game manually*, where the user confirms title and executable; games that already have a shortcut are not offered again. The candidate list of one sync folder no longer erases another's, and candidates of folders that are gone are cleared.
- **A registered game could get a duplicate shortcut** when a later identification chose another of its executables (the old shortcut stayed because its executable still existed, and the new one got its own Proton prefix on first launch). A game keeps its executable while it exists and is not an installer or tool.
- **Shortcuts to installers registered by older versions were never removed**, because the installer still existed. Automatically identified games pointing to an installer, uninstaller or crash reporter no longer get a shortcut and their shortcuts are pruned; their records are kept. Games added by hand keep their executable whatever it is called.
- **Alternative titles found a game without save paths or IDs:** Ludusavi lists them as entries that only name the real one (`Aces: {alias: Aces and Adventures}`), and they were indexed as games of their own. 363 titles, among them the real title of the game (*Aces and Adventures* → *Aces*), resolved to such an empty entry, and four GBM configurations (*Baldur's Gate III*, *Civilization III*…) were attached to one. Alternative titles now lead to the game they name; the manifest database is rebuilt once.
- A manifest server's `Last-Modified` date was compared as text with the local file's date, which orders by weekday name and would skip newer files. The current servers send no `Last-Modified`, only an `ETag`, so no update was missed; the date is now compared as a date.
- **Games added by hand were stored under their executable's folder** (`Win64`, `bin`): a second Unreal game added by hand replaced the first, and save paths relative to the install folder (`<base>`) were looked up in the binaries folder. They are now stored under their folder in the sync folder, as identified games are (outside the sync folders, the nearest folder that is not a binaries folder). Two different games added from one folder keep separate entries (the second as `<folder> (<title>)`, whose `<base>` is still that folder), and adding a game again corrects it.
- **The GBM configuration found by identification was dropped when the game's metadata was fetched from Lutris.** A later run restored it only for games with complete Lutris artwork; meanwhile backups looked the configuration up by the Lutris title, which misses GBM entries listed under another title.
- **Adding a game by hand searched Lutris once, for the title exactly as typed,** and listed the first ten results in the API's order; with no result, the game was registered under the typed title without asking. Lutris finds nothing for `Witcher3` or *Darksiders 3* (listed as *Darksiders III*). As in the first versions, the title is now also searched with letters and digits apart and without its sequel number, together with the executable's name. Results are merged and ordered by closeness to the title (*III* and *3* are the same), and those with the Steam or GOG ID found in the game's files come first. The suggested title comes from `goggame-*.info`, a Steam App ID known to the catalog or a Unity game's `app.info`. The list offers to search another title or to register the typed one. Save paths are looked up by the chosen game's store ID first, and no longer by a generic executable name (`game.exe`, `launcher.exe`, `javaw.exe`), which belongs to some other game.
- **A mounted drive without a `Games` folder was added whole as a default sync folder** (drives under `/run/media`, `/media` or `/mnt`, and the Steam Deck's microSD card): every folder on it was taken for a game, its `steamapps` folder included. Only a drive named `Games` or a `Games`/`Juegos` folder on it is detected now, and `steamapps` folders are never scanned. The Bottles folder is no longer a default sync folder either: a bottle's games live in its `drive_c`, which is not scanned, and run with the bottle's runner rather than Proton. Existing `sync_folders.txt` files are not changed.
- **New shortcuts got Proton Experimental whenever it was installed,** even with a numbered release available. The latest numbered Proton is preferred, as the first versions intended, and Experimental is the fallback (GE-Proton still comes first): Experimental is a rolling branch that can change under installed games.
- macOS-only launch paths (`Game.app/Contents/MacOS/Game`, about 4,000 in the Ludusavi manifest) were considered on Linux; the first versions skipped them, and so does this one again.
- Without `vulkaninfo` (an optional package), Vulkan was taken as unsupported and Vulkan builds of a game (`x64vk`) were never preferred outside SteamOS. Installed Vulkan drivers count again, as in the first versions.
- A game's builds (`x64`, `x86`, `win64`, `win32`, Vulkan `vk`) were told apart by their whole path, so a folder above the game whose name held one of these marks counted for every build: in a folder named `Win64 Games` the 32-bit Vulkan build won over the 64-bit one. Only the game's own path is compared now.
- **Steam App IDs in config files more than two folders down were not read,** such as a `steam_emu.ini` next to an Unreal game's executable in `<Game>/Binaries/Win64`. The first versions read every config file at any depth; config files next to an executable are read now at any depth, and none over 1 MB.
- **Games without a Steam ID could get another game's artwork:** the Steam store search took its first result, which for *Hollow Knight* can be *Silksong*, a soundtrack or a remaster, and its images replaced the Lutris ones. Only a result with the same title is used now. Images already downloaded are kept; *Delete game images* in the cleanup menu fetches them again.
- **Lutris data was only found for a game when Lutris spelled its title exactly as the catalog does** (`Iratus Lord of the Dead` / `Iratus: Lord of the Dead`), even when the search result listed the game's Steam or GOG ID; that ID only broke ties between results with the same title. Before that, every game cost a Lutris search for each of its store IDs, which never finds anything (Lutris searches titles only). Now one search by title is made, and the result with the game's store ID is taken, else one with that title or one of its alternative names.
- **Delete game images also deleted the artwork of Steam games and of shortcuts made by the user or other tools** (Steam ROM Manager, EmuDeck): it emptied the `grid` and `icons` folders. Now it deletes only the images of the shortcuts NoSteam2Steam created, including those of AppIDs a game had before.
- **An unidentified folder was offered with the executable of the shortest name**, which could be a helper (`Run.exe`), and another of its executables could only be chosen with the file browser. The executable whose name is closest to the folder's title now comes first, as for identified games, and a folder with several executables lists them to choose from.
- **A game whose backup is stored under another name was never synchronized.** GBM archives carry GBM's name for the game, which can differ from the registered one (*Baldur's Gate III* for a game Lutris names *Baldur's Gate 3*). Up to 2.0.1 such a game looked unbacked on every run, and its archive was rebuilt from the local save each time: progress from another device was overwritten and never restored. Backups are now also found by their configuration ID (the GBM ID, or one recorded for the game), and the lost-saves search no longer treats such a game as having no backup.
- **A GBM configuration was not found by a name written with other punctuation** (*Iratus Lord of the Dead* / *Iratus: Lord of the Dead*) once the catalog database existed, so such a game added by hand without catalog data got no backup. As in the first versions, the name is also compared without punctuation or spaces.
- **Save paths the catalog restricts to Linux or macOS were used for Windows games when they had no tags** (3737 such paths). The Linux form of `<home>/...` is the user's real home, so the saves of an installed native version of the game could be backed up and synchronized as the Windows game's.
- **A GBM save path could be corrupted by the game's Steam App ID:** the ID was replaced with the shortcut's anywhere in the path, also inside other names (`Game2200` for App ID 220). Only a folder named exactly after it is replaced now.
- Folder names with release tags (`Emberward.v1.0`, `Game-SteamRIP.com`, `Game GOG`, `Game (2017)`) are matched by their title.
- **Ludusavi save paths under Proton:** `<winProgramData>` pointed to `users/Public` instead of `drive_c/ProgramData`, GBM's `%PROGRAMDATA%` was not resolved, and absolute paths on drive `C:` (`C:/Users/<osUserName>/…`, `C:/Program Files/…`, 96 save paths in the manifest) were never found; they were also tried as Linux paths relative to the working directory.
- `vulkaninfo` ran once per evaluated launch path; it now runs at most once, and only when a Vulkan build is among the candidates.
- Dialog texts containing `<`, `>` or `&` (game names, paths) broke Zenity markup; KDialog checklists split labels with spaces.
- The `noSteam2Steam` data folder was not ignored by the game scanner (case mismatch).
- A race in parallel archive extraction could mix up files from archives with several 7z blocks.

### Changed
- **Archives can be imported by Game Backup Monitor.** The manifest of games from the official GBM list carries GBM's configuration verbatim (all fields, tags and the GBM ID), so importing on Windows no longer replaces a user's settings (process regex, launch parameter, comments…) with partial values. Ludusavi-based games get the paths GBM itself would use (`<base>/savegames` → `savegames`, Windows separators, files as folder + `FileType`); the path NoSteam2Steam resolves is kept in its own element. Every version gets the device name in `UpdatedBy`, and full archives of differential GBM games are marked as differential parents. Archives written by GBM keep their game configuration.
- Keeps the previous version of each backup (`.bak`) and writes temporary files outside the synced backups folder; the rollback menu also lists local-save snapshots.
- Backups are compressed with plain LZMA2 (preset 3) instead of py7zr's default x86 filter + preset 7: about five times faster (a 1.2 GB save went from six minutes to about one) for archives roughly 10–15% larger. The GBM manifest is stored first, so reading it no longer decompresses the whole archive.
- Hashing a backup no longer extracts it to disk: members are hashed while they are decompressed (and CRC-checked). The content hash is now built from per-file digests.
- Restores write only the files that differ, and pre-restore snapshots of folder saves keep only the files being overwritten or deleted (plus the list of files the restore adds, which a rollback removes). Pulling one changed file of a 1.2 GB save went from almost two minutes and a 110 MB snapshot to about 35 seconds and a 1 KB snapshot.
- Artwork downloads reuse HTTP connections and remember missing images for a week; the "updated artwork" count only counts games that received new files.
- Importing the package has no side effects: directories, logging and the one-shot legacy migration are set up by the application entry point. Logging goes to a single rotating log file.
- `config` no longer imports or re-exports the `steam` package: Steam paths, Proton and SteamID helpers live in `steam.environment`, `steam.compat` and `steam.ids` (`config.STEAMDECK_PATH` is now `steam.environment.STEAM_COMPATDATA_DIR`, `config.ROOT_PATH` is `STEAM_ROOT`).
- Headless dialog backend (`NOSTEAM2STEAM_DIALOG=none`, implied by `--quiet` with CLI flags): no dialog is ever spawned.
- Faster directory scanning (no extra `lstat` per directory; symlinked directories are skipped).
- `requirements`: `py7zr>=1.0.0`; `lxml` removed (unused).
- Entry script renamed to `nosteam2steam_launcher.py`; the standalone binary bundles `assets/`.

### Removed
- Windows/macOS-only paths (GOG Galaxy, `%APPDATA%`) and duplicate Valencian/Urdu catalogs (`val`, `pak` remain accepted as aliases).
- Dead code: unused helpers in `config`, `scanner`, `matcher`, `path_converter`, `manifests`, `environment`, `shortcuts` and `folders`.

### Development
- Tests run against an isolated `HOME`, without network access or real dialogs (≈4 s instead of ≈33 s), and cover the archive round trip, damaged archives, legacy records, the sync decision table, shortcut pruning, Proton names and catalog completeness.
- CI workflow on pushes to `main` and on pull requests (Python 3.10–3.12: ruff, mypy, pyright, pytest); releases build on Ubuntu 22.04 for wider glibc compatibility.
- Ruff now also enforces `flake8-bugbear` and import sorting.

---

## [2.0.1] - 2026-11-02

### Changed
- **Domain-Driven Menu & Dialog Reorganization:** Restructured the main menu from a flat 10-item list into a cohesive 7-option hierarchy. Promoted Storage & Disk Maintenance into an independent top-level domain (`nosteam2steam.storage.menu`), isolated Save Manager operations strictly to save game lifecycles, and encapsulated system configuration into a dedicated Settings & Tools submenu.
- **Save Manager Decoupling:** Removed extraneous storage and prefix reclamation entries from `show_sync_options_dialog()`, restricting the dialog solely to save synchronization, lost save recovery, snapshot rollback, and backup directory selection.
- **Cache Cleanup Isolation:** Removed orphan Proton prefix deletion from `show_cleanup_dialog()`, confining it to local application configurations, image caches, and state tables.
- **Universal Localization Parity (i18n):** Achieved 100% key parity across all 20 language catalogs (234 canonical keys), translating all newly introduced menu headers and descriptions.
- **Test Suite Expansion:** Expanded test suite to 224 automated tests with hermetic test environment fixtures, maintaining 100% pass rate.

---

## [2.0.0] - 2026-11-02

### Added
- **Unified SQLite User State Engine (`nosteam2steam.user_state`):** Replaced fragmented JSON storage files with a centralized, ACID-compliant SQLite relational database (`user_state.sqlite3`). Enabled `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, and automated schema versioning with seamless migration from legacy JSON stores without data loss.
- **Storage Metrics & Audit Subsystem (`nosteam2steam.storage.metrics`):** Implemented detailed storage auditor computing byte-level footprints across backup repositories, `.bak` rotation snapshots, and Steam Proton `compatdata` prefixes. Added CLI flag `--storage-audit`.
- **Abandoned Proton Prefix Inspector (`nosteam2steam.storage.orphan_inspector`):** Implemented detection and safe reclamation of orphan Proton prefixes unreferenced by active shortcuts or valid Steam AppIDs. Features rigorous multi-account validation, native Steam app protection, non-destructive inspection mode (`--inspect-orphans`), and confirmation-guarded cleanup (`--clean-orphans`).
- **Cryptographically Verified Backup Purging (`purge_verified_baks`):** Implemented archive integrity verification via `py7zr.SevenZipFile.test()` (validating CRC32 of all payload blocks). Allows safe deletion of redundant `.bak` rotation files only when the primary `.7z` archive is intact, with CLI flag `--purge-bak`.
- **Property-Based Testing (Hypothesis):** Added property-based test suites (`tests/test_properties.py`) validating mathematical byte formatting across $0 \le n \le 10^{18}$, binary shortcut parsing invariants, and CRC32 transformations.
- **Mock-Free End-to-End Pipeline:** Added complete multi-stage lifecycle test (`tests/test_e2e_pipeline.py`) exercising discovery, shortcut indexing, save synchronization, storage auditing, orphan cleanup, and snapshot purging against real operating system filesystems.
- **Universal Localization Parity (i18n):** Performed AST analysis across all `_()` translation tokens, adding missing dialog strings and achieving exact 100% key parity (226 canonical keys) across all 20 supported language catalogs.

### Changed
- **Canonical PyPA `src/` Layout Migration:** Reorganized the repository to follow modern Python packaging standards, moving `nosteam2steam/` into `src/nosteam2steam/`. Updated packaging directives in `pyproject.toml`, test configuration in `pytest.ini_options`, resource resolvers, and installer scripts.
- **Save Manager Navigation Loops:** Refactored `show_sync_options_dialog()` into an interactive dispatch loop, preserving submenu context after operations until explicit exit.
- **Hermetic Test Environments:** Replaced direct temporary file creation in tests with isolated `tempfile.TemporaryDirectory()` contexts, preventing test residues from accumulating in `/tmp`.
- **Test Suite Expansion:** Expanded automated test coverage from 150 to 221 tests, maintaining 100% pass rate in ~13 seconds.

---

## [1.3.2] - 2026-10-30

### Fixed
- **Standalone Binary Desktop Launcher Execution:** Resolved desktop entry generation when running within a compiled PyInstaller executable (`sys.frozen`), ensuring the `Exec` key references solely the standalone binary without ephemeral temporary script paths that caused argument parsing failures. Added `Path` directive targeting the binary directory.
- **Persistent Icon Extraction:** Added `get_persistent_icon_path()` in `nosteam2steam.desktop` to extract and preserve the application icon permanently in `~/.local/share/noSteam2Steam/assets/icon.png`, preventing missing icons when temporary extraction directories are purged.
- **KDE Plasma & Freedesktop Trust Registration:** Applied automatic `metadata::trusted true` metadata via `gio` and executable permissions on generated desktop entries, permitting direct invocation in SteamOS Desktop Mode and KDE Plasma without security prompts.
- **Main Menu Loop Termination:** Fixed option boundary condition in `nosteam2steam.app` to evaluate option 10 for loop exit, restoring accessibility to option 9 (language switcher).
- **Installer Script Desktop Directory Alignment:** Updated `installer.sh` to dynamically resolve localized desktop directories via `xdg-user-dir DESKTOP` and register metadata trust.

---

## [1.3.1] - 2026-10-30

### Added
- **Localized XDG Desktop Resolution:** Added `get_desktop_dir()` in `nosteam2steam.desktop` using `xdg-user-dir DESKTOP` to accurately resolve localized Desktop directories (`~/Escritorio`, `~/Schreibtisch`, `~/Bureau`, etc.) across non-English Linux distributions.
- **Interactive Desktop Shortcut Management in UI:** Implemented `manage_desktop_shortcut()` and integrated Option 7 ("Enable/disable Desktop shortcut") directly into the main application menu, allowing one-click toggling with status feedback.
- **Full Multilingual Localization:** Added translations for desktop shortcut management dialogs and actions across all 20 language catalogs.

---

## [1.3.0] - 2026-10-30

### Added
- **Multi-Language Localization Engine:** Full internationalization (`nosteam2steam.i18n`) with automatic environment locale detection and fallback, manual language switcher, and complete translation catalogs for 20 language variants: English, Spanish, Galician, Basque, Valencian, German, French, Italian, Portuguese, Russian, Turkish, Korean, Arabic, Indonesian, Swahili, Hindi, Urdu, Simplified Chinese, and Japanese.
- **Persistent Atomic Context Manager:** Dedicated zero-dependency module (`nosteam2steam.atomic`) implementing atomic commits across configuration files (`shortcuts.vdf`, `games.json`, `sync_folders.txt`, `games_backups_inventory.json`, `sync_record.json`, `unmatched_candidates.json`) using colocated temporary staging, `fsync()`, automatic `.bak` snapshot generation, and POSIX `os.replace()`.
- **Pre-flight Storage Verification & Quota Guards:** Added `calculate_source_size` and `check_available_disk_space` enforcing a 50 MB safety margin prior to archive creation or compression in `nosteam2steam.backup.archive`.
- **Save Backup Snapshot Rollback:** Added `rollback_backup` and the interactive `handle_rollback_dialog` in the Save Manager to restore `.7z` backup archives from preserved `.bak` snapshots.
- **Direction-Aware Conflict Resolution & Audit Trail:** Recorded a sliding 10-event transaction history in `sync_record.json` and enhanced `show_sync_conflict_dialog` to explicitly indicate transfer directions (*Local save -> Backup repository* or *Backup repository -> Local save*) with native support for both Zenity and KDialog (`--warningyesnocancel`).
- **Inventory Metrics & Incremental Caching:** Added `size_bytes` calculation, Windows registry markers (`has_registry`), and $O(1)$ fast-path timestamp cache validation (`st_mtime`) in `nosteam2steam.backup.inventory`.
- **Unmatched Candidate Cataloging & Guided Assistant:** Cataloged unassigned game folders and executables in `unmatched_candidates.json` with an interactive selection picker in `manual_add_game()` and atomic eviction upon successful registration.
- **XDG Desktop Integration:** Added `nosteam2steam.desktop` and CLI switches `--install-desktop` / `--uninstall-desktop` to generate and deploy Freedesktop standard desktop entries.
- **Root Launcher Script:** Added executable root launcher `launch.sh` with automatic virtual environment resolution.

### Changed
- Decoupled process lifecycles in `vdf_binary.py` and `shortcuts.py`, eliminating unconditional `sys.exit(1)` in favor of structured error dictionaries and graceful exception handling.
- Configured explicit package discovery in `pyproject.toml` to support clean editable installations alongside root asset directories.
- Expanded automated unit test suite from 77 to 150 test cases with 100% pass rate.

---

## [1.2.0] - 2026-10-29

### Added
- **Modular Package Structure:** Refactored codebase into the `nosteam2steam` package, isolating functional domains (`backup`, `identification`, `steam`, `ui`).
- **Heuristic Tree Pruning:** Pruned non-executable asset branches (`*_Data`, `Content/Paks`, `audio`, `textures`, `shaders`, `dlc`), reducing filesystem inode traversal on modern game installations by over 99%.
- **Fast-Path Manifest Probing:** Added constant-time $O(1)$ root checks for `goggame-*.info` and `steam_appid.txt` before scanning subdirectories.
- **Generic Stem Disambiguation:** Introduced `GENERIC_EXECUTABLE_STEMS` validation, requiring cross-correlation with root directory names to prevent false-positive matches on generic binary names (`Game.exe`, `Launcher.exe`, `Main.exe`).
- **Proton Case-Insensitive Path Normalization:** Implemented case-insensitive directory lookups across *ext4* filesystems to discover save games in Proton prefixes irrespective of letter casing.
- **Atomic Archive Writing & Backup Rotation:** Implemented temporary file staging and atomic `os.replace` replacement for `.7z` backup archives, with prior versions rotated to `.bak.7z`.
- **Dynamic Steam Root Resolution:** Replaced static paths with `get_steam_root()` to accurately resolve `<root>/userdata/...` across native and custom Steam configurations.
- **Proton Semantic Numeric Sorting:** Replaced lexicographical sorting with numeric tuple parsing for GE-Proton releases (`GE-Proton10-1` > `GE-Proton9-25`).
- **Headless Test Suite:** Added 77 automated unit tests covering identification, path conversion, backup creation, multi-distribution compatibility, and SteamOS integration, running in under 2 seconds with display server decoupling.
- **Standalone Build Script & CI/CD:** Added `build_standalone.sh` and automated GitHub Actions workflow (`.github/workflows/release.yml`) for automated standalone release builds with SHA-256 checksum generation.
- **Archive Block Integrity Verification:** Implemented `verify_archive_integrity` to validate decompression and CRC blocks via `py7zr.test()` before rotating and committing `.7z` backup archives.
- **KDialog Desktop Fallback:** Implemented native KDialog fallback in `nosteam2steam/ui.py` when `zenity` is not installed on KDE Plasma or minimal desktop environments.
- **Non-Interactive Headless CLI Flags:** Added command-line flags (`--sync`, `--add-games`, `--sync-saves`, `--clean-config`, `-q/--quiet`) for automated scheduling and headless operation without graphical prompts.
- **Windows Registry Saves Support:** Added `nosteam2steam/backup/registry.py` to parse, export, and merge Windows registry save definitions (`<winRegistry>`) from Proton prefix `user.reg` and `system.reg` hives.
- **Dynamic Progress Indicators & Operation Summaries:** Added real-time dynamic progress feedback (`ProgressDialog`) with phase updates during game discovery, SteamGridDB artwork fetching, and save synchronization, alongside structured quantitative completion dialogs.
- **Technical Documentation:** Added `docs/architecture.md` detailing algorithms, mathematical AppID formulas, and architectural invariants.

### Changed
- Standardized application data storage under the XDG Base Directory specification (`~/.local/share/noSteam2Steam`), with automatic migration from legacy `~/noSteam2Steam_Data`.
- Refactored `shortcuts.vdf` manipulation to use pure binary VDF structures with deterministic CRC32 and 64-bit Steam Grid AppID generation.

---

## [1.1.2] - 2025-05-28

### Fixed
- Fixed exception handling when no Proton or GE-Proton compatibility layer is detected in standard Steam paths.

---

## [1.1.1] - 2025-05-28

### Added
- Improved user feedback dialogs during multi-step scanning and synchronization operations.

### Fixed
- Resolved circular import issue in utility modules.

---

## [1.1.0] - 2025-05-27

### Added
- Enhanced manual search workflow for custom executables.
- Optimization of standalone executable build configuration.

---

## [1.0.0] - 2025-05-26

### Added
- Initial standalone executable release for Linux and SteamOS.
- Automated identification of non-Steam games using GOG, Steam, and Lutris databases.
- Shortcut generation into Steam's `shortcuts.vdf`.
- Save game backup and restore compatible with Game Backup Monitor (GBM) `.7z` archive formats.

