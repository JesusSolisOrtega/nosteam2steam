"""Orphan Proton prefix identification, safety validation, and disk reclamation subsystem."""

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
from typing import Any, Dict, List, Optional, Set, Tuple

from nosteam2steam import ui
from nosteam2steam.i18n import _
from nosteam2steam.steam.environment import (
    STEAM_USERDATA_DIR,
    get_all_compatdata_dirs,
    get_steam_library_folders,
    get_steam_root,
)
from nosteam2steam.steam.ids import generate_app_id, generate_short_app_id, generate_shortcut_id
from nosteam2steam.steam.vdf_binary import load_shortcuts

logger = logging.getLogger(__name__)

VALVE_PROTECTED_APPIDS: frozenset[str] = frozenset({
    "0",
    "7",
    "80338",
    "228980",
    "1070560",
    "1391110",
    "1628350",
    "2280600",
    "858280",
    "961940",
    "1054610",
    "1113280",
    "1245040",
    "1580130",
    "1887720",
    "2348520",
    "2805730",
    "1493710",
    "1826330",
    "1007",
})


@dataclass
class PrefixInfo:
    """Represents a discovered Proton compatdata prefix."""

    appid: str
    path: Path
    size_bytes: int
    is_active: bool
    protection_reason: Optional[str]
    last_modified: float


def calculate_dir_size(path: Path) -> int:
    """Recursively computes directory size in bytes without following symlinks."""
    total = 0
    try:
        for entry in os.scandir(path):
            try:
                if entry.is_file(follow_symlinks=False):
                    total += entry.stat(follow_symlinks=False).st_size
                elif entry.is_dir(follow_symlinks=False):
                    total += calculate_dir_size(Path(entry.path))
            except (OSError, PermissionError):
                continue
    except (OSError, PermissionError):
        pass
    return total


def format_bytes_human(size_bytes: int) -> str:
    """Formats raw byte count into human-readable string (KiB, MiB, GiB, TiB)."""
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    val = float(size_bytes)
    idx = 0
    while val >= 1024.0 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    return f"{val:.2f} {units[idx]}"


def _get_installed_steam_appids(library_folders: List[Path]) -> Set[str]:
    """Collects all official Steam game AppIDs having an appmanifest_*.acf in library folders."""
    appids: Set[str] = set()
    pattern = re.compile(r"^appmanifest_(\d+)\.acf$")
    for lib in library_folders:
        steamapps = lib / "steamapps"
        if not steamapps.exists():
            continue
        try:
            for item in steamapps.iterdir():
                m = pattern.match(item.name)
                if m:
                    appids.add(m.group(1))
        except OSError as e:
            logger.debug(f"Error scanning appmanifests in {steamapps}: {e}")
    return appids


def _extract_shortcut_ids(entry: Dict[str, Any]) -> Set[str]:
    """Derives all possible AppID strings from a single shortcut dictionary."""
    ids: Set[str] = set()
    raw_appid = entry.get("appid")
    if isinstance(raw_appid, int):
        ids.add(str(raw_appid))
        ids.add(str(raw_appid & 0xFFFFFFFF))
        ids.add(str(raw_appid - 0x100000000))

    app_name = str(entry.get("AppName") or entry.get("appname") or "").strip()
    exe = str(entry.get("Exe") or entry.get("exe") or "").strip().strip('"')
    if app_name and exe:
        ids.add(generate_short_app_id(exe, app_name))
        ids.add(generate_app_id(exe, app_name))
        ids.add(str(generate_shortcut_id(exe, app_name)))

    devkit = entry.get("DevkitGameID")
    if devkit:
        ids.add(str(devkit))
    return ids


def _get_shortcuts_appids_from_userdata(userdata_roots: List[Path]) -> Set[str]:
    """Scans all Steam user accounts across discovered userdata roots for active shortcuts."""
    appids: Set[str] = set()
    for uroot in userdata_roots:
        if not uroot.exists():
            continue
        try:
            for account_dir in uroot.iterdir():
                if not (account_dir.is_dir() and account_dir.name.isdigit() and account_dir.name != "0"):
                    continue
                shortcuts_file = account_dir / "config" / "shortcuts.vdf"
                if not shortcuts_file.exists():
                    continue
                shortcuts = load_shortcuts(str(shortcuts_file))
                for entry in shortcuts.values():
                    if isinstance(entry, dict):
                        appids.update(_extract_shortcut_ids(entry))
        except OSError as e:
            logger.debug(f"Error scanning shortcuts in {uroot}: {e}")
    return appids


