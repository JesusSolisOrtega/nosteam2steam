import logging
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from nosteam2steam.identification.paths import path_exists_case_insensitive
from nosteam2steam.steam.environment import STEAM_COMPATDATA_DIR, STEAM_ROOT, get_all_compatdata_dirs, get_current_user

logger = logging.getLogger(__name__)

# The system drive prefix of an absolute Windows path; under Proton it is the prefix's drive_c.
_SYSTEM_DRIVE = re.compile(r"^[Cc]:[\\/]*")


class PathConverter:
    CONVERSION_MAP = {
        # Windows (Proton)
        "<winAppData>": ("users/steamuser/AppData/Roaming", "%APPDATA%"),
        "<winLocalAppData>": ("users/steamuser/AppData/Local", "%LOCALAPPDATA%"),
        "<winLocalAppDataLow>": ("users/steamuser/AppData/LocalLow", "%USERPROFILE%\\AppData\\LocalLow"),
        "<winDocuments>": ("users/steamuser/Documents", "%USERDOCUMENTS%"),
        "<winPublic>": ("users/Public", "%PUBLIC%"),
        # Wine keeps the ProgramData folder at drive_c/ProgramData, not under users/Public.
        "<winProgramData>": ("ProgramData", "%PROGRAMDATA%"),
        "<winDir>": ("windows", "%WINDIR%"),
        # Ludusavi writes some paths as C:/Users/<osUserName>/...; the Proton user is steamuser.
        "<osUserName>": ("steamuser", "%USERNAME%"),
        # Linux (Native)
        "<xdgData>": (".local/share", "$XDG_DATA_HOME"),
        "<xdgConfig>": (".config", "$XDG_CONFIG_HOME"),
        "<xdgDataHome>": (".local/share", "$XDG_DATA_HOME"),
        "<xdgConfigHome>": (".config", "$XDG_CONFIG_HOME"),
        "<xdgStateHome>": (".local/state", "$XDG_STATE_HOME"),
    }

    # Extensions that identify a Windows executable
    WINDOWS_EXECUTABLE_EXTS = {".exe", ".dll", ".bat", ".cmd"}

    @staticmethod
    def _is_windows_game(game_data):
        exe_path = game_data.get("exe_path")
        if not exe_path:
            return False
        return Path(exe_path).suffix.lower() in PathConverter.WINDOWS_EXECUTABLE_EXTS

    @staticmethod
    def _should_process_path(path_info, tags, game_data=None):
        """Whether a Ludusavi path holds saves of this game: not a configuration-only path,
        and, for a Windows game, not one the manifest restricts to Linux or macOS. The OS
        check also applies to untagged paths (3737 of them in the manifest): the Linux
        variant of ``<home>/...`` is the user's real home, where the native version of
        the same game keeps its own saves."""
        tags_set = set(tags or [])
        if tags_set == {"config"}:
            logger.debug(f"Filtered by tags - Configuration only: {path_info}")
            return False

        if game_data and PathConverter._is_windows_game(game_data):
            when_conditions = path_info.get("when", [])
            if when_conditions:
                has_any_os_condition = False
                has_windows_os = False

                for cond in when_conditions:
                    if "os" in cond:
                        has_any_os_condition = True
                        if cond["os"].lower() == "windows":
                            has_windows_os = True
                            break

                if has_any_os_condition and not has_windows_os:
                    logger.debug(f"Filtered by OS - Not Windows: {path_info}")
                    return False

        return True

    @staticmethod
    def get_proton_path(game_id):
        if not game_id:
            logger.warning("Attempt to get Proton path without game_id")
            return None

        # 1. Check primary compatdata path
        primary = STEAM_COMPATDATA_DIR / str(game_id) / "pfx" / "drive_c"
        if primary.exists():
            return primary

        # 2. Check alternate Steam library folders and package systems (Flatpak / Snap / secondary storage)
        try:
            for compat_dir in get_all_compatdata_dirs():
                candidate = compat_dir / str(game_id) / "pfx" / "drive_c"
                if candidate.exists():
                    return candidate
        except Exception as e:
            logger.debug(f"Error checking alternate compatdata dirs: {e}")

        return primary

    @staticmethod
    def _resolve_registry_path(
        original_path: str, game_id: Optional[str]
    ) -> Optional[List[Dict[str, Any]]]:
        if any(r in original_path.lower() for r in ["<winregistry>", "<winreg>"]):
            if game_id:
                proton_path = PathConverter.get_proton_path(game_id)
                if proton_path:
                    pfx_dir = proton_path.parent
                    return [{"physical_path": pfx_dir, "meta_path": original_path, "system": "windows_registry"}]
            return []
        return None

    @staticmethod
    def _determine_target_systems(original_path: str, system: str = "auto") -> List[str]:
        if system != "auto":
            return [system]
        if _DRIVE_LETTER.match(original_path):
            return ["windows"]  # resolved on Linux it would hang off the working directory
        systems = []
        if any(v in original_path for v in ["<win", "%APPDATA%"]):
            systems.append("windows")
        if any(v in original_path for v in ["<xdg", "$XDG_"]):
            systems.append("linux")
        return systems if systems else ["windows", "linux"]

    @staticmethod
    def _install_folder(exe_path: Optional[str], install_dir: Optional[str]) -> Optional[Path]:
        """The ancestor of the executable that is the game's folder: the one named like the
        game's key, else one the key adds a ``" (...)"`` suffix to. Folder names shared by
        two sync folders (``"<folder> (<sync folder>)"``) and games added by hand from the
        folder of another one (``"<folder> (<title>)"``) get such keys."""
        if not exe_path or not install_dir:
            return None
        parents = Path(exe_path).parents
        for parent in parents:
            if parent.name == install_dir:
                return parent
        if install_dir.endswith(")"):
            for parent in parents:
                if parent.name and install_dir.startswith(f"{parent.name} ("):
                    return parent
        return None

    @staticmethod
    def _resolve_base_path(exe_path: Optional[str], install_dir: Optional[str]) -> Optional[Path]:
        """Ludusavi's ``<base>``: the game's folder, else the executable's folder."""
        if not exe_path:
            return None
        return PathConverter._install_folder(exe_path, install_dir) or Path(exe_path).parent

    @staticmethod
    def _game_folder_name(exe_path: Optional[str], install_dir: Optional[str]) -> str:
        """Ludusavi's ``<game>``, the name of the game's folder (``<base>`` is
        ``<root>/<game>``): the folder found for the key, else the key, else the
        executable's name."""
        folder = PathConverter._install_folder(exe_path, install_dir)
        if folder is not None:
            return folder.name
        return install_dir if install_dir else Path(exe_path).stem if exe_path else ""

    @staticmethod
    def _substitute_path_placeholders(
        original_path: str,
        system_obj: str,
        game_data: Dict[str, Any],
        base_path: Optional[Path],
    ) -> Tuple[str, str]:
        game_id = game_data.get("app_id_short")
        install_dir = game_data.get("install_dir")
        exe_path = game_data.get("exe_path")

        replacements = {
            "<base>": (str(base_path) if base_path else "", "<base>"),
            "<game>": (PathConverter._game_folder_name(exe_path, install_dir), "<game>"),
            "<root>": (
                str(STEAM_ROOT) if system_obj == "windows" else "",
                str(STEAM_ROOT) if system_obj == "windows" else "<root>",
            ),
            "<home>": (
                str("users/steamuser") if system_obj == "windows" else str(Path.home()),
                str("%USERPROFILE%") if system_obj == "windows" else "<home>",
            ),
            "<storeGameId>": (str(game_id) if game_id else "", "<storeGameId>"),
            "<storeUserId>": ("<storeUserId>", "<storeUserId>"),
        }

        physical_path = original_path
        meta_path = original_path

        for var, (physical, meta) in {**PathConverter.CONVERSION_MAP, **replacements}.items():
            if var in physical_path:
                physical_path = physical_path.replace(var, physical)
                meta_path = meta_path.replace(var, meta)

        physical_path = physical_path.replace("\\", "/")
        return physical_path, meta_path

    @staticmethod
    def _resolve_physical_target(
        physical_path: str,
        original_path: str,
        system_obj: str,
        proton_path: Optional[Path],
    ) -> Optional[Path]:
        try:
            if system_obj == "windows" and proton_path:
                if not (
                    physical_path.startswith(str(proton_path))
                    or original_path.startswith("<base>")
                    or original_path.startswith("<root>")
                ):
                    # Absolute Ludusavi paths ("C:/Program Files/...") live in drive_c.
                    physical_path = _SYSTEM_DRIVE.sub("", physical_path)
                    if physical_path.startswith("drive_c/"):
                        physical_path = physical_path[8:]
                    return (proton_path / physical_path).resolve()
                return Path(physical_path).resolve()
            return Path(physical_path).expanduser().resolve()
        except Exception as e:
            logger.debug(f"Error resolving path {physical_path}: {str(e)}")
            return None

    @staticmethod
    def expand_path(original_path, game_data=None, system="auto"):
        if not game_data:
            logger.warning("Attempt to expand path without game_data")
            return []

        game_id = game_data.get("app_id_short")
        registry_res = PathConverter._resolve_registry_path(original_path, game_id)
        if registry_res is not None:
            return registry_res

        systems = PathConverter._determine_target_systems(original_path, system)
        results = []
        base_path = None
        exe_path = game_data.get("exe_path")
        install_dir = game_data.get("install_dir")

        for system_obj in systems:
            if system_obj == "windows" and not game_id:
                logger.debug(f"Windows game without ID, skipping: {original_path}")
                continue

            proton_path = PathConverter.get_proton_path(game_id) if system_obj == "windows" and game_id else None

            if exe_path and not base_path:
                base_path = PathConverter._resolve_base_path(exe_path, install_dir)

            physical_path, meta_path = PathConverter._substitute_path_placeholders(
                original_path, system_obj, game_data, base_path
            )

            final_path = PathConverter._resolve_physical_target(
                physical_path, original_path, system_obj, proton_path
            )

            if final_path:
                results.append({"physical_path": final_path, "meta_path": meta_path, "system": system_obj})

            if original_path.startswith("<base>"):
                break
        return results

    @staticmethod
    def _resolve_symlink_safe(path: Path) -> Optional[Path]:
        try:
            if path.is_symlink():
                return path.resolve()
            return path
        except (OSError, RuntimeError) as e:
            logger.debug(f"Error resolving symlink {path}: {str(e)}")
            return None

    @staticmethod
    def _expand_store_user_id(variant: Dict[str, Any], path: Path) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        parent = path.parent
        pattern = r"\d{3,}"
        if parent.exists():
            for child in parent.iterdir():
                if child.is_dir() and re.fullmatch(pattern, child.name):
                    new_path = parent / child.name / path.name
                    if new_path.exists():
                        results.append(
                            {
                                "path": new_path,
                                "meta": variant["meta_path"].replace("<storeUserId>", child.name),
                                "system": variant["system"],
                            }
                        )
        return results

    @staticmethod
    def _resolve_wildcard_or_ci_path(variant: Dict[str, Any], path: Path) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        if "*" in str(path):
            parent_dir = path.parent
            if not parent_dir.exists():
                if ci_parent := path_exists_case_insensitive(str(parent_dir)):
                    parent_dir = Path(ci_parent)
            if parent_dir.exists():
                for match in parent_dir.glob(path.name):
                    if match.exists():
                        results.append(
                            {"path": match, "meta": variant["meta_path"], "system": variant["system"]}
                        )
        elif path.exists():
            results.append({"path": path, "meta": variant["meta_path"], "system": variant["system"]})
        elif ci_resolved := path_exists_case_insensitive(str(path)):
            ci_path = Path(ci_resolved)
            if ci_path.exists():
                results.append({"path": ci_path, "meta": variant["meta_path"], "system": variant["system"]})
        return results

    @staticmethod
    def search_paths(original_path, game_data=None):
        if not game_data:
            return []

        file_info = game_data.get("files", {}).get(original_path, {})
        tags = file_info.get("tags", [])

        if not PathConverter._should_process_path(file_info, tags, game_data):
            logger.debug(f"Path filtered by conditions: {original_path}")
            return []

        variants = PathConverter.expand_path(original_path, game_data)
        results = []

        for variant in variants:
            path = PathConverter._resolve_symlink_safe(variant["physical_path"])
            if not path:
                continue

            if "<storeUserId>" in str(path):
                results.extend(PathConverter._expand_store_user_id(variant, path))
            else:
                results.extend(PathConverter._resolve_wildcard_or_ci_path(variant, path))

        logger.debug(f"Found {len(results)} variants for {original_path}")
        return results

    @staticmethod
    def process_game_entry(game_data):
        if not game_data.get("files"):
            logger.debug(f"Game {game_data.get('app_id_short', '')} has no defined paths")
            return []

        processed_paths = []

        for original_path, info in game_data.get("files", {}).items():
            if not PathConverter._should_process_path(info, info.get("tags", []), game_data):
                continue

            for result in PathConverter.search_paths(original_path, game_data):
                processed_paths.append(
                    {
                        "physical_path": result["path"],
                        "original_path": original_path,
                        "meta_path": result["meta"],
                        "system": result["system"],
                        "tags": info.get("tags", []),
                        "when": info.get("when", []),
                    }
                )
        if len(processed_paths) > 1:
            logger.info(f"Processed {len(processed_paths)} valid paths for {game_data.get('app_id_short', '')}")
        return processed_paths

    @staticmethod
    def search_saves_on_alternative_appids(game_data, alternative_appids):
        if not game_data or not alternative_appids:
            logger.warning("Alternative search without sufficient data")
            return []

        processed_paths = []
        original_appid = game_data.get("app_id_short")

        for alternative_appid in alternative_appids:
            modified_game = game_data.copy()
            modified_game["app_id_short"] = alternative_appid

            try:
                paths = PathConverter.process_game_entry(modified_game)
                for path in paths:
                    path["appid_origen"] = alternative_appid
                    path["appid_actual"] = original_appid
                processed_paths.extend(paths)
            except Exception as e:
                logger.error(f"Error processing alternative appid {alternative_appid}: {str(e)}")
                continue

            if processed_paths:
                break

        return processed_paths


