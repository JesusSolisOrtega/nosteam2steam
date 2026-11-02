"""Game save restoration and synchronization orchestrator."""

from datetime import datetime
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from nosteam2steam.config import DEFAULT_BACKUPS_PATH
from nosteam2steam.utils import compute_hash
from nosteam2steam.backup.archive import (
    copy_saves,
    extract_archive,
    load_metadata_from_7z,
    update_archive,
    update_backup,
)
from nosteam2steam.backup.inventory import (
    file_needs_update,
    generate_games_inventory,
    get_files_date,
    load_games_backup_inventory,
    load_sync_record,
    save_sync_record,
)
from nosteam2steam.backup.conflict import (
    SaveConflictContext,
    show_backup_selection_dialog,
    show_sync_conflict_dialog,
)

logger = logging.getLogger(__name__)


def _collect_all_game_backups(
    game_name: str, inventory: Dict[str, Any], backups_path: Path
) -> List[Dict[str, Any]]:
    all_backups: List[Dict[str, Any]] = []
    for entry in inventory.get(game_name, []):
        folder = entry["folder"]
        folder_path = backups_path / folder
        if not folder_path.exists():
            logger.warning(f"Warning: Folder {folder} does not exist.")
            continue

        for file, metadata in entry["7z_files"].items():
            file_path = folder_path / file
            if file_path.exists():
                all_backups.append(
                    {
                        "file": file_path,
                        "str_path": str(file_path),
                        "folder": folder,
                        "original_path": metadata["original_path"],
                        "modification_date": metadata["modification_date"],
                        "timestamp": datetime.fromisoformat(metadata["modification_date"]).timestamp(),
                        "size_bytes": metadata.get("size_bytes", file_path.stat().st_size if file_path.exists() else 0),
                        "has_registry": metadata.get("has_registry", False),
                    }
                )
    return all_backups


def _resolve_duplicate_backup_choice(
    game_name: str, backups: List[Dict[str, Any]], record: Dict[str, Any]
) -> Optional[Path]:
    if len(backups) == 1:
        return backups[0]["file"]

    record_backups = [b for b in backups if game_name in record and str(b["str_path"]) in record[game_name]]
    if record_backups:
        recorded_sorted = sorted(record_backups, key=lambda x: x["timestamp"], reverse=True)
        logger.info(f"Automatic selection: {recorded_sorted[0]['file'].name} (already registered)")
        return recorded_sorted[0]["file"]

    backups_sorted = sorted(backups, key=lambda x: x["timestamp"], reverse=True)
    for i, backup in enumerate(backups_sorted):
        backup["most_recent"] = i == 0

    selected_idx = show_backup_selection_dialog(backups_sorted)
    if selected_idx == -1:
        return None
    return backups_sorted[selected_idx]["file"]


def find_backups(
    game_name: str,
    inventory: Dict[str, Any],
    record: Dict[str, Any],
    backups_path: Union[str, Path] = DEFAULT_BACKUPS_PATH,
) -> Optional[List[Path]]:
    """
    Locates available .7z backups for a game from inventory, resolving duplicates
    either automatically via synchronization record or via user dialog.
    """
    if game_name not in inventory:
        logger.info(f"No backups found for {game_name} in inventory.")
        return None

    all_backups = _collect_all_game_backups(game_name, inventory, Path(backups_path))
    if not all_backups:
        logger.info(f"No valid .7z files found for {game_name}")
        return None

    if len(all_backups) == 1:
        return [all_backups[0]["file"]]

    backups_by_path: Dict[str, List[Dict[str, Any]]] = {}
    for backup in all_backups:
        backups_by_path.setdefault(backup["original_path"], []).append(backup)

    chosen_backups = []
    for path, backups in backups_by_path.items():
        chosen = _resolve_duplicate_backup_choice(game_name, backups, record)
        if chosen is None:
            return None
        chosen_backups.append(chosen)

    return chosen_backups


def _is_state_unchanged(
    backup_record: Dict[str, Any],
    hash_backup: Optional[str],
    hash_local: Optional[str],
    backup_date: datetime,
    steamdeck_date: datetime,
) -> bool:
    if not backup_record.get("last_sync"):
        return False
    try:
        last_sync = datetime.fromisoformat(backup_record["last_sync"])
        return (
            hash_backup == backup_record.get("hash_backup")
            and hash_local == backup_record.get("hash_local")
            and backup_date <= last_sync
            and steamdeck_date <= last_sync
        )
    except (ValueError, KeyError):
        return False


