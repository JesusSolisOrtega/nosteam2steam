"""ETL compiler for converting Ludusavi YAML and Game Backup Monitor XML into indexed SQLite."""

import json
import logging
import os
import re
import sqlite3
from typing import Any, Dict, List, Optional, Tuple
import xml.etree.ElementTree as ET

import yaml
from yaml import CSafeLoader as SafeLoader

logger = logging.getLogger(__name__)

# Stored in PRAGMA user_version. Raise it whenever the compiled content changes, so that
# databases built by an older version are rebuilt even if the manifests did not change.
#   2: Ludusavi alias entries resolve to the game they name.
MANIFEST_DB_VERSION = 2

# Keys that make a manifest entry a game. An entry with ``alias`` and none of these is a
# redirect (``Alias Title: {alias: Real Title}``) and carries no data of its own.
_GAME_DATA_KEYS = ("files", "launch", "installDir", "registry", "steam", "gog", "id")


def _normalize_title_key(name: str) -> str:
    return re.sub(r"[^\w]", "", name.lower())


def _is_alias_redirect(data: Dict[str, Any]) -> bool:
    return bool(data.get("alias")) and not any(data.get(k) for k in _GAME_DATA_KEYS)


def _alias_target(data: Dict[str, Any]) -> Optional[str]:
    alias = data.get("alias")
    if isinstance(alias, list):
        alias = alias[0] if alias else None
    return alias if isinstance(alias, str) and alias else None


def manifest_db_is_current(db_path: str) -> bool:
    """True when ``db_path`` exists and was compiled by this version of the compiler."""
    if not os.path.exists(db_path):
        return False
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            return conn.execute("PRAGMA user_version").fetchone()[0] >= MANIFEST_DB_VERSION
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def _extract_game_row(
    game_name: str, data: Dict[str, Any], game_id: int
) -> Tuple[int, str, Optional[str], Optional[str], Optional[str], Optional[str], str]:
    s_id = data.get("steam", {}).get("id")
    g_id = data.get("gog", {}).get("id")
    l_id = data.get("id", {}).get("lutris")
    alias = data.get("alias")
    alias_str = json.dumps(alias) if alias else None
    files_str = json.dumps(data.get("files", {})) if data.get("files") else "{}"
    return (
        game_id,
        game_name,
        str(s_id) if s_id else None,
        str(g_id) if g_id else None,
        str(l_id) if l_id else None,
        alias_str,
        files_str,
    )


def _index_single_title_token(
    text: str, game_id: int, name_rows: List[Tuple[str, int]], fuzzy_rows: List[Tuple[str, int]]
) -> None:
    norm = text.lower()
    name_rows.append((norm, game_id))
    for part in set(norm.split()):
        if len(part) > 2:
            fuzzy_rows.append((part, game_id))


def _extract_name_and_fuzzy_rows(
    game_name: str, alias: Any, game_id: int
) -> Tuple[List[Tuple[str, int]], List[Tuple[str, int]]]:
    name_rows: List[Tuple[str, int]] = []
    fuzzy_rows: List[Tuple[str, int]] = []
    _index_single_title_token(game_name, game_id, name_rows, fuzzy_rows)
    if alias:
        aliases = [alias] if isinstance(alias, str) else alias
        for al in aliases:
            _index_single_title_token(al, game_id, name_rows, fuzzy_rows)
    return name_rows, fuzzy_rows


def _extract_install_dir_rows(
    data: Dict[str, Any], game_id: int
) -> List[Tuple[str, int, str]]:
    if "installDir" not in data:
        return []
    raw_dir = data["installDir"]
    idir = raw_dir.lower() if isinstance(raw_dir, str) else next(iter(raw_dir.keys()), "").lower()
    if not idir:
        return []
    launch_str = json.dumps(data.get("launch", {})) if data.get("launch") else "{}"
    return [(idir, game_id, launch_str)]