def _build_windows_placeholders(path: str, game_data: Dict[str, Any]) -> Dict[str, str]:
    game_id = game_data.get("app_id_short")
    exe_path = game_data.get("exe_path")
    install_dir = game_data.get("install_dir")

    base_path = None
    if exe_path and ("<base>" in path or "%BASEPATH%" in path):
        base_path = PathConverter._resolve_base_path(exe_path, install_dir)

    store_user_id = None
    if "<storeUserId>" in path or "%SteamID3%" in path:
        store_user_id = get_current_user()

    return {
        "<base>": str(base_path) if base_path else "",
        "<root>": str(STEAM_ROOT),
        "<game>": PathConverter._game_folder_name(exe_path, install_dir),
        "<storeGameId>": str(game_id) if game_id else "",
        "<storeUserId>": store_user_id if store_user_id else "*",
        "<home>": "users/steamuser",
        "%BASEPATH%": str(base_path) if base_path else "",
        "%SteamID3%": store_user_id if store_user_id else "*",
    }


def _expand_placeholders_to_windows(path: str, game_data: Dict[str, Any]) -> str:
    placeholders = _build_windows_placeholders(path, game_data)
    for ph, value in placeholders.items():
        if ph in path and not value:
            # "<base>/save" with an unknown base would silently become "/save".
            raise ValueError(f"Cannot resolve {ph} in save path {path!r}")
        path = path.replace(ph, value)
    return path


