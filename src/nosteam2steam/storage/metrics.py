"""Storage usage audit, save archive metrics, and Proton prefix disk analytics."""

from dataclasses import dataclass
from datetime import datetime
import logging
from pathlib import Path
from typing import List, Optional, Tuple

import py7zr

from nosteam2steam import ui
from nosteam2steam.backup.creator import get_backups_directory
from nosteam2steam.i18n import _
from nosteam2steam.storage.orphan_inspector import (
    OrphanPrefixInspector,
    PrefixInfo,
    format_bytes_human,
    interactive_orphan_inspector,
)

logger = logging.getLogger(__name__)


@dataclass
class BackupGameMetric:
    """Storage metrics for a specific game's save archives."""

    game_name: str
    archive_count: int
    total_bytes: int
    latest_timestamp: float
    has_rollback: bool
    bak_count: int = 0
    bak_bytes: int = 0


@dataclass
class BakCandidateInfo:
    """Represents a .bak snapshot file candidate for verification and reclamation."""

    bak_path: Path
    primary_7z_path: Path
    game_name: str
    bak_size_bytes: int
    primary_is_valid: bool
    validation_error: Optional[str] = None


@dataclass
class StorageAuditReport:
    """Comprehensive storage audit encompassing save backups and Proton prefixes."""

    backup_games: List[BackupGameMetric]
    total_backup_bytes: int
    total_backup_archives: int
    total_bak_bytes: int
    total_bak_archives: int
    all_prefixes: List[PrefixInfo]
    active_prefixes: List[PrefixInfo]
    orphan_prefixes: List[PrefixInfo]
    total_active_prefix_bytes: int
    total_orphan_prefix_bytes: int
    waste_percentage: float
    total_managed_bytes: int


def verify_archive_integrity(archive_path: Path) -> bool:
    """Validates CRC32 digests and structural integrity of 7z archive using py7zr."""
    if not archive_path.is_file() or archive_path.stat().st_size == 0:
        return False
    try:
        with py7zr.SevenZipFile(archive_path, mode="r") as z:
            res = z.test()
            return res is None or res is True
    except Exception as e:
        logger.debug(f"Archive integrity check failed for {archive_path}: {e}")
        return False


def _scan_game_backup_folder(folder: Path) -> Optional[BackupGameMetric]:
    """Inspects a single game backup directory and sums 7z and bak files."""
    if not folder.is_dir():
        return None

    archive_count = 0
    total_bytes = 0
    latest_mtime = 0.0
    bak_count = 0
    bak_bytes = 0

    try:
        for item in folder.iterdir():
            if not item.is_file():
                continue
            if item.suffix == ".7z":
                archive_count += 1
                stat = item.stat()
                total_bytes += stat.st_size
                if stat.st_mtime > latest_mtime:
                    latest_mtime = stat.st_mtime
            elif item.name.endswith(".7z.bak"):
                bak_count += 1
                size = item.stat().st_size
                bak_bytes += size
                total_bytes += size
    except OSError as e:
        logger.debug(f"Error reading backup folder {folder}: {e}")
        return None

    if archive_count == 0 and bak_count == 0:
        return None

    return BackupGameMetric(
        game_name=folder.name,
        archive_count=archive_count,
        total_bytes=total_bytes,
        latest_timestamp=latest_mtime,
        has_rollback=bak_count > 0,
        bak_count=bak_count,
        bak_bytes=bak_bytes,
    )


def collect_backup_metrics(backups_dir: Optional[Path] = None) -> List[BackupGameMetric]:
    """Discovers all save archives in backup directory and aggregates metrics per game."""
    target_dir = backups_dir or get_backups_directory()
    metrics: List[BackupGameMetric] = []
    if not target_dir.exists():
        return metrics

    try:
        for entry in target_dir.iterdir():
            if entry.is_dir():
                m = _scan_game_backup_folder(entry)
                if m:
                    metrics.append(m)
    except OSError as e:
        logger.debug(f"Error accessing backups directory {target_dir}: {e}")

    return sorted(metrics, key=lambda x: x.total_bytes, reverse=True)


