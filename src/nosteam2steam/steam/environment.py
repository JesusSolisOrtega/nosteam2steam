"""Steam environment detection: active user profiles, paths, and Proton runtimes."""

import logging
import os
from pathlib import Path
import subprocess
from typing import Any, Dict, List, Optional

import vdf

from nosteam2steam.steam.ids import steamid64_to_accountid

logger = logging.getLogger(__name__)


def get_steam_root() -> Path:
    """Finds active Steam root installation directory on Linux/SteamOS.

    Supports native distributions, Flatpak (Flathub), Snap, and environment overrides.
    """
    custom = os.getenv("STEAM_DIR") or os.getenv("STEAM_HOME") or os.getenv("STEAM_ROOT")
    if custom:
        p = Path(custom).expanduser()
        if p.exists():
            return p

    candidates = [
        Path.home() / ".local/share/Steam",
        Path.home() / ".steam/steam",
        Path.home() / ".steam/root",
        Path.home() / ".steam/debian-installation",
        Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
        Path.home() / ".var/app/com.valvesoftware.Steam/.steam/steam",
        Path.home() / "snap/steam/common/.local/share/Steam",
        Path.home() / "snap/steam/common/.steam/steam",
    ]
    for c in candidates:
        if (c / "steamapps").exists() or (c / "userdata").exists():
            return c
    return Path.home() / ".local/share/Steam"


def get_steam_library_folders(steam_root: Optional[Path] = None) -> List[Path]:
    """Parses libraryfolders.vdf to discover all registered Steam library directories

    across multiple physical drives, partitions, or MicroSD cards.
    """
    root = steam_root or get_steam_root()
    libraries: List[Path] = [root]
    vdf_file = root / "steamapps" / "libraryfolders.vdf"
    if not vdf_file.exists():
        return libraries

    try:
        with open(vdf_file, "r", encoding="utf-8") as f:
            data = vdf.load(f)
        folders = data.get("libraryfolders", {})
        for _, lib_data in folders.items():
            if isinstance(lib_data, dict) and "path" in lib_data:
                p = Path(lib_data["path"])
                if p.exists() and p not in libraries:
                    libraries.append(p)
    except Exception as e:
        logger.warning(f"Error reading libraryfolders.vdf: {e}")

    return libraries


def get_all_compatdata_dirs(steam_root: Optional[Path] = None) -> List[Path]:
    """Discovers all directories containing Proton compatdata prefixes across all

    Steam library locations, Flatpak containers, and secondary storage drives.
    """
    root = steam_root or get_steam_root()
    compat_dirs: List[Path] = []

    primary = root / "steamapps" / "compatdata"
    if primary.exists():
        compat_dirs.append(primary)

    alternate_roots = [
        Path.home() / ".local/share/Steam",
        Path.home() / ".steam/steam",
        Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
        Path.home() / "snap/steam/common/.local/share/Steam",
    ]
    for alt in alternate_roots:
        alt_compat = alt / "steamapps" / "compatdata"
        if alt_compat.exists() and alt_compat not in compat_dirs:
            compat_dirs.append(alt_compat)

    for lib in get_steam_library_folders(root):
        lib_compat = lib / "steamapps" / "compatdata"
        if lib_compat.exists() and lib_compat not in compat_dirs:
            compat_dirs.append(lib_compat)

    return compat_dirs


STEAM_ROOT = get_steam_root()
STEAM_COMPATDATA_DIR = STEAM_ROOT / "steamapps" / "compatdata"
_DETECTED_STEAM = STEAM_ROOT
STEAM_USERDATA_DIR = (
    str(_DETECTED_STEAM / "userdata")
    if (_DETECTED_STEAM / "userdata").exists()
    else os.path.expanduser("~/.local/share/Steam/userdata")
)
SHORTCUTS_FILE = "shortcuts.vdf"
CONFIG_VDF_PATH = str(_DETECTED_STEAM / "config" / "config.vdf")
LOGINUSERS_PATH = str(_DETECTED_STEAM / "config" / "loginusers.vdf")
LOGINUSERS_PATHS = [
    str(_DETECTED_STEAM / "config" / "loginusers.vdf"),
    os.path.expanduser("~/.local/share/Steam/config/loginusers.vdf"),
    os.path.expanduser("~/.steam/steam/config/loginusers.vdf"),
    os.path.expanduser("~/.steam/root/config/loginusers.vdf"),
    os.path.expanduser("~/.var/app/com.valvesoftware.Steam/.local/share/Steam/config/loginusers.vdf"),
    os.path.expanduser("~/snap/steam/common/.local/share/Steam/config/loginusers.vdf"),
]

PROTON_DIRS = [
    str(_DETECTED_STEAM / "steamapps" / "common"),
    os.path.expanduser("~/.steam/root/steamapps/common"),
    os.path.expanduser("~/.local/share/Steam/steamapps/common"),
    os.path.expanduser("~/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/common"),
    os.path.expanduser("~/snap/steam/common/.local/share/Steam/steamapps/common"),
]

