"""Keeps the manifest stored in each archive importable by Game Backup Monitor (GBM).

GBM (``mgrBackup.ImportBackupFiles``) reads ``_gbm_backup_metadata.xml`` with .NET's
``XmlSerializer`` and looks the game up by ``GameData/ID``. When a game with that ID
exists and its core fields differ, GBM *replaces* the user's configuration with the one
in the archive; otherwise it adds the game. ``GameData`` must therefore hold exactly
what GBM itself would use:

* games from the official GBM list carry the list's ``<Game>`` element verbatim, so
  importing them never changes a user's configuration;
* games from the Ludusavi manifest get the path GBM's own Ludusavi import produces
  (``mgrLudusavi.ConvertPath`` / ``ConvertInclude``): GBM variables, Windows separators,
  ``<base>`` made relative to the executable folder, files split into folder + FileType.
  The exact path this tool resolves is kept in ``BackupData/NoSteam2SteamSource``;
  ``XmlSerializer`` ignores unknown elements, so GBM does too.

Archives written by GBM itself are never modified: only their backup header is.
"""

import copy
import logging
import os
from pathlib import Path
import platform
from typing import Any, Dict, List, Mapping, Optional, Tuple
import xml.etree.ElementTree as ET

logger = logging.getLogger(__name__)

SOURCE_ELEMENT = "NoSteam2SteamSource"
SAVE_FIELDS = ("Path", "FolderSave", "FileType", "ExcludeList")
# UpdatedBy values of archives written by this tool before it stored the device name.
LEGACY_UPDATERS = frozenset({"GBM_PYTHON_TOOL", "NoSteam2Steam"})

OS_WINDOWS = "1"
OS_LINUX = "2"

_official_cache: Dict[Tuple[str, int], List[ET.Element]] = {}


def device_name() -> str:
    """Name written to ``BackupData/UpdatedBy``; GBM writes the computer name there too."""
    return platform.node() or "NoSteam2Steam"


# --------------------------------------------------------------------------- official list


def _official_list_path() -> Path:
    from nosteam2steam.config import XML_FILE

    return Path(XML_FILE)


def _official_games() -> List[ET.Element]:
    path = _official_list_path()
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return []
    games = _official_cache.get(key)
    if games is None:
        try:
            games = list(ET.parse(path).getroot().iter("Game"))
        except (OSError, ET.ParseError) as e:
            logger.debug(f"Cannot read the official GBM list {path}: {e}")
            return []
        _official_cache.clear()
        _official_cache[key] = games
    return games


def official_game_data(gbm_id: Optional[str]) -> Optional[ET.Element]:
    """The official GBM list's ``<Game>`` element for ``gbm_id`` (a copy), if any."""
    if not gbm_id:
        return None
    for game in _official_games():
        if game.findtext("ID") == gbm_id:
            return copy.deepcopy(game)
    return None


def _official_match(game: ET.Element, save_fields: Dict[str, str]) -> Optional[ET.Element]:
    """Official configuration for this game: same ID, or same name and process with the
    same save fields (a Ludusavi-derived game GBM users already have under its GBM ID)."""
    official = official_game_data(game.findtext("ID"))
    if official is not None:
        return official if _fields(official) == save_fields else None
    name = (game.findtext("Name") or "").strip().lower()
    process = (game.findtext("ProcessName") or "").strip().lower()
    for candidate in _official_games():
        if (
            (candidate.findtext("Name") or "").strip().lower() == name
            and (candidate.findtext("ProcessName") or "").strip().lower() == process
            and _fields(candidate) == save_fields
        ):
            return copy.deepcopy(candidate)
    return None


# --------------------------------------------------------------------------- path conversion


def _relative_base(exe_path: Optional[str], install_dir: Optional[str]) -> Optional[str]:
    """``<base>`` (install folder) relative to the executable folder, as GBM resolves it."""
    if not exe_path:
        return None
    from nosteam2steam.backup.path_converter import PathConverter

    exe_dir = Path(exe_path).parent
    base = PathConverter._resolve_base_path(exe_path, install_dir)
    if base is None:
        return None
    relative = os.path.relpath(base, exe_dir)
    return "" if relative == "." else relative


def _convert_store_user_id(path: str) -> str:
    """GBM's Steam rules for ``<root>`` / ``<storeUserId>`` (``mgrLudusavi.ConvertPath``)."""
    if "%Steam%" in path and "<storeUserId>" in path:
        return path.replace("<storeUserId>", "%SteamID3%")
    if "/<storeUserId>" in path:
        return path[: path.index("/<storeUserId>")]
    if "<storeUserId>." in path:
        return path.replace("<storeUserId>.", "*.")
    if "<storeUserId>" in path:
        head = path[: path.index("<storeUserId>")]
        return head[: head.rfind("/")] if "/" in head else ""
    return path