def _evaluate_single_bak_file(item: Path, game_folder: Path) -> BakCandidateInfo:
    """Evaluates whether a .bak file has an existing, intact primary .7z save archive."""
    primary_name = item.name[:-4]
    primary_path = item.with_name(primary_name)
    bak_size = item.stat().st_size

    if not primary_path.exists():
        return BakCandidateInfo(
            bak_path=item,
            primary_7z_path=primary_path,
            game_name=game_folder.name,
            bak_size_bytes=bak_size,
            primary_is_valid=False,
            validation_error=_("Primary .7z archive missing"),
        )

    is_valid = verify_archive_integrity(primary_path)
    return BakCandidateInfo(
        bak_path=item,
        primary_7z_path=primary_path,
        game_name=game_folder.name,
        bak_size_bytes=bak_size,
        primary_is_valid=is_valid,
        validation_error=None if is_valid else _("Primary .7z archive corrupted"),
    )


def collect_bak_candidates(backups_dir: Optional[Path] = None) -> List[BakCandidateInfo]:
    """Scans all .7z.bak files and tests integrity of their corresponding primary .7z archives."""
    target_dir = backups_dir or get_backups_directory()
    candidates: List[BakCandidateInfo] = []
    if not target_dir.exists():
        return candidates

    try:
        for game_folder in target_dir.iterdir():
            if not game_folder.is_dir():
                continue
            for item in game_folder.iterdir():
                if item.is_file() and item.name.endswith(".7z.bak"):
                    candidates.append(_evaluate_single_bak_file(item, game_folder))
    except OSError as e:
        logger.debug(f"Error inspecting backup candidates in {target_dir}: {e}")

    return candidates


def purge_verified_baks(candidates: List[BakCandidateInfo]) -> Tuple[int, int]:
    """Deletes only .bak files whose primary .7z archive is proven intact and healthy."""
    deleted_count = 0
    bytes_freed = 0
    for cand in candidates:
        if not cand.primary_is_valid:
            logger.warning(
                f"Skipping .bak deletion for {cand.game_name}: primary archive invalid ({cand.validation_error})"
            )
            continue
        try:
            size = cand.bak_size_bytes
            cand.bak_path.unlink()
            deleted_count += 1
            bytes_freed += size
            logger.info(f"Purged verified .bak: {cand.bak_path} ({format_bytes_human(size)})")
        except OSError as e:
            logger.error(f"Error unlinking {cand.bak_path}: {e}")

    return deleted_count, bytes_freed