def _extract_launch_rows(
    data: Dict[str, Any], game_id: int
) -> Tuple[List[Tuple[str, int]], List[Tuple[str, int]]]:
    path_rows: List[Tuple[str, int]] = []
    exe_rows: List[Tuple[str, int]] = []
    launch = data.get("launch", {})
    for lp in launch:
        if lp.startswith("<base>/"):
            path_rows.append((lp[7:].lower(), game_id))
        exe = os.path.basename(lp).lower()
        if exe:
            exe_rows.append((exe, game_id))
    return exe_rows, path_rows


def _parse_game_metadata(game_name: str, data: Dict[str, Any], game_id: int) -> Tuple[
    Tuple[int, str, Optional[str], Optional[str], Optional[str], Optional[str], str],
    List[Tuple[str, int]],
    List[Tuple[str, int]],
    List[Tuple[str, int, str]],
    List[Tuple[str, int]],
    List[Tuple[str, int]],
]:
    game_row = _extract_game_row(game_name, data, game_id)
    name_rows, fuzzy_rows = _extract_name_and_fuzzy_rows(game_name, data.get("alias"), game_id)
    dir_rows = _extract_install_dir_rows(data, game_id)
    exe_rows, path_rows = _extract_launch_rows(data, game_id)
    return game_row, exe_rows, path_rows, dir_rows, name_rows, fuzzy_rows


def _create_database_schema(cur: sqlite3.Cursor) -> None:
    cur.execute("PRAGMA journal_mode = OFF")
    cur.execute("PRAGMA synchronous = OFF")

    cur.execute("""
        CREATE TABLE ludusavi_games (
            id INTEGER PRIMARY KEY,
            game_name TEXT NOT NULL,
            steam_id TEXT,
            gog_id TEXT,
            lutris_id TEXT,
            alias TEXT,
            files_json TEXT
        )
    """)
    cur.execute("CREATE TABLE ludusavi_executables (exe_name TEXT, game_id INTEGER)")
    cur.execute("CREATE TABLE ludusavi_launch_paths (launch_path TEXT, game_id INTEGER)")
    cur.execute("CREATE TABLE ludusavi_install_dirs (install_dir TEXT, game_id INTEGER, launch_json TEXT)")
    cur.execute("CREATE TABLE ludusavi_names (name_normalized TEXT, game_id INTEGER)")
    cur.execute("CREATE TABLE ludusavi_fuzzy (token TEXT, game_id INTEGER)")
    cur.execute("CREATE TABLE gbm_processes (process_name TEXT, game_name TEXT)")
    cur.execute("""
        CREATE TABLE gbm_configs (
            game_id INTEGER,
            gbm_id TEXT,
            game_name TEXT,
            process_name TEXT,
            windows_path TEXT,
            is_folder INTEGER,
            file_type TEXT,
            exclude_list TEXT,
            os INTEGER,
            tags_json TEXT
        )
    """)


