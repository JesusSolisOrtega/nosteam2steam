"""Three-way save synchronization between a local save and its backup archive.

The decision (:func:`plan_sync`) is a pure function of three facts:

* the content hash of the local save,
* the content hash of the save stored in the archive,
* the sync record written after the last successful synchronization.

Content hashes cover relative paths and file contents (see
:func:`nosteam2steam.backup.saveset.compute_content_hash`), so the local copy and the
archive are directly comparable. Records written by NoSteam2Steam <= 2.0.1 stored
hashes of the archive *file* and of the local directory with a different algorithm;
they are still understood through :mod:`nosteam2steam.utils` (``compute_hash``).
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, TypedDict

from nosteam2steam.backup.archive import (
    NothingToArchiveError,
    build_archive,
    hash_archive_contents,
    read_manifest_xml,
    restore_archive,
    xml_for_archive,
)
from nosteam2steam.backup.saveset import CONTENT_HASH_FORMAT, KIND_FILE, SaveSpec, hash_local_save
from nosteam2steam.utils import compute_hash as legacy_compute_hash

logger = logging.getLogger(__name__)

HISTORY_LENGTH = 10


class SyncHistoryEntry(TypedDict):
    timestamp: str
    action: str
    hash_backup: Optional[str]
    hash_local: Optional[str]


class SyncRecord(TypedDict, total=False):
    """State of one archive after its last synchronization (``records[game][archive path]``).

    Records written by :func:`make_record` carry ``hash_format`` ==
    :data:`CONTENT_HASH_FORMAT` and content hashes. Records from NoSteam2Steam <= 2.0.1
    only have ``hash_local``/``hash_backup`` (legacy file hashes), ``last_sync``,
    ``updated_from`` and ``source``.
    """

    hash_format: int
    last_sync: str
    updated_from: str
    content_hash_local: Optional[str]
    content_hash_backup: Optional[str]
    archive_stamp: Optional[List[int]]  # [size, st_mtime_ns] of the archive file
    has_rollback: bool
    history: List[SyncHistoryEntry]
    source: str
    hash_local: str  # legacy
    hash_backup: str  # legacy


GameSyncRecords = Dict[str, SyncRecord]  # archive path -> record
SyncRecords = Dict[str, GameSyncRecords]  # game name -> records of its archives


class SyncAction(str, Enum):
    PUSH = "local"  # local save -> archive
    PULL = "backup"  # archive -> local save
    NOOP = "noop"
    CONFLICT = "conflict"


class SyncOutcome(str, Enum):
    PUSHED = "pushed"
    PULLED = "pulled"
    UNCHANGED = "unchanged"
    CONFLICT_SKIPPED = "conflict_skipped"
    FAILED = "failed"


@dataclass(frozen=True)
class SyncPlan:
    action: SyncAction
    reason: str
    local_changed: Optional[bool] = None
    backup_changed: Optional[bool] = None


@dataclass
class SaveSyncResult:
    outcome: SyncOutcome
    archive: Path
    message: str = ""


ConflictResolver = Callable[["ConflictInfo"], Optional[str]]


@dataclass(frozen=True)
class ConflictInfo:
    """Everything a user needs to decide a conflict."""

    game_name: str
    archive: Path
    local_path: Path
    local_mtime: Optional[datetime]
    archive_mtime: Optional[datetime]
    local_changed: Optional[bool]
    backup_changed: Optional[bool]
    last_action: Optional[str]
    last_sync: Optional[str]


# --------------------------------------------------------------------------- planning


def _legacy_changes(record: SyncRecord, archive: Path, local_path: Path) -> Tuple[bool, bool]:
    """Change detection for records written before content hashes existed."""
    backup_changed = legacy_compute_hash(archive) != record.get("hash_backup")
    local_changed = legacy_compute_hash(local_path) != record.get("hash_local")
    return local_changed, backup_changed


def _legacy_local_path(spec: SaveSpec) -> Path:
    if spec.kind == KIND_FILE and spec.target_name:
        return spec.base / spec.target_name
    return spec.base


def plan_sync(
    local_hash: Optional[str],
    archive_hash: Optional[str],
    record: Optional[SyncRecord],
    legacy_changes: Optional[Callable[[], Tuple[bool, bool]]] = None,
) -> SyncPlan:
    """Decides what to do with one save. Pure apart from the optional legacy callback."""
    if local_hash is None and archive_hash is None:
        return SyncPlan(SyncAction.NOOP, "no save data on either side")
    if local_hash is None:
        return SyncPlan(SyncAction.PULL, "no local save")
    if archive_hash is None:
        return SyncPlan(SyncAction.PUSH, "backup is empty")
    if local_hash == archive_hash:
        return SyncPlan(SyncAction.NOOP, "local save and backup are identical")

    if record and record.get("hash_format") == CONTENT_HASH_FORMAT:
        local_changed = local_hash != record.get("content_hash_local")
        backup_changed = archive_hash != record.get("content_hash_backup")
    elif record and legacy_changes is not None and (record.get("hash_backup") or record.get("hash_local")):
        local_changed, backup_changed = legacy_changes()
        if not local_changed and not backup_changed:
            # Nothing changed since the last sync, so the local save is what the user
            # chose then. Archives from <= 2.0.1 may still restore stale data (append
            # mode), so the backup is rewritten from the local save.
            return SyncPlan(SyncAction.PUSH, "legacy record: rewriting backup from synced local save", False, False)
    else:
        return SyncPlan(SyncAction.CONFLICT, "no previous sync record")

    if not local_changed and not backup_changed:
        # Both sides are as they were after the last sync (e.g. a restore from an old-layout
        # archive that keeps extra local files): nothing to do.
        return SyncPlan(SyncAction.NOOP, "unchanged since last sync", False, False)
    if local_changed and not backup_changed:
        return SyncPlan(SyncAction.PUSH, "local save changed", local_changed, backup_changed)
    if backup_changed and not local_changed:
        return SyncPlan(SyncAction.PULL, "backup changed", local_changed, backup_changed)
    return SyncPlan(SyncAction.CONFLICT, "both sides changed since last sync", local_changed, backup_changed)


# --------------------------------------------------------------------------- records


def _archive_stamp(archive: Path) -> Optional[List[int]]:
    """Size and nanosecond mtime of the archive file, as exact integers."""
    try:
        st = archive.stat()
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return None


def cached_archive_hash(record: Optional[SyncRecord], archive: Path) -> Optional[str]:
    """Reuses the archive hash from the record when the archive file did not change."""
    if not record or record.get("hash_format") != CONTENT_HASH_FORMAT:
        return None
    stamp = _archive_stamp(archive)
    if stamp is not None and record.get("archive_stamp") == stamp:
        return record.get("content_hash_backup")
    return None


def make_record(
    previous: Optional[SyncRecord],
    action: str,
    archive: Path,
    local_hash: Optional[str],
    archive_hash: Optional[str],
    source: Optional[str] = None,
) -> SyncRecord:
    now = datetime.now().isoformat()
    history = list((previous or {}).get("history", []))
    history.append({"timestamp": now, "action": action, "hash_backup": archive_hash, "hash_local": local_hash})
    record: SyncRecord = {
        "hash_format": CONTENT_HASH_FORMAT,
        "last_sync": now,
        "updated_from": action,
        "content_hash_local": local_hash,
        "content_hash_backup": archive_hash,
        "archive_stamp": _archive_stamp(archive),
        "has_rollback": Path(f"{archive}.bak").exists(),
        "history": history[-HISTORY_LENGTH:],
    }
    source = source or (previous or {}).get("source")
    if source:
        record["source"] = source
    return record


# --------------------------------------------------------------------------- execution


def _latest_mtime(spec: SaveSpec) -> Optional[datetime]:
    files = spec.resolve_local()
    if not files:
        return None
    return datetime.fromtimestamp(max(f.path.stat().st_mtime for f in files))


def push_save(
    spec: SaveSpec,
    archive: Path,
    metadata: Dict[str, Any],
) -> Tuple[Optional[str], Optional[str]]:
    """Writes the local save into ``archive``. Returns ``(local_hash, archive_hash)``."""
    existing_xml = read_manifest_xml(archive) if archive.exists() else None
    result = build_archive(spec, archive, xml_for_archive(metadata, existing_xml))
    return result.local_hash, result.archive_hash


def sync_save(
    game_name: str,
    archive: Path,
    spec: SaveSpec,
    metadata: Dict[str, Any],
    game_record: GameSyncRecords,
    resolve_conflict: Optional[ConflictResolver] = None,
) -> SaveSyncResult:
    """Synchronizes one save with one archive and updates ``game_record`` in place.

    ``resolve_conflict`` returns ``"backup"``, ``"local"`` or ``None`` (skip). Without a
    resolver conflicts are skipped and reported, never resolved silently.
    """
    key = str(archive)
    previous = game_record.get(key)

    try:
        local_hash = hash_local_save(spec)
        archive_hash = cached_archive_hash(previous, archive) if archive.exists() else None
        if archive_hash is None and archive.exists():
            archive_hash = hash_archive_contents(archive, spec)
    except Exception as e:
        logger.error(f"Could not read save state for {game_name} ({archive.name}): {e}")
        return SaveSyncResult(SyncOutcome.FAILED, archive, str(e))

    plan = plan_sync(
        local_hash,
        archive_hash,
        previous,
        legacy_changes=lambda: _legacy_changes(previous or {}, archive, _legacy_local_path(spec)),
    )
    logger.info(f"{game_name} [{archive.name}]: {plan.action.value} ({plan.reason})")

    action = plan.action
    if action == SyncAction.CONFLICT:
        choice = None
        if resolve_conflict is not None:
            choice = resolve_conflict(
                ConflictInfo(
                    game_name=game_name,
                    archive=archive,
                    local_path=spec.base,
                    local_mtime=_latest_mtime(spec),
                    archive_mtime=datetime.fromtimestamp(archive.stat().st_mtime) if archive.exists() else None,
                    local_changed=plan.local_changed,
                    backup_changed=plan.backup_changed,
                    last_action=(previous or {}).get("updated_from"),
                    last_sync=(previous or {}).get("last_sync"),
                )
            )
        if choice not in (SyncAction.PUSH.value, SyncAction.PULL.value):
            logger.warning(f"Conflict for {game_name} ({archive.name}) left unresolved: {plan.reason}")
            return SaveSyncResult(SyncOutcome.CONFLICT_SKIPPED, archive, plan.reason)
        action = SyncAction(choice)

    if action == SyncAction.NOOP:
        if local_hash is not None and local_hash == archive_hash:
            if not previous or previous.get("content_hash_local") != local_hash or previous.get(
                "archive_stamp"
            ) != _archive_stamp(archive):
                game_record[key] = make_record(previous, (previous or {}).get("updated_from", "noop"), archive, local_hash, archive_hash)
        return SaveSyncResult(SyncOutcome.UNCHANGED, archive, plan.reason)

    if action == SyncAction.PUSH:
        try:
            new_local, new_archive = push_save(spec, archive, metadata)
        except NothingToArchiveError as e:
            return SaveSyncResult(SyncOutcome.UNCHANGED, archive, str(e))
        except Exception as e:
            logger.error(f"Could not update backup {archive}: {e}")
            return SaveSyncResult(SyncOutcome.FAILED, archive, str(e))
        game_record[key] = make_record(previous, SyncAction.PUSH.value, archive, new_local, new_archive)
        return SaveSyncResult(SyncOutcome.PUSHED, archive, plan.reason)

    result = restore_archive(archive, spec, game_name=game_name)
    if not result.success:
        return SaveSyncResult(SyncOutcome.FAILED, archive, result.error or "restore failed")
    game_record[key] = make_record(previous, SyncAction.PULL.value, archive, result.local_hash, result.archive_hash)
    return SaveSyncResult(SyncOutcome.PULLED, archive, plan.reason)


__all__ = [
    "ConflictInfo",
    "GameSyncRecords",
    "SyncHistoryEntry",
    "SyncRecord",
    "SyncRecords",
    "SaveSyncResult",
    "SyncAction",
    "SyncOutcome",
    "SyncPlan",
    "cached_archive_hash",
    "make_record",
    "plan_sync",
    "push_save",
    "sync_save",
]
