"""Ludusavi and Game Backup Monitor manifest download and indexing subsystem."""

from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
import json
import logging
import os
import pickle
import time
from typing import Any, Dict, List, Optional

import requests

from nosteam2steam.config import INDEX_DIR, XML_FILE, XML_URL, YAML_FILE, YAML_URL
from nosteam2steam.identification.manifest_compiler import manifest_db_is_current
from nosteam2steam.identification.manifest_db import (
    GenericLazyMapping,
    InstallDirMapping,
    ManifestDatabase,
    build_manifest_database,
)

logger = logging.getLogger(__name__)

MANIFEST_TTL_SECONDS = 86400  # 24 hours


def _is_destination_fresh(destination: str, force: bool) -> bool:
    if force or not os.path.exists(destination):
        return False
    file_age = time.time() - os.path.getmtime(destination)
    if file_age < MANIFEST_TTL_SECONDS:
        logger.debug(f"File {destination} is within TTL ({int(file_age)}s old); skipping remote checks.")
        return True
    return False


def _is_etag_matched(destination: str, remote_etag: str) -> bool:
    etag_file = destination + ".etag"
    if not os.path.exists(etag_file):
        return False
    with open(etag_file, "r") as f:
        local_etag = f.read().strip()
    return remote_etag == local_etag


def _parse_http_date(value: Optional[str]) -> Optional[float]:
    """Timestamp of an HTTP date header, or None when missing or malformed.

    The header used to be compared as text with ``time.ctime()`` of the local file, which
    orders by weekday name: a newer remote file dated on a Friday looked older than a local
    copy saved on a Monday. (The manifest servers currently send only an ETag.)
    """
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).timestamp()
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def _is_remote_unchanged(
    destination: str, remote_last_modified: Optional[str], remote_etag: Optional[str]
) -> bool:
    if not os.path.exists(destination):
        return False

    remote_mtime = _parse_http_date(remote_last_modified)
    if remote_mtime is not None and remote_mtime <= os.path.getmtime(destination):
        logger.info(f"File {destination} has not changed (Last-Modified).")
        return True

    if remote_etag and _is_etag_matched(destination, remote_etag):
        logger.info(f"File {destination} has not changed (ETag).")
        return True

    return False


def _save_downloaded_payload(
    destination: str, content: bytes, remote_etag: Optional[str]
) -> None:
    with open(destination, "wb") as file:
        file.write(content)
    logger.info(f"File downloaded and saved to: {destination}")

    if remote_etag:
        with open(destination + ".etag", "w") as f:
            f.write(remote_etag)


def download_file(url: str, destination: str, force: bool = False) -> bool:
    try:
        if _is_destination_fresh(destination, force):
            return False

        response = requests.head(url, allow_redirects=True, timeout=10)
        response.raise_for_status()

        remote_last_modified = response.headers.get("Last-Modified")
        remote_etag = response.headers.get("ETag")

        if _is_remote_unchanged(destination, remote_last_modified, remote_etag):
            return False

        response = requests.get(url, timeout=30)
        response.raise_for_status()
        _save_downloaded_payload(destination, response.content, remote_etag)
        return True
    except requests.RequestException as e:
        logger.error(f"Error downloading file {url}: {e}")
        return False


def load_index_from_file(file_path: str) -> Optional[Dict]:
    if not os.path.exists(file_path):
        return None
    try:
        with open(file_path, "r", encoding="utf-8") as file:
            return json.load(file)
    except Exception as e:
        logger.error(f"Error loading index from {file_path}: {e}")
        return None


