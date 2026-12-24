"""Inventory indexing and synchronization records for game save backups."""

from datetime import datetime
import hashlib
import logging
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Tuple, Union, cast

from nosteam2steam.backup.archive import is_sync_conflict_copy
from nosteam2steam.backup.metadata import load_metadata_from_7z
from nosteam2steam.backup.sync import SyncRecords
from nosteam2steam.config import get_backups_directory
from nosteam2steam.user_state import UserStateDatabase, user_db

logger = logging.getLogger(__name__)


def load_games_mapping(db: Optional[UserStateDatabase] = None) -> Optional[Dict[str, Any]]:
    """Loads game ID mapping dictionary from UserStateDatabase."""
    try:
        return user_db(db).get_steam_shortcuts()
    except Exception as e:
        logger.error(f"Error loading game mapping from user state: {e}")
        return None


def load_sync_record(db: Optional[UserStateDatabase] = None) -> SyncRecords:
    """Loads synchronization audit record from UserStateDatabase."""
    try:
        return cast(SyncRecords, user_db(db).get_sync_records())
    except Exception as e:
        logger.debug(f"Error loading sync records: {e}")
        return {}


def save_sync_record(record: SyncRecords, db: Optional[UserStateDatabase] = None) -> None:
    """Persists synchronization audit record to UserStateDatabase."""
    try:
        user_db(db).save_sync_records(cast(Dict[str, Dict[str, Any]], record))
    except Exception as e:
        logger.error(f"Error saving sync records: {e}")


INVENTORY_MAX_AGE_SECONDS = 7 * 24 * 3600


def _archive_files(folder: Path) -> List[Path]:
    return [
        f
        for f in folder.iterdir()
        if f.is_file() and f.suffix.lower() == ".7z" and not is_sync_conflict_copy(f)
    ]


def find_sync_conflict_copies(backups_path: Union[str, Path]) -> List[Path]:
    """Syncthing conflict copies of archives in ``backups_path`` (they are never used as backups)."""
    root = Path(backups_path)
    found: List[Path] = []
    if not root.is_dir():
        return found
    for folder in sorted(d for d in root.iterdir() if d.is_dir()):
        try:
            found.extend(
                sorted(f for f in folder.iterdir() if f.is_file() and is_sync_conflict_copy(f))
            )
        except OSError as e:
            logger.debug(f"Could not list {folder}: {e}")
    return found


def backups_fingerprint(backups_path: Union[str, Path]) -> str:
    """Fingerprint of the archives in ``backups_path`` (names, sizes, mtimes; no file is read).

    The inventory is valid only for the folder state it was built from. Comparing this
    fingerprint, rather than timestamps, also notices archives that arrive from another
    device: Syncthing keeps the original modification time, which can be older than the
    last inventory.
    """
    root = Path(backups_path)
    digest = hashlib.blake2b(digest_size=16)
    digest.update(str(root.resolve()).encode("utf-8", "surrogateescape"))
    if root.is_dir():
        for folder in sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: d.name):
            try:
                archives = sorted(_archive_files(folder), key=lambda f: f.name)
            except OSError:
                continue
            for archive in archives:
                try:
                    st = archive.stat()
                except OSError:
                    continue
                line = f"\n{folder.name}/{archive.name}\0{st.st_size}\0{st.st_mtime_ns}"
                digest.update(line.encode("utf-8", "surrogateescape"))
    return digest.hexdigest()


def inventory_is_current(database: UserStateDatabase, backups_path: Union[str, Path]) -> bool:
    """True when the stored inventory describes the current backups folder and is recent."""
    fingerprint, generated_at = database.get_inventory_state()
    if not fingerprint or generated_at is None:
        return False
    if not 0 <= time.time() - generated_at <= INVENTORY_MAX_AGE_SECONDS:
        return False
    return fingerprint == backups_fingerprint(backups_path)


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


