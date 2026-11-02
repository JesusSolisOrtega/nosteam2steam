# backup_manager.py
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from nosteam2steam.backup.archive import load_metadata_from_7z
from nosteam2steam.backup.inventory import (
    generate_games_inventory,
    load_games_backup_inventory,
    load_games_mapping,
    load_sync_record,
    save_sync_record,
)
from nosteam2steam.backup.restore import (
    find_backups,
    rollback_backup,
    sync_game,
)
from nosteam2steam.backup.creator import verify_and_create_missing_backup
from nosteam2steam.backup.path_converter import transform_path_from_windows_to_proton
from nosteam2steam.backup.lost_saves import restore_lost_saves

from nosteam2steam.config import ID_MAP_PATH, INVENTORY_FILE, SCRIPT_DIR, get_backups_directory
from nosteam2steam.i18n import _
from nosteam2steam.dialogs import select_backup_directory
from nosteam2steam import ui

logger = logging.getLogger(__name__)


def config_logging():
    if logger.hasHandlers():
        logger.handlers.clear()

    logger.setLevel(logging.DEBUG)

    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")

    file_handler = RotatingFileHandler(
        str(SCRIPT_DIR / "gbm_backup.log"), maxBytes=1 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)


def _resolve_backup_metadata(
    game_name: str, file_path_7z: Path, inventory_entries: List[Dict[str, Any]]
) -> Optional[Dict[str, Any]]:
    for entry in inventory_entries:
        file_meta = entry.get("7z_files", {}).get(file_path_7z.name)
        if file_meta and "original_path" in file_meta and "folder_save" in file_meta:
            return {
                "game_name": game_name,
                "original_path": file_meta["original_path"],
                "folder_save": file_meta["folder_save"],
                "process_name": entry.get("executable", ""),
            }
    return load_metadata_from_7z(file_path_7z)


def _sync_game_backups(
    game_name: str,
    game_data: Dict[str, Any],
    backups_paths: List[Path],
    inventory_entries: List[Dict[str, Any]],
    record: Dict[str, Any],
) -> int:
    synced = 0
    for file_path_7z in backups_paths:
        metadata = _resolve_backup_metadata(game_name, file_path_7z, inventory_entries)
        if not metadata:
            logger.error(f"Error loading metadata for {file_path_7z}")
            continue

        steamdeck_path = transform_path_from_windows_to_proton(metadata["original_path"], game_data)
        if sync_game(game_name, file_path_7z, steamdeck_path, record, metadata):
            synced += 1
            logger.info(f"✓ {game_name} synchronized successfully from {file_path_7z.name}")
        else:
            logger.error(f"✗ Problem synchronizing {game_name} from {file_path_7z.name}")
    return synced


def run_sync(
    db_or_path: Optional[Any] = None,
    backups_path: Optional[Union[str, Path]] = None,
    **kwargs: Any,
) -> Dict[str, int]:
    config_logging()
    target_backups = Path(backups_path) if backups_path is not None else Path(get_backups_directory())

    logger.info("Starting synchronization process")

    db_target = db_or_path or kwargs.get("id_map_path") or ID_MAP_PATH
    inv_target = db_or_path or kwargs.get("inventory_path") or INVENTORY_FILE

    games_mapping = load_games_mapping(db_target)

    if games_mapping is None:
        logger.error("Could not load the game mapping file")
        return {"synced": 0, "created": 0, "total": 0}
    if not games_mapping:
        logger.info("No Steam-linked games found to synchronize.")
        return {"synced": 0, "created": 0, "total": 0}

    with ui.progress_dialog("NoSteam2Steam", _("Starting save synchronization...")) as progress:
        inventory = load_games_backup_inventory(inv_target)
        if inventory is None:
            logger.error("Could not load or generate the inventory file")
            return {"synced": 0, "created": 0, "total": 0}

        record = load_sync_record(db_target)

        inventory_update = False
        synced_count = 0
        created_count = 0

        total_games = len(games_mapping)
        for idx, (game_name, game_data) in enumerate(games_mapping.items(), 1):
            progress.update(_("Synchronizing saves ({current}/{total}): {name}", current=idx, total=total_games, name=game_name))
            logger.info(f"► Processing {game_name}")
            if game_name not in inventory:
                if verify_and_create_missing_backup(game_name, games_mapping, inventory, record):
                    inventory_update = True
                    created_count += 1
                    logger.info(f"✓ New backup created for {game_name}")
                    continue

            game_id = game_data.get("app_id_short")
            if not game_id:
                logger.warning(f"Game {game_name} without short ID")
                continue

            backups_paths = find_backups(game_name, inventory, record, target_backups)

            if not backups_paths:
                logger.warning(f"No backup found for {game_name}")
                continue

            synced_count += _sync_game_backups(
                game_name, game_data, backups_paths, inventory.get(game_name, []), record
            )

        if inventory_update or synced_count > 0:
            inventory = generate_games_inventory(db_or_path=db_target)
            logger.debug("Inventory updated")
        save_sync_record(record, db_or_path=db_target)
        logger.info("Synchronization process completed")
        return {"synced": synced_count, "created": created_count, "total": total_games}


