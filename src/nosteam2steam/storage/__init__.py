"""Storage auditing, metrics analysis, and orphan Proton prefix inspection subsystem."""

from nosteam2steam.storage.metrics import (
    BackupGameMetric,
    BakCandidateInfo,
    StorageAuditor,
    StorageAuditReport,
    collect_bak_candidates,
    interactive_purge_baks,
    interactive_storage_audit,
    purge_verified_baks,
    verify_archive_integrity,
)
from nosteam2steam.storage.orphan_inspector import (
    OrphanPrefixInspector,
    PrefixInfo,
    format_bytes_human,
    interactive_orphan_inspector,
)

__all__ = [
    "OrphanPrefixInspector",
    "PrefixInfo",
    "format_bytes_human",
    "interactive_orphan_inspector",
    "BackupGameMetric",
    "BakCandidateInfo",
    "StorageAuditReport",
    "StorageAuditor",
    "collect_bak_candidates",
    "interactive_purge_baks",
    "interactive_storage_audit",
    "purge_verified_baks",
    "verify_archive_integrity",
    "show_storage_menu",
]

from nosteam2steam.storage.menu import show_storage_menu  # noqa: E402