class StorageAuditor:
    """Executes system-wide storage audits across save backups and Proton compatdata."""

    def __init__(self, steam_root: Optional[Path] = None, backups_dir: Optional[Path] = None) -> None:
        self.backups_dir = backups_dir or get_backups_directory()
        self.inspector = OrphanPrefixInspector(steam_root=steam_root)

    def generate_report(self) -> StorageAuditReport:
        """Collects full storage audit metrics across save archives and prefixes."""
        backup_metrics = collect_backup_metrics(self.backups_dir)
        total_backup_bytes = sum(m.total_bytes for m in backup_metrics)
        total_backup_archives = sum(m.archive_count for m in backup_metrics)
        total_bak_bytes = sum(m.bak_bytes for m in backup_metrics)
        total_bak_archives = sum(m.bak_count for m in backup_metrics)

        all_prefixes = self.inspector.scan_prefixes(calculate_sizes=True)
        active_prefixes = [p for p in all_prefixes if p.is_active]
        orphan_prefixes = [p for p in all_prefixes if not p.is_active]

        total_active_bytes = sum(p.size_bytes for p in active_prefixes)
        total_orphan_bytes = sum(p.size_bytes for p in orphan_prefixes)
        total_prefix_bytes = total_active_bytes + total_orphan_bytes

        waste_pct = (
            (float(total_orphan_bytes) / float(total_prefix_bytes) * 100.0)
            if total_prefix_bytes > 0
            else 0.0
        )
        total_managed = total_backup_bytes + total_prefix_bytes

        return StorageAuditReport(
            backup_games=backup_metrics,
            total_backup_bytes=total_backup_bytes,
            total_backup_archives=total_backup_archives,
            total_bak_bytes=total_bak_bytes,
            total_bak_archives=total_bak_archives,
            all_prefixes=all_prefixes,
            active_prefixes=active_prefixes,
            orphan_prefixes=orphan_prefixes,
            total_active_prefix_bytes=total_active_bytes,
            total_orphan_prefix_bytes=total_orphan_bytes,
            waste_percentage=waste_pct,
            total_managed_bytes=total_managed,
        )

    def _format_backup_section(self, report: StorageAuditReport) -> List[str]:
        lines = [
            "=" * 78,
            _("NOSTEAM2STEAM - STORAGE METRICS & AUDIT REPORT"),
            "=" * 78,
            "",
            _("[1] SAVE GAME BACKUPS ({path})", path=str(self.backups_dir)),
            _("• Backed up game titles:     {count}", count=len(report.backup_games)),
            _("• Total archive snapshots:   {count} (.7z)", count=report.total_backup_archives),
            _(
                "• Rollback snapshots (.bak): {count} ({space})",
                count=report.total_bak_archives,
                space=format_bytes_human(report.total_bak_bytes),
            ),
            _("• Backup disk utilization:   {space}", space=format_bytes_human(report.total_backup_bytes)),
            "",
            _("Detailed Breakdown by Game:"),
        ]

        if not report.backup_games:
            lines.append(_("  (No save game backups recorded)"))
        else:
            for g in report.backup_games:
                dt_str = (
                    datetime.fromtimestamp(g.latest_timestamp).strftime("%Y-%m-%d %H:%M")
                    if g.latest_timestamp > 0
                    else "N/A"
                )
                bak_str = f" | {g.bak_count} .bak ({format_bytes_human(g.bak_bytes)})" if g.has_rollback else ""
                lines.append(
                    f"  • {g.game_name}: {g.archive_count} arch. | {format_bytes_human(g.total_bytes)} | {dt_str}{bak_str}"
                )

        lines.append("")
        return lines

    def _format_prefix_section(self, report: StorageAuditReport) -> List[str]:
        total_prefixes = len(report.all_prefixes)
        lines = [
            _("[2] PROTON COMPATDATA PREFIXES"),
            _("• Total prefixes scanned:    {count}", count=total_prefixes),
            _(
                "• Active / Protected:        {count} ({space})",
                count=len(report.active_prefixes),
                space=format_bytes_human(report.total_active_prefix_bytes),
            ),
            _(
                "• Confirmed Orphan Prefixes: {count} ({space})",
                count=len(report.orphan_prefixes),
                space=format_bytes_human(report.total_orphan_prefix_bytes),
            ),
            _("• Reclaimable Waste Ratio:   {ratio:.1f}%", ratio=report.waste_percentage),
            "",
            _("Orphan Prefix Details:"),
        ]

        if not report.orphan_prefixes:
            lines.append(_("  (No orphan prefixes detected - 100% storage efficiency)"))
        else:
            for o in report.orphan_prefixes:
                lines.append(f"  • AppID {o.appid}: {format_bytes_human(o.size_bytes)} -> {o.path}")

        lines.append("")
        return lines

    def _format_summary_section(self, report: StorageAuditReport) -> List[str]:
        active_managed = report.total_backup_bytes + report.total_active_prefix_bytes
        active_pct = (
            (float(active_managed) / float(report.total_managed_bytes) * 100.0)
            if report.total_managed_bytes > 0
            else 100.0
        )
        return [
            _("[3] GLOBAL STORAGE BALANCE"),
            _("• Total Managed Storage:     {space}", space=format_bytes_human(report.total_managed_bytes)),
            _(
                "• Productive Storage:        {space} ({pct:.1f}%)",
                space=format_bytes_human(active_managed),
                pct=active_pct,
            ),
            _(
                "• Reclaimable Prefix Space:  {space} ({pct:.1f}%)",
                space=format_bytes_human(report.total_orphan_prefix_bytes),
                pct=report.waste_percentage,
            ),
            _(
                "• Redundant .bak Snapshots:  {space}",
                space=format_bytes_human(report.total_bak_bytes),
            ),
            "=" * 78,
        ]

    def format_text_report(self, report: StorageAuditReport) -> str:
        """Generates clean, academic, monospace-formatted text report."""
        lines = self._format_backup_section(report)
        lines.extend(self._format_prefix_section(report))
        lines.extend(self._format_summary_section(report))
        return "\n".join(lines)


