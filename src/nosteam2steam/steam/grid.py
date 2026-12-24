"""Steam grid and artwork management subsystem."""

import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

import requests

from nosteam2steam.atomic import atomic_write
from nosteam2steam.steam.icon_extractor import extract_icon
from nosteam2steam.steam.ids import long_app_id

logger = logging.getLogger(__name__)

USER_AGENT = "NoSteam2Steam/2.0"
MISS_TTL_SECONDS = 7 * 24 * 3600
_DEFINITIVE_MISS_STATUSES = {404, 410}

_thread_local = threading.local()


def _session() -> requests.Session:
    """Per-thread HTTP session so artwork downloads reuse TCP/TLS connections."""
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = requests.Session()
        session.headers["User-Agent"] = USER_AGENT
        _thread_local.session = session
    return session


class _MissCache:
    """Remembers URLs/queries that definitively returned nothing, to avoid re-requesting them every run."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: Dict[str, float] = {}
        self._path: Optional[str] = None
        self._dirty = False

    def load(self, path: str) -> None:
        with self._lock:
            self._path = path
            self._entries = {}
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                now = time.time()
                self._entries = {
                    k: float(v) for k, v in data.items() if isinstance(v, (int, float)) and now - v < MISS_TTL_SECONDS
                }
            except (OSError, ValueError):
                pass

    def reset(self) -> None:
        with self._lock:
            self._entries = {}
            self._path = None
            self._dirty = False

    def is_miss(self, key: str) -> bool:
        with self._lock:
            ts = self._entries.get(key)
            return ts is not None and time.time() - ts < MISS_TTL_SECONDS

    def add(self, key: str) -> None:
        with self._lock:
            self._entries[key] = time.time()
            self._dirty = True

    def save(self) -> None:
        with self._lock:
            if not self._path or not self._dirty:
                return
            try:
                os.makedirs(os.path.dirname(self._path), exist_ok=True)
                with atomic_write(self._path, mode="w", encoding="utf-8") as f:
                    json.dump(self._entries, f)
                self._dirty = False
            except OSError as e:
                logger.debug(f"Could not persist artwork miss cache: {e}")


miss_cache = _MissCache()


def download_image(url: str, path: str) -> bool:
    if miss_cache.is_miss(url):
        return False
    try:
        response = _session().get(url, timeout=10)
        if response.status_code in _DEFINITIVE_MISS_STATUSES:
            miss_cache.add(url)
        if response.status_code == 200 and len(response.content) > 0:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            temp_path = f"{path}.tmp_{os.getpid()}_{threading.get_ident()}"
            with open(temp_path, "wb") as f:
                f.write(response.content)
            os.replace(temp_path, path)
            return True
        else:
            logger.debug(f"Could not download image from {url}. Status code: {response.status_code}")
    except Exception as e:
        logger.debug(f"Error downloading image from {url}: {e}")
    return False


# Store search results compared with the title; 95 is the same title spelled with
# other spacing or punctuation ("DeadCells", "Dead Cells").
STORE_SEARCH_RESULTS_CHECKED = 5
STORE_TITLE_MIN_SCORE = 95


def search_steam_app_id(game_name: str) -> Optional[str]:
    """Resolves Steam AppID using public Steam Store search API.

    Only a result with the same title is taken: the first result can be another game
    ("Hollow Knight: Silksong"), a remaster or a soundtrack, and its artwork would replace
    the right one from Lutris.
    """
    from nosteam2steam.identification.heuristics import simple_match_score

    if not game_name:
        return None
    cache_key = f"steam-search:{game_name.lower()}"
    if miss_cache.is_miss(cache_key):
        return None
    try:
        url = f"https://store.steampowered.com/api/storesearch/?term={quote(game_name)}&l=english&cc=US"
        response = _session().get(url, timeout=5)
        if response.status_code == 200:
            data = response.json()
            for item in data.get("items", [])[:STORE_SEARCH_RESULTS_CHECKED]:
                if simple_match_score(game_name, str(item.get("name", ""))) >= STORE_TITLE_MIN_SCORE:
                    return str(item["id"])
            miss_cache.add(cache_key)
    except Exception as e:
        logger.debug(f"Error querying Steam Store search for {game_name}: {e}")
    return None


def get_steam_images(app_id: str) -> Dict[str, str]:
    """Gets image URLs from Steam Akamai CDN."""
    base_url = f"https://cdn.akamai.steamstatic.com/steam/apps/{app_id}"
    return {
        "header": f"{base_url}/header.jpg",
        "library_hero": f"{base_url}/library_hero.jpg",
        "logo": f"{base_url}/logo.png",
        "library_600x900": f"{base_url}/library_600x900.jpg",
    }


def get_gog_images(gog_id: str) -> Dict[str, str]:
    """Gets official artwork URLs from GOG Galaxy public product API."""
    if not gog_id:
        return {}
    try:
        url = f"https://api.gog.com/products/{gog_id}"
        response = _session().get(url, timeout=4)
        if response.status_code == 200:
            data = response.json()
            images = data.get("images", {})

            def _norm(u: Optional[str]) -> str:
                if not u:
                    return ""
                return f"https:{u}" if u.startswith("//") else u

            return {
                "icon": _norm(images.get("icon")),
                "sidebar_icon": _norm(images.get("sidebarIcon")),
                "background": _norm(images.get("background")),
                "logo": _norm(images.get("logo")),
            }
    except Exception as e:
        logger.debug(f"Error fetching GOG images for ID {gog_id}: {e}")
    return {}


def _sync_bigpicture_banner(grid_path: str, header_file: Optional[str], bigpicture_appid: Optional[str]) -> None:
    """Duplicates standard header to Big Picture format for compatibility."""
    if not bigpicture_appid or not header_file:
        return
    bigpicture_image_path = os.path.join(grid_path, f"{bigpicture_appid}.jpg")
    if not os.path.exists(bigpicture_image_path) and os.path.exists(header_file):
        try:
            import shutil

            shutil.copyfile(header_file, bigpicture_image_path)
        except Exception as e:
            logger.debug(f"Error copying image for Big Picture: {e}")


def _collect_asset_candidates(
    game_data: Dict[str, Any],
) -> Tuple[Dict[str, List[Optional[str]]], List[Optional[str]]]:
    """Retrieves candidates across Steam, GOG, and Lutris for each artwork asset slot."""
    providers = game_data.get("providers", [])
    steam_appid = next((p["id"] for p in providers if p.get("service") == "steam"), None)
    gog_id = next((p["id"] for p in providers if p.get("service") == "gog"), None)

    if not steam_appid and game_data.get("name"):
        steam_appid = search_steam_app_id(game_data["name"])

    steam_images = get_steam_images(steam_appid) if steam_appid else {}
    gog_images = get_gog_images(gog_id) if gog_id else {}

    lutris_images = {
        "header": game_data.get("banner_url", ""),
        "library_hero": game_data.get("background_image", "") or game_data.get("banner_url", ""),
        "logo": "",
        "library_600x900": game_data.get("coverart", ""),
        "icon": game_data.get("icon_url", ""),
    }

    asset_candidates = {
        "header": [steam_images.get("header"), lutris_images.get("header")],
        "library_hero": [
            steam_images.get("library_hero"),
            gog_images.get("background"),
            lutris_images.get("library_hero"),
        ],
        "logo": [steam_images.get("logo"), gog_images.get("logo"), lutris_images.get("logo")],
        "library_600x900": [steam_images.get("library_600x900"), lutris_images.get("library_600x900")],
    }
    icon_candidates = [gog_images.get("icon"), lutris_images.get("icon")]
    return asset_candidates, icon_candidates


def _resolve_shortcut_icon(
    icons_path: str,
    app_id_short: str,
    network_icon_candidates: List[Optional[str]],
    exe_path: Optional[str] = None,
) -> Optional[str]:
    """Resolves shortcut icon through network downloads or PE binary resource extraction."""
    for icon_url in network_icon_candidates:
        if icon_url and icon_url.startswith(("http://", "https://")):
            ext = "ico" if icon_url.lower().endswith(".ico") else "png"
            target_path = os.path.join(icons_path, f"{app_id_short}.{ext}")
            if os.path.exists(target_path) or download_image(icon_url, target_path):
                return target_path

    if exe_path and os.path.exists(exe_path):
        fallback_icon_path = os.path.join(icons_path, f"{app_id_short}.ico")
        if os.path.exists(fallback_icon_path) or extract_icon(exe_path, fallback_icon_path):
            return fallback_icon_path

    return None


def artwork_paths(app_id_short: str, user_config_dir: str) -> Dict[str, str]:
    """Paths of the grid images Steam reads for a non-Steam shortcut."""
    grid_path = os.path.join(user_config_dir, "grid")
    return {
        "header": os.path.join(grid_path, f"{app_id_short}.jpg"),
        "library_hero": os.path.join(grid_path, f"{app_id_short}_hero.jpg"),
        "logo": os.path.join(grid_path, f"{app_id_short}_logo.png"),
        "library_600x900": os.path.join(grid_path, f"{app_id_short}p.jpg"),
    }


# <id>.<ext>, <id>p.<ext>, <id>_hero.<ext>, <id>_logo.<ext>: the names Steam gives the
# artwork of an app (and the logo position file <id>.json).
_GRID_FILE = re.compile(r"^(\d+)(?:p|_hero|_logo)?\.[A-Za-z0-9]+$")
_ICON_FILE = re.compile(r"^(\d+)\.[A-Za-z0-9]+$")


def remove_shortcut_artwork(user_config_dir: str, app_ids_short: Iterable[int]) -> bool:
    """Deletes the grid images and icons of the given shortcuts (their short AppIDs; the
    Big Picture banner is named after the 64-bit AppID). The folders also hold the
    artwork of Steam games and of shortcuts made by the user or other tools (Steam ROM
    Manager, EmuDeck), which is kept. Returns False if a file could not be deleted."""
    shorts = {int(a) & 0xFFFFFFFF for a in app_ids_short}
    owned = {str(a) for a in shorts} | {str(long_app_id(a)) for a in shorts}
    success = True
    for folder, pattern in (("grid", _GRID_FILE), ("icons", _ICON_FILE)):
        folder_path = os.path.join(user_config_dir, folder)
        try:
            names = os.listdir(folder_path)
        except FileNotFoundError:
            continue
        except OSError as e:
            logger.error(f"Error reading {folder_path}: {e}")
            success = False
            continue
        for name in names:
            match = pattern.match(name)
            path = os.path.join(folder_path, name)
            if not match or match.group(1) not in owned or not os.path.isfile(path):
                continue
            try:
                os.remove(path)
                logger.info(f"Deleted: {path}")
            except OSError as e:
                logger.error(f"Error deleting {path}: {e}")
                success = False
    return success


def existing_artwork(app_id_short: str, user_config_dir: str) -> set:
    """Returns the set of artwork files (grid images and icons) already present on disk."""
    icons_path = os.path.join(user_config_dir, "icons")
    candidates = list(artwork_paths(app_id_short, user_config_dir).values()) + [
        os.path.join(icons_path, f"{app_id_short}.ico"),
        os.path.join(icons_path, f"{app_id_short}.png"),
    ]
    return {p for p in candidates if os.path.exists(p)}


def save_grid_images(
    app_id_short: str,
    user_config_dir: str,
    game_data: Dict[str, Any],
    bigpicture_appid: Optional[str] = None,
    exe_path: Optional[str] = None,
) -> Dict[str, str]:
    """
    Downloads and caches all personalized Steam grid assets for a non-Steam shortcut:
    1. Vertical capsule / Poster: 600x900 (<app_id_short>p.jpg)
    2. Hero background: 1920x620 (<app_id_short>_hero.jpg)
    3. Transparent title logo: PNG (<app_id_short>_logo.png)
    4. Classic horizontal banner: 460x215 (<app_id_short>.jpg)
    5. Big Picture legacy banner: (<bigpicture_appid>.jpg)
    6. Shortcut icon: (<app_id_short>.ico / .png) in icons/ directory
    """
    grid_path = os.path.join(user_config_dir, "grid")
    icons_path = os.path.join(user_config_dir, "icons")
    os.makedirs(grid_path, exist_ok=True)
    os.makedirs(icons_path, exist_ok=True)

    image_files = artwork_paths(app_id_short, user_config_dir)

    # Fast path: check if assets already exist locally
    icon_ico = os.path.join(icons_path, f"{app_id_short}.ico")
    icon_png = os.path.join(icons_path, f"{app_id_short}.png")
    all_grid_exist = all(os.path.exists(p) for p in image_files.values())
    icon_exists = os.path.exists(icon_ico) or os.path.exists(icon_png)

    if all_grid_exist and icon_exists:
        _sync_bigpicture_banner(grid_path, image_files.get("header"), bigpicture_appid)
        fast_result = dict(image_files)
        fast_result["icon"] = icon_ico if os.path.exists(icon_ico) else icon_png
        return fast_result

    asset_candidates, icon_candidates = _collect_asset_candidates(game_data)
    result_mapping: Dict[str, str] = {}

    for key, target_path in image_files.items():
        if os.path.exists(target_path):
            result_mapping[key] = target_path
            continue

        for candidate_url in asset_candidates.get(key, []):
            if candidate_url and download_image(candidate_url, target_path):
                result_mapping[key] = target_path
                break

    _sync_bigpicture_banner(grid_path, image_files.get("header"), bigpicture_appid)

    resolved_icon = _resolve_shortcut_icon(icons_path, app_id_short, icon_candidates, exe_path)
    if resolved_icon:
        result_mapping["icon"] = resolved_icon

    return result_mapping
