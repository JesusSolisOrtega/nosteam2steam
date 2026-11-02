"""Legacy JSON file auto-migration handlers for UserStateDatabase."""

import json
import logging
import os
from pathlib import Path
import sqlite3
from typing import Optional

from nosteam2steam.config import (
    DEFAULT_GAMES_INFO_PATH,
    INVENTORY_FILE,
    STEAM_ID_MAPPING_FILE,
    SYNC_RECORD_FILE,
    UNMATCHED_CANDIDATES_FILE,
)
from nosteam2steam.user_state.rows import upsert_single_steam_shortcut

logger = logging.getLogger(__name__)


def resolve_legacy_file(json_path: str) -> Optional[str]:
    """Resolves primary path or falls back to legacy ~/noSteam2Steam_Data location."""
    if os.path.exists(json_path):
        return json_path
    legacy_path = Path.home() / "noSteam2Steam_Data" / os.path.basename(json_path)
    if legacy_path.exists():
        return str(legacy_path)
    return None


def migrate_games_json(cur: sqlite3.Cursor, json_path: str) -> None:
    resolved_path = resolve_legacy_file(json_path)
    if not resolved_path:
        return
    try:
        with open(resolved_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return
        rows = []
        for folder, g in data.items():
            if not isinstance(g, dict):
                continue
            rows.append((
                folder,
                g.get("name", folder),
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
                0,
                0,
                "",
                0,
                "",
            ))
        if rows:
            cur.executemany(
                "INSERT OR IGNORE INTO installed_games VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            logger.info(f"Migrated {len(rows)} installed games from {resolved_path} to SQLite.")
    except Exception as e:
        logger.debug(f"Could not migrate legacy games.json: {e}")


def migrate_shortcuts_json(cur: sqlite3.Cursor, json_path: str) -> None:
    resolved_path = resolve_legacy_file(json_path)
    if not resolved_path:
        return
    try:
        with open(resolved_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return
        migrated = 0
        for name, g in data.items():
            if not isinstance(g, dict):
                continue
            upsert_single_steam_shortcut(cur, name, g)
            migrated += 1
        if migrated > 0:
            logger.info(f"Migrated {migrated} Steam shortcut mappings from {resolved_path} to SQLite.")
    except Exception as e:
        logger.debug(f"Could not migrate legacy steam_id_mapping.json: {e}")


def migrate_candidates_json(cur: sqlite3.Cursor, json_path: str) -> None:
    resolved_path = resolve_legacy_file(json_path)
    if not resolved_path:
        return
    try:
        with open(resolved_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return
        rows = [(c.get("exe_path", ""), json.dumps(c, ensure_ascii=False)) for c in data if isinstance(c, dict) and c.get("exe_path")]
        if rows:
            cur.executemany("INSERT OR IGNORE INTO unmatched_candidates VALUES (?, ?)", rows)
    except Exception as e:
        logger.debug(f"Could not migrate legacy unmatched_candidates.json: {e}")


def migrate_inventory_json(cur: sqlite3.Cursor, json_path: str) -> None:
    resolved_path = resolve_legacy_file(json_path)
    if not resolved_path:
        return
    try:
        with open(resolved_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return
        rows = [(name, json.dumps(entries, ensure_ascii=False)) for name, entries in data.items() if isinstance(entries, list)]
        if rows:
            cur.executemany("INSERT OR IGNORE INTO backup_inventory VALUES (?, ?)", rows)
    except Exception as e:
        logger.debug(f"Could not migrate legacy games_backups_inventory.json: {e}")


def migrate_sync_records_json(cur: sqlite3.Cursor, json_path: str) -> None:
    resolved_path = resolve_legacy_file(json_path)
    if not resolved_path:
        return
    try:
        with open(resolved_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return
        rows = []
        for gname, archives in data.items():
            if isinstance(archives, dict):
                for apath, rec in archives.items():
                    rows.append((gname, apath, json.dumps(rec, ensure_ascii=False)))
        if rows:
            cur.executemany("INSERT OR IGNORE INTO sync_audit_records VALUES (?, ?, ?)", rows)
    except Exception as e:
        logger.debug(f"Could not migrate legacy sync_record.json: {e}")


def migrate_by_type(cur: sqlite3.Cursor, p_str: str, legacy_type: Optional[str]) -> None:
    if legacy_type == "shortcuts":
        migrate_shortcuts_json(cur, p_str)
    elif legacy_type == "inventory":
        migrate_inventory_json(cur, p_str)
    elif legacy_type == "sync":
        migrate_sync_records_json(cur, p_str)
    elif legacy_type == "candidates":
        migrate_candidates_json(cur, p_str)
    else:
        migrate_games_json(cur, p_str)


def run_legacy_auto_migrations(cur: sqlite3.Cursor) -> None:
    """Executes independent legacy JSON migrations for each table if absent."""
    from nosteam2steam import user_state

    cur.execute("SELECT count(*) FROM installed_games")
    if cur.fetchone()[0] == 0:
        migrate_games_json(cur, getattr(user_state, "DEFAULT_GAMES_INFO_PATH", DEFAULT_GAMES_INFO_PATH))

    cur.execute("SELECT count(*) FROM installed_games WHERE is_steam_linked = 1")
    if cur.fetchone()[0] == 0:
        migrate_shortcuts_json(cur, getattr(user_state, "STEAM_ID_MAPPING_FILE", STEAM_ID_MAPPING_FILE))

    cur.execute("SELECT count(*) FROM unmatched_candidates")
    if cur.fetchone()[0] == 0:
        migrate_candidates_json(cur, getattr(user_state, "UNMATCHED_CANDIDATES_FILE", UNMATCHED_CANDIDATES_FILE))

    cur.execute("SELECT count(*) FROM backup_inventory")
    if cur.fetchone()[0] == 0:
        migrate_inventory_json(cur, getattr(user_state, "INVENTORY_FILE", INVENTORY_FILE))

    cur.execute("SELECT count(*) FROM sync_audit_records")
    if cur.fetchone()[0] == 0:
        migrate_sync_records_json(cur, getattr(user_state, "SYNC_RECORD_FILE", SYNC_RECORD_FILE))