def handle_rollback_dialog() -> None:
    """Prompts user to select an existing backup snapshot (.bak) to revert."""
    backups_path = Path(get_backups_directory())
    rollback_candidates = []
    if backups_path.exists():
        for sub in backups_path.iterdir():
            if sub.is_dir():
                for f in sub.glob("*.7z"):
                    bak = f.with_name(f"{f.name}.bak")
                    if bak.exists():
                        rollback_candidates.append(f)

    if not rollback_candidates:
        ui.show_info(
            title=_("Rollback"),
            text=_("No rollback snapshots (.bak) were found in your backups directory."),
            timeout=3,
        )
        return

    menu_items = [(str(i + 1), f"{c.parent.name} - {c.name}") for i, c in enumerate(rollback_candidates)]
    choice = ui.show_menu(
        title=_("Rollback Backup"),
        text=_("Select a backup to restore to its previous version (.bak):"),
        menu_items=menu_items,
        width=550,
        height=320,
    )
    if choice and choice.isdigit():
        idx = int(choice) - 1
        if 0 <= idx < len(rollback_candidates):
            target = rollback_candidates[idx]
            if rollback_backup(target):
                ui.show_info(
                    title=_("Rollback Succeeded"),
                    text=_("Successfully restored {name} to its previous snapshot.", name=target.name),
                    timeout=3,
                )


def handle_lost_saves_dialog() -> None:
    """Prompts user to select save recovery search strategy."""
    menu_items = [
        ("1", _("Automatic Recovery (Historical first, exhaustive fallback)")),
        ("2", _("Targeted Search (Fast, using historical IDs)")),
        ("3", _("Exhaustive Search (Scan all unknown compatdata prefixes)")),
        ("4", _("Back")),
    ]
    sub_option = ui.show_menu(
        title=_("Restore Lost Saves"),
        text=_("Select save recovery search mode:"),
        menu_items=menu_items,
        width=560,
        height=280,
    )
    if sub_option == "1":
        restore_lost_saves(search_mode="auto")
    elif sub_option == "2":
        restore_lost_saves(search_mode="historical")
    elif sub_option == "3":
        restore_lost_saves(search_mode="exhaustive")


def _dispatch_sync_option(option: str) -> None:
    if option == "1":
        run_sync()
    elif option == "2":
        handle_lost_saves_dialog()
    elif option == "3":
        from nosteam2steam.storage import interactive_storage_audit

        interactive_storage_audit()
    elif option == "4":
        from nosteam2steam.storage import interactive_orphan_inspector

        interactive_orphan_inspector()
    elif option == "5":
        from nosteam2steam.storage import interactive_purge_baks

        interactive_purge_baks()
    elif option == "6":
        select_backup_directory()
    elif option == "7":
        handle_rollback_dialog()


def show_sync_options_dialog():
    while True:
        try:
            menu_items = [
                ("1", _("Synchronize Saves")),
                ("2", _("Restore Lost Saves")),
                ("3", _("Storage Metrics and Audit")),
                ("4", _("Inspect & Clean Orphan Proton Prefixes")),
                ("5", _("Purge Verified Snapshots (.bak)")),
                ("6", _("Select backup directory")),
                ("7", _("Rollback backup to previous snapshot (.bak)")),
                ("8", _("Exit")),
            ]

            option = ui.show_menu(
                title=_("Save Manager"),
                text=_("Select an option:"),
                menu_items=menu_items,
                width=540,
                height=400,
            )

            if not option or option == "8":
                break

            _dispatch_sync_option(option)

        except Exception as e:
            logger.error(f"Error in options dialog: {e}")
            ui.show_error(_("Error"), _("An error occurred while displaying options: {error}", error=str(e)))
            break


def main():
    show_sync_options_dialog()


if __name__ == "__main__":
    show_sync_options_dialog()
