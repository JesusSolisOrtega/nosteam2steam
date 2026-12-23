# NoSteam2Steam

<p align="center">
  <a href="https://github.com/JesusSolisOrtega/nosteam2steam/releases/latest">
    <img src="https://img.shields.io/github/v/release/JesusSolisOrtega/nosteam2steam?color=blue&style=flat-square" alt="Latest Release">
  </a>
  <img src="https://img.shields.io/badge/Platform-SteamOS%20%7C%20Linux-informational?style=flat-square" alt="Platform">
  <img src="https://img.shields.io/badge/Python-3.10%2B-blue?style=flat-square" alt="Python Version">
  <img src="https://img.shields.io/badge/License-Personal%20%26%20Educational-green?style=flat-square" alt="License">
  <a href="https://ko-fi.com/F1F51F88U3">
    <img src="https://img.shields.io/badge/Donate-Ko--fi-FF5E5B?style=flat-square&logo=ko-fi&logoColor=white" alt="Donate on Ko-fi">
  </a>
  <a href="https://www.paypal.com/donate/?hosted_button_id=VVRC7ZTVFJWDU">
    <img src="https://img.shields.io/badge/Donate-PayPal-00457C?style=flat-square&logo=paypal&logoColor=white" alt="Donate on PayPal">
  </a>
</p>

**NoSteam2Steam** is an automated utility for Linux distributions (SteamOS, Arch, Fedora, Debian, Ubuntu, openSUSE) that discovers non-Steam games across native, Flatpak, and Snap package environments, registers them into Steam with official artwork and optimal compatibility settings, and synchronizes save game backups adhering to the **Game Backup Monitor (GBM)** standard.

---

## Key Features

- **Multi-Distribution & Multi-Package Support:** Native package systems (Pacman, DNF, APT, Zypper), Flatpak Steam (`com.valvesoftware.Steam`), Snap, and custom installations via `$STEAM_DIR`.
- **Automated Game Discovery:** Scans game directories (e.g., `~/Games`, Heroic, Lutris, and `Games` folders on drives mounted under `/run/media`, `/media`, and `/mnt`), matching metadata from GOG, Steam, and Lutris catalogs.
- **Steam Integration:**
  - Automatically updates `shortcuts.vdf` with generated entries and alphabetical reindexing.
  - Generates 32-bit shortcut IDs and 64-bit AppIDs for Steam Grid artwork.
  - Automatically extracts application icons from Windows `.exe` headers and fetches cover art, banners, and logos.
  - Detects and assigns the highest available Proton or GE-Proton compatibility layer across system-wide and user directories.
- **Save Game Backup and Synchronization:**
  - Two-way compatibility with Game Backup Monitor (GBM): restores archives made by GBM on Windows, and the archives it writes can be imported by GBM (*Tools → Import → Backup Files*). Games from the official GBM list carry GBM's own configuration, so importing never alters a GBM user's settings; other games get GBM-style paths. Registry saves are the exception (GBM keeps them as `.reg` files).
  - Three-way synchronization between local saves and a centralized backup folder: only the side that changed since the last sync is copied; when both changed, you decide (or, in headless mode, the game is skipped and reported). Nothing is overwritten silently.
  - Discovers save prefixes across all storage drives and secondary Steam libraries registered in `libraryfolders.vdf`.
  - Translates Windows environment paths (`<winAppData>`, `<winDocuments>`, etc.) and Linux native paths (`<xdgDataHome>`, `<xdgConfigHome>`) using case-insensitive path resolution on *ext4*.
  - Windows registry save support (`<winRegistry>`) via extraction and merge of Proton prefix `user.reg` and `system.reg` hives.
  - Honors GBM `FolderSave`, `FileType` and `ExcludeList` and keeps subfolders, so archives stay compatible with Game Backup Monitor.
  - Archives are never modified in place: each update is written to a temporary file, verified (CRC + content hash) and only then replaces the backup. The previous version is kept as `.7z.bak`, and temporary files are written outside the backups folder so Syncthing never sees half-written archives.
  - Restores decompress into a staging area first, write only the files that differ and snapshot every local file they overwrite or delete, so a damaged backup or a wrong choice never destroys local progress. Archive members that would land outside the save folder are refused.
