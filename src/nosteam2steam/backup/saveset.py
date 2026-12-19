"""Save-set resolution: the single definition of which files make up a game save.

Every save operation (hashing, archiving, updating and restoring) works on the same
resolved file set, so the four of them always agree on what a save contains:

* ``folder``   – every file below ``base`` (GBM ``FolderSave=true``).
* ``pattern``  – files below ``base`` matching the GBM ``FileType`` patterns.
* ``file``     – a single file, ``base / target_name``.
* ``registry`` – no files, only a Wine registry section exported to the archive.

``ExcludeList`` patterns apply to the first three kinds. Archive entries are stored
relative to ``base`` with POSIX separators.
"""

from dataclasses import dataclass, field
from fnmatch import fnmatchcase
import hashlib
import logging
import os
from pathlib import Path, PurePosixPath
import re
from typing import Iterable, List, Optional, Tuple, Union

logger = logging.getLogger(__name__)

ARCHIVE_METADATA_NAME = "_gbm_backup_metadata.xml"
ARCHIVE_REGISTRY_NAME = "_registry_backup.reg"
RESERVED_ARCHIVE_NAMES = frozenset({ARCHIVE_METADATA_NAME, ARCHIVE_REGISTRY_NAME})

KIND_FOLDER = "folder"
KIND_PATTERN = "pattern"
KIND_FILE = "file"
KIND_REGISTRY = "registry"

# Version of the content hash stored in sync records (1 = legacy archive/dir hashes).
CONTENT_HASH_FORMAT = 2

# (size, BLAKE2b digest) of one file's content.
FileDigest = Tuple[int, bytes]
EMPTY_FILE_DIGEST: FileDigest = (0, hashlib.blake2b(digest_size=32).digest())

_CHUNK = 1024 * 1024
_REG_HEADER_TS = re.compile(r"^(\[.*\])\s+\d+\s*$")


def split_patterns(value: Optional[str]) -> Tuple[str, ...]:
    """Splits a GBM ``FileType``/``ExcludeList`` value (':'-separated) into patterns."""
    if not value:
        return ()
    return tuple(p.strip() for p in str(value).split(":") if p.strip())


def is_registry_path(original_path: Optional[str]) -> bool:
    """True when a manifest path designates a Windows registry key instead of files."""
    return "<winreg" in str(original_path or "").lower()


def parse_folder_save(value: object, default: bool = True) -> bool:
    """Parses GBM ``FolderSave`` values ('true'/'false', bools, None)."""
    if value is None or value == "":
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no")
    return bool(value)


def normalize_member_name(name: str) -> str:
    """Normalizes an archive member name to a relative POSIX path."""
    cleaned = name.replace("\\", "/").lstrip("/")
    parts = [p for p in PurePosixPath(cleaned).parts if p not in ("", ".")]
    return "/".join(parts)


def _normalize_pattern(pattern: str) -> str:
    return pattern.replace("\\", "/").strip().strip("/").lower()


def _matches_include(rel_lower: str, patterns: Tuple[str, ...]) -> bool:
    name = rel_lower.rsplit("/", 1)[-1]
    for raw in patterns:
        pattern = _normalize_pattern(raw)
        if not pattern:
            continue
        if "/" in pattern:
            if fnmatchcase(rel_lower, pattern) or fnmatchcase(rel_lower, f"*/{pattern}"):
                return True
        elif fnmatchcase(name, pattern):
            return True
    return False


def _matches_exclude(rel_lower: str, patterns: Tuple[str, ...]) -> bool:
    parts = rel_lower.split("/")
    for raw in patterns:
        pattern = _normalize_pattern(raw)
        if not pattern:
            continue
        if "/" in pattern:
            if fnmatchcase(rel_lower, pattern) or fnmatchcase(rel_lower, f"{pattern}/*"):
                return True
        elif any(fnmatchcase(part, pattern) for part in parts):
            # Matches the file name or any parent folder (e.g. "Logs" excludes Logs/*).
            return True
    return False


def _case_insensitive_existing(path: Path) -> Path:
    """Returns ``path`` or an existing case-variant of it (Windows games on ext4)."""
    if path.exists():
        return path
    try:
        from nosteam2steam.identification.paths import path_exists_case_insensitive

        resolved = path_exists_case_insensitive(str(path))
        if resolved:
            return Path(resolved)
    except Exception as e:  # pragma: no cover - defensive
        logger.debug(f"Case-insensitive lookup failed for {path}: {e}")
    return path


@dataclass(frozen=True)
class SaveFile:
    """A file that belongs to a save set."""

    rel: str
    path: Path


