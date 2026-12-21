"""Archive I/O for GBM-compatible 7z save backups.

Guarantees:

* Archives are never modified in place. Every write builds a complete archive in a
  temporary file, verifies it, keeps a copy of the previous archive (``.bak``) and only
  then atomically replaces the target. A failure leaves the existing archive untouched.
  Temporary files live in the application's data directory when it is on the same
  filesystem, so half-written archives never appear in a Syncthing-shared folder.
* Reading an archive keeps the newest copy of entries that appear more than once
  (archives updated in append mode by versions <= 2.0.1).
* Restoring extracts into a staging directory first. The local save is only touched
  after the archive has been fully decompressed and CRC-checked, and a snapshot of the
  local save is taken beforehand. A failed restore never deletes local data.
"""

from contextlib import contextmanager
from dataclasses import dataclass, field
import errno
import filecmp
import hashlib
import itertools
import logging
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
from typing import Callable, Collection, Dict, Generic, Iterable, Iterator, List, Optional, Tuple, TypeVar, Union
import uuid
import xml.etree.ElementTree as ET

import py7zr
from py7zr.io import Py7zIO, WriterFactory

from nosteam2steam.backup.metadata import build_gbm_xml_root, load_metadata_from_7z
from nosteam2steam.backup.saveset import (
    ARCHIVE_METADATA_NAME,
    ARCHIVE_REGISTRY_NAME,
    EMPTY_FILE_DIGEST,
    KIND_FILE,
    KIND_FOLDER,
    KIND_PATTERN,
    FileDigest,
    SaveSpec,
    combine_content_hash,
    compute_content_hash,
    hash_local_save,
    normalize_member_name,
)

logger = logging.getLogger(__name__)

# One previous version (``.bak``), as in 2.0.1. The backups folder is usually shared with
# Syncthing, and every extra version is one more file to transfer on each update and one
# more chance of a sync conflict. Local saves are additionally protected by pre-restore
# snapshots (backup/snapshots.py), which stay on the device.
BACKUP_VERSIONS_TO_KEEP = 1
LAYOUT_VERSION = "2"
LAYOUT_ELEMENT = "NoSteam2SteamLayout"

# Plain LZMA2 at preset 3. py7zr's default (x86 BCJ + LZMA2 preset 7) runs single-threaded
# at about 4 MB/s, so a 1.2 GB save took six minutes to back up; preset 3 is about five
# times faster for roughly 10% larger archives. The BCJ filter only helps x86 executables,
# never save data. Any 7-Zip (including GBM's) reads these archives.
ARCHIVE_FILTERS: List[Dict[str, int]] = [{"id": py7zr.FILTER_LZMA2, "preset": 3}]

PathLike = Union[str, Path]

__all__ = [
    "BACKUP_VERSIONS_TO_KEEP",
    "install_file",
    "staging_file_for",
    "SYNC_CONFLICT_MARKER",
    "is_sync_conflict_copy",
    "ArchiveContents",
    "BuildResult",
    "NothingToArchiveError",
    "RestoreResult",
    "build_archive",
    "check_available_disk_space",
    "hash_archive_contents",
    "is_version_file",
    "list_versions",
    "load_metadata_from_7z",
    "primary_archive_for_version",
    "read_archive",
    "restore_archive",
    "rotate_versions",
    "verify_archive_integrity",
    "xml_for_archive",
]


class NothingToArchiveError(ValueError):
    """Raised when a save set has no files (and no registry data) to archive."""


@dataclass
class ArchiveContents:
    """Decompressed contents of an archive inside a temporary staging directory."""

    root: Path
    files: Dict[str, Path] = field(default_factory=dict)
    registry_text: Optional[str] = None
    metadata_xml: Optional[bytes] = None

    @property
    def layout_version(self) -> Optional[str]:
        if not self.metadata_xml:
            return None
        try:
            root = ET.fromstring(self.metadata_xml)
        except ET.ParseError:
            return None
        return root.findtext(f".//BackupData/{LAYOUT_ELEMENT}")

    def save_entries(self, spec: SaveSpec) -> Dict[str, Path]:
        """Entries that belong to ``spec``; a single-file save accepts its only file."""
        return _select_save_entries(self.files, spec)