def _collect_database_installed_games(db_path: Path, appids: Set[str]) -> None:
    """Extracts game identifiers from installed_games table in user_state database."""
    try:
        con = sqlite3.connect(str(db_path))
        cur = con.cursor()
        for row in cur.execute(
            "SELECT app_id_short, app_id_long, shortcut_id, steam_store_id, install_dir FROM installed_games;"
        ).fetchall():
            for val in row[:4]:
                if val:
                    appids.add(str(val))
            install_dir = row[4]
            if install_dir and Path(install_dir).exists():
                appids.add(Path(install_dir).name)
        con.close()
    except Exception as e:
        logger.debug(f"Error querying installed_games in {db_path}: {e}")


def _collect_database_id_history(db_path: Path, appids: Set[str]) -> None:
    """Extracts historical identifiers from game_id_history table in user_state database."""
    try:
        con = sqlite3.connect(str(db_path))
        cur = con.cursor()
        for row in cur.execute("SELECT id_value FROM game_id_history;").fetchall():
            if row[0]:
                appids.add(str(row[0]))
        con.close()
    except Exception as e:
        logger.debug(f"Error querying game_id_history in {db_path}: {e}")


def _get_user_state_appids() -> Set[str]:
    """Collects all current and historical AppIDs tracked by NoSteam2Steam database."""
    appids: Set[str] = set()
    db_path = Path.home() / ".local/share/noSteam2Steam/user_state.sqlite3"
    if db_path.exists():
        _collect_database_installed_games(db_path, appids)
        _collect_database_id_history(db_path, appids)
    return appids


def _get_lutris_active_records() -> Set[str]:
    """Collects active game identifiers and directories from local Lutris database."""
    records: Set[str] = set()
    lutris_db = Path.home() / ".local/share/lutris/pga.db"
    if not lutris_db.exists():
        return records

    try:
        con = sqlite3.connect(str(lutris_db))
        cur = con.cursor()
        for row in cur.execute("SELECT id, slug, directory FROM games WHERE installed = 1;").fetchall():
            if row[0]:
                records.add(str(row[0]))
            if row[1]:
                records.add(str(row[1]))
            if row[2] and Path(row[2]).exists():
                records.add(Path(row[2]).name)
        con.close()
    except Exception as e:
        logger.debug(f"Error reading Lutris database: {e}")
    return records


