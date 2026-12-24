"""UserStateDatabase transactional SQLite manager."""

import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from nosteam2steam.atomic import atomic_write
from nosteam2steam.config import (
    DEBUG_EXPORT_JSON,
    DEFAULT_GAMES_INFO_PATH,
    INVENTORY_FILE,
    STEAM_ID_MAPPING_FILE,
    SYNC_RECORD_FILE,
    UNMATCHED_CANDIDATES_FILE,
    USER_STATE_DB_FILE,
)
from nosteam2steam.user_state.migrations import run_legacy_auto_migrations
from nosteam2steam.user_state.rows import (
    build_installed_game_row,
    fetch_existing_steam_links,
    record_id_association_cur,
    upsert_single_steam_shortcut,
)
from nosteam2steam.user_state.schema import init_schema

logger = logging.getLogger(__name__)

INVENTORY_FINGERPRINT_KEY = "inventory_fingerprint"
INVENTORY_GENERATED_AT_KEY = "inventory_generated_at"

# PRAGMA user_version once the one-shot import of legacy JSON files has run.
LEGACY_IMPORT_SCHEMA_VERSION = 1


class UserStateDatabase:
    """Manages transactional user state across installation, Steam linking, and backups."""

    def __init__(self, db_path: str = USER_STATE_DB_FILE, auto_migrate: bool = True):
        self.db_path = db_path
        self._local = threading.local()
        self._init_database(auto_migrate)

    def get_connection(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn") or self._local.conn is None:
            os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
            conn = sqlite3.connect(self.db_path)
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA busy_timeout = 5000")
            self._local.conn = conn
        return self._local.conn

    def close(self) -> None:
        if hasattr(self._local, "conn") and self._local.conn is not None:
            self._local.conn.close()
            self._local.conn = None

    def _init_database(self, auto_migrate: bool) -> None:
        conn = self.get_connection()
        cur = conn.cursor()
        init_schema(cur)
        conn.commit()

        if auto_migrate:
            # Legacy JSON files are imported once per database. Re-importing whenever a
            # table is empty would resurrect data the user deliberately cleared.
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version < LEGACY_IMPORT_SCHEMA_VERSION:
                self.run_legacy_auto_migrations()
                conn.execute(f"PRAGMA user_version = {LEGACY_IMPORT_SCHEMA_VERSION}")
                conn.commit()

    def run_legacy_auto_migrations(self) -> None:
        """Executes independent legacy JSON migrations for each table if absent."""
        conn = self.get_connection()
        cur = conn.cursor()
        run_legacy_auto_migrations(cur)
        conn.commit()

    # --- Consolidated Installed Games & Steam Shortcuts ---
    def get_installed_games(self) -> Dict[str, Dict[str, Any]]:
        cur = self.get_connection().cursor()
        cur.execute("""
            SELECT folder, name, exe_path, slug, source, released, background_image,
                   rating, metacritic, banner_url, icon_url, coverart, user_selected,
                   platforms_json, providers_json, files_json, gbm_config_json,
                   is_steam_linked, app_id_long, app_id_short, shortcut_id, steam_app_id
            FROM installed_games
        """)
        result = {}
        for row in cur.fetchall():
            entry: Dict[str, Any] = {
                "name": row[1],
                "exe_path": row[2],
                "slug": row[3],
                "source": row[4],
                "released": row[5],
                "background_image": row[6],
                "rating": row[7],
                "metacritic": row[8],
                "banner_url": row[9],
                "icon_url": row[10],
                "coverart": row[11],
                "user_selected": bool(row[12]),
                "platforms": json.loads(row[13]) if row[13] else [],
                "providers": json.loads(row[14]) if row[14] else [],
                "files": json.loads(row[15]) if row[15] else {},
                "gbm_config": json.loads(row[16]) if row[16] else None,
                "is_steam_linked": bool(row[17]),
            }
            if row[17]:
                entry["app_id_long"] = row[18]
                entry["app_id_short"] = row[19]
                entry["shortcut_id"] = row[20]
                entry["steam_app_id"] = row[21]
            result[row[0]] = entry
        return result

    def save_installed_games(self, games: Dict[str, Dict[str, Any]]) -> None:
        conn = self.get_connection()
        cur = conn.cursor()
        existing_links = fetch_existing_steam_links(cur)
        rows = []
        for folder, g in games.items():
            if not isinstance(g, dict):
                continue
            rows.append(build_installed_game_row(folder, g, existing_links))
            self._record_game_identifiers(cur, folder, g)
        cur.execute("DELETE FROM installed_games")
        if rows:
            cur.executemany(
                "INSERT INTO installed_games VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        conn.commit()

        if DEBUG_EXPORT_JSON:
            self._dump_games_json(games)

    def _record_game_identifiers(self, cur: sqlite3.Cursor, folder: str, g: Dict[str, Any]) -> None:
        exe_path = g.get("exe_path", "")
        slug = g.get("slug")
        if slug:
            record_id_association_cur(cur, folder, "slug", str(slug), exe_path)
        steam_app_id = g.get("steam_app_id")
        if steam_app_id:
            record_id_association_cur(cur, folder, "steam_store", str(steam_app_id), exe_path)
        app_id_short = g.get("app_id_short")
        if app_id_short:
            record_id_association_cur(cur, folder, "steam_short", str(app_id_short), exe_path)
        gbm_cfg = g.get("gbm_config")
        if isinstance(gbm_cfg, dict):
            gbm_id = gbm_cfg.get("GBM_ID") or gbm_cfg.get("config_id")
            if gbm_id:
                record_id_association_cur(cur, folder, "gbm_config", str(gbm_id), exe_path)

    def _dump_games_json(self, games: Dict[str, Dict[str, Any]]) -> None:
        try:
            with atomic_write(DEFAULT_GAMES_INFO_PATH, mode="w", encoding="utf-8") as f:
                json.dump(games, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.debug(f"Debug JSON export failed for games.json: {e}")

    # --- Steam Shortcuts Mapping (Stage 2 Gate) ---
    def get_steam_shortcuts(self) -> Dict[str, Dict[str, Any]]:
        cur = self.get_connection().cursor()
        cur.execute("""
            SELECT name, app_id_long, app_id_short, shortcut_id,
                   exe_path, folder, steam_app_id, files_json, gbm_config_json
            FROM installed_games
            WHERE is_steam_linked = 1 AND app_id_short IS NOT NULL AND app_id_short != ''
        """)
        result = {}
        for row in cur.fetchall():
            entry: Dict[str, Any] = {
                "app_id_long": row[1] or 0,
                "app_id_short": str(row[2] or ""),
                "shortcut_id": row[3] or 0,
                "exe_path": row[4] or "",
                "install_dir": row[5] or "",
                "steam_app_id": row[6] or None,
                "files": json.loads(row[7]) if row[7] else {},
            }
            if row[8]:
                entry["gbm_config"] = json.loads(row[8])
            result[row[0]] = entry
        return result

    def save_steam_shortcuts(self, shortcuts: Dict[str, Dict[str, Any]]) -> None:
        conn = self.get_connection()
        cur = conn.cursor()
        valid_names = list(shortcuts.keys())
        if valid_names:
            placeholders = ",".join("?" for _ in valid_names)
            cur.execute(
                f"UPDATE installed_games SET is_steam_linked = 0 WHERE is_steam_linked = 1 AND name NOT IN ({placeholders})",
                valid_names,
            )
        else:
            cur.execute("UPDATE installed_games SET is_steam_linked = 0")

        for name, g in shortcuts.items():
            if not isinstance(g, dict):
                continue
            upsert_single_steam_shortcut(cur, name, g)
        conn.commit()

        if DEBUG_EXPORT_JSON:
            self._dump_shortcuts_json(shortcuts)

    def _dump_shortcuts_json(self, shortcuts: Dict[str, Dict[str, Any]]) -> None:
        try:
            with atomic_write(STEAM_ID_MAPPING_FILE, mode="w", encoding="utf-8") as f:
                json.dump(shortcuts, f, indent=4)
        except Exception as e:
            logger.debug(f"Debug JSON export failed for steam_id_mapping.json: {e}")

    # --- Unmatched Candidates ---
    def get_unmatched_candidates(self) -> List[Dict[str, Any]]:
        cur = self.get_connection().cursor()
        cur.execute("SELECT candidate_json FROM unmatched_candidates")
        return [json.loads(row[0]) for row in cur.fetchall() if row[0]]

    def save_unmatched_candidates(self, candidates: List[Dict[str, Any]]) -> None:
        conn = self.get_connection()
        cur = conn.cursor()
        rows = [(c.get("exe_path", ""), json.dumps(c, ensure_ascii=False)) for c in candidates if isinstance(c, dict) and c.get("exe_path")]
        cur.execute("DELETE FROM unmatched_candidates")
        if rows:
            cur.executemany("INSERT INTO unmatched_candidates VALUES (?, ?)", rows)
        conn.commit()

        if DEBUG_EXPORT_JSON:
            try:
                with atomic_write(UNMATCHED_CANDIDATES_FILE, mode="w", encoding="utf-8") as f:
                    json.dump(candidates, f, indent=2, ensure_ascii=False)
            except Exception as e:
                logger.debug(f"Debug JSON export failed for unmatched_candidates.json: {e}")

    def purge_unmatched_candidate(self, exe_path: str) -> None:
        conn = self.get_connection()
        norm_path = os.path.abspath(exe_path)
        cur = conn.cursor()
        cur.execute("DELETE FROM unmatched_candidates WHERE exe_path = ? OR exe_path = ?", (exe_path, norm_path))
        conn.commit()

        if DEBUG_EXPORT_JSON:
            try:
                remaining = self.get_unmatched_candidates()
                with atomic_write(UNMATCHED_CANDIDATES_FILE, mode="w", encoding="utf-8") as f:
                    json.dump(remaining, f, indent=2, ensure_ascii=False)
            except Exception as e:
                logger.debug(f"Debug JSON export failed for unmatched_candidates.json: {e}")

    # --- Backup Inventory ---
    def get_backup_inventory(self) -> Dict[str, List[Dict[str, Any]]]:
        cur = self.get_connection().cursor()
        cur.execute("SELECT game_name, inventory_json FROM backup_inventory")
        return {row[0]: json.loads(row[1]) for row in cur.fetchall() if row[1]}

    def save_backup_inventory(
        self, inventory: Dict[str, List[Dict[str, Any]]], fingerprint: Optional[str] = None
    ) -> None:
        """Replaces the inventory. ``fingerprint`` identifies the backups folder state it describes."""
        conn = self.get_connection()
        cur = conn.cursor()
        rows = [(name, json.dumps(entries, ensure_ascii=False)) for name, entries in inventory.items() if isinstance(entries, list)]
        cur.execute("DELETE FROM backup_inventory")
        if rows:
            cur.executemany("INSERT INTO backup_inventory VALUES (?, ?)", rows)
        meta = {INVENTORY_FINGERPRINT_KEY: fingerprint, INVENTORY_GENERATED_AT_KEY: str(time.time())}
        for key, value in meta.items():
            if value is None:
                cur.execute("DELETE FROM app_meta WHERE key = ?", (key,))
            else:
                cur.execute("INSERT OR REPLACE INTO app_meta VALUES (?, ?)", (key, value))
        conn.commit()

        if DEBUG_EXPORT_JSON:
            try:
                with atomic_write(INVENTORY_FILE, mode="w", encoding="utf-8") as f:
                    json.dump(inventory, f, indent=4, ensure_ascii=False)
            except Exception as e:
                logger.debug(f"Debug JSON export failed for games_backups_inventory.json: {e}")

    def get_inventory_state(self) -> Tuple[Optional[str], Optional[float]]:
        """Fingerprint and generation time (epoch seconds) stored with the inventory."""
        fingerprint = self.get_meta(INVENTORY_FINGERPRINT_KEY)
        generated_at = self.get_meta(INVENTORY_GENERATED_AT_KEY)
        try:
            return fingerprint, float(generated_at) if generated_at else None
        except ValueError:
            return fingerprint, None

    # --- Small key/value settings ---
    def get_meta(self, key: str) -> Optional[str]:
        cur = self.get_connection().cursor()
        cur.execute("SELECT value FROM app_meta WHERE key = ?", (key,))
        row = cur.fetchone()
        return str(row[0]) if row and row[0] is not None else None

    def set_meta(self, key: str, value: Optional[str]) -> None:
        conn = self.get_connection()
        if value is None:
            conn.execute("DELETE FROM app_meta WHERE key = ?", (key,))
        else:
            conn.execute("INSERT OR REPLACE INTO app_meta VALUES (?, ?)", (key, value))
        conn.commit()

    # --- Sync Audit Records ---
    def get_sync_records(self) -> Dict[str, Dict[str, Any]]:
        cur = self.get_connection().cursor()
        cur.execute("SELECT game_name, archive_path, record_json FROM sync_audit_records")
        res: Dict[str, Dict[str, Any]] = {}
        for gname, apath, rjson in cur.fetchall():
            res.setdefault(gname, {})[apath] = json.loads(rjson) if rjson else {}
        return res

    def save_sync_records(self, records: Dict[str, Dict[str, Any]]) -> None:
        conn = self.get_connection()
        cur = conn.cursor()
        rows = []
        for gname, archives in records.items():
            if isinstance(archives, dict):
                for apath, rec in archives.items():
                    rows.append((gname, apath, json.dumps(rec, ensure_ascii=False)))
        cur.execute("DELETE FROM sync_audit_records")
        if rows:
            cur.executemany("INSERT INTO sync_audit_records VALUES (?, ?, ?)", rows)
        conn.commit()

        if DEBUG_EXPORT_JSON:
            try:
                with atomic_write(SYNC_RECORD_FILE, mode="w", encoding="utf-8") as f:
                    json.dump(records, f, indent=4)
            except Exception as e:
                logger.debug(f"Debug JSON export failed for sync_record.json: {e}")

    # --- Clearing methods for Maintenance ---
    def clear_game_data(self) -> None:
        conn = self.get_connection()
        conn.execute("DELETE FROM installed_games")
        conn.execute("DELETE FROM unmatched_candidates")
        conn.commit()

    def clear_saves_data(self) -> None:
        conn = self.get_connection()
        conn.execute("DELETE FROM backup_inventory")
        conn.execute("DELETE FROM sync_audit_records")
        conn.execute(
            "DELETE FROM app_meta WHERE key IN (?, ?)", (INVENTORY_FINGERPRINT_KEY, INVENTORY_GENERATED_AT_KEY)
        )
        conn.commit()

    # --- Historical Identifier Tracking ---
    def _resolve_canonical_folder(self, cur: sqlite3.Cursor, folder_or_name: str) -> str:
        cur.execute("SELECT folder FROM installed_games WHERE folder = ? OR name = ?", (folder_or_name, folder_or_name))
        row = cur.fetchone()
        return str(row[0]) if row else folder_or_name

    def record_id_association(
        self,
        folder_or_name: str,
        id_type: str,
        id_value: str,
        context_signature: Optional[str] = None,
    ) -> None:
        """Records an identifier association into the persistent historical repository."""
        if not folder_or_name or not id_type or not id_value:
            return
        conn = self.get_connection()
        cur = conn.cursor()
        canonical_folder = self._resolve_canonical_folder(cur, folder_or_name)
        record_id_association_cur(cur, canonical_folder, id_type, id_value, context_signature)
        conn.commit()

    def get_historical_ids(
        self,
        folder_or_name: str,
        id_type: Optional[str] = None,
        include_active: bool = False,
    ) -> List[str]:
        """Retrieves prior or all identifiers associated with a game folder or title."""
        cur = self.get_connection().cursor()
        canonical_folder = self._resolve_canonical_folder(cur, folder_or_name)
        query = "SELECT DISTINCT id_value FROM game_id_history WHERE folder = ?"
        params: List[Any] = [canonical_folder]
        if id_type:
            query += " AND id_type = ?"
            params.append(id_type)
        if not include_active:
            query += " AND is_active = 0"
        query += " ORDER BY id DESC"
        cur.execute(query, params)
        return [str(row[0]) for row in cur.fetchall() if row[0]]

    def get_all_known_ids(self, folder_or_name: str, id_type: Optional[str] = None) -> List[str]:
        """Retrieves all registered active and inactive identifiers for a game."""
        return self.get_historical_ids(folder_or_name, id_type=id_type, include_active=True)

    def find_game_by_historical_id(self, id_type: str, id_value: str) -> Optional[str]:
        """Resolves the game folder associated with a given historical or active identifier."""
        cur = self.get_connection().cursor()
        cur.execute(
            "SELECT folder FROM game_id_history WHERE id_type = ? AND id_value = ? ORDER BY is_active DESC, id DESC LIMIT 1",
            (id_type, id_value),
        )
        row = cur.fetchone()
        return str(row[0]) if row else None

    def get_owned_shortcut_appids(self) -> Set[int]:
        """Returns every short AppID this tool has ever generated (current and historical)."""
        cur = self.get_connection().cursor()
        cur.execute(
            "SELECT app_id_short FROM installed_games WHERE app_id_short != '' "
            "UNION SELECT id_value FROM game_id_history WHERE id_type = 'steam_short'"
        )
        owned: Set[int] = set()
        for (value,) in cur.fetchall():
            try:
                owned.add(int(value) & 0xFFFFFFFF)
            except (TypeError, ValueError):
                continue
        return owned

    def clear_id_history(self) -> None:
        """Purges historical identifier associations."""
        conn = self.get_connection()
        conn.execute("DELETE FROM game_id_history")
        conn.commit()