_T = TypeVar("_T")


def _select_save_entries(members: Dict[str, _T], spec: SaveSpec) -> Dict[str, _T]:
    """Archive members that belong to ``spec``; a single-file save accepts its only file."""
    entries = {rel: value for rel, value in members.items() if spec.matches(rel)}
    if spec.kind == KIND_FILE and not entries:
        candidates = [rel for rel in members if "/" not in rel]
        if len(candidates) == 1:
            entries = {spec.target_name or candidates[0]: members[candidates[0]]}
    return entries


@dataclass(frozen=True)
class BuildResult:
    archive_path: Path
    local_hash: Optional[str]
    archive_hash: Optional[str]
    file_count: int


@dataclass(frozen=True)
class RestoreResult:
    success: bool
    local_hash: Optional[str] = None
    archive_hash: Optional[str] = None
    snapshot_path: Optional[Path] = None
    restored_files: int = 0
    error: Optional[str] = None


# --------------------------------------------------------------------------- helpers


def _fsync_directory(directory: Path) -> None:
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def staging_file_for(target: Path) -> Path:
    """Temporary path from which ``target`` can later be atomically replaced.

    Prefers :func:`staging_root`, which keeps half-written files out of synced folders.
    Falls back to a hidden sibling of ``target`` when the two are on different
    filesystems, since ``os.replace`` cannot cross filesystems.
    """
    name = f".{target.name}.tmp_{uuid.uuid4().hex[:12]}"
    root = staging_root()
    try:
        if os.stat(root).st_dev == os.stat(target.parent).st_dev:
            return root / name
    except OSError:
        pass
    return target.with_name(name)


def install_file(staged: Path, target: Path) -> None:
    """Flushes ``staged`` to disk and atomically moves it over ``target``.

    If the rename crosses mount points (EXDEV, e.g. a bind mount of the same disk), the
    file is first copied next to ``target`` and renamed from there.
    """
    with open(staged, "rb") as handle:
        os.fsync(handle.fileno())
    try:
        os.replace(staged, target)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        sibling = target.with_name(f".{target.name}.tmp_{uuid.uuid4().hex[:12]}")
        try:
            shutil.copyfile(staged, sibling)
            with open(sibling, "rb") as handle:
                os.fsync(handle.fileno())
            os.replace(sibling, target)
        finally:
            sibling.unlink(missing_ok=True)
        staged.unlink(missing_ok=True)
    _fsync_directory(target.parent)


def staging_root() -> Path:
    """Directory for temporary extraction (on the home partition, not a RAM tmpfs)."""
    try:
        from nosteam2steam.config import TEMP_DIR

        root = Path(TEMP_DIR)
        root.mkdir(parents=True, exist_ok=True)
        return root
    except Exception:
        return Path(tempfile.gettempdir())


def verify_archive_integrity(archive_path: PathLike) -> bool:
    """Decompresses every entry and checks CRCs. Returns False for damaged archives."""
    try:
        with py7zr.SevenZipFile(archive_path, mode="r") as z:
            bad_member = z.testzip()
        if bad_member is not None:
            logger.error(f"Archive {archive_path} has a damaged member: {bad_member}")
            return False
        return True
    except Exception as e:
        logger.error(f"Archive integrity verification failed for {archive_path}: {e}")
        return False


def check_available_disk_space(target_path: Path, required_bytes: int, safety_margin_mb: int = 50) -> bool:
    """Verifies that the target filesystem has sufficient free capacity."""
    try:
        dir_to_check = target_path if target_path.is_dir() else target_path.parent
        while not dir_to_check.exists() and dir_to_check != dir_to_check.parent:
            dir_to_check = dir_to_check.parent
        usage = shutil.disk_usage(dir_to_check)
        min_required = required_bytes + (safety_margin_mb * 1024 * 1024)
        if usage.free < min_required:
            logger.error(
                f"Insufficient disk space in {dir_to_check}. Free: {usage.free // (1024 * 1024)} MB, "
                f"Required: {min_required // (1024 * 1024)} MB"
            )
            return False
        return True
    except OSError as e:
        logger.warning(f"Could not verify disk usage on {target_path}: {e}")
        return True


