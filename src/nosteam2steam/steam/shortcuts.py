"""Steam library integration and shortcut management."""

from concurrent.futures import ThreadPoolExecutor
import logging
import os
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from nosteam2steam import ui
from nosteam2steam.i18n import _
from nosteam2steam.steam.vdf_binary import (
    load_shortcuts,
    save_shortcuts,
    get_valid_shortcuts,
    reindex_shortcuts_alphabetically,
)
from nosteam2steam.steam.grid import save_grid_images
from nosteam2steam.steam.compat import get_proton_version, set_proton_compat_tools
from nosteam2steam import user_state
from nosteam2steam.steam.ids import (
    generate_app_id,
    generate_short_app_id,
    generate_shortcut_id,
)
from nosteam2steam.steam.environment import (
    SHORTCUTS_FILE,
    STEAM_USERDATA_DIR,
    get_current_user,
    is_steam_running,
    is_steamdeck_gamemode,
    shutdown_steam,
)

logger = logging.getLogger(__name__)


def save_steam_id_mapping(steam_id_mapping: Dict[str, Any], db_or_path: Optional[Any] = None) -> None:
    try:
        db = user_state.resolve_user_state_db(db_or_path, legacy_json_type="shortcuts")
        existing_mapping = db.get_steam_shortcuts()
        if steam_id_mapping:
            existing_mapping.update(steam_id_mapping)
            db.save_steam_shortcuts(existing_mapping)
            logger.info("Game-steam_id mapping updated in UserStateDatabase")
        else:
            logger.info("No new games found to update.")
    except Exception as e:
        logger.error(f"Error saving game-steam_id mapping: {e}")


def process_user_selected_games(db_or_path: Optional[Any] = None) -> None:
    try:
        user_db = user_state.resolve_user_state_db(db_or_path, legacy_json_type="games")
        games_data = user_db.get_installed_games()
        needs_processing = any(
            game.get("user_selected", False) and ("files" not in game or not game["files"] or "gbm_config" not in game)
            for game in games_data.values()
        )
        if needs_processing:
            from nosteam2steam.identification.identifier import add_files_to_user_selected

            logger.info("Processing user-selected games in UserStateDatabase...")
            games_data = add_files_to_user_selected(games_data)
            user_db.save_installed_games(games_data)
            logger.info("Updated UserStateDatabase with user-selected games files.")
    except Exception as e:
        logger.error(f"Error processing user-selected games: {e}")


def load_games(db_or_path: Optional[Any] = None) -> Dict[str, Any]:
    try:
        user_db = user_state.resolve_user_state_db(db_or_path, legacy_json_type="games")
        games = user_db.get_installed_games()
        for game in games.values():
            if "exe_path" in game:
                game["exe_path"] = os.path.expanduser(game["exe_path"])
        return {key: value for key, value in games.items() if os.path.exists(value.get("exe_path", ""))}
    except Exception as e:
        logger.error(f"Error loading games from user state: {e}")
        return {}


def game_exists(shortcuts_source: Union[str, Dict[str, Any]], exe_path: str, game_name: str) -> bool:
    try:
        if isinstance(shortcuts_source, dict):
            shortcuts = shortcuts_source
        elif isinstance(shortcuts_source, str):
            if not os.path.exists(shortcuts_source):
                return False
            shortcuts = load_shortcuts(shortcuts_source)
        else:
            return False

        norm_exe = os.path.normcase(os.path.normpath(exe_path))
        for shortcut in shortcuts.values():
            shortcut_exe = shortcut.get("Exe", "").strip('"')
            shortcut_name = shortcut.get("appname", "")
            if (
                os.path.normcase(os.path.normpath(shortcut_exe)) == norm_exe
                and shortcut_name == game_name
            ):
                return True
        return False
    except Exception as e:
        logger.error(f"Error checking game existence in shortcuts: {e}")
        return False


def find_entry_index(shortcuts: Dict[str, Any]) -> Tuple[str, int]:
    if not shortcuts:
        return "0", 0
    entry_index = max(int(key) for key in shortcuts.keys()) + 1
    return str(entry_index), entry_index


def create_shortcut_dict(
    shortcut_id: int,
    app_name: str,
    exe_path: str,
    icon_path: str = "",
    launch_options: str = "",
) -> Dict[str, Any]:
    """Constructs a binary VDF-compliant shortcut object dictionary."""
    return {
        "appid": int(shortcut_id),
        "appname": app_name,
        "Exe": f'"{exe_path}"',
        "StartDir": f'"{os.path.dirname(exe_path)}"',
        "icon": icon_path,
        "ShortcutPath": "",
        "LaunchOptions": launch_options,
        "IsHidden": 0,
        "AllowDesktopConfig": 1,
        "AllowOverlay": 1,
        "OpenVR": 0,
        "Devkit": 0,
        "DevkitGameID": "",
        "DevkitOverrideAppID": 0,
        "LastPlayTime": 0,
        "FlatpakAppID": "",
        "tags": {},
    }


