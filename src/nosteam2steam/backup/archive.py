"""Archive manipulation and metadata manifest handling for 7z game saves."""

import logging
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any, Dict, List, Optional
import uuid
import xml.etree.ElementTree as ET
import py7zr

from fnmatch import fnmatch
from nosteam2steam.backup.metadata import (
    _build_gbm_xml_root,
    load_metadata_from_7z,
)

logger = logging.getLogger(__name__)

__all__ = [
    "verify_archive_integrity",
    "calculate_source_size",
    "check_available_disk_space",
    "create_file_7z_gbm",
    "load_metadata_from_7z",
    "extract_archive",
    "copy_saves",
    "update_archive",
    "update_backup",
    "process_filetype",
]


def verify_archive_integrity(archive_path: Path | str) -> bool:
    """Verifies archive block headers and decompression integrity using py7zr."""
    try:
        with py7zr.SevenZipFile(archive_path, mode="r") as z:
            z.test()
        return True
    except Exception as e:
        logger.error(f"Archive integrity verification failed for {archive_path}: {e}")
        return False


def calculate_source_size(source_paths) -> int:
    """Calculates cumulative byte size of source files and directories."""
    total = 0
    for sp in source_paths:
        p = Path(sp)
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
        elif p.is_dir():
            for item in p.rglob("*"):
                if item.is_file():
                    try:
                        total += item.stat().st_size
                    except OSError:
                        pass
    return total


def check_available_disk_space(target_path: Path, required_bytes: int, safety_margin_mb: int = 50) -> bool:
    """Verifies that the target filesystem has sufficient free capacity for staging and compression."""
    try:
        dir_to_check = target_path if target_path.is_dir() else target_path.parent
        usage = shutil.disk_usage(dir_to_check)
        min_required = required_bytes + (safety_margin_mb * 1024 * 1024)
        if usage.free < min_required:
            logger.error(
                f"Insufficient disk space in {dir_to_check}. Free: {usage.free // (1024*1024)} MB, Required: {min_required // (1024*1024)} MB"
            )
            return False
        return True
    except OSError as e:
        logger.warning(f"Could not verify disk usage on {target_path}: {e}")
        return True


def _pack_sources_to_7z(
    z: py7zr.SevenZipFile, source_paths: List[Any], metadata: Dict[str, Any], temp_xml_path: Path
) -> None:
    """Writes directory trees, files, registry exports and XML metadata into staged 7z archive."""
    for source_path in source_paths:
        source_path = Path(source_path)
        if source_path.is_dir():
            for item_path in source_path.rglob("*"):
                arcname = str(item_path.relative_to(source_path))
                z.write(item_path, arcname=arcname)
        else:
            z.write(source_path, arcname=source_path.name)

    if "<winreg" in str(metadata.get("original_path", "")).lower():
        from nosteam2steam.backup.registry import export_proton_registry_section

        for sp in source_paths:
            sp_path = Path(sp)
            pfx_dir = sp_path if (sp_path / "user.reg").exists() else sp_path.parent
            exported = export_proton_registry_section(pfx_dir, str(metadata.get("original_path", "")))
            if exported:
                z.writestr(exported, arcname="_registry_backup.reg")
                break

    z.write(temp_xml_path, arcname="_gbm_backup_metadata.xml")


def create_file_7z_gbm(source_paths, metadata, target_dir, file_name):
    """
    Creates a .7z archive containing game saves and a Game Backup Monitor XML manifest.
    """
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    source_bytes = calculate_source_size(source_paths)
    if not check_available_disk_space(target_dir, required_bytes=source_bytes):
        raise OSError(f"Insufficient free storage in {target_dir} for creating backup archive")

    file_7z = target_dir / file_name
    root = _build_gbm_xml_root(metadata)
    temp_xml_path = target_dir / f".temp_gbm_meta_{uuid.uuid4().hex}.xml"
    temp_7z_file = target_dir / f".{file_name}.tmp_{uuid.uuid4().hex}"

    try:
        with open(temp_xml_path, "wb") as f:
            f.write(b'<?xml version="1.0" encoding="UTF-8"?>\n')
            ET.ElementTree(root).write(f, encoding="utf-8")

        with py7zr.SevenZipFile(temp_7z_file, "w") as z:
            _pack_sources_to_7z(z, source_paths, metadata, temp_xml_path)

        if not verify_archive_integrity(temp_7z_file):
            raise IOError(f"Archive integrity verification failed for staged file: {temp_7z_file}")

        # Preserve previous backup as .bak before replacing
        bak_file = file_7z.with_name(f"{file_7z.name}.bak")
        if file_7z.exists():
            try:
                os.replace(file_7z, bak_file)
            except OSError as e:
                logger.warning(f"Could not rotate previous backup to .bak: {e}")

        os.replace(temp_7z_file, file_7z)

    except Exception as e:
        logger.error(f"Error creating 7z file: {e}")
        if temp_7z_file.exists():
            temp_7z_file.unlink(missing_ok=True)
        if file_7z.exists():
            file_7z.unlink(missing_ok=True)
        raise
    finally:
        temp_xml_path.unlink(missing_ok=True)
        if temp_7z_file.exists():
            temp_7z_file.unlink(missing_ok=True)

    return file_7z


