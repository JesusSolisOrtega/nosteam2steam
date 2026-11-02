import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from nosteam2steam import ui
from nosteam2steam.atomic import atomic_write
from nosteam2steam.i18n import _
from nosteam2steam.config import DEFAULT_GAMES_INFO_PATH, INDEX_DIR, UNMATCHED_CANDIDATES_FILE
from nosteam2steam.identification.data_manager import GameDataManager
from nosteam2steam.identification.heuristics import (
    GENERIC_NAMES,
    PREFIXES,
    SUFFIXES,
    clean_executable_name,
)
from nosteam2steam.identification.lutris import (
    format_lutris_game_data,
    search_lutris_games as _lutris_search,
)
from nosteam2steam.identification.manifests import ManifestRepository

logger = logging.getLogger(__name__)


def search_lutris_games(query_name: str) -> List[Dict[str, Any]]:
    """Backward-compatible wrapper querying the Lutris search API."""
    return _lutris_search(query_name)


def load_unmatched_candidates(db_or_path: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Loads previously discovered unmatched games catalog."""
    try:
        from nosteam2steam.user_state import resolve_user_state_db

        path_to_resolve = db_or_path if db_or_path is not None else UNMATCHED_CANDIDATES_FILE
        user_db = resolve_user_state_db(path_to_resolve, legacy_json_type="candidates")
        candidates = user_db.get_unmatched_candidates()
        return [c for c in candidates if os.path.exists(c.get("exe_path", ""))]
    except Exception as e:
        logger.debug(f"Could not load unmatched candidates: {e}")
        return []


def _select_candidate_or_browse(candidates: List[Dict[str, Any]]) -> Tuple[Optional[str], bool]:
    if candidates:
        menu_items = [
            (str(i + 1), f"{c['folder_name']} ({Path(c['exe_path']).name})")
            for i, c in enumerate(candidates[:15])
        ]
        menu_items.append(("manual", _("Browse for other executable...")))
        choice = ui.show_menu(
            title=_("Unidentified Games Detected"),
            text=_("The following game folders were detected but not auto-identified. Select one to register:"),
            menu_items=menu_items,
            width=600,
            height=350,
        )
        if choice and choice.isdigit():
            idx = int(choice) - 1
            if 0 <= idx < len(candidates):
                return candidates[idx]["exe_path"], False
        elif choice != "manual":
            logger.info("Manual addition aborted by user.")
            return None, True

    selected = ui.select_path(
        title=_("Select Game Executable"), directory=False, file_filter="Executables (*.exe) | *.exe"
    )
    if not selected or not os.path.isfile(selected):
        logger.info("Manual addition cancelled or invalid file.")
        return None, True
    return selected, False


def _select_lutris_match(results: List[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], bool]:
    if not results:
        return None, False
    menu_items = []
    for i, item in enumerate(results[:10]):
        name = item.get("name", "Unknown")
        year = str(item.get("year", ""))
        desc = f"{year} ({item.get('slug', '')})" if year else item.get("slug", "")
        menu_items.append((str(i + 1), f"{name} - {desc}"))

    choice = ui.show_menu(
        title=_("Select Matching Game"),
        text=_("Multiple matching titles were found. Select the correct entry:"),
        menu_items=menu_items,
        width=550,
        height=350,
    )
    if choice and choice.isdigit():
        idx = int(choice) - 1
        if 0 <= idx < len(results):
            return results[idx], False
    logger.info("User aborted game match selection.")
    return None, True


def _load_save_manifest_metadata(
    game_name: str, exe_name: str
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    try:
        repo = ManifestRepository(INDEX_DIR)
        meta = repo.get_by_name(game_name) or repo.get_by_exe(exe_name)
        if meta:
            files = meta.get("files", {}) if isinstance(meta.get("files"), dict) else {}
            gbm_config = meta.get("gbm_config")
            return files, gbm_config
    except Exception as e:
        logger.debug(f"Could not load manifest metadata for '{game_name}': {e}")
    return {}, None


def _load_save_manifest_files(game_name: str, exe_name: str) -> Dict[str, Any]:
    files, _ = _load_save_manifest_metadata(game_name, exe_name)
    return files


def _purge_unmatched_candidate(exe_file: str, db_or_path: Optional[Any] = None) -> None:
    try:
        from nosteam2steam.user_state import resolve_user_state_db

        path_to_resolve = db_or_path if db_or_path is not None else UNMATCHED_CANDIDATES_FILE
        user_db = resolve_user_state_db(path_to_resolve, legacy_json_type="candidates")
        user_db.purge_unmatched_candidate(exe_file)

        p_str = str(path_to_resolve)
        if p_str.endswith(".json") and Path(p_str).exists():
            remaining = user_db.get_unmatched_candidates()
            with atomic_write(Path(p_str), mode="w", encoding="utf-8") as cf:
                json.dump(remaining, cf, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.debug(f"Could not purge unmatched candidate: {e}")


def manual_add_game(db_or_path: Optional[Any] = None) -> bool:
    candidates = load_unmatched_candidates(db_or_path)
    exe_file, aborted = _select_candidate_or_browse(candidates)
    if aborted or not exe_file:
        return False

    default_name = clean_executable_name(exe_file)
    user_search_term = ui.show_entry(
        title=_("Game Title"),
        text=_("Enter or confirm the title for this game:\n(Executable: {exe})", exe=Path(exe_file).name),
        default=default_name,
    )
    if not user_search_term:
        return False

    logger.info(f"Searching metadata for: {user_search_term}")
    results = search_lutris_games(user_search_term)

    chosen_game, aborted = _select_lutris_match(results)
    if aborted:
        return False

    formatted_meta = format_lutris_game_data(chosen_game, fallback_name=user_search_term)
    game_name = formatted_meta["name"]
    game_folder = Path(exe_file).parent.name

    files, gbm_config = _load_save_manifest_metadata(game_name, Path(exe_file).name)

    entry_data: Dict[str, Any] = {
        **formatted_meta,
        "exe_path": os.path.abspath(exe_file),
        "files": files,
        "user_selected": True,
    }
    if gbm_config:
        entry_data["gbm_config"] = gbm_config

    new_entry = {game_folder: entry_data}

    target_db = db_or_path if db_or_path is not None else DEFAULT_GAMES_INFO_PATH
    manager = GameDataManager(target_db)
    manager.update_data(new_entry)
    manager.save_data()
    logger.info(f"Successfully recorded manual game entry: {game_name}")

    _purge_unmatched_candidate(exe_file, db_or_path)

    ui.show_info(
        title=_("Game Registered"),
        text=_("'{game}' has been successfully registered in NoSteam2Steam.", game=game_name),
        width=350,
    )

    should_add_steam = ui.ask_question(
        title=_("Add to Steam"),
        text=_("Do you wish to add '{game}' to the Steam library now?", game=game_name),
        ok_label=_("Add to Steam"),
        cancel_label=_("Later"),
    )
    if should_add_steam:
        from nosteam2steam.steam import shortcuts

        shortcuts.main()

    return True


__all__ = [
    "GENERIC_NAMES",
    "PREFIXES",
    "SUFFIXES",
    "clean_executable_name",
    "manual_add_game",
    "search_lutris_games",
]


if __name__ == "__main__":
    manual_add_game()
