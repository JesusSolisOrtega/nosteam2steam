from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from nosteam2steam import ui
from nosteam2steam.config import INDEX_DIR
from nosteam2steam.i18n import _
from nosteam2steam.identification.data_manager import GameDataManager
from nosteam2steam.identification.folders import load_sync_folders
from nosteam2steam.identification.heuristics import (
    GENERIC_NAMES,
    PREFIXES,
    SUFFIXES,
    clean_executable_name,
)
from nosteam2steam.identification.lutris import (
    format_lutris_game_data,
)
from nosteam2steam.identification.lutris import (
    search_lutris_games as _lutris_search,
)
from nosteam2steam.identification.manifests import ManifestRepository

if TYPE_CHECKING:
    from nosteam2steam.user_state import UserStateDatabase

logger = logging.getLogger(__name__)


# Folders inside a game's install folder that hold its executables.
_EXECUTABLE_SUBDIRS = frozenset({
    "amd64", "bin", "bin32", "bin64", "binaries", "release", "retail", "shipping",
    "win32", "win64", "windows", "x64", "x86", "x86_64",
})


def game_folder_key(exe_file: str, sync_folders: Optional[List[str]] = None) -> str:
    """The name of the install folder of ``exe_file``, which a manual game is stored under.

    Identification stores games under the name of their top-level folder in a sync folder,
    and that name is also the ``install_dir`` from which save paths with ``<base>`` are
    resolved (the executable's ancestor of that name). The executable's own folder was
    used instead: every Unreal game was stored as ``Win64``, each manual addition replaced
    the previous one, and ``<base>`` was the binaries folder. Outside the sync folders the
    nearest ancestor that is not a binaries folder (``bin``, ``x64``...) is used.
    """
    exe_dir = Path(os.path.abspath(exe_file)).parent
    roots = sorted(
        (Path(os.path.abspath(os.path.expanduser(f))) for f in (sync_folders or [])),
        key=lambda r: len(r.parts),
        reverse=True,  # the innermost sync folder holds the game folder
    )
    for root in roots:
        try:
            rel = exe_dir.relative_to(root)
        except ValueError:
            continue
        if rel.parts:
            return rel.parts[0]
    for folder in (exe_dir, *exe_dir.parents):
        if folder.name and folder.name.lower() not in _EXECUTABLE_SUBDIRS:
            return folder.name
    return exe_dir.name or Path(exe_file).stem


def _unique_game_key(
    key: str, exe_path: str, game_name: str, games: Dict[str, Dict[str, Any]]
) -> str:
    """``key``, unless another game added by hand is stored under it.

    An entry of the same game, or one identified automatically, is replaced: the user is
    correcting it. Two different games added by hand from one folder (a compilation) keep
    both entries.
    """
    candidate, n = key, 1
    while True:
        current = games.get(candidate)
        if (
            current is None
            or not current.get("user_selected")
            or current.get("exe_path") == exe_path
            or current.get("name") == game_name
        ):
            return candidate
        n += 1
        candidate = f"{key} ({game_name})" if n == 2 else f"{key} ({game_name} {n})"


def search_lutris_games(query_name: str) -> List[Dict[str, Any]]:
    """Backward-compatible wrapper querying the Lutris search API."""
    return _lutris_search(query_name)


def load_unmatched_candidates(db: Optional[UserStateDatabase] = None) -> List[Dict[str, Any]]:
    """Loads previously discovered unmatched games catalog."""
    try:
        from nosteam2steam.user_state import user_db

        candidates = user_db(db).get_unmatched_candidates()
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


def _purge_unmatched_candidate(exe_file: str, db: Optional[UserStateDatabase] = None) -> None:
    try:
        from nosteam2steam.user_state import user_db

        user_db(db).purge_unmatched_candidate(exe_file)
    except Exception as e:
        logger.debug(f"Could not purge unmatched candidate: {e}")


def manual_add_game(db: Optional[UserStateDatabase] = None) -> bool:
    candidates = load_unmatched_candidates(db)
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
    exe_path = os.path.abspath(exe_file)

    files, gbm_config = _load_save_manifest_metadata(game_name, Path(exe_file).name)

    entry_data: Dict[str, Any] = {
        **formatted_meta,
        "exe_path": exe_path,
        "files": files,
        "user_selected": True,
    }
    if gbm_config:
        entry_data["gbm_config"] = gbm_config

    manager = GameDataManager(db)
    game_folder = _unique_game_key(
        game_folder_key(exe_path, load_sync_folders()), exe_path, game_name, manager.get_current_data()
    )
    manager.update_data({game_folder: entry_data})
    manager.save_data()
    logger.info(f"Successfully recorded manual game entry: {game_name}")

    _purge_unmatched_candidate(exe_file, db)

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
    "game_folder_key",
    "manual_add_game",
    "search_lutris_games",
]


if __name__ == "__main__":
    manual_add_game()