PROTON_GE_DIRS = [
    str(_DETECTED_STEAM / "compatibilitytools.d"),
    os.path.expanduser("~/.steam/root/compatibilitytools.d"),
    os.path.expanduser("~/.local/share/Steam/compatibilitytools.d"),
    os.path.expanduser("~/.var/app/com.valvesoftware.Steam/.local/share/Steam/compatibilitytools.d"),
    os.path.expanduser("~/snap/steam/common/.local/share/Steam/compatibilitytools.d"),
    "/usr/share/steam/compatibilitytools.d",
    "/usr/local/share/steam/compatibilitytools.d",
    "/usr/share/compatibilitytools.d",
]


def _parse_most_recent_or_latest_user(users: Dict[str, Any]) -> Optional[str]:
    for user_id, user_data in users.items():
        most_recent = user_data.get("MostRecent") if "MostRecent" in user_data else user_data.get("mostrecent")
        if str(most_recent) == "1":
            return str(steamid64_to_accountid(user_id))

    sorted_users = sorted(
        users.items(),
        key=lambda x: int(x[1].get("Timestamp", 0) or x[1].get("timestamp", 0)),
        reverse=True,
    )
    if sorted_users:
        return str(steamid64_to_accountid(sorted_users[0][0]))
    return None


def _resolve_user_from_loginusers(paths: List[str]) -> Optional[str]:
    for loginusers_file in paths:
        if not os.path.exists(loginusers_file):
            continue
        try:
            with open(loginusers_file, "r", encoding="utf-8") as f:
                loginusers = vdf.load(f)
            users = loginusers.get("users", {})
            if users:
                found = _parse_most_recent_or_latest_user(users)
                if found:
                    return found
        except Exception as e:
            logger.error(f"Error reading {loginusers_file}: {e}")
    return None


def _resolve_user_from_userdata_dir(userdata_dir: str) -> Optional[str]:
    if not os.path.exists(userdata_dir):
        return None
    try:
        user_dirs = [
            d
            for d in os.listdir(userdata_dir)
            if d.isdigit() and d != "0" and os.path.isdir(os.path.join(userdata_dir, d))
        ]
        if user_dirs:
            user_dirs.sort(key=lambda d: os.path.getmtime(os.path.join(userdata_dir, d)), reverse=True)
            return user_dirs[0]
    except Exception as e:
        logger.error(f"Error inspecting {userdata_dir}: {e}")
    return None


def get_current_user() -> Optional[str]:
    """
    Detects the current active Steam AccountID.
    Prioritizes loginusers.vdf with MostRecent=1, falling back to modification timestamps
    and userdata directory inspection.
    """
    user = _resolve_user_from_loginusers(LOGINUSERS_PATHS)
    if user:
        return user
    return _resolve_user_from_userdata_dir(STEAM_USERDATA_DIR)


def get_user_config_dir(user_id: Optional[str] = None) -> Optional[str]:
    """Returns the config directory path for the specified or current Steam user."""
    uid = user_id or get_current_user()
    if not uid:
        return None
    return os.path.join(STEAM_USERDATA_DIR, uid, "config")


def get_shortcuts_path(user_id: Optional[str] = None) -> Optional[str]:
    """Returns absolute path to shortcuts.vdf for user."""
    config_dir = get_user_config_dir(user_id)
    if not config_dir:
        return None
    return os.path.join(config_dir, SHORTCUTS_FILE)


__all__ = [
    "STEAM_USERDATA_DIR",
    "SHORTCUTS_FILE",
    "CONFIG_VDF_PATH",
    "LOGINUSERS_PATH",
    "LOGINUSERS_PATHS",
    "PROTON_DIRS",
    "PROTON_GE_DIRS",
    "get_current_user",
    "get_shortcuts_path",
    "is_steamdeck_gamemode",
    "is_steam_running",
    "shutdown_steam",
    "STEAM_ROOT",
    "STEAM_COMPATDATA_DIR",
]


def is_steamdeck_gamemode() -> bool:
    """Detects whether running inside SteamOS Gamescope Game Mode session."""
    return (
        os.environ.get("XDG_CURRENT_DESKTOP", "").lower() == "gamescope"
        or os.environ.get("SteamGamepadUI") == "1"
    )


def is_steam_running() -> bool:
    """Returns True when a Steam client process is running."""
    try:
        return subprocess.run(["pgrep", "-x", "steam"], capture_output=True).returncode == 0
    except OSError as e:
        logger.debug(f"Could not query Steam process: {e}")
        return False


def shutdown_steam(timeout_seconds: int = 8) -> bool:
    """Asks Steam to shut down and waits until the process exits. Returns True if it stopped."""
    import time

    try:
        subprocess.run(["steam", "-shutdown"], capture_output=True)
    except OSError as e:
        logger.error(f"Could not request Steam shutdown: {e}")
        return False
    for _attempt in range(timeout_seconds):
        time.sleep(1)
        if not is_steam_running():
            logger.info("Steam shut down.")
            return True
    return not is_steam_running()