def add_entry(shortcuts: Dict[str, Any], input_tuple: Tuple) -> None:
    entry_id = input_tuple[13][0]
    shortcuts[entry_id] = {
        "appid": int(input_tuple[0]),
        "appname": input_tuple[1],
        "Exe": input_tuple[2],
        "StartDir": input_tuple[3],
        "icon": input_tuple[4],
        "ShortcutPath": input_tuple[5],
        "LaunchOptions": input_tuple[6],
        "IsHidden": int(input_tuple[7]),
        "AllowDesktopConfig": int(input_tuple[8]),
        "AllowOverlay": int(input_tuple[9]),
        "OpenVR": int(input_tuple[10]),
        "Devkit": int(input_tuple[11]),
        "DevkitGameID": input_tuple[12],
        "DevkitOverrideAppID": 0,
        "LastPlayTime": 0,
        "FlatpakAppID": "",
        "tags": {},
    }


def input_preparation(args: Tuple, entry_index: Tuple[str, int]) -> Tuple:
    var_appid = args[0]
    var_app_name = args[1]
    var_path = f'"{args[2]}"'
    var_start_dir = f'"{args[3]}"'
    var_icon_path = args[4]
    var_shortcut_path = args[5]
    var_launch_options = args[6]
    var_is_hidden = args[7]
    var_allow_desktop_config = args[8]
    var_allow_overlay = args[9]
    var_open_vr = args[10]
    var_devkit = args[11]
    var_devkit_game_id = args[12] if len(args) > 12 else ""

    return (
        var_appid,
        var_app_name,
        var_path,
        var_start_dir,
        var_icon_path,
        var_shortcut_path,
        var_launch_options,
        var_is_hidden,
        var_allow_desktop_config,
        var_allow_overlay,
        var_open_vr,
        var_devkit,
        var_devkit_game_id,
        entry_index,
    )


def _register_new_shortcut_entry(
    shortcuts: Dict[str, Any],
    user_config_dir: str,
    game_data: Dict[str, Any],
    app_id_short: str,
    shortcut_id: int,
) -> None:
    entry_index = find_entry_index(shortcuts)

    icon_name = f"{app_id_short}.ico"
    icon_path = os.path.join(user_config_dir, "icons", icon_name)
    if not os.path.exists(icon_path):
        icon_name = f"{app_id_short}.png"
        icon_path = os.path.join(user_config_dir, "icons", icon_name)

    game_data["icon"] = icon_path
    entry_id = entry_index[0]
    shortcuts[entry_id] = create_shortcut_dict(
        shortcut_id=shortcut_id,
        app_name=game_data["name"],
        exe_path=game_data["exe_path"],
        icon_path=icon_path,
    )


def _fetch_artwork_task(args: Tuple[str, str, Dict[str, Any], str, str]) -> Tuple[str, Dict[str, str]]:
    app_id_short, user_config_dir, game_data, app_id_long, exe_path = args
    return app_id_short, save_grid_images(app_id_short, user_config_dir, game_data, app_id_long, exe_path)


