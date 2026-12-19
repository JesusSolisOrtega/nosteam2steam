"""Process-wide access to the UserStateDatabase."""

from typing import Optional

from nosteam2steam.config import USER_STATE_DB_FILE
from nosteam2steam.user_state.db import UserStateDatabase

_default_user_state_db: Optional[UserStateDatabase] = None


def get_user_state_db(db_path: str = USER_STATE_DB_FILE) -> UserStateDatabase:
    """Returns singleton instance of UserStateDatabase for the application."""
    global _default_user_state_db
    if _default_user_state_db is None or _default_user_state_db.db_path != db_path:
        _default_user_state_db = UserStateDatabase(db_path=db_path)
    return _default_user_state_db


def user_db(db: Optional[UserStateDatabase] = None) -> UserStateDatabase:
    """Returns ``db`` or, when omitted, the application database."""
    return db if db is not None else get_user_state_db()