def _populate_ludusavi_tables(cur: sqlite3.Cursor, yaml_path: str) -> Tuple[Dict[str, int], int]:
    with open(yaml_path, "rb") as f:
        yaml_data = yaml.load(f, Loader=SafeLoader)

    if not isinstance(yaml_data, dict):
        return {}, 0

    game_rows = []
    exe_rows = []
    path_rows = []
    dir_rows = []
    name_rows: List[Tuple[str, int]] = []
    fuzzy_rows: List[Tuple[str, int]] = []
    norm_to_id: Dict[str, int] = {}
    name_to_id: Dict[str, int] = {}

    # Alias entries only name another entry. Indexing them as games made lookups by
    # either title return an empty entry: no save paths, no store ids.
    redirects: Dict[str, str] = {}
    games: List[Tuple[str, Dict[str, Any]]] = []
    for game_name, data in yaml_data.items():
        if not isinstance(data, dict):
            continue
        target = _alias_target(data) if _is_alias_redirect(data) else None
        if target and target in yaml_data:
            redirects[game_name] = target
        else:
            games.append((game_name, data))

    game_id = 1

    def add_game(game_name: str, data: Dict[str, Any]) -> None:
        nonlocal game_id
        g_row, e_rows, p_rows, d_rows, n_rows, f_rows = _parse_game_metadata(game_name, data, game_id)
        game_rows.append(g_row)
        exe_rows.extend(e_rows)
        path_rows.extend(p_rows)
        dir_rows.extend(d_rows)
        name_rows.extend(n_rows)
        fuzzy_rows.extend(f_rows)
        norm_to_id[_normalize_title_key(game_name)] = game_id
        name_to_id[game_name] = game_id
        game_id += 1

    for game_name, data in games:
        add_game(game_name, data)

    for alias_name in redirects:
        target = redirects[alias_name]
        seen = {alias_name}
        while target in redirects and target not in seen:  # alias of an alias
            seen.add(target)
            target = redirects[target]
        target_id = name_to_id.get(target)
        if target_id is None:  # a cycle: keep the entry as it is
            add_game(alias_name, yaml_data[alias_name])
            continue
        _index_single_title_token(alias_name, target_id, name_rows, fuzzy_rows)
        # GBM entries named like the alias (e.g. "Baldur's Gate III") attach to the game.
        norm_to_id.setdefault(_normalize_title_key(alias_name), target_id)

    cur.executemany("INSERT INTO ludusavi_games VALUES (?, ?, ?, ?, ?, ?, ?)", game_rows)
    cur.executemany("INSERT INTO ludusavi_executables VALUES (?, ?)", exe_rows)
    cur.executemany("INSERT INTO ludusavi_launch_paths VALUES (?, ?)", path_rows)
    cur.executemany("INSERT INTO ludusavi_install_dirs VALUES (?, ?, ?)", dir_rows)
    cur.executemany("INSERT INTO ludusavi_names VALUES (?, ?)", name_rows)
    cur.executemany("INSERT INTO ludusavi_fuzzy VALUES (?, ?)", fuzzy_rows)
    return norm_to_id, game_id - 1


def _extract_single_gbm_element(
    game: ET.Element,
) -> Optional[Tuple[str, str, str, str, int, str, str, int, str]]:
    gname = game.findtext("Name")
    if not gname:
        return None
    pname = game.findtext("ProcessName") or ""
    gid = game.findtext("ID") or ""
    wpath = game.findtext("Path") or ""
    is_folder = 1 if (game.findtext("FolderSave") or "").lower() == "true" else 0
    ftype = game.findtext("FileType") or ""
    exlist = game.findtext("ExcludeList") or ""
    os_elem = game.findtext("OS")
    os_code = int(os_elem) if os_elem and os_elem.isdigit() else 1
    tags = [name for name in (t.findtext("Name") for t in game.findall("Tags/Tag")) if name]
    tags_json = json.dumps(tags)
    return gname, pname, gid, wpath, is_folder, ftype, exlist, os_code, tags_json


def _process_single_gbm_entry(
    parsed: Tuple[Any, ...],
    norm_to_id: Dict[str, int],
    next_id: int,
    rows: Tuple[List[Any], List[Any], List[Any], List[Any], List[Any]],
) -> int:
    gname, pname, gid, wpath, is_folder, ftype, exlist, os_code, tags_json = parsed
    gbm_configs_rows, gbm_processes_rows, new_games_rows, new_exe_rows, new_name_rows = rows

    if pname:
        gbm_processes_rows.append((pname.lower(), gname))

    norm_name = _normalize_title_key(gname)
    matched_id = norm_to_id.get(norm_name)

    if matched_id is not None:
        assigned_game_id = matched_id
    else:
        next_id += 1
        assigned_game_id = next_id
        norm_to_id[norm_name] = assigned_game_id
        new_games_rows.append((assigned_game_id, gname, None, None, None, None, "{}"))
        new_name_rows.append((gname.lower(), assigned_game_id))

    if pname:
        p_lower = pname.lower()
        new_exe_rows.append((p_lower, assigned_game_id))
        if not p_lower.endswith(".exe"):
            new_exe_rows.append((f"{p_lower}.exe", assigned_game_id))

    gbm_configs_rows.append((
        assigned_game_id, gid, gname, pname, wpath, is_folder, ftype, exlist, os_code, tags_json
    ))
    return next_id


