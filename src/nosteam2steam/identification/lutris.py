"""Lutris API integration and metadata enhancement subsystem."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

LUTRIS_API_URL = "https://lutris.net/api/games"
REQUEST_TIMEOUT = 6
MAX_RETRIES = 3
BACKOFF_FACTOR = 1
STATUS_FORCELIST = [500, 502, 503, 504]


def create_lutris_session() -> requests.Session:
    """Creates a configured requests.Session with connection pooling and exponential backoff."""
    session = requests.Session()
    retry_strategy = Retry(
        total=MAX_RETRIES,
        backoff_factor=BACKOFF_FACTOR,
        status_forcelist=STATUS_FORCELIST,
        allowed_methods=["HEAD", "GET", "OPTIONS"],
    )
    adapter = HTTPAdapter(max_retries=retry_strategy, pool_connections=100, pool_maxsize=100, pool_block=False)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({"Accept": "application/json", "User-Agent": "NoSteam2Steam/1.2"})
    return session


def search_lutris_games(query_name: str, session: Optional[requests.Session] = None) -> List[Dict[str, Any]]:
    """Queries the Lutris search API endpoint and returns candidate game records."""
    query_name = str(query_name).strip()
    if not query_name:
        return []
    url = f"{LUTRIS_API_URL}?search={quote(query_name)}"
    headers = {"Accept": "application/json", "User-Agent": "NoSteam2Steam/1.2"}
    caller = session.get if session is not None else requests.get
    try:
        response = caller(url, timeout=REQUEST_TIMEOUT, headers=headers)
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict):
                return data.get("results", [])
    except Exception as e:
        logger.warning(f"Error querying Lutris API for '{query_name}': {e}")
    return []


def query_lutris_game_by_slug(slug: str, session: Optional[requests.Session] = None) -> Optional[Dict[str, Any]]:
    """Queries Lutris API for a specific game slug or ID."""
    slug = str(slug).strip()
    if not slug:
        return None
    url = f"{LUTRIS_API_URL}/{quote(slug)}"
    headers = {"Accept": "application/json", "User-Agent": "NoSteam2Steam/1.2"}
    caller = session.get if session is not None else requests.get
    try:
        response = caller(url, timeout=REQUEST_TIMEOUT, headers=headers)
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict):
                return data
    except Exception as e:
        logger.debug(f"Lutris slug lookup failed for '{slug}': {e}")
    return None


def merge_providers(
    original_providers: List[Dict[str, Any]], lutris_providers: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Merges provider records deduplicating by normalized service name."""
    merged: List[Dict[str, Any]] = []
    known_services = set()
    for provider in lutris_providers:
        service = provider.get("service", "").lower()
        if service:
            merged.append(provider)
            known_services.add(service)
    for provider in original_providers:
        service = provider.get("service", "").lower()
        if service and service not in known_services:
            merged.append(provider)
            known_services.add(service)
    return merged


def _build_fallback_game_data(
    fallback_name: str, original_providers: List[Dict[str, Any]]
) -> Dict[str, Any]:
    slug = fallback_name.lower().replace(" ", "-") if fallback_name else ""
    return {
        "name": fallback_name,
        "slug": slug,
        "source": "Manual",
        "platforms": ["PC"],
        "released": "",
        "background_image": "",
        "rating": "",
        "metacritic": "",
        "banner_url": "",
        "icon_url": "",
        "coverart": "",
        "providers": original_providers,
    }


def _extract_lutris_platforms(lutris_data: Dict[str, Any]) -> List[str]:
    raw_platforms = lutris_data.get("platforms", [])
    platforms = [
        p["name"]
        for p in raw_platforms
        if isinstance(p, dict) and p.get("name")
    ]
    return platforms if platforms else ["PC"]


def _extract_lutris_providers(
    lutris_data: Dict[str, Any], fallback_name: str
) -> List[Dict[str, Any]]:
    providers: List[Dict[str, Any]] = []
    for provider in lutris_data.get("provider_games", []):
        if not isinstance(provider, dict):
            continue
        service = provider.get("service", "").lower()
        if service:
            providers.append(
                {
                    "name": provider.get("name", ""),
                    "service": service,
                    "id": str(provider.get("slug", "")),
                }
            )

    known_services = {p["service"].lower() for p in providers}
    game_name = lutris_data.get("name", fallback_name)
    steamid = lutris_data.get("steamid")
    if steamid and "steam" not in known_services:
        providers.append(
            {"name": game_name, "service": "steam", "id": str(steamid)}
        )
    gogid = lutris_data.get("gogid")
    if gogid and "gog" not in known_services:
        providers.append(
            {"name": game_name, "service": "gog", "id": str(gogid)}
        )
    return providers


