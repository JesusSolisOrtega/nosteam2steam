"""Game save backup and synchronization subsystem."""

from nosteam2steam.backup.archive import build_archive, extract_archive, restore_archive
from nosteam2steam.backup.conflict import show_backup_selection_dialog, show_sync_conflict_dialog
from nosteam2steam.backup.creator import create_backup_from_gbm, create_backup_gbm
from nosteam2steam.backup.inventory import (
    generate_games_inventory,
    load_games_backup_inventory,
    load_sync_record,
    save_sync_record,
)
from nosteam2steam.backup.lost_saves import restore_lost_saves
from nosteam2steam.backup.manager import main, run_sync, show_sync_options_dialog, show_sync_report
from nosteam2steam.backup.metadata import load_metadata_from_7z
from nosteam2steam.backup.sync import SyncAction, plan_sync, sync_save

__all__ = [
    "SyncAction",
    "build_archive",
    "create_backup_from_gbm",
    "create_backup_gbm",
    "extract_archive",
    "generate_games_inventory",
    "load_games_backup_inventory",
    "load_metadata_from_7z",
    "load_sync_record",
    "main",
    "plan_sync",
    "restore_archive",
    "restore_lost_saves",
    "run_sync",
    "save_sync_record",
    "show_backup_selection_dialog",
    "show_sync_conflict_dialog",
    "show_sync_options_dialog",
    "show_sync_report",
    "sync_save",
]
