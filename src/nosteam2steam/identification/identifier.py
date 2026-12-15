"""Game identification orchestration module."""

import logging
import time
from typing import Any, Dict, Optional, Union

from nosteam2steam.config import (
    DEFAULT_SYNC_FOLDER,
    XML_FILE,
    YAML_FILE,
)
from nosteam2steam.identification.manifests import (
    ManifestRepository,
    get_manifest_repository,
    verify_and_download_files,
)
from nosteam2steam.identification.matcher import GameMatcher
from nosteam2steam.identification.scanner import get_sync_folders

logger = logging.getLogger(__name__)


def associate_exes_with_ids(
    sync_folder: str = DEFAULT_SYNC_FOLDER,
    xml_file: str = XML_FILE,
    yaml_file: str = YAML_FILE,
    indexes: Optional[Union[Dict[str, Any], ManifestRepository]] = None,
    max_depth: int = 7,
) -> Dict[str, Dict]:
    matcher = GameMatcher(sync_folder, xml_file, yaml_file, indexes, max_depth)
    return matcher.associate_exes_with_ids()


def run_identification() -> Dict[str, Any]:
    verify_and_download_files()
    repo = get_manifest_repository()
    sync_folders = get_sync_folders()
    max_depth = 8

    all_matches: Dict[str, Any] = {}
    for folder in sync_folders:
        logger.info(f"\nProcessing folder: {folder}")
        matches = associate_exes_with_ids(folder, indexes=repo, max_depth=max_depth)
        merge_matches(all_matches, matches, folder)

    return all_matches


def merge_matches(all_matches: Dict[str, Any], matches: Dict[str, Any], sync_folder: str) -> None:
    """Merges matches of one sync folder, keeping games whose folder names collide.

    Games are keyed by their folder name; two different games named e.g. ``Game`` in two
    sync folders would otherwise overwrite each other. The later one is keyed
    ``"<name> (<sync folder>)"`` instead.
    """
    for key, data in matches.items():
        existing = all_matches.get(key)
        if existing is None or existing.get("exe_path") == data.get("exe_path"):
            all_matches[key] = data
            continue
        unique_key = f"{key} ({sync_folder})"
        logger.info(f"Folder name '{key}' found in several sync folders; storing {data.get('exe_path')} as '{unique_key}'")
        all_matches[unique_key] = data


def _enrich_user_selected_entry(game_info: Dict[str, Any], entry: Dict[str, Any]) -> None:
    if "files" not in game_info:
        game_info["files"] = entry.get("files", {})
    if "gbm_config" not in game_info and entry.get("gbm_config"):
        game_info["gbm_config"] = entry.get("gbm_config")


def add_files_to_user_selected(games_data: dict, matcher: Optional[GameMatcher] = None) -> dict:
    repo: Optional[ManifestRepository] = matcher.indexes if matcher is not None else None
    if repo is None:
        try:
            repo = get_manifest_repository()
        except Exception:
            repo = None

    for game_name, game_info in games_data.items():
        if not game_info.get("user_selected"):
            continue
        target_name = (game_info.get("name") or game_name).lower()
        entry = repo.get_by_name(target_name) if repo is not None else None
        if isinstance(entry, dict):
            _enrich_user_selected_entry(game_info, entry)

    return games_data


def main() -> None:
    start_time = time.perf_counter()
    logger.info("Starting Game identification process...")
    matches = run_identification()

    logger.info("\nResults:")
    for folder, data in matches.items():
        logger.info(f"\nFolder: {folder}")
        logger.info(f"  EXE found: {data['exe_path']}")
        logger.info(f"  Game: {data['game_name']}")
        if data.get("steam_id"):
            logger.info(f"  SteamID: {data['steam_id']}")
        if data.get("lutris_id"):
            logger.info(f"  LutrisID: {data['lutris_id']}")
        if data.get("gog_id"):
            logger.info(f"  GOGID: {data['gog_id']}")

    elapsed = time.perf_counter() - start_time
    if elapsed > 60:
        minutes = int(elapsed // 60)
        seconds = elapsed % 60
        time_str = f"{minutes} minutes and {seconds:.2f} seconds"
    else:
        time_str = f"{elapsed:.2f} seconds"

    logger.info(f"\nFinished. Total time: {time_str}")


__all__ = [
    "GameMatcher",
    "associate_exes_with_ids",
    "run_identification",
    "merge_matches",
    "add_files_to_user_selected",
    "main",
]

if __name__ == "__main__":
    main()
