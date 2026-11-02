"""Creation and packaging of game save backups into GBM-compliant archives."""

from datetime import datetime
from fnmatch import fnmatch
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from nosteam2steam.config import STEAMDECK_PATH, get_backups_directory
from nosteam2steam.utils import compute_hash
from nosteam2steam.backup.path_converter import PathConverter, transform_path_from_windows_to_proton
from nosteam2steam.backup.archive import create_file_7z_gbm, process_filetype
from nosteam2steam.backup.configs import (
    assign_os_code,
    generate_config_id,
    get_process_name,
    load_gbm_configs,
    normalize_name,
    search_config_gbm,
)

logger = logging.getLogger(__name__)

__all__ = [
    "generate_config_id",
    "assign_os_code",
    "is_empty_folder",
    "filter_valid_paths",
    "get_valid_paths",
    "get_process_name",
    "normalize_name",
    "load_gbm_configs",
    "search_config_gbm",
    "clean_source_paths",
    "create_backup_gbm",
    "create_backup_from_gbm",
    "verify_and_create_missing_backup",
]


def is_empty_folder(dir_path):
    """Verifies whether a directory contains any files with early termination."""
    try:
        p = Path(dir_path)
        if not p.is_dir():
            return True
        for _root, _dirs, files in os.walk(p):
            if files:
                return False
        return True
    except Exception as e:
        logger.error(f"Could not verify directory {dir_path}: {e}")
        return True


def filter_valid_paths(processed_paths):
    """Filters out nonexistent or empty directory targets."""
    filtered_paths = []

    for path_info in processed_paths:
        path = path_info["physical_path"]

        if not path.exists():
            logger.debug(f"Filtered out - Path does not exist: {path}")
            continue

        if path.is_dir():
            if is_empty_folder(path):
                logger.debug(f"Filtered out - Empty directory: {path}")
                continue
            logger.debug(f"Valid - Directory with content: {path}")
        else:
            logger.debug(f"Valid - File: {path}")

        filtered_paths.append(path_info)

    return filtered_paths


def get_valid_paths(game_data, alternative_appids=None):
    """Extracts and validates save paths from game data using PathConverter."""
    if not game_data.get("files"):
        logger.debug(f"Game {game_data.get('app_id_short')} has no defined paths")
        return []

    if alternative_appids:
        processed_paths = PathConverter.search_saves_on_alternative_appids(game_data, alternative_appids)
    else:
        processed_paths = PathConverter.process_game_entry(game_data)

    logger.debug(f"Processed {len(processed_paths)} initial paths")
    filtered_paths = filter_valid_paths(processed_paths)
    logger.info(f"✓ Game {game_data.get('app_id_short')}: {len(filtered_paths)} valid paths")

    return filtered_paths


def clean_source_paths(source_paths, exclude_list):
    """Filters out files or directories matching patterns in exclude_list."""
    if not exclude_list or not source_paths:
        return source_paths

    exclude_patterns = exclude_list.split(":")
    filtered_paths = []

    for path in source_paths:
        if path.is_dir():
            included_files = []
            for item in path.rglob("*"):
                if item.is_file():
                    exclude = any(fnmatch(item.name, pattern) for pattern in exclude_patterns)
                    if not exclude:
                        included_files.append(item)

            if included_files:
                filtered_paths.append(path)
        else:
            exclude = any(fnmatch(path.name, pattern) for pattern in exclude_patterns)
            if not exclude:
                filtered_paths.append(path)

    return filtered_paths