# --------------------------------------------------------------------------- versions


def _version_path(archive_path: Path, index: int) -> Path:
    suffix = ".bak" if index == 1 else f".bak.{index}"
    return archive_path.with_name(f"{archive_path.name}{suffix}")


def is_version_file(path: PathLike) -> bool:
    """True for rotated archive versions: ``*.7z.bak`` and ``*.7z.bak.N``."""
    name = Path(path).name.lower()
    if name.endswith(".7z.bak"):
        return True
    head, _sep, tail = name.rpartition(".")
    return tail.isdigit() and head.endswith(".7z.bak")


SYNC_CONFLICT_MARKER = ".sync-conflict-"


def is_sync_conflict_copy(path: PathLike) -> bool:
    """True for Syncthing conflict copies such as ``Game.sync-conflict-20260101-120000-ABCDEFG.7z``.

    Syncthing creates them when two devices changed the same archive before syncing. They are
    never treated as backups: the user has to decide which version to keep.
    """
    return SYNC_CONFLICT_MARKER in Path(path).name.lower()


def primary_archive_for_version(path: PathLike) -> Path:
    """Returns the primary ``.7z`` archive that a version file belongs to."""
    p = Path(path)
    name = p.name
    marker = name.lower().rfind(".7z.bak")
    return p.with_name(name[: marker + 3]) if marker >= 0 else p


def list_versions(archive_path: PathLike) -> List[Path]:
    """Existing previous versions of an archive, newest first."""
    archive = Path(archive_path)
    return [p for i in range(1, BACKUP_VERSIONS_TO_KEEP + 1) if (p := _version_path(archive, i)).exists()]


def rotate_versions(archive_path: PathLike, keep: int = BACKUP_VERSIONS_TO_KEEP) -> Optional[Path]:
    """Copies the current archive to ``.bak`` after shifting older versions down.

    The primary archive is copied, never moved, so it exists at every moment.
    """
    archive = Path(archive_path)
    if not archive.exists() or keep < 1:
        return None
    oldest = _version_path(archive, keep)
    if oldest.exists():
        oldest.unlink()
    for index in range(keep - 1, 0, -1):
        current = _version_path(archive, index)
        if current.exists():
            os.replace(current, _version_path(archive, index + 1))
    newest = _version_path(archive, 1)
    staging = staging_file_for(newest)
    try:
        shutil.copy2(archive, staging)
        install_file(staging, newest)
    finally:
        staging.unlink(missing_ok=True)
    return newest


# --------------------------------------------------------------------------- reading


