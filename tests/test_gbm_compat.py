"""GBM compatibility of the manifests written into archives.

The type contract mirrors GBM's XmlSerializer classes (GBM/Classes/XML Serialize
Classes/Backup.vb, Game.vb, Tag.vb, ConfigLink.vb and BackupMetadata.vb).
"""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid
import xml.etree.ElementTree as ET

import py7zr

from nosteam2steam.backup.archive import build_archive, xml_for_archive
from nosteam2steam.backup.gbm_compat import SOURCE_ELEMENT, gbm_save_fields
from nosteam2steam.backup.metadata import load_metadata_from_7z
from nosteam2steam.backup.saveset import SaveSpec
import tests.conftest  # noqa: F401

BOOL = "bool"
INT = "int"
STR = "str"
BACKUP_TYPES = {
    "ManifestID": STR,
    "DateUpdated": INT,
    "UpdatedBy": STR,
    "IsDifferentialParent": BOOL,
    "DifferentialParent": STR,
}
GAME_TYPES = {
    "ID": STR,
    "Name": STR,
    "ProcessName": STR,
    "Parameter": STR,
    "Path": STR,
    "FolderSave": BOOL,
    "AppendTimeStamp": BOOL,
    "BackupLimit": INT,
    "FileType": STR,
    "ExcludeList": STR,
    "MonitorOnly": BOOL,
    "Comments": STR,
    "IsRegEx": BOOL,
    "RecurseSubFolders": BOOL,
    "OS": "os",
    "UseWindowTitle": BOOL,
    "Differential": BOOL,
    "DiffInterval": INT,
}

OFFICIAL_XML = """<?xml version="1.0" encoding="utf-8"?>
<gbm Exported="1793437912" TotalConfigurations="2" AppVer="145">
  <Game>
    <ID>a3a2dcd9-6677-4a06-8723-f6098e35fdaa</ID>
    <Name>Space Haven</Name>
    <ProcessName>spacehaven</ProcessName>
    <Parameter />
    <Path>savegames</Path>
    <FolderSave>true</FolderSave>
    <AppendTimeStamp>false</AppendTimeStamp>
    <BackupLimit>0</BackupLimit>
    <FileType />
    <ExcludeList />
    <MonitorOnly>false</MonitorOnly>
    <Comments />
    <IsRegEx>false</IsRegEx>
    <RecurseSubFolders>true</RecurseSubFolders>
    <OS>1</OS>
    <UseWindowTitle>false</UseWindowTitle>
    <Differential>false</Differential>
    <DiffInterval>0</DiffInterval>
    <Tags><Tag><Name>GOG</Name></Tag><Tag><Name>Official</Name></Tag></Tags>
    <ConfigLinks />
  </Game>
  <Game>
    <ID>11111111-2222-3333-4444-555555555555</ID>
    <Name>Regex Game</Name>
    <ProcessName>^game(64)?$</ProcessName>
    <Parameter>-launcher</Parameter>
    <Path>%APPDATA%\\Regex Game</Path>
    <FolderSave>false</FolderSave>
    <AppendTimeStamp>true</AppendTimeStamp>
    <BackupLimit>3</BackupLimit>
    <FileType>*.sav</FileType>
    <ExcludeList>*.log</ExcludeList>
    <MonitorOnly>false</MonitorOnly>
    <Comments>Saves are per profile</Comments>
    <IsRegEx>true</IsRegEx>
    <RecurseSubFolders>false</RecurseSubFolders>
    <OS>1</OS>
    <UseWindowTitle>false</UseWindowTitle>
    <Differential>true</Differential>
    <DiffInterval>5</DiffInterval>
    <Tags><Tag><Name>Steam</Name></Tag></Tags>
    <ConfigLinks><ConfigLink><ID>99999999-2222-3333-4444-555555555555</ID></ConfigLink></ConfigLinks>
  </Game>
</gbm>
"""


def legacy_xml(path: str, name: str = "Space Haven", game_id: str = "386dc4c4-085e-5c82-a73d-3bd234f304d1") -> bytes:
    """A manifest as written by NoSteam2Steam <= 2.0.1 (Ludusavi path, GBM_PYTHON_TOOL)."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<GBM_Backup xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" AppVer="141">
  <BackupData><ManifestID>5a8270d4-d16d-45cf-baff-168f8a177900</ManifestID><DateUpdated>1793620923</DateUpdated>
    <UpdatedBy>GBM_PYTHON_TOOL</UpdatedBy><IsDifferentialParent>false</IsDifferentialParent><DifferentialParent /></BackupData>
  <GameData><ID>{game_id}</ID><Name>{name}</Name><ProcessName>spacehaven</ProcessName><Parameter />
    <Path>{path.replace("<", "&lt;").replace(">", "&gt;")}</Path><FolderSave>true</FolderSave><AppendTimeStamp>false</AppendTimeStamp>
    <BackupLimit>0</BackupLimit><FileType /><ExcludeList /><MonitorOnly>false</MonitorOnly><Comments />
    <IsRegEx>false</IsRegEx><RecurseSubFolders>true</RecurseSubFolders><OS>1</OS><UseWindowTitle>false</UseWindowTitle>
    <Differential>false</Differential><DiffInterval>0</DiffInterval><Tags><Tag><Name>Ludusavi</Name></Tag></Tags>
    <ConfigLinks /></GameData>
</GBM_Backup>""".encode()