- **Unified SQLite State Engine:** High-performance ACID storage with Write-Ahead Logging (WAL) and schema migrations (`user_state.sqlite3`), centralizing game definitions, shortcut mappings, save inventories, unmatched candidate queues, and synchronization logs with automatic migration from legacy JSON.
- **Storage Metrics & Abandoned Proton Prefix Reclamation:** Audits disk consumption across backup folders and Proton prefixes; safely cleans orphan `compatdata` prefixes with comprehensive multi-account, native Steam, and shortcut protections.
- **Cryptographically Verified Snapshot Purge:** Validates primary `.7z` CRC32 checksums before allowing deletion of redundant `.bak` snapshots, freeing storage safely.
- **Dual Dialog Backend & Headless Operation:** Native `zenity` with automatic fallback to `kdialog` on KDE Plasma desktops, and full CLI flag support for cron/systemd automation.
- **Multi-Language Localization:** Automatic detection of host system locale with translations for 20 languages (English, Spanish, Galician, Basque, Valencian, German, French, Italian, Portuguese, Russian, Turkish, Korean, Arabic, Indonesian, Swahili, Hindi, Urdu, Simplified Chinese, Japanese), runtime manual language switcher, and persistence.
- **Self-Contained Standalone Executable:** Distributed as a single binary with zero external package dependencies.

---

## Installation & Quick Start

### Option 1: Standalone Binary (Recommended)

No installation or configuration of Python packages is required. The standalone executable bundles all runtime dependencies (`py7zr`, `vdf`, `pefile`, etc.):

