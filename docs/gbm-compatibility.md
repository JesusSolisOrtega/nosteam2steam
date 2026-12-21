# Game Backup Monitor and Ludusavi Compatibility Notes

NoSteam2Steam reads and writes save backups in the format of
[Game Backup Monitor](https://github.com/MikeMaximus/gbm) (GBM), and takes save locations
from the [Ludusavi manifest](https://github.com/mtkennerly/ludusavi-manifest) and from GBM's
official game list. This document records how those tools behave where it matters for
interoperability, as established from their source code and from the real data files, and
what NoSteam2Steam does about each point.

GBM references point to the GBM repository as of commit `8e94755` (December 2026). The
paths are relative to its `GBM/` folder. Figures about the official list and the manifest
were measured on `GBM_Official.xml` (756 games, `AppVer` 145) and on the Ludusavi
`manifest.yaml` downloaded in December 2026.

Contents:

1. [Backup archive](#1-backup-archive)
2. [The manifest and how GBM imports it](#2-the-manifest-and-how-gbm-imports-it)
3. [Save paths in GBM](#3-save-paths-in-gbm)
4. [GBM's own Ludusavi import](#4-gbms-own-ludusavi-import)
5. [Ludusavi paths under Proton](#5-ludusavi-paths-under-proton)
6. [The official GBM list](#6-the-official-gbm-list)
7. [What NoSteam2Steam writes](#7-what-nosteam2steam-writes)
8. [Known differences](#8-known-differences)

---

## 1. Backup archive

- A backup is a `.7z` archive whose members are the save files, relative to the save
  folder, plus the manifest `_gbm_backup_metadata.xml` at the archive root.
- GBM backs up registry saves (paths starting with `HKEY_`) as standalone `.reg` files, not
  as `.7z` archives.
- GBM compresses and extracts with 7-Zip, so any standard `.7z` can be imported whatever
  its compression settings. NoSteam2Steam writes plain LZMA2 at preset 3 and stores the manifest first, so reading it
  does not decompress the save (see `docs/architecture.md` §4.3).

## 2. The manifest and how GBM imports it

### 2.1 Serialization

GBM reads and writes the manifest with .NET `XmlSerializer` from the classes in
`Classes/XML Serialize Classes/` (`BackupMetadata.vb`, `Backup.vb`, `Game.vb`, `Tag.vb`,
`ConfigLink.vb`). Consequences for anyone writing the file:

- the root element is `GBM_Backup` with an `AppVer` attribute, then `BackupData`
  (class `Backup`) and `GameData` (class `Game`);
- booleans must be literally `true` or `false`, and integers must not be empty: either
  mistake makes deserialization fail and GBM reports the file as unreadable;
- `OS` is the enum `clsGame.eOS`, whose members carry `<XmlEnum("1")>` and
  `<XmlEnum("2")>`: it is written as `1` (Windows) or `2` (Linux), never by name;
- `GameData` carries exactly these fields: `ID`, `Name`, `ProcessName`, `Parameter`,
  `Path`, `FolderSave`, `AppendTimeStamp`, `BackupLimit`, `FileType`, `ExcludeList`,
  `MonitorOnly`, `Comments`, `IsRegEx`, `RecurseSubFolders`, `OS`, `UseWindowTitle`,
  `Differential`, `DiffInterval`, `Tags`, `ConfigLinks`. Unknown elements are ignored, which
  is what lets NoSteam2Steam keep its own data in extra elements.

### 2.2 Version gate

`AppVer` is GBM's version as `Major*100 + Minor*10 + Build` (`mgrCommon.AppVersion`; GBM
1.4.6 is 146). `BackupMetadata.CreateBackupInfo` takes `ManifestID`, `DateUpdated`,
`UpdatedBy`, `IsDifferentialParent` and `DifferentialParent` from the file only when
`AppVer > 128`. Below that, GBM logs an "old metadata" warning and uses the file date and
a generic "imported" label instead.

- `DateUpdated` is Unix time in seconds.
- GBM fills `UpdatedBy` with the computer name (`My.Computer.Name`).
- `ManifestID` identifies the backup. A differential backup names its full parent in
  `DifferentialParent` by that ID, and the parent has `IsDifferentialParent=true`.

### 2.3 Import (`mgrBackup.ImportBackupFiles`)

For each archive, GBM extracts and deserializes the manifest, then:

1. **Operating system check.** On Windows, the game must have `OS` 1 (Windows); GBM on Linux
   imports both. Archives of Linux-native games are therefore not importable by GBM on
   Windows.
2. **Lookup by `GameData/ID`.** If no game has that ID, GBM adds the game, with its tags,
   to the local and remote databases.
3. **Replacement on difference.** If a game with that ID exists and
   `clsGame.CoreEquals` reports a difference, GBM **replaces the user's configuration**
   with the archive's (`DoListUpdate`), keeping only the played hours and the
   clean-folder setting.

`CoreEquals` (`Classes/clsGame.vb`) compares `ID`, `Name`, `ProcessName`, `Parameter`,
`Path`, `FileType`, `ExcludeList`, `FolderSave`, `AppendTimeStamp`, `MonitorOnly`,
`Comments`, `IsRegEx`, `RecurseSubFolders`, `OS`, `UseWindowTitle`, `Differential`,
`DiffInterval`, `TimedBackup` and `TimedInterval`. It does not compare `BackupLimit` or tags.

`TimedBackup` and `TimedInterval` are not serialized, so they arrive as `false`/`0`. A
game with timed backups enabled therefore always differs: importing any archive of it,
even one GBM wrote, resets those settings. This is GBM behaviour; NoSteam2Steam cannot
avoid it.

The practical rule: **an archive must carry the same `GameData` the user already has, or
a different `ID`**. Otherwise, importing silently rewrites the user's settings.

## 3. Save paths in GBM

### 3.1 Absolute and relative paths

`mgrBackup.VerifySavePath`: when `clsGame.AbsolutePath` is false, the save folder is
`ProcessPath\Path`, the folder of the running executable plus `Path`. An empty `Path`
means the executable folder itself. About a third of the official list (237 games) uses
relative paths such as `savegames` or `..\Saves`.

`IsRegEx`, `Parameter` and `UseWindowTitle` only affect how GBM recognises the running
process; they play no part in locating saves.

### 3.2 Variables

`mgrPath.ReplaceSpecialPaths` / `ReverseSpecialPaths` support only these variables:

| Variable | Windows folder |
| :--- | :--- |
| `%USERDOCUMENTS%` | Documents (`SpecialFolder.MyDocuments`) |
| `%COMMONDOCUMENTS%` | Public Documents (`SpecialFolder.CommonDocuments`) |
| `%LOCALAPPDATA%` | `AppData\Local` |
| `%APPDATA%` | `AppData\Roaming` |
| `%USERPROFILE%` | User profile |
| `%PROGRAMDATA%` | `ProgramData` (`SpecialFolder.CommonApplicationData`) |

On Linux, GBM uses `~`, `${XDG_DATA_HOME}` and `${XDG_CONFIG_HOME}` (defaulting to
`~/.local/share` and `~/.config`). User-defined variables come on top; the official list
uses `%Steam%` and `%SteamID3%` (22 games each). There is no generic environment-variable
expansion: `%PUBLIC%`, `%WINDIR%` or `%USERNAME%` are not understood.

## 4. GBM's own Ludusavi import

`Managers/mgrLudusavi.vb` turns Ludusavi entries into GBM games. NoSteam2Steam reproduces
these rules for games that are not in the official list, so that both tools describe a
game the same way.

`ConvertPath`:

- removes `<base>/`, which leaves a path relative to the executable folder;
- Windows: `<home>`→`%USERPROFILE%`, `<winAppData>`→`%APPDATA%`,
  `<winLocalAppData>`→`%LOCALAPPDATA%`, `<winDocuments>`→`%USERDOCUMENTS%`,
  `<winPublic>`→`%COMMONDOCUMENTS%`, `<winProgramData>`→`%PROGRAMDATA%`;
- Linux: `<home>`→`~`, `<xdgData>`→`${XDG_DATA_HOME}`, `<xdgConfig>`→`${XDG_CONFIG_HOME}`;
- Steam: `<root>`→`%Steam%`; `<storeUserId>`→`%SteamID3%` next to `<root>`, otherwise
  replaced by `*` (`<storeUserId>.ext`) or removed with its separator;
- Windows paths use `\`.

`ConvertInclude` splits a path to a file into a folder (`Path`) and a file name or pattern
(`FileType`, `FolderSave=false`). A path counts as a file when it has an extension of
four characters or fewer, or contains `*` or `?`. `ConvertConfigurations` then merges
entries sharing a folder, joining their `FileType`s with `:`.

IDs: `mgrHash.Generate_MD5_GUID(gameName & ludusaviPath)` is `new Guid(MD5(UTF-8 text))`,
the same as Python's `uuid.UUID(bytes_le=hashlib.md5(text.encode()).digest())`. Note the
little-endian byte order of .NET GUIDs.

## 5. Ludusavi paths under Proton

Placeholders as they appear in the December 2026 manifest, with their location inside a
Proton prefix (`compatdata/<appid>/pfx/drive_c`):

| Placeholder | Occurrences | Proton location |
| :--- | ---: | :--- |
| `<base>` | 78244 | the game's install folder (outside the prefix) |
| `<home>` | 13719 | `users/steamuser` |
| `<winLocalAppData>` | 6885 | `users/steamuser/AppData/Local` |
| `<winDocuments>` | 4447 | `users/steamuser/Documents` |
| `<storeUserId>` | 4062 | Steam user folder, matched with a wildcard |
| `<winAppData>` | 3629 | `users/steamuser/AppData/Roaming` |
| `<root>` | 1561 | the Steam installation (outside the prefix) |
| `<xdgConfig>` | 898 | `~/.config` (Linux-native games) |
| `<xdgData>` | 741 | `~/.local/share` (Linux-native games) |
| `<winProgramData>` | 149 | `ProgramData` |
| `<winDir>` | 53 | `windows` |
| `<winPublic>` | 44 | `users/Public` |
| `<osUserName>` | 11 | `steamuser` |

Further observations:

- Wine keeps `ProgramData` at `drive_c/ProgramData`, not under `users/Public`.
- 104 save paths are absolute Windows paths (`C:/Users/<osUserName>/Documents/...`,
  `C:/Program Files (x86)/...`). The 96 on `C:` map to the prefix's `drive_c`; other
  drive letters have no counterpart in a prefix and are left unresolved. A path with a
  drive letter is Windows-only and must never be resolved against the Linux working
  directory.
- Folder casing differs between the manifest and real prefixes (`Users` vs `users`,
  `My Games` vs `my games`), so lookups are case-insensitive.
- Launch paths (`launch:`) are relative to `<base>`, the install folder, and 8529 of the
  63467 indexed launch paths are nested (`bin/win64/game.exe`). Because the install folder
  can be any ancestor of the executable below the scanned library folder, identification
  tries every suffix of the executable's path (see `docs/architecture.md` §2.9).
- `installDir` names the folder a store would install into; it is often different from
  the folder of a downloaded copy (`Emberward.v1.0`, `Game-SteamRIP.com`).

## 6. The official GBM list

Field statistics of `GBM_Official.xml` (756 games), relevant to what an archive must
preserve:

| Field | Games using it |
| :--- | ---: |
| Relative `Path` | 237 |
| `AppendTimeStamp=true` | 61 |
| `Parameter` | 55 |
| `IsRegEx=true` | 43 |
| `Comments` | 36 |
| `BackupLimit>0` | 21 |
| `RecurseSubFolders=false` | 17 |
| `MonitorOnly=true` | 13 |
| `Differential=true` | 1 |
| Registry save | 1 |

GBM variables used: `%USERDOCUMENTS%` (200), `%LOCALAPPDATA%` (171), `%USERPROFILE%` (64),
`%APPDATA%` (55), `%Steam%` (22), `%SteamID3%` (22), `%COMMONDOCUMENTS%` (5),
`%PROGRAMDATA%` (1).

Since a third of the list is relative to the executable folder, restoring those games
requires knowing where the game is installed; NoSteam2Steam takes the folder of the
executable it identified.

## 7. What NoSteam2Steam writes

Implemented in `src/nosteam2steam/backup/gbm_compat.py` and `archive.py`:

- **Archives written by GBM** keep their `GameData` untouched; only `BackupData` changes
  when NoSteam2Steam creates a new version.
- **Games in the official list** get the list's `<Game>` element verbatim, ID included.
  The game is found by `ID`, or by name and process when the save fields are identical.
  That way a game NoSteam2Steam knows from Ludusavi gets the ID GBM users already have.
- **Other games** get the path GBM's Ludusavi import would produce (§4). The following
  are handled more precisely than GBM's importer does:
  - `<winPublic>/Documents` becomes `%COMMONDOCUMENTS%`, and any other `<winPublic>` path
    becomes `%COMMONDOCUMENTS%\..`. GBM maps `<winPublic>` straight to Public Documents,
    one folder too deep.
  - `<winLocalAppDataLow>` becomes `%USERPROFILE%\AppData\LocalLow`.
  - `C:/Users/<osUserName>` becomes `%USERPROFILE%`, and `<winDir>` becomes `C:\Windows`.
    GBM has no variable for either.
  - `<base>` becomes the save folder relative to the executable folder (`..\..\savegames`
    for an executable in `bin/x64`), instead of being dropped.

  Their ID is NoSteam2Steam's own, not GBM's MD5 GUID. If a GBM user imported the
  Ludusavi manifest, the archive therefore adds a separate game instead of replacing
  their configuration (§2.3).
- The path NoSteam2Steam actually resolves stays in `BackupData/NoSteam2SteamSource`, and
  the save layout in `BackupData/NoSteam2SteamLayout`. GBM ignores both elements.
- Each version gets a new `ManifestID`, the current `DateUpdated` and the device name
  (`platform.node()`) in `UpdatedBy`. `AppVer` is written above 128, so GBM honours them. A
  full archive of a differential game is marked `IsDifferentialParent`.
- `OS` is `1` (Windows) for games run through Proton and `2` (Linux) for native games.

`tests/test_gbm_compat.py` checks every written manifest against a validator mirroring the
`XmlSerializer` classes (field names, booleans, integers, enum values).

## 8. Known differences

- **Registry saves:** NoSteam2Steam stores them inside the `.7z`; GBM expects standalone
  `.reg` files and cannot import those archives.
- **`RecurseSubFolders=false`** is not honoured when NoSteam2Steam creates a backup:
  matching files in subfolders are included. GBM restores such archives normally.
- **Linux-native games** (`OS` 2) cannot be imported by GBM on Windows (§2.3).
- **Timed backups** of a game are reset by GBM whenever an archive of it is imported
  (§2.3), whoever wrote the archive.
- **`%Steam%`** in GBM paths is resolved to the Steam folder inside the Proton prefix
  (`Program Files (x86)/Steam`), while Ludusavi's `<root>` is the real Steam installation.
  Both only matter for Steam-integrated saves, which non-Steam shortcuts rarely have.
