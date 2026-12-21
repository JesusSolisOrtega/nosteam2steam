"""Game Backup Monitor (GBM) configuration parsing, normalization, and ID assignment."""

import logging
from pathlib import Path
import re
from typing import Any, Dict, Optional, Tuple
import uuid
import xml.etree.ElementTree as ET

from nosteam2steam.config import SCRIPT_DIR

logger = logging.getLogger(__name__)

_GBM_CONFIGS_CACHE: Optional[Dict[str, Any]] = None


def generate_config_id(game_name: str, config_save: Dict[str, Any]) -> str:
    """Generates deterministic UUIDv5 identifier for a game configuration."""
    unique_str = f"{game_name}_{config_save['meta_path']}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, unique_str))


def assign_os_code(when_conditions: Any) -> int:
    """Maps Ludusavi OS conditions to Game Backup Monitor integer OS codes."""
    if not isinstance(when_conditions, list):
        return 1
    systems = set()
    for condition in when_conditions:
        if isinstance(condition, dict) and "os" in condition:
            systems.add(condition["os"])

    mapping = {
        "windows": 1,
        "linux": 2,
        "mac": 3,
    }
    if systems:
        first_system = next(iter(systems))
        return mapping.get(first_system, 1)
    return 1


def get_process_name(game_data: Dict[str, Any]) -> str:
    """Returns executable stem name or unknown."""
    exe_path = game_data.get("exe_path", "")
    return Path(exe_path).stem if exe_path else "unknown"


def normalize_name(name: str) -> str:
    """Normalizes title string for insensitive alphanumeric matching."""
    return re.sub(r"[^\w]", "", name.lower())


def _parse_single_gbm_game(game: ET.Element) -> Optional[Tuple[str, Dict[str, Any]]]:
    name = game.findtext("Name")
    if not name:
        return None
    os_elem = game.findtext("OS")
    tags = [name for name in (tag.findtext("Name") for tag in game.findall("Tags/Tag")) if name]
    entry = {
        "original_name": name,
        "GBM_ID": game.findtext("ID") or "",
        "ProcessName": game.findtext("ProcessName") or "",
        "windows_path": game.findtext("Path") or "",
        "is_folder": (game.findtext("FolderSave") or "").lower() == "true",
        "Tags": tags,
        "OS": int(os_elem) if os_elem and os_elem.isdigit() else 1,
        "ExcludeList": game.findtext("ExcludeList") or "",
        "FileType": game.findtext("FileType") or "",
    }
    return normalize_name(name), entry


def load_gbm_configs(xml_path: Optional[str] = None) -> Dict[str, Any]:
    """Parses GBM official configurations XML file into normalized dictionary."""
    global _GBM_CONFIGS_CACHE
    target_path = Path(xml_path) if xml_path else SCRIPT_DIR / "GBM_Official.xml"
    if xml_path is None and _GBM_CONFIGS_CACHE is not None:
        return _GBM_CONFIGS_CACHE

    configs = {}
    try:
        tree = ET.parse(target_path)
        for game in tree.getroot().findall("Game"):
            res = _parse_single_gbm_game(game)
            if res:
                configs[res[0]] = res[1]
        if xml_path is None:
            _GBM_CONFIGS_CACHE = configs
    except Exception as e:
        logger.error(f"Error loading GBM_Official.xml: {e}")
    return configs


def search_config_gbm(
    game_name: str, gbm_configs: Optional[Dict[str, Any]] = None
) -> Optional[Dict[str, Any]]:
    """Searches GBM configuration via ManifestRepository SQLite index or normalized dictionary."""
    if gbm_configs is None:
        try:
            from nosteam2steam.identification.manifests import get_manifest_repository

            repo = get_manifest_repository()
            if repo.sqlite_db is not None:
                config = repo.get_gbm_config_by_name(game_name)
                if config is not None:
                    logger.debug(f"SQLite match found for GBM config: {game_name}")
                return config
        except Exception as e:
            logger.debug(f"ManifestRepository GBM search fallback: {e}")

    configs = gbm_configs if gbm_configs is not None else load_gbm_configs()
    original_clean_name = game_name.strip().lower()
    norm_name = normalize_name(game_name)

    for config in configs.values():
        original_name_config = config["original_name"].lower()
        config_name_norm = normalize_name(config["original_name"])

        if original_clean_name == original_name_config:
            logger.debug(f"Exact match found for: {game_name}")
            return config

        if norm_name == config_name_norm:
            logger.debug(f"Normalized match found for: {game_name}")
            return config

    logger.debug(f"No matches found for: {game_name}")
    return None