def xml_of(element) -> bytes:
    assert element is not None
    return ET.tostring(element)


class GbmTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        official = self.tmp / "GBM_Official.xml"
        official.write_text(OFFICIAL_XML, encoding="utf-8")
        patcher = patch("nosteam2steam.backup.gbm_compat._official_list_path", return_value=official)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def assert_importable_by_gbm(self, xml: bytes) -> ET.Element:
        """Values XmlSerializer accepts for GBM's BackupMetadata classes."""
        root = ET.fromstring(xml)
        self.assertEqual(root.tag, "GBM_Backup")
        self.assertGreater(int(root.get("AppVer", "0")), 128)  # older metadata loses its header
        sections = {"BackupData": BACKUP_TYPES, "GameData": GAME_TYPES}
        for section, types in sections.items():
            element = root.find(section)
            self.assertIsNotNone(element, section)
            assert element is not None
            for name, kind in types.items():
                child = element.find(name)
                self.assertIsNotNone(child, f"{section}/{name}")
                value = (child.text if child is not None else None) or ""
                if kind == BOOL:
                    self.assertIn(value, ("true", "false"), f"{section}/{name}={value!r}")
                elif kind == INT:
                    int(value)
                elif kind == "os":
                    self.assertIn(value, ("1", "2"))
        uuid.UUID(root.findtext("BackupData/ManifestID") or "")
        for tag in root.findall("GameData/Tags/Tag"):
            self.assertTrue(tag.findtext("Name"))
        for link in root.findall("GameData/ConfigLinks/ConfigLink"):
            self.assertTrue(link.findtext("ID"))
        return root