def interactive_purge_baks(backups_dir: Optional[Path] = None) -> None:
    """Interactive GUI flow to verify primary archive integrity and safely purge .bak snapshots."""
    with ui.progress_dialog(
        title=_("Snapshot Purge"),
        text=_("Verifying integrity of primary save archives..."),
    ) as progress:
        candidates = collect_bak_candidates(backups_dir)
        progress.update(_("Verification complete."), 100)

    if not candidates:
        ui.show_info(
            title=_("No Snapshots Found"),
            text=_("No rollback snapshots (.bak) were found in your backups directory."),
            width=400,
        )
        return

    verified = [c for c in candidates if c.primary_is_valid]
    corrupted = [c for c in candidates if not c.primary_is_valid]

    if not verified:
        ui.show_warning(
            title=_("Purge Aborted"),
            text=_(
                "Found {count} snapshot(s), but NONE have a valid primary .7z archive.\n"
                "Snapshots must be preserved to prevent data loss.",
                count=len(candidates),
            ),
            width=460,
        )
        return

    freed_space = sum(c.bak_size_bytes for c in verified)
    warning_extra = ""
    if corrupted:
        warning_extra = _(
            "\n\nNote: {count} snapshot(s) will NOT be deleted because their primary archive is missing or corrupted.",
            count=len(corrupted),
        )

    confirm_text = _(
        "Integrity verification succeeded for {count} primary .7z save archive(s) (CRC32 checked).\n\n"
        "Do you want to permanently delete these redundant .bak snapshots to free {space}?{extra}",
        count=len(verified),
        space=format_bytes_human(freed_space),
        extra=warning_extra,
    )

    if not ui.ask_question(
        title=_("Confirm Snapshot Purge"),
        text=confirm_text,
        ok_label=_("Purge .bak Files"),
        cancel_label=_("Cancel"),
        width=480,
    ):
        return

    deleted_count, bytes_freed = purge_verified_baks(verified)
    ui.show_info(
        title=_("Purge Complete"),
        text=_(
            "Successfully purged {count} snapshot file(s).\n"
            "Total disk space reclaimed: {space}",
            count=deleted_count,
            space=format_bytes_human(bytes_freed),
        ),
        width=380,
    )


def interactive_storage_audit() -> None:
    """Presents user with full interactive storage metrics report and optional cleanup trigger."""
    with ui.progress_dialog(
        title=_("Storage Audit"),
        text=_("Auditing save backups and Proton prefix storage..."),
    ) as progress:
        auditor = StorageAuditor()
        progress.update(_("Compiling storage analytics..."), 60)
        report = auditor.generate_report()
        text_report = auditor.format_text_report(report)
        progress.update(_("Audit completed."), 100)

    ui.show_text_info(
        title=_("NoSteam2Steam - Storage Audit & Metrics"),
        text=text_report,
        geometry=(760, 560),
    )

    if report.orphan_prefixes:
        if ui.ask_question(
            title=_("Clean Orphan Prefixes?"),
            text=_(
                "The audit discovered {count} orphan Proton prefix(es) taking up {space}.\n\n"
                "Would you like to open the Orphan Prefix Inspector to review and reclaim this space?",
                count=len(report.orphan_prefixes),
                space=format_bytes_human(report.total_orphan_prefix_bytes),
            ),
            ok_label=_("Open Inspector"),
            cancel_label=_("Close"),
            width=460,
        ):
            interactive_orphan_inspector()
    elif report.total_bak_archives > 0:
        if ui.ask_question(
            title=_("Purge Redundant Snapshots?"),
            text=_(
                "The audit detected {count} rollback snapshot(s) (.bak) occupying {space}.\n\n"
                "Would you like to verify archive integrity and purge redundant snapshots to reclaim disk space?",
                count=report.total_bak_archives,
                space=format_bytes_human(report.total_bak_bytes),
            ),
            ok_label=_("Verify & Purge"),
            cancel_label=_("Close"),
            width=480,
        ):
            interactive_purge_baks()
