"""SQLite-backed storage and indexed query engine for game manifests."""

from collections.abc import Mapping
import json
import logging
import re
import sqlite3
import threading
from typing import Any, Dict, Iterator, List, Optional, Tuple

from nosteam2steam.identification.manifest_compiler import build_manifest_database

logger = logging.getLogger(__name__)

__all__ = [
    "ManifestDatabase",
    "GenericLazyMapping",
    "InstallDirMapping",
    "build_manifest_database",
]


def _alphanumeric(name: str) -> str:
    """A name lowercased without punctuation or spaces, as the backup tools compare names."""
    return re.sub(r"[^\w]", "", str(name or "").lower())


def _format_gbm_config_row(row: Tuple[Any, ...]) -> Dict[str, Any]:
    return {
        "original_name": row[0],
        "GBM_ID": row[1] or "",
        "ProcessName": row[2] or "",
        "windows_path": row[3],
        "is_folder": bool(row[4]),
        "FileType": row[5] or "",
        "ExcludeList": row[6] or "",
        "OS": row[7] if row[7] is not None else 1,
        "Tags": json.loads(row[8]) if row[8] else [],
    }


def _format_manifest_entry(
    row: Tuple[Any, ...], launch_json: Optional[str] = None
) -> Dict[str, Any]:
    entry: Dict[str, Any] = {
        "game_name": row[0],
        "steam_id": row[1],
        "gog_id": row[2],
        "lutris_id": row[3],
        "alias": json.loads(row[4]) if row[4] else None,
        "files": json.loads(row[5]) if row[5] else {},
    }
    if launch_json is not None:
        entry["launch"] = json.loads(launch_json) if launch_json else {}

    if len(row) >= 15 and row[8]:
        entry["gbm_config"] = {
            "original_name": row[6] or row[0],
            "GBM_ID": row[14] or "",
            "ProcessName": row[7] or "",
            "windows_path": row[8],
            "is_folder": bool(row[9]),
            "FileType": row[10] or "",
            "ExcludeList": row[11] or "",
            "OS": row[12] if row[12] is not None else 1,
            "Tags": json.loads(row[13]) if row[13] else [],
        }
    else:
        entry["gbm_config"] = None

    return entry


_SELECT_GAME_FIELDS = """
    g.game_name, g.steam_id, g.gog_id, g.lutris_id, g.alias, g.files_json,
    c.game_name, c.process_name, c.windows_path, c.is_folder, c.file_type, c.exclude_list, c.os, c.tags_json, c.gbm_id
"""