class TestPathConversion(GbmTestCase):
    def test_ludusavi_paths_become_gbm_paths(self):
        cases = {
            "<winAppData>/Game": "%APPDATA%\\Game",
            "<winLocalAppData>/Game/Saved": "%LOCALAPPDATA%\\Game\\Saved",
            "<winLocalAppDataLow>/Studio/Game": "%USERPROFILE%\\AppData\\LocalLow\\Studio\\Game",
            "<home>/Saved Games/Game": "%USERPROFILE%\\Saved Games\\Game",
            "<winDocuments>/My Games/Game": "%USERDOCUMENTS%\\My Games\\Game",
            "<winPublic>/Documents/Game": "%COMMONDOCUMENTS%\\Game",
            "<winProgramData>/Game": "%PROGRAMDATA%\\Game",
            "<root>/userdata/<storeUserId>/123/remote": "%Steam%\\userdata\\%SteamID3%\\123\\remote",
            # Absolute Ludusavi paths (GBM has no user-name or Windows-folder variable):
            "C:/Users/<osUserName>/Documents/My Games/Game": "%USERPROFILE%\\Documents\\My Games\\Game",
            "<winDir>/Game": "C:\\Windows\\Game",
            "<winAppData>/Game/<storeUserId>": "%APPDATA%\\Game",
            # Already converted by older versions:
            "%APPDATA%/Game": "%APPDATA%\\Game",
            "%USERPROFILE%\\AppData\\LocalLow/Studio": "%USERPROFILE%\\AppData\\LocalLow\\Studio",
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(gbm_save_fields(path, is_folder=True), (expected, True, ""))

    def test_base_is_relative_to_the_executable_folder(self):
        at_root = gbm_save_fields("<base>/savegames", is_folder=True, exe_path="/g/Space Haven/spacehaven.exe")
        self.assertEqual(at_root, ("savegames", True, ""))
        in_bin = gbm_save_fields(
            "<base>/savegames", is_folder=True, exe_path="/g/Foo/bin/x64/foo.exe", install_dir="Foo"
        )
        self.assertEqual(in_bin, ("..\\..\\savegames", True, ""))
        self.assertEqual(gbm_save_fields("<base>/savegames", is_folder=True), ("savegames", True, ""))

    def test_single_files_become_folder_plus_file_type(self):
        self.assertEqual(
            gbm_save_fields("<winAppData>/Game/profile.sav", is_folder=False),
            ("%APPDATA%\\Game", False, "profile.sav"),
        )

    def test_linux_paths(self):
        self.assertEqual(
            gbm_save_fields("<xdgData>/game/saves", is_folder=True, os_code="2"),
            ("${XDG_DATA_HOME}/game/saves", True, ""),
        )


class TestManifests(GbmTestCase):
    def test_new_ludusavi_manifest_is_importable_and_keeps_our_path(self):
        metadata = {
            "config_id": "0b7c7a1c-1d5a-5c55-9d6d-2a3f3f3f3f3f",
            "game_name": "Unknown Game",
            "process_name": "unknown",
            "meta_path": "<winAppData>/Unknown Game/slot.sav",
            "is_folder": False,
            "os_code": 1,
            "tags": ["Ludusavi"],
        }
        root = self.assert_importable_by_gbm(xml_for_archive(metadata))
        self.assertEqual(root.findtext("GameData/Path"), "%APPDATA%\\Unknown Game")
        self.assertEqual(root.findtext("GameData/FileType"), "slot.sav")
        self.assertEqual(root.findtext("GameData/FolderSave"), "false")
        self.assertEqual(root.findtext(f"BackupData/{SOURCE_ELEMENT}/Path"), "<winAppData>/Unknown Game/slot.sav")

    def test_official_configuration_is_copied_verbatim(self):
        metadata = {
            "config_id": "11111111-2222-3333-4444-555555555555",
            "game_name": "Regex Game",
            "process_name": "^game(64)?$",
            "meta_path": "%APPDATA%\\Regex Game",
            "is_folder": False,
            "FileType": "*.sav",
            "ExcludeList": "*.log",
            "os_code": 1,
        }
        root = self.assert_importable_by_gbm(xml_for_archive(metadata))
        official = ET.fromstring(OFFICIAL_XML).findall("Game")[1]
        for child in official:
            self.assertEqual(
                xml_of(root.find(f"GameData/{child.tag}")), ET.tostring(child), child.tag
            )
        self.assertIsNone(root.find(f"BackupData/{SOURCE_ELEMENT}"))
        # A full archive of a differential game is a differential parent for GBM.
        self.assertEqual(root.findtext("BackupData/IsDifferentialParent"), "true")

    def test_legacy_manifest_adopts_the_matching_official_configuration(self):
        xml = xml_for_archive({"exe_path": "/g/Space Haven/spacehaven.exe"}, legacy_xml("<base>/savegames"))
        root = self.assert_importable_by_gbm(xml)
        self.assertEqual(root.findtext("GameData/ID"), "a3a2dcd9-6677-4a06-8723-f6098e35fdaa")
        self.assertEqual(root.findtext("GameData/Path"), "savegames")
        self.assertEqual(root.findtext(f"BackupData/{SOURCE_ELEMENT}/Path"), "<base>/savegames")
        self.assertNotEqual(root.findtext("BackupData/ManifestID"), "5a8270d4-d16d-45cf-baff-168f8a177900")

        again = ET.fromstring(xml_for_archive({}, xml))
        self.assertEqual(xml_of(again.find("GameData")), xml_of(root.find("GameData")))

    def test_different_save_fields_never_adopt_an_official_configuration(self):
        xml = xml_for_archive({}, legacy_xml("<winAppData>/Space Haven"))
        root = self.assert_importable_by_gbm(xml)
        self.assertEqual(root.findtext("GameData/ID"), "386dc4c4-085e-5c82-a73d-3bd234f304d1")
        self.assertEqual(root.findtext("GameData/Path"), "%APPDATA%\\Space Haven")

    def test_archives_written_by_gbm_keep_their_game_configuration(self):
        gbm_written = legacy_xml("%APPDATA%/Custom place").replace(b"GBM_PYTHON_TOOL", b"WINDOWS-PC")
        before = ET.fromstring(gbm_written).find("GameData")
        root = ET.fromstring(xml_for_archive({}, gbm_written))
        self.assertEqual(xml_of(root.find("GameData")), xml_of(before))
        self.assertIsNone(root.find(f"BackupData/{SOURCE_ELEMENT}"))

    def test_this_tool_keeps_resolving_its_own_path(self):
        save = self.tmp / "save"
        save.mkdir()
        (save / "slot.sav").write_bytes(b"x")
        archive = self.tmp / "Space Haven.7z"
        xml = xml_for_archive({"exe_path": "/g/Space Haven/spacehaven.exe"}, legacy_xml("<base>/savegames"))
        build_archive(SaveSpec.from_metadata(save), archive, xml)

        metadata = load_metadata_from_7z(archive)
        assert metadata is not None
        self.assertEqual(metadata["original_path"], "<base>/savegames")
        self.assertEqual(metadata["folder_save"], "true")
        with py7zr.SevenZipFile(archive) as z:
            self.assertEqual(z.getnames()[0], "_gbm_backup_metadata.xml")


if __name__ == "__main__":
    unittest.main()
