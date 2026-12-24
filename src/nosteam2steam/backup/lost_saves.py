"""Save recovery across historical identifiers and exhaustive prefix searches."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from nosteam2steam.backup.creator import ExistingBackupError, verify_and_create_missing_backup
from nosteam2steam.backup.inventory import (
    find_inventory_name,
    generate_games_inventory,
    load_games_backup_inventory,
    load_games_mapping,
)
from nosteam2steam.config import get_backups_directory
from nosteam2steam.ui import with_progress

if TYPE_CHECKING:
    from nosteam2steam.user_state import UserStateDatabase

logger = logging.getLogger(__name__)


def _get_alternative_appids(current_appid: str, games_mapping: Dict[str, Any]) -> List[str]:
    """Exhaustive search: discovers all unindexed compatdata directories across all drives."""
    from nosteam2steam.steam.environment import get_all_compatdata_dirs

    compat_dirs = get_all_compatdata_dirs()
    if not compat_dirs:
        return []

    known_appids = {j.get("app_id_short") for j in games_mapping.values() if j.get("app_id_short")}
    unknown_folders: List[str] = []

    for compat_dir in compat_dirs:
        if not compat_dir.exists():
            continue
        try:
            entries = list(compat_dir.iterdir())
        except OSError:
            continue

        for appid_dir in entries:
            if not appid_dir.is_dir() or appid_dir.name == current_appid:
                continue
            if appid_dir.name not in known_appids and appid_dir.name not in unknown_folders:
                unknown_folders.append(appid_dir.name)

    return unknown_folders


def _get_historical_appids(
    game_name: str,
    games_mapping: Dict[str, Any],
    user_db: Optional[Any] = None,
) -> List[str]:
    """Targeted search: retrieves previously calculated Steam AppIDs and store IDs for a game."""
    if user_db is None:
        try:
            from nosteam2steam.user_state import get_user_state_db

            user_db = get_user_state_db()
        except Exception as e:
            logger.debug(f"User state database unavailable for historical lookup: {e}")
            return []

    game_entry = games_mapping.get(game_name, {}) if isinstance(games_mapping, dict) else {}
    folder = game_entry.get("install_dir") or game_name
    current_appid = str(game_entry.get("app_id_short") or "")

    candidates: List[str] = []
    for target in (folder, game_name):
        hist_shorts = user_db.get_historical_ids(target, id_type="steam_short", include_active=False)
        store_ids = user_db.get_all_known_ids(target, id_type="steam_store")
        for cid in hist_shorts + store_ids:
            if cid and cid != current_appid and cid not in candidates:
                candidates.append(cid)

    return candidates


def restore_game_saves(
    game_name: str,
    games_mapping: Dict[str, Any],
    inventory: Dict[str, Any],
    backups_path: Optional[Path] = None,
    alternative_appids: Optional[List[str]] = None,
) -> bool:
    """Attempts save restoration for a single title with explicit candidate AppIDs or fallback."""
    if alternative_appids is None:
        current_appid = games_mapping.get(game_name, {}).get("app_id_short", "") if isinstance(games_mapping, dict) else ""
        alternative_appids = _get_alternative_appids(current_appid, games_mapping)

    try:
        return verify_and_create_missing_backup(
            game_name, games_mapping, inventory, alternative_appids=alternative_appids
        )
    except ExistingBackupError as e:
        logger.warning(f"Not recovering {game_name} from an old prefix: {e}")
        return False


def _restore_via_historical(
    missing_games: List[str],
    games_mapping: Dict[str, Any],
    inventory: Dict[str, Any],
    backups_path: Path,
) -> Tuple[bool, List[str]]:
    """Performs targeted recovery utilizing previously recorded historical identifiers."""
    any_success = False
    unresolved: List[str] = []

    for game_name in missing_games:
        hist_appids = _get_historical_appids(game_name, games_mapping)
        if hist_appids:
            logger.info(f"Targeted search for '{game_name}' using historical IDs: {hist_appids}")
            if restore_game_saves(
                game_name,
                games_mapping,
                inventory,
                backups_path=backups_path,
                alternative_appids=hist_appids,
            ):
                any_success = True
                continue
        unresolved.append(game_name)

    return any_success, unresolved


def _restore_via_exhaustive(
    target_games: List[str],
    games_mapping: Dict[str, Any],
    inventory: Dict[str, Any],
    backups_path: Path,
) -> bool:
    """Performs uncritical exhaustive search across all uncatalogued compatdata prefixes."""
    if not target_games:
        return False
    logger.info(f"Exhaustive search across all unindexed compatdata directories for {len(target_games)} games...")
    cached_alt_appids = _get_alternative_appids("", games_mapping)
    if not cached_alt_appids:
        logger.debug("No unindexed compatdata directories located.")
        return False

    any_success = False
    for game_name in target_games:
        if restore_game_saves(
            game_name,
            games_mapping,
            inventory,
            backups_path=backups_path,
            alternative_appids=cached_alt_appids,
        ):
            any_success = True
    return any_success


@with_progress("Processing", "Backing up lost saves...")
def restore_lost_saves(
    db: Optional[UserStateDatabase] = None,
    backups_path: Optional[Path] = None,
    search_mode: str = "auto",
) -> None:
    """Backs up saves left in old Proton prefixes (targeted historical lookup, exhaustive scan, or both)."""
    db_target = db
    backups_path = Path(backups_path) if backups_path else Path(get_backups_directory())

    games_mapping = load_games_mapping(db_target)
    if not games_mapping:
        return

    inventory = load_games_backup_inventory(db_target)
    if inventory is None:
        return

    missing_games = [g for g, data in games_mapping.items() if find_inventory_name(g, data, inventory, db_target) is None]
    if not missing_games:
        return

    update_inventory = False
    unresolved_games = missing_games

    if search_mode in ("historical", "targeted", "auto"):
        hist_success, unresolved_games = _restore_via_historical(
            missing_games, games_mapping, inventory, backups_path
        )
        update_inventory = update_inventory or hist_success

    if search_mode in ("exhaustive", "auto") and unresolved_games:
        exh_success = _restore_via_exhaustive(
            unresolved_games, games_mapping, inventory, backups_path
        )
        update_inventory = update_inventory or exh_success

    if update_inventory:
        generate_games_inventory(backups_path=backups_path, db=db_target)