_GBM_VARIABLE = re.compile(r"%[^%/\\]+%")
_DRIVE_LETTER = re.compile(r"^[A-Za-z]:")


def is_gbm_relative_path(path: str) -> bool:
    """True for GBM save paths relative to the game's executable folder (``save``, ``..\\save``, ``""``).

    Paths with GBM or Ludusavi variables, drive letters, registry keys or Linux roots
    are not relative.
    """
    text = (path or "").strip()
    if not text:
        return True
    if "<" in text or "$" in text or _GBM_VARIABLE.search(text) or _DRIVE_LETTER.match(text):
        return False
    if text.upper().startswith("HKEY") or text.startswith(("/", "\\", "~")):
        return False
    return True


def transform_path_from_windows_to_proton(windows_path, game_data, steamdeck_path=STEAM_COMPATDATA_DIR):
    """Resolves a GBM/Ludusavi save path to an absolute path on this device.

    GBM relative paths are relative to the folder of the game's executable, as in GBM.
    Raises ``ValueError`` when the path cannot be made absolute (for example a relative
    path without a known executable or prefix): a relative result would point into the
    current working directory.
    """
    windows_path = windows_path or ""
    if is_gbm_relative_path(windows_path):
        exe_path = game_data.get("exe_path")
        if not exe_path:
            raise ValueError(f"Cannot resolve relative save path {windows_path!r} without the game's executable")
        relative = windows_path.strip().replace("\\", "/").strip("/")
        exe_dir = Path(exe_path).parent
        return Path(os.path.normpath(exe_dir / relative)) if relative else exe_dir

    expanded_path = _expand_placeholders_to_windows(windows_path, game_data)

    steam_app_id = str(game_data.get("steam_app_id") or "")
    app_id_short = str(game_data.get("app_id_short") or "")
    if steam_app_id and app_id_short:
        # A folder named after the store App ID belongs to the shortcut's ID here; digits
        # inside another name ("Game2200" for App ID 220) are left alone.
        expanded_path = re.sub(
            rf"(?<![^/\\]){re.escape(steam_app_id)}(?![^/\\])", app_id_short, expanded_path
        )

    env_vars = {
        "%USERDOCUMENTS%": "users/steamuser/Documents",
        "%USERPROFILE%": "users/steamuser",
        "%APPDATA%": "users/steamuser/AppData/Roaming",
        "%LOCALAPPDATA%": "users/steamuser/AppData/Local",
        "%PROGRAMFILES%": "Program Files",
        "%PROGRAMFILES(X86)%": "Program Files (x86)",
        "%PUBLIC%": "users/Public",
        "%PROGRAMDATA%": "ProgramData",
        "%TEMP%": "users/steamuser/AppData/Local/Temp",
        "%COMMONDOCUMENTS%": "users/Public/Documents",
        "%Steam%": "Program Files (x86)/Steam",
    }

    for var, value in env_vars.items():
        expanded_path = expanded_path.replace(var, value)

    for ph, (physical, _) in PathConverter.CONVERSION_MAP.items():
        expanded_path = expanded_path.replace(ph, physical)

    # GBM absolute paths on the system drive (drive letter C) live under drive_c.
    expanded_path = _SYSTEM_DRIVE.sub("", expanded_path)
    relative_path = Path(expanded_path.replace("\\", "/"))

    needs_proton = not (
        windows_path.startswith("<base>") or windows_path.startswith("<root>") or windows_path.startswith("%BASEPATH%")
    )

    if needs_proton and game_data.get("app_id_short"):
        game_id = str(game_data["app_id_short"])
        if steamdeck_path == STEAM_COMPATDATA_DIR:
            proton_base = PathConverter.get_proton_path(game_id)
            final_path = (proton_base / relative_path) if proton_base else (steamdeck_path / game_id / "pfx" / "drive_c" / relative_path)
        else:
            final_path = steamdeck_path / game_id / "pfx" / "drive_c" / relative_path
    else:
        final_path = relative_path

    if not final_path.is_absolute():
        raise ValueError(f"Cannot resolve save path {windows_path!r} to an absolute location")
    return final_path
