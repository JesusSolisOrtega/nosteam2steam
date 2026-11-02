"""Data transformations and row mapping between dictionaries and SQLite tuples."""

import json
import sqlite3
from typing import Any, Dict, Optional, Tuple


def record_id_association_cur(
    cur: sqlite3.Cursor,
    folder: str,
    id_type: str,
    id_value: str,
    context_signature: Optional[str] = None,
) -> None:
    """Records an identifier association into the game_id_history table."""
    if not folder or not id_type or not id_value:
        return
    cur.execute(
        "UPDATE game_id_history SET is_active = 0 WHERE folder = ? AND id_type = ? AND id_value != ?",
        (folder, id_type, id_value),
    )
    cur.execute(
        "SELECT id FROM game_id_history WHERE folder = ? AND id_type = ? AND id_value = ?",
        (folder, id_type, id_value),
    )
    row = cur.fetchone()
    if row:
        cur.execute(
            "UPDATE game_id_history SET is_active = 1, context_signature = COALESCE(?, context_signature), created_at = CURRENT_TIMESTAMP WHERE id = ?",
            (context_signature, row[0]),
        )
    else:
        cur.execute(
            "INSERT INTO game_id_history (folder, id_type, id_value, context_signature, is_active) VALUES (?, ?, ?, ?, 1)",
            (folder, id_type, id_value, context_signature),
        )


def record_shortcut_history(cur: sqlite3.Cursor, folder: str, g: Dict[str, Any]) -> None:
    """Extracts and records all calculated Steam and GBM IDs from shortcut metadata."""
    exe_path = g.get("exe_path", "")
    app_id_short = str(g.get("app_id_short") or "")
    app_id_long = g.get("app_id_long")
    shortcut_id = g.get("shortcut_id")
    steam_app_id = str(g.get("steam_app_id") or "")

    if app_id_short:
        record_id_association_cur(cur, folder, "steam_short", app_id_short, exe_path)
    if app_id_long:
        record_id_association_cur(cur, folder, "steam_long", str(app_id_long), exe_path)
    if shortcut_id:
        record_id_association_cur(cur, folder, "shortcut_id", str(shortcut_id), exe_path)
    if steam_app_id:
        record_id_association_cur(cur, folder, "steam_store", steam_app_id, exe_path)

    gbm_cfg = g.get("gbm_config")
    if isinstance(gbm_cfg, dict):
        gbm_id = gbm_cfg.get("GBM_ID") or gbm_cfg.get("config_id")
        if gbm_id:
            record_id_association_cur(cur, folder, "gbm_config", str(gbm_id), exe_path)


def upsert_single_steam_shortcut(cur: sqlite3.Cursor, name: str, g: Dict[str, Any]) -> None:
    folder = g.get("install_dir") or name
    exe_path = g.get("exe_path", "")
    app_id_long = str(g.get("app_id_long") or "0")
    app_id_short = str(g.get("app_id_short", ""))
    shortcut_id = int(g.get("shortcut_id") or 0)
    steam_app_id = str(g.get("steam_app_id") or "")
    files_json = json.dumps(g.get("files", {}), ensure_ascii=False)
    gbm_json = json.dumps(g.get("gbm_config"), ensure_ascii=False) if g.get("gbm_config") else None

    cur.execute("SELECT folder FROM installed_games WHERE name = ? OR folder = ?", (name, folder))
    row = cur.fetchone()
    if row:
        target_folder = row[0]
        cur.execute("""
            UPDATE installed_games
            SET is_steam_linked = 1,
                app_id_long = ?,
                app_id_short = ?,
                shortcut_id = ?,
                steam_app_id = ?,
                files_json = CASE WHEN (files_json IS NULL OR files_json = '{}') THEN ? ELSE files_json END,
                gbm_config_json = COALESCE(gbm_config_json, ?)
            WHERE folder = ?
        """, (app_id_long, app_id_short, shortcut_id, steam_app_id, files_json, gbm_json, target_folder))
    else:
        target_folder = folder
        cur.execute("""
            INSERT INTO installed_games (
                folder, name, exe_path, is_steam_linked, app_id_long, app_id_short, shortcut_id, steam_app_id, files_json, gbm_config_json
            ) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
        """, (folder, name, exe_path, app_id_long, app_id_short, shortcut_id, steam_app_id, files_json, gbm_json))

    record_shortcut_history(cur, target_folder, g)


def fetch_existing_steam_links(
    cur: sqlite3.Cursor,
) -> Tuple[Dict[str, Tuple[int, str, str, int, str]], Dict[str, Tuple[int, str, str, int, str]]]:
    cur.execute(
        "SELECT folder, name, is_steam_linked, app_id_long, app_id_short, shortcut_id, steam_app_id "
        "FROM installed_games WHERE is_steam_linked = 1"
    )
    by_folder: Dict[str, Tuple[int, str, str, int, str]] = {}
    by_name: Dict[str, Tuple[int, str, str, int, str]] = {}
    for row in cur.fetchall():
        link_data = (int(row[2] or 0), str(row[3] or "0"), str(row[4] or ""), int(row[5] or 0), str(row[6] or ""))
        by_folder[row[0]] = link_data
        by_name[row[1]] = link_data
    return by_folder, by_name


def build_installed_game_row(
    folder: str,
    g: Dict[str, Any],
    existing_links: Tuple[Dict[str, Tuple[int, str, str, int, str]], Dict[str, Tuple[int, str, str, int, str]]],
) -> Tuple[Any, ...]:
    by_folder, by_name = existing_links
    name = g.get("name", folder)

    if g.get("is_steam_linked") or g.get("app_id_short"):
        is_linked = 1 if g.get("is_steam_linked") else 0
        app_id_long = str(g.get("app_id_long") or "0")
        app_id_short = str(g.get("app_id_short") or "")
        shortcut_id = int(g.get("shortcut_id") or 0)
        steam_app_id = str(g.get("steam_app_id") or "")
    elif folder in by_folder:
        is_linked, app_id_long, app_id_short, shortcut_id, steam_app_id = by_folder[folder]
    elif name in by_name:
        is_linked, app_id_long, app_id_short, shortcut_id, steam_app_id = by_name[name]
    else:
        is_linked, app_id_long, app_id_short, shortcut_id, steam_app_id = (0, "0", "", 0, "")

    return (
        folder,
        name,
        g.get("exe_path", ""),
        g.get("slug", ""),
        g.get("source", ""),
        g.get("released", ""),
        g.get("background_image", ""),
        float(g.get("rating") or 0.0),
        int(g.get("metacritic") or 0),
        g.get("banner_url", ""),
        g.get("icon_url", ""),
        g.get("coverart", ""),
        1 if g.get("user_selected") else 0,
        json.dumps(g.get("platforms", []), ensure_ascii=False),
        json.dumps(g.get("providers", []), ensure_ascii=False),
        json.dumps(g.get("files", {}), ensure_ascii=False),
        json.dumps(g.get("gbm_config"), ensure_ascii=False) if g.get("gbm_config") else None,
        is_linked,
        app_id_long,
        app_id_short,
        shortcut_id,
        steam_app_id,
    )

