# Technical Architecture Specification

This document provides a detailed technical reference for the architecture, data structures, algorithms, and subsystem interactions of **NoSteam2Steam**.

## Table of Contents

- [0. Context, Design Philosophy, and Engineering Evolution](#0-context-design-philosophy-and-engineering-evolution)
- [1. System Overview](#1-system-overview)
- [2. Identification Subsystem](#2-identification-subsystem)
- [3. Steam Integration Subsystem](#3-steam-integration-subsystem)
- [4. Save Game & Backup Subsystem](#4-save-game--backup-subsystem)
- [5. System Resiliency and Localization Subsystems](#5-system-resiliency-and-localization-subsystems)
- [6. Verification and Quality Assurance Standards](#6-verification-and-quality-assurance-standards)
- [7. Codebase Architecture & Implementation Guidelines](#7-codebase-architecture--implementation-guidelines)
- [8. Storage Auditing and Orphan Prefix Inspection Subsystem](#8-storage-auditing-and-orphan-prefix-inspection-subsystem-nosteam2steamstorage)
- [9. Unified Persistence and State Architecture](#9-unified-persistence-and-state-architecture-nosteam2steamuser_state)
- [10. Testing Strategy and Verification Matrix](#10-testing-strategy-and-verification-matrix)
- [11. Valve Binary KeyValues (VDF) Protocol Specification](#11-valve-binary-keyvalues-vdf-protocol-specification)
- [12. Valve Identity Mathematics Reference Matrix](#12-valve-identity-mathematics-reference-matrix)
- [13. Deep Reverse-Engineering Insights: Proton & Wine Prefixes](#13-deep-reverse-engineering-insights-proton--wine-prefixes)
- [14. Portable Executable (PE) Resource Extraction Engine](#14-portable-executable-pe-resource-extraction-engine)
- [15. Cross-Process Active Prefix Safety Engine](#15-cross-process-active-prefix-safety-engine)

---

## 0. Context, Design Philosophy, and Engineering Evolution

### 0.1 Background and Problem Statement

The Linux gaming ecosystem, particularly following the deployment of Valve's SteamOS on handheld hardware (Steam Deck), presents a bifurcated execution model:
1. **Steam Ecosystem:** Native integration with Valve's `gamescope` compositor, fine-grained controller mapping (Steam Input), suspend/resume power management, and per-title Proton compatibility layer selection.
2. **Non-Steam Ecosystem:** Installations originating from independent digital storefronts (GOG, Epic Games Store, itch.io) or manual installations.

Historically, users relied on third-party wrapper launchers (e.g., Heroic Games Launcher, Lutris) or manual filesystem copying to bridge this gap. However, this introduced two major limitations:
- **Save Game Discontinuity:** Game progress remained isolated within local Wine prefixes or distinct Windows directories, lacking automated, platform-agnostic synchronization mechanisms.
- **Runtime Performance & Battery Overhead:** Running wrapper applications (often Electron or heavy GUI frameworks) in the background under `gamescope` consumed unnecessary system memory (300–500 MB) and CPU cycles, while introducing instability during system sleep/resume cycles.

NoSteam2Steam began as an exploratory script to solve save synchronization between a desktop Windows workstation and a Steam Deck. As operational requirements expanded, the project evolved into an autonomous systems utility that eliminates wrapper overhead entirely, integrating non-Steam games directly into Steam's native binary shortcut database while enforcing bidirectional save synchronization.

### 0.2 Architectural Trade-Off: Native Shortcuts vs. Wrapper Launchers

The primary architectural decision of NoSteam2Steam is the **complete elimination of runtime background processes**. Rather than acting as an intermediary launcher, NoSteam2Steam functions strictly as an ahead-of-time configuration and synchronization engine:

| Evaluation Criterion | External Wrapper Launchers (Heroic / Lutris) | Native Steam Shortcut Model (NoSteam2Steam) |
| :--- | :--- | :--- |
| **Runtime Footprint** | Constant memory allocation (Electron/Python processes active in background). | **Zero runtime overhead** (Game executes directly under Steam/Proton without wrapper processes). |
| **Compositor Integration** | Indirect integration; window focus issues and input latency under `gamescope`. | **Direct native integration** with `gamescope`, Steam Input, and hardware performance overlays. |
| **Suspend / Resume** | Higher risk of audio buffer underruns or controller desynchronization after wake. | **Deterministic sleep/resume** handled natively by Valve's kernel and compositor stack. |
| **Desktop vs. Game Mode Separation** | Requires desktop interaction or launcher navigation in handheld mode. | **Desktop Mode used solely for maintenance**; gaming experience remains 100% native in Game Mode. |

### 0.3 The Visual Parity & Metadata Challenge

Integrating executables into Steam's `shortcuts.vdf` historically produced visually incomplete entries ("grey blank squares") in Steam's library UI, degrading the user experience. Achieving aesthetic parity with commercial Steam titles required solving two non-trivial engineering challenges:
1. **PE Binary Icon Extraction:** Windows binaries (`.exe`) encapsulate icons within PE resource sections (`.rsrc`). NoSteam2Steam implements binary parsing via `pefile` to extract the highest-resolution icon embedded within the binary header, convert it to PNG, and cache it persistently under `$XDG_DATA_HOME/assets/`.
2. **Deterministic AppID Mathematical Mapping:** Steam Grid artwork relies on 64-bit unsigned integer AppIDs derived from CRC32 hashes of the executable path and title string. A failure in signing bit arithmetic prevents Steam from binding downloaded covers, heroes, and logos to the shortcut.

### 0.4 Evolutionary Phases & Technical Debt Management

The trajectory of the codebase demonstrates an iterative engineering response to scaling and architectural limits:

```mermaid
flowchart TD
    P1["<b>Phase 1: Ad-hoc Prototype</b><br/>• Script for cross-platform save copying<br/>• Initial environment path translation<br/>• Ext4 case-divergence fragility"]
    P2["<b>Phase 2: Steam Engine Integration</b><br/>• Deterministic AppID math (CRC32 signed/unsigned)<br/>• Valve Binary VDF parser and serializer<br/>• Windows PE icon extraction & SteamGridDB integration"]
    P3["<b>Phase 3: Filesystem Optimization</b><br/>• Heuristic directory pruning algorithm<br/>• Traversal complexity reduced from O(N) to O(K)<br/>• Inode lookup minimization on MicroSD storage"]
    P4["<b>Phase 4: Architectural Refactoring</b><br/>• Migration from 6 flat JSON files to ACID SQLite (WAL mode)<br/>• Transactional integrity with schema versioning<br/>• Decoupled domain architecture (backup, identification, steam, storage)"]
    P5["<b>Phase 5: Production Hardening</b><br/>• Canonical PyPA src/ segregated layout<br/>• Abandoned Proton prefix reclamation with safety predicates<br/>• Cryptographically verified .bak purge (py7zr CRC32)<br/>• Property-based testing (Hypothesis) and mock-free E2E pipeline"]

    P1 --> P2 --> P3 --> P4 --> P5
```

### 0.5 Architectural Decision Records (ADR Summary)

| Identifier | Context / Decision | Architectural Rationale | Trade-offs & Mitigations |
| :--- | :--- | :--- | :--- |
| **ADR-001** | Unified SQLite Relational Engine (`user_state.sqlite3`) over Multi-JSON storage. | Eliminates partial state corruption during unexpected power loss; enables ACID transactions, indexation, and linear schema versioning. | Introduces SQLite dependency (built into Python standard library); mitigated via automated transparent migration engine for legacy JSON files. |
| **ADR-002** | Heuristic Directory Pruning ($O(K)$) over Full Recursive Traversal ($O(N)$). | Modern games contain $>10^5$ asset files in known subdirectories (`*_Data`, `Content/Paks`). Scanning them introduces multi-second delays on MicroSD storage. | Risk of missing non-standard binaries inside asset trees; mitigated by allowing user-defined manual overrides and shallow directory indexing ($D \le 3$). |
| **ADR-003** | Multi-Layer Active Safety Predicates for Orphan Reclamation. | Deleting a Proton prefix deletes all Wine registry data and local user saves. Deletion must strictly avoid false positives across multiple Steam accounts and external launchers. | Increased scan latency when analyzing `/proc` and `libraryfolders.vdf`; mitigated by caching active AppIDs in memory during audit runs. |
| **ADR-004** | Cryptographic CRC32 Payload Verification prior to Backup Snapshot Unlink. | Reclaiming space by deleting `.bak` files must never leave the user with an unrecoverable, damaged primary archive. | Decompressing and validating 7z archive blocks incurs CPU overhead; mitigated by running verification only upon explicit user request. |
| **ADR-005** | Segregated `src/` Layout (PyPA Standard) over Flat Package Layout. | Prevents local development directory pollution during testing; guarantees that `pytest` and interactive interpreters test the installed package boundaries. | Requires editable install (`pip install -e .`) during development; fully supported via `pyproject.toml` and root launcher scripts. |

### 0.6 Interface Philosophy: Abstracting Systems Complexity for Non-Technical Users

A core engineering tenet of NoSteam2Steam is the strict separation between underlying systems complexity and operational user friction. The utility manipulates low-level primitives—including Wine prefix registries, POSIX atomic file exchanges, CRC32 bitwise arithmetic, and Valve's proprietary binary VDF serialization—without imposing technical overhead upon end users:

1. **Dual-Tier Interface Architecture:**
   - **Graphical Wizard Layer:** Integrates desktop dialog backends (`zenity` and `kdialog`) to deliver guided workflows with automated environment discovery, eliminating the necessity for shell interaction or terminal proficiency during desktop maintenance.
   - **Headless Scriptable Interface:** Exposes every interactive subsystem through declarative CLI flags (`--storage-audit`, `--clean-orphans`, `--purge-bak`, `--restore-lost-saves`, `--migrate`) with standard POSIX return codes and structured logging, facilitating automated integration within systemd user units and unattended scripts.
2. **Defensive Defaults and Fail-Safe Execution:**
   Operational workflows default to non-destructive paths (e.g., atomic file staging with `.bak` snapshots, multi-predicate active prefix safety guards, and read-only storage audits). Non-interactive invocations explicitly abort destructive operations when executed without a controlling TTY, preventing accidental data loss in automated environments.
3. **Deterministic Exception Interception:**
   Complex failure states—such as diverging save game timestamps, alternative AppID assignments across client revisions, or corrupted primary archives—are intercepted and resolved through deterministic heuristics or guided three-way arbitration prompts, avoiding manual filesystem intervention.

---

## 1. System Overview

NoSteam2Steam automates three interconnected domains within Linux and SteamOS gaming environments:
1. Discovery and heuristic identification of non-Steam game installations.
2. Registration, asset fetching, and compatibility layer assignment in the Steam client.
3. Save file synchronization and archiving adhering to the Game Backup Monitor (GBM) specification.

```mermaid
flowchart TD
    subgraph Discovery ["1. Identification Pipeline"]
        A["Root Directories (~/Games)"] --> B["Scanner & Directory Cache"]
        B -->|Prune asset dirs| C["Heuristic Filter"]
        C --> D{"Fast Probe O(1)"}
        D -->|Found| E["Platform Resolver (GOG/Steam)"]
        D -->|Not Found| F["Manifest Resolver (XML/YAML/Lutris)"]
        E --> G["Candidate Disambiguation"]
        F --> G
    end

    subgraph Integration ["2. Steam Integration"]
        G --> H["AppID & Shortcut ID Math"]
        H --> I["Proton Semantic Version Ranker"]
        I --> J["Binary VDF Serialization"]
        J --> K["Steam shortcuts.vdf"]
        H --> L["Artwork & Icon Extraction"]
        L --> M["Steam Grid Cache"]
    end

    subgraph Backup ["3. Save Synchronization"]
        N["GBM / Ludusavi Save Paths"] --> O["PathConverter (Proton ext4 Normalization)"]
        O --> P["Content hashes + sync record"]
        P --> Q{"plan_sync (three-way)"}
        Q -->|Unchanged| R["No-op"]
        Q -->|Backup changed| S["Staged restore + local snapshot"]
        Q -->|Local changed| T["Staged .7z write + version rotation"]
        Q -->|Both changed| U["Ask (GUI) / skip and report (headless)"]
    end
```

---

## 2. Identification Subsystem

### 2.1 The Filesystem Traversal Problem

On Linux file systems (notably *ext4* on SteamOS internal NVMe drives and *ext4/exFAT/btrfs* on MicroSD cards), naive recursive directory traversal poses severe performance limitations. Modern game engines (e.g., Unity, Unreal Engine) distribute thousands of static asset files across deep hierarchies. For example, a standard game installation may contain over 13,000 files, with more than 99.8% located within `*_Data` or `Content/Paks` subdirectories.

Traversing these asset directories causes excessive random inode lookups, which on MicroSD storage with cold VFS caches can introduce 2 to 5 seconds of latency per game directory. Furthermore, Proton prefixes contain `.wine/dosdevices/z:` symlinks pointing to `/`, which can cause uncontrolled traversals into system root filesystems if symlinks and hidden directories are not strictly isolated.

### 2.2 Heuristic Tree Pruning

To maintain bounded $O(K)$ traversal cost (where $K$ represents the count of candidate binary nodes rather than total game assets), the scanner implements strict heuristic pruning in `nosteam2steam.identification.scanner`:

1. **Asset Directory Pruning:** Any directory whose lower-case name matches known asset containers is discarded immediately without inspecting its children:
   $$\text{Prune}(D) \iff D \in \{\text{content}, \text{paks}, \text{audio}, \text{sound}, \text{music}, \text{textures}, \text{shaders}, \text{dlc}, \dots\} \lor D \text{ ends with } \texttt{\_data}$$
2. **Hidden Directory and Symlink Isolation:** Hidden directories (names beginning with `.`) and symbolic links are excluded at the directory collection phase, preventing infinite loops or traversal of host filesystem trees via Wine prefix symlinks.
3. **Directory Tree Memoization:** The `DirectoryCache` stores evaluated trees per root folder, ensuring that subsequent matching passes (`PlatformResolver`, `CandidateResolver`) reuse existing in-memory directory structures rather than issuing redundant `os.walk` or `os.scandir` system calls.

### 2.3 Fast-Path Root Probing

Before executing deep manifest or catalog searches, the platform resolver performs constant-time $O(1)$ probes in the game root folder:
- **GOG Game Manifest:** Direct check for `goggame-*.info`. If present, title, game ID, and launcher executable are read directly from JSON.
- **Steam AppID File:** Direct check for `steam_appid.txt`. If present, the numerical AppID is mapped to existing Steam catalog data.
- **Auxiliary Manifests:** `appid=` patterns (and an `appid` key in JSON) in `.ini`, `.txt`, `.cfg` and `.json` files: every such file up to depth $D \le 2$, then, deeper, only files in a folder that holds an executable. Steam emulator configs (`steam_emu.ini` and the like) sit next to the executable, which Unreal games keep three levels down (`<Game>/Binaries/Win64`). Files over 1 MB are not read: they are game data. The first versions read every such file at any depth.

A store ID found on disk is not always in the catalog: IDs the catalog does not have (a Space Haven copy carries `3928990`, while the catalog knows the game as `979110`), games newer than the manifest, and the placeholder `480`. App ID `480` is Valve's *Spacewar* test app, a common placeholder in test builds and Steam emulator setups; it is in the catalog, so looking it up would name every such game "Spacewar". `PlatformResolver` therefore skips `PLACEHOLDER_STEAM_APPIDS` and, when the ID lookup fails, looks the game up by the title from the platform file and by the folder name (raw, then cleaned of release tags, §2.10). A match by name takes the catalog's store IDs and attaches its save paths and GBM configuration. Without this fallback such games were identified without them; backups still found the save paths by name, but only when the game's name was a catalog title.

### 2.4 Stem Disambiguation for Generic Binary Names

Certain executable files share common generic binary names across distinct titles (e.g., `Game.exe`, `Launcher.exe`, `Main.exe`, `start.exe`). Matching such binaries strictly by filename against global databases (such as PCGamingWiki or Lutris catalogs) results in false positive collisions.

The candidate resolver enforces a disambiguation guard:
```python
if stem.lower() in GENERIC_EXECUTABLE_STEMS:
    score = simple_match_score(folder_name, candidate_name)
    if score < 50:
        # Reject candidate to avoid false-positive catalog misidentification
        continue
```
This guarantees that an executable named `Game.exe` inside a directory `/Games/Hades/` is not falsely classified as an unrelated historical title whose primary binary was also cataloged as `Game.exe`. `java` and `javaw` are generic stems as well: 31 catalog games launch a bundled `jre*/bin/javaw.exe`, so that executable only identifies a game whose title fits the folder name.

`simple_match_score` (`heuristics.py`) compares normalized titles (lowercase, punctuation and separators collapsed to single spaces):

| Relation | Score | Example |
| :--- | :---: | :--- |
| Same title | 100 | `Space Haven` / `space haven` |
| Same title, different spacing | 95 | `DeadCells` / `Dead Cells` |
| One title inside the other, on whole words | $60 + 30 \cdot \frac{\lvert short \rvert}{\lvert long \rvert}$ | `Hades` / `Hades II` → 78; `Deep` / `Menace from the Deep` → 66 |
| Otherwise, shared words | $80 \cdot \frac{\lvert common \rvert}{\max(\lvert words \rvert)}$ | `Menace from the Deep` / `7th Deep` → 20 |

Containment never counts inside a word (`Hades` does not match `Shades`). A fuzzy catalog match needs `FUZZY_ACCEPT_SCORE` (70), so a single shared word is never enough on its own.

### 2.5 Binary Selection and Architecture Ranking

Executables treated as non-games are discarded before any matching (`is_ignored_executable`): the exact names in `config.IGNORED_FILES` (redistributables, tools, Java helpers, and generic names such as `launcher` or `updater`) and the installer patterns of `is_installer_executable`: uninstallers (`unins<digits>`, `uninstall`), installers (`setup`, GOG offline installers `setup_<slug>_<version>_(<id>).exe`, `dxwebsetup`), redistributables (`*redist*`, `dotnetfx*`) and engine crash reporters (`UnityCrashHandler64`, `CrashReportClient`, `crashpad_handler`). A folder that only holds an installer is not a game. Only the installer patterns are certain: `IGNORED_FILES` also holds names that are the real entry point of some games, so the unmatched-candidate list (§2.6) uses the patterns alone.

The executable is then chosen in one of two ways:

1. **From a catalog launch path** (`paths.select_best_path`): the launch paths of the matched entry are ranked by OS and bitness conditions (`sort_launch_paths`), which drops macOS bundles (`*.app`) and paths whose conditions are all macOS (`Game.app/Contents/MacOS/Game`, about 4,000 in the manifest); architecture variants of the file name are generated (`x64`/`x86`/`win64`/`win32`/`x64vk`/`x86vk`), and among the variants present on disk the one matching the host bitness wins, preferring Vulkan builds when Vulkan is available. `vulkaninfo` is only run when a Vulkan variant is among the candidates, and its answer is cached for the process; when it is not installed (it comes with the optional vulkan-tools package), Vulkan drivers in `/usr/share/vulkan/icd.d` count as support.
2. **By name** (`heuristics.rank_executables`), when there is no usable launch path: the cleaned executable name (launcher and architecture affixes removed, `CamelCase` split) is scored against the game title with `simple_match_score`; ties go to the shallower path, then to non-generic names, then alphabetically, so the choice is stable. A GOG `goggame-*.info` primary play task is used directly when present.

Once a game is registered, its executable is kept on later runs while it still exists, lies in the same game folder and is not an installer or tool (`data_manager.keep_known_executable`). The Steam shortcut AppID is derived from the executable path, and Proton keeps one prefix per AppID: switching to another executable of the same game, because heuristics improved or a new `*.console.exe` appeared, would leave a duplicate shortcut (the old one is not pruned while its executable exists) and move the game to a new prefix. Saves would survive that move, through the backup sync and the identifier history used by lost-save recovery (§4.6), but the duplicate would not go away. Games added manually are never re-identified.

### 2.6 Unmatched Candidate Cataloging and Guided Manual Registration

A folder whose executables match no catalog entry is not registered automatically: a wrong guess would create a Steam shortcut, with Proton configured, that the user never confirmed. `nosteam2steam.identification.matcher.GameMatcher` inspects the directory structure up to a bounded depth ($D \le 3$) to identify prospective executable binaries, excluding only installers, uninstallers, redistributables and crash reporters (`is_installer_executable`; a name such as `Launcher.exe` stays, the user decides), and offers the folder in the manual addition assistant. Its executables are ordered as for identified games (`rank_executables`, §2.5: the name closest to the folder's title first, then the shallowest); the shortest name used to come first, which could be a helper (`Run.exe`). Folders of games already registered, by the user or by older versions that registered unknown games, are not offered again while those games can get a shortcut (§3.5).

Discovered candidates are persisted into the `unmatched_candidates` table of `user_state.sqlite3`, replacing only the candidates of the sync folder just scanned (identification runs once per sync folder, and a folder that no longer has candidates has its old ones cleared) (with optional debug export to `unmatched_candidates.json` when `NOSTEAM2STEAM_DEBUG_JSON=1`):
```json
[
  {
    "folder_name": "HollowKnight",
    "folder_path": "/home/user/Games/HollowKnight",
    "exe_path": "/home/user/Games/HollowKnight/hollow_knight.exe",
    "all_exes": ["/home/user/Games/HollowKnight/hollow_knight.exe"]
  }
]
```

The manual addition assistant (`nosteam2steam.identification.manual_adder.manual_add_game`) ingests this catalog at launch:
1. **Interactive Candidate Selection:** Presents detected unassigned titles directly to the user in a graphical menu prior to prompting for file-browser navigation. A folder with several executables (the game and its tools, 32 and 64-bit builds) then lists them, relative to the folder, the most likely first, with the file browser as the last option.
2. **Suggested title:** from the game's own files when they name it (`goggame-*.info`; a Steam App ID from `steam_appid.txt` or a config file, §2.3, looked up in the catalog; a Unity game's `<Exe>_Data/app.info`, whose second line is the product name), otherwise the cleaned executable name (§2.5). App ID `480` is ignored.
3. **Lutris search with variants** (`title_search_variants`): Lutris finds titles by the words they contain, so `Witcher3` and *Darksiders 3* (listed as *Darksiders III*) return nothing. The typed title, the suggested title and the executable's name are searched, each also with letters and digits apart (`Witcher 3`) and without a trailing sequel number (`Darksiders`), up to six queries in parallel. A derived query of two letters (`FF` from `FF7`) is dropped; a typed one (`Ys`) is not.
4. **Ranking** (`rank_lutris_results`): results are merged by slug; those whose Steam or GOG ID is the one found in the game's files come first, then the closest title to the typed title, the suggested title or the executable name (`simple_match_score`, then `difflib` as a tie-breaker), with roman numerals read as digits, so *Darksiders III* comes before *Darksiders 4* for *Darksiders 3*.
5. **Choice:** the user picks a result, searches another title (the dialog reopens with the last one) or registers the typed title without catalog data. With no result the dialog still asks; it used to register the typed title silently.
6. **Save paths and GBM configuration:** looked up by the chosen game's Steam or GOG ID (exact), then by title, then by the executable's name, except for generic or tool names (`game.exe`, `launcher.exe`, `javaw.exe`), which belong to some other catalog game.
7. **Key:** the game is stored under its top-level folder in the innermost sync folder that holds it, the same key identification uses, which is also the `install_dir` that `<base>` save paths are resolved from (§4.2). Outside the sync folders, the nearest ancestor that is not a binaries folder (`bin`, `x64`, `Win64`, `Binaries`...). The executable's own folder was used before: every Unreal game was stored as `Win64`, each one replacing the previous one. When another game added by hand already has the key (two games in one folder), the new one is stored as `<folder> (<title>)`; an identified entry under the key, or one of the same game, is replaced, since the user is correcting it.
8. **Transactional Catalog Eviction:** Upon successful registration and persistence of the game into `installed_games`, the corresponding executable entry is purged from `unmatched_candidates` via an indexed SQL `DELETE` query to prevent stale queue accumulation. So is the candidate of the folder holding the executable, when another of its executables was chosen or browsed to; the next identification would leave the registered folder out anyway.

Most of these steps restore the bash assistant of the first versions (`identify_game/src`), which searched slug variants of the executable name in parallel, removed trailing numbers and roman numerals, merged duplicates, ranked by edit distance to the executable name and offered to retry with another name. It also read an App ID and a title from the game's files, but only to set a priority: the App ID's was compared with result titles, so it never applied, and the title's was sorted in reverse, putting the matching result last. Neither was searched. Here the title is searched, and a result with the App ID comes first.

### 2.7 Unified Single-Pass Confidence Cascade

To eliminate redundant directory walks and fragmented execution phases, `nosteam2steam.identification.matcher.GameMatcher` executes a unified single-pass folder resolution pipeline:

1. **Install Directory Matching (Level 0):** Immediate evaluation of root folder and shallow subdirectories ($D \le 3$) against `ludusavi_install_dirs` via `process_root_folder`; the matched entry's launch paths select the executable (§2.5).
2. **Explicit Manifest Fast-Probe ($O(1)$):** Immediate root inspection for `goggame-*.info` or `steam_appid.txt`. If present, resolution terminates conclusively without recursive directory traversal.
3. **Platform Authoritative Resolution:** Scans the memoized item list for explicit platform configurations (Steam, GOG, emulator metadata), with the name fallback of §2.3.
4. **Catalog Executable Resolution:** Candidate executables are looked up in `manifest.sqlite3` in batch: GBM process names (`get_xml_game_names`), Ludusavi executable names (`get_by_exes`) and launch paths (§2.9), then the bundled Java runtime.
5. **Title Resolution:** an exact catalog title equal to the folder name (raw or cleaned of release tags), then fuzzy matching: words of the folder and executable names fetch candidates (`get_fuzzy_matches_by_tokens`, ranked by shared words), and each candidate is scored against the *whole* titles (§2.4).
6. **Zero-Disk Unmatched Triage:** Folders that cannot be resolved extract executable candidates directly from the in-memory item collection ($D \le 3$), bypassing secondary disk walks and persisting directly into `UserStateDatabase`.

### 2.8 Lutris Lookup

`nosteam2steam.identification.lutris.LutrisDataEnhancer._get_lutris_data` finds the Lutris entry of an identified game with at most two requests:
- **Catalog slug:** when the catalog gives a `lutris_id`, `query_lutris_game_by_slug` returns that entry and nothing else is requested.
- **Title search:** otherwise one search by the game's title. The Lutris search matches titles only: a Steam or GOG ID returns no results (checked with `588650`, `1145360` and `1940986061`), and the `steamid`/`gogid` query parameters are ignored. Among the results, the one whose `provider_games` lists the game's Steam ID, then its GOG ID, is taken (`provider_ids`; a game may list several GOG IDs); else one whose name or alternative name (`aliases`, `lutris_names`) equals the title, the best of them by `_find_best_match`. The store ID finds the game when Lutris spells the title otherwise (*Iratus Lord of the Dead* / *Iratus: Lord of the Dead*).

The game detail page (`/api/games/<slug>`) leaves `provider_games` empty and gives `steamid` instead; `provider_ids` reads both forms. Manual addition ranks its Lutris results with the same helper (§2.6).

### 2.9 Ludusavi Catalog Lookups

`manifest.sqlite3` is compiled from the Ludusavi manifest and the official GBM list (`manifest_compiler.py`). The tables that drive identification:

- **`ludusavi_launch_paths`:** `launch:` keys with `<base>/` removed, lowercased. They are relative to the install folder, and 8529 of 63467 are nested (`bin/win64/game.exe`). The install folder can be any ancestor of the executable below the library folder (`Emberward.v1.0/Emberward.v1.0/Emberward.exe`), so `CandidateResolver._get_by_launch_path` tries every suffix of two or more components of the executable's path, longest first. The bare file name is left to `ludusavi_executables`.
- **`ludusavi_install_dirs`:** `installDir` values, the folder a store installs into; compared with folder names in step 1 of the cascade.
- **`ludusavi_names`:** titles and aliases, lowercased, for exact lookups. The manifest lists alternative titles as entries that only name the real one (`Aces: {alias: Aces and Adventures}`, 1141 of them): such an entry is not compiled as a game; its title, and its words in `ludusavi_fuzzy`, point to the game it names, following aliases of aliases (a cycle keeps its entries as they are). A GBM entry named like an alternative title (*Baldur's Gate III*) attaches to that game. These entries used to be compiled as games without save paths or IDs, and 363 real titles resolved to one of them. Entries with data of their own and an `alias` list keep both names.

The compiler version is stored in the database (`PRAGMA user_version`, `MANIFEST_DB_VERSION`); a database built by an older compiler is rebuilt once, both when the manifests are refreshed and when the repository opens it, even if the manifests did not change. Manifests are downloaded again after 24 hours only when the server's `ETag` changed or its `Last-Modified` date (parsed as a date) is newer than the local copy; the current servers send only an `ETag`.
- **`ludusavi_fuzzy`:** title words longer than two characters. Retrieval groups by game and orders by the number of distinct shared words before applying the limit. Common words would otherwise fill the limit with arbitrary games: `the` alone appears in 7630 titles.

Executable paths are kept with their real casing, because they are launched on case-sensitive file systems; only lookup keys are lowercased. Save path placeholders and their Proton locations are listed in [`gbm-compatibility.md`](gbm-compatibility.md#5-ludusavi-paths-under-proton).

### 2.10 Findings from Real Game Libraries

Running the cascade on a real library (folders from stores, GOG installers and downloaded copies) surfaced these cases, all covered by `tests/test_identification.py`:

| Folder | Problem | Behavior now |
| :--- | :--- | :--- |
| `Menace from the Deep` | the word `deep` alone matched *7th Deep* | offered for manual addition |
| `Space Haven` | app ID `3928990` not in the catalog: identified without save paths, GBM config or catalog ID (backups found the paths later by name) | found by title |
| `Baten Kaitos I & II HD Remaster` | folder-name words never used to find candidates: no catalog match | exact title match |
| `Emberward.v1.0` | release tag in the folder name; executable path lowercased (did not exist on disk, so no shortcut) | release tags removed; real casing kept |
| `Iratus Lord of the Dead GOG` (installer only) | GOG installer `setup_…_(47982).exe` registered as the game | not a game |
| any folder with `steam_appid.txt` = `480` | would be named *Spacewar* | placeholder ignored, found by name |

Release tags removed from folder names before title lookups (`clean_folder_name`): version tokens (`v1.0`, `v1.01.03`, `build123`), a parenthesized year (`(2017)`), and scene or store suffixes (`GOG`, `SteamRIP.com`, `Repack`, `Portable`, `FitGirl`, `DODI`, `ElAmigos`, `MULTI`, `PROPER`, `Goldberg`).

Measured cost: identifying a library of about twenty folders takes under one second with a warm file system cache (cold MicroSD cards are slower, §2.1). A Java game with a bundled runtime holds about 6900 files; tree pruning (§2.2) and the shared `DirectoryCache` keep it to a single directory walk.

### 2.11 Comparison with the First Identification Pipeline (≤ 1.1.2)

Up to version 1.1.2, identification ran three passes over each sync folder: install folders (`find_root_directory`), platform files (`goggame-*.info`, `steam_appid.txt`, App ID patterns), then executables against the GBM and Ludusavi indexes, Java runtimes and titles. Each pass walked the game folder again: `_explore_directory_tree` was called from six places. A per-matcher `DirectoryCache` kept directory listings, so the disk was read once, but the tree was rebuilt on every call. Versions 1.2 to 2.0 merged the passes into the single cascade of §2.7, where one memoized tree (`DirectoryCache.get_tree`) is shared by the platform and candidate resolvers. Besides the deliberate differences in what is walked (links and pruned folders), the merge dropped some checks of the first pipeline; they are marked *restored* below and were brought back:

| Aspect | ≤ 1.1.2 | Now |
| :--- | :--- | :--- |
| Tree walks per game folder | up to six | one, shared |
| Symbolic links inside a game folder | followed (`Path.is_dir()` follows links) | skipped: Wine's `dosdevices/z:` points to `/` (§2.1). A game folder that is itself a link in the sync folder is still scanned |
| Pruned folders | `IGNORED_DIRS` | also hidden folders, `*_Data`, asset folders (`content`, `paks`, `audio`, `drive_c`, `dosdevices`...) and `steamapps` (§2.2) |
| App ID patterns in config files | every file, any depth | depth ≤ 2, then files next to an executable at any depth, ≤ 1 MB (§2.3, *restored* for the deep ones) |
| Java runtimes (`jre`, `jre_x64`) | never found: the tree walker returned only files, and the lookup only looked at folders | found |
| Executable path from GBM or Ludusavi matches | lowercased (`normalize_path`), so it did not exist on case-sensitive file systems | real casing |
| macOS-only launch paths | skipped | skipped (*restored*) |
| Vulkan without `vulkaninfo` | Vulkan drivers counted | counted (*restored*) |
| Alternative titles in the manifest | indexed as games without data | lead to the real game (§2.9) |
| Lutris metadata | fetched for every game on every run | fetched again only while incomplete (banner, cover or providers missing) |
| Manual addition | bash assistant with search variants and ranking | Python assistant; variants, ranking and retry *restored* (§2.6) |
| Default sync folders | `~/Games` and Heroic's install folders | also Lutris, `Games` folders next to Steam libraries and `Games` folders on mounted drives (§2.12) |

The pruning and the skipped links miss a game whose only executable sits inside an asset-named folder or behind a link inside its folder: it is neither identified nor offered as a candidate, and has to be added by hand by browsing to the executable. `CandidateResolver._fast_probe` is not used by the cascade, which passes the shared tree instead.

### 2.12 Default Sync Folders

When `sync_folders.txt` is missing or empty, it is filled with the folders found by `folders.get_default_sync_folders`; a file that lists folders is never changed:

- `~/Games`;
- Heroic's install folders (`defaultInstallPath`, the parent folders of its installed GOG, Epic and Amazon games, and `~/Games/Heroic`);
- Lutris's game folder (`game_path`, or `~/Games/lutris`);
- a `Games` folder next to each Steam library;
- on drives mounted under `/run/media`, `/media` and `/mnt` (as `<base>/<drive>` or `<base>/<user>/<drive>`), and on the Steam Deck's microSD card at `/run/media/mmcblk0p1`: a drive named `Games` or `Juegos`, or such a folder on a drive. A drive without one used to be added whole, so every folder on it was taken for a game, `steamapps` included.

Bottles is not a default: a bottle's games live in its `drive_c`, which the scanner prunes, and they run with the bottle's runner, not with the Proton of a Steam shortcut. Versions 1.2 to 2.0 added the Bottles folder, where no game was found; its line can be removed from `sync_folders.txt`.

---

## 3. Steam Integration Subsystem

### 3.1 Mathematical AppID and Shortcut ID Computation

Steam calculates shortcut identifiers using a combination of 32-bit CRC32 checksums and bitwise operations (`steam/ids.py`):

1. **Short AppID:**
   Given the shortcut target executable path $T$ and the game display name $N$:
   $$K = T \mathbin{\Vert} N$$
   $$C = \text{CRC32}(K) \mid \mathtt{0x80000000}$$
   $C$ is the short AppID (`generate_short_app_id`). `shortcuts.vdf` stores it as a signed 32-bit integer, $C - 2^{32}$ (`generate_shortcut_id`).

2. **64-bit AppID:**
   $$\text{app\_id\_long} = (C \ll 32) \mid \mathtt{0x02000000}$$
   (`generate_app_id`; `long_app_id` from the short one).

3. **Artwork names** (`grid.artwork_paths`): the artwork of a shortcut is named after the short AppID, in `userdata/<user>/config/grid/`: `{C}.jpg` (horizontal banner), `{C}p.jpg` (poster), `{C}_hero.jpg`, `{C}_logo.png`; and `icons/{C}.ico` or `.png`. The banner is also copied to `grid/{app_id_long}.jpg` for the old Big Picture mode.

The same folders hold the artwork of Steam games (named after their store AppID) and of shortcuts made by the user or by other tools (Steam ROM Manager, EmuDeck). *Delete game images* in the cleanup menu (`dialogs.delete_games_images`, `grid.remove_shortcut_artwork`) deletes only the files named after an AppID NoSteam2Steam generated (current games and `game_id_history`, §3.5), in any of those forms and with any extension. Versions up to 2.0.1 emptied both folders. When the configuration and the images are deleted together, the images go first, while the configuration still lists the AppIDs.

### 3.2 Compatibility Tool Selection

SteamOS allows assigning specific Proton versions to individual non-Steam shortcuts via `config.vdf`. NoSteam2Steam determines the highest available compatibility tool using semantic numeric ordering:

1. **GE-Proton:** Parsed as tuples of integers:
   $$\text{Version}(\texttt{GE-Proton10-1}) = (10, 1) > \text{Version}(\texttt{GE-Proton9-25}) = (9, 25)$$
   This prevents lexicographical sort failures where `GE-Proton9-*` would erroneously supersede `GE-Proton10-*`.
2. **Official Proton:** the highest numbered release (`Proton 10.0` over `Proton 9.0 (Beta)` over `Proton 8.0`), and `Proton Experimental` only when there is none. Experimental is a rolling branch that changes under installed games. This is the order the first versions meant; their pattern (`Proton - <version>`) matched no Steam folder, and versions 1.2 to 2.0 put Experimental first.

GE-Proton, when installed, comes before both.

### 3.3 Portable Executable (PE) Icon Extraction

To provision application icons without requiring internet connectivity:
1. The Windows `.exe` binary is parsed using `pefile` to locate the resource directory (`RT_GROUP_ICON` and `RT_ICON`).
2. The largest available icon resource (e.g., 256x256 PNG-compressed or uncompressed DIB) is extracted.
3. An ICO container header is synthesized and written to Steam's icon cache directory:
   $$\sim\texttt{/.local/share/Steam/userdata/}\{U\}\texttt{/config/icons/}\{\text{app\_id}\}\texttt{.ico}$$

### 3.4 Concurrent Steam Grid Artwork Retrieval

During shortcut generation in `nosteam2steam.steam.shortcuts.add_games_to_shortcuts`, visual asset downloading is decoupled from binary VDF encoding. The preloader (`_preload_all_game_artwork`) dispatches artwork retrieval tasks across a thread worker pool (`ThreadPoolExecutor`), acquiring vertical capsules, hero banners, logos, and icon containers concurrently. This eliminates sequential network round-trip bottlenecks before writing `shortcuts.vdf`.

Steam images come first among the candidates (then GOG, then Lutris). A game without a Steam provider is looked up in the Steam store search (`grid.search_steam_app_id`), and only a result among the first five with the same title (`simple_match_score` ≥ 95) is taken: the first result can be another game of a series (*Hollow Knight: Silksong* for *Hollow Knight*), a soundtrack or a remaster (*Baten Kaitos* only finds *Baten Kaitos I & II HD Remaster*), whose images would replace the right ones from Lutris.

### 3.5 Removing Dead Shortcuts

Shortcuts of games that can no longer be launched are removed automatically, so nobody has to delete them one by one, which is tedious in Steam Deck's game mode. The game records themselves stay in `installed_games` as history (identifier lineage, lost-save recovery, later detections); they just stop producing shortcuts.

1. **Which games get a shortcut** (`data_manager.is_launchable`): the executable must exist, and a game identified automatically must not point to an installer or tool (`is_installer_executable`, §2.5: uninstallers, installers, redistributables, crash reporters), which older versions could register. A game added by the user keeps its executable whatever it is called. Only launchable games keep their folder out of the unmatched candidates: a folder whose record points to a missing file (such as the lowercased paths older versions stored) and that identification cannot match is offered for manual addition again.
2. **Which shortcuts are removed** (`vdf_binary.get_valid_shortcuts`): only shortcuts whose AppID NoSteam2Steam generated (current games and `game_id_history`). Such a shortcut is removed when its executable is missing, whether the game was identified automatically or added by the user, unless it lives on a removable volume that is not mounted (`is_on_unavailable_volume`: `/run/media/<user>/<label>`, `/media`, `/mnt`), so taking the SD card out removes nothing. It is also removed when it points to an installer that is not the executable of a launchable game. Shortcuts created by the user or by other tools are never removed.

Only the strict installer patterns are used here, not the broader `IGNORED_FILES` used during identification, which also holds names such as `launcher` that are the real entry point of some games.

---

## 4. Save Game & Backup Subsystem

### 4.1 GBM Archive Specification

Archives follow Game Backup Monitor (GBM) so that they can be shared in both directions: NoSteam2Steam restores archives made by GBM on Windows, and GBM users can import the archives NoSteam2Steam writes (*Tools → Import → Backup Files*). The GBM behavior this section relies on, with references to GBM's source, is documented in [`gbm-compatibility.md`](gbm-compatibility.md).

- **Archive format:** a solid `.7z` (LZMA2) whose members are the save files relative to the save folder, as GBM stores them, plus the manifest `_gbm_backup_metadata.xml` (stored first so it can be read without decompressing the save).
- **Manifest:** the XML GBM serializes from its `BackupMetadata` class: `GBM_Backup/@AppVer`, `BackupData` (`ManifestID`, `DateUpdated` as Unix seconds, `UpdatedBy`, `IsDifferentialParent`, `DifferentialParent`) and `GameData` (the game configuration: `ID`, `Name`, `ProcessName`, `Parameter`, `Path`, `FolderSave`, `AppendTimeStamp`, `BackupLimit`, `FileType`, `ExcludeList`, `MonitorOnly`, `Comments`, `IsRegEx`, `RecurseSubFolders`, `OS`, `UseWindowTitle`, `Differential`, `DiffInterval`, `Tags`, `ConfigLinks`). GBM reads it with .NET `XmlSerializer`, so booleans are `true`/`false` and numbers are never empty.
- **Each new version** gets a new `ManifestID`, the current `DateUpdated` and the device name in `UpdatedBy` (GBM writes the computer name). A full archive of a GBM *differential* game is marked `IsDifferentialParent`.
- **`GameData` must be what GBM would use** (`backup/gbm_compat.py`): when importing, GBM looks the game up by `ID` and, if the core fields differ, *replaces the user's configuration* with the archive's. Therefore:
  - archives written by GBM keep their `GameData` untouched;
  - games of the official GBM list carry the list's `<Game>` element verbatim (looked up by `ID`, or by name and process when the save fields are identical, so a Ludusavi-derived game GBM users already have gets its official `ID`);
  - other games get the path GBM's own Ludusavi import produces: GBM variables (`%APPDATA%`, `%LOCALAPPDATA%`, `%USERDOCUMENTS%`, `%COMMONDOCUMENTS%`, `%USERPROFILE%`, `%PROGRAMDATA%`, `%Steam%`, `%SteamID3%`), Windows separators, `<base>` made relative to the executable folder, single files split into folder + `FileType`. The exact path NoSteam2Steam resolves is kept in `BackupData/NoSteam2SteamSource`, an element GBM ignores, together with the layout marker `NoSteam2SteamLayout`.
- **Not interchangeable:** GBM backs up registry saves as standalone `.reg` files, while NoSteam2Steam stores them inside the `.7z`; GBM cannot import those. `RecurseSubFolders=false` is not honoured when NoSteam2Steam creates a backup (subfolders matching the filters are included); GBM restores such archives normally.

### 4.2 Proton Prefix Normalization and Path Conversion

Windows games running under Proton store save data inside prefix virtual C: drives located at:
$$\sim\texttt{/.local/share/Steam/steamapps/compatdata/}\{\text{app\_id}\}\texttt{/pfx/drive\_c/}$$
On multi-drive or containerized configurations, prefixes may reside under secondary library paths registered in `libraryfolders.vdf`, Flatpak Steam (`~/.var/app/com.valvesoftware.Steam/...`), or Snap Steam (`~/snap/steam/common/...`). The resolver dynamically queries `get_all_compatdata_dirs()` to locate prefixes across all mounted storage volumes.

Path conversions map environment variables to filesystem targets:

| Variable | Target Path / Subdirectory |
| :--- | :--- |
| `<winAppData>` | `users/steamuser/AppData/Roaming` |
| `<winLocalAppData>` | `users/steamuser/AppData/Local` |
| `<winDocuments>` | `users/steamuser/Documents` |
| `<winLocalAppDataLow>` | `users/steamuser/AppData/LocalLow` |
| `<winPublic>` | `users/Public` |
| `<winProgramData>` | `ProgramData` |
| `<winDir>` | `windows` |
| `<osUserName>` | `steamuser` |
| `C:/…` | `drive_c/…` (a path with a drive letter is Windows-only) |
| `<root>` | Base Steam directory (parent of `userdata` and `steamapps`) |
| `<xdgData>` | `$XDG_DATA_HOME` or `~/.local/share` (Linux native saves) |
| `<xdgConfig>` | `$XDG_CONFIG_HOME` or `~/.config` (Linux native configs) |

`<xdgDataHome>`, `<xdgConfigHome>` and `<xdgStateHome>` are accepted as older aliases.

GBM paths follow GBM's own rules: `%APPDATA%`, `%LOCALAPPDATA%`, `%USERDOCUMENTS%`, `%COMMONDOCUMENTS%`, `%USERPROFILE%`, `%PROGRAMDATA%` (`drive_c/ProgramData`) and `C:` resolve inside the Proton prefix, and a path without a variable or drive (`save`, `..\save`, or empty) is relative to the folder of the game's executable, as GBM resolves it from the running process. A path that cannot be made absolute (a relative path or `<base>` without a known executable, a variable without a prefix) raises `ValueError` and the game is reported as failed: a relative result would point into the current working directory.

Ludusavi's `<base>` is the game's install folder: the ancestor of the executable named like the game's key in `installed_games` (its folder in the sync folder, also stored as `install_dir` in the Steam mapping), or the executable's own folder when no ancestor has that name (`PathConverter._resolve_base_path`). Two kinds of key add a suffix to the folder name: `<folder> (<sync folder>)` for a folder name also found in an earlier sync folder (`identifier.merge_matches`), and `<folder> (<title>)` for a second game added by hand from one folder (§2.6). When no ancestor has the exact name, the ancestor the key adds a ` (...)` suffix to is the install folder (`_install_folder`), so `Doom (2016)` is still found by its own name. `<game>`, which Ludusavi defines as the game's `installDir` (`<base>` is `<root>/<game>`), is that folder's name, else the key.

#### Case-Insensitive Traversal on ext4
Windows file systems (NTFS) are case-preserving and case-insensitive, whereas Linux native file systems (*ext4*) are case-sensitive. A game expecting `Documents/My Games/Save.dat` will fail to locate existing saves if a directory was generated as `documents/my games/save.dat`.

The `PathConverter.search_paths` method executes case-insensitive path traversal using directory entry normalization, locating the correct path regardless of letter casing discrepancies across the virtual prefix.

### 4.3 Save Sets, Atomic Archive Writes, Versions and Snapshots

A save is described by a `SaveSpec` (`nosteam2steam.backup.saveset`), built from the GBM/Ludusavi metadata and the local path resolved by `PathConverter`:

| Kind | GBM metadata | Archive layout |
|---|---|---|
| `folder` | `FolderSave=true` | Contents of the save folder at the archive root, subfolders preserved. `ExcludeList` patterns are skipped. |
| `pattern` | `FolderSave=false` + `FileType` | Files matching `FileType` (case-insensitive, recursive) relative to the folder; `ExcludeList` applies. |
| `file` | `FolderSave=false`, no `FileType` | The single file at the archive root. |
| `registry` | `<winRegistry>` path | `_registry_backup.reg` (exported section of the prefix's `user.reg`/`system.reg`). |

Every archive also contains `_gbm_backup_metadata.xml`. Archives written by 2.1+ carry `<NoSteam2SteamLayout>2</NoSteam2SteamLayout>` in `BackupData`, which tells the restore step that the archive is a complete mirror of the save set.

```
[Write]   local save set ──> .<name>.7z.tmp_<uuid> ──> decompress + CRC check + content hash
          ──> copy <name>.7z → .bak ──> os.replace(tmp, <name>.7z) ──> fsync(dir)

[Restore] <name>.7z ──> staging dir (CRC-checked) ──> snapshot of files to overwrite/delete ──> atomic copy of differing files
          ──> remove local files absent from a layout-2 archive ──> merge registry section
```

1. **Disk-space guard:** `build_archive` sums the save files and checks `required + 50 MB` free space on the destination before compressing.
2. **Staged writes:** archives are never modified in place (no append mode). A new archive is written to a temporary file, decompressed again to verify every CRC and to compute its content hash, and only then replaces the target with `os.replace`. Any failure leaves the previous archive untouched.
3. **Versions:** the previous archive is *copied* to `<name>.7z.bak`, so the primary archive exists at every moment. Only one version is kept (`BACKUP_VERSIONS_TO_KEEP`): the backups folder is usually shared through Syncthing, where each extra version means more transfers and more chances of conflict; local saves are also covered by pre-restore snapshots. Staged files are created in the application's `tmp` directory when it is on the same filesystem (`staging_file_for` / `install_file`), so no half-written file ever appears in the synced folder. `rollback_backup` restores any version and keeps the replaced archive as the newest `.bak`, so a rollback can be undone.
4. **Safe restore:** `restore_archive` decompresses into a staging directory under the data directory first. A damaged archive aborts before the local save is touched. Only files whose content differs are written; identical files are left untouched. Before overwriting, a **snapshot** is stored in `~/.local/share/noSteam2Steam/snapshots/<game>/` (last 5 per game, within 2 GiB; the newest is always kept); if the snapshot cannot be written the restore is aborted. For folder saves the snapshot is partial: it holds only the files the restore overwrites or deletes and lists the files it creates, so rolling back undoes exactly that restore (single-file and registry saves are snapshotted whole).
5. **Old archives:** archives updated in append mode by ≤ 2.0.1 may contain the same member several times; readers keep the newest copy. Their local files are never deleted on restore (no layout-2 marker).
6. **Rollback menu:** *Save Manager → Rollback* lists archive versions and local-save snapshots.

### 4.4 Three-Way Synchronization and Conflicts

`nosteam2steam.backup.sync.plan_sync` is a pure function of three facts:

* the **content hash** of the local save set (BLAKE2b over the sorted relative paths, sizes and per-file BLAKE2b digests; registry exports are normalized to ignore timestamps),
* the content hash of the save set stored in the archive (same algorithm, so both sides are comparable; members are hashed while they are decompressed, never extracted to disk),
* the sync record written after the last successful synchronization.

| Situation | Action |
|---|---|
| Local missing, backup present | Restore (`backup`) |
| Backup empty/missing, local present | Upload (`local`) |
| Hashes equal | Nothing |
| Only the local side changed since the record | Upload |
| Only the backup changed since the record | Restore |
| Both changed, or no record | **Conflict** |

Conflicts are never resolved silently. In the GUI a radiolist offers *backup*, *local* or *skip* (default); dismissing the dialog skips. Headless runs (`--sync`, `--sync-saves`, `--quiet`) skip conflicts and list them in the summary and the log.

Records (`sync_audit_records`, one per game and archive):

```json
{
  "hash_format": 2,
  "last_sync": "2026-12-13T21:00:00",
  "updated_from": "local",
  "content_hash_local": "…",
  "content_hash_backup": "…",
  "archive_stamp": [12345.0, 1765650000000000000.0],
  "has_rollback": true,
  "history": [{"timestamp": "…", "action": "local", "hash_backup": "…", "hash_local": "…"}]
}
```

`archive_stamp` (size, mtime) lets the next run reuse `content_hash_backup` without decompressing an unchanged archive. Records from ≤ 2.0.1 (`hash_backup`/`hash_local`, a different algorithm over the archive *file*) are still understood through `nosteam2steam.utils.compute_hash`; when neither side changed since such a record, the backup is rewritten from the local save to replace the old append-mode archive.

### 4.5 Inventory Metadata, Registry Preservation, and Incremental Caching

The cataloging engine (`nosteam2steam.backup.inventory`) indexes existing save archives in the `backup_inventory` table of `user_state.sqlite3` (with optional debug export to `games_backups_inventory.json`):

```json
{
  "Hollow Knight": [
    {
      "folder": "Hollow Knight [uuid-1234]",
      "executable": "hollow_knight.exe",
      "most_recent_7z_file": "Hollow Knight [uuid-1234].7z",
      "7z_files": {
        "Hollow Knight [uuid-1234].7z": {
          "original_path": "<winRegistry>/HKEY_CURRENT_USER/Software/Team Cherry",
          "folder_save": "true",
          "config_id": "8a3c…",
          "modification_date": "2026-10-30T00:10:00.000000",
          "size_bytes": 1048576,
          "has_registry": true
        }
      }
    }
  ]
}
```

The inventory is keyed by the game name stored in each archive (`GameData/Name`), which is not always the name the game is registered under: GBM archives carry GBM's name (*Baldur's Gate III* for a game Lutris names *Baldur's Gate 3*), and a game can be renamed after its first backup. `find_inventory_name` looks for the registered name first, then for an archive whose configuration ID (`config_id`, GBM's `ID` or the UUIDv5 NoSteam2Steam generates) is the game's GBM ID or one recorded for it in `game_id_history` (`gbm_config`, written whenever a backup is created). Names are not compared loosely, since two games with similar names would share a backup. Up to 2.0.1 such a game was treated as having no backup on every run: its archive was rebuilt from the local save each time, so progress from another device was overwritten and never restored.

1. **Size and Registry Metrics:** Each archive entry records `size_bytes` and a boolean `has_registry` flag, displayed in backup selection dialogs (`[REGISTRY]` marker and formatted metric strings).
2. **Windows Registry Preservation:** When save paths target `<winRegistry>`, `nosteam2steam.backup.registry` parses Proton `user.reg` and `system.reg` hives, serializes relevant subkeys into an isolated `_registry_backup.reg` text stream, and embeds it inside the `.7z` container. On restoration, keys are merged cleanly into the destination prefix.
3. **Incremental Cache Optimization:** Scanning dozens of multi-megabyte archives would introduce significant CPU overhead if XML manifests were decompressed on every run. `generate_games_inventory` inspects archive filesystem modification times (`st_mtime`). If the timestamp matches the cached `modification_date`, metadata is ingested from disk cache in $O(1)$ time, skipping 7-Zip decompressor instantiation. Whether the cached inventory can be used at all is decided by `backups_fingerprint()`: a stat-only digest of every archive's path, size and `st_mtime_ns`, stored in the `app_meta` table together with the inventory. Comparing fingerprints instead of timestamps also catches archives that arrive through Syncthing, which keeps their original (possibly older) modification time.

### 4.6 Historical Identifier Tracking and Dual-Mode Lost Save Recovery

To prevent save file loss when games change shortcuts, executable targets, or prefix directories over time, the system maintains persistent identification lineage in the `game_id_history` table of `user_state.sqlite3`:

```sql
CREATE TABLE IF NOT EXISTS game_id_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder TEXT NOT NULL,
    id_type TEXT NOT NULL,
    id_value TEXT NOT NULL,
    context_signature TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_active INTEGER DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_game_id_history_lookup ON game_id_history (id_type, id_value);
CREATE INDEX IF NOT EXISTS idx_game_id_history_folder ON game_id_history (folder, id_type, is_active);
```

1. **Persistent Identifier Lineage:** Tracks historical associations across:
   - Steam AppIDs (`steam_short`, `steam_long`, `shortcut_id`).
   - Store catalog identifiers (`steam_store`, `slug`).
   - Configuration identifiers (`gbm_config` UUIDv5).
   When a game's shortcut configuration is updated, previous AppIDs are marked `is_active = 0` rather than deleted, preserving an audit of previous prefix locations in `compatdata/<app_id_short>/`.

2. **Targeted Historical Recovery (`search_mode="historical"`):**
   Queries `game_id_history` for previously assigned `steam_short` and `steam_store` identifiers. Inspects only those specific candidate directories across all Steam library folders in $O(k)$ time, where $k$ is the number of historical IDs recorded for that title.

3. **Exhaustive Recovery (`search_mode="exhaustive"`):**
   Executes an uncritical, broad scan across all uncatalogued directories in `compatdata/` across all mounted storage devices and SD cards. This mode is critical for:
   - Initial runs of NoSteam2Steam on an existing system with prior unindexed Proton prefixes.
   - Games launched via desktop shortcuts or external runners before NoSteam2Steam tracking.
   - Recovering prefixes after database resets or manual library reorganizations.

4. **Automatic Hybrid Strategy (`search_mode="auto"`):**
   The default operational strategy. It executes targeted historical checks first for instantaneous recovery; if any games remain unresolved, it cascades into the exhaustive scan across all remaining unindexed directories.

5. **Interface and CLI Exposure:**
   Exposed in the Save Manager GUI as a dedicated recovery strategy sub-dialog, and headless via `--restore-lost-saves [auto|historical|exhaustive]`.

### 4.7 Comparison with the First Save Pipeline (≤ 1.1.2)

The save manager of 1.1.2 (`backup_manager.py`, `backup_restore.py`, `create_backup.py`, `restore_lost_saves.py`) already had the design the current one keeps:

- **Archives:** a game of the official GBM list is backed up as `<GBM name>/<GBM name>.7z` with GBM's `ID`; any other game gets one archive per Ludusavi save path, `<name> [<id>]/<name> [<id>].7z`, where `<id>` is the UUIDv5 of `"<name>_<path>"` (`generate_config_id`). The formula is unchanged, so archives made by any version, on any device, are found again (checked against an existing archive of a real library).
- **Inventory** built from the manifests inside the archives, and **one archive per save path**: when several cover the same path, the one already in the sync record is used, otherwise the user chooses, the newest preselected (§4.5).
- **Sync record** per game and archive with the state after the last synchronization; a missing local save is restored; a conflict shows dates, which side changed and whether there is a record.
- **Lost saves:** a game without backups whose save is found in another Proton prefix gets a backup made from there, *without* a sync record, so the next synchronization restores it into the current prefix (§4.6). Checked end to end on a real library: a save left in an unknown prefix is restored into the game's prefix by the run that follows.
- **Paths:** configuration-only Ludusavi paths and, for Windows games, paths of other systems are skipped; `<storeUserId>` folders are expanded; a folder named after the store App ID maps to the shortcut's prefix ID.

What changed on purpose: both sides are compared by the hash of their *contents* (the first versions hashed the archive file and the local folder separately, so the two could not be compared with each other, and asked the user whenever either had changed since the record), so a change on one side only is applied without asking, and only changes on both sides, or no record, are a conflict; archives are rebuilt and verified instead of appended to (append mode could restore stale files, §4.3); restores take snapshots; registry saves; the inventory is invalidated by a fingerprint of the folder rather than after seven days; lost saves are first looked for in the prefixes of the game's earlier App IDs.

Defects of the first versions, fixed in both:

| Defect | ≤ 1.1.2 | Now |
| :--- | :--- | :--- |
| Game registered under another name than its GBM archive (*Battle Brothers (2017)* / *Battle Brothers*) | looked unbacked on every run: the archive was rewritten from the local save each time, losing other devices' progress | found by configuration ID (§4.5) |
| GBM configuration by name | exact, then without punctuation | the second step had been lost with the SQLite catalog; *restored* |
| Untagged save paths of another OS | used for Windows games (the Linux form of `<home>` is the real home) | skipped |
| Store App ID in a GBM path | replaced anywhere, also inside other names | only a whole folder |

---

## 5. System Resiliency and Localization Subsystems

### 5.1 Atomic File Writing Context Manager (`nosteam2steam.atomic`)

To protect configuration and state files (`shortcuts.vdf`, `games.json`, `sync_folders.txt`, `games_backups_inventory.json`, `sync_record.json`, `unmatched_candidates.json`) against truncation during unexpected process termination or system reboot, the codebase utilizes an independent atomic writer:

```python
with atomic_write(filepath, mode="w", encoding="utf-8") as f:
    json.dump(data, f, indent=4)
```

- **Colocated Staging:** Writes to a sibling staging file (`.{filename}.[pid].tmp`) within the identical parent directory, ensuring that staging and destination reside on the same filesystem mount point.
- **Physical Sync:** Executes `f.flush()` followed by `os.fsync(f.fileno())` before closure to force disk cache commit.
- **Pre-Commit Snapshot:** Generates a `.bak` copy of the destination prior to replacement.
- **POSIX Replace:** Commits the staging file via `os.replace`, guaranteeing an atomic directory entry switch.

### 5.2 Localization and Internationalization Engine (`nosteam2steam.i18n`)

The i18n subsystem provides comprehensive internationalization across 20 language variants:

1. **System Locale Detection:** Evaluates environment variables in order (`LANGUAGE`, `LC_ALL`, `LC_MESSAGES`, `LANG`), with heuristic resolution for dialects such as Valencian (`@valencia` or `val_*` $\rightarrow$ `ca`) and Pakistani Urdu (`ur_*` $\rightarrow$ `ur`).
2. **Lazy-Loaded JSON Catalogs:** Translation dictionaries in `nosteam2steam/locales/<lang>.json` are loaded on demand and cached in memory.
3. **String Interpolation & Fallback:** The translation macro `_("String {param}", param=value)` resolves against the active catalog. If a key is missing or formatting fails, it degrades gracefully to the English default template without raising exceptions.
4. **Token Consistency Enforcement:** AST and regular expression validators verify that format tokens (`{name}`, `{game}`, `{date}`, `{status}`) match identically between source English strings and all 20 translation catalogs.

### 5.3 XDG Desktop Integration (`nosteam2steam.desktop`)

Automates installation, state inspection, and maintenance of standard Freedesktop XDG desktop entries:
- Generates compliant `.desktop` configuration referencing the standalone binary (`sys.frozen`), `launch.sh`, or the active Python interpreter.
- Preserves the application icon in a persistent user directory (`~/.local/share/noSteam2Steam/assets/icon.png`) to avoid resource invalidation upon PyInstaller runtime teardown.
- Dynamically resolves localized desktop directories via `xdg-user-dir DESKTOP` with home directory boundary validation and internationalized directory fallbacks (`Escritorio`, `Schreibtisch`, `Bureau`, `Desktop`).
- Deploys executable desktop files to `~/.local/share/applications/nosteam2steam.desktop` (Application Menu) and the localized desktop path, configuring `metadata::trusted true` attributes for seamless execution on KDE Plasma and SteamOS.
- Provides status detection (`is_desktop_entry_installed`), interactive toggle management via graphical UI dialogs, and programmatic control through CLI switches (`--install-desktop`, `--uninstall-desktop`).

---

## 6. Verification and Quality Assurance Standards

### 6.1 Test Execution Architecture

All automated tests in `tests/` operate under isolated headless conditions:
- **Display Server Decoupling:** `DISPLAY` and `WAYLAND_DISPLAY` environment variables are unset during test initialization (`tests/__init__.py`), preventing processes from attempting graphical display connections.
- **Home Isolation:** `tests/__init__.py` points `HOME` and the XDG directories to a throw-away directory and removes `STEAM_*` overrides *before* the package is imported, so tests can never read or write the real `~/.local/share/noSteam2Steam` or Steam installation.
- **Headless Dialogs:** `NOSTEAM2STEAM_DIALOG=none` selects the headless UI backend; tests that exercise Zenity/KDialog select the backend explicitly with `ui.set_backend()` and mock `subprocess.run`. A fixture in `tests/conftest.py` additionally intercepts any `zenity`/`kdialog` process.
- **No Network:** an autouse fixture makes outgoing TCP/UDP connections fail immediately; HTTP calls must be mocked (`requests.Session.get`).
- **Temporary Filesystem Sandboxing:** All file generation and archive manipulation tests execute within transient `tempfile.TemporaryDirectory` instances.

### 6.2 Static Analysis and Typing Verification

Code quality and interface soundness are validated through static analysis tooling:
- **Static Type Checking:** Enforces explicit type annotations conforming to PEP 484 and PEP 526 across all module interfaces. Code must achieve 0 errors and 0 warnings under both `mypy` and `pyright`:
  ```bash
  mypy src tests
  pyright src tests
  ```
- **Linting and Style Rules:** Formatting rules are enforced via `ruff` with a target line length of 120 characters:
  ```bash
  ruff check src tests
  ```

---

## 7. Codebase Architecture & Implementation Guidelines

### 7.1 Package Organization and Module Responsibilities

The codebase follows a modular design isolating functional domains into dedicated subpackages:

```
nosteam2steam/
├── backup/              # Game Backup Monitor archive generation, restoration, path translation
│   ├── archive.py       # Staged .7z writes, versions (.bak/.bak.N), CRC-checked reads, safe restore
│   ├── configs.py       # GBM configuration parsing, normalization, and ID assignment
│   ├── conflict.py      # Conflict and duplicate-backup dialogs (escaped Pango markup)
│   ├── creator.py       # Automated backup generation and save path validation
│   ├── inventory.py     # Backup cataloging, size metric calculation, and mtime incremental caching
│   ├── lost_saves.py    # Unindexed save game discovery and alternative AppID reconciliation
│   ├── manager.py       # High-level backup synchronization and rollback workflow controller
│   ├── metadata.py      # Game Backup Monitor (GBM) XML metadata serialization and deserialization
│   ├── gbm_compat.py    # Keeps archive manifests importable by GBM (official configs, GBM paths)
│   ├── path_converter.py# Windows path variable translation to Proton prefix filesystem paths
│   ├── registry.py      # Proton prefix Windows registry (<winRegistry>) export and merge
│   ├── restore.py       # Backup selection per save path and rollback to previous versions
│   ├── saveset.py       # SaveSpec (folder/pattern/file/registry), filters and content hashes
│   ├── snapshots.py     # Pre-restore snapshots of the files a restore replaces (last 5 per game)
│   └── sync.py          # Pure three-way sync planner (plan_sync) and per-save executor
├── identification/      # Discovery and heuristic classification of game binaries
│   ├── candidates.py    # Manifest parsing, XML/YAML definitions, and candidate scoring
│   ├── data_manager.py  # Local games catalog manager and Lutris metadata enhancement
│   ├── folders.py       # Modular provider strategy for sync folder detection (Heroic, Lutris, etc.)
│   ├── heuristics.py    # Executable naming rules, suffix stripping, and architecture ranking
│   ├── identifier.py    # Core identification workflow coordinator and sync runner
│   ├── lutris.py        # Lutris local SQLite and API metadata extractor
│   ├── manifest_compiler.py # ETL compiler for converting Ludusavi YAML and GBM XML into SQLite
│   ├── manifest_db.py   # Indexed query engine and lazy mapping views for game manifests
│   ├── manifests.py     # Manifest repository facade, download, and index generation
│   ├── manual_adder.py  # Unmatched candidate picker and manual Lutris/Steam registration
│   ├── matcher.py       # Directory tree coordination and candidate matching pipeline
│   ├── paths.py         # Launch path ordering and filesystem case-insensitive heuristics
│   ├── platform.py      # Root-level fast probe for GOG and Steam configuration files
│   └── scanner.py       # Inode traversal with asset directory pruning and directory caching
├── user_state/          # Transactional SQLite user state database subpackage
│   ├── db.py            # UserStateDatabase connection management and domain CRUD operations
│   ├── factory.py       # Singleton database access (user_db)
│   ├── migrations.py    # One-shot legacy JSON import (guarded by PRAGMA user_version)
│   ├── rows.py          # Relational row transformations and dictionary mapping
│   ├── schema.py        # SQLite DDL tables, indexes, and legacy schema upgrades
│   └── __init__.py      # Package public API and backward-compatible persistence exports
├── steam/               # Steam client ecosystem integration
│   ├── compat.py        # Proton/GE detection and Steam internal tool names (proton_9, ...)
│   ├── environment.py   # Steam root, libraries, active user, process detection (no UI)
│   ├── grid.py          # SteamGridDB asset downloading, sizing verification, and caching
│   ├── icon_extractor.py# Windows PE icon extraction, scoring, and ICO file packaging
│   ├── ids.py           # CRC32 and FNV AppID / shortcut ID mathematical generation
│   ├── shortcuts.py     # Shortcut registration, artwork preload, Steam-close prompt
│   └── vdf_binary.py    # Binary VDF I/O; prunes only stale shortcuts created by this tool (§3.5)
├── locales/             # JSON translation catalogs (18 languages; Valencian/Urdu aliases)
├── atomic.py            # Zero-dependency atomic file writing and .bak creation context manager
├── desktop.py           # XDG desktop entry specification generator and system installer
├── i18n.py              # Internationalization engine, environment locale detection, and fallback
├── config.py            # App paths and constants (no import side effects, no Steam detection); logging/migration set-up
├── dialogs.py           # Wizard dialogs and user maintenance options
├── services.py          # Systemd user service management for background Syncthing integration
├── ui.py                # Zenity / KDialog / headless dialogs, markup escaping, progress
├── utils.py             # Legacy (<= 2.0.1) save hashing, kept to read old sync records
└── app.py               # Main menu command dispatcher and headless CLI entry point
```

### 7.2 Architectural Invariants and Recommendations

When extending or modifying the codebase, the following architectural invariants should be preserved:

1. **Decoupling of Presentation and Domain Logic:**
   Core business logic modules (`identification`, `steam`, `backup`) must never directly execute UI commands via `subprocess.run(["zenity", ...])`. All user interaction should route through `nosteam2steam.ui` or designated wizard controllers. This maintains testability in headless environments and allows alternative user interfaces (e.g., Qt, Web, or pure CLI) to be introduced without modifying domain logic.

2. **Filesystem Portability and Dynamic Root Detection:**
   Never assume fixed developer usernames or paths (such as `/home/<user>`). Paths must be dynamically resolved using:
   - `Path.home()` for user directory root.
   - `nosteam2steam.steam.environment.STEAM_ROOT` (and `STEAM_COMPATDATA_DIR`) for base Steam installations (accommodating native Steam, Flatpak paths, and custom library folders). `config` never imports the `steam` package.
   - `nosteam2steam.config.get_nosteam2steam_dir()` for application data adhering to the XDG Base Directory specification (`~/.local/share/noSteam2Steam`).

3. **Deterministic Error Handling and Structured Logging:**
   - Avoid catching broad `Exception` clauses silently. Catch specific recoverable exceptions (`FileNotFoundError`, `KeyError`, `vdf.VDFError`, `py7zr.Bad7zFile`).
   - Log diagnostic events via module-level loggers (`logger = logging.getLogger(__name__)`) using standard severity tiers (`DEBUG`, `INFO`, `WARNING`, `ERROR`).
   - If an optional operation fails (e.g., artwork download or icon extraction), the failure must not abort the primary execution pipeline; the application should log the issue and continue with appropriate default values.

4. **Idempotency in File Transformations:**
   Repeated execution of scanning, shortcut generation, or save synchronization on an unchanged filesystem state must yield identical results without creating duplicate shortcuts in `shortcuts.vdf` or overwriting identical archives.

### 7.3 Architectural Refactoring and Maintainability Invariants

To prevent technical debt accumulation and preserve high maintainability:

1. **Parameter Arity and Typed Context Objects:**
   Functions in domain logic must maintain arity bounded by $\le 5$ arguments. Multi-attribute state transfers (such as conflict resolution metadata) are encapsulated in immutable data structures (e.g., `ConflictInfo` and `SaveSpec`).

2. **Provider Strategy for Extensible Detection:**
   Environment and folder discovery routines must avoid monolithic procedural branching. In `nosteam2steam.identification.folders`, detection is structured into modular providers (`_detect_heroic_folders`, `_detect_lutris_folders`, `_detect_steam_library_folders`, `_detect_removable_media_folders`), each with cyclomatic complexity bounded strictly below 10.

3. **Command Table Dispatching:**
   Interactive user interfaces and menus (such as `nosteam2steam.app.main`) route execution through declarative command tables (`_get_menu_dispatcher`), completely eliminating deeply nested `if/elif` chains and isolating error recovery.

4. **Canonical Src-Layout Segregation (`src/nosteam2steam`):**
   To ensure packaging integrity, eliminate import parity defects during testing, and separate repository tooling from distributable code, the codebase adheres strictly to the PyPA canonical `src/` layout (`src/nosteam2steam/`). Both development installations (`pip install -e .`) and packaging definitions in `pyproject.toml` declare `where = ["src"]`.

### 7.4 Backward Compatibility and Data Migration Engine

To guarantee zero data loss when upgrading from legacy versions (v1.2/v1.3 with loose JSON files and legacy directory paths) to the unified SQLite architecture:

1. **One-Shot Directory Migration (`nosteam2steam.config.migrate_legacy_data_dir`):**
   - Importing `nosteam2steam.config` has no side effects: it only computes paths. The data directory is always `$XDG_DATA_HOME/noSteam2Steam`.
   - At start-up `app.main` calls `migrate_legacy_data_dir()`, which copies entries missing from the XDG directory out of `~/noSteam2Steam_Data` (never overwriting) and writes a `.legacy_migrated` marker so it runs only once. It then creates the data directories and configures logging.

2. **One-Shot JSON Import (`nosteam2steam.user_state`):**
   - Legacy JSON files are imported once per database, guarded by `PRAGMA user_version`. Data the user clears later is not resurrected from old JSON files. `--migrate` forces a new import.
   - Migrations employ non-destructive SQL semantics (`INSERT OR IGNORE`), preventing inadvertent overwrites of user selections, metadata overrides, or existing Steam shortcuts (`is_steam_linked = 1`).
   - Legacy Steam shortcut mappings (`steam_id_mapping.json`) are seamlessly merged via `_upsert_single_steam_shortcut`.
   - Legacy file fallbacks (`_resolve_legacy_file`) ensure data recovery even if files reside strictly in the legacy home directory.

3. **Explicit CLI Migration:**
   - The `--migrate` command-line switch (`nosteam2steam --migrate`) permits headless, non-interactive execution of the full migration pipeline in automated deployment or package upgrade scripts.

---

## 8. Storage Auditing and Orphan Prefix Inspection Subsystem (`nosteam2steam.storage`)

The storage management subsystem balances disk efficiency against irreversible data loss risk, targeting Proton `compatdata` directory proliferation and save game archive footprint.

```mermaid
flowchart TD
    subgraph Inspection ["Prefix Classification Engine"]
        A["All compatdata/ Dirs across Drives"] --> B["Prefix Candidate p"]
        B --> C{"Active Safety Filter"}
        C -->|Match| D["Active / Protected Prefix"]
        C -->|No Match| E["Orphan Prefix Candidate"]
    end

    subgraph Defense ["Multi-Layer Defense Criteria"]
        C --> F["1. Valve Core Runtimes & AppIDs < 1000"]
        C --> G["2. appmanifest_*.acf in ALL Library Folders"]
        C --> H["3. shortcuts.vdf in ALL User Accounts"]
        C --> I["4. SQLite user_state & game_id_history"]
        C --> J["5. External Launchers (Lutris pga.db, Heroic)"]
        C --> K["6. Linux /proc Open Descriptors & Locks"]
        C --> L["7. Existing Game Executable on Disk"]
    end

    subgraph Reclamation ["Safety Guardrails & Reclamation"]
        E --> M["Pre-Deletion Target Validation"]
        M --> N{"Is Directory Numeric & Inside compatdata?"}
        N -->|No / Symlink| O["Reject Deletion"]
        N -->|Yes| P["Prompt Critical Warning & Confirmation"]
        P --> Q["Re-verify Active Filter (Race Prevention)"]
        Q -->|Still Orphan| R["Atomic Directory Deletion & Byte Accounting"]
    end
```

### 8.1 Active Prefix Safety Filter and Predicate Modeling

Let $\mathcal{L}_{\text{compat}}$ denote the set of all Proton compatibility directories across primary and secondary storage volumes. For every prefix directory $p \in \mathcal{L}_{\text{compat}}$ whose basename is an identifier string $s$, the directory is classified as **Active** (protected against deletion) if the following composite predicate evaluates to true:

$$\text{IsActive}(p) \iff P_{\text{valve}}(s) \lor P_{\text{manifest}}(s) \lor P_{\text{shortcut}}(s) \lor P_{\text{db}}(s) \lor P_{\text{launcher}}(s) \lor P_{\text{proc}}(p) \lor P_{\text{disk}}(s)$$

Where:
1. $P_{\text{valve}}(s)$: Evaluates to true if $s \notin \mathbb{N}$ or $s \in \text{VALVE\_PROTECTED\_APPIDS}$ (including runtime bases `0`, `7`, `228980`, Proton versions `1493710`, `2805730`, and Steam Linux Runtime environments `1070560`, `1391110`, `1628350`, `2280600`).
2. $P_{\text{manifest}}(s)$: Evaluates to true if an official Steam manifest `appmanifest_{s}.acf` exists in *any* registered Steam library folder on the system (discovered via `libraryfolders.vdf`).
3. $P_{\text{shortcut}}(s)$: Evaluates to true if parsing `shortcuts.vdf` across *all* accounts discovered in `userdata/` produces a match against the numerical AppID, 32-bit signed shortcut ID, 64-bit AppID, or CRC32-derived short AppID:
   $$\text{generate\_short\_app\_id}(e, n) = s$$
4. $P_{\text{db}}(s)$: Evaluates to true if $s$ is tracked in `user_state.sqlite3` (`installed_games` or historical `game_id_history`).
5. $P_{\text{launcher}}(s)$: Evaluates to true if any local external launcher configuration (Lutris SQLite database `pga.db`, Heroic Games Launcher per-game JSON configs, or Bottles) references $s$ or points its prefix path to $p$.
6. $P_{\text{proc}}(p)$: Evaluates to true if any active OS process holds an open file descriptor or working directory pointing into $p$ (evaluated via `/proc/*/cwd` and `/proc/*/fd`).
7. $P_{\text{disk}}(s)$: Evaluates to true if the executable or installation directory associated with $s$ in game metadata continues to exist on disk.

A prefix is categorized as an **Orphan** strictly when $\neg\text{IsActive}(p)$.

### 8.2 Deletion Safety Guardrails

The reclamation engine (`OrphanPrefixInspector.clean_orphan`) enforces the following validation chain prior to invoking deletion:
- **Absolute Non-Symlink Verification:** Paths must be absolute and cannot be symbolic links (`not path.is_symlink()`).
- **Basename Conformance:** The target directory name must consist entirely of decimal digits (`path.name.isdigit()`).
- **Hierarchy Confinement:** The directory's parent must strictly resolve to a verified member of $\mathcal{L}_{\text{compat}}$.
- **System Boundary Protection:** Root (`/`), user home (`~`), and Steam userdata folders are explicitly rejected.
- **Immediate Re-evaluation:** The full predicate $\text{IsActive}(p)$ is re-evaluated immediately before deletion to eliminate time-of-check to time-of-use (TOCTOU) race conditions.

### 8.4 Cryptographically Verified Snapshot Purging (`purge_verified_baks`)

When save game synchronization writes an updated `.7z` backup, the pre-existing archive is rotated to a `.bak` snapshot (`<game>.7z.bak`). While this prevents data loss during synchronization, redundant `.bak` archives consume substantial storage over time.

To ensure that purging `.bak` snapshots never results in unrecoverable save corruption, the system enforces a strict cryptographic verification protocol before unlinking any snapshot:

1. **Candidate Identification:** For every candidate file $f_{\text{bak}} \in \text{Backups}$, the primary archive $f_{\text{pri}} = f_{\text{bak}} \setminus \texttt{.bak}$ is resolved. If $f_{\text{pri}}$ is absent on disk, $f_{\text{bak}}$ is preserved unconditionally.
2. **Block CRC32 Decompression Test:** The integrity of $f_{\text{pri}}$ is evaluated using `py7zr.SevenZipFile.test()`, which decompresses the internal stream blocks and computes the 32-bit Cyclic Redundancy Check:
   $$\text{Valid}(f_{\text{pri}}) \iff \forall b \in \text{Blocks}(f_{\text{pri}}), \, \text{CRC32}(b) = \text{HeaderCRC}(b)$$
3. **Conditional Unlink:**
   $$\text{Action}(f_{\text{bak}}) = \begin{cases} \text{Unlink}(f_{\text{bak}}), & \text{if } \text{Valid}(f_{\text{pri}}) \\ \text{Retain}(f_{\text{bak}}), & \text{otherwise} \end{cases}$$

---

## 9. Unified Persistence and State Architecture (`nosteam2steam.user_state`)

Prior iterations of the application distributed persistent configuration across six independent JSON files (`games.json`, `steam_id_mapping.json`, `games_backups_inventory.json`, `sync_record.json`, `unmatched_candidates.json`, and `sync_folders.txt`). This design presented severe architectural liabilities: lack of atomic transactions across multiple files, high risk of corrupt state during sudden power loss or process kill, and $O(N)$ serialization overhead on every state change.

The state subsystem was refactored into a unified SQLite relational database located at `~/.local/share/noSteam2Steam/user_state.sqlite3`.

### 9.1 Database Configuration and Pragma Invariants

Connections managed by `UserStateDatabase` enforce the following SQLite pragmas upon instantiation:

```sql
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 5000;
```

- **Write-Ahead Logging (WAL):** Eliminates write locks on read operations, enabling concurrent background inspection tools to query state while active sync routines execute.
- **Normal Synchronous Mode:** Guarantees database integrity across power cycles without issuing blocking disk syncs on every individual query.
- **Busy Timeout:** Sets a 5000 ms retry interval to gracefully handle concurrent CLI or background process invocations.

### 9.2 Relational Schema Modeling

The schema encapsulates application state into normalized entity tables:

```mermaid
erDiagram
    INSTALLED_GAMES ||--o{ STEAM_SHORTCUTS : "maps to"
    INSTALLED_GAMES ||--o{ SAVE_INVENTORIES : "tracks"
    INSTALLED_GAMES ||--o{ GAME_ID_HISTORY : "historical IDs"
    INSTALLED_GAMES {
        string folder_name PK
        string game_name
        string exe_path
        string steam_id
        integer user_selected
        string gbm_config_json
        string files_json
        string updated_at
    }
    STEAM_SHORTCUTS {
        string app_id_short PK
        string folder_name FK
        integer steam_shortcut_id
        string app_id_64
        string updated_at
    }
    SAVE_INVENTORIES {
        string game_name PK
        string folder_name FK
        integer archive_exists
        integer archive_size_bytes
        integer has_registry
        integer last_sync_mtime
        string updated_at
    }
    UNMATCHED_CANDIDATES {
        string folder_name PK
        string candidates_json
        string updated_at
    }
    SYNC_EVENTS {
        integer id PK
        string timestamp
        string game_name
        string action
        string direction
        string status
        string details
    }
    SCHEMA_VERSION {
        integer version PK
        string applied_at
    }
```

### 9.3 Schema Evolution and Transparent Migration Engine

Database schema evolution is controlled linearly via `PRAGMA user_version`. On database initialization, `UserStateDatabase._run_migrations()` compares the database version against `TARGET_SCHEMA_VERSION = 1`:

```python
current_version = cursor.execute("PRAGMA user_version;").fetchone()[0]
for version in range(current_version + 1, TARGET_SCHEMA_VERSION + 1):
    migration_fn = MIGRATIONS[version]
    with connection:
        migration_fn(cursor)
        cursor.execute(f"PRAGMA user_version = {version};")
```

When existing JSON configuration files are detected on the host system, the migration engine (`nosteam2steam.user_state.migrations.migrate_from_legacy_json`) parses the JSON payloads inside an ACID transaction, populating the corresponding SQLite tables and setting migration flags.

---

## 10. Testing Strategy and Verification Matrix

The codebase maintains a three-tier automated verification hierarchy executing with display server decoupling (headless mode):

```mermaid
flowchart TD
    subgraph Pyramid ["Automated Testing Pyramid"]
        E2E["Tier 3: Mock-Free End-to-End Pipeline (test_e2e_pipeline.py)"]
        PROP["Tier 2: Property-Based Testing (Hypothesis - test_properties.py)"]
        UNIT["Tier 1: Unit & Subsystem Tests (14 modules, 200+ cases)"]
    end
    
    UNIT -->|Fast isolated logic verification| PROP
    PROP -->|Boundary invariant fuzzing| E2E
    E2E -->|Full OS filesystem integration| PASS["Production Release Gate"]
```

### 10.1 Tier 1: Unit & Component Tests

Unit test suites cover individual isolated modules using hermetic `tempfile.TemporaryDirectory()` contexts:
- **`test_shortcuts.py`:** Binary VDF parser/serializer, key indexing, and shortcut existence checks.
- **`test_atomic.py`:** POSIX `os.replace()` replacement, fsync calls, and `.bak` snapshot generation.
- **`test_user_state.py`:** SQLite schema creation, CRUD operations, transactions, and JSON migration routines.
- **`test_orphan_inspector.py`:** Composite safety predicate evaluation, active vs. orphan classification, and deletion guardrails.
- **`test_storage_metrics.py`:** Byte calculations, formatting, table generation, and `.bak` archive verification.

### 10.2 Tier 2: Property-Based Testing (Hypothesis)

Property-based tests in `tests/test_properties.py` generate thousands of pseudo-random inputs to prove system invariants mathematically:
- **Byte Formatter Invariance:** Proves that for all $n \in \mathbb{N}$ such that $0 \le n \le 10^{18}$, `format_bytes_human(n)` terminates without exception, returns a strictly positive float value followed by a valid metric unit string (`B`, `KB`, `MB`, `GB`, `TB`, `PB`), and preserves monotonicity:
  $$n_1 \le n_2 \implies \text{ValueInBytes}(\text{format}(n_1)) \le \text{ValueInBytes}(\text{format}(n_2))$$
- **Shortcut ID Extraction:** Validates that extracting shortcut IDs from arbitrary dictionary topologies never raises unhandled exceptions and yields deterministic integer representations.

### 10.3 Tier 3: Mock-Free End-to-End Integration Pipeline

`tests/test_e2e_pipeline.py` implements a real filesystem integration test that executes the five core stages of the system without mocking OS filesystem calls:
1. **Stage 1 (Discovery & Triage):** Scans a synthesized directory tree with mock game executables and asset subfolders.
2. **Stage 2 (Shortcut Registration):** Generates binary `shortcuts.vdf` and verifies AppID math and binary roundtrip.
3. **Stage 3 (Save Synchronization):** Simulates local save file modification, creates compressed `.7z` archives with metadata headers, and rotates `.bak` snapshots.
4. **Stage 4 (Storage Audit & Reclamation):** Audits simulated storage, detects orphan Proton prefixes while protecting active installations, and cleans orphaned folders.
5. **Stage 5 (Cryptographic Snapshot Purge):** Tests primary archive integrity and purges `.bak` snapshots, proving that corrupt archives block snapshot deletion.

### 10.4 Static Quality Assurance Matrix

The codebase enforces strict static verification invariants in CI/CD pipelines prior to acceptance:

| Tool | Focus Area | Requirement / Threshold | Codebase Status |
| :--- | :--- | :--- | :--- |
| **`ruff`** | Formatting, Code Quality, Imports | Clean check across `src/` and `tests/` | **0 errors** |
| **`ruff C901`** | Cyclomatic Complexity | $\text{CC}(f) \le 10, \, \forall f$ | **0 violations** |
| **`ruff PLR0913`** | Parameter Arity | $\text{Arity}(f) \le 5, \, \forall f$ | **0 violations** |
| **`mypy`** | Static Type Checking | Zero type errors across 76 modules | **0 errors** |
| **`pyright`** | Type Consistency & Nullability | Strict analysis of all package modules | **0 errors / 0 warnings** |
| **`pytest`** | Automated Regression Suite | 100% test pass rate across 224 tests | **224 / 224 passed** |
| **AST i18n Parser** | Translation Parity | Exact key parity across all 20 locales | **100% parity (234 keys)** |

---

## 11. Valve Binary KeyValues (VDF) Protocol Specification

While Steam utilizes plain-text KeyValues format for configuration files like `config.vdf` and `libraryfolders.vdf`, custom shortcut metadata in `shortcuts.vdf` is serialized strictly in a proprietary binary KeyValues encoding. To eliminate external library volatility and prevent parse errors on malformed shortcuts, NoSteam2Steam implements an autonomous recursive descent parser and serializer in `nosteam2steam.steam.vdf_binary`.

### 11.1 Framing and Type Marker Encoding

A binary VDF stream is a sequence of typed elements framed by an 8-bit type discriminator prefix followed by a null-terminated UTF-8 key string and a type-dependent value payload:

| Type Byte | Enumeration Marker | Value Payload Structure | Semantic Representation |
| :---: | :--- | :--- | :--- |
| `0x00` | `VdfType.Object` | Recursive element stream terminated by `0x08` | Sub-dictionary / Nested Map |
| `0x01` | `VdfType.String` | Null-terminated UTF-8 byte sequence (`\x00`) | String value |
| `0x02` | `VdfType.Int32` | 4-byte little-endian signed integer (`<i` / `<I`) | 32-bit Integer / Boolean / Timestamp |
| `0x08` | `VdfType.ObjectEnd` | None (0 bytes) | Scope terminator for dictionaries |

```mermaid
flowchart TD
    subgraph Deserialization ["Binary Stream Recursive Parsing"]
        A["Read 1 Byte: Type Marker"] --> B{Discriminator}
        B -->|0x08| C["Return Dictionary (Scope Complete)"]
        B -->|0x00| D["Read Null-Terminated Key -> Recurse Object"]
        B -->|0x01| E["Read Null-Terminated Key -> Read Null-Terminated String"]
        B -->|0x02| F["Read Null-Terminated Key -> Read 4-Byte Little-Endian Int"]
        D --> A
        E --> A
        F --> A
    end
```

### 11.2 Array Representation and Schema Conventions

Binary VDF does not provide a native array type. Lists (such as the `shortcuts` root map and each shortcut's `tags` collection) are encoded as dictionaries whose keys are decimal integer strings in sequential order (`"0"`, `"1"`, `"2"`, $\dots$):

```
\x00 shortcuts \x00
    \x00 0 \x00
        \x02 appid \x00 [4-byte Little-Endian Int]
        \x01 AppName \x00 Game Title \x00
        \x01 Exe \x00 "/path/to/game.exe" \x00
        \x01 StartDir \x00 "/path/to/" \x00
        \x01 icon \x00 "/path/to/icon.ico" \x00
        \x00 tags \x00
            \x01 0 \x00 Favorite \x00
        \x08
    \x08
\x08
```

---

## 12. Valve Identity Mathematics Reference Matrix

Steam associates shortcuts across multiple internal subsystems using three distinct mathematical representations derived from the executable path $T$ and display title $N$:

```mermaid
flowchart LR
    Inputs["Inputs: Target Path T, Title N"] --> Concat["Concatenate: K = T || N"]
    Concat --> CRC["Compute 32-bit CRC32(K)"]
    CRC --> Mask["Set High Bit: Top = CRC | 0x80000000"]
    
    Mask --> ID64["64-bit AppID (old Big Picture banner)<br/>(Top << 32) | 0x02000000"]
    Mask --> IDShort["Short AppID (Proton compatdata, artwork, icons)<br/>Top (Decimal String)"]
    Mask --> IDSigned["Signed 32-bit Shortcut ID (shortcuts.vdf appid)<br/>Top - 0x100000000"]
```

### 12.1 Mathematical Formulas and Bit Arithmetic

1. **Preliminary Hash Construction:**
   $$K = \text{Encode}_{\text{UTF-8}}(T \mathbin{\Vert} N)$$
   $$\text{CRC} = \text{binascii.crc32}(K)$$
   $$\text{Top} = \text{CRC} \mid \mathtt{0x80000000}$$

2. **64-bit AppID (`generate_app_id`):**
   $$\text{AppID}_{64} = (\text{Top} \ll 32) \mid \mathtt{0x02000000}$$
   NoSteam2Steam names only the copy of the horizontal banner for the old Big Picture mode after it: `~/.local/share/Steam/userdata/{user}/config/grid/{AppID_64}.jpg`. The poster, hero and logo are named after the short AppID (§3.1).

3. **Short AppID (`generate_short_app_id`):**
   $$\text{AppID}_{\text{short}} = \text{Top}$$
   Used by Valve to name compatibility prefixes and the shortcut's artwork (`grid/{AppID_short}p.jpg`, `_hero.jpg`, `_logo.png`, `.jpg`):
   $$\sim\texttt{/.local/share/Steam/steamapps/compatdata/}\{\text{AppID}_{\text{short}}\}\texttt{/}$$
   And legacy application icons:
   $$\sim\texttt{/.local/share/Steam/userdata/}\{U\}\texttt{/config/icons/}\{\text{AppID}_{\text{short}}\}\texttt{.ico}$$

4. **Signed 32-bit Shortcut ID (`generate_shortcut_id`):**
   $$\text{ShortcutID}_{32} = \text{Top} - 2^{32} = \text{Top} - \mathtt{0x100000000}$$
   Stored as a signed 32-bit integer in the `appid` field of `shortcuts.vdf`.

5. **SteamID64 $\leftrightarrow$ AccountID Translation:**
   $$\text{SteamID64} = \text{AccountID} + \mathtt{76561197960265728}$$
   $$\text{AccountID} = \text{SteamID64} - \mathtt{76561197960265728}$$
   Where $\mathtt{76561197960265728}$ ($\mathtt{0x0110000100000000}$) is the canonical 64-bit base for individual public Steam community accounts.

---

## 13. Deep Reverse-Engineering Insights: Proton & Wine Prefixes

### 13.1 Virtual Prefix Topology and Inode Leakage Traps

A Proton compatibility directory (`compatdata/<app_id>/`) is not a standard directory tree; it represents an isolated Wine container replicating Windows filesystem semantics:

```
compatdata/<app_id>/
├── pfx/
│   ├── drive_c/
│   │   ├── users/
│   │   │   └── steamuser/
│   │   │       ├── AppData/
│   │   │       │   ├── Local/
│   │   │       │   └── Roaming/
│   │   │       ├── Documents/
│   │   │       └── Saved Games/
│   │   ├── Program Files/
│   │   └── windows/
│   ├── dosdevices/
│   │   ├── c: -> ../drive_c
│   │   └── z: -> /                      <-- [CRITICAL INODE TRAP]
│   ├── system.reg                       <-- [Wine HKLM Hive]
│   └── user.reg                         <-- [Wine HKCU Hive]
├── tracked_files
└── version
```

> [!CAUTION] The `dosdevices/z:` Symlink Trap
> In standard Wine and Proton prefixes, the virtual drive `z:` maps directly to the host operating system root (`/`). Unconstrained recursive traversal (e.g. naive `os.walk` or `Path.rglob`) entering `dosdevices/` will follow `z:` and escape into `/home`, `/proc`, `/sys`, and network mounts, causing multi-minute hangs and memory exhaustion. NoSteam2Steam enforces strict symlink and hidden directory rejection (`follow_symlinks=False`, `is_symlink()` guards) across all scanning routines.

### 13.2 Bidirectional Wine Registry Save Preservation (`user.reg`)

Multiple Windows titles (notably Unity-based independent games) serialize player save states and settings into the Windows Registry under `HKEY_CURRENT_USER\Software\<Vendor>\<Title>` rather than disk files.

In Proton, the Windows Registry is not stored in binary hives (`NTUSER.DAT`), but in line-oriented ASCII text files (`user.reg` and `system.reg`). NoSteam2Steam implements bidirectional registry extraction and injection in `nosteam2steam.backup.registry`:

```mermaid
sequenceDiagram
    participant Prefix as Proton Prefix (user.reg)
    participant RegEngine as nosteam2steam.backup.registry
    participant Archive as Game Backup Monitor (.7z)

    Note over RegEngine: 1. Backup Phase
    RegEngine->>Prefix: Scan user.reg for section header [Software\\Developer\\Title]
    Prefix-->>RegEngine: Stream registry key/value pairs
    RegEngine->>Archive: Serialize to _registry_backup.reg inside .7z container

    Note over RegEngine: 2. Restore Phase
    Archive-->>RegEngine: Extract _registry_backup.reg
    RegEngine->>Prefix: Lock user.reg & verify section presence
    RegEngine->>Prefix: Atomically merge updated keys into target section header
```

---

## 14. Portable Executable (PE) Resource Extraction Engine

To extract Windows application icons without third-party external tools or wine-subprocesses, `nosteam2steam.steam.icon_extractor` directly decodes the Microsoft Portable Executable format:

```mermaid
flowchart TD
    DOS["DOS Header (MZ / 0x5A4D)"] --> PE["PE Header (PE\0\0 / 0x00004550)"]
    PE --> Opt["Optional Header (Magic 0x10B / 0x20B)"]
    Opt --> Dir["Data Directory: IMAGE_DIRECTORY_ENTRY_RESOURCE"]
    Dir --> Tree["Resource Directory Tree (.rsrc)"]
    
    Tree --> Grp["RT_GROUP_ICON (Type ID 14)"]
    Tree --> Ico["RT_ICON (Type ID 3)"]
    
    Grp --> GroupDir["Parse GRPICONDIR & GRPICONDIRENTRY headers"]
    GroupDir --> Select["Score Candidate Frames: Max(Width x Height x BitDepth)"]
    Select --> Match["Resolve Matched Icon ID to RT_ICON RVA"]
    Ico --> Raw["Extract Raw Frame Payload (PNG or DIB)"]
    
    Match --> Synth["Synthesize Win32 ICONDIR Container Header"]
    Raw --> Synth
    Synth --> Write["Persist steam/userdata/{id}/config/icons/{id}.ico"]
```

1. **Resolution Scoring:** Iterates through all icon frames embedded within the group. Prioritizes uncompressed 256x256 PNG frames, falling back to 128x128, 64x64, 48x48, or 32x32 DIB frames based on metric area $W \times H$ and color depth ($B \ge 32$).
2. **Container Synthesis:** Windows requires standalone `.ico` files to feature a 6-byte `ICONDIR` header and 16-byte `ICONDIRENTRY` descriptors before the raw image bytes. The engine synthesizes this structure in memory via `struct.pack`, producing fully compliant multi-resolution icon binaries.

---

## 15. Cross-Process Active Prefix Safety Engine

Deleting Proton prefixes carries the highest risk in system management, as a prefix contains all player save files, mod configurations, and Wine registries for that title. The safety predicate engine in `nosteam2steam.storage` enforces a multi-tier verification sequence to prevent false positives and race conditions:

```mermaid
sequenceDiagram
    participant User as Storage Auditor / CLI
    participant Filter as Active Safety Filter
    participant OS as Linux /proc Subsystem
    participant Lib as Steam & External Manifests
    participant Disk as Physical Filesystem

    User->>Filter: Evaluate Prefix Candidate compatdata/pfx
    Filter->>Lib: Check Valve Protected IDs (< 1000, Runtime runtimes)
    Filter->>Lib: Scan appmanifest_*.acf across all mounted drives
    Filter->>Lib: Parse shortcuts.vdf across all Steam accounts
    Filter->>Lib: Query user_state.sqlite3 & game_id_history
    Filter->>Lib: Query Lutris (pga.db) & Heroic JSON configurations
    
    Filter->>OS: Inspect /proc/*/cwd and /proc/*/fd/*
    Note over OS,Filter: Proves no running process holds open handles in prefix
    
    Filter->>Disk: Verify whether game executable still exists on disk
    
    alt Any Rule Matches Active
        Filter-->>User: Flag as ACTIVE (Protected, Deletion Prohibited)
    else All Rules Fail
        Filter-->>User: Flag as ORPHAN (Candidate for Reclaim)
        Note over User: User Confirms Deletion
        User->>Filter: Pre-Deletion TOCTOU Re-evaluation
        Filter->>OS: Re-verify /proc locks (Race condition defense)
        Filter->>Disk: Atomic Directory Removal & Byte Counter Accounting
    end
```






