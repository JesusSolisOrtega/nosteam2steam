"""Steam environment detection: active user profiles, paths, and Proton runtimes."""

import logging
import os
from pathlib import Path
import subprocess
import time
from typing import Any, Dict, List, Optional
import vdf

from nosteam2steam import ui
from nosteam2steam.i18n import _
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


_DETECTED_STEAM = get_steam_root()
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


def _get_config():
    try:
        import nosteam2steam.config as cfg

        return cfg
    except ImportError:
        return None


def get_steam_username(user_id: str) -> str:
    """Reads username alias from localconfig.vdf for a given user AccountID."""
    localconfig_path = os.path.join(STEAM_USERDATA_DIR, user_id, "config", "localconfig.vdf")
    if not os.path.exists(localconfig_path):
        logger.warning(f"File {localconfig_path} does not exist.")
        return user_id

    try:
        with open(localconfig_path, "r", encoding="utf-8") as f:
            localconfig = vdf.load(f)

        friends_section = localconfig.get("UserLocalConfigStore", {}).get("friends", {})
        user_info = friends_section.get(user_id, {})
        return str(user_info.get("name", user_id))
    except Exception as e:
        logger.error(f"Error reading localconfig.vdf: {e}")
        return user_id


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
    paths = getattr(_get_config(), "LOGINUSERS_PATHS", LOGINUSERS_PATHS)
    user = _resolve_user_from_loginusers(paths)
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


def get_localconfig_path(user_id: Optional[str] = None) -> Optional[str]:
    """Returns absolute path to localconfig.vdf for user."""
    config_dir = get_user_config_dir(user_id)
    if not config_dir:
        return None
    return os.path.join(config_dir, "localconfig.vdf")


from nosteam2steam.steam.compat import (  # noqa: E402
    get_latest_proton,
    get_latest_proton_ge,
    get_proton_version,
)

__all__ = [
    "STEAM_USERDATA_DIR",
    "SHORTCUTS_FILE",
    "CONFIG_VDF_PATH",
    "LOGINUSERS_PATH",
    "LOGINUSERS_PATHS",
    "PROTON_DIRS",
    "PROTON_GE_DIRS",
    "get_steam_username",
    "get_current_user",
    "get_shortcuts_path",
    "get_localconfig_path",
    "get_latest_proton",
    "get_latest_proton_ge",
    "get_proton_version",
    "is_steamdeck_gamemode",
    "ensure_steam_closed",
]


def is_steamdeck_gamemode() -> bool:
    """Detects whether running inside SteamOS Gamescope Game Mode session."""
    return (
        os.environ.get("XDG_CURRENT_DESKTOP", "").lower() == "gamescope"
        or os.environ.get("SteamGamepadUI") == "1"
    )


def ensure_steam_closed() -> bool:
    """
    Checks if Steam is running. In SteamOS Desktop Mode, modifying shortcuts.vdf
    while Steam is open often causes Steam to overwrite shortcuts with its in-memory state on exit.
    Prompts the user to close Steam gracefully if running in Desktop Mode.
    In Game Mode, shutdown is skipped to avoid killing the active session.
    """
    if is_steamdeck_gamemode():
        logger.info("Running in SteamOS Game Mode; skipping steam shutdown to preserve session.")
        return True

    try:
        res = subprocess.run(["pgrep", "-x", "steam"], capture_output=True, text=True)
        if res.returncode == 0:
            should_close = ui.ask_question(
                title=_("Steam is running"),
                text=_(
                    "Steam is currently running in the background.\n\n"
                    "To ensure new games are saved properly to shortcuts.vdf, Steam should be closed.\n\n"
                    "Do you want to close Steam now?"
                ),
                ok_label=_("Close Steam"),
                cancel_label=_("Continue anyway"),
                width=400,
            )
            if should_close:
                with ui.progress_dialog(title=_("Steam"), text=_("Closing Steam client gracefully...")):
                    subprocess.run(["steam", "-shutdown"])
                    for _attempt in range(8):
                        time.sleep(1)
                        if subprocess.run(["pgrep", "-x", "steam"], capture_output=True).returncode != 0:
                            break
                logger.info("Steam shutdown initiated.")
            else:
                logger.warning("User chose to keep Steam running while modifying shortcuts.")
        return True
    except Exception as e:
        logger.error(f"Error checking Steam process: {e}")
        return True
