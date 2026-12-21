"""Creation and packaging of game save backups into GBM-compliant archives."""

from fnmatch import fnmatch
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from nosteam2steam.backup.archive import (
    BuildResult,
    NothingToArchiveError,
    build_archive,
    verify_archive_integrity,
    xml_for_archive,
)
from nosteam2steam.backup.configs import (
    assign_os_code,
    generate_config_id,
    get_process_name,
    load_gbm_configs,
    normalize_name,
    search_config_gbm,
)
from nosteam2steam.backup.path_converter import PathConverter, transform_path_from_windows_to_proton
from nosteam2steam.backup.saveset import SaveSpec, is_registry_path, split_patterns
from nosteam2steam.backup.sync import SyncRecords, make_record
from nosteam2steam.config import get_backups_directory
from nosteam2steam.steam.environment import STEAM_COMPATDATA_DIR

logger = logging.getLogger(__name__)

__all__ = [
    "ExistingBackupError",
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
    "gbm_spec",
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
    logger.debug(f"Game {game_data.get('app_id_short')}: {len(filtered_paths)} existing save path(s)")

    return filtered_paths


def clean_source_paths(source_paths, exclude_list):
    """Filters out paths whose name matches a pattern of a GBM ``ExcludeList``."""
    patterns = split_patterns(exclude_list)
    if not patterns or not source_paths:
        return source_paths
    return [p for p in source_paths if not any(fnmatch(p.name.lower(), pat.lower()) for pat in patterns)]


def _record_gbm_history(game_name: str, config_id: str) -> None:
    try:
        from nosteam2steam.user_state import get_user_state_db

        get_user_state_db().record_id_association(game_name, "gbm_config", str(config_id))
    except Exception as e:
        logger.debug(f"Could not record gbm_config history for {game_name}: {e}")


def _prefix_dir_for(game_data: Optional[Dict[str, Any]]) -> Optional[Path]:
    """The Proton prefix (``.../pfx``) of a game, used for registry saves."""
    app_id = (game_data or {}).get("app_id_short")
    if not app_id:
        return None
    drive_c = PathConverter.get_proton_path(app_id)
    return drive_c.parent if drive_c else None


class ExistingBackupError(RuntimeError):
    """Raised instead of overwriting an intact archive while creating a "missing" backup.

    A game is only treated as having no backup when it is absent from the inventory. If an
    archive is nevertheless on disk (for example it was just synced from another device),
    writing the local save over it would discard the other device's progress.
    """

    def __init__(self, archive: Path):
        super().__init__(f"An intact backup already exists at {archive}")
        self.archive = archive


def _write_backup(spec: SaveSpec, archive: Path, metadata: Dict[str, Any]) -> BuildResult:
    # A damaged archive may be replaced: build_archive keeps it as the previous version.
    if archive.exists() and verify_archive_integrity(archive):
        raise ExistingBackupError(archive)
    return build_archive(spec, archive, xml_for_archive(metadata))


def create_backup_gbm(game_name, config_save, process_name, backup_root_dir, pfx_dir=None, game_data=None):
    """Creates a backup of one Ludusavi save location as a GBM-compatible 7z archive."""
    config_id = generate_config_id(game_name, config_save)
    folder_name = f"{game_name} [{config_id}]"
    backup_dir = Path(backup_root_dir) / folder_name
    archive = backup_dir / f"{folder_name}.7z"

    origin_path = Path(config_save["physical_path"])
    original_path = config_save.get("original_path") or config_save.get("meta_path", "")
    is_folder = origin_path.is_dir() and not is_registry_path(original_path)
    spec = SaveSpec.from_metadata(
        origin_path,
        folder_save=is_folder,
        original_path=original_path,
        pfx_dir=pfx_dir or (origin_path if is_registry_path(original_path) else None),
    )
    metadata = {
        "config_id": config_id,
        "game_name": game_name,
        "process_name": process_name,
        "original_path": original_path,
        "meta_path": config_save.get("meta_path", original_path),
        "is_folder": is_folder,
        "os_code": _os_code_for(config_save),
        "tags": ["Ludusavi"],
        "exe_path": (game_data or {}).get("exe_path"),
        "install_dir": (game_data or {}).get("install_dir"),
        "ExcludeList": "",
        "FileType": "",
    }
    result = _write_backup(spec, archive, metadata)
    _record_gbm_history(game_name, config_id)
    return {
        "backup_file": result.archive_path,
        "original_path": origin_path,
        "backup_path": backup_dir,
        "config_id": config_id,
        "local_hash": result.local_hash,
        "archive_hash": result.archive_hash,
    }


def _os_code_for(config_save: Dict[str, Any]) -> int:
    """GBM OS code of the save actually found (a Proton prefix save is a Windows save)."""
    system = str(config_save.get("system") or "")
    if system.startswith("windows"):
        return 1
    if system == "linux":
        return 2
    return assign_os_code(config_save.get("when", []))


def _resolve_alternative_proton_path(
    proton_path: Path, game_data: Optional[Dict[str, Any]], alternative_appids: Optional[List[str]]
) -> Path:
    if not alternative_appids or not game_data:
        return proton_path
    original_appid = str(game_data.get("app_id_short", ""))
    if not original_appid:
        return proton_path
    for alt_appid in alternative_appids:
        alternative_path = Path(str(proton_path).replace(original_appid, str(alt_appid)))
        if alternative_path.exists():
            if alternative_path.is_dir() and is_empty_folder(alternative_path):
                continue
            logger.debug(f"Alternative path found: {alternative_path}")
            return alternative_path
    return proton_path


def gbm_spec(gbm_config: Dict[str, Any], local_path: Path, pfx_dir: Optional[Path] = None) -> SaveSpec:
    """Save set described by a GBM configuration, resolved at ``local_path``."""
    return SaveSpec.from_metadata(
        local_path,
        folder_save=gbm_config.get("is_folder", False),
        file_type=gbm_config.get("FileType", ""),
        exclude_list=gbm_config.get("ExcludeList", ""),
        original_path=gbm_config.get("windows_path", ""),
        pfx_dir=pfx_dir,
    )


def create_backup_from_gbm(game_name, gbm_config, backup_root_dir, game_data=None, alternative_appids=None):
    """Creates a backup described by a Game Backup Monitor configuration."""
    try:
        raw_proton_path = transform_path_from_windows_to_proton(gbm_config["windows_path"], game_data, STEAM_COMPATDATA_DIR)
        proton_path = _resolve_alternative_proton_path(Path(raw_proton_path), game_data, alternative_appids)
        spec = gbm_spec(gbm_config, proton_path, _prefix_dir_for(game_data))

        name = gbm_config["original_name"]
        metadata = {
            **gbm_config,
            "config_id": gbm_config["GBM_ID"],
            "game_name": name,
            "process_name": gbm_config.get("ProcessName", ""),
            "original_path": gbm_config["windows_path"],
            "meta_path": gbm_config["windows_path"],
            "is_folder": bool(gbm_config.get("is_folder", False)),
            "os_code": gbm_config.get("OS", 1),
            "tags": gbm_config.get("Tags", []),
            "exe_path": (game_data or {}).get("exe_path"),
            "install_dir": (game_data or {}).get("install_dir"),
        }
        result = _write_backup(spec, Path(backup_root_dir) / name / f"{name}.7z", metadata)
        _record_gbm_history(game_name, gbm_config["GBM_ID"])
        return {
            "backup_file": result.archive_path,
            "original_path": proton_path,
            "config_id": gbm_config["GBM_ID"],
            "source": "GBM_Official",
            "local_hash": result.local_hash,
            "archive_hash": result.archive_hash,
        }
    except ExistingBackupError:
        raise
    except NothingToArchiveError as e:
        logger.warning(f"No save files for {game_name}: {e}")
        return None
    except Exception as e:
        logger.error(f"Error creating GBM backup for {game_name}: {e}")
        return None


def _store_record(record: Optional[SyncRecords], game_name: str, result: Dict[str, Any], source: str) -> None:
    if record is None:
        return
    archive = Path(result["backup_file"])
    record.setdefault(game_name, {})[str(archive)] = make_record(
        None, "local", archive, result.get("local_hash"), result.get("archive_hash"), source=source
    )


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

    if alternative_appids:
        logger.info(f"Backup created from alternative path: {result['backup_file']}")
    _store_record(record, game_name, result, "GBM_Official")
    logger.info(f"Backup created: {result['backup_file']}")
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
    """Verifies existing backup state and creates backup if absent from inventory.

    Raises :class:`ExistingBackupError` when the inventory is outdated and the archive that
    would be created already exists.
    """
    if game_name in inventory:
        logger.debug(f"Game {game_name} already in inventory")
        return False

    backups_path = get_backups_directory()
    game_data = _ensure_game_files(game_name, game_mapping.get(game_name))

    if _try_create_gbm_backup(game_name, game_data, backups_path, record, alternative_appids):
        return True

    if not game_data or not game_data.get("files"):
        logger.debug(f"Game {game_name} has no valid data")
        return False

    process_name = get_process_name(game_data)
    paths_with_info = get_valid_paths(game_data, alternative_appids)

    if not paths_with_info:
        logger.info(f"No save files found yet for {game_name}; nothing to back up")
        return False

    successes = 0
    pfx_dir = _prefix_dir_for(game_data)
    for config_save in paths_with_info:
        try:
            result = create_backup_gbm(
                game_name=game_name,
                config_save=config_save,
                process_name=process_name,
                backup_root_dir=backups_path,
                pfx_dir=pfx_dir,
                game_data=game_data,
            )
            _store_record(record, game_name, result, "Ludusavi")
            successes += 1
            logger.info(f"Backup created: {result['backup_file']} from {config_save['physical_path']}")
        except ExistingBackupError:
            raise
        except NothingToArchiveError as e:
            logger.info(f"Nothing to back up for {game_name}: {e}")
        except Exception as e:
            logger.error(f"Error in {game_name}: {str(e)}", exc_info=True)

    logger.info(f"► Game {game_name}: {successes}/{len(paths_with_info)} backups created")
    return successes > 0