def format_lutris_game_data(
    lutris_data: Optional[Dict[str, Any]],
    fallback_name: str = "",
    original_providers: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Formats Lutris game metadata into canonical games.json schema."""
    resolved_providers = original_providers if original_providers is not None else []
    if not lutris_data:
        return _build_fallback_game_data(fallback_name, resolved_providers)

    platforms = _extract_lutris_platforms(lutris_data)
    lutris_providers = _extract_lutris_providers(lutris_data, fallback_name)
    merged = merge_providers(resolved_providers, lutris_providers)

    bg_image = lutris_data.get("background_image")
    if not bg_image:
        bg_image = lutris_data.get("coverart") or ""

    return {
        "name": lutris_data.get("name", fallback_name),
        "slug": lutris_data.get("slug", ""),
        "source": "Lutris",
        "platforms": platforms,
        "released": str(lutris_data.get("year", "")),
        "background_image": bg_image,
        "rating": str(lutris_data.get("rating", "")),
        "metacritic": str(lutris_data.get("metacritic", "")),
        "banner_url": lutris_data.get("banner_url", ""),
        "icon_url": lutris_data.get("icon_url", ""),
        "coverart": lutris_data.get("coverart", ""),
        "providers": merged,
    }


def provider_ids(result: Dict[str, Any]) -> Dict[str, Set[str]]:
    """Store IDs of a Lutris game by service. A game can have several (two GOG IDs for
    two editions). Search results list them in ``provider_games``; the game detail page
    leaves that empty and gives ``steamid`` / ``gogid`` instead."""
    ids: Dict[str, Set[str]] = {}
    for provider in result.get("provider_games") or []:
        if isinstance(provider, dict) and provider.get("service") and provider.get("slug"):
            ids.setdefault(str(provider["service"]).lower(), set()).add(str(provider["slug"]))
    for service in ("steam", "gog"):
        if result.get(f"{service}id"):
            ids.setdefault(service, set()).add(str(result[f"{service}id"]))
    return ids


def lutris_names(result: Dict[str, Any]) -> Set[str]:
    """The lowercased name and alternative names of a Lutris game."""
    names = {str(result.get("name", "")).strip().lower()}
    for alias in result.get("aliases") or []:
        name = alias.get("name") if isinstance(alias, dict) else alias
        if isinstance(name, str) and name.strip():
            names.add(name.strip().lower())
    names.discard("")
    return names


def _match_by_provider(
    candidates: List[Dict[str, Any]], service: str, target_slug: str
) -> Optional[Dict[str, Any]]:
    for c in candidates:
        if target_slug in provider_ids(c).get(service, set()):
            return c
    return None


class LutrisDataEnhancer:
    """Discovers, matches, and enriches game metadata concurrently via the Lutris API."""

    def __init__(self, associate_data: Dict[str, Dict]):
        self.associate_data = associate_data
        self.session = create_lutris_session()

    def _find_best_match(
        self, game_data: Dict[str, Any], candidates: List[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        if steam_id := str(game_data.get("steam_id", "")).strip():
            if match := _match_by_provider(candidates, "steam", steam_id):
                return match

        if gog_id := str(game_data.get("gog_id", "")).strip():
            if match := _match_by_provider(candidates, "gog", gog_id):
                return match

        return max(
            candidates,
            key=lambda x: (
                len(x.get("provider_games", [])),
                len(x.get("platforms", [])),
                bool(x.get("coverart")),
                bool(x.get("background_image")),
            ),
        )

    def _get_lutris_data(self, game_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The Lutris entry of a game: by the catalog's Lutris slug, else among the results
        of a search by title, the one with the game's Steam or GOG ID, else one named like
        the game (or with that alternative name).

        The Lutris search only matches titles: searching a store ID returns nothing, so it
        is not searched. Store IDs pick the right result even when Lutris names the game
        otherwise ("Iratus Lord of the Dead" / "Iratus: Lord of the Dead").
        """
        if slug := str(game_data.get("lutris_id", "")).strip():
            if match := query_lutris_game_by_slug(slug, session=self.session):
                return match

        name = str(game_data.get("game_name", "")).strip()
        if not name:
            return None
        results = search_lutris_games(name, session=self.session)
        for field, service in (("steam_id", "steam"), ("gog_id", "gog")):
            if store_id := str(game_data.get(field) or "").strip():
                if match := _match_by_provider(results, service, store_id):
                    return match
        lower_name = name.lower()
        matching = [r for r in results if lower_name in lutris_names(r)]
        if matching:
            return self._find_best_match(game_data, matching)
        return None

    def _process_single_game(self, folder: str, game_data: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        orig_providers: List[Dict[str, Any]] = []
        if game_data.get("steam_id"):
            orig_providers.append(
                {"name": game_data.get("game_name", ""), "service": "steam", "id": str(game_data["steam_id"])}
            )
        if game_data.get("gog_id"):
            orig_providers.append(
                {"name": game_data.get("game_name", ""), "service": "gog", "id": str(game_data["gog_id"])}
            )

        try:
            lutris_data = self._get_lutris_data(game_data)
        except Exception as e:
            logger.warning(f"Error enhancing data for {folder}, returning base data: {str(e)}")
            lutris_data = None

        processed = format_lutris_game_data(
            lutris_data,
            fallback_name=game_data.get("game_name", ""),
            original_providers=orig_providers,
        )
        if not lutris_data:
            processed["source"] = "Original"

        enhanced: Dict[str, Any] = {
            "name": game_data.get("game_name", ""),
            "exe_path": game_data.get("exe_path", ""),
            "files": game_data.get("files", {}),
            "user_selected": bool(game_data.get("user_selected")),
            **processed,
        }
        # Found by identification (by executable, store ID or title); backups would
        # otherwise look it up by the Lutris title, which GBM may spell differently.
        if game_data.get("gbm_config"):
            enhanced["gbm_config"] = game_data["gbm_config"]
        return folder, enhanced

    def enhance_with_lutris_data(self) -> Dict[str, Any]:
        enhanced_data = {}
        with ThreadPoolExecutor() as executor:
            futures = {
                executor.submit(self._process_single_game, folder, game_data): folder
                for folder, game_data in self.associate_data.items()
            }
            for future in as_completed(futures):
                folder_key = futures[future]
                try:
                    folder, result = future.result()
                    enhanced_data[folder] = result
                except Exception as e:
                    logger.error(f"Error processing game {folder_key}: {str(e)}")

        self.session.close()
        return enhanced_data


__all__ = [
    "LutrisDataEnhancer",
    "create_lutris_session",
    "format_lutris_game_data",
    "merge_providers",
    "query_lutris_game_by_slug",
    "search_lutris_games",
]
