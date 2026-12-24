"""Backup discovery for a game and rollback to previous archive versions."""

from datetime import datetime
import logging
from pathlib import Path
import shutil
from typing import Any, Callable, Dict, List, Optional, Union

from nosteam2steam.backup.archive import (
    install_file,
    is_sync_conflict_copy,
    list_versions,
    rotate_versions,
    staging_file_for,
    verify_archive_integrity,
)
from nosteam2steam.backup.sync import SyncRecords

logger = logging.getLogger(__name__)

BackupChooser = Callable[[List[Dict[str, Any]]], int]


def _collect_all_game_backups(
    inventory_name: str, inventory: Dict[str, Any], backups_path: Path
) -> List[Dict[str, Any]]:
    all_backups: List[Dict[str, Any]] = []
    for entry in inventory.get(inventory_name, []):
        folder = entry["folder"]
        folder_path = backups_path / folder
        if not folder_path.exists():
            logger.warning(f"Backup folder {folder} does not exist.")
            continue

        for file, metadata in entry["7z_files"].items():
            file_path = folder_path / file
            if not file_path.exists():
                continue
            try:
                timestamp = datetime.fromisoformat(metadata["modification_date"]).timestamp()
            except (KeyError, ValueError):
                timestamp = file_path.stat().st_mtime
            all_backups.append(
                {
                    "file": file_path,
                    "str_path": str(file_path),
                    "folder": folder,
                    "metadata": metadata,
                    "original_path": metadata["original_path"],
                    "modification_date": metadata.get("modification_date", ""),
                    "timestamp": timestamp,
                    "size_bytes": metadata.get("size_bytes", file_path.stat().st_size),
                    "has_registry": metadata.get("has_registry", False),
                }
            )
    return all_backups


def _resolve_duplicate_backup_choice(
    game_name: str,
    backups: List[Dict[str, Any]],
    record: SyncRecords,
    choose: Optional[BackupChooser],
) -> Optional[Dict[str, Any]]:
    if len(backups) == 1:
        return backups[0]

    game_record = record.get(game_name, {})
    recorded = [b for b in backups if b["str_path"] in game_record]
    if recorded:
        chosen = max(recorded, key=lambda b: b["timestamp"])
        logger.info(f"Automatic selection: {chosen['file'].name} (already synchronized before)")
        return chosen

    backups_sorted = sorted(backups, key=lambda b: b["timestamp"], reverse=True)
    for i, backup in enumerate(backups_sorted):
        backup["most_recent"] = i == 0

    if choose is None:
        logger.info(f"Several backups for {game_name}; using the most recent: {backups_sorted[0]['file'].name}")
        return backups_sorted[0]

    selected_idx = choose(backups_sorted)
    if selected_idx < 0:
        return None
    return backups_sorted[selected_idx]


def find_game_backups(
    game_name: str,
    inventory: Dict[str, Any],
    record: SyncRecords,
    backups_path: Union[str, Path],
    choose: Optional[BackupChooser] = None,
    inventory_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Returns one backup entry per original save path of ``game_name``.

    ``inventory_name`` is the name the archives carry when it differs from the game's
    (``find_inventory_name``); records stay under ``game_name``. When several archives
    cover the same save path, an archive already present in the sync record wins;
    otherwise ``choose`` decides (interactive) or the newest is used. Each entry carries
    ``file`` (Path) and ``metadata`` (inventory metadata).
    """
    all_backups = _collect_all_game_backups(inventory_name or game_name, inventory, Path(backups_path))
    by_path: Dict[str, List[Dict[str, Any]]] = {}
    for backup in all_backups:
        by_path.setdefault(backup["original_path"], []).append(backup)

    chosen: List[Dict[str, Any]] = []
    for backups in by_path.values():
        selected = _resolve_duplicate_backup_choice(game_name, backups, record, choose)
        if selected is not None:
            chosen.append(selected)
    return chosen


def find_backups(
    game_name: str,
    inventory: Dict[str, Any],
    record: SyncRecords,
    backups_path: Union[str, Path],
    choose: Optional[BackupChooser] = None,
) -> Optional[List[Path]]:
    """Compatibility wrapper returning only archive paths (``None`` when nothing is found)."""
    found = find_game_backups(game_name, inventory, record, backups_path, choose)
    return [b["file"] for b in found] or None


def list_rollback_candidates(backups_path: Union[str, Path]) -> List[Path]:
    """Archives in ``backups_path`` that have at least one previous version."""
    root = Path(backups_path)
    candidates: List[Path] = []
    if not root.is_dir():
        return candidates
    for sub in sorted(root.iterdir()):
        if sub.is_dir():
            for archive in sorted(sub.glob("*.7z")):
                if not is_sync_conflict_copy(archive) and list_versions(archive):
                    candidates.append(archive)
    return candidates


def rollback_backup(game_backup_path: Union[str, Path], version: Optional[Union[str, Path]] = None) -> bool:
    """Replaces an archive with one of its previous versions (``.bak`` by default).

    The current archive becomes the newest ``.bak`` version, so a rollback can be undone.
    """
    target = Path(game_backup_path)
    versions = list_versions(target)
    source = Path(version) if version else (versions[0] if versions else None)
    if source is None or not source.exists():
        logger.warning(f"No previous version found for {target.name}")
        return False
    if not verify_archive_integrity(source):
        logger.error(f"Previous version {source.name} is damaged; rollback aborted")
        return False

    staged = staging_file_for(target)
    try:
        shutil.copy2(source, staged)
        if target.exists():
            rotate_versions(target)
        install_file(staged, target)
        logger.info(f"Rolled back {target.name} to {source.name}")
        return True
    except OSError as e:
        logger.error(f"Error rolling back {target.name}: {e}")
        return False
    finally:
        staged.unlink(missing_ok=True)


__all__ = [
    "find_backups",
    "find_game_backups",
    "list_rollback_candidates",
    "rollback_backup",
]
