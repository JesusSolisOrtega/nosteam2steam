"""Inventory indexing and synchronization records for game save backups."""

from datetime import datetime
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from nosteam2steam.config import (
    INVENTORY_FILE,
    USER_STATE_DB_FILE,
    get_backups_directory,
)
from nosteam2steam.backup.archive import load_metadata_from_7z
from nosteam2steam.user_state import resolve_user_state_db

logger = logging.getLogger(__name__)


def load_games_mapping(db_or_path: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    """Loads game ID mapping dictionary from UserStateDatabase."""
    try:
        user_db = resolve_user_state_db(db_or_path, legacy_json_type="shortcuts")
        return user_db.get_steam_shortcuts()
    except Exception as e:
        logger.error(f"Error loading game mapping from user state: {e}")
        return None


def load_sync_record(db_or_path: Optional[Any] = None) -> Dict[str, Any]:
    """Loads synchronization audit record from UserStateDatabase."""
    try:
        user_db = resolve_user_state_db(db_or_path, legacy_json_type="sync")
        return user_db.get_sync_records()
    except Exception as e:
        logger.debug(f"Error loading sync records: {e}")
        return {}


def save_sync_record(record: Dict[str, Any], db_or_path: Optional[Any] = None) -> None:
    """Persists synchronization audit record to UserStateDatabase."""
    try:
        user_db = resolve_user_state_db(db_or_path, legacy_json_type="sync")
        user_db.save_sync_records(record)
    except Exception as e:
        logger.error(f"Error saving sync records: {e}")


def _resolve_target_mtime(file_path: Union[str, Path]) -> Optional[float]:
    p = Path(file_path)
    if p.exists():
        return p.stat().st_mtime
    if str(file_path) == str(INVENTORY_FILE):
        db_p = Path(USER_STATE_DB_FILE)
        if db_p.exists():
            return db_p.stat().st_mtime
    return None


def _has_newer_backup_archive(backups_path: Optional[Union[str, Path]], inv_mtime: float) -> bool:
    if not backups_path:
        return False
    bp = Path(backups_path)
    if not bp.exists():
        return False
    for sub in bp.iterdir():
        if sub.is_dir():
            for f in sub.glob("*.7z"):
                if f.stat().st_mtime > inv_mtime:
                    return True
    return False


def file_needs_update(
    file_path: Union[str, Path],
    backups_path: Optional[Union[str, Path]] = None,
    days_threshold: int = 7,
) -> bool:
    """Checks whether the file is missing, older than backup archives, or exceeds days threshold."""
    try:
        inv_mtime = _resolve_target_mtime(file_path)
        if inv_mtime is None:
            return True

        if _has_newer_backup_archive(backups_path, inv_mtime):
            return True

        modification_date = datetime.fromtimestamp(inv_mtime)
        current_date = datetime.now()
        days_diff = (current_date - modification_date).days
        return days_diff > days_threshold
    except FileNotFoundError:
        return True
    except Exception as e:
        logger.error(f"Error checking file age: {e}")
        return True


def get_files_date(path: Union[str, Path]) -> Optional[datetime]:
    """Returns the most recent modification timestamp of a file or directory tree."""
    p = Path(path)
    if not p.exists():
        return None

    if p.is_file():
        return datetime.fromtimestamp(p.stat().st_mtime)

    max_mtime: Optional[float] = None
    try:
        for root, _, _ in os.walk(p):
            with os.scandir(root) as it:
                for entry in it:
                    if entry.is_file(follow_symlinks=False):
                        mtime = entry.stat(follow_symlinks=False).st_mtime
                        if max_mtime is None or mtime > max_mtime:
                            max_mtime = mtime
    except OSError as e:
        logger.debug(f"Error reading timestamps in {path}: {e}")

    return datetime.fromtimestamp(max_mtime) if max_mtime is not None else None


def _load_inventory_cache(db_or_path: Optional[Any] = None) -> Dict[str, Dict[str, Any]]:
    existing_cache: Dict[str, Dict[str, Any]] = {}
    try:
        user_db = resolve_user_state_db(db_or_path, legacy_json_type="inventory")
        raw_inv = user_db.get_backup_inventory()
        for g_name, entries in raw_inv.items():
            for entry in entries:
                f_name = entry.get("folder")
                if f_name:
                    entry_copy = dict(entry)
                    entry_copy["game_name"] = g_name
                    existing_cache[f_name] = entry_copy
    except Exception as e:
        logger.debug(f"UserStateDatabase load cache fallback: {e}")
    return existing_cache


def _resolve_archive_metadata(
    file_7z: Path,
    folder_name: str,
    cached_folder: Optional[Dict[str, Any]],
    cached_files: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    file_stat = file_7z.stat()
    current_mtime = file_stat.st_mtime
    current_size = file_stat.st_size
    cached_file_meta = cached_files.get(file_7z.name)

    # Fast path: reuse cached metadata if mtime matches
    if cached_folder and cached_file_meta and "original_path" in cached_file_meta:
        try:
            cached_dt = datetime.fromisoformat(cached_file_meta["modification_date"])
            if abs(cached_dt.timestamp() - current_mtime) < 1.0:
                return {
                    "file": file_7z.name,
                    "metadata": {
                        "game_name": cached_folder.get("game_name", folder_name),
                        "original_path": cached_file_meta["original_path"],
                        "folder_save": cached_file_meta.get("folder_save", "true"),
                        "process_name": cached_folder.get("executable", ""),
                    },
                    "timestamp": current_mtime,
                    "size_bytes": cached_file_meta.get("size_bytes", current_size),
                    "has_registry": cached_file_meta.get(
                        "has_registry",
                        "<winreg" in str(cached_file_meta.get("original_path", "")).lower(),
                    ),
                }
        except (ValueError, KeyError):
            pass

    # Slow path: decompress and inspect manifest XML
    metadata = load_metadata_from_7z(file_7z)
    if metadata and "game_name" in metadata and "original_path" in metadata:
        return {
            "file": file_7z.name,
            "metadata": metadata,
            "timestamp": current_mtime,
            "size_bytes": current_size,
            "has_registry": "<winreg" in str(metadata.get("original_path", "")).lower(),
        }
    return None


def _build_game_entry(
    folder_name: str, backups_metadata: List[Dict[str, Any]]
) -> Tuple[str, Dict[str, Any]]:
    backups_metadata.sort(key=lambda x: x["timestamp"], reverse=True)
    game_name = backups_metadata[0]["metadata"]["game_name"]
    game_entry = {
        "folder": folder_name,
        "executable": backups_metadata[0]["metadata"].get("process_name", ""),
        "most_recent_7z_file": backups_metadata[0]["file"],
        "7z_files": {
            b["file"]: {
                "original_path": b["metadata"]["original_path"],
                "folder_save": b["metadata"].get("folder_save", "true"),
                "modification_date": datetime.fromtimestamp(b["timestamp"]).isoformat(),
                "size_bytes": b.get("size_bytes", 0),
                "has_registry": b.get("has_registry", False),
            }
            for b in backups_metadata
        },
    }
    return game_name, game_entry


def _scan_folder_for_game_entry(
    folder: Path, existing_cache: Dict[str, Any]
) -> Optional[Tuple[str, Dict[str, Any]]]:
    if not folder.is_dir():
        return None

    files_7z = [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() == ".7z"]
    if not files_7z:
        logger.warning(f"Warning: No .7z files found in {folder.name}")
        return None

    cached_folder_entry = existing_cache.get(folder.name)
    cached_files = cached_folder_entry.get("7z_files", {}) if cached_folder_entry else {}

    backups_metadata = []
    for file_7z in files_7z:
        item = _resolve_archive_metadata(file_7z, folder.name, cached_folder_entry, cached_files)
        if item:
            backups_metadata.append(item)

    if not backups_metadata:
        logger.warning(f"Warning: No valid metadata found in {folder.name}")
        return None

    return _build_game_entry(str(folder.name), backups_metadata)


def generate_games_inventory(
    backups_path: Optional[Union[str, Path]] = None,
    inventory_path: Optional[Union[str, Path]] = None,
    db_or_path: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """
    Scans the backups directory, extracts metadata from .7z archives,
    and updates the games inventory in UserStateDatabase with incremental caching.
    """
    inventory: Dict[str, Any] = {}
    if backups_path is None:
        backups_path = get_backups_directory()
    backups_path = Path(backups_path)
    backups_path.mkdir(parents=True, exist_ok=True)

    user_db = resolve_user_state_db(db_or_path or inventory_path, legacy_json_type="inventory")
    existing_cache = _load_inventory_cache(user_db)

    for folder in backups_path.iterdir():
        res = _scan_folder_for_game_entry(folder, existing_cache)
        if res:
            game_name, game_entry = res
            inventory.setdefault(game_name, []).append(game_entry)

    user_db.save_backup_inventory(inventory)
    logger.info("Inventory generated and saved to UserStateDatabase")
    return inventory


def load_games_backup_inventory(
    db_or_path: Optional[Any] = None,
    inventory_path: Optional[Union[str, Path]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Loads inventory from UserStateDatabase, generating it if absent or outdated.
    """
    backups_path = Path(get_backups_directory())
    backups_path.mkdir(parents=True, exist_ok=True)
    user_db = resolve_user_state_db(db_or_path or inventory_path, legacy_json_type="inventory")

    try:
        cached_db = user_db.get_backup_inventory()
        if cached_db and not file_needs_update(user_db.db_path, backups_path=backups_path):
            return cached_db

        logger.info("Inventory is absent or outdated. Generating inventory...")
        return generate_games_inventory(backups_path=backups_path, db_or_path=user_db)
    except Exception as e:
        logger.error(f"Error loading or generating inventory: {e}")
        return None
