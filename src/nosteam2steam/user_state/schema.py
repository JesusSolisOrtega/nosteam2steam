"""Database schema creation and legacy table upgrades for UserStateDatabase."""

import json
import logging
import sqlite3

from nosteam2steam.user_state.rows import upsert_single_steam_shortcut

logger = logging.getLogger(__name__)


def upgrade_legacy_tables_if_needed(cur: sqlite3.Cursor) -> None:
    """Upgrades schema from previous versions, adding steam link columns and migrating steam_shortcuts table."""
    cur.execute("PRAGMA table_info(installed_games)")
    columns = {row[1] for row in cur.fetchall()}
    if "is_steam_linked" not in columns:
        cur.execute("ALTER TABLE installed_games ADD COLUMN is_steam_linked INTEGER DEFAULT 0")
        cur.execute("ALTER TABLE installed_games ADD COLUMN app_id_long TEXT DEFAULT '0'")
        cur.execute("ALTER TABLE installed_games ADD COLUMN app_id_short TEXT DEFAULT ''")
        cur.execute("ALTER TABLE installed_games ADD COLUMN shortcut_id INTEGER DEFAULT 0")
        cur.execute("ALTER TABLE installed_games ADD COLUMN steam_app_id TEXT DEFAULT ''")

    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='steam_shortcuts'")
    if cur.fetchone():
        try:
            cur.execute("""
                SELECT game_name, app_id_long, app_id_short, shortcut_id,
                       exe_path, install_dir, steam_app_id, files_json, gbm_config_json
                FROM steam_shortcuts
            """)
            for row in cur.fetchall():
                g_dict = {
                    "app_id_long": row[1],
                    "app_id_short": row[2],
                    "shortcut_id": row[3],
                    "exe_path": row[4],
                    "install_dir": row[5],
                    "steam_app_id": row[6],
                    "files": json.loads(row[7]) if row[7] else {},
                    "gbm_config": json.loads(row[8]) if row[8] else None,
                }
                upsert_single_steam_shortcut(cur, row[0], g_dict)
            cur.execute("DROP TABLE IF EXISTS steam_shortcuts")
        except Exception as e:
            logger.debug(f"Legacy steam_shortcuts migration fallback: {e}")


def init_schema(cur: sqlite3.Cursor) -> None:
    """Initializes tables and indexes for the user state database."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS installed_games (
            folder TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            exe_path TEXT NOT NULL,
            slug TEXT,
            source TEXT,
            released TEXT,
            background_image TEXT,
            rating REAL,
            metacritic INTEGER,
            banner_url TEXT,
            icon_url TEXT,
            coverart TEXT,
            user_selected INTEGER DEFAULT 0,
            platforms_json TEXT,
            providers_json TEXT,
            files_json TEXT,
            gbm_config_json TEXT,
            is_steam_linked INTEGER DEFAULT 0,
            app_id_long TEXT DEFAULT '0',
            app_id_short TEXT DEFAULT '',
            shortcut_id INTEGER DEFAULT 0,
            steam_app_id TEXT DEFAULT ''
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS unmatched_candidates (
            exe_path TEXT PRIMARY KEY,
            candidate_json TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS backup_inventory (
            game_name TEXT PRIMARY KEY,
            inventory_json TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS sync_audit_records (
            game_name TEXT,
            archive_path TEXT,
            record_json TEXT,
            PRIMARY KEY (game_name, archive_path)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS game_id_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            folder TEXT NOT NULL,
            id_type TEXT NOT NULL,
            id_value TEXT NOT NULL,
            context_signature TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            is_active INTEGER DEFAULT 1
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS app_meta (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    upgrade_legacy_tables_if_needed(cur)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_installed_games_name ON installed_games (name)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_installed_games_steam_linked ON installed_games (is_steam_linked)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_game_id_history_lookup ON game_id_history (id_type, id_value)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_game_id_history_folder ON game_id_history (folder, id_type, is_active)")