def _copy_folder_7z(file_path_7z, destination_path):
    try:
        destination_path = Path(destination_path)
        destination_path.mkdir(parents=True, exist_ok=True)

        with py7zr.SevenZipFile(file_path_7z, mode="r") as file_7z:
            file_7z.extractall(path=destination_path)

        metadata_path = destination_path / "_gbm_backup_metadata.xml"
        if metadata_path.exists():
            metadata_path.unlink()

        reg_file = destination_path / "_registry_backup.reg"
        if reg_file.exists():
            from nosteam2steam.backup.registry import merge_proton_registry_section

            pfx_candidate = next(
                (p for p in (destination_path, *destination_path.parents) if (p / "user.reg").exists() or p.name == "pfx"),
                None,
            )
            if pfx_candidate and (pfx_candidate / "user.reg").exists():
                merge_proton_registry_section(pfx_candidate, reg_file.read_text(encoding="utf-8", errors="replace"))
            reg_file.unlink(missing_ok=True)

        if not any(destination_path.iterdir()):
            logger.error(f"7z file {file_path_7z} is empty or contains no valid data")
            return False

        return True

    except Exception as e:
        logger.error(f"Error extracting {file_path_7z}: {str(e)}")
        dest_p = Path(destination_path)
        if dest_p.exists():
            shutil.rmtree(dest_p, ignore_errors=True)
        return False


def _copy_file_7z(file_path_7z, destination_file_path):
    try:
        dest_p = Path(destination_file_path)
        dest_p.parent.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_path = Path(tmp_dir)
            with py7zr.SevenZipFile(file_path_7z, mode="r") as file_7z:
                file_7z.extractall(path=temp_path)

            valid_files = [
                f for f in temp_path.rglob("*")
                if f.is_file() and f.name not in ("_gbm_backup_metadata.xml", "_registry_backup.reg")
            ]

            if not valid_files:
                logger.error(f"No valid files found in {file_path_7z}")
                return False

            temp_file = valid_files[0]
            shutil.copy2(str(temp_file), str(dest_p))

            reg_file = temp_path / "_registry_backup.reg"
            if reg_file.exists():
                from nosteam2steam.backup.registry import merge_proton_registry_section

                pfx_candidate = next(
                    (p for p in (dest_p, *dest_p.parents) if (p / "user.reg").exists() or p.name == "pfx"),
                    None,
                )
                if pfx_candidate and (pfx_candidate / "user.reg").exists():
                    merge_proton_registry_section(pfx_candidate, reg_file.read_text(encoding="utf-8", errors="replace"))

            return True

    except Exception as e:
        logger.error(f"Error copying file from {file_path_7z}: {str(e)}")
        return False


def extract_archive(file_path_7z, destination_path, is_folder=True):
    """
    Extracts files from a .7z backup to target destination path.
    """
    logger.info(f"Starting extraction from {file_path_7z} to {destination_path}")
    if is_folder:
        return _copy_folder_7z(file_path_7z, destination_path)
    return _copy_file_7z(file_path_7z, destination_path)


copy_saves = extract_archive


def _match_subdir_pattern(base_dir: Path, pattern: str) -> List[Path]:
    file_name, subdir = pattern.split(":", 1)
    target_candidate = base_dir / subdir.strip() / file_name.strip()
    return [target_candidate] if target_candidate.is_file() else []


def _match_path_wildcard_pattern(base_dir: Path, pattern: str) -> List[Path]:
    matching: List[Path] = []
    folder_part, file_part = pattern.replace("\\", "/").rsplit("/", 1)
    for match_dir in base_dir.glob(folder_part):
        if not match_dir.is_dir():
            continue
        for candidate_file in match_dir.glob(file_part):
            if candidate_file.is_file() and fnmatch(candidate_file.name, file_part):
                matching.append(candidate_file)
    return matching


def _match_recursive_pattern(base_dir: Path, pattern: str) -> List[Path]:
    file_name = pattern.split("/")[-1]
    matching: List[Path] = []
    for candidate_file in base_dir.rglob(pattern):
        if candidate_file.is_file() and fnmatch(candidate_file.name, file_name):
            matching.append(candidate_file)
    return matching


