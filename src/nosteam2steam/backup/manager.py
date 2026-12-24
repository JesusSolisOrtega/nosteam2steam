"""Save manager: synchronization run, rollback and recovery menus."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Union

from nosteam2steam import ui
from nosteam2steam.backup.archive import list_versions
from nosteam2steam.backup.conflict import show_backup_selection_dialog, show_sync_conflict_dialog
from nosteam2steam.backup.creator import ExistingBackupError, _prefix_dir_for, verify_and_create_missing_backup
from nosteam2steam.backup.inventory import (
    find_inventory_name,
    find_sync_conflict_copies,
    generate_games_inventory,
    load_games_backup_inventory,
    load_games_mapping,
    load_sync_record,
    save_sync_record,
)
from nosteam2steam.backup.lost_saves import restore_lost_saves
from nosteam2steam.backup.metadata import load_metadata_from_7z
from nosteam2steam.backup.path_converter import transform_path_from_windows_to_proton
from nosteam2steam.backup.restore import find_game_backups, list_rollback_candidates, rollback_backup
from nosteam2steam.backup.saveset import SaveSpec
from nosteam2steam.backup.snapshots import list_snapshots, restore_snapshot
from nosteam2steam.backup.sync import SyncOutcome, SyncRecords, sync_save
from nosteam2steam.config import get_backups_directory
from nosteam2steam.dialogs import select_backup_directory
from nosteam2steam.i18n import _

if TYPE_CHECKING:
    from nosteam2steam.user_state import UserStateDatabase

logger = logging.getLogger(__name__)


@dataclass
class SyncReport:
    synced: int = 0
    created: int = 0
    pushed: int = 0
    pulled: int = 0
    total: int = 0
    conflicts: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)
    conflict_copies: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "synced": self.synced,
            "created": self.created,
            "pushed": self.pushed,
            "pulled": self.pulled,
            "total": self.total,
            "conflicts": list(self.conflicts),
            "failed": list(self.failed),
            "conflict_copies": list(self.conflict_copies),
        }


def _resolve_backup_metadata(file_path_7z: Path, inventory_metadata: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if inventory_metadata and "original_path" in inventory_metadata and "FileType" in inventory_metadata:
        return inventory_metadata
    loaded = load_metadata_from_7z(file_path_7z)
    if loaded and inventory_metadata:
        return {**inventory_metadata, **loaded}
    return loaded or inventory_metadata


def _spec_for_backup(metadata: Dict[str, Any], game_data: Dict[str, Any]) -> SaveSpec:
    original_path = metadata["original_path"]
    local_path = transform_path_from_windows_to_proton(original_path, game_data)
    return SaveSpec.from_metadata(
        local_path,
        folder_save=metadata.get("folder_save", "true"),
        file_type=metadata.get("FileType", ""),
        exclude_list=metadata.get("ExcludeList", ""),
        original_path=original_path,
        pfx_dir=_prefix_dir_for(game_data),
    )


def _sync_game(
    game_name: str,
    game_data: Dict[str, Any],
    inventory: Dict[str, Any],
    record: SyncRecords,
    backups_path: Path,
    report: SyncReport,
    interactive: bool,
    inventory_name: Optional[str] = None,
) -> None:
    choose = show_backup_selection_dialog if interactive else None
    backups = find_game_backups(game_name, inventory, record, backups_path, choose, inventory_name)
    if not backups:
        logger.warning(f"No backup found for {game_name}")
        return

    game_record = record.setdefault(game_name, {})
    resolver = show_sync_conflict_dialog if interactive else None
    for backup in backups:
        archive: Path = backup["file"]
        metadata = _resolve_backup_metadata(archive, backup.get("metadata"))
        if not metadata or metadata.get("original_path") is None:
            logger.error(f"Missing metadata for {archive}")
            report.failed.append(game_name)
            continue
        metadata = {
            **metadata,
            "game_name": metadata.get("game_name", game_name),
            "exe_path": game_data.get("exe_path"),
            "install_dir": game_data.get("install_dir"),
        }
        try:
            spec = _spec_for_backup(metadata, game_data)
        except ValueError as e:
            logger.error(f"Cannot locate the local save of {game_name} for {archive.name}: {e}")
            report.failed.append(game_name)
            continue
        result = sync_save(game_name, archive, spec, metadata, game_record, resolver)
        if result.outcome in (SyncOutcome.PUSHED, SyncOutcome.PULLED, SyncOutcome.UNCHANGED):
            report.synced += 1
            report.pushed += result.outcome == SyncOutcome.PUSHED
            report.pulled += result.outcome == SyncOutcome.PULLED
        elif result.outcome == SyncOutcome.CONFLICT_SKIPPED:
            report.conflicts.append(game_name)
        else:
            report.failed.append(game_name)


def run_sync(
    db: Optional[UserStateDatabase] = None,
    backups_path: Optional[Union[str, Path]] = None,
    interactive: Optional[bool] = None,
) -> Dict[str, Any]:
    """Synchronizes every Steam-linked game with its backups.

    In interactive mode conflicts are asked to the user; otherwise they are skipped and
    listed under ``conflicts`` in the returned summary, never resolved silently.
    """
    if interactive is None:
        interactive = ui.is_interactive()
    target_backups = Path(backups_path) if backups_path is not None else Path(get_backups_directory())
    report = SyncReport()
    logger.info("Starting synchronization process")

    games_mapping = load_games_mapping(db)
    if games_mapping is None:
        logger.error("Could not load the game mapping")
        return report.as_dict()
    if not games_mapping:
        logger.info("No Steam-linked games found to synchronize.")
        return report.as_dict()

    report.total = len(games_mapping)
    with ui.progress_dialog("NoSteam2Steam", _("Starting save synchronization...")) as progress:
        inventory = load_games_backup_inventory(db)
        if inventory is None:
            logger.error("Could not load or generate the inventory")
            return report.as_dict()

        record = load_sync_record(db)
        inventory_changed = False

        for idx, (game_name, game_data) in enumerate(games_mapping.items(), 1):
            progress.update(
                _("Synchronizing saves ({current}/{total}): {name}", current=idx, total=report.total, name=game_name)
            )
            logger.info(f"► Processing {game_name}")
            try:
                inventory_name = find_inventory_name(game_name, game_data, inventory, db)
                if inventory_name is None:
                    try:
                        if verify_and_create_missing_backup(game_name, games_mapping, inventory, record):
                            inventory_changed = True
                            report.created += 1
                            logger.info(f"✓ New backup created for {game_name}")
                        continue
                    except ExistingBackupError as e:
                        # The inventory missed an archive (e.g. one just synced from another
                        # device): rebuild it and synchronize against that archive instead.
                        logger.warning(f"{e}; rebuilding the inventory before synchronizing {game_name}")
                        inventory = generate_games_inventory(backups_path=target_backups, db=db) or inventory
                        inventory_name = find_inventory_name(game_name, game_data, inventory, db)
                        if inventory_name is None:
                            report.failed.append(game_name)
                            continue
                if not game_data.get("app_id_short"):
                    logger.warning(f"Game {game_name} without short ID")
                    continue
                _sync_game(
                    game_name, game_data, inventory, record, target_backups, report, interactive, inventory_name
                )
            except Exception as e:
                logger.error(f"Error synchronizing {game_name}: {e}", exc_info=True)
                report.failed.append(game_name)

        if inventory_changed or report.pushed:
            generate_games_inventory(backups_path=target_backups, db=db)
        save_sync_record(record, db=db)

    report.conflict_copies = [
        copy.relative_to(target_backups).as_posix() for copy in find_sync_conflict_copies(target_backups)
    ]
    if report.conflict_copies:
        logger.warning(
            "Syncthing conflict copies found (ignored until you keep one version): "
            + ", ".join(report.conflict_copies)
        )
    if report.conflicts:
        logger.warning(f"Unresolved save conflicts: {', '.join(report.conflicts)}")
    logger.info(f"Synchronization finished: {report.as_dict()}")
    return report.as_dict()


def show_sync_report(report: Dict[str, Any]) -> None:
    """Displays the outcome of a manual synchronization."""
    lines = [
        _("Synchronized/verified saves: {count}", count=report.get("synced", 0)),
        _("New backups created: {count}", count=report.get("created", 0)),
    ]
    if report.get("conflicts"):
        lines.append(_("Conflicts left for later: {names}", names=", ".join(report["conflicts"])))
    if report.get("failed"):
        lines.append(_("Errors (see log): {names}", names=", ".join(sorted(set(report["failed"])))))
    if report.get("conflict_copies"):
        lines.append(_("Syncthing conflict copies (ignored; keep the right version and delete the rest): {names}", names=", ".join(report["conflict_copies"])))
    ui.show_info(title=_("Synchronization Completed"), text="\n".join(lines), width=460)


# --------------------------------------------------------------------------- rollback


def _fmt_mtime(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return "?"


def handle_rollback_dialog() -> None:
    """Lets the user restore a previous archive version or a pre-restore snapshot."""
    choices: List[Any] = []
    menu_items = []
    for archive in list_rollback_candidates(get_backups_directory()):
        for version in list_versions(archive):
            choices.append(("version", archive, version))
            menu_items.append(
                (str(len(choices)), _("Backup") + f": {archive.parent.name} — {version.name} ({_fmt_mtime(version)})")
            )
    for snapshot in list_snapshots():
        choices.append(("snapshot", snapshot, None))
        menu_items.append(
            (str(len(choices)), _("Local save") + f": {snapshot.game_name} — {snapshot.created_at[:16].replace('T', ' ')}")
        )

    if not choices:
        ui.show_info(
            title=_("Rollback"),
            text=_("No rollback snapshots (.bak) were found in your backups directory."),
            timeout=3,
        )
        return

    choice = ui.show_menu(
        title=_("Rollback Backup"),
        text=_("Select a backup to restore to its previous version (.bak):"),
        menu_items=menu_items,
        width=700,
        height=420,
    )
    if not choice or not choice.isdigit() or not 1 <= int(choice) <= len(choices):
        return

    kind, target, version = choices[int(choice) - 1]
    if kind == "version":
        ok = rollback_backup(target, version)
        name = target.name
    else:
        ok = restore_snapshot(target)
        name = target.game_name
    if ok:
        ui.show_info(
            title=_("Rollback Succeeded"),
            text=_("Successfully restored {name} to its previous snapshot.", name=name),
            timeout=3,
        )
    else:
        ui.show_error(title=_("Error"), text=_("Rollback failed. See the log for details."))


def handle_lost_saves_dialog() -> None:
    """Prompts user to select save recovery search strategy."""
    menu_items = [
        ("1", _("Automatic Recovery (Historical first, exhaustive fallback)")),
        ("2", _("Targeted Search (Fast, using historical IDs)")),
        ("3", _("Exhaustive Search (Scan all unknown compatdata prefixes)")),
        ("4", _("Back")),
    ]
    sub_option = ui.show_menu(
        title=_("Restore Lost Saves"),
        text=_("Select save recovery search mode:"),
        menu_items=menu_items,
        width=560,
        height=280,
    )
    modes = {"1": "auto", "2": "historical", "3": "exhaustive"}
    if sub_option in modes:
        restore_lost_saves(search_mode=modes[sub_option])


def _dispatch_sync_option(option: str) -> None:
    if option == "1":
        show_sync_report(run_sync(interactive=True))
    elif option == "2":
        handle_lost_saves_dialog()
    elif option == "3":
        handle_rollback_dialog()
    elif option == "4":
        select_backup_directory()


def show_sync_options_dialog() -> None:
    while True:
        try:
            menu_items = [
                ("1", _("Synchronize Saves")),
                ("2", _("Restore Lost Saves")),
                ("3", _("Rollback backup to previous snapshot (.bak)")),
                ("4", _("Select backup directory")),
                ("5", _("Back")),
            ]
            option = ui.show_menu(
                title=_("Save Manager"),
                text=_("Select an option:"),
                menu_items=menu_items,
                width=540,
                height=320,
            )
            if not option or option == "5":
                break
            _dispatch_sync_option(option)
        except Exception as e:
            logger.error(f"Error in options dialog: {e}")
            ui.show_error(_("Error"), _("An error occurred while displaying options: {error}", error=str(e)))
            break


def main() -> None:
    """Interactive save manager menu."""
    show_sync_options_dialog()


__all__ = [
    "SyncReport",
    "handle_lost_saves_dialog",
    "handle_rollback_dialog",
    "main",
    "run_sync",
    "show_sync_options_dialog",
    "show_sync_report",
]
