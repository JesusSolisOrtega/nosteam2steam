import logging
import os
from pathlib import Path
import threading
import time
from typing import Any, Dict, Optional, Set

from nosteam2steam.identification.heuristics import is_ignored_executable, is_installer_executable
from nosteam2steam.identification.lutris import LutrisDataEnhancer
from nosteam2steam.user_state import UserStateDatabase, user_db

logger = logging.getLogger(__name__)


class GameDataManager:
    def __init__(self, db: Optional[UserStateDatabase] = None):
        self.db: UserStateDatabase = user_db(db)
        self.data: Dict[str, Dict[str, Any]] = self._load_existing_data()
        self.lock = threading.Lock()

    def _load_existing_data(self) -> Dict[str, Any]:
        return self.db.get_installed_games()

    def _merge_game_data(self, existing: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
        if not existing:
            return new.copy()
        if not new:
            return existing.copy()

        merged = existing.copy()

        simple_fields = [
            "name",
            "slug",
            "source",
            "released",
            "background_image",
            "rating",
            "metacritic",
            "banner_url",
            "icon_url",
            "coverart",
            "exe_path",
            "user_selected",
            "gbm_config",
        ]
        for field in simple_fields:
            if field in new and (field not in merged or not merged[field]):
                merged[field] = new[field]

        if "files" in new and (not merged.get("files") or not existing.get("files")):
            merged["files"] = new["files"]

        if "platforms" in new:
            existing_platforms = set(existing.get("platforms", []))
            new_platforms = set(new.get("platforms", []))
            merged["platforms"] = list(existing_platforms.union(new_platforms))

        if "providers" in new:
            existing_providers = {tuple(sorted(d.items())) for d in existing.get("providers", [])}
            new_providers = {tuple(sorted(d.items())) for d in new.get("providers", [])}
            merged["providers"] = [dict(p) for p in existing_providers.union(new_providers)]

        return merged

    def update_data(self, new_data: Dict[str, Dict[str, Any]]) -> None:
        with self.lock:
            for game_key, game_data in new_data.items():
                if game_key in self.data:
                    prev_exe = self.data[game_key].get("exe_path")
                    new_exe = game_data.get("exe_path")
                    if prev_exe and new_exe and prev_exe != new_exe:
                        self.data[game_key] = game_data
                    else:
                        self.data[game_key] = self._merge_game_data(self.data[game_key], game_data)
                else:
                    self.data[game_key] = game_data

    def save_data(self) -> None:
        self.db.save_installed_games(self.data)
        logger.info("Data successfully saved to UserStateDatabase")

    def get_current_data(self) -> Dict[str, Any]:
        with self.lock:
            return self.data.copy()

    def get_user_selected_games(self) -> Dict[str, Dict[str, Any]]:
        """Returns games explicitly confirmed by user in games catalog."""
        with self.lock:
            return {folder: data for folder, data in self.data.items() if data.get("user_selected") is True}

    @staticmethod
    def get_excluded_folders(sync_folder: str, user_selected_games: Dict[str, Dict[str, Any]]) -> Set[str]:
        """Calculates top-level subfolders to skip during automated scan."""
        excluded: Set[str] = set()
        sync_folder_normalized = os.path.normcase(os.path.normpath(sync_folder))

        for data in user_selected_games.values():
            if "exe_path" in data:
                exe_path = os.path.normcase(os.path.normpath(data["exe_path"]))
                if exe_path.startswith(sync_folder_normalized + os.sep):
                    rel_path = os.path.relpath(os.path.dirname(exe_path), sync_folder_normalized)
                    if rel_path in ("", os.curdir):
                        continue  # executable directly in the sync folder: no game folder to skip
                    top_subfolder = rel_path.split(os.sep)[0]
                    excluded.add(top_subfolder.lower())

        return excluded


def is_launchable(entry: Dict[str, Any]) -> bool:
    """True when a registered game can get a Steam shortcut.

    Its executable must exist, and a game identified automatically must not point to an
    installer or tool (older versions could register a GOG installer or an uninstaller).
    A game added by the user keeps its executable whatever it is called. Entries that
    are not launchable stay in the database as a record; they just get no shortcut.
    """
    exe = os.path.expanduser(str(entry.get("exe_path") or ""))
    if not exe or not os.path.exists(exe):
        return False
    return bool(entry.get("user_selected")) or not is_installer_executable(exe)


def keep_known_executable(
    folder: str, previous: Optional[Dict[str, Any]], found: Dict[str, Any]
) -> Dict[str, Any]:
    """Keeps the executable a registered game already had, while it is still valid.

    The Steam shortcut AppID is derived from the executable path, and Proton keeps one
    prefix per AppID. If a later identification chose another executable of the same
    game (better heuristics, a new ``*.console.exe`` next to the old one...), the old
    shortcut would stay, since its executable still exists, next to a new one with a
    new prefix. The previous executable is therefore kept while it exists, lies in the
    same game folder and is not an installer or tool.
    """
    old = (previous or {}).get("exe_path") or ""
    new = found.get("exe_path") or ""
    if not old or not new or old == new:
        return found
    if not os.path.isfile(old) or is_ignored_executable(os.path.splitext(os.path.basename(old))[0]):
        return found
    game_dir = next((p for p in Path(new).parents if p.name == folder), None)
    if game_dir is None or game_dir not in Path(old).parents:
        return found
    logger.info(f"{folder}: keeping executable {old} (identification found {new})")
    return {**found, "exe_path": old}


def load_user_selected_games(
    db: Optional[UserStateDatabase] = None,
) -> Dict[str, Dict[str, Any]]:
    """Convenience helper to retrieve confirmed games from user state."""
    return GameDataManager(db).get_user_selected_games()


def get_excluded_folders(sync_folder: str, user_selected_games: Dict[str, Dict[str, Any]]) -> Set[str]:
    """Convenience helper to compute excluded subfolders."""
    return GameDataManager.get_excluded_folders(sync_folder, user_selected_games)


def main():
    from nosteam2steam import ui
    from nosteam2steam.i18n import _
    from nosteam2steam.identification.identifier import run_identification

    with ui.progress_dialog("NoSteam2Steam", _("Searching for games on the system...")) as progress:
        start_time = time.time()

        logger.info("Retrieving initial data...")
        progress.update(_("Identifying installed titles..."))
        associate_data = run_identification()

        manager = GameDataManager()
        existing_data = manager.data

        to_enhance = {}
        cached_enhanced = {}
        for folder, gdata in associate_data.items():
            gdata = keep_known_executable(folder, existing_data.get(folder), gdata)
            gname = gdata.get("game_name", "")
            existing_entry = existing_data.get(folder) or next(
                (v for v in existing_data.values() if v.get("name") == gname), None
            )
            if (
                existing_entry
                and existing_entry.get("banner_url")
                and existing_entry.get("coverart")
                and existing_entry.get("providers")
            ):
                merged = existing_entry.copy()
                merged["exe_path"] = gdata.get("exe_path", merged.get("exe_path", ""))
                merged["files"] = gdata.get("files", merged.get("files", {}))
                if gdata.get("gbm_config"):
                    merged["gbm_config"] = gdata["gbm_config"]
                cached_enhanced[folder] = merged
            else:
                to_enhance[folder] = gdata

        if to_enhance:
            logger.info(f"Enhancing {len(to_enhance)} new/unindexed games with Lutris information...")
            progress.update(_("Consulting catalog and metadata..."))
            enhancer = LutrisDataEnhancer(to_enhance)
            newly_enhanced = enhancer.enhance_with_lutris_data()
            cached_enhanced.update(newly_enhanced)
        else:
            logger.info("All discovered games already possess complete cached metadata.")

        logger.info("Updating database...")
        progress.update(_("Saving game catalog..."))
        manager.update_data(cached_enhanced)
        manager.save_data()

        elapsed = time.time() - start_time
        logger.info(f"Process completed in {elapsed:.2f} seconds")
        logger.info(f"Total games processed: {len(cached_enhanced)}")
        return {"identified": len(cached_enhanced)}


if __name__ == "__main__":
    main()
