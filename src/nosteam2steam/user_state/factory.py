"""Singleton access and path resolution factories for UserStateDatabase."""

import os
from typing import Any, Optional

from nosteam2steam.config import (
    DEFAULT_GAMES_INFO_PATH,
    INVENTORY_FILE,
    STEAM_ID_MAPPING_FILE,
    SYNC_RECORD_FILE,
    UNMATCHED_CANDIDATES_FILE,
    USER_STATE_DB_FILE,
)
from nosteam2steam.user_state.db import UserStateDatabase
from nosteam2steam.user_state.migrations import migrate_by_type

_default_user_state_db: Optional[UserStateDatabase] = None


def get_user_state_db(db_path: str = USER_STATE_DB_FILE) -> UserStateDatabase:
    """Returns singleton instance of UserStateDatabase for the application."""
    global _default_user_state_db
    if _default_user_state_db is None or _default_user_state_db.db_path != db_path:
        _default_user_state_db = UserStateDatabase(db_path=db_path)
    return _default_user_state_db


def resolve_user_state_db(
    db_or_path: Optional[Any] = None,
    legacy_json_type: Optional[str] = None,
) -> UserStateDatabase:
    """
    Resolves a UserStateDatabase instance from an existing instance, database path,
    or legacy JSON file path (transparently importing it into an isolated SQLite database).
    """
    if isinstance(db_or_path, UserStateDatabase):
        return db_or_path

    default_paths = {
        str(DEFAULT_GAMES_INFO_PATH),
        str(STEAM_ID_MAPPING_FILE),
        str(INVENTORY_FILE),
        str(SYNC_RECORD_FILE),
        str(UNMATCHED_CANDIDATES_FILE),
        str(USER_STATE_DB_FILE),
    }

    if db_or_path is not None and str(db_or_path) not in default_paths:
        p_str = str(db_or_path)
        if p_str.endswith(".json"):
            db_path = str(os.path.splitext(p_str)[0] + ".sqlite3")
            user_db = UserStateDatabase(db_path=db_path, auto_migrate=False)
            if os.path.exists(p_str):
                conn = user_db.get_connection()
                migrate_by_type(conn.cursor(), p_str, legacy_json_type)
                conn.commit()
            return user_db
        return UserStateDatabase(db_path=p_str, auto_migrate=False)

    return get_user_state_db()

