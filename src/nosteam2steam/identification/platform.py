"""Local platform identification detector for Steam, GOG, and emulator configurations."""

import json
import logging
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from nosteam2steam.identification.heuristics import clean_folder_name, find_best_exe_in_folder
from nosteam2steam.identification.manifests import ManifestRepository
from nosteam2steam.identification.scanner import (
    DirectoryCache,
    explore_directory_tree,
    select_best_path,
    sort_launch_paths,
)

logger = logging.getLogger(__name__)

STEAM_PATTERNS = [
    re.compile(r"appid\s*=\s*(\d{3,})", re.IGNORECASE),
    re.compile(r"#\s*appid\s*[\r\n]+\s*id\s*=\s*(\d{3,})", re.IGNORECASE),
]

# App ids that say nothing about the game: 480 is Valve's "Spacewar" test app, which
# Steam emulators and unreleased builds put in steam_appid.txt by default. Looking it up
# would name every such game "Spacewar".
PLACEHOLDER_STEAM_APPIDS = frozenset({"480"})

# Config files searched for an App ID; larger files are game data, not configuration.
_CONFIG_EXTENSIONS = (".ini", ".txt", ".cfg", ".json")
_MAX_CONFIG_SIZE = 1024 * 1024


class PlatformDetector:
    """Detects platform-specific metadata files (steam_appid.txt, goggame-*.info, emulator configs)."""

    @staticmethod
    def _detect_explicit_manifest(items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        for item in items:
            if item.get("type") != "file":
                continue
            path_str = str(item.get("path", ""))
            name_lower = os.path.basename(path_str).lower()

            if name_lower.startswith("goggame-") and name_lower.endswith(".info"):
                if info := PlatformDetector.handle_gog_detection(path_str, name_lower):
                    return info
            elif name_lower == "steam_appid.txt":
                if info := PlatformDetector.handle_steam_appid_detection(path_str):
                    return info
        return None

    @staticmethod
    def _detect_shallow_config_pattern(items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        for item in items:
            if item.get("type") != "file" or int(item.get("depth", 0)) > 2:
                continue
            path_str = str(item.get("path", ""))
            name_lower = os.path.basename(path_str).lower()

            if name_lower.endswith(_CONFIG_EXTENSIONS):
                if info := PlatformDetector.handle_steam_pattern_detection(path_str):
                    return info
        return None

    @staticmethod
    def _detect_config_pattern_next_to_executables(items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """App ID patterns in config files deeper than the shallow pass, next to an executable.

        Steam emulator configs (``steam_emu.ini``...) sit next to the game's executable,
        which in Unreal games is three levels down (``<Game>/Binaries/Win64``). The first
        versions read every config file at any depth; only folders holding an executable
        are read here.
        """
        exe_dirs = {
            os.path.dirname(str(item.get("path", "")))
            for item in items
            if item.get("type") == "file" and str(item.get("path", "")).lower().endswith(".exe")
        }
        for item in items:
            if item.get("type") != "file" or int(item.get("depth", 0)) <= 2:
                continue
            path_str = str(item.get("path", ""))
            if os.path.dirname(path_str) in exe_dirs and path_str.lower().endswith(_CONFIG_EXTENSIONS):
                if info := PlatformDetector.handle_steam_pattern_detection(path_str):
                    return info
        return None

    @staticmethod
    def identify_platform(items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Scans a file list for known platform manifests (GOG, Steam, emulators)."""
        return (
            PlatformDetector._detect_explicit_manifest(items)
            or PlatformDetector._detect_shallow_config_pattern(items)
            or PlatformDetector._detect_config_pattern_next_to_executables(items)
        )

    @staticmethod
    def handle_gog_detection(file_path: str, filename: str) -> Optional[Dict[str, Any]]:
        """Extracts GOG Game ID and launch executable from goggame-*.info."""
        try:
            data = PlatformDetector.load_gog_info_file(file_path)
            if not data or not all(k in data for k in ("gameId", "rootGameId", "name")):
                return None

            if data["gameId"] != data["rootGameId"]:
                base = os.path.join(os.path.dirname(file_path), f"goggame-{data['rootGameId']}.info")
                return (
                    PlatformDetector.handle_gog_detection(base, f"goggame-{data['rootGameId']}.info")
                    if os.path.exists(base)
                    else None
                )

            exe_path = ""
            task = next((t for t in data.get("playTasks", []) if t.get("isPrimary")), None)
            if task and "path" in task:
                cand = os.path.abspath(os.path.join(os.path.dirname(file_path), task["path"]))
                if os.path.exists(cand):
                    exe_path = cand

            return {
                "platform": "gog",
                "data": {
                    "id": data["gameId"],
                    "name": str(data["name"]),
                    "path": os.path.abspath(file_path),
                    "exe_path": exe_path,
                },
            }
        except Exception as e:
            logger.error(f"Error processing {file_path}: {e}")
            return None

    @staticmethod
    def load_gog_info_file(file_path: str) -> Optional[Dict[str, Any]]:
        for enc in ("utf-8", "latin-1", "cp1252"):
            try:
                with open(file_path, "r", encoding=enc) as f:
                    return json.load(f)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
        return None

    @staticmethod
    def handle_steam_appid_detection(file_path: str) -> Optional[Dict[str, Any]]:
        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                if (appid := f.read().strip()).isdigit():
                    return {"platform": "steam", "data": {"appid": appid, "source_file": file_path}}
        except (IOError, UnicodeDecodeError) as e:
            logger.error(f"Error reading {file_path}: {e}")
        return None

    @staticmethod
    def handle_steam_pattern_detection(file_path: str) -> Optional[Dict[str, Any]]:
        try:
            if os.path.getsize(file_path) > _MAX_CONFIG_SIZE:
                return None
            content = ""
            for enc in ("utf-8", "latin-1"):
                try:
                    with open(file_path, "r", encoding=enc) as f:
                        content = f.read()
                    break
                except UnicodeDecodeError:
                    continue

            if file_path.lower().endswith(".json"):
                try:
                    if appid := PlatformDetector.find_appid_in_json(json.loads(content)):
                        return {"platform": "steam", "data": {"appid": appid, "source_file": file_path}}
                except json.JSONDecodeError:
                    pass

            for pattern in STEAM_PATTERNS:
                if match := pattern.search(content):
                    return {"platform": "steam", "data": {"appid": match.group(1), "source_file": file_path}}
        except Exception as e:
            logger.error(f"Error processing {file_path}: {e}")
        return None

    @staticmethod
    def find_appid_in_json(obj: Any) -> Optional[str]:
        if isinstance(obj, dict):
            if "appid" in obj:
                val = str(obj["appid"]).split(".")[0].strip()
                if val.isdigit() and len(val) >= 3:
                    return val
            for v in obj.values():
                if res := PlatformDetector.find_appid_in_json(v):
                    return res
        elif isinstance(obj, list):
            for item in obj:
                if res := PlatformDetector.find_appid_in_json(item):
                    return res
        return None


def _resolve_steam_probe_exe(
    meta: Optional[Dict[str, Any]], folder_path: str, game_name: str
) -> Optional[str]:
    if meta and "launch" in meta:
        for rel in sort_launch_paths(meta["launch"]):
            if cand := select_best_path(rel.replace("<base>/", ""), folder_path):
                return cand
    return find_best_exe_in_folder(folder_path, reference_name=game_name, search_subdirs=False)


def _lookup_platform_metadata(
    repository: ManifestRepository, steam_id: str, gog_id: str, names: Iterable[str] = ()
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Finds the catalogue entry of a platform match: by store id first, then by name.

    Store ids found on disk are not always in the catalogue (a playtest or regional app
    id, a game newer than the manifest, the 480 placeholder), so the title from the
    platform file and the folder name are tried next. Returns the entry and whether it
    was found by id.
    """
    meta = None
    if steam_id and steam_id not in PLACEHOLDER_STEAM_APPIDS:
        meta = repository.get_by_steam_id(steam_id)
    elif gog_id:
        meta = repository.get_by_gog_id(gog_id)
    if meta:
        return meta, True
    for name in dict.fromkeys(n for raw in names if raw for n in (raw, clean_folder_name(raw))):
        if meta := repository.get_by_name(name):
            return meta, False
    return None, False


def _build_platform_result(
    exe_path: str,
    game_name: str,
    steam_id: str,
    gog_id: str,
    meta: Optional[Dict[str, Any]],
    by_id: bool = True,
) -> Dict[str, Any]:
    meta_dict = meta or {}
    if steam_id in PLACEHOLDER_STEAM_APPIDS:
        steam_id = ""
    if not by_id:
        # Matched by name: the catalogue ids describe the game, the local ones did not resolve.
        steam_id = meta_dict.get("steam_id") or steam_id
        gog_id = meta_dict.get("gog_id") or gog_id
    res: Dict[str, Any] = {
        "exe_path": exe_path,
        "game_name": game_name,
        "steam_id": steam_id or meta_dict.get("steam_id", ""),
        "lutris_id": meta_dict.get("lutris_id", ""),
        "gog_id": gog_id or meta_dict.get("gog_id", ""),
        "files": meta_dict.get("files", {}),
    }
    if meta_dict.get("gbm_config"):
        res["gbm_config"] = meta_dict["gbm_config"]
    return res


class PlatformResolver:
    """Resolves local platform manifests (Steam appid, GOG info) to catalog metadata and executables."""

    def __init__(
        self,
        repository: ManifestRepository,
        dir_cache: Optional[DirectoryCache] = None,
        max_depth: int = 7,
    ):
        self.repository = repository
        self.dir_cache = dir_cache
        self.max_depth = max_depth

    def _probe_gog_manifest(
        self, folder_name: str, folder_path: str, entries: List[str]
    ) -> Optional[Dict[str, Any]]:
        for entry in entries:
            name_lower = entry.lower()
            if name_lower.startswith("goggame-") and name_lower.endswith(".info"):
                gog_path = os.path.join(folder_path, entry)
                if info := PlatformDetector.handle_gog_detection(gog_path, name_lower):
                    data = info["data"]
                    gog_id = data.get("id", "")
                    raw_name = data.get("name", folder_name)
                    meta, by_id = _lookup_platform_metadata(self.repository, "", gog_id, (raw_name, folder_name))
                    game_name = (meta.get("game_name") if meta else None) or raw_name
                    known_exe = data.get("exe_path", "")
                    if known_exe and os.path.exists(known_exe):
                        return _build_platform_result(known_exe, game_name, "", gog_id, meta, by_id)
        return None

    def _probe_steam_appid(
        self, folder_name: str, folder_path: str, entries: List[str]
    ) -> Optional[Dict[str, Any]]:
        for entry in entries:
            if entry.lower() != "steam_appid.txt":
                continue
            appid_path = os.path.join(folder_path, entry)
            info = PlatformDetector.handle_steam_appid_detection(appid_path)
            if not info:
                continue
            steam_id = info["data"]["appid"]
            meta, by_id = _lookup_platform_metadata(self.repository, steam_id, "", (folder_name,))
            game_name = (meta.get("game_name") if meta else None) or folder_name
            exe_path = _resolve_steam_probe_exe(meta, folder_path, game_name)
            if exe_path:
                return _build_platform_result(exe_path, game_name, steam_id, "", meta, by_id)
        return None

    def _fast_probe(self, folder_name: str, folder_path: str) -> Optional[Dict[str, Any]]:
        """Quickly probes root folder (depth 0) for platform files without full recursion."""
        try:
            entries = os.listdir(folder_path)
        except OSError:
            return None

        gog_result = self._probe_gog_manifest(folder_name, folder_path, entries)
        if gog_result:
            return gog_result

        return self._probe_steam_appid(folder_name, folder_path, entries)

    def resolve(
        self,
        folder_name: str,
        folder_path: str,
        items: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        if items is None:
            if fast_match := self._fast_probe(folder_name, folder_path):
                return fast_match
            items = explore_directory_tree(folder_path, dir_cache=self.dir_cache, max_depth=self.max_depth)

        info = PlatformDetector.identify_platform(items)
        if not info:
            return None

        platform, data = info["platform"], info["data"]
        steam_id = data.get("appid", "") if platform == "steam" else ""
        gog_id = data.get("id", "") if platform == "gog" else ""
        raw_name = data.get("name", os.path.basename(folder_path))

        meta, by_id = _lookup_platform_metadata(self.repository, steam_id, gog_id, (raw_name, folder_name))
        game_name = (meta.get("game_name") if meta else None) or raw_name
        exe_path = self._resolve_binary(folder_path, meta, game_name, data, items)

        if not exe_path:
            return None

        return _build_platform_result(exe_path, game_name, steam_id, gog_id, meta, by_id)

    @staticmethod
    def _resolve_binary(
        folder_path: str,
        meta: Optional[Dict[str, Any]],
        game_name: str,
        platform_data: Dict[str, Any],
        items: List[Dict[str, Any]],
    ) -> Optional[str]:
        known_exe = platform_data.get("exe_path", "")
        if known_exe and os.path.exists(known_exe):
            return known_exe

        if meta and "launch" in meta:
            for rel in sort_launch_paths(meta["launch"]):
                if candidate := select_best_path(rel.replace("<base>/", ""), folder_path):
                    return candidate

        search_subdirs = platform_data.get("platform") == "steam"
        return find_best_exe_in_folder(
            folder_path, reference_name=game_name, search_subdirs=search_subdirs, items_to_search=items
        )
