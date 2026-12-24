"""Interactive configuration wizards and user maintenance dialogs."""

import logging
import os
from pathlib import Path
from typing import List

from nosteam2steam import ui
from nosteam2steam.atomic import atomic_write
from nosteam2steam.config import (
    ALTERNATIVE_BACKUPS_PATH_FILE,
    DEFAULT_BACKUPS_PATH,
    SCRIPT_DIR,
    SYNC_FOLDERS_FILE,
)
from nosteam2steam.i18n import _
from nosteam2steam.steam.environment import STEAM_USERDATA_DIR, get_current_user

logger = logging.getLogger(__name__)


def _remove_file_candidates(paths: List[str]) -> bool:
    success = True
    for file_path in paths:
        try:
            if os.path.exists(file_path):
                os.remove(file_path)
                logger.info(f"Deleted: {file_path}")
        except Exception as e:
            logger.error(f"Error deleting {file_path}: {e}")
            success = False
    return success


def delete_current_config(game_data: bool = True, saves: bool = True, indexes: bool = False) -> bool:
    """Removes generated JSON and TXT configuration files from disk."""
    config_files = []
    if game_data:
        config_files.append("games.json")
        config_files.append("steam_id_mapping.json")
        config_files.append("user_mapping.json")
        config_files.append("sync_folders.txt")
    if saves:
        config_files.append("games_backups_inventory.json")
        config_files.append("sync_record.json")
        config_files.append("alternative_backups_path.txt")

    targets = []
    for file in config_files:
        for candidate in (file, f"{file}.bak"):
            targets.append(os.path.join(SCRIPT_DIR, candidate))

    if indexes:
        from nosteam2steam.config import MANIFEST_DB_FILE
        from nosteam2steam.identification.manifests import get_manifest_repository

        get_manifest_repository().close()
        targets.extend([MANIFEST_DB_FILE, f"{MANIFEST_DB_FILE}.tmp"])

    try:
        from nosteam2steam.user_state import get_user_state_db

        db = get_user_state_db()
        if game_data:
            db.clear_game_data()
        if saves:
            db.clear_saves_data()
    except Exception as e:
        logger.debug(f"UserStateDatabase clear fallback: {e}")

    return _remove_file_candidates(targets)


def delete_games_images() -> bool:
    """Deletes the grid artwork and icons of the shortcuts NoSteam2Steam created (current
    and earlier AppIDs). Artwork of Steam games and of other shortcuts is kept."""
    user = get_current_user()
    if not user:
        logger.info("Could not determine current user")
        return False
    try:
        from nosteam2steam.user_state import get_user_state_db

        owned = get_user_state_db().get_owned_shortcut_appids()
    except Exception as e:
        logger.error(f"Could not read the AppIDs of NoSteam2Steam shortcuts; no image was deleted: {e}")
        return False

    from nosteam2steam.steam.grid import remove_shortcut_artwork

    return remove_shortcut_artwork(str(Path(STEAM_USERDATA_DIR) / user / "config"), owned)


def _execute_config_cleanup(selection: str) -> bool:
    cleanup_map = {
        "1": lambda: delete_current_config(game_data=True, saves=True, indexes=True),
        # Images first: the configuration holds the AppIDs that tell our artwork apart.
        "2": lambda: all([delete_games_images(), delete_current_config(game_data=True, saves=True, indexes=True)]),
        "3": lambda: delete_current_config(game_data=True, saves=False, indexes=False),
        "4": lambda: delete_current_config(game_data=False, saves=True, indexes=False),
        "5": delete_games_images,
    }
    action = cleanup_map.get(selection)
    return action() if action else False


def show_cleanup_dialog() -> bool:
    """Presents user with a Zenity menu to selectively clear caches and configurations."""
    try:
        cleanup_options = [
            ("1", _("Delete all configuration")),
            ("2", _("Delete configuration and images")),
            ("3", _("Delete detected games configuration (does not delete games)")),
            ("4", _("Delete save games configuration (does not delete saves)")),
            ("5", _("Delete game images")),
            ("6", _("Back")),
        ]
        selection = ui.show_menu(
            title=_("Cleanup Options"),
            text=_("Select items to delete:"),
            menu_items=cleanup_options,
            width=520,
            height=360,
        )

        if not selection or selection == "6":
            return False

        if not ui.ask_question(
            title=_("Confirm Action"),
            text=_("Are you sure you want to proceed? This operation cannot be undone."),
            width=300,
        ):
            return False

        success = _execute_config_cleanup(selection)
        if success:
            ui.show_info(title=_("Completed"), text=_("Cleanup completed successfully."), width=250)
        else:
            ui.show_error(title=_("Error"), text=_("Errors occurred during cleanup."), width=250)

        return success

    except Exception as e:
        ui.show_error(title=_("Error"), text=_("An unexpected error occurred: {error}", error=str(e)), width=300)
        return False


