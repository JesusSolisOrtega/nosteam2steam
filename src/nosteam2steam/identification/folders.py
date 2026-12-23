"""Sync directory discovery and configuration file persistence."""

import configparser
import json
import logging
import os
from pathlib import Path
from typing import List, Set, Union

from nosteam2steam.config import (
    DEFAULT_SYNC_FOLDER,
    HEROIC_PATHS,
    LUTRIS_CONFIG_PATHS,
    SYNC_FOLDERS_FILE,
)

logger = logging.getLogger(__name__)


def _extract_heroic_store_paths(store_file: Path) -> Set[str]:
    """Extracts game parent directories from a Heroic store installation manifest."""
    paths: Set[str] = set()
    if not store_file.exists():
        return paths
    try:
        with open(store_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        installed = data.get("installed", [])
        items = installed if isinstance(installed, list) else (installed.values() if isinstance(installed, dict) else [])
        for item in items:
            if isinstance(item, dict) and "install_path" in item:
                ip = Path(item["install_path"])
                if ip.exists():
                    paths.add(str(ip.parent))
    except Exception:
        pass
    return paths


def _detect_heroic_folders() -> Set[str]:
    """Discovers Heroic Games Launcher installation directories (Native & Flatpak)."""
    detected: Set[str] = set()
    for path in HEROIC_PATHS:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                    if "defaultInstallPath" in cfg and os.path.isdir(cfg["defaultInstallPath"]):
                        detected.add(cfg["defaultInstallPath"])
            except Exception:
                continue

    heroic_config_dirs = [
        Path.home() / ".config/heroic",
        Path.home() / ".var/app/com.heroicgameslauncher.hgl/config/heroic",
    ]
    for h_dir in heroic_config_dirs:
        for store_file in (
            h_dir / "gog_store/installed.json",
            h_dir / "legendaryConfig/legendary/installed.json",
            h_dir / "nile_store/installed.json",
        ):
            detected.update(_extract_heroic_store_paths(store_file))

    heroic_default = os.path.join(Path.home(), "Games", "Heroic")
    if any(os.path.exists(p) for p in HEROIC_PATHS) or os.path.exists(heroic_default):
        detected.add(heroic_default)

    return detected


def _detect_lutris_folders() -> Set[str]:
    """Discovers Lutris installation directories (Native & Flatpak)."""
    detected: Set[str] = set()
    for lutris_cfg in LUTRIS_CONFIG_PATHS:
        if os.path.exists(lutris_cfg):
            try:
                parser = configparser.ConfigParser()
                parser.read(lutris_cfg, encoding="utf-8")
                if parser.has_section("lutris") and "game_path" in parser["lutris"]:
                    lp = os.path.expanduser(parser["lutris"]["game_path"])
                    if os.path.isdir(lp):
                        detected.add(lp)
            except Exception:
                pass

    lutris_default = os.path.join(Path.home(), "Games", "lutris")
    if os.path.isdir(lutris_default):
        detected.add(lutris_default)

    return detected


def _detect_steam_library_folders() -> Set[str]:
    """Discovers non-Steam 'Games' folders adjacent to Steam library roots."""
    detected: Set[str] = set()
    try:
        from nosteam2steam.steam.environment import get_steam_library_folders

        for lib in get_steam_library_folders():
            lib_games = lib / "Games"
            if lib_games.is_dir():
                detected.add(str(lib_games))
    except Exception:
        pass
    return detected


# Names of the folders that hold games on a removable or mounted drive.
_GAMES_FOLDER_NAMES = frozenset({"games", "juegos"})


def _games_folders_in(path: str) -> Set[str]:
    """The ``Games`` folders (any case, or ``Juegos``) directly inside ``path``."""
    found: Set[str] = set()
    games = os.path.join(path, "Games")
    if os.path.isdir(games):
        found.add(games)
    try:
        entries = os.listdir(path)
    except OSError:
        return found
    for entry in entries:
        entry_path = os.path.join(path, entry)
        if entry.lower() in _GAMES_FOLDER_NAMES and os.path.isdir(entry_path):
            found.add(entry_path)
    return found


def _scan_single_mount_base(base: str) -> Set[str]:
    """Finds games folders on the drives mounted under ``base`` (/run/media, /media, /mnt).

    Drives are mounted as ``<base>/<drive>`` or ``<base>/<user>/<drive>``; only a drive
    named ``Games`` or a ``Games`` folder on it is a sync folder. A drive without one was
    added whole: every folder on it, ``steamapps`` included, was taken for a game.
    """
    detected: Set[str] = set()
    try:
        tops = [os.path.join(base, entry) for entry in os.listdir(base)]
    except OSError:
        return detected

    for top in tops:
        if not os.path.isdir(top):
            continue
        if os.path.basename(top).lower() in _GAMES_FOLDER_NAMES:
            detected.add(top)
            continue
        detected.update(_games_folders_in(top))
        try:
            drives = [os.path.join(top, entry) for entry in os.listdir(top)]
        except OSError:
            continue
        for drive in drives:
            if not os.path.isdir(drive):
                continue
            if os.path.basename(drive).lower() in _GAMES_FOLDER_NAMES:
                detected.add(drive)
            else:
                detected.update(_games_folders_in(drive))
    return detected


def _detect_removable_media_folders() -> Set[str]:
    """Discovers games folders on SD cards and mounted drives across distros."""
    detected: Set[str] = set()

    # Steam Deck microSD card as mounted by older SteamOS versions
    detected.update(_games_folders_in("/run/media/mmcblk0p1"))

    for base in ("/run/media", "/media", "/mnt"):
        detected.update(_scan_single_mount_base(base))

    return detected


def get_default_sync_folders() -> List[str]:
    """
    Discovers default game installation folders across multiple Linux distributions,
    package managers (Flatpak, Snap, Native), third-party launchers, and mount points.
    """
    folders: Set[str] = {DEFAULT_SYNC_FOLDER}
    # Bottles is not one: its games live inside each bottle's drive_c, which the scanner
    # skips, and they run with the bottle's runner, not with Proton.
    detectors = (
        _detect_heroic_folders,
        _detect_lutris_folders,
        _detect_steam_library_folders,
        _detect_removable_media_folders,
    )

    for detector in detectors:
        try:
            folders.update(detector())
        except Exception as e:
            logger.debug(f"Detector {detector.__name__} failed: {e}")

    return list(folders)


def load_sync_folders(file_path: Union[Path, str] = SYNC_FOLDERS_FILE) -> List[str]:
    """Loads configured sync folders from disk, falling back to defaults if absent."""
    path_obj = Path(file_path)
    if not path_obj.exists():
        return get_default_sync_folders()

    try:
        with open(path_obj, "r", encoding="utf-8") as f:
            folders = [line.strip() for line in f if line.strip()]
        return folders if folders else get_default_sync_folders()
    except Exception as e:
        logger.error(f"Error loading sync folders: {e}")
        return get_default_sync_folders()


def get_sync_folders() -> List[str]:
    """Reads configured sync folders from file or initializes it with default discovered paths."""
    lines: List[str] = []
    if os.path.exists(SYNC_FOLDERS_FILE):
        try:
            with open(SYNC_FOLDERS_FILE, "r", encoding="utf-8") as f:
                lines = [line.strip() for line in f if line.strip()]
        except OSError as e:
            logger.error(f"Error reading {SYNC_FOLDERS_FILE}: {e}")
            return [DEFAULT_SYNC_FOLDER]

    if not lines:
        defaults = get_default_sync_folders()
        try:
            with open(SYNC_FOLDERS_FILE, "w", encoding="utf-8") as f:
                f.write("\n".join(defaults))
            return [d for d in defaults if os.path.exists(d)]
        except OSError as e:
            logger.error(f"Error initializing {SYNC_FOLDERS_FILE}: {e}")
            return [DEFAULT_SYNC_FOLDER]

    valid = [f for f in lines if os.path.exists(f)]
    return valid or [DEFAULT_SYNC_FOLDER]


__all__ = [
    "get_default_sync_folders",
    "get_sync_folders",
    "load_sync_folders",
]