def _preload_all_game_artwork(
    valid_games: List[Tuple[str, Dict[str, Any]]],
    user_config_dir: str,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> int:
    tasks = [
        (
            generate_short_app_id(d["exe_path"], d["name"]),
            user_config_dir,
            d,
            generate_app_id(d["exe_path"], d["name"]),
            d["exe_path"],
        )
        for _, d in valid_games
    ]
    updated = 0
    workers = min(8, os.cpu_count() or 4)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for idx, (app_id, images) in enumerate(pool.map(_fetch_artwork_task, tasks), 1):
            if images:
                updated += 1
            if progress_callback:
                progress_callback(
                    _("Configuring artwork ({current}/{total})", current=idx, total=len(valid_games))
                )
    return updated


def add_games_to_shortcuts(
    games: Dict[str, Any], user_id: str, progress_callback: Optional[Callable[[str], None]] = None
) -> Tuple[Dict[str, Any], int, int]:
    user_config_dir = os.path.join(STEAM_USERDATA_DIR, user_id, "config")
    shortcuts_path = os.path.join(user_config_dir, SHORTCUTS_FILE)

    valid_shortcuts, removed_count = get_valid_shortcuts(shortcuts_path)
    shortcuts = reindex_shortcuts_alphabetically(valid_shortcuts)

    steam_id_mapping = {}
    games_added = 0
    proton_version = get_proton_version()
    compat_tools_to_set: Dict[str, str] = {}

    try:
        valid_games = [
            (folder, data)
            for folder, data in games.items()
            if os.path.exists(data.get("exe_path", ""))
        ]

        games_updated = _preload_all_game_artwork(valid_games, user_config_dir, progress_callback)

        for game_folder, game_data in valid_games:
            game_name = game_data["name"]
            exe_path = game_data["exe_path"]

            steam_app_id = next((p["id"] for p in game_data.get("providers", []) if p["service"] == "steam"), None)
            app_id_long = generate_app_id(exe_path, game_name)
            app_id_short = generate_short_app_id(exe_path, game_name)
            shortcut_id = generate_shortcut_id(exe_path, game_name)

            mapping_entry: Dict[str, Any] = {
                "app_id_long": app_id_long,
                "app_id_short": app_id_short,
                "shortcut_id": shortcut_id,
                "exe_path": exe_path,
                "files": game_data.get("files", {}),
                "install_dir": game_folder,
                "steam_app_id": steam_app_id,
            }
            if game_data.get("gbm_config"):
                mapping_entry["gbm_config"] = game_data["gbm_config"]

            steam_id_mapping[game_name] = mapping_entry

            if not game_exists(shortcuts, exe_path, game_name):
                _register_new_shortcut_entry(
                    shortcuts, user_config_dir, game_data, app_id_short, shortcut_id
                )
                games_added += 1

                if proton_version:
                    compat_tools_to_set[app_id_short] = proton_version

        if compat_tools_to_set:
            set_proton_compat_tools(compat_tools_to_set)

        save_shortcuts(shortcuts_path, shortcuts)

        logger.info(f"Summary: {games_added} games added, {games_updated} games updated, {removed_count} games removed")
    except Exception as e:
        logger.error(f"Error processing shortcuts.vdf file: {e}")
        return steam_id_mapping, games_added, 0

    return steam_id_mapping, games_added, games_updated


def ensure_steam_closed() -> bool:
    """Offers to close Steam before shortcuts.vdf is modified.

    Steam rewrites shortcuts.vdf from memory on exit, which can discard our changes. In
    SteamOS Game Mode Steam is the session itself, so it is never closed. Headless runs
    only log a warning. Always returns True (the caller proceeds either way).
    """
    if is_steamdeck_gamemode():
        logger.info("Running in SteamOS Game Mode; skipping Steam shutdown to preserve session.")
        return True
    if not is_steam_running():
        return True
    if not ui.is_interactive():
        logger.warning("Steam is running; it may overwrite shortcuts.vdf when it exits. Restart Steam afterwards.")
        return True

    should_close = ui.ask_question(
        title=_("Steam is running"),
        text=_(
            "Steam is currently running in the background.\n\n"
            "To ensure new games are saved properly to shortcuts.vdf, Steam should be closed.\n\n"
            "Do you want to close Steam now?"
        ),
        ok_label=_("Close Steam"),
        cancel_label=_("Continue anyway"),
        width=400,
    )
    if should_close:
        with ui.progress_dialog(title=_("Steam"), text=_("Closing Steam client gracefully...")):
            shutdown_steam()
    else:
        logger.warning("User chose to keep Steam running while modifying shortcuts.")
    return True


def _add_games_to_steam(db_or_path: Optional[Any] = None) -> Dict[str, Any]:
    logger.info("Starting script...")

    process_user_selected_games(db_or_path)

    games = load_games(db_or_path)
    logger.info(f"Loaded {len(games)} games for Steam shortcut integration.")

    selected_user = get_current_user()
    if not selected_user:
        logger.error("Could not find an active Steam user.")
        ui.show_error(
            title=_("Steam User Not Found"),
            text=_("Could not determine active Steam user.\nPlease ensure Steam has been launched and logged in at least once."),
            width=350,
        )
        return {"added": 0, "updated": 0, "total": 0}

    if selected_user == "all":
        user_folders = [
            f for f in os.listdir(STEAM_USERDATA_DIR) if os.path.isdir(os.path.join(STEAM_USERDATA_DIR, f)) and f != "0"
        ]
    else:
        user_folders = [selected_user]

    steam_id_mapping = {}
    total_added = 0
    total_updated = 0

    with ui.progress_dialog("NoSteam2Steam", _("Preparing Steam shortcuts...")) as progress:
        for user_id in user_folders:
            logger.info(f"Processing user: {user_id}")
            user_steam_id_mapping, added, updated = add_games_to_shortcuts(
                games, user_id, progress_callback=lambda msg: progress.update(msg)
            )
            steam_id_mapping.update(user_steam_id_mapping)
            total_added += added
            total_updated += updated

        progress.update(_("Saving shortcuts catalog..."))
        save_steam_id_mapping(steam_id_mapping, db_or_path)

    logger.info("Script finished successfully.")
    return {"added": total_added, "updated": total_updated, "total": len(games)}


def main(db_or_path: Optional[Any] = None) -> Dict[str, Any]:
    ensure_steam_closed()
    return _add_games_to_steam(db_or_path)


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else None
    main(target)