def create_or_update_indexes(load_repository: bool = True) -> Dict[str, Any]:
    """Downloads changed manifests and rebuilds the SQLite index when needed.

    ``load_repository=False`` only refreshes the files on disk; it is used by
    :class:`ManifestRepository` itself, which must not construct a new repository
    while loading (that recursed forever when the manifests could not be downloaded).
    """
    index_dir = INDEX_DIR
    os.makedirs(index_dir, exist_ok=True)
    sqlite_path = os.path.join(index_dir, "manifest.sqlite3")

    with ThreadPoolExecutor(max_workers=2) as executor:
        xml_future = executor.submit(download_file, XML_URL, XML_FILE)
        yaml_future = executor.submit(download_file, YAML_URL, YAML_FILE)
        xml_changed = xml_future.result()
        yaml_changed = yaml_future.result()

    needs_sqlite = xml_changed or yaml_changed or not manifest_db_is_current(sqlite_path)
    if needs_sqlite and os.path.exists(YAML_FILE):
        try:
            build_manifest_database(sqlite_path, YAML_FILE, XML_FILE)
        except Exception as e:
            logger.error(f"Error compiling SQLite manifest database: {e}")

    logger.info("Manifest indexes verified and ready.")
    if not load_repository:
        return {}
    repo = get_manifest_repository(index_dir=index_dir, force_reload=True)
    return {
        "xml": repo.xml_index,
        "yaml": {
            "by_name": repo.by_name,
            "by_exe": repo.by_exe,
            "by_steam_id": repo.by_steam_id,
            "by_gog_id": repo.by_gog_id,
            "by_install_dir": repo.by_install_dir,
            "by_path": repo.by_path,
        },
        "repository": repo,
    }


def verify_and_download_files() -> Dict[str, Any]:
    if not os.path.exists(XML_FILE):
        logger.info(f"XML file not found in path: {XML_FILE}, downloading...")
        if not download_file(XML_URL, XML_FILE):
            logger.error("Unable to download the XML file.")

    if not os.path.exists(YAML_FILE):
        logger.info(f"YAML file not found in path: {YAML_FILE}, downloading...")
        if not download_file(YAML_URL, YAML_FILE):
            logger.error("Unable to download the YAML file.")

    return create_or_update_indexes()