def create_backup_gbm(game_name, config_save, process_name, backup_root_dir):
    """Creates a Ludusavi-based save backup archived in 7z format."""
    config_id = generate_config_id(game_name, config_save)
    folder_name = f"{game_name} [{config_id}]"
    file_name = f"{game_name} [{config_id}].7z"

    backup_dir = backup_root_dir / folder_name
    backup_dir.mkdir(parents=True, exist_ok=True)

    origin_path = config_save["physical_path"]
    source_paths = [origin_path]

    try:
        file_7z = create_file_7z_gbm(
            source_paths=source_paths,
            metadata={
                "config_id": config_id,
                "game_name": game_name,
                "process_name": process_name,
                "original_path": config_save["original_path"],
                "meta_path": config_save["meta_path"],
                "is_folder": origin_path.is_dir(),
                "os_code": assign_os_code(config_save.get("when", [])),
                "tags": ["Ludusavi"],
                "ExcludeList": "",
                "FileType": "",
            },
            target_dir=backup_dir,
            file_name=file_name,
        )

        try:
            from nosteam2steam.user_state import get_user_state_db

            get_user_state_db().record_id_association(game_name, "gbm_config", str(config_id))
        except Exception as e:
            logger.debug(f"Could not record gbm_config history for {game_name}: {e}")

        return {
            "backup_file": file_7z,
            "original_path": origin_path,
            "backup_path": backup_dir,
            "config_id": config_id,
        }
    except Exception as e:
        logger.error(f"Error in create_backup_gbm: {e}")
        raise


def _resolve_alternative_proton_path(
    proton_path: Path, game_data: Optional[Dict[str, Any]], alternative_appids: Optional[List[str]]
) -> Path:
    if not alternative_appids or not game_data:
        return proton_path
    original_appid = game_data.get("app_id_short", "")
    for alt_appid in alternative_appids:
        alternative_path = Path(str(proton_path).replace(original_appid, alt_appid))
        if alternative_path.exists():
            if alternative_path.is_dir() and is_empty_folder(alternative_path):
                continue
            logger.debug(f"Alternative path found: {alternative_path}")
            return alternative_path
    return proton_path


def _collect_gbm_source_paths(
    proton_path: Path, is_folder: bool, file_type: str, exclude_list: str
) -> Optional[List[Path]]:
    source_paths: List[Path] = []
    if is_folder:
        if proton_path.exists() and proton_path.is_dir():
            if is_empty_folder(proton_path):
                logger.warning(f"Empty directory: {proton_path}")
                return None
            source_paths = list(proton_path.glob("*"))
    else:
        if file_type:
            target_base = proton_path.parent if proton_path.is_file() else proton_path
            source_paths = process_filetype(target_base, file_type)
            if not source_paths:
                logger.warning(f"No files found matching FileType: {file_type}")
                return None
        elif proton_path.exists() and proton_path.is_file():
            source_paths = [proton_path]

    if source_paths and exclude_list:
        source_paths = clean_source_paths(source_paths, exclude_list)

    return source_paths if source_paths else None


def create_backup_from_gbm(game_name, gbm_config, backup_root_dir, game_data=None, alternative_appids=None):
    """Creates a GBM configuration-based backup archive."""
    try:
        raw_proton_path = transform_path_from_windows_to_proton(
            gbm_config["windows_path"], game_data, STEAMDECK_PATH
        )
        proton_path = _resolve_alternative_proton_path(raw_proton_path, game_data, alternative_appids)

        is_folder = gbm_config.get("is_folder", False)
        file_type = gbm_config.get("FileType", "")
        exclude_list = gbm_config.get("ExcludeList", "")

        source_paths = _collect_gbm_source_paths(proton_path, is_folder, file_type, exclude_list)
        if not source_paths:
            logger.warning(f"No valid files found for {game_name}")
            return None

        metadata = {
            **gbm_config,
            "config_id": gbm_config["GBM_ID"],
            "game_name": gbm_config["original_name"],
            "original_path": gbm_config["windows_path"],
            "meta_path": gbm_config["windows_path"],
            "is_folder": is_folder,
        }

        file_7z = create_file_7z_gbm(
            source_paths=source_paths,
            metadata=metadata,
            target_dir=backup_root_dir / gbm_config["original_name"],
            file_name=f"{gbm_config['original_name']}.7z",
        )

        try:
            from nosteam2steam.user_state import get_user_state_db

            get_user_state_db().record_id_association(game_name, "gbm_config", str(gbm_config["GBM_ID"]))
        except Exception as e:
            logger.debug(f"Could not record gbm_config history for {game_name}: {e}")

        return {
            "backup_file": file_7z,
            "original_path": proton_path,
            "config_id": gbm_config["GBM_ID"],
            "source": "GBM_Official",
        }
    except Exception as e:
        logger.error(f"Error creating GBM backup: {e}")
        return None