def _dispatch_settings_option(choice: str) -> None:
    if choice == "1":
        manage_sync_folders()
    elif choice == "2":
        from nosteam2steam.desktop import manage_desktop_shortcut

        manage_desktop_shortcut()
    elif choice == "3":
        from nosteam2steam.services import manage_syncthing_service

        manage_syncthing_service()
    elif choice == "4":
        from nosteam2steam.i18n import select_language_dialog

        select_language_dialog()
    elif choice == "5":
        show_cleanup_dialog()


def show_settings_menu() -> None:
    """Interactive GUI controller for application configuration, tools, and system services."""
    while True:
        menu_items = [
            ("1", _("Change synchronized game folders")),
            ("2", _("Enable/disable Desktop shortcut")),
            ("3", _("Enable/disable Syncthing")),
            ("4", _("Change interface language")),
            ("5", _("Clean NoSteam2Steam configuration & caches")),
            ("6", _("Back")),
        ]
        choice = ui.show_menu(
            title=_("Settings and System Tools"),
            text=_("Select a configuration or maintenance option:"),
            menu_items=menu_items,
            width=560,
            height=360,
        )
        if not choice or choice == "6":
            break
        _dispatch_settings_option(choice)


def manage_sync_folders() -> List[str]:
    """Manages custom synchronization folders via Zenity file pickers and checklists."""
    current_folders = []
    if os.path.exists(SYNC_FOLDERS_FILE):
        with open(SYNC_FOLDERS_FILE, "r", encoding="utf-8") as f:
            current_folders = [line.strip() for line in f if line.strip()]

    add_label = _("Add folder")
    remove_label = _("Remove folder")

    while True:
        choice = ui.show_menu(
            title=_("Sync Folders Management"),
            text=_("Select an action:"),
            menu_items=[(add_label, ""), (remove_label, "")],
            hide_header=True,
            cancel_label=_("Exit"),
            width=350,
            height=200,
        )

        if not choice:
            break

        if choice in (add_label, "Add folder"):
            new_folder = ui.select_path(title=_("Select folder to sync"), directory=True)
            if new_folder and new_folder not in current_folders:
                current_folders.append(new_folder)
                with atomic_write(SYNC_FOLDERS_FILE, mode="w", encoding="utf-8") as out_f:
                    out_f.write("\n".join(current_folders))

        elif choice in (remove_label, "Remove folder"):
            if not current_folders:
                ui.show_info(title=_("Info"), text=_("No folders to remove"), timeout=2)
                continue

            selected = ui.show_checklist(
                title=_("Select folders to remove"),
                text=_("Check folders to remove:"),
                items=[(folder_item, False) for folder_item in current_folders],
                column_name=_("Folder"),
            )

            if selected:
                current_folders = [folder_item for folder_item in current_folders if folder_item not in selected]
                with atomic_write(SYNC_FOLDERS_FILE, mode="w", encoding="utf-8") as out_f:
                    out_f.write("\n".join(current_folders))

    return current_folders


def select_backup_directory() -> None:
    """Prompts user to select or reset the backup repository location."""
    backup_logger = logging.getLogger(__name__)
    config_file = ALTERNATIVE_BACKUPS_PATH_FILE
    default_dir_str = _("Use default directory ({path})", path=str(DEFAULT_BACKUPS_PATH))
    custom_dir_str = _("Select custom directory")

    option = ui.show_menu(
        title=_("Backup Directory Selection"),
        text=_("Select an option:"),
        menu_items=[(custom_dir_str, ""), (default_dir_str, "")],
        width=450,
        height=200,
    )

    if not option:
        backup_logger.info("Operation cancelled by user")
        return

    if option in (custom_dir_str, "Select custom directory"):
        selected_dir = ui.select_path(title=_("Select backup directory"), directory=True)
        if selected_dir:
            with atomic_write(config_file, mode="w", encoding="utf-8") as f:
                f.write(selected_dir)
            backup_logger.info(f"Selected directory saved: {selected_dir}")
        else:
            backup_logger.info("Operation cancelled by user")

    elif option == default_dir_str or option.startswith("Use default directory"):
        if os.path.exists(config_file):
            os.remove(config_file)
            backup_logger.info("Restored default directory")
        else:
            backup_logger.info("Already using default directory")
