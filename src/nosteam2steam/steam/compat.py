"""Steam Proton compatibility configuration manager and runtime detector."""

import logging
import os
import re
from typing import Dict, List, Optional, Tuple
import vdf

from nosteam2steam.atomic import atomic_write
from nosteam2steam.steam.environment import CONFIG_VDF_PATH, PROTON_DIRS, PROTON_GE_DIRS

logger = logging.getLogger(__name__)


def set_proton_compat_tools(mapping: Dict[str, str]) -> None:
    """Updates Proton compatibility configuration for multiple games in a single file I/O pass."""
    if not mapping:
        return
    try:
        if not os.path.exists(CONFIG_VDF_PATH):
            logger.error(f"File {CONFIG_VDF_PATH} does not exist.")
            return

        with open(CONFIG_VDF_PATH, "r", encoding="utf-8") as f:
            config_data = vdf.load(f)

        install_cfg = config_data.setdefault("InstallConfigStore", {})
        software = install_cfg.setdefault("Software", {})
        valve = software.setdefault("Valve", {})
        steam = valve.setdefault("Steam", {})
        compat_mapping = steam.setdefault("CompatToolMapping", {})

        for short_appid, compat_tool in mapping.items():
            compat_mapping[str(short_appid)] = {
                "name": compat_tool,
                "config": "",
                "priority": "250",
            }

        with atomic_write(CONFIG_VDF_PATH, mode="w", encoding="utf-8", backup=True) as f:
            vdf.dump(config_data, f, pretty=True)

        logger.info(f"Proton configuration updated for {len(mapping)} games in config.vdf.")
    except Exception as e:
        logger.error(f"Error setting Proton tools in config.vdf: {e}")


def set_proton_compat_tool(short_appid: str, compat_tool: str) -> None:
    set_proton_compat_tools({short_appid: compat_tool})


def _unique_dirs(dir_list: List[str]) -> List[str]:
    seen = set()
    result = []
    for d in dir_list:
        if os.path.exists(d):
            real = os.path.realpath(d)
            if real not in seen:
                seen.add(real)
                result.append(d)
    return result


def _get_config():
    try:
        from nosteam2steam import config

        return config
    except ImportError:
        return None


def get_latest_proton_ge(get_path: bool = False) -> Optional[str]:
    """Detects latest GE-Proton installation using numerical major/minor version sort."""
    candidates: List[Tuple[Tuple[int, int], str]] = []
    cfg = _get_config()
    ge_dirs = getattr(cfg, "PROTON_GE_DIRS", PROTON_GE_DIRS)

    for proton_dir in _unique_dirs(ge_dirs):
        try:
            entries = os.listdir(proton_dir)
        except OSError as e:
            logger.debug(f"Could not list directory {proton_dir}: {e}")
            continue
        for dir_name in entries:
            if dir_name.startswith("GE-Proton"):
                match = re.search(r"GE-Proton(\d+)[-_](\d+)", dir_name)
                if match:
                    major, minor = int(match.group(1)), int(match.group(2))
                    path = os.path.join(proton_dir, dir_name) if get_path else dir_name
                    candidates.append(((major, minor), path))

    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    return None


def _collect_proton_search_dirs() -> List[str]:
    cfg = _get_config()
    default_dirs = getattr(cfg, "PROTON_DIRS", PROTON_DIRS)
    all_dirs = list(default_dirs)
    if default_dirs is PROTON_DIRS and cfg and hasattr(cfg, "get_steam_library_folders"):
        try:
            for lib in cfg.get_steam_library_folders():
                lib_common = str(lib / "steamapps" / "common")
                if lib_common not in all_dirs and os.path.exists(lib_common):
                    all_dirs.append(lib_common)
        except Exception:
            pass
    return _unique_dirs(all_dirs)


def _scan_proton_candidates(
    search_dirs: List[str], get_path: bool
) -> Tuple[Optional[str], List[Tuple[Tuple[int, ...], str]]]:
    candidates: List[Tuple[Tuple[int, ...], str]] = []
    experimental_tool: Optional[str] = None

    for proton_dir in search_dirs:
        try:
            entries = os.listdir(proton_dir)
        except OSError as e:
            logger.debug(f"Could not list directory {proton_dir}: {e}")
            continue

        for dir_name in entries:
            if dir_name in ("Proton Experimental", "Proton - Experimental"):
                if not experimental_tool:
                    experimental_tool = os.path.join(proton_dir, dir_name) if get_path else dir_name
            elif dir_name.startswith("Proton"):
                match = re.search(r"Proton(?:\s*-\s*|\s+)(\d+(?:\.\d+)?)", dir_name)
                if match:
                    ver_tuple = tuple(map(int, match.group(1).split(".")))
                    path = os.path.join(proton_dir, dir_name) if get_path else dir_name
                    candidates.append((ver_tuple, path))

    return experimental_tool, candidates


def get_latest_proton(get_path: bool = False) -> Optional[str]:
    """Detects latest official Valve Proton runtime, prioritizing Proton Experimental over numbered releases."""
    search_dirs = _collect_proton_search_dirs()
    experimental_tool, candidates = _scan_proton_candidates(search_dirs, get_path)

    if experimental_tool:
        return experimental_tool
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
    return None


def get_proton_version(get_path: bool = False) -> Optional[str]:
    """Finds best available Proton version, prioritizing GE-Proton over official releases."""
    version = get_latest_proton_ge(get_path)
    if not version:
        version = get_latest_proton(get_path)
    return version
