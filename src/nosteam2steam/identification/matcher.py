"""Fuzzy title matching and executable heuristic detection subsystem."""

import logging
import os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from nosteam2steam.config import (
    ASSET_DIRS,
    DEFAULT_SYNC_FOLDER,
    IGNORED_DIRS,
    INDEX_DIR,
    XML_FILE,
    YAML_FILE,
)
from nosteam2steam.identification.candidates import CandidateResolver
from nosteam2steam.identification.data_manager import GameDataManager
from nosteam2steam.identification.manifests import ManifestRepository
from nosteam2steam.identification.platform import PlatformResolver
from nosteam2steam.identification.scanner import (
    DirectoryCache,
    explore_directory_tree,
    process_root_folder,
)

logger = logging.getLogger(__name__)


class GameMatcher:
    """Orchestrates game discovery, platform extraction, and manifest resolution."""

    def __init__(
        self,
        sync_folder: str = DEFAULT_SYNC_FOLDER,
        xml_file: str = XML_FILE,
        yaml_file: str = YAML_FILE,
        indexes: Optional[Any] = None,
        max_depth: int = 7,
    ):
        self.sync_folder = sync_folder
        self.xml_file = xml_file
        self.yaml_file = yaml_file
        self.max_depth = max_depth
        self.dir_cache = DirectoryCache()
        self.matches: Dict[str, Dict[str, Any]] = {}

        if isinstance(indexes, ManifestRepository):
            self.repository = indexes
        elif indexes is not None:
            self.repository = ManifestRepository(INDEX_DIR, preloaded=indexes)
        else:
            from nosteam2steam.identification.manifests import get_manifest_repository

            self.repository = get_manifest_repository(INDEX_DIR)
        self.platform_resolver = PlatformResolver(
            repository=self.repository,
            dir_cache=self.dir_cache,
            max_depth=self.max_depth,
        )
        self.candidate_resolver = CandidateResolver(
            repository=self.repository,
            sync_folder=self.sync_folder,
            dir_cache=self.dir_cache,
            max_depth=self.max_depth,
        )

    @property
    def indexes(self) -> ManifestRepository:
        """Exposes manifest indexes for backward-compatibility."""
        return self.repository

    def associate_exes_with_ids(self) -> Dict[str, Dict[str, Any]]:
        """Scans sync directory and maps subfolders to game metadata and executables."""
        if not os.path.exists(self.sync_folder):
            logger.error(f"Game directory '{self.sync_folder}' does not exist or cannot be accessed.")
            return {}

        data_manager = GameDataManager()
        user_selected = data_manager.get_user_selected_games()
        excluded = data_manager.get_excluded_folders(self.sync_folder, user_selected)
        excluded.update(IGNORED_DIRS)

        self.matches = dict(user_selected)

        folders_to_process = [
            (folder, os.path.join(self.sync_folder, folder))
            for folder in os.listdir(self.sync_folder)
            if not folder.startswith(".")
            and os.path.isdir(os.path.join(self.sync_folder, folder))
            and folder not in self.matches
            and folder.lower() not in excluded
        ]

        logger.info(f"Resolving {len(folders_to_process)} game folders via unified single-pass cascade...")
        unmatched_candidates = self._process_folders_cascade(folders_to_process)
        logger.info(f"Final matches found: {len(self.matches)}")

        if unmatched_candidates:
            self._save_unmatched_candidates(unmatched_candidates)

        return self.matches

    def _process_folders_cascade(
        self, folders_to_process: List[Tuple[str, str]]
    ) -> List[Dict[str, Any]]:
        """Executes concurrent single-pass cascade across candidate folders."""
        unmatched_candidates: List[Dict[str, Any]] = []
        with ThreadPoolExecutor() as executor:
            futures = {
                executor.submit(self._resolve_single_folder, folder, folder_path): folder
                for folder, folder_path in folders_to_process
            }

            for future in as_completed(futures):
                folder = futures[future]
                try:
                    folder_res, match, candidate = future.result()
                    if match:
                        self.matches[folder_res] = match
                    elif candidate:
                        unmatched_candidates.append(candidate)
                except Exception as e:
                    logger.error(f"Error resolving game folder {folder}: {e}")

        return unmatched_candidates

    def _resolve_single_folder(
        self, folder: str, folder_path: str
    ) -> Tuple[str, Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """Resolves a single directory through install_dir, platform, candidate, and unmatched fallback."""
        try:
            if root_matches := process_root_folder(
                folder_path, folder, self.repository.by_install_dir, self.dir_cache
            ):
                return folder, root_matches[folder], None

            if match := self.platform_resolver.resolve(folder, folder_path):
                return folder, match, None

            items = explore_directory_tree(
                folder_path, dir_cache=self.dir_cache, max_depth=self.max_depth
            )
            if match := self.candidate_resolver.resolve(folder, folder_path, items=items):
                return folder, match, None

            unmatched = self._extract_unmatched_from_items(folder, folder_path, items)
            return folder, None, unmatched
        except Exception as e:
            logger.error(f"Error processing folder {folder}: {e}")
            return folder, None, None

    @staticmethod
    def _extract_unmatched_from_items(
        folder: str, folder_path: str, items: List[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """Extracts executable candidate entries from scanned items without disk I/O."""
        exes = [
            item["path"]
            for item in items
            if item.get("type") == "file"
            and item.get("depth", 0) <= 3
            and item["path"].lower().endswith(".exe")
            and not any(
                p in os.path.basename(item["path"]).lower()
                for p in ["unins", "setup", "crash", "unitycrash", "redist"]
            )
        ]
        if not exes:
            return None
        exes.sort(key=lambda p: (len(Path(p).parts), len(Path(p).name)))
        return {
            "folder_name": folder,
            "folder_path": folder_path,
            "exe_path": exes[0],
            "all_exes": exes,
        }

    def _record_unmatched_candidates(self, unmatched_folders: List[Tuple[str, str]]) -> None:
        """Records folders and executable candidates that could not be automatically matched."""
        candidates = []
        for folder, folder_path in unmatched_folders:
            items = self.dir_cache.get_tree(folder_path, self.max_depth)
            if items is not None:
                if candidate := self._extract_unmatched_from_items(folder, folder_path, items):
                    candidates.append(candidate)
                continue

            if candidate := self._scan_folder_for_unmatched(folder, folder_path):
                candidates.append(candidate)

        if candidates:
            self._save_unmatched_candidates(candidates)

    @staticmethod
    def _scan_folder_for_unmatched(folder: str, folder_path: str) -> Optional[Dict[str, Any]]:
        exes = []
        try:
            for root, dirs, files in os.walk(folder_path):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in ASSET_DIRS]
                rel_parts = Path(root).relative_to(folder_path).parts
                if len(rel_parts) > 3:
                    dirs.clear()
                    continue
                for f in files:
                    if f.lower().endswith(".exe") and not any(
                        p in f.lower() for p in ["unins", "setup", "crash", "unitycrash", "redist"]
                    ):
                        exes.append(os.path.join(root, f))
        except OSError:
            pass

        if not exes:
            return None
        exes.sort(key=lambda p: (len(Path(p).parts), len(Path(p).name)))
        return {
            "folder_name": folder,
            "folder_path": folder_path,
            "exe_path": exes[0],
            "all_exes": exes,
        }

    @staticmethod
    def _save_unmatched_candidates(candidates: List[Dict[str, Any]]) -> None:
        """Saves unmatched candidates to UserStateDatabase."""
        if not candidates:
            return
        try:
            from nosteam2steam.user_state import get_user_state_db

            get_user_state_db().save_unmatched_candidates(candidates)
            logger.info(f"Recorded {len(candidates)} unmatched candidate titles to UserStateDatabase")
        except Exception as e:
            logger.debug(f"Could not save unmatched candidates to SQLite: {e}")