def _get_heroic_active_records() -> Set[str]:
    """Collects active wine prefixes and game directories from Heroic Games Launcher configs."""
    records: Set[str] = set()
    candidates = [
        Path.home() / ".config/heroic/GamesConfig",
        Path.home() / ".var/app/com.heroicgameslauncher.hgl/config/heroic/GamesConfig",
    ]
    for cand in candidates:
        if not cand.exists():
            continue
        try:
            for jf in cand.glob("*.json"):
                with open(jf, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    pfx = data.get("winePrefix") or data.get("prefix")
                    if pfx:
                        records.add(Path(pfx).name)
                    app_name = data.get("app_name") or data.get("title")
                    if app_name:
                        records.add(str(app_name))
        except Exception as e:
            logger.debug(f"Error reading Heroic configs in {cand}: {e}")
    return records


def _is_process_using_prefix(prefix_path: Path) -> bool:
    """Verifies whether any active system process holds open descriptors in prefix."""
    target_str = str(prefix_path.resolve())
    proc_dir = Path("/proc")
    if not proc_dir.exists():
        return False

    try:
        for entry in os.scandir(proc_dir):
            if not entry.name.isdigit():
                continue
            try:
                cwd_link = os.readlink(os.path.join(entry.path, "cwd"))
                if cwd_link.startswith(target_str):
                    return True
            except (OSError, PermissionError):
                pass
    except (OSError, PermissionError):
        pass
    return False


class OrphanPrefixInspector:
    """Inspects Proton compatdata directories, classifies active vs orphan prefixes, and manages reclamation."""

    def __init__(self, steam_root: Optional[Path] = None) -> None:
        self.steam_root = steam_root or get_steam_root()
        self.library_folders = get_steam_library_folders(self.steam_root)
        self.compatdata_dirs = get_all_compatdata_dirs(self.steam_root)
        self._cached_active_ids: Optional[Set[str]] = None

    def _get_userdata_roots(self) -> List[Path]:
        roots: List[Path] = [Path(STEAM_USERDATA_DIR)]
        alt_roots = [
            self.steam_root / "userdata",
            Path.home() / ".steam/steam/userdata",
            Path.home() / ".steam/debian-installation/userdata",
            Path.home() / ".var/app/com.valvesoftware.Steam/.local/share/Steam/userdata",
            Path.home() / "snap/steam/common/.local/share/Steam/userdata",
        ]
        for ar in alt_roots:
            if ar.exists() and ar not in roots:
                roots.append(ar)
        return roots

    def collect_all_active_ids(self, refresh: bool = False) -> Set[str]:
        """Gathers union of all actively installed or tracked AppIDs across Steam, DB, and Launchers."""
        if self._cached_active_ids is not None and not refresh:
            return self._cached_active_ids

        active_ids: Set[str] = set(VALVE_PROTECTED_APPIDS)
        active_ids.update(_get_installed_steam_appids(self.library_folders))
        active_ids.update(_get_shortcuts_appids_from_userdata(self._get_userdata_roots()))
        active_ids.update(_get_user_state_appids())
        active_ids.update(_get_lutris_active_records())
        active_ids.update(_get_heroic_active_records())

        self._cached_active_ids = active_ids
        return active_ids

    def _determine_prefix_protection(self, prefix_dir: Path, active_ids: Set[str]) -> Tuple[bool, Optional[str]]:
        appid = prefix_dir.name
        if not appid.isdigit():
            return True, "Non-numeric / System prefix"
        if appid in VALVE_PROTECTED_APPIDS:
            return True, "Valve Core Runtime / Redistributable"
        if appid in active_ids:
            return True, "Active Steam Game / Tracked Shortcut"
        if _is_process_using_prefix(prefix_dir):
            return True, "Active Running Process"
        return False, None

    def scan_prefixes(self, calculate_sizes: bool = True) -> List[PrefixInfo]:
        """Scans all compatdata directories across all storage volumes and classifies prefixes."""
        active_ids = self.collect_all_active_ids(refresh=True)
        results: List[PrefixInfo] = []
        scanned_paths: Set[str] = set()

        for cdir in self.compatdata_dirs:
            if not cdir.exists():
                continue
            try:
                for entry in cdir.iterdir():
                    if not entry.is_dir():
                        continue
                    resolved_str = str(entry.resolve())
                    if resolved_str in scanned_paths:
                        continue
                    scanned_paths.add(resolved_str)

                    is_active, reason = self._determine_prefix_protection(entry, active_ids)
                    size = calculate_dir_size(entry) if calculate_sizes else 0
                    mtime = entry.stat().st_mtime if entry.exists() else 0.0

                    results.append(
                        PrefixInfo(
                            appid=entry.name,
                            path=entry,
                            size_bytes=size,
                            is_active=is_active,
                            protection_reason=reason,
                            last_modified=mtime,
                        )
                    )
            except OSError as e:
                logger.debug(f"Error reading compatdata directory {cdir}: {e}")

        return sorted(results, key=lambda x: x.size_bytes, reverse=True)

    def get_orphan_prefixes(self) -> List[PrefixInfo]:
        """Returns only verified orphan prefixes sorted by disk space consumed descending."""
        return [p for p in self.scan_prefixes(calculate_sizes=True) if not p.is_active]

    def validate_deletion_safety(self, prefix_path: Path) -> bool:
        """Enforces multi-layer safety guardrails before deleting any directory."""
        if not prefix_path.is_absolute():
            return False
        if prefix_path.is_symlink():
            return False
        if not prefix_path.name.isdigit():
            return False
        if not prefix_path.exists() or not prefix_path.is_dir():
            return False

        # Guard against system directories
        resolved = prefix_path.resolve()
        if str(resolved) in ("/", str(Path.home()), str(Path.home() / ".steam")):
            return False

        # Must reside strictly under a recognized compatdata directory
        is_child_of_compat = any(
            str(prefix_path.parent.resolve()) == str(cd.resolve()) for cd in self.compatdata_dirs
        )
        if not is_child_of_compat:
            return False

        # Re-verify active status to prevent race conditions
        active_ids = self.collect_all_active_ids(refresh=True)
        is_active, _ = self._determine_prefix_protection(prefix_path, active_ids)
        return not is_active

    def clean_orphan(self, prefix: PrefixInfo) -> bool:
        """Safely removes an orphan Proton prefix directory after rigorous validation."""
        if not self.validate_deletion_safety(prefix.path):
            logger.warning(f"Safety check rejected deletion of prefix: {prefix.path}")
            return False

        try:
            shutil.rmtree(prefix.path)
            logger.info(f"Successfully cleaned orphan Proton prefix: {prefix.path} ({format_bytes_human(prefix.size_bytes)})")
            return True
        except Exception as e:
            logger.error(f"Error removing orphan prefix {prefix.path}: {e}")
            return False

    def clean_all_orphans(self, orphans: List[PrefixInfo]) -> Tuple[int, int]:
        """Cleans all provided orphan prefixes, returning (count_deleted, bytes_reclaimed)."""
        deleted_count = 0
        bytes_freed = 0
        for orphan in orphans:
            size = orphan.size_bytes
            if self.clean_orphan(orphan):
                deleted_count += 1
                bytes_freed += size
        return deleted_count, bytes_freed


def _prompt_orphan_action(orphans: List[PrefixInfo], total_bytes: int) -> Optional[str]:
    """Displays user selection menu for orphan prefix handling."""
    warning_text = _(
        '<span foreground="red" weight="bold">CRITICAL WARNING:</span>\n'
        "Removing Proton prefixes will free disk space but permanently delete all internal\n"
        "Wine configurations, runtime dependencies, and any unsynchronized save data.\n\n"
        "• Detected orphan prefixes: {count}\n"
        "• Total reclaimable disk space: {space}\n\n"
        "Select an action:",
        count=len(orphans),
        space=format_bytes_human(total_bytes),
    )
    menu_items = [
        ("1", _("Clean all orphan prefixes (Free {space})", space=format_bytes_human(total_bytes))),
        ("2", _("Selectively choose prefixes to delete")),
        ("3", _("Cancel")),
    ]
    return ui.show_menu(
        title=_("Orphan Proton Prefix Inspector"),
        text=warning_text,
        menu_items=menu_items,
        width=580,
        height=360,
    )


def _handle_selective_deletion(inspector: OrphanPrefixInspector, orphans: List[PrefixInfo]) -> None:
    """Manages selective checklist deletion of orphan prefixes."""
    items = [
        (f"{o.appid} ({format_bytes_human(o.size_bytes)}) - {o.path.name}", False)
        for o in orphans
    ]
    selected_labels = ui.show_checklist(
        title=_("Select Orphan Prefixes to Delete"),
        text=_("Check the prefixes you wish to permanently remove:"),
        items=items,
        column_name=_("AppID / Prefix"),
        geometry=(620, 420),
    )
    if not selected_labels:
        return

    to_delete = [
        o for o, item in zip(orphans, items, strict=False) if item[0] in selected_labels
    ]
    if not to_delete:
        return

    sel_bytes = sum(o.size_bytes for o in to_delete)
    if not ui.ask_question(
        title=_("Confirm Permanent Deletion"),
        text=_(
            "Are you sure you want to permanently delete {count} selected prefix(es)?\n"
            "This will reclaim {space}. This action CANNOT be undone.",
            count=len(to_delete),
            space=format_bytes_human(sel_bytes),
        ),
        width=400,
    ):
        return

    count, freed = inspector.clean_all_orphans(to_delete)
    ui.show_info(
        title=_("Reclamation Complete"),
        text=_(
            "Successfully cleaned {count} orphan prefix(es).\n"
            "Total disk space reclaimed: {space}",
            count=count,
            space=format_bytes_human(freed),
        ),
        width=380,
    )


def interactive_orphan_inspector() -> None:
    """Interactive GUI wizard for scanning, inspecting, and reclaiming orphan Proton prefixes."""
    with ui.progress_dialog(
        title=_("Orphan Prefix Inspector"),
        text=_("Scanning all Proton compatdata prefixes across all drives..."),
    ) as progress:
        inspector = OrphanPrefixInspector()
        progress.update(_("Classifying active vs orphan prefixes..."), 50)
        orphans = inspector.get_orphan_prefixes()
        progress.update(_("Scan finished."), 100)

    if not orphans:
        ui.show_info(
            title=_("No Orphan Prefixes Found"),
            text=_(
                "All scanned Proton prefixes correspond to active Steam games,\n"
                "managed shortcuts, external launchers, or protected Valve runtimes.\n\n"
                "Your storage is clean. No orphan prefixes detected."
            ),
            width=460,
        )
        return

    total_bytes = sum(o.size_bytes for o in orphans)
    choice = _prompt_orphan_action(orphans, total_bytes)

    if choice == "1":
        if not ui.ask_question(
            title=_("Confirm Bulk Deletion"),
            text=_(
                "Are you sure you want to permanently delete ALL {count} orphan prefixes?\n"
                "Total space to reclaim: {space}.\n"
                "This action CANNOT be undone.",
                count=len(orphans),
                space=format_bytes_human(total_bytes),
            ),
            width=420,
        ):
            return

        count, freed = inspector.clean_all_orphans(orphans)
        ui.show_info(
            title=_("Reclamation Complete"),
            text=_(
                "Successfully cleaned {count} orphan prefix(es).\n"
                "Total disk space reclaimed: {space}",
                count=count,
                space=format_bytes_human(freed),
            ),
            width=380,
        )
    elif choice == "2":
        _handle_selective_deletion(inspector, orphans)
