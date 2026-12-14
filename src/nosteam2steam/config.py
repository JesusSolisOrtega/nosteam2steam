"""Application paths and static configuration.

Importing this module has no side effects: it computes paths but does not create
directories, copy legacy data or configure logging. The application entry point
calls :func:`ensure_data_dirs`, :func:`migrate_legacy_data_dir` and
:func:`configure_logging` once at start-up.
"""

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shutil
from typing import Optional

APP_DIR_NAME = "noSteam2Steam"
LEGACY_DIR_NAME = "noSteam2Steam_Data"
LEGACY_MIGRATION_MARKER = ".legacy_migrated"
LOG_FORMAT = "%(asctime)s - %(levelname)s - %(message)s"


def _xdg_data_dir() -> Path:
    xdg_data_home = os.getenv("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    return Path(xdg_data_home) / APP_DIR_NAME


def _legacy_data_dir() -> Path:
    return Path.home() / LEGACY_DIR_NAME


def get_nosteam2steam_dir() -> Path:
    """Returns the application data directory (``$XDG_DATA_HOME/noSteam2Steam``).

    Data from the legacy ``~/noSteam2Steam_Data`` directory is copied here once at
    start-up by :func:`migrate_legacy_data_dir`.
    """
    return _xdg_data_dir()


def _sync_legacy_dir_files(legacy_dir: Path, xdg_dir: Path) -> int:
    """Copies files missing in ``xdg_dir`` from ``legacy_dir``. Returns the number of entries copied."""
    copied = 0
    for item in legacy_dir.iterdir():
        target = xdg_dir / item.name
        if target.exists() or item.name == "indexes":
            continue
        try:
            if item.is_file():
                shutil.copy2(str(item), str(target))
                copied += 1
            elif item.is_dir():
                shutil.copytree(str(item), str(target))
                copied += 1
        except OSError as e:
            logging.getLogger(__name__).warning(f"Could not migrate legacy entry {item}: {e}")
    return copied


def migrate_legacy_data_dir() -> Optional[Path]:
    """One-shot migration of ``~/noSteam2Steam_Data`` into the XDG data directory.

    Runs at most once (a marker file is written into the XDG directory). Returns the
    XDG directory when a migration happened, ``None`` otherwise.
    """
    legacy_dir = _legacy_data_dir()
    xdg_dir = _xdg_data_dir()
    marker = xdg_dir / LEGACY_MIGRATION_MARKER
    if not legacy_dir.is_dir() or marker.exists():
        return None
    try:
        xdg_dir.mkdir(parents=True, exist_ok=True)
        _sync_legacy_dir_files(legacy_dir, xdg_dir)
        marker.write_text("1\n", encoding="utf-8")
        return xdg_dir
    except OSError as e:
        logging.getLogger(__name__).error(f"Legacy data migration failed: {e}")
        return None


# main modules files paths
SCRIPT_DIR = get_nosteam2steam_dir()
LOG_FILE = SCRIPT_DIR / "no_steam_to_steam.log"
TEMP_DIR = SCRIPT_DIR / "tmp"
SNAPSHOTS_DIR = SCRIPT_DIR / "snapshots"

logger = logging.getLogger(__name__)

# Database & Primary Persistent State
USER_STATE_DB_FILE = os.path.join(SCRIPT_DIR, "user_state.sqlite3")
INDEX_DIR = os.path.join(SCRIPT_DIR, "indexes")
MANIFEST_DB_FILE = os.path.join(INDEX_DIR, "manifest.sqlite3")
DEBUG_EXPORT_JSON = os.getenv("NOSTEAM2STEAM_DEBUG_JSON", "0").lower() in ("1", "true", "yes")

# Configuration Paths & Plaintext Settings
DEFAULT_SYNC_FOLDER = str(Path.home() / "Games")
SYNC_FOLDERS_FILE = os.path.join(SCRIPT_DIR, "sync_folders.txt")
LANGUAGE_FILE = os.path.join(SCRIPT_DIR, "language.txt")

# Legacy & Debug Export Paths (retained for backward compatibility and optional inspection)
INVENTORY_FILE = str(os.path.join(SCRIPT_DIR, "games_backups_inventory.json"))
STEAM_ID_MAPPING_FILE = str(os.path.join(SCRIPT_DIR, "steam_id_mapping.json"))
DEFAULT_GAMES_INFO_PATH = os.path.join(SCRIPT_DIR, "games.json")
UNMATCHED_CANDIDATES_FILE = os.path.join(SCRIPT_DIR, "unmatched_candidates.json")
SYNC_RECORD_FILE = str(SCRIPT_DIR / "sync_record.json")
ID_MAP_PATH = Path(STEAM_ID_MAPPING_FILE)

# Source Manifest Files & URLs
XML_FILE = os.path.join(SCRIPT_DIR, "GBM_Official.xml")
YAML_FILE = os.path.join(SCRIPT_DIR, "manifest.yaml")
XML_URL = "https://github.com/MikeMaximus/gbm-web/blob/gh-pages/GBM_Official.xml?raw=true"
YAML_URL = "https://raw.githubusercontent.com/mtkennerly/ludusavi-manifest/refs/heads/master/data/manifest.yaml"

# Saves related paths and Steam libraries (detected once in steam.environment)
from nosteam2steam.steam import environment as _steam_env  # noqa: E402

STEAM_ROOT = _steam_env.STEAM_ROOT
STEAMDECK_PATH = STEAM_ROOT / "steamapps/compatdata"
STEAM_USERDATA_DIR = _steam_env.STEAM_USERDATA_DIR
DEFAULT_BACKUPS_PATH = Path.home() / "Backups"
ALTERNATIVE_BACKUPS_PATH_FILE = SCRIPT_DIR / "alternative_backups_path.txt"
ROOT_PATH = STEAM_ROOT


def ensure_data_dirs() -> None:
    """Creates the application data directories (idempotent)."""
    for directory in (SCRIPT_DIR, TEMP_DIR, SNAPSHOTS_DIR):
        Path(directory).mkdir(parents=True, exist_ok=True)


_logging_configured = False


def configure_logging(level: int = logging.INFO, console: bool = True) -> None:
    """Installs the rotating file handler and console handler on the root logger (once)."""
    global _logging_configured
    if _logging_configured:
        return
    root = logging.getLogger()
    root.setLevel(level)
    formatter = logging.Formatter(LOG_FORMAT)
    try:
        Path(SCRIPT_DIR).mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(str(LOG_FILE), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except OSError as e:
        print(f"Warning: cannot write log file {LOG_FILE}: {e}")
    if console:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        root.addHandler(console_handler)
    _logging_configured = True


def get_backups_directory() -> Path:
    try:
        script_dir = SCRIPT_DIR.resolve()
        config_file = ALTERNATIVE_BACKUPS_PATH_FILE
        target_directory = DEFAULT_BACKUPS_PATH

        if config_file.exists():
            with open(config_file, "r", encoding="utf-8") as f:
                custom_path = f.read().strip()
                if custom_path:
                    custom_path_obj = Path(custom_path)
                    if custom_path_obj.is_absolute() and custom_path_obj.is_dir():
                        target_directory = custom_path_obj
                    else:
                        resolved_path = (script_dir / custom_path_obj).resolve()
                        if resolved_path.is_dir():
                            target_directory = resolved_path
                        else:
                            logger.warning(f"Configured path is not valid: {custom_path}")

        target_directory.mkdir(parents=True, exist_ok=True)
        return target_directory
    except Exception as e:
        logger.error(f"Error reading configuration: {e}")
        DEFAULT_BACKUPS_PATH.mkdir(parents=True, exist_ok=True)
        return DEFAULT_BACKUPS_PATH


# Identification heuristic constants and launcher paths
IGNORED_FILES = {
    "unitycrashhandler64",
    "unitycrashhandler32",
    "buildpotfile",
    "msgfmt",
    "._unitycrashhandler64",
    "jjs",
    "unpack200",
    "ssvagent",
    "java-rmi",
    "pack200",
    "jp2launcher",
    "unins000",
    "localization",
    "steam_workshop_upload",
    "savegametransfer",
    "msar-win64-shipping",
    "ue4prereqsetup_x64",
    "atlastool",
    "paktool",
    "scripttool",
    "cdbtool",
    "tmxtool",
    "dxwebsetup",
    "vcredist",
    "vcredist_x64",
    "vcredist_x86",
    "setup",
    "setup_x64",
    "setup_x86",
    "installscript",
    "installscript_x64",
    "installscript_x86",
    "quicksvf",
    "dotnetfx",
    "directxsetup",
    "eulas",
    "physx",
    "gameuxinstallhelper",
    "gfwlivesetup",
    "gfwlclient",
    "installutil",
    "patchinstaller",
    "registerdll",
    "uninstall",
    "bootstrapper",
    "launcher",
    "helper",
    "supporttool",
    "troubleshooter",
    "repairtool",
    "activation",
    "activationui",
    "configtool",
    "updater",
    "update",
    "patcher",
    "patch",
    "redistributable",
    "redistributables",
    "prerequisite",
    "prerequisites",
    "unins001",
    "unins002",
    "unins003",
    "unins004",
    "unins005",
    "unins006",
    "unins007",
    "unins008",
    "unins009",
    "unins010",
    "unins011",
    "unins012",
    "unins013",
    "unins014",
    "unins015",
    "unins016",
    "unins017",
    "unins018",
}

IGNORED_DIRS = {
    "heroic",
    "prefixes",
    "_commonredist",
    "_redist",
    "commonredist",
    "redist",
    "redistributables",
    "prerequisites",
    "support",
    "extras",
    "tools",
    "update",
    "patches",
    "patch",
    "installer",
    "installers",
    "setup",
    "nosteam2steam",
}

ASSET_DIRS = {
    "content",
    "paks",
    "audio",
    "sound",
    "sounds",
    "music",
    "textures",
    "videos",
    "movies",
    "localization",
    "languages",
    "locale",
    "shaders",
    "node_modules",
    "dosdevices",
    "drive_c",
    "dlc",
}

GENERIC_EXECUTABLE_STEMS = {
    "game",
    "main",
    "start",
    "play",
    "app",
    "client",
    "launch",
    "launcher",
    "run",
    "loader",
    "player",
    "binary",
    "shipping",
    "wrapper",
    "default",
}

HEROIC_PATHS = [
    os.path.join(Path.home(), ".config", "heroic", "config.json"),
    os.path.join(Path.home(), ".var", "app", "com.heroicgameslauncher.hgl", "config", "heroic", "config.json"),
    os.path.join(Path.home(), ".config", "heroic", "gamesConfig.json"),
    os.path.join(Path.home(), ".var", "app", "com.heroicgameslauncher.hgl", "config", "heroic", "gamesConfig.json"),
]

LUTRIS_CONFIG_PATHS = [
    os.path.join(Path.home(), ".config", "lutris", "lutris.conf"),
    os.path.join(Path.home(), ".var", "app", "net.lutris.Lutris", "config", "lutris", "lutris.conf"),
]

SERVICE_FILE = Path("~/.config/systemd/user/syncthingy.service").expanduser()

# Steam environment, Proton runtimes and SteamID helpers (re-exported for compatibility)
from nosteam2steam.steam.compat import get_latest_proton, get_latest_proton_ge, get_proton_version  # noqa: E402
from nosteam2steam.steam.environment import (  # noqa: E402
    CONFIG_VDF_PATH,
    LOGINUSERS_PATH,
    LOGINUSERS_PATHS,
    PROTON_DIRS,
    PROTON_GE_DIRS,
    SHORTCUTS_FILE,
    get_all_compatdata_dirs,
    get_current_user,
    get_shortcuts_path,
    get_steam_library_folders,
    get_steam_root,
    get_user_config_dir,
)
from nosteam2steam.steam.ids import (
    STEAMID64_BASE,
    accountid_to_steamid64,
    generate_app_id,
    generate_preliminary_id,
    generate_short_app_id,
    generate_shortcut_id,
    steamid64_to_accountid,
)

__all__ = [
    "SCRIPT_DIR",
    "ROOT_PATH",
    "STEAM_ROOT",
    "STEAMDECK_PATH",
    "STEAM_USERDATA_DIR",
    "DEFAULT_BACKUPS_PATH",
    "ALTERNATIVE_BACKUPS_PATH_FILE",
    "DEFAULT_SYNC_FOLDER",
    "SYNC_FOLDERS_FILE",
    "LANGUAGE_FILE",
    "SERVICE_FILE",
    "INDEX_DIR",
    "XML_FILE",
    "YAML_FILE",
    "XML_URL",
    "YAML_URL",
    "MANIFEST_DB_FILE",
    "USER_STATE_DB_FILE",
    "DEBUG_EXPORT_JSON",
    "ID_MAP_PATH",
    "STEAM_ID_MAPPING_FILE",
    "DEFAULT_GAMES_INFO_PATH",
    "INVENTORY_FILE",
    "SYNC_RECORD_FILE",
    "UNMATCHED_CANDIDATES_FILE",
    "IGNORED_FILES",
    "IGNORED_DIRS",
    "ASSET_DIRS",
    "GENERIC_EXECUTABLE_STEMS",
    "HEROIC_PATHS",
    "LUTRIS_CONFIG_PATHS",
    "get_nosteam2steam_dir",
    "ensure_data_dirs",
    "configure_logging",
    "migrate_legacy_data_dir",
    "TEMP_DIR",
    "SNAPSHOTS_DIR",
    "LOG_FILE",
    "get_backups_directory",
    "get_steam_root",
    "get_steam_library_folders",
    "get_all_compatdata_dirs",
    "get_current_user",
    "get_user_config_dir",
    "get_shortcuts_path",
    "get_proton_version",
    "get_latest_proton",
    "get_latest_proton_ge",
    "CONFIG_VDF_PATH",
    "LOGINUSERS_PATH",
    "LOGINUSERS_PATHS",
    "PROTON_DIRS",
    "PROTON_GE_DIRS",
    "SHORTCUTS_FILE",
    "STEAMID64_BASE",
    "accountid_to_steamid64",
    "steamid64_to_accountid",
    "generate_app_id",
    "generate_short_app_id",
    "generate_shortcut_id",
    "generate_preliminary_id",
]
