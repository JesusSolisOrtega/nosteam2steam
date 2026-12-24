from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import logging
import os
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from nosteam2steam import ui
from nosteam2steam.config import GENERIC_EXECUTABLE_STEMS, INDEX_DIR
from nosteam2steam.i18n import _
from nosteam2steam.identification.data_manager import GameDataManager
from nosteam2steam.identification.folders import load_sync_folders
from nosteam2steam.identification.heuristics import (
    GENERIC_NAMES,
    PREFIXES,
    SUFFIXES,
    clean_executable_name,
    is_ignored_executable,
    normalize_title,
    simple_match_score,
)
from nosteam2steam.identification.lutris import (
    create_lutris_session,
    format_lutris_game_data,
    provider_ids,
)
from nosteam2steam.identification.lutris import (
    search_lutris_games as _lutris_search,
)
from nosteam2steam.identification.manifests import ManifestRepository
from nosteam2steam.identification.platform import PLACEHOLDER_STEAM_APPIDS, PlatformDetector
from nosteam2steam.identification.scanner import explore_directory_tree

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


def search_lutris_games(query_name: str, session: Any = None) -> List[Dict[str, Any]]:
    """Backward-compatible wrapper querying the Lutris search API."""
    return _lutris_search(query_name, session=session)


# Lutris finds titles by the words they contain: "Witcher3" or "Darksiders 3" (listed as
# "Darksiders III") find nothing, so the title is also searched with letters and digits
# apart and without its sequel number, as the first versions did.
_LETTER_DIGIT_BOUNDARY = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")
_SEQUEL_NUMBER = re.compile(r"(?:\s+(?:[IVX]+|\d+)|(?<=[^\W\d_])\d+)$")
_MAX_QUERIES = 6


def title_search_variants(title: str, exe_path: str = "", detected_title: str = "") -> List[str]:
    """Lutris queries for a game: the typed title, the title found in the game's files and
    the executable's name, then each with letters and digits apart and without a sequel
    number."""
    variants: List[str] = []

    def add(query: str, typed: bool = False) -> None:
        query = " ".join(query.split())
        # Two letters derived from a name ("FF" from "FF7") match hundreds of titles; a
        # typed title is searched as it is ("Ys").
        if (typed or len(query) > 2) and query and query.lower() not in (v.lower() for v in variants):
            variants.append(query)

    add(title, typed=True)
    for base in (detected_title, clean_executable_name(exe_path) if exe_path else ""):
        add(base)
    for base in list(variants):
        add(_LETTER_DIGIT_BOUNDARY.sub(" ", base))
    for base in list(variants):
        add(_SEQUEL_NUMBER.sub("", base))
    return variants[:_MAX_QUERIES]


_ROMAN_VALUES = {"i": 1, "v": 5, "x": 10}
_ROMAN_NUMERAL = re.compile(r"^x{0,3}(?:ix|iv|v?i{0,3})$")


def _comparable_title(title: str) -> str:
    """A title normalized for comparison: "Darksiders III", "Darksiders 3" and
    "Darksiders3" are the same."""
    words = []
    for word in normalize_title(_LETTER_DIGIT_BOUNDARY.sub(" ", title)).split():
        if _ROMAN_NUMERAL.match(word):
            values = [_ROMAN_VALUES[c] for c in word]
            word = str(sum(-v if v < n else v for v, n in zip(values, values[1:] + [0], strict=True)))
        words.append(word)
    return " ".join(words)


def rank_lutris_results(
    results: List[Dict[str, Any]], references: List[str], store_ids: Optional[Dict[str, str]] = None
) -> List[Dict[str, Any]]:
    """Orders search results, best first, without duplicates.

    A result with the Steam or GOG ID found in the game's files comes first; then the
    title closest to the typed title, the detected title or the executable's name.
    """
    wanted = {k: v for k, v in (store_ids or {}).items() if v}
    refs = [ref for ref in (_comparable_title(r) for r in references if r) if ref]
    unique: Dict[str, Dict[str, Any]] = {}
    for result in results:
        key = str(result.get("slug") or "") or f"{result.get('name', '')}|{result.get('year', '')}"
        unique.setdefault(key.lower(), result)

    def sort_key(item: Tuple[int, Dict[str, Any]]) -> Tuple[bool, int, float, int]:
        index, result = item
        name = _comparable_title(str(result.get("name", "")))
        ids = provider_ids(result)
        same_store_id = any(value in ids.get(service, ()) for service, value in wanted.items())
        score = max((simple_match_score(name, ref) for ref in refs), default=0)
        ratio = max((SequenceMatcher(None, name, ref).ratio() for ref in refs), default=0.0)
        return (not same_store_id, -score, -ratio, index)

    return [result for _, result in sorted(enumerate(unique.values()), key=sort_key)]