@dataclass(frozen=True)
class SaveSpec:
    """Describes where a save lives locally and which files belong to it."""

    kind: str
    base: Path
    include: Tuple[str, ...] = ()
    exclude: Tuple[str, ...] = ()
    target_name: Optional[str] = None
    registry_key: Optional[str] = None
    original_path: str = field(default="", compare=False)

    @classmethod
    def from_metadata(
        cls,
        physical_path: Union[str, Path],
        *,
        folder_save: object = True,
        file_type: Optional[str] = "",
        exclude_list: Optional[str] = "",
        original_path: Optional[str] = "",
        pfx_dir: Optional[Union[str, Path]] = None,
    ) -> "SaveSpec":
        """Builds a spec from GBM-style metadata and the resolved local path."""
        original = str(original_path or "")
        exclude = split_patterns(exclude_list)
        if is_registry_path(original):
            base = Path(pfx_dir) if pfx_dir else Path(physical_path)
            return cls(kind=KIND_REGISTRY, base=base, registry_key=original, original_path=original)

        physical = _case_insensitive_existing(Path(physical_path))
        if parse_folder_save(folder_save):
            return cls(kind=KIND_FOLDER, base=physical, exclude=exclude, original_path=original)

        include = split_patterns(file_type)
        if include:
            base = physical.parent if physical.is_file() else physical
            return cls(kind=KIND_PATTERN, base=base, include=include, exclude=exclude, original_path=original)

        return cls(
            kind=KIND_FILE,
            base=physical.parent,
            target_name=physical.name,
            exclude=exclude,
            original_path=original,
        )

    @property
    def is_registry(self) -> bool:
        return self.kind == KIND_REGISTRY

    @property
    def registry_hive(self) -> str:
        from nosteam2steam.backup.registry import normalize_registry_key

        hive, _subkey = normalize_registry_key(self.registry_key or "")
        return hive

    def matches(self, rel: str) -> bool:
        """True if an archive-relative path belongs to this save set."""
        normalized = normalize_member_name(rel)
        if not normalized or normalized in RESERVED_ARCHIVE_NAMES or self.kind == KIND_REGISTRY:
            return False
        lower = normalized.lower()
        if self.kind == KIND_FILE:
            return "/" not in lower and lower == (self.target_name or "").lower()
        if _matches_exclude(lower, self.exclude):
            return False
        if self.kind == KIND_PATTERN:
            return _matches_include(lower, self.include)
        return True

    def local_path_for(self, rel: str) -> Path:
        """Destination of an archive entry on this device.

        Raises ``ValueError`` for names that would leave the save folder (``..``).
        """
        name = normalize_member_name(rel)
        if ".." in name.split("/"):
            raise ValueError(f"Archive member outside the save folder: {rel!r}")
        if self.kind == KIND_FILE:
            return self.base / (self.target_name or name)
        return self.base.joinpath(*name.split("/"))

    def resolve_local(self) -> List[SaveFile]:
        """Lists the local files that make up this save, sorted by relative path."""
        if self.kind == KIND_REGISTRY:
            return []
        if self.kind == KIND_FILE:
            target = _case_insensitive_existing(self.base / (self.target_name or ""))
            if target.is_file():
                return [SaveFile(rel=self.target_name or target.name, path=target)]
            return []

        base = _case_insensitive_existing(self.base)
        if not base.is_dir():
            return []

        files: List[SaveFile] = []
        for root, dirs, filenames in os.walk(base):
            dirs.sort()
            root_path = Path(root)
            for filename in sorted(filenames):
                file_path = root_path / filename
                if not file_path.is_file():
                    continue
                rel = file_path.relative_to(base).as_posix()
                if self.matches(rel):
                    files.append(SaveFile(rel=rel, path=file_path))
        return files

    def export_registry(self) -> Optional[str]:
        """Exports the registry section of a registry save from the local prefix."""
        if not self.is_registry or not self.registry_key:
            return None
        from nosteam2steam.backup.registry import export_proton_registry_section

        return export_proton_registry_section(self.base, self.registry_key)


def normalize_registry_text(text: Optional[str]) -> str:
    """Strips volatile parts of a Wine registry export (headers, timestamps) for hashing."""
    if not text:
        return ""
    lines = []
    for raw in text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith(("WINE REGISTRY", ";;", "#time=", "#arch=")):
            continue
        match = _REG_HEADER_TS.match(stripped)
        lines.append(match.group(1) if match else stripped)
    return "\n".join(lines)


def file_digest(path: Path) -> FileDigest:
    """Size and BLAKE2b digest of a file's content."""
    hasher = hashlib.blake2b(digest_size=32)
    size = 0
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(_CHUNK), b""):
            hasher.update(block)
            size += len(block)
    return size, hasher.digest()


def combine_content_hash(
    digests: Iterable[Tuple[str, FileDigest]],
    registry_text: Optional[str] = None,
) -> Optional[str]:
    """Hashes a save set from per-file digests; ``None`` when the set is empty.

    Built from one digest per file, so an archive can be hashed while it is decompressed,
    member by member and in any order, without writing its files to disk.
    """
    hasher = hashlib.blake2b(digest_size=32)
    count = 0
    for rel, (size, digest) in sorted(digests, key=lambda item: item[0]):
        hasher.update(b"F\0" + rel.encode("utf-8") + b"\0" + str(size).encode("ascii") + b"\0" + digest)
        count += 1

    registry = normalize_registry_text(registry_text)
    if registry:
        hasher.update(b"R\0" + registry.encode("utf-8"))
        count += 1

    return hasher.hexdigest() if count else None


def compute_content_hash(
    files: Iterable[Tuple[str, Path]],
    registry_text: Optional[str] = None,
) -> Optional[str]:
    """Hashes a save set by relative path and content; ``None`` when the set is empty.

    Local saves and archive contents hash the same way, so equal saves produce equal
    hashes on every device regardless of timestamps or archive layout.
    """
    return combine_content_hash(((rel, file_digest(path)) for rel, path in files), registry_text)


def hash_local_save(spec: SaveSpec) -> Optional[str]:
    """Content hash of the local save described by ``spec`` (``None`` if absent)."""
    files = [(f.rel, f.path) for f in spec.resolve_local()]
    registry = spec.export_registry() if spec.is_registry else None
    return compute_content_hash(files, registry)
