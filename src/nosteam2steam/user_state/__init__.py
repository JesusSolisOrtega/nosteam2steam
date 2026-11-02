"""User state persistence: installed games, Steam shortcuts, backup inventory, and sync audits in SQLite."""

from nosteam2steam.config import (
    DEBUG_EXPORT_JSON,
    DEFAULT_GAMES_INFO_PATH,
    INVENTORY_FILE,
    STEAM_ID_MAPPING_FILE,
    SYNC_RECORD_FILE,
    UNMATCHED_CANDIDATES_FILE,
    USER_STATE_DB_FILE,
)
from nosteam2steam.user_state.db import UserStateDatabase
from nosteam2steam.user_state.factory import get_user_state_db, resolve_user_state_db
from nosteam2steam.user_state.migrations import (
    migrate_by_type,
    migrate_candidates_json,
    migrate_games_json,
    migrate_inventory_json,
    migrate_shortcuts_json,
    migrate_sync_records_json,
    resolve_legacy_file,
    run_legacy_auto_migrations,
)

# Backward-compatible private aliases for tests and legacy callers
_migrate_games_json = migrate_games_json
_migrate_shortcuts_json = migrate_shortcuts_json
_migrate_candidates_json = migrate_candidates_json
_migrate_inventory_json = migrate_inventory_json
_migrate_sync_records_json = migrate_sync_records_json
_migrate_by_type = migrate_by_type
_resolve_legacy_file = resolve_legacy_file

__all__ = [
    "UserStateDatabase",
    "get_user_state_db",
    "resolve_user_state_db",
    "USER_STATE_DB_FILE",
    "DEBUG_EXPORT_JSON",
    "DEFAULT_GAMES_INFO_PATH",
    "STEAM_ID_MAPPING_FILE",
    "INVENTORY_FILE",
    "SYNC_RECORD_FILE",
    "UNMATCHED_CANDIDATES_FILE",
    "migrate_games_json",
    "migrate_shortcuts_json",
    "migrate_candidates_json",
    "migrate_inventory_json",
    "migrate_sync_records_json",
    "migrate_by_type",
    "resolve_legacy_file",
    "run_legacy_auto_migrations",
    "_migrate_games_json",
    "_migrate_shortcuts_json",
    "_migrate_candidates_json",
    "_migrate_inventory_json",
    "_migrate_sync_records_json",
    "_migrate_by_type",
    "_resolve_legacy_file",
]

