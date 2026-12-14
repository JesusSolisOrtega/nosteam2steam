import logging
import os
import sys
from pathlib import Path
from logging.handlers import RotatingFileHandler


def _sync_legacy_dir_files(legacy_dir: Path, xdg_dir: Path) -> None:
    """Safely synchronizes missing files from legacy directory to XDG directory."""
    try:
        import shutil

        for item in legacy_dir.iterdir():
            target = xdg_dir / item.name
            if not target.exists():
                if item.is_file():
                    shutil.copy2(str(item), str(target))
                elif item.is_dir() and item.name != "indexes":
                    shutil.copytree(str(item), str(target))
    except Exception:
        pass


def get_nosteam2steam_dir() -> Path:
    """
    Returns the application data directory following the XDG Base Directory specification.
    If a legacy directory (~/noSteam2Steam_Data) exists, it is migrated to preserve existing configuration.
    """
    legacy_dir = Path.home() / "noSteam2Steam_Data"
    xdg_data_home = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share"))
    xdg_dir = xdg_data_home / "noSteam2Steam"

    if legacy_dir.exists() and not xdg_dir.exists():
        try:
            xdg_dir.parent.mkdir(parents=True, exist_ok=True)
            import shutil

            shutil.copytree(str(legacy_dir), str(xdg_dir))
            return xdg_dir
        except Exception:
            return legacy_dir

    if xdg_dir.exists():
        if legacy_dir.exists():
            _sync_legacy_dir_files(legacy_dir, xdg_dir)
        return xdg_dir

    if legacy_dir.exists():
        return legacy_dir

    xdg_dir.mkdir(parents=True, exist_ok=True)
    return xdg_dir


def get_resource_path(relative_path: str) -> str:
    """Resolves path to static resources, supporting standalone PyInstaller bundles and source trees."""
    base_path = getattr(sys, "_MEIPASS", None)
    if base_path:
        target = os.path.join(base_path, relative_path)
        if os.path.exists(target):
            return target
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    in_pkg = os.path.join(pkg_dir, relative_path)
    if os.path.exists(in_pkg):
        return in_pkg
    src_dir = os.path.dirname(pkg_dir)
    in_src = os.path.join(src_dir, relative_path)
    if os.path.exists(in_src):
        return in_src
    repo_dir = os.path.dirname(src_dir)
    in_repo = os.path.join(repo_dir, relative_path)
    if os.path.exists(in_repo):
        return in_repo
    return in_repo


# main modules files paths
SCRIPT_DIR = get_nosteam2steam_dir()

log_file = SCRIPT_DIR / "no_steam_to_steam.log"
file_handler = RotatingFileHandler(str(log_file), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
file_handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))

console_handler = logging.StreamHandler()
console_handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))

logging.basicConfig(level=logging.INFO, handlers=[file_handler, console_handler])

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

# Saves related paths and Steam libraries
from nosteam2steam.steam.environment import get_steam_root

STEAM_ROOT = get_steam_root()
STEAMDECK_PATH = STEAM_ROOT / "steamapps/compatdata"
STEAM_USERDATA_DIR = (
    str(STEAM_ROOT / "userdata")
    if (STEAM_ROOT / "userdata").exists()
    else os.path.expanduser("~/.local/share/Steam/userdata")
)
DEFAULT_BACKUPS_PATH = Path.home() / "Backups"
ALTERNATIVE_BACKUPS_PATH_FILE = SCRIPT_DIR / "alternative_backups_path.txt"
ROOT_PATH = STEAM_ROOT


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
    os.path.join(os.getenv("APPDATA", ""), "heroic", "gamesConfig.json"),
    os.path.join(Path.home(), "Library", "Application Support", "heroic", "gamesConfig.json"),
]

LUTRIS_CONFIG_PATHS = [
    os.path.join(Path.home(), ".config", "lutris", "lutris.conf"),
    os.path.join(Path.home(), ".var", "app", "net.lutris.Lutris", "config", "lutris", "lutris.conf"),
]

GOG_PATHS = [
    os.path.join(os.getenv("PROGRAMFILES", ""), "GOG Galaxy", "Games"),
    os.path.join(os.getenv("LOCALAPPDATA", ""), "GOG.com", "Galaxy", "Configuration", "config.json"),
]

SERVICE_FILE = Path("~/.config/systemd/user/syncthingy.service").expanduser()

# SteamID generation and calculations (re-exported for compatibility)
from nosteam2steam.steam.ids import (
    STEAMID64_BASE,
    accountid_to_steamid64,
    generate_app_id,
    generate_preliminary_id,
    generate_short_app_id,
    generate_shortcut_id,
    steamid64_to_accountid,
)

# Steam environment and runtime detection (re-exported for compatibility)
from nosteam2steam.steam.environment import (
    CONFIG_VDF_PATH,
    LOGINUSERS_PATH,
    LOGINUSERS_PATHS,
    PROTON_DIRS,
    PROTON_GE_DIRS,
    SHORTCUTS_FILE,
    get_all_compatdata_dirs,
    get_current_user,
    get_latest_proton,
    get_latest_proton_ge,
    get_localconfig_path,
    get_proton_version,
    get_shortcuts_path,
    get_steam_library_folders,
    get_steam_root,
    get_steam_username,
    get_user_config_dir,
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
    "GOG_PATHS",
    "get_nosteam2steam_dir",
    "get_resource_path",
    "get_backups_directory",
    "get_steam_root",
    "get_steam_library_folders",
    "get_all_compatdata_dirs",
    "get_current_user",
    "get_steam_username",
    "get_user_config_dir",
    "get_shortcuts_path",
    "get_localconfig_path",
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