def search_lutris_variants(
    title: str, exe_path: str = "", hints: Optional[Dict[str, str]] = None
) -> List[Dict[str, Any]]:
    """Searches Lutris for every variant of ``title`` and ranks the results."""
    hints = hints or {}
    detected = hints.get("title", "")
    queries = title_search_variants(title, exe_path, detected)
    session = create_lutris_session()
    with ThreadPoolExecutor(max_workers=4) as executor:
        batches = list(executor.map(lambda q: search_lutris_games(q, session=session), queries))
    results = [r for batch in batches for r in (batch or []) if isinstance(r, dict)]
    references = [title, detected, clean_executable_name(exe_path) if exe_path else ""]
    store_ids = {"steam": hints.get("steam_id", ""), "gog": hints.get("gog_id", "")}
    return rank_lutris_results(results, references, store_ids)


def _unity_product_name(exe_path: str) -> str:
    """Product name a Unity game stores in ``<Exe>_Data/app.info`` (company, then product)."""
    info = Path(exe_path).parent / f"{Path(exe_path).stem}_Data" / "app.info"
    try:
        lines = info.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return lines[1].strip() if len(lines) > 1 else ""


def detect_title_hints(
    exe_path: str, game_dir: str, repo: Optional[ManifestRepository] = None, max_depth: int = 3
) -> Dict[str, str]:
    """Title and store IDs that a game's own files give: ``goggame-*.info``, a Steam App ID
    (``steam_appid.txt`` or a config file) named in the catalog, or a Unity product name."""
    hints: Dict[str, str] = {}
    try:
        info = PlatformDetector.identify_platform(explore_directory_tree(game_dir, max_depth=max_depth))
    except Exception as e:
        logger.debug(f"Could not scan {game_dir} for platform files: {e}")
        info = None
    if info and info.get("platform") == "gog":
        hints["gog_id"] = str(info["data"]["id"])
        hints["title"] = str(info["data"]["name"])
    elif info and info.get("platform") == "steam":
        appid = str(info["data"]["appid"])
        if appid not in PLACEHOLDER_STEAM_APPIDS:
            hints["steam_id"] = appid
            entry = repo.get_by_steam_id(appid) if repo is not None else None
            if entry and entry.get("game_name"):
                hints["title"] = str(entry["game_name"])
    if not hints.get("title") and (product := _unity_product_name(exe_path)):
        hints["title"] = product
    return hints


def load_unmatched_candidates(db: Optional[UserStateDatabase] = None) -> List[Dict[str, Any]]:
    """Loads previously discovered unmatched games catalog."""
    try:
        from nosteam2steam.user_state import user_db

        candidates = user_db(db).get_unmatched_candidates()
        return [c for c in candidates if os.path.exists(c.get("exe_path", ""))]
    except Exception as e:
        logger.debug(f"Could not load unmatched candidates: {e}")
        return []


def _select_candidate_executable(candidate: Dict[str, Any]) -> Tuple[Optional[str], bool]:
    """The executable of the chosen candidate folder: (path, aborted). With several (the
    game and its tools, 32 and 64-bit builds), the user picks one; the most likely comes
    first (``GameMatcher._extract_unmatched_from_items``). (None, False) means browse."""
    exe_path = str(candidate["exe_path"])
    exes = [exe_path] + [str(e) for e in candidate.get("all_exes") or [] if e != exe_path]
    exes = [e for e in exes if os.path.isfile(e)]
    if len(exes) <= 1:
        return exe_path, False
    folder = str(candidate.get("folder_path") or Path(exe_path).parent)
    menu_items = [(str(i + 1), os.path.relpath(e, folder)) for i, e in enumerate(exes[:30])]
    menu_items.append(("manual", _("Browse for other executable...")))
    choice = ui.show_menu(
        title=_("Select Game Executable"),
        text=_("Executables found in '{folder}':", folder=candidate.get("folder_name", Path(folder).name)),
        menu_items=menu_items,
        width=600,
        height=350,
    )
    if choice and choice.isdigit() and 0 < int(choice) <= len(menu_items) - 1:
        return exes[int(choice) - 1], False
    if choice == "manual":
        return None, False
    logger.info("Manual addition aborted by user.")
    return None, True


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
                exe, aborted = _select_candidate_executable(candidates[idx])
                if aborted or exe:
                    return exe, aborted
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