class ManifestRepository:
    """Encapsulates manifest indexing, caching, and multi-key querying."""

    def __init__(self, index_dir: str = INDEX_DIR, preloaded: Optional[Dict[str, Any]] = None):
        self.index_dir = index_dir
        self.index_files = {
            "xml": os.path.join(index_dir, "xml_index.json"),
            "yaml": os.path.join(index_dir, "yaml_index.json"),
        }
        self.sqlite_db: Optional[ManifestDatabase] = None
        self.xml_index: Any = {}
        self.by_exe: Any = {}
        self.by_path: Any = {}
        self.by_install_dir: Any = {}
        self.by_gog_id: Any = {}
        self.by_steam_id: Any = {}
        self.by_name: Any = {}
        self.by_name_fuzzy: Any = {}
        self._load(preloaded)

    def _init_sqlite(self, sqlite_path: str) -> None:
        db = ManifestDatabase(sqlite_path)
        self.sqlite_db = db
        self.by_install_dir = InstallDirMapping(db)
        self.by_exe = GenericLazyMapping(db.get_by_exe, lambda k: db.get_by_exe(k) is not None)
        self.by_path = GenericLazyMapping(db.get_by_path, lambda k: db.get_by_path(k) is not None)
        self.by_steam_id = GenericLazyMapping(db.get_by_steam_id, lambda k: db.get_by_steam_id(k) is not None)
        self.by_gog_id = GenericLazyMapping(db.get_by_gog_id, lambda k: db.get_by_gog_id(k) is not None)
        self.by_name = GenericLazyMapping(db.get_by_name, lambda k: db.get_by_name(k) is not None)
        self.xml_index = GenericLazyMapping(db.get_xml_game_name, lambda k: db.get_xml_game_name(k) is not None)
        logger.debug("ManifestRepository initialized using SQLite database.")

    def _unpack_yaml_dict(self, yaml_data: Dict[str, Any]) -> None:
        meta = yaml_data.get("_metadata", [])
        valid = lambda i: i < len(meta)
        self.by_exe = {k: meta[i] for k, i in yaml_data.get("by_exe", {}).items() if valid(i)}
        self.by_path = {k: meta[i] for k, i in yaml_data.get("by_path", {}).items() if valid(i)}
        self.by_install_dir = {
            k: {**meta[d["_meta"]], "launch": d.get("launch", {})}
            for k, d in yaml_data.get("by_install_dir", {}).items()
            if valid(d.get("_meta", -1))
        }
        self.by_gog_id = {k: meta[i] for k, i in yaml_data.get("by_gog_id", {}).items() if valid(i)}
        self.by_steam_id = {k: meta[i] for k, i in yaml_data.get("by_steam_id", {}).items() if valid(i)}
        self.by_name = {k: meta[i] for k, i in yaml_data.get("by_name", {}).items() if valid(i)}
        self.by_name_fuzzy = {
            k: [meta[i] for i in list(dict.fromkeys(ids)) if valid(i)]
            for k, ids in yaml_data.get("by_name_fuzzy", {}).items()
        }

    def _init_preloaded(self, preloaded: Dict[str, Any]) -> None:
        self.xml_index = preloaded.get("xml") or {}
        if yaml_data := preloaded.get("yaml"):
            self._unpack_yaml_dict(yaml_data)

    def _load_from_pickle(self) -> bool:
        pickle_views_path = os.path.join(self.index_dir, "manifest_views.pkl")
        yaml_index_path = self.index_files["yaml"]
        is_fresh = os.path.exists(pickle_views_path) and (
            not os.path.exists(yaml_index_path) or os.path.getmtime(pickle_views_path) >= os.path.getmtime(yaml_index_path)
        )
        if not is_fresh:
            return False
        try:
            with open(pickle_views_path, "rb") as pf:
                cached = pickle.load(pf)
            self.xml_index = cached.get("xml_index", {})
            self.by_exe = cached.get("by_exe", {})
            self.by_path = cached.get("by_path", {})
            self.by_install_dir = cached.get("by_install_dir", {})
            self.by_gog_id = cached.get("by_gog_id", {})
            self.by_steam_id = cached.get("by_steam_id", {})
            self.by_name = cached.get("by_name", {})
            self.by_name_fuzzy = cached.get("by_name_fuzzy", {})
            logger.debug("Loaded pre-computed manifest views from binary cache (manifest_views.pkl).")
            return True
        except Exception as e:
            logger.debug(f"Could not load binary manifest views cache: {e}")
            return False

    def _save_pickle_cache(self) -> None:
        pickle_views_path = os.path.join(self.index_dir, "manifest_views.pkl")
        try:
            views_data = {
                "xml_index": self.xml_index,
                "by_exe": self.by_exe,
                "by_path": self.by_path,
                "by_install_dir": self.by_install_dir,
                "by_gog_id": self.by_gog_id,
                "by_steam_id": self.by_steam_id,
                "by_name": self.by_name,
                "by_name_fuzzy": self.by_name_fuzzy,
            }
            with open(pickle_views_path, "wb") as pf:
                pickle.dump(views_data, pf, protocol=pickle.HIGHEST_PROTOCOL)
            logger.debug("Saved pre-computed manifest views to manifest_views.pkl.")
        except Exception as e:
            logger.debug(f"Could not save binary manifest views cache: {e}")

    def _load(self, preloaded: Optional[Dict[str, Any]] = None, first_attempt: bool = True) -> None:
        if preloaded is not None:
            self._init_preloaded(preloaded)
            return

        sqlite_path = os.path.join(self.index_dir, "manifest.sqlite3")
        if os.path.exists(sqlite_path):
            if not manifest_db_is_current(sqlite_path) and os.path.exists(YAML_FILE):
                logger.info("Manifest database was built by an older version; rebuilding it.")
                try:
                    build_manifest_database(sqlite_path, YAML_FILE, XML_FILE)
                except Exception as e:
                    logger.error(f"Error compiling SQLite manifest database: {e}")
            self._init_sqlite(sqlite_path)
            return

        if self._load_from_pickle():
            return

        idx = {k: load_index_from_file(v) for k, v in self.index_files.items()}
        if all(idx.values()):
            self._init_preloaded(idx)
            self._save_pickle_cache()
            return

        if first_attempt:
            logger.info("Generating manifest indexes...")
            create_or_update_indexes(load_repository=False)
            return self._load(first_attempt=False)

        logger.error("Could not load manifest indexes.")

    def get_by_steam_id(self, steam_id: str) -> Optional[Dict[str, Any]]:
        if self.sqlite_db is not None:
            return self.sqlite_db.get_by_steam_id(steam_id)
        return self.by_steam_id.get(steam_id)

    def get_by_gog_id(self, gog_id: str) -> Optional[Dict[str, Any]]:
        if self.sqlite_db is not None:
            return self.sqlite_db.get_by_gog_id(gog_id)
        return self.by_gog_id.get(gog_id)

    def get_by_path(self, rel_path: str) -> Optional[Dict[str, Any]]:
        if self.sqlite_db is not None:
            return self.sqlite_db.get_by_path(rel_path)
        return self.by_path.get(rel_path)

    def get_by_exe(self, exe_name: str) -> Optional[Dict[str, Any]]:
        if self.sqlite_db is not None:
            return self.sqlite_db.get_by_exe(exe_name)
        return self.by_exe.get(exe_name.lower())

    def get_by_exes(self, exe_names: List[str]) -> Dict[str, Dict[str, Any]]:
        if self.sqlite_db is not None:
            return self.sqlite_db.get_by_exes(exe_names)
        return {e.lower(): self.by_exe[e.lower()] for e in exe_names if e.lower() in self.by_exe}

    def get_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        if self.sqlite_db is not None:
            return self.sqlite_db.get_by_name(name)
        return self.by_name.get(name.lower())

    def get_gbm_config_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        if self.sqlite_db is not None:
            return self.sqlite_db.get_gbm_config_by_name(name)
        entry = self.by_name.get(name.lower())
        if isinstance(entry, dict) and entry.get("gbm_config"):
            return entry["gbm_config"]
        return None

    def get_xml_game_name(self, stem: str) -> Optional[str]:
        if self.sqlite_db is not None:
            return self.sqlite_db.get_xml_game_name(stem)
        return self.xml_index.get(stem.lower())

    def get_xml_game_names(self, stems: List[str]) -> Dict[str, str]:
        if self.sqlite_db is not None:
            return self.sqlite_db.get_xml_game_names(stems)
        return {s.lower(): self.xml_index[s.lower()] for s in stems if s.lower() in self.xml_index}

    def get_fuzzy_matches(self, term: str) -> List[Dict[str, Any]]:
        if self.sqlite_db is not None:
            return self.sqlite_db.get_fuzzy_matches(term)
        return self.by_name_fuzzy.get(term.lower(), [])

    def get_fuzzy_matches_by_tokens(self, tokens: List[str], limit: int = 100) -> List[Dict[str, Any]]:
        if self.sqlite_db is not None:
            return self.sqlite_db.get_fuzzy_matches_by_tokens(tokens, limit=limit)
        hits: Dict[int, int] = {}
        entries: Dict[int, Dict[str, Any]] = {}
        for t in {t.lower() for t in tokens if t}:
            for entry in self.by_name_fuzzy.get(t, []):
                hits[id(entry)] = hits.get(id(entry), 0) + 1
                entries[id(entry)] = entry
        ranked = sorted(entries, key=lambda k: -hits[k])
        return [entries[k] for k in ranked[:limit]]

    @property
    def _views(self) -> Dict[str, Any]:
        return {
            "xml": self.xml_index,
            "yaml_by_exe": self.by_exe,
            "yaml_by_path": self.by_path,
            "yaml_by_install_dir": self.by_install_dir,
            "yaml_by_gog_id": self.by_gog_id,
            "yaml_by_steam_id": self.by_steam_id,
            "yaml_by_name": self.by_name,
            "yaml_by_name_fuzzy": self.by_name_fuzzy,
        }

    def get(self, key: str, default: Any = None) -> Any:
        return self._views.get(key, default)

    def __getitem__(self, key: str) -> Any:
        return self._views[key]

    def close(self) -> None:
        """Closes underlying SQLite connection manager if active."""
        if self.sqlite_db is not None:
            self.sqlite_db.close()


_default_manifest_repository: Optional[ManifestRepository] = None


def get_manifest_repository(index_dir: str = INDEX_DIR, force_reload: bool = False) -> ManifestRepository:
    """Returns a memoized, process-wide ManifestRepository instance."""
    global _default_manifest_repository
    if _default_manifest_repository is None or force_reload:
        if _default_manifest_repository is not None:
            _default_manifest_repository.close()
        _default_manifest_repository = ManifestRepository(index_dir=index_dir)
    return _default_manifest_repository