def _load_inventory_cache(db: Optional[UserStateDatabase] = None) -> Dict[str, Dict[str, Any]]:
    existing_cache: Dict[str, Dict[str, Any]] = {}
    try:
        raw_inv = user_db(db).get_backup_inventory()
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

    # Fast path: reuse cached metadata if mtime matches (entries cached before FileType/
    # ExcludeList were stored are re-read once)
    if (
        cached_folder
        and cached_file_meta
        and "original_path" in cached_file_meta
        and "FileType" in cached_file_meta
        and "config_id" in cached_file_meta
    ):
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
                        "FileType": cached_file_meta.get("FileType", ""),
                        "ExcludeList": cached_file_meta.get("ExcludeList", ""),
                        "config_id": cached_file_meta.get("config_id", ""),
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
                "FileType": b["metadata"].get("FileType", ""),
                "ExcludeList": b["metadata"].get("ExcludeList", ""),
                "config_id": b["metadata"].get("config_id", ""),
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

    files_7z = _archive_files(folder)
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
    db: Optional[UserStateDatabase] = None,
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

    database = user_db(db)
    # Taken before scanning: an archive that changes during the scan makes the next check fail.
    fingerprint = backups_fingerprint(backups_path)
    existing_cache = _load_inventory_cache(database)

    for folder in backups_path.iterdir():
        res = _scan_folder_for_game_entry(folder, existing_cache)
        if res:
            game_name, game_entry = res
            inventory.setdefault(game_name, []).append(game_entry)

    database.save_backup_inventory(inventory, fingerprint=fingerprint)
    logger.info("Inventory generated and saved to UserStateDatabase")
    return inventory


def find_inventory_name(
    game_name: str,
    game_data: Optional[Dict[str, Any]],
    inventory: Dict[str, Any],
    db: Optional[UserStateDatabase] = None,
) -> Optional[str]:
    """The inventory name of a game's backups, or None when it has none.

    The inventory is keyed by the game name stored in each archive. GBM archives carry
    GBM's name for the game, which can differ from the name the game is registered under
    (Lutris' "Baldur's Gate 3", GBM's "Baldur's Gate III"), and a game can be renamed
    after its first backup. Such archives are found by their configuration ID (GBM's ID,
    or the one NoSteam2Steam generated): the game's GBM configuration and every ID
    recorded for it in ``game_id_history``. Names are not compared loosely: a game would
    be synchronized with another game's backup.
    """
    if game_name in inventory:
        return game_name
    ids = set()
    gbm_config = (game_data or {}).get("gbm_config")
    if isinstance(gbm_config, dict) and gbm_config.get("GBM_ID"):
        ids.add(str(gbm_config["GBM_ID"]))
    try:
        database = user_db(db)
        for target in {str((game_data or {}).get("install_dir") or ""), game_name} - {""}:
            ids.update(database.get_all_known_ids(target, id_type="gbm_config"))
    except Exception as e:
        logger.debug(f"Could not read the configuration IDs recorded for {game_name}: {e}")
    if not ids:
        return None
    for name, entries in inventory.items():
        for entry in entries:
            if any(meta.get("config_id") in ids for meta in entry.get("7z_files", {}).values()):
                logger.info(f"Backups of {game_name} are stored as {name}")
                return str(name)
    return None


def load_games_backup_inventory(
    db: Optional[UserStateDatabase] = None,
) -> Optional[Dict[str, Any]]:
    """
    Loads inventory from UserStateDatabase, generating it if absent or outdated.
    """
    backups_path = Path(get_backups_directory())
    backups_path.mkdir(parents=True, exist_ok=True)
    database = user_db(db)

    try:
        cached_db = database.get_backup_inventory()
        if cached_db and inventory_is_current(database, backups_path):
            return cached_db

        logger.info("Inventory is absent or outdated. Generating inventory...")
        return generate_games_inventory(backups_path=backups_path, db=database)
    except Exception as e:
        logger.error(f"Error loading or generating inventory: {e}")
        return None