def _populate_gbm_tables(
    cur: sqlite3.Cursor, xml_path: str, norm_to_id: Dict[str, int], current_max_id: int
) -> None:
    if not os.path.exists(xml_path):
        return
    try:
        xml_tree = ET.parse(xml_path)
        rows: Tuple[List[Any], List[Any], List[Any], List[Any], List[Any]] = ([], [], [], [], [])
        next_id = current_max_id

        for game in xml_tree.getroot().findall("Game"):
            parsed = _extract_single_gbm_element(game)
            if not parsed:
                continue
            next_id = _process_single_gbm_entry(parsed, norm_to_id, next_id, rows)

        gbm_configs_rows, gbm_processes_rows, new_games_rows, new_exe_rows, new_name_rows = rows
        cur.executemany("INSERT INTO ludusavi_games VALUES (?, ?, ?, ?, ?, ?, ?)", new_games_rows)
        cur.executemany("INSERT INTO ludusavi_executables VALUES (?, ?)", new_exe_rows)
        cur.executemany("INSERT INTO ludusavi_names VALUES (?, ?)", new_name_rows)
        cur.executemany("INSERT INTO gbm_processes VALUES (?, ?)", gbm_processes_rows)
        cur.executemany("INSERT INTO gbm_configs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", gbm_configs_rows)
    except Exception as e:
        logger.error(f"Error indexing GBM XML into SQLite: {e}")


def _create_database_indexes(cur: sqlite3.Cursor) -> None:
    cur.execute("CREATE INDEX idx_lud_steam ON ludusavi_games (steam_id)")
    cur.execute("CREATE INDEX idx_lud_gog ON ludusavi_games (gog_id)")
    cur.execute("CREATE INDEX idx_lud_exe ON ludusavi_executables (exe_name)")
    cur.execute("CREATE INDEX idx_lud_path ON ludusavi_launch_paths (launch_path)")
    cur.execute("CREATE INDEX idx_lud_dir ON ludusavi_install_dirs (install_dir)")
    cur.execute("CREATE INDEX idx_lud_name ON ludusavi_names (name_normalized)")
    cur.execute("CREATE INDEX idx_lud_fuzzy ON ludusavi_fuzzy (token)")
    cur.execute("CREATE INDEX idx_gbm_proc ON gbm_processes (process_name)")
    cur.execute("CREATE INDEX idx_gbm_conf_gid ON gbm_configs (game_id)")
    cur.execute("CREATE INDEX idx_gbm_conf_name ON gbm_configs (game_name)")


def build_manifest_database(db_path: str, yaml_path: str, xml_path: str) -> None:
    """Compiles Ludusavi YAML and GBM XML manifests into an indexed SQLite database."""
    if not os.path.exists(yaml_path):
        logger.warning(f"YAML manifest not found at {yaml_path}; cannot build SQLite database.")
        return

    tmp_db_path = f"{db_path}.tmp"
    if os.path.exists(tmp_db_path):
        os.remove(tmp_db_path)

    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(tmp_db_path)
    try:
        cur = conn.cursor()
        _create_database_schema(cur)
        norm_to_id, max_id = _populate_ludusavi_tables(cur, yaml_path)
        _populate_gbm_tables(cur, xml_path, norm_to_id, max_id)
        _create_database_indexes(cur)
        cur.execute(f"PRAGMA user_version = {MANIFEST_DB_VERSION}")
        conn.commit()
    finally:
        conn.close()

    os.replace(tmp_db_path, db_path)
    logger.info(f"Manifest database compiled successfully at {db_path} ({os.path.getsize(db_path)} bytes).")

