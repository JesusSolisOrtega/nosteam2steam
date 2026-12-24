"""Local safety snapshots taken before a backup overwrites a local save.

Snapshots live in the application data directory (not in the synchronized backups
folder), are GBM-compatible 7z archives, and carry a JSON sidecar describing where
the save lives so they can be restored later from the save manager.

Folder saves are snapshotted partially: only the files a restore overwrites or deletes,
plus the list of files it creates. Rolling back writes those files back and removes the
created ones, leaving the rest of the save alone.
"""

from dataclasses import dataclass
from datetime import datetime
import json
import logging
from pathlib import Path
import re
from typing import Collection, Dict, Iterable, List, Optional, Tuple

from nosteam2steam.backup.saveset import SaveSpec

logger = logging.getLogger(__name__)

SNAPSHOTS_PER_GAME = 5
# Disk budget for one game's snapshots. The newest snapshot is always kept, whatever its
# size; older ones are dropped once the budget is used up.
SNAPSHOT_BYTES_PER_GAME = 2 * 1024**3
_UNSAFE_CHARS = re.compile(r"[^\w .\-\[\]()]+", re.UNICODE)


@dataclass(frozen=True)
class Snapshot:
    game_name: str
    archive: Path
    created_at: str
    spec: SaveSpec
    partial: bool = False
    created: Tuple[str, ...] = ()


def snapshots_root() -> Path:
    from nosteam2steam.config import SNAPSHOTS_DIR

    return Path(SNAPSHOTS_DIR)


def _safe_name(name: str) -> str:
    cleaned = _UNSAFE_CHARS.sub("_", name).strip(" .")
    return cleaned or "game"


def _spec_to_dict(spec: SaveSpec) -> dict:
    return {
        "kind": spec.kind,
        "base": str(spec.base),
        "include": list(spec.include),
        "exclude": list(spec.exclude),
        "target_name": spec.target_name,
        "registry_key": spec.registry_key,
        "original_path": spec.original_path,
    }


def _spec_from_dict(data: dict) -> SaveSpec:
    return SaveSpec(
        kind=data["kind"],
        base=Path(data["base"]),
        include=tuple(data.get("include") or ()),
        exclude=tuple(data.get("exclude") or ()),
        target_name=data.get("target_name"),
        registry_key=data.get("registry_key"),
        original_path=data.get("original_path") or "",
    )


def create_snapshot(
    spec: SaveSpec,
    game_name: str,
    keep: int = SNAPSHOTS_PER_GAME,
    *,
    only: Optional[Collection[str]] = None,
    created: Iterable[str] = (),
) -> Optional[Path]:
    """Archives the local save (or the files in ``only``); returns its path or ``None`` on failure.

    ``created`` lists the files the coming restore adds, so a rollback can remove them.
    """
    from nosteam2steam.backup.archive import NothingToArchiveError, build_archive, xml_for_archive

    folder = snapshots_root() / _safe_name(game_name)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    archive = folder / f"{stamp}.7z"
    metadata = {
        "config_id": "snapshot",
        "game_name": game_name,
        "process_name": "",
        "meta_path": spec.original_path or str(spec.base),
        "is_folder": spec.kind == "folder",
        "os_code": 1,
        "FileType": ":".join(spec.include),
        "ExcludeList": ":".join(spec.exclude),
    }
    try:
        build_archive(spec, archive, xml_for_archive(metadata), rotate=False, only=only)
    except NothingToArchiveError:
        return None
    except Exception as e:
        logger.error(f"Could not create safety snapshot for {game_name}: {e}")
        return None

    sidecar = archive.with_suffix(".json")
    data: Dict[str, object] = {
        "game_name": game_name,
        "created_at": datetime.now().isoformat(),
        "spec": _spec_to_dict(spec),
    }
    if only is not None:
        data["partial"] = True
        data["created"] = sorted(created)
    sidecar.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info(f"Safety snapshot of local save for {game_name}: {archive}")
    _prune(folder, keep)
    return archive


def _prune(folder: Path, keep: int, max_bytes: int = SNAPSHOT_BYTES_PER_GAME) -> None:
    """Keeps at most ``keep`` snapshots (newest first) within ``max_bytes``; never the newest."""
    used = 0
    for index, archive in enumerate(sorted(folder.glob("*.7z"), reverse=True)):
        try:
            size = archive.stat().st_size
        except OSError:
            continue
        used += size
        if index == 0 or (index < keep and used <= max_bytes):
            continue
        archive.unlink(missing_ok=True)
        archive.with_suffix(".json").unlink(missing_ok=True)


def list_snapshots(game_name: Optional[str] = None) -> List[Snapshot]:
    """Lists snapshots, newest first."""
    root = snapshots_root()
    if not root.exists():
        return []
    folders = [root / _safe_name(game_name)] if game_name else [p for p in root.iterdir() if p.is_dir()]
    result: List[Snapshot] = []
    for folder in folders:
        for sidecar in folder.glob("*.json"):
            archive = sidecar.with_suffix(".7z")
            if not archive.exists():
                continue
            try:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
                result.append(
                    Snapshot(
                        game_name=data.get("game_name", folder.name),
                        archive=archive,
                        created_at=data.get("created_at", ""),
                        spec=_spec_from_dict(data["spec"]),
                        partial=bool(data.get("partial", False)),
                        created=tuple(data.get("created") or ()),
                    )
                )
            except (OSError, ValueError, KeyError) as e:
                logger.warning(f"Ignoring unreadable snapshot metadata {sidecar}: {e}")
    result.sort(key=lambda s: s.created_at, reverse=True)
    return result


def restore_snapshot(snapshot: Snapshot) -> bool:
    """Restores a snapshot over the current local save (snapshotting it first)."""
    from nosteam2steam.backup.archive import restore_archive

    if snapshot.partial:
        result = restore_archive(
            snapshot.archive,
            snapshot.spec,
            game_name=snapshot.game_name,
            mirror=False,
            remove=snapshot.created,
        )
    else:
        result = restore_archive(snapshot.archive, snapshot.spec, game_name=snapshot.game_name)
    return result.success