def _apply_sync_action(
    action: str,
    paths: Tuple[Path, Path, bool],
    metadata: Dict[str, Any],
    hashes: Tuple[Optional[str], Optional[str]],
) -> Tuple[bool, Optional[str], Optional[str]]:
    game_backup_path, steamdeck_path, is_folder = paths
    hash_backup, hash_local = hashes
    if action == "backup":
        logger.info("Restoring backup...")
        res = extract_archive(game_backup_path, steamdeck_path, is_folder)
        return res, hash_backup, compute_hash(steamdeck_path)
    if action == "local":
        logger.info("Updating backup...")
        res = update_archive(game_backup_path, steamdeck_path, metadata)
        return res, compute_hash(game_backup_path), hash_local
    return False, None, None


def _record_sync_event(
    game_record: Dict[str, Any],
    backup_key: str,
    action: str,
    game_backup_path: Path,
    hashes: Tuple[Optional[str], Optional[str]],
) -> None:
    new_backup_hash, new_local_hash = hashes
    history = list(game_record.get(backup_key, {}).get("history", []))
    history.append({
        "timestamp": datetime.now().isoformat(),
        "action": action,
        "hash_backup": new_backup_hash,
        "hash_local": new_local_hash,
    })
    game_record[backup_key] = {
        "last_sync": datetime.now().isoformat(),
        "updated_from": action,
        "hash_backup": new_backup_hash,
        "hash_local": new_local_hash,
        "has_rollback": action == "local" or Path(f"{game_backup_path}.bak").exists(),
        "history": history[-10:],
    }


def sync_game(game_name, game_backup_path, steamdeck_path, record, metadata):
    """
    Synchronizes save data between local Proton prefix and backup repository,
    detecting hash/timestamp modifications and requesting user guidance upon conflict.
    """
    is_folder = metadata.get("folder_save", "").lower() != "false"
    backup_date = get_files_date(game_backup_path)
    steamdeck_date = get_files_date(steamdeck_path)
    backup_key = str(game_backup_path)

    if not backup_date and not steamdeck_date:
        logger.info(f"No save files in {game_backup_path} or {steamdeck_path}.")
        return False

    hash_backup = compute_hash(game_backup_path) if backup_date else None
    hash_local = compute_hash(steamdeck_path) if steamdeck_date else None

    if not steamdeck_date:
        logger.info("Restoring backup to Steam Deck...")
        result = extract_archive(game_backup_path, steamdeck_path, is_folder)
        record.setdefault(game_name, {})[backup_key] = {
            "last_sync": datetime.now().isoformat(),
            "updated_from": "backup",
            "hash_backup": hash_backup,
            "hash_local": compute_hash(steamdeck_path),
        }
        return result

    if not backup_date:
        logger.warning(f"Warning: Local save without backup for {game_name}.")
        return False

    game_record = record.setdefault(game_name, {})
    backup_record = game_record.get(backup_key, {})

    if _is_state_unchanged(backup_record, hash_backup, hash_local, backup_date, steamdeck_date):
        logger.info(f"No changes in {game_name}.")
        return True

    conflict_ctx = SaveConflictContext(
        game_name=game_name,
        backup_date=backup_date,
        steamdeck_date=steamdeck_date,
        hash_backup=hash_backup,
        hash_local=hash_local,
        hash_backup_record=backup_record.get("hash_backup"),
        hash_local_record=backup_record.get("hash_local"),
        last_action=backup_record.get("updated_from"),
        last_sync_date=backup_record.get("last_sync"),
    )
    action = show_sync_conflict_dialog(conflict_ctx)
    if action not in ("backup", "local"):
        logger.info(f"Sync canceled for {game_name}.")
        return False

    result, new_backup_hash, new_local_hash = _apply_sync_action(
        action, (game_backup_path, steamdeck_path, is_folder), metadata, (hash_backup, hash_local)
    )

    _record_sync_event(
        game_record, backup_key, action, game_backup_path, (new_backup_hash, new_local_hash)
    )
    return result


def rollback_backup(game_backup_path: Union[str, Path]) -> bool:
    """Reverts a .7z backup archive to its preserved .bak snapshot."""
    target = Path(game_backup_path)
    bak_file = target.with_name(f"{target.name}.bak")
    if not bak_file.exists():
        logger.warning(f"No rollback snapshot found for {target.name}")
        return False

    try:
        import shutil
        shutil.copy2(bak_file, target)
        logger.info(f"Successfully rolled back {target.name} from {bak_file.name}")
        return True
    except OSError as e:
        logger.error(f"Error rolling back {target.name}: {e}")
        return False


__all__ = [
    "find_backups",
    "sync_game",
    "rollback_backup",
    "copy_saves",
    "extract_archive",
    "update_backup",
    "update_archive",
    "load_metadata_from_7z",
    "generate_games_inventory",
    "load_games_backup_inventory",
    "file_needs_update",
    "load_sync_record",
    "save_sync_record",
    "get_files_date",
    "show_backup_selection_dialog",
    "show_sync_conflict_dialog",
]