class _DiskWriter(Py7zIO):
    """Streams one archive member to a file in the staging directory."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh = open(path, "w+b")

    def write(self, s: Union[bytes, bytearray]) -> int:
        return self._fh.write(s)

    def read(self, size: Optional[int] = None) -> bytes:
        return self._fh.read() if size is None else self._fh.read(size)

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._fh.seek(offset, whence)

    def flush(self) -> None:
        self._fh.flush()

    def size(self) -> int:
        return os.fstat(self._fh.fileno()).st_size

    def seekable(self) -> bool:
        return True

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.close()


class _DigestWriter(Py7zIO):
    """Hashes one archive member as it is decompressed, without storing it.

    ``keep`` also keeps the bytes (only for the small registry export).
    """

    def __init__(self, keep: bool = False) -> None:
        self._hasher = hashlib.blake2b(digest_size=32)
        self._size = 0
        self._data: Optional[bytearray] = bytearray() if keep else None

    def write(self, s: Union[bytes, bytearray]) -> int:
        self._hasher.update(s)
        self._size += len(s)
        if self._data is not None:
            self._data += s
        return len(s)

    def read(self, size: Optional[int] = None) -> bytes:
        return bytes(self._data or b"")

    def seek(self, offset: int, whence: int = 0) -> int:
        return 0

    def flush(self) -> None:
        pass

    def size(self) -> int:
        return self._size

    @property
    def digest(self) -> FileDigest:
        return self._size, self._hasher.digest()

    def text(self) -> str:
        return bytes(self._data or b"").decode("utf-8", errors="replace")


_W = TypeVar("_W", bound=Py7zIO)


class _CollectingFactory(WriterFactory, Generic[_W]):
    """Creates one writer per member and remembers it by member name.

    py7zr decompresses independent 7z folders (e.g. blocks appended by old versions) in
    parallel threads, so ``create`` must be thread-safe.
    """

    def __init__(self, make: Callable[[str], _W]) -> None:
        self.products: Dict[str, _W] = {}
        self._make = make
        self._lock = threading.Lock()

    def create(self, filename: str) -> Py7zIO:
        name = normalize_member_name(filename)
        with self._lock:
            writer = self._make(name)
            self.products[name] = writer
        return writer


def _latest_members(members: List[Tuple[str, int]], products: Dict[str, _W]) -> Dict[str, Optional[_W]]:
    """Maps member names to the writer of their newest copy (``None``: empty member).

    py7zr renames repeated members deterministically (``name``, ``name_0``, ``name_1``…
    in archive order), so the last occurrence of ``name`` repeated ``k`` times is
    ``name_{k-2}``. Empty members may never get a writer.
    """
    seen: Dict[str, int] = {}
    latest: Dict[str, Optional[_W]] = {}
    for name, size in members:
        occurrence = seen.get(name, 0)
        seen[name] = occurrence + 1
        out_name = name if occurrence == 0 else f"{name}_{occurrence - 1}"
        writer = products.get(normalize_member_name(out_name))
        if writer is None and size != 0:
            raise OSError(f"Member {name!r} was not decompressed")
        latest[normalize_member_name(name)] = writer
    return latest


def _list_members(z: py7zr.SevenZipFile) -> List[Tuple[str, int]]:
    return [(info.filename, int(info.uncompressed or 0)) for info in z.list() if not info.is_directory]


@contextmanager
def read_archive(archive_path: PathLike) -> Iterator[ArchiveContents]:
    """Decompresses an archive into a temporary directory (CRC-checked)."""
    with tempfile.TemporaryDirectory(prefix="nosteam2steam-read-", dir=staging_root()) as tmp:
        root = Path(tmp)
        counter = itertools.count()
        factory = _CollectingFactory(lambda _name: _DiskWriter(root / f"{next(counter):06d}.part"))
        try:
            with py7zr.SevenZipFile(archive_path, mode="r") as z:
                members = _list_members(z)
                z.extractall(factory=factory)
        finally:
            for writer in factory.products.values():
                writer.close()

        files: Dict[str, Path] = {}
        for index, (name, latest) in enumerate(_latest_members(members, factory.products).items()):
            if latest is None:
                empty = root / f"empty_{index:06d}.part"
                empty.touch()
                files[name] = empty
            else:
                files[name] = latest.path
        registry_path = files.pop(ARCHIVE_REGISTRY_NAME, None)
        metadata_path = files.pop(ARCHIVE_METADATA_NAME, None)
        contents = ArchiveContents(
            root=root,
            files=files,
            registry_text=registry_path.read_text(encoding="utf-8", errors="replace") if registry_path else None,
            metadata_xml=metadata_path.read_bytes() if metadata_path else None,
        )
        yield contents


def read_manifest_xml(archive_path: PathLike) -> Optional[bytes]:
    """Returns the raw GBM manifest stored in an archive, extracting only that member."""
    try:
        with tempfile.TemporaryDirectory(prefix="nosteam2steam-meta-", dir=staging_root()) as tmp:
            with py7zr.SevenZipFile(archive_path, mode="r") as z:
                z.extract(path=tmp, targets=[ARCHIVE_METADATA_NAME])
            manifest = Path(tmp) / ARCHIVE_METADATA_NAME
            return manifest.read_bytes() if manifest.is_file() else None
    except Exception as e:
        logger.debug(f"Could not read manifest of {archive_path}: {e}")
        return None


def hash_archive_contents(archive_path: PathLike, spec: SaveSpec) -> Optional[str]:
    """Content hash of the save set stored in an archive (comparable to local hashes).

    Members are hashed while they are decompressed (and CRC-checked); nothing is
    written to disk.
    """
    factory = _CollectingFactory(lambda name: _DigestWriter(keep=name.startswith(ARCHIVE_REGISTRY_NAME)))
    with py7zr.SevenZipFile(archive_path, mode="r") as z:
        members = _list_members(z)
        z.extractall(factory=factory)

    latest = _latest_members(members, factory.products)
    registry_writer = latest.pop(ARCHIVE_REGISTRY_NAME, None)
    latest.pop(ARCHIVE_METADATA_NAME, None)
    digests = {name: writer.digest if writer else EMPTY_FILE_DIGEST for name, writer in latest.items()}
    entries = _select_save_entries(digests, spec)
    registry = registry_writer.text() if spec.is_registry and registry_writer else None
    return combine_content_hash(entries.items(), registry)


# --------------------------------------------------------------------------- writing


def xml_for_archive(metadata: Dict[str, object], existing_xml: Optional[bytes] = None) -> bytes:
    """Builds the GBM manifest for a new archive version.

    The game configuration of an archive written by GBM is preserved as is and only its
    backup header is refreshed. Manifests written by this tool are kept importable by GBM
    (see :mod:`nosteam2steam.backup.gbm_compat`); new ones are built from ``metadata``.
    """
    from nosteam2steam.backup import gbm_compat

    root: Optional[ET.Element] = None
    if existing_xml:
        try:
            root = ET.fromstring(existing_xml)
        except ET.ParseError:
            root = None

    if root is None:
        root = build_gbm_xml_root(dict(metadata))
        gbm_compat.make_gbm_native(root, metadata)
    elif gbm_compat.written_by_this_tool(root, LAYOUT_ELEMENT):
        gbm_compat.make_gbm_native(root, metadata)

    backup_data = root.find("BackupData")
    if backup_data is None:
        backup_data = ET.SubElement(root, "BackupData")

    def _set(tag: str, value: str) -> None:
        element = backup_data.find(tag)
        if element is None:
            element = ET.SubElement(backup_data, tag)
        element.text = value

    _set("ManifestID", str(uuid.uuid4()))
    _set("DateUpdated", str(int(time.time())))
    _set("UpdatedBy", gbm_compat.device_name())
    _set(LAYOUT_ELEMENT, LAYOUT_VERSION)
    gbm_compat.update_backup_header(backup_data, root.find("GameData"))
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")


def build_archive(
    spec: SaveSpec,
    archive_path: PathLike,
    xml_bytes: bytes,
    *,
    rotate: bool = True,
    only: Optional[Collection[str]] = None,
) -> BuildResult:
    """Writes the local save set into ``archive_path`` atomically.

    ``only`` restricts the archive to those relative paths (partial snapshots).
    Raises :class:`NothingToArchiveError` when there is nothing to save and ``OSError``
    on I/O problems. The previous archive is never modified on failure.
    """
    archive = Path(archive_path)
    files = spec.resolve_local()
    if only is not None:
        wanted = set(only)
        files = [f for f in files if f.rel in wanted]
        missing = wanted - {f.rel for f in files}
        if missing:
            # A partial snapshot that silently left a file out would let a restore
            # overwrite it unprotected.
            raise OSError(f"{len(missing)} requested file(s) are not part of the save set: {sorted(missing)[:3]}")
    registry_text = spec.export_registry() if spec.is_registry else None
    if not files and not registry_text:
        raise NothingToArchiveError(f"No save files found in {spec.base}")

    local_hash = compute_content_hash([(f.rel, f.path) for f in files], registry_text)
    required = sum(f.path.stat().st_size for f in files)
    if not check_available_disk_space(archive.parent, required_bytes=required):
        raise OSError(f"Insufficient free storage in {archive.parent} for {archive.name}")

    archive.parent.mkdir(parents=True, exist_ok=True)
    temp_archive = staging_file_for(archive)
    try:
        with py7zr.SevenZipFile(temp_archive, mode="w", filters=ARCHIVE_FILTERS) as z:
            # The manifest goes first: reading it then stops at the start of the solid
            # block instead of decompressing the whole save.
            z.writestr(xml_bytes, ARCHIVE_METADATA_NAME)
            if registry_text:
                z.writestr(registry_text, ARCHIVE_REGISTRY_NAME)
            for save_file in files:
                z.write(save_file.path, arcname=save_file.rel)

        # Decompressing the staged archive verifies every CRC and yields its real content hash.
        archive_hash = hash_archive_contents(temp_archive, spec)
        if archive_hash is None:
            raise OSError(f"Staged archive for {archive.name} is empty after verification")

        if rotate:
            rotate_versions(archive)
        install_file(temp_archive, archive)
    finally:
        temp_archive.unlink(missing_ok=True)

    logger.info(f"Archive written: {archive} ({len(files)} file(s))")
    return BuildResult(archive_path=archive, local_hash=local_hash, archive_hash=archive_hash, file_count=len(files))


# --------------------------------------------------------------------------- restoring


def _copy_atomic(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged = destination.with_name(f".{destination.name}.n2s_tmp_{uuid.uuid4().hex[:8]}")
    try:
        shutil.copyfile(source, staged)
        with open(staged, "rb") as handle:
            os.fsync(handle.fileno())
        os.replace(staged, destination)
    finally:
        staged.unlink(missing_ok=True)


def _local_has_content(spec: SaveSpec) -> bool:
    if spec.is_registry:
        return bool(spec.export_registry())
    return bool(spec.resolve_local())


def _same_content(source: Path, target: Path) -> bool:
    try:
        return target.is_file() and filecmp.cmp(source, target, shallow=False)
    except OSError:
        return False


def _files_to_remove(spec: SaveSpec, entries: Dict[str, Path], mirror: bool, remove: Iterable[str]) -> Dict[str, Path]:
    """Local files of the save set that the restore deletes."""
    removals: Dict[str, Path] = {}
    if mirror:
        removals.update({f.rel: f.path for f in spec.resolve_local() if f.rel not in entries})
    for rel in remove:
        path = spec.local_path_for(rel)
        if rel not in entries and path.is_file():
            removals[rel] = path
    return removals


def _protect_local_save(
    spec: SaveSpec, game_name: str, overwritten: List[str], removals: Dict[str, Path], created: List[str]
) -> Tuple[bool, Optional[Path]]:
    """Snapshots what a restore is about to overwrite or delete.

    Folder and pattern saves keep only those files (plus the list of files the restore
    creates, so a rollback can remove them); single-file and registry saves keep
    everything. Returns ``(ok, snapshot_path)``; nothing to protect is ``(True, None)``.
    """
    from nosteam2steam.backup.snapshots import create_snapshot

    if spec.kind in (KIND_FOLDER, KIND_PATTERN):
        protect = set(overwritten) | set(removals)
        if not protect:
            return True, None
        path = create_snapshot(spec, game_name, only=protect, created=created)
    else:
        if not _local_has_content(spec):
            return True, None
        path = create_snapshot(spec, game_name)
    return path is not None, path


def restore_archive(
    archive_path: PathLike,
    spec: SaveSpec,
    *,
    game_name: str = "",
    take_snapshot: bool = True,
    mirror: Optional[bool] = None,
    remove: Iterable[str] = (),
) -> RestoreResult:
    """Restores an archive over the local save described by ``spec``.

    1. Decompress and CRC-check the archive in a staging directory.
    2. Work out which local files differ from the archive and which ones go away:
       with ``mirror`` (default for archives written by this tool) local files of the
       save set missing from the archive, plus any path listed in ``remove``.
    3. Snapshot the local files about to be overwritten or deleted.
    4. Write the differing files atomically and delete the ones that go away; identical
       files are left untouched.
    5. Merge the registry section for registry saves.
    """
    archive = Path(archive_path)
    try:
        with read_archive(archive) as contents:
            entries = contents.save_entries(spec)
            registry_text = contents.registry_text
            archive_hash = compute_content_hash(entries.items(), registry_text if spec.is_registry else None)
            if not entries and not registry_text:
                msg = f"Archive {archive.name} contains no files for {spec.base}"
                logger.error(msg)
                return RestoreResult(success=False, error=msg)

            if mirror is None:
                mirror = spec.kind in (KIND_FOLDER, KIND_PATTERN) and contents.layout_version == LAYOUT_VERSION
            writes = {rel: src for rel, src in entries.items() if not _same_content(src, spec.local_path_for(rel))}
            overwritten = [rel for rel in writes if spec.local_path_for(rel).exists()]
            created = [rel for rel in writes if not spec.local_path_for(rel).exists()]
            removals = _files_to_remove(spec, entries, mirror, remove)

            snapshot_path: Optional[Path] = None
            if take_snapshot:
                ok, snapshot_path = _protect_local_save(spec, game_name or archive.stem, overwritten, removals, created)
                if not ok:
                    msg = f"Could not snapshot local save before restoring {archive.name}; restore aborted"
                    logger.error(msg)
                    return RestoreResult(success=False, error=msg)

            for rel, source in writes.items():
                _copy_atomic(source, spec.local_path_for(rel))
            for path in removals.values():
                try:
                    path.unlink()
                    logger.info(f"Removed {path} (not present in restored backup)")
                except OSError as e:
                    logger.warning(f"Could not remove stale save file {path}: {e}")
            if entries:
                logger.debug(f"Restored {len(writes)} of {len(entries)} file(s), removed {len(removals)}")

            if registry_text:
                from nosteam2steam.backup.registry import merge_proton_registry_section

                # Registry saves target their prefix; other archives carrying a registry
                # export merge it into the prefix that contains the save folder.
                pfx_dir = spec.base if spec.is_registry else _find_prefix_root(spec.base)
                if pfx_dir is not None:
                    hive = spec.registry_hive if spec.is_registry else "user"
                    if not merge_proton_registry_section(pfx_dir, registry_text, hive=hive):
                        return RestoreResult(
                            success=False,
                            snapshot_path=snapshot_path,
                            restored_files=len(writes),
                            error="Registry merge failed",
                        )
    except Exception as e:
        msg = f"Error restoring {archive}: {e}"
        logger.error(msg)
        return RestoreResult(success=False, error=msg)

    return RestoreResult(
        success=True,
        local_hash=hash_local_save(spec),
        archive_hash=archive_hash,
        snapshot_path=snapshot_path,
        restored_files=len(writes),
    )


def _find_prefix_root(path: Path) -> Optional[Path]:
    for candidate in (path, *path.parents):
        if (candidate / "user.reg").exists() or candidate.name == "pfx":
            return candidate
    return None


def extract_archive(file_path_7z: PathLike, destination_path: PathLike, is_folder: bool = True) -> bool:
    """Restores an archive into ``destination_path`` using the manifest stored in it."""
    metadata = load_metadata_from_7z(file_path_7z) or {}
    spec = SaveSpec.from_metadata(
        destination_path,
        folder_save=is_folder,
        file_type=str(metadata.get("FileType", "")),
        exclude_list=str(metadata.get("ExcludeList", "")),
        original_path=str(metadata.get("original_path", "")),
    )
    return restore_archive(file_path_7z, spec, game_name=str(metadata.get("game_name", ""))).success


def archive_summary(archive_path: PathLike) -> Tuple[int, int]:
    """Returns ``(member_count, total_uncompressed_bytes)`` without extracting."""
    with py7zr.SevenZipFile(archive_path, mode="r") as z:
        infos = [i for i in z.list() if not i.is_directory]
    return len(infos), sum(int(i.uncompressed or 0) for i in infos)
