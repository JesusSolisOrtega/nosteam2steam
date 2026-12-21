"""Game Backup Monitor (GBM) XML metadata serialization and deserialization."""

import logging
from pathlib import Path
import tempfile
import time
from typing import Any, Dict, Optional, Union
import uuid
import xml.etree.ElementTree as ET

import py7zr

logger = logging.getLogger(__name__)


def indent_xml(elem: ET.Element, level: int = 0) -> None:
    """Pretty prints XML ElementTree hierarchy."""
    indent_str = "  " * level
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = f"\n{indent_str}  "
        if not elem.tail or not elem.tail.strip():
            elem.tail = f"\n{indent_str}"
        for child in elem:
            indent_xml(child, level + 1)
        if not elem.tail or not elem.tail.strip():
            elem.tail = f"\n{indent_str}"
    elif level and (not elem.tail or not elem.tail.strip()):
        elem.tail = f"\n{indent_str}"


_indent_xml = indent_xml


def build_gbm_xml_root(metadata: Dict[str, Any]) -> ET.Element:
    """Constructs the XML ElementTree hierarchy for Game Backup Monitor manifest."""
    root = ET.Element("GBM_Backup")
    root.set("xmlns:xsd", "http://www.w3.org/2001/XMLSchema")
    root.set("xmlns:xsi", "http://www.w3.org/2001/XMLSchema-instance")
    root.set("AppVer", "141")

    backup_data = ET.SubElement(root, "BackupData")
    ET.SubElement(backup_data, "ManifestID").text = str(uuid.uuid4())
    ET.SubElement(backup_data, "DateUpdated").text = str(int(time.time()))
    ET.SubElement(backup_data, "UpdatedBy").text = "GBM_PYTHON_TOOL"
    ET.SubElement(backup_data, "IsDifferentialParent").text = "false"
    ET.SubElement(backup_data, "DifferentialParent")

    game_data = ET.SubElement(root, "GameData")
    fields = {
        "ID": metadata["config_id"],
        "Name": metadata["game_name"],
        "ProcessName": metadata["process_name"],
        "Parameter": "",
        "Path": metadata["meta_path"],
        "FolderSave": "true" if metadata["is_folder"] else "false",
        "AppendTimeStamp": "false",
        "BackupLimit": "0",
        "FileType": metadata.get("FileType", "") or "",
        "ExcludeList": metadata.get("ExcludeList", "") or "",
        "MonitorOnly": "false",
        "Comments": "",
        "IsRegEx": "false",
        "RecurseSubFolders": "true",
        "OS": str(metadata["os_code"]),
        "UseWindowTitle": "false",
        "Differential": "false",
        "DiffInterval": "0",
    }

    for tag, value in fields.items():
        elem = ET.SubElement(game_data, tag)
        if str(value):
            elem.text = str(value)

    if "tags" in metadata and metadata["tags"]:
        tags_elem = ET.SubElement(game_data, "Tags")
        for tag in metadata["tags"]:
            tag_elem = ET.SubElement(tags_elem, "Tag")
            ET.SubElement(tag_elem, "Name").text = tag

    ET.SubElement(game_data, "ConfigLinks")
    indent_xml(root)
    return root


_build_gbm_xml_root = build_gbm_xml_root


def load_metadata_from_7z(file_path_7z: Union[Path, str]) -> Optional[Dict[str, Any]]:
    """
    Extracts and parses _gbm_backup_metadata.xml from a .7z archive.
    """
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            with py7zr.SevenZipFile(file_path_7z, mode="r") as file_7z:
                file_7z.extract(path=tmp_dir, targets=["_gbm_backup_metadata.xml"])

            meta_file = Path(tmp_dir) / "_gbm_backup_metadata.xml"
            if not meta_file.exists():
                return None

            with open(meta_file, "r", encoding="utf-8") as file_xml:
                tree = ET.parse(file_xml)
                root = tree.getroot()

                game_name = root.findtext(".//GameData/Name")
                # An empty <Path /> is valid in GBM: the save lives in the executable's folder.
                original_path = root.findtext(".//GameData/Path")
                if not game_name or original_path is None:
                    logger.info("Error: Metadata file does not contain required information.")
                    return None

                metadata = {
                    "game_name": game_name,
                    "original_path": original_path,
                    "folder_save": root.findtext(".//GameData/FolderSave") or "true",
                    "process_name": root.findtext(".//GameData/ProcessName") or "",
                    "config_id": root.findtext(".//GameData/ID") or "",
                    "FileType": root.findtext(".//GameData/FileType") or "",
                    "ExcludeList": root.findtext(".//GameData/ExcludeList") or "",
                    "os_code": root.findtext(".//GameData/OS") or "",
                }
                # GameData holds what GBM uses; the exact path this tool resolves, when it
                # differs, is kept beside it.
                from nosteam2steam.backup.gbm_compat import source_fields

                source = source_fields(root)
                if source is not None:
                    metadata.update(
                        {
                            "original_path": source["Path"],
                            "folder_save": source["FolderSave"] or "true",
                            "FileType": source["FileType"],
                            "ExcludeList": source["ExcludeList"],
                        }
                    )
                return metadata
    except Exception as e:
        logger.info(f"Error reading metadata file: {e}")
        return None