def gbm_save_fields(
    path: str,
    *,
    is_folder: bool,
    os_code: str = OS_WINDOWS,
    file_type: str = "",
    exe_path: Optional[str] = None,
    install_dir: Optional[str] = None,
) -> Tuple[str, bool, str]:
    """Converts a Ludusavi-style save path to GBM's ``(Path, FolderSave, FileType)``."""
    from nosteam2steam.steam.environment import STEAM_ROOT

    text = path.replace("\\", "/")
    if text.startswith("<base>"):
        rest = text[len("<base>") :].lstrip("/")
        prefix = _relative_base(exe_path, install_dir) or ""
        text = "/".join(part for part in (prefix.replace("\\", "/"), rest) if part)

    steam_root = str(STEAM_ROOT)
    if text.startswith(steam_root):
        text = "%Steam%" + text[len(steam_root) :]
    text = text.replace("<root>", "%Steam%")
    text = _convert_store_user_id(text)

    if os_code == OS_LINUX:
        for old, new in (
            ("<home>", "~"),
            ("<xdgData>", "${XDG_DATA_HOME}"),
            ("<xdgConfig>", "${XDG_CONFIG_HOME}"),
            ("$XDG_DATA_HOME", "${XDG_DATA_HOME}"),
            ("$XDG_CONFIG_HOME", "${XDG_CONFIG_HOME}"),
        ):
            text = text.replace(old, new)
        separator = "/"
    else:
        # <winPublic> is the Public user folder; GBM only knows its Documents folder.
        for old, new in (
            ("<winPublic>/Documents", "%COMMONDOCUMENTS%"),
            ("%PUBLIC%/Documents", "%COMMONDOCUMENTS%"),
            ("<winPublic>", "%COMMONDOCUMENTS%/.."),
            ("%PUBLIC%", "%COMMONDOCUMENTS%/.."),
            # Absolute Ludusavi paths: GBM has no user-name variable, only %USERPROFILE%.
            ("C:/Users/<osUserName>", "%USERPROFILE%"),
            ("<winDir>", "C:/Windows"),
            ("<home>", "%USERPROFILE%"),
            ("<winAppData>", "%APPDATA%"),
            ("<winLocalAppDataLow>", "%USERPROFILE%/AppData/LocalLow"),
            ("<winLocalAppData>", "%LOCALAPPDATA%"),
            ("<winDocuments>", "%USERDOCUMENTS%"),
            ("<winProgramData>", "%PROGRAMDATA%"),
        ):
            text = text.replace(old, new)
        separator = "\\"

    if not is_folder and not file_type:
        head, _, name = text.rpartition("/")
        text, file_type = head, name
    return text.replace("/", separator), is_folder, file_type


# --------------------------------------------------------------------------- manifest


def written_by_this_tool(root: ET.Element, layout_element: str) -> bool:
    backup = root.find("BackupData")
    if backup is None:
        return False
    return backup.find(layout_element) is not None or (backup.findtext("UpdatedBy") or "") in LEGACY_UPDATERS


def _fields(element: ET.Element) -> Dict[str, str]:
    values = {name: element.findtext(name) or "" for name in SAVE_FIELDS}
    values["FolderSave"] = values["FolderSave"].strip().lower()
    return values


def _set_text(parent: ET.Element, tag: str, value: str) -> None:
    element = parent.find(tag)
    if element is None:
        element = ET.SubElement(parent, tag)
    element.text = value or None


def _needs_conversion(path: str, os_code: str) -> bool:
    if "<winreg" in path.lower():
        return False  # registry saves: GBM keeps those as standalone .reg files
    if "<" in path or path.startswith("/") or "$XDG" in path:
        return True
    return os_code != OS_LINUX and "/" in path


def make_gbm_native(root: ET.Element, metadata: Mapping[str, Any]) -> None:
    """Rewrites ``GameData`` of an archive written by this tool so that GBM can import it.

    ``metadata`` may carry ``exe_path`` / ``install_dir`` to express ``<base>`` relative to
    the executable folder; without them an existing conversion is left as it is.
    """
    game = root.find("GameData")
    backup = root.find("BackupData")
    if game is None or backup is None:
        return

    source = backup.find(SOURCE_ELEMENT)
    current = _fields(source if source is not None else game)
    os_code = (game.findtext("OS") or OS_WINDOWS).strip()

    converted = dict(current)
    if _needs_conversion(current["Path"], os_code):
        if source is not None and not metadata.get("exe_path"):
            converted = _fields(game)  # keep the conversion made when the executable was known
        else:
            path, folder_save, file_type = gbm_save_fields(
                current["Path"],
                is_folder=current["FolderSave"] != "false",
                os_code=os_code,
                file_type=current["FileType"],
                exe_path=metadata.get("exe_path"),
                install_dir=metadata.get("install_dir"),
            )
            converted.update(Path=path, FolderSave="true" if folder_save else "false", FileType=file_type)

    if converted != current and source is None:
        source = ET.SubElement(backup, SOURCE_ELEMENT)
        for name in SAVE_FIELDS:
            ET.SubElement(source, name).text = current[name] or None
    elif converted == current and source is not None:
        backup.remove(source)

    official = _official_match(game, converted)
    if official is not None:
        for child in list(game):
            game.remove(child)
        game.extend(list(official))
        return

    _set_text(game, "Path", converted["Path"])
    _set_text(game, "FolderSave", converted["FolderSave"])
    _set_text(game, "FileType", converted["FileType"])


def source_fields(root: ET.Element) -> Optional[Dict[str, str]]:
    """The save fields this tool resolves (``NoSteam2SteamSource``), when stored."""
    backup = root.find("BackupData")
    source = backup.find(SOURCE_ELEMENT) if backup is not None else None
    return _fields(source) if source is not None else None


def update_backup_header(backup: ET.Element, game: Optional[ET.Element]) -> None:
    """Marks an archive of a differential GBM game as a full (parent) backup."""
    if game is not None and (game.findtext("Differential") or "").strip().lower() == "true":
        _set_text(backup, "IsDifferentialParent", "true")
        _set_text(backup, "DifferentialParent", "")


__all__ = [
    "SOURCE_ELEMENT",
    "device_name",
    "gbm_save_fields",
    "make_gbm_native",
    "official_game_data",
    "source_fields",
    "update_backup_header",
    "written_by_this_tool",
]