1. Download the latest `noSteam2Steam.bin` from the [Releases](https://github.com/JesusSolisOrtega/nosteam2steam/releases/latest) page.
2. Place the file in your preferred directory (for example, on your `~/Desktop`).
3. Grant execution permissions:
   ```bash
   chmod +x noSteam2Steam.bin
   ```
4. Run the application by double-clicking the file in Desktop Mode or launching it from the terminal:
   ```bash
   ./noSteam2Steam.bin
   ```

*(Note: A graphical dialog provider (`zenity` or `kdialog`) is required for interactive menus. `zenity` is pre-installed on SteamOS by default; `kdialog` is used automatically on KDE Plasma systems where `zenity` is absent.)*

---

### Option 2: Automated Desktop Installer

If you prefer an automated setup that copies files to `~/Games/noSteam2Steam` and creates a `.desktop` shortcut on your Desktop:

```bash
git clone https://github.com/JesusSolisOrtega/nosteam2steam.git
cd nosteam2steam
chmod +x installer.sh
./installer.sh
```

---

### Option 3: From Source (For Developers)

```bash
git clone https://github.com/JesusSolisOrtega/nosteam2steam.git
cd nosteam2steam
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
python3 -m nosteam2steam
```

To compile a standalone binary locally, run:
```bash
./build_standalone.sh
```

---

## Usage

When executed, NoSteam2Steam displays the main graphical menu with the following operations:

| Option | Action | Description |
| :--- | :--- | :--- |
| **1** | **Automatic Sync** | Full automated pipeline: discovers games, adds them to Steam with artwork, and synchronizes save backups. |
| **2** | **Add Games to Steam Automatically** | Runs the identification and Steam shortcut registration passes without performing save synchronization. |
| **3** | **Manually Add a Game to Steam** | Prompts to browse candidate executables or select an unlinked binary to register a custom Steam shortcut. |
| **4** | **Game Saves Manager** | Opens the **Save Manager** submenu for save backup synchronization, recovery, and snapshot rollbacks. |
| **5** | **Storage & Disk Maintenance** | Opens the **Storage Management** submenu for disk audits, Proton prefix cleanup, and snapshot purging. |
| **6** | **Settings and System Tools** | Opens configuration options: sync folders, desktop shortcuts, Syncthing service, language, and cache cleanup. |
| **7** | **Exit** | Closes the application. |

#### Dedicated Submenus

##### Save Manager (Option 4)
Dedicated to save game lifecycle operations:
1. **Synchronize Saves:** Compares content hashes (BLAKE2b) of the local save and the backup with the last sync record, copies whichever side changed and asks only when both changed.
2. **Restore Lost Saves:** Discovers save files across unindexed or historical Proton prefixes and restores them.
3. **Rollback Backup to Previous Snapshot:** Restores the previous backup version (`.bak`) or a snapshot of the local save taken before a restore.
4. **Select Backup Directory:** Configures custom or default backup repository paths.
5. **Back:** Returns to the main menu.

##### Storage & Disk Maintenance (Option 5)
Dedicated to disk space optimization and Proton container hygiene:
1. **Storage Metrics and Audit:** Generates an interactive visual report of backup storage and Proton prefix disk usage across all drives.
2. **Inspect & Clean Orphan Proton Prefixes:** Scans for abandoned Wine/Proton prefixes unreferenced by Steam shortcuts or active accounts, reclaiming disk space safely with 7-layer verification.
3. **Purge Verified Snapshots (.bak):** Tests primary `.7z` CRC32 integrity and deletes redundant `.bak` rotation files.
4. **Back:** Returns to the main menu.

##### Settings and System Tools (Option 6)
Dedicated to application environment configuration:
1. **Change Synchronized Game Folders:** Adds or removes monitored directories where games are discovered.
2. **Enable / Disable Desktop Shortcut:** Toggles desktop and application menu `.desktop` entries.
3. **Enable / Disable Syncthing:** Toggles the background systemd user service for multi-device save replication.
4. **Change Interface Language:** Selects and persists the interface language across 20 supported languages.
5. **Clean Configuration & Caches:** Selectively clears application databases, candidate queues, or downloaded grid artwork.
6. **Back:** Returns to the main menu.

### Command-Line Interface (CLI / Headless Mode)

For automated tasks, headless execution, or scheduling via `cron` or `systemd`, NoSteam2Steam supports direct CLI parameters:

```bash
# Run full automated scan, shortcut registration, and save sync without any dialog
# (save conflicts are skipped and listed; resolve them later from the Save Manager)
./noSteam2Steam.bin --sync --quiet

# Add games and artwork to Steam without syncing saves
./noSteam2Steam.bin --add-games

# Sync save backups without scanning for new games
./noSteam2Steam.bin --sync-saves

# Generate storage audit and metrics report in terminal
./noSteam2Steam.bin --storage-audit

# Inspect and safely clean abandoned Proton prefixes
./noSteam2Steam.bin --inspect-orphans
./noSteam2Steam.bin --clean-orphans

# Purge redundant .bak snapshots after verifying primary archive integrity
./noSteam2Steam.bin --purge-bak
```

| Flag | Description |
| :--- | :--- |
| `--sync`, `--auto` | Executes full pipeline: discovers games, updates shortcuts, and synchronizes saves. |
| `--add-games` | Scans directories and registers shortcuts and artwork without touching save backups. |
| `--sync-saves` | Synchronizes save files with the backup folder without directory scanning and prints a summary. |
| `--storage-audit` | Audits and outputs storage consumption across backups, snapshots, and Proton prefixes. |
| `--inspect-orphans` | Scans and lists unreferenced Proton `compatdata` directories without making changes. |
| `--clean-orphans` | Safely prompts and reclaims disk space from verified orphan Proton prefixes. |
| `--purge-bak` | Validates `.7z` CRC32 integrity and removes redundant `.bak` snapshots. |
| `--restore-lost-saves` | Restores missing saves (`auto`, `historical`, or `exhaustive`). |
| `--migrate` | Migrates legacy JSON databases and configurations to the unified SQLite engine. |
| `--clean-config` | Clears local game configurations non-interactively. |
| `--install-desktop` | Installs standard XDG desktop entry to application launcher and desktop. |
| `--uninstall-desktop` | Removes installed XDG desktop entries. |
| `-q`, `--quiet` | With CLI flags: never opens a dialog (conflicts are skipped and reported, Steam is not closed). In the menu: hides the summary dialogs. |
| `--lang`, `--language` | Specifies interface language (`en`, `es`, `gl`, `eu`, `ca`, `de`, `fr`, `it`, `pt`, `ru`, `tr`, `ko`, `ar`, `id`, `sw`, `hi`, `ur`, `zh`, `ja`). |

> [!IMPORTANT]
> Steam must be completely closed before modifying `shortcuts.vdf`. NoSteam2Steam detects if Steam is currently running and offers to close it gracefully (in SteamOS Game Mode and in `--quiet` runs it only warns). Only shortcuts created by NoSteam2Steam are ever removed, and never while their drive (SD card, USB disk) is unplugged.

---

## Save Synchronization and Multi-Device Setup

NoSteam2Steam uses **Game Backup Monitor (GBM)** archive specifications for save game backups:

- **Default Backup Directory:** `~/Backups` (configurable via `alternative_backups_path.txt` or via menu).
- **Format:** Standard `.7z` archives containing save files and a JSON metadata header describing original paths and timestamps.
- **Cross-Platform Sync:** Save archives can be synced seamlessly between your Steam Deck and a Windows PC using tools such as **Syncthing** (Syncthingy on Steam Deck), cloud storage, or local network transfers.

---

## Support and Donations

NoSteam2Steam is an independent, free, and open-source project created and maintained for the Linux and Steam Deck gaming community.

If this tool has saved you time or improved your experience on the Steam Deck, please consider supporting continued development, hardware testing, and maintenance:

<div align="center">

[![Donate on Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20the%20Project-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/F1F51F88U3)
&nbsp;&nbsp;&nbsp;&nbsp;
[![Donate on PayPal](https://img.shields.io/badge/PayPal-Donate-00457C?style=for-the-badge&logo=paypal&logoColor=white)](https://www.paypal.com/donate/?hosted_button_id=VVRC7ZTVFJWDU)

<br>

<a href="https://ko-fi.com/F1F51F88U3" target="_blank">
  <img src="https://ko-fi.com/img/githubbutton_sm.svg" alt="Buy Me A Coffee" height="38">
</a>

<p><i>Every contribution, no matter the size, is sincerely appreciated. Thank you!</i></p>

</div>

---

## Software Engineering & Quality Standards

NoSteam2Steam is built adhering to strict software engineering standards, strong typing, and automated verification suitable for production systems:

- **Canonical PyPA `src/` Layout:** Guarantees proper package boundary encapsulation, preventing development artifacts from bleeding into test runs or installations.
- **ACID State Management (SQLite WAL Mode):** Unifies application state into a single relational store (`user_state.sqlite3`) with `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, atomic transactions, and automated schema migration from legacy JSON formats.
- **Filesystem & I/O Resilience:** Zero-dependency atomic writers (`nosteam2steam.atomic`) leveraging POSIX `os.replace()` preceded by explicit `os.fsync()` and pre-write `.bak` snapshots. Case-insensitive path normalization across *ext4* filesystems resolves Windows-to-Linux path discrepancies seamlessly.
- **Heuristic Tree Pruning ($O(K)$ Bounds):** Bypasses massive static asset subtrees (`*_Data`, `Content/Paks`, `shaders`), reducing filesystem traversal cost from $O(N)$ engine assets to $O(K)$ candidate binaries (eliminating $>99\%$ of inode lookups on slow storage).
- **Cryptographic Archive Verification:** Uses `py7zr` CRC32 block testing to mathematically verify primary archive integrity prior to purging rotation snapshots.
- **Automated Verification Matrix:**
  - **100% Test Pass Rate (224 Tests):** Combines unit tests, property-based tests, and end-to-end integration pipelines running in ~13 seconds.
  - **Property-Based Testing (Hypothesis):** Validates arithmetic invariants ($0 \le n \le 10^{18}$ byte conversions, CRC32 transformations, and serialization round-trips).
  - **Mock-Free E2E Pipeline:** Exercises real filesystem lifecycles (discovery $\rightarrow$ binary VDF serialization $\rightarrow$ save synchronization $\rightarrow$ storage reclamation).
  - **Static Analysis Parity:** Zero errors and zero warnings across `ruff`, `mypy` (76 modules), and `pyright`.
  - **Complexity Invariants:** Enforces Cyclomatic Complexity $\text{CC} \le 10$ and parameter arity $\le 5$ (`PLR0913`) across 100% of functions.
  - **Universal Localization Parity:** 20 translation catalogs maintained at exact 100% key parity (226 keys each), verified through AST token analysis.

---

## Technical Documentation & Contributing

- For in-depth technical documentation covering filesystem pruning algorithms, Steam AppID mathematical calculations, and Proton prefix conversion mechanics, see the [Technical Architecture Specification](docs/architecture.md).
- How backups interoperate with Game Backup Monitor and how Ludusavi save paths map into Proton prefixes, as established from both tools' sources and data: [GBM and Ludusavi Compatibility Notes](docs/gbm-compatibility.md).
- For coding conventions, static analysis guidelines, and test execution standards, see [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Credits and References

- **Game Backup Monitor (GBM):** Specification for save backups and metadata structure ([mikemaximus.github.io/gbm-web](https://mikemaximus.github.io/gbm-web/)).
- **Ludusavi Manifest:** Multi-platform save file directory specifications ([github.com/mtkennerly/ludusavi-manifest](https://github.com/mtkennerly/ludusavi-manifest)).
- **Lutris:** Metadata provider and runner data ([lutris.net](https://lutris.net/)).
- **Valve Python VDF:** KeyValues parsing and serialization implementation.
- **Steam Shortcut Manager & SteamRomManager:** Reference implementations for AppID derivation and binary shortcut structures.

---

## License

Copyright (c) 2025 Jesús Solís Ortega.

This software is distributed for **educational and personal use only**. Commercial use, distribution, sublicensing, sale, or integration into for-profit products or services is prohibited without prior written consent from the author. Non-commercial use, copying, and modification are permitted provided that this copyright notice remains intact.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED.