def _select_lutris_match(results: List[Dict[str, Any]], title: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Asks which result is the game. Returns the result and ``"chosen"``, or ``None`` and
    ``"retry"`` (search another title), ``"register"`` (keep the typed title without
    catalog data) or ``"abort"``."""
    menu_items = []
    for i, item in enumerate(results[:15]):
        name = item.get("name", "Unknown")
        year = str(item.get("year") or "")
        desc = f"{year} ({item.get('slug', '')})" if year else item.get("slug", "")
        menu_items.append((str(i + 1), f"{name} - {desc}"))
    menu_items.append(("retry", _("Search with another title...")))
    menu_items.append(("register", _("Register as '{game}' without catalog data", game=title)))

    text = (
        _("Multiple matching titles were found. Select the correct entry:")
        if results
        else _("No matching titles were found for '{game}'.", game=title)
    )
    choice = ui.show_menu(
        title=_("Select Matching Game"),
        text=text,
        menu_items=menu_items,
        width=550,
        height=400,
    )
    if choice in ("retry", "register"):
        return None, choice
    if choice and choice.isdigit():
        idx = int(choice) - 1
        if 0 <= idx < min(len(results), 15):
            return results[idx], "chosen"
    logger.info("User aborted game match selection.")
    return None, "abort"


def _load_save_manifest_metadata(
    game_name: str,
    exe_name: str,
    repo: Optional[ManifestRepository] = None,
    store_ids: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Save paths and GBM configuration of a game added by hand.

    Looked up by store ID (exact), then by title, then by executable name; a generic or
    tool executable (``game.exe``, ``launcher.exe``, ``javaw.exe``) names some other game.
    """
    try:
        repo = repo if repo is not None else ManifestRepository(INDEX_DIR)
        ids = store_ids or {}
        meta = None
        if ids.get("steam") and ids["steam"] not in PLACEHOLDER_STEAM_APPIDS:
            meta = repo.get_by_steam_id(ids["steam"])
        if not meta and ids.get("gog"):
            meta = repo.get_by_gog_id(ids["gog"])
        meta = meta or repo.get_by_name(game_name)
        stem = Path(exe_name).stem.lower()
        generic = stem in GENERIC_NAMES or stem in GENERIC_EXECUTABLE_STEMS or is_ignored_executable(stem)
        if not meta and not generic:
            meta = repo.get_by_exe(exe_name)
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


def _purge_unmatched_candidate(
    exe_file: str, db: Optional[UserStateDatabase] = None, candidates: Optional[List[Dict[str, Any]]] = None
) -> None:
    """Removes the candidate of the executable just registered, and that of the folder
    holding it (another executable of it was chosen, or browsed to): identification
    leaves registered folders out of the candidates on its next run anyway."""
    exe = Path(os.path.abspath(exe_file))
    targets = {exe_file}
    for candidate in candidates or []:
        folder = candidate.get("folder_path")
        if folder and candidate.get("exe_path") and exe.is_relative_to(os.path.abspath(folder)):
            targets.add(str(candidate["exe_path"]))
    try:
        from nosteam2steam.user_state import user_db

        for target in targets:
            user_db(db).purge_unmatched_candidate(target)
    except Exception as e:
        logger.debug(f"Could not purge unmatched candidate: {e}")


def manual_add_game(db: Optional[UserStateDatabase] = None) -> bool:
    candidates = load_unmatched_candidates(db)
    exe_file, aborted = _select_candidate_or_browse(candidates)
    if aborted or not exe_file:
        return False

    exe_path = os.path.abspath(exe_file)
    sync_folders = load_sync_folders()
    folder_key = game_folder_key(exe_path, sync_folders)
    game_dir = next((p for p in Path(exe_path).parents if p.name == folder_key), Path(exe_path).parent)
    # An executable right in a sync folder: the folders next to it are other games.
    sync_roots = {Path(os.path.abspath(os.path.expanduser(f))) for f in sync_folders}
    try:
        repo: Optional[ManifestRepository] = ManifestRepository(INDEX_DIR)
    except Exception as e:
        logger.debug(f"Manifest repository unavailable: {e}")
        repo = None
    hints = detect_title_hints(exe_path, str(game_dir), repo, max_depth=0 if game_dir in sync_roots else 3)

    title = hints.get("title") or clean_executable_name(exe_path)
    while True:
        typed = ui.show_entry(
            title=_("Game Title"),
            text=_("Enter or confirm the title for this game:\n(Executable: {exe})", exe=Path(exe_path).name),
            default=title,
        )
        if not typed:
            return False
        title = typed
        logger.info(f"Searching metadata for: {title}")
        results = search_lutris_variants(title, exe_path, hints)
        chosen_game, action = _select_lutris_match(results, title)
        if action == "abort":
            return False
        if action != "retry":
            break

    original_providers = [
        {"name": title, "service": service, "id": hints[f"{service}_id"]}
        for service in ("steam", "gog")
        if hints.get(f"{service}_id")
    ]
    formatted_meta = format_lutris_game_data(
        chosen_game, fallback_name=title, original_providers=original_providers
    )
    game_name = formatted_meta["name"]
    store_ids = {p["service"]: str(p["id"]) for p in formatted_meta.get("providers", []) if p.get("id")}

    files, gbm_config = _load_save_manifest_metadata(game_name, Path(exe_path).name, repo, store_ids)

    entry_data: Dict[str, Any] = {
        **formatted_meta,
        "exe_path": exe_path,
        "files": files,
        "user_selected": True,
    }
    if gbm_config:
        entry_data["gbm_config"] = gbm_config

    manager = GameDataManager(db)
    game_folder = _unique_game_key(folder_key, exe_path, game_name, manager.get_current_data())
    manager.update_data({game_folder: entry_data})
    manager.save_data()
    logger.info(f"Successfully recorded manual game entry: {game_name}")

    _purge_unmatched_candidate(exe_file, db, candidates)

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
    "rank_lutris_results",
    "search_lutris_games",
    "title_search_variants",
]


if __name__ == "__main__":
    manual_add_game()