class ManifestDatabase:
    """Thread-safe SQLite connection manager for querying manifest records."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._local = threading.local()

    def get_connection(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn") or self._local.conn is None:
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
            self._local.conn = conn
        return self._local.conn

    def close(self) -> None:
        if hasattr(self._local, "conn") and self._local.conn is not None:
            self._local.conn.close()
            self._local.conn = None

    def get_by_steam_id(self, steam_id: str) -> Optional[Dict[str, Any]]:
        cur = self.get_connection().cursor()
        query = f"SELECT {_SELECT_GAME_FIELDS} FROM ludusavi_games g LEFT JOIN gbm_configs c ON g.id = c.game_id WHERE g.steam_id = ? LIMIT 1"
        cur.execute(query, (str(steam_id),))
        row = cur.fetchone()
        return _format_manifest_entry(row) if row else None

    def get_by_gog_id(self, gog_id: str) -> Optional[Dict[str, Any]]:
        cur = self.get_connection().cursor()
        query = f"SELECT {_SELECT_GAME_FIELDS} FROM ludusavi_games g LEFT JOIN gbm_configs c ON g.id = c.game_id WHERE g.gog_id = ? LIMIT 1"
        cur.execute(query, (str(gog_id),))
        row = cur.fetchone()
        return _format_manifest_entry(row) if row else None

    def get_by_exe(self, exe_name: str) -> Optional[Dict[str, Any]]:
        cur = self.get_connection().cursor()
        query = f"""
            SELECT {_SELECT_GAME_FIELDS}
            FROM ludusavi_executables e
            JOIN ludusavi_games g ON e.game_id = g.id
            LEFT JOIN gbm_configs c ON g.id = c.game_id
            WHERE e.exe_name = ?
            LIMIT 1
        """
        cur.execute(query, (exe_name.lower(),))
        row = cur.fetchone()
        return _format_manifest_entry(row) if row else None

    def get_by_exes(self, exe_names: List[str]) -> Dict[str, Dict[str, Any]]:
        if not exe_names:
            return {}
        cur = self.get_connection().cursor()
        placeholders = ",".join("?" for _ in exe_names)
        query = f"""
            SELECT e.exe_name, {_SELECT_GAME_FIELDS}
            FROM ludusavi_executables e
            JOIN ludusavi_games g ON e.game_id = g.id
            LEFT JOIN gbm_configs c ON g.id = c.game_id
            WHERE e.exe_name IN ({placeholders})
        """
        cur.execute(query, [name.lower() for name in exe_names])
        results: Dict[str, Dict[str, Any]] = {}
        for row in cur.fetchall():
            results[row[0].lower()] = _format_manifest_entry(row[1:])
        return results

    def get_by_path(self, rel_path: str) -> Optional[Dict[str, Any]]:
        cur = self.get_connection().cursor()
        query = f"""
            SELECT {_SELECT_GAME_FIELDS}
            FROM ludusavi_launch_paths p
            JOIN ludusavi_games g ON p.game_id = g.id
            LEFT JOIN gbm_configs c ON g.id = c.game_id
            WHERE p.launch_path = ?
            LIMIT 1
        """
        cur.execute(query, (rel_path.lower(),))
        row = cur.fetchone()
        return _format_manifest_entry(row) if row else None

    def get_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        cur = self.get_connection().cursor()
        query = f"""
            SELECT {_SELECT_GAME_FIELDS}
            FROM ludusavi_names n
            JOIN ludusavi_games g ON n.game_id = g.id
            LEFT JOIN gbm_configs c ON g.id = c.game_id
            WHERE n.name_normalized = ?
            LIMIT 1
        """
        cur.execute(query, (name.lower(),))
        row = cur.fetchone()
        return _format_manifest_entry(row) if row else None

    def get_gbm_config_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        cur = self.get_connection().cursor()
        query = """
            SELECT game_name, gbm_id, process_name, windows_path, is_folder, file_type, exclude_list, os, tags_json
            FROM gbm_configs
            WHERE lower(game_name) = ?
            LIMIT 1
        """
        cur.execute(query, (name.lower(),))
        row = cur.fetchone()
        if row:
            return _format_gbm_config_row(row)

        alt_entry = self.get_by_name(name)
        if alt_entry and alt_entry.get("gbm_config"):
            return alt_entry["gbm_config"]

        # As the first versions did: the same name without punctuation or spaces
        # ("Iratus Lord of the Dead" / "Iratus: Lord of the Dead"). The list is small.
        wanted = _alphanumeric(name)
        if wanted:
            cur.execute(
                "SELECT game_name, gbm_id, process_name, windows_path, is_folder, file_type, exclude_list, os, tags_json "
                "FROM gbm_configs ORDER BY rowid"
            )
            for row in cur.fetchall():
                if _alphanumeric(row[0]) == wanted:
                    return _format_gbm_config_row(row)
        return None

    def get_xml_game_name(self, stem: str) -> Optional[str]:
        cur = self.get_connection().cursor()
        cur.execute("SELECT game_name FROM gbm_processes WHERE process_name = ? LIMIT 1", (stem.lower(),))
        row = cur.fetchone()
        return row[0] if row else None

    def get_xml_game_names(self, stems: List[str]) -> Dict[str, str]:
        if not stems:
            return {}
        norm_stems = [s.lower() for s in stems]
        cur = self.get_connection().cursor()
        placeholders = ",".join("?" for _ in norm_stems)
        cur.execute(
            f"SELECT process_name, game_name FROM gbm_processes WHERE process_name IN ({placeholders})",
            norm_stems,
        )
        return {row[0]: row[1] for row in cur.fetchall()}

    def get_fuzzy_matches(self, term: str, limit: int = 50) -> List[Dict[str, Any]]:
        cur = self.get_connection().cursor()
        query = f"""
            SELECT DISTINCT {_SELECT_GAME_FIELDS}
            FROM ludusavi_fuzzy f
            JOIN ludusavi_games g ON f.game_id = g.id
            LEFT JOIN gbm_configs c ON g.id = c.game_id
            WHERE f.token = ?
            LIMIT ?
        """
        cur.execute(query, (term.lower(), limit))
        rows = cur.fetchall()
        return [_format_manifest_entry(r) for r in rows]

    def get_fuzzy_matches_by_tokens(self, tokens: List[str], limit: int = 100) -> List[Dict[str, Any]]:
        """Games sharing title words with ``tokens``, those sharing the most words first.

        Common words ("the" alone is in thousands of titles) would otherwise fill the
        limit with arbitrary games before the relevant ones are reached.
        """
        norm_tokens = sorted({t.lower() for t in tokens if t})
        if not norm_tokens:
            return []
        cur = self.get_connection().cursor()
        placeholders = ",".join("?" for _ in norm_tokens)
        query = f"""
            SELECT {_SELECT_GAME_FIELDS}
            FROM (
                SELECT game_id, COUNT(DISTINCT token) AS hits
                FROM ludusavi_fuzzy
                WHERE token IN ({placeholders})
                GROUP BY game_id
                ORDER BY hits DESC, game_id
                LIMIT ?
            ) f
            JOIN ludusavi_games g ON f.game_id = g.id
            LEFT JOIN gbm_configs c ON g.id = c.game_id
            ORDER BY f.hits DESC, g.id
        """
        cur.execute(query, (*norm_tokens, limit))
        rows = cur.fetchall()
        return [_format_manifest_entry(r) for r in rows]

    def has_install_dir(self, install_dir: str) -> bool:
        cur = self.get_connection().cursor()
        cur.execute("SELECT 1 FROM ludusavi_install_dirs WHERE install_dir = ? LIMIT 1", (install_dir.lower(),))
        return cur.fetchone() is not None

    def get_by_install_dir(self, install_dir: str) -> Optional[Dict[str, Any]]:
        cur = self.get_connection().cursor()
        query = f"""
            SELECT {_SELECT_GAME_FIELDS}, d.launch_json
            FROM ludusavi_install_dirs d
            JOIN ludusavi_games g ON d.game_id = g.id
            LEFT JOIN gbm_configs c ON g.id = c.game_id
            WHERE d.install_dir = ?
            LIMIT 1
        """
        cur.execute(query, (install_dir.lower(),))
        row = cur.fetchone()
        if not row:
            return None
        return _format_manifest_entry(row[:15], row[15])

    def iter_install_dirs(self) -> Iterator[str]:
        cur = self.get_connection().cursor()
        cur.execute("SELECT install_dir FROM ludusavi_install_dirs")
        for row in cur.fetchall():
            yield row[0]

    def count_install_dirs(self) -> int:
        cur = self.get_connection().cursor()
        cur.execute("SELECT count(*) FROM ludusavi_install_dirs")
        row = cur.fetchone()
        return int(row[0]) if row else 0


class InstallDirMapping(Mapping[str, Dict[str, Any]]):
    """Dictionary-like lazy view for install directory lookups."""

    def __init__(self, db: ManifestDatabase):
        self._db = db

    def __getitem__(self, key: str) -> Dict[str, Any]:
        result = self._db.get_by_install_dir(key)
        if result is None:
            raise KeyError(key)
        return result

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        return self._db.has_install_dir(key)

    def __iter__(self) -> Iterator[str]:
        return self._db.iter_install_dirs()

    def __len__(self) -> int:
        return self._db.count_install_dirs()


class GenericLazyMapping(Mapping[str, Any]):
    """Generic mapping view translating key lookups to database getter functions."""

    def __init__(self, getter: Any, key_check: Any):
        self._getter = getter
        self._key_check = key_check

    def __getitem__(self, key: str) -> Any:
        result = self._getter(key)
        if result is None:
            raise KeyError(key)
        return result

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        return bool(self._key_check(key))

    def __iter__(self) -> Iterator[str]:
        return iter(())

    def __len__(self) -> int:
        return 0