def _try_create_gbm_backup(
    game_name: str,
    game_data: Optional[Dict[str, Any]],
    backups_path: Path,
    record: Any,
    alternative_appids: Optional[List[str]],
) -> bool:
    gbm_config = game_data.get("gbm_config") if isinstance(game_data, dict) else None
    if not gbm_config:
        gbm_config = search_config_gbm(game_name)

    if not gbm_config:
        return False

    logger.info(f"✓ GBM configuration found for {game_name}")
    result = create_backup_from_gbm(game_name, gbm_config, backups_path, game_data, alternative_appids)
    if not result:
        return False

    if alternative_appids or not isinstance(record, dict):
        logger.info(f"Backup created from alternative path: {result['backup_file']}")
        return True

    record.setdefault(game_name, {})[str(result["backup_file"])] = {
        "last_sync": datetime.now().isoformat(),
        "updated_from": "local",
        "hash_backup": compute_hash(result["backup_file"]),
        "hash_local": compute_hash(result["original_path"]),
        "source": "GBM_Official",
    }
    logger.info(f"Backup creado: {result['backup_file']}")
    return True


def _ensure_game_files(game_name: str, game_data: Any) -> Any:
    """Ensures game metadata contains save file paths, querying manifest index on demand."""
    if isinstance(game_data, dict) and game_data.get("files"):
        return game_data
    try:
        from nosteam2steam.identification.manifests import get_manifest_repository

        repo = get_manifest_repository()
        meta = repo.get_by_name(game_name)
        if meta and meta.get("files"):
            if isinstance(game_data, dict):
                game_data["files"] = meta["files"]
                return game_data
            return {"files": meta["files"], "exe_path": ""}
    except Exception as e:
        logger.debug(f"Manifest repository fallback for '{game_name}' files: {e}")
    return game_data


def verify_and_create_missing_backup(
    game_name, game_mapping, inventory, record=None, alternative_appids=None
):
    """Verifies existing backup state and creates backup if absent from inventory."""
    if game_name in inventory:
        logger.debug(f"Game {game_name} already in inventory")
        return False

    backups_path = get_backups_directory()
    game_data = _ensure_game_files(game_name, game_mapping.get(game_name))

    if _try_create_gbm_backup(game_name, game_data, backups_path, record, alternative_appids):
        return True

    if not game_data or not game_data.get("files"):
        logger.debug(f"Juego {game_name} has no valid data")
        return False

    process_name = get_process_name(game_data)
    paths_with_info = get_valid_paths(game_data, alternative_appids)

    if not paths_with_info:
        logger.info(f"✗ Game {game_name}: No valid paths")
        return False

    successes = 0
    for config_save in paths_with_info:
        try:
            result = create_backup_gbm(
                game_name=game_name,
                config_save=config_save,
                process_name=process_name,
                backup_root_dir=backups_path,
            )
            if result:
                if not alternative_appids and isinstance(record, dict):
                    record.setdefault(game_name, {})[str(result["backup_file"])] = {
                        "last_sync": datetime.now().isoformat(),
                        "updated_from": "local",
                        "hash_backup": compute_hash(result["backup_file"]),
                        "hash_local": compute_hash(config_save["physical_path"]),
                        "source": "Ludusavi",
                    }
                successes += 1
                logger.info(f"Backup created: {result['backup_file']} from {config_save['physical_path']}")
        except Exception as e:
            logger.error(f"Error in {game_name}: {str(e)}", exc_info=True)

    logger.info(f"► Game {game_name}: {successes}/{len(paths_with_info)} backups created")
    return successes > 0