def _match_single_pattern(base_dir: Path, pattern: str) -> List[Path]:
    if ":" in pattern and "*" not in pattern:
        return _match_subdir_pattern(base_dir, pattern)

    has_wildcard = "*" in pattern
    has_separator = "/" in pattern or "\\" in pattern
    if has_wildcard and has_separator:
        return _match_path_wildcard_pattern(base_dir, pattern)

    return _match_recursive_pattern(base_dir, pattern)


def process_filetype(base_path: Path | str, file_type: str) -> List[Path]:
    """Finds files matching pattern definitions (e.g. 'pattern:subdir' or wildcard glob)."""
    p = Path(base_path)
    base_dir = p if p.is_dir() else p.parent

    matching_files: List[Path] = []
    patterns = [pattern.strip() for pattern in file_type.split(":") if pattern.strip()]

    for pattern in patterns:
        matching_files.extend(_match_single_pattern(base_dir, pattern))

    return list(set(matching_files))


def _stage_folder_files(source_path: Path, temp_dir: Path) -> None:
    if not source_path.exists():
        raise ValueError(f"Path not found: {source_path}")
    for file in source_path.rglob("*"):
        if file.is_file():
            relative_path = file.relative_to(source_path)
            destination_path = temp_dir / relative_path
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, destination_path)


def _stage_pattern_files(source_path: Path, temp_dir: Path, file_type: str) -> None:
    files_to_copy = process_filetype(source_path, file_type)
    if not files_to_copy:
        raise ValueError(f"No files matching: {file_type}")
    for file in files_to_copy:
        rel_base = source_path.parent if source_path.is_dir() else source_path
        relative_path = file.relative_to(rel_base)
        destination_path = temp_dir / relative_path
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, destination_path)


def _stage_files_for_update(source_path: Path, temp_dir: Path, is_folder: bool, file_type: str) -> None:
    """Copies modified source files into temporary directory structured for 7z staging."""
    from nosteam2steam.identification.paths import path_exists_case_insensitive

    if not source_path.exists():
        ci_resolved = path_exists_case_insensitive(str(source_path))
        if ci_resolved:
            source_path = Path(ci_resolved)

    if is_folder:
        _stage_folder_files(source_path, temp_dir)
    elif file_type:
        _stage_pattern_files(source_path, temp_dir, file_type)
    else:
        if not source_path.is_file():
            raise ValueError(f"File not found: {source_path}")
        shutil.copy2(source_path, temp_dir / source_path.name)


def _parse_is_folder(metadata: Optional[Dict[str, Any]]) -> bool:
    if not metadata:
        return True
    val = metadata.get("folder_save", True)
    if isinstance(val, str):
        return val.strip().lower() not in ("false", "0", "no")
    return bool(val)


def _rollback_on_update_failure(file_7z_path: Path) -> None:
    bak_file = file_7z_path.with_name(f"{file_7z_path.name}.bak")
    if bak_file.exists():
        try:
            os.replace(bak_file, file_7z_path)
            logger.info(f"Restored original archive from {bak_file.name}")
        except OSError as re_err:
            logger.error(f"Failed to restore .bak: {re_err}")


def update_archive(file_path_7z, source_path, metadata=None):
    """
    Updates an existing .7z backup archive with files from source_path.
    """
    file_7z_path = Path(file_path_7z)
    source_path = Path(source_path)

    source_bytes = calculate_source_size([source_path])
    if not check_available_disk_space(file_7z_path.parent, required_bytes=source_bytes):
        logger.error(f"Insufficient free storage to update backup archive {file_7z_path}")
        return False

    if file_7z_path.exists():
        bak_file = file_7z_path.with_name(f"{file_7z_path.name}.bak")
        try:
            shutil.copy2(file_7z_path, bak_file)
        except OSError as e:
            logger.warning(f"Could not copy backup to .bak: {e}")

    try:
        with tempfile.TemporaryDirectory() as tmp_str:
            temp_dir = Path(tmp_str)
            is_folder = _parse_is_folder(metadata)
            file_type = metadata.get("FileType", "") if metadata else ""

            _stage_files_for_update(source_path, temp_dir, is_folder, file_type)

            with py7zr.SevenZipFile(file_path_7z, mode="a") as file_7z:
                for file in temp_dir.rglob("*"):
                    if file.is_file():
                        path_7z = file.relative_to(temp_dir)
                        file_7z.write(file, str(path_7z).replace("\\", "/"))

        if not verify_archive_integrity(file_path_7z):
            logger.error(f"Archive verification failed after update for {file_path_7z}; rolling back")
            _rollback_on_update_failure(file_7z_path)
            return False

        logger.info(f"Backup updated successfully: {file_path_7z}")
        return True

    except Exception as e:
        logger.error(f"Error updating backup: {str(e)}")
        _rollback_on_update_failure(file_7z_path)
        return False


update_backup = update_archive
