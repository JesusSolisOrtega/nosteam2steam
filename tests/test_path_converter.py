"""Unit tests for path conversion from Windows/PCGW to Linux/Proton."""

from pathlib import Path
import unittest

from nosteam2steam.backup.path_converter import (
    PathConverter,
    transform_path_from_windows_to_proton,
)
import tests.conftest  # noqa: F401


class TestPathConverter(unittest.TestCase):
    def test_is_windows_game(self):
        self.assertTrue(PathConverter._is_windows_game({"exe_path": "/Games/Game/start.exe"}))
        self.assertTrue(PathConverter._is_windows_game({"exe_path": "/Games/Game/run.BAT"}))
        self.assertFalse(PathConverter._is_windows_game({"exe_path": "/Games/Game/start.sh"}))
        self.assertFalse(PathConverter._is_windows_game({}))

    def test_should_process_path_tags(self):
        # Save tag should be accepted
        self.assertTrue(PathConverter._should_process_path({}, ["save"]))
        # Config-only tag should be filtered out
        self.assertFalse(PathConverter._should_process_path({}, ["config"]))
        # Combined config + save tag should be accepted
        self.assertTrue(PathConverter._should_process_path({}, ["config", "save"]))

    def test_paths_for_another_os_are_skipped_for_windows_games_even_without_tags(self):
        windows_game = {"exe_path": "/Games/Game/game.exe"}
        linux_only = {"when": [{"os": "linux"}]}
        self.assertFalse(PathConverter._should_process_path(linux_only, [], windows_game))
        self.assertFalse(PathConverter._should_process_path(linux_only, ["save"], windows_game))
        self.assertTrue(PathConverter._should_process_path({"when": [{"os": "windows"}]}, [], windows_game))
        self.assertTrue(PathConverter._should_process_path({"when": [{"store": "steam"}]}, [], windows_game))
        self.assertTrue(PathConverter._should_process_path(linux_only, [], {"exe_path": "/Games/Game/game.sh"}))

    def test_store_app_id_is_replaced_only_as_a_whole_folder_name(self):
        game_data = {"app_id_short": "3000000000", "steam_app_id": "220"}
        result = transform_path_from_windows_to_proton("%APPDATA%\\Game2200\\220\\save", game_data)
        self.assertTrue(str(result).endswith("users/steamuser/AppData/Roaming/Game2200/3000000000/save"), result)

    def test_transform_path_win_app_data(self):
        game_data = {"app_id_short": "292030"}
        result = transform_path_from_windows_to_proton("<winAppData>/CDProjektRed/Witcher3", game_data)

        self.assertIn("292030", str(result))
        self.assertIn("users/steamuser/AppData/Roaming", str(result))
        self.assertIn("CDProjektRed/Witcher3", str(result))

    def test_transform_path_win_documents(self):
        game_data = {"app_id_short": "1086940"}
        result = transform_path_from_windows_to_proton("<winDocuments>/Larian Studios/Baldur's Gate 3", game_data)

        self.assertIn("1086940", str(result))
        self.assertIn("users/steamuser/Documents", str(result))

    def test_transform_path_base_fallback(self):
        game_data = {"app_id_short": "550", "exe_path": "/Games/Portal/portal.exe", "install_dir": "Portal"}
        result = transform_path_from_windows_to_proton("<base>/save", game_data)

        self.assertEqual(str(result), "/Games/Portal/save")

    def test_base_is_the_game_folder_also_for_a_key_with_a_suffix(self):
        """A folder name found in two sync folders is keyed "<folder> (<sync folder>)", a
        second game added by hand from one folder "<folder> (<title>)": <base> and <game>
        are still that folder, not the executable's folder or the key."""
        exe = "/run/media/deck/SD/Games/Iratus/bin/x64/Iratus.exe"
        for key in ("Iratus (/run/media/deck/SD/Games)", "Iratus (Iratus: Lord of the Dead)", "Iratus"):
            with self.subTest(key=key):
                game_data = {"app_id_short": "550", "exe_path": exe, "install_dir": key}
                self.assertEqual(
                    str(transform_path_from_windows_to_proton("<base>/save", game_data)),
                    "/run/media/deck/SD/Games/Iratus/save",
                )
                self.assertEqual(
                    str(PathConverter.expand_path("<home>/.config/<game>", game_data, system="linux")[0]["physical_path"]),
                    str(Path.home() / ".config" / "Iratus"),
                )
        # A folder whose own name ends in parentheses is found by its exact name first.
        self.assertEqual(
            str(PathConverter._resolve_base_path("/Games/Doom (2016)/bin/DOOMx64.exe", "Doom (2016)")), "/Games/Doom (2016)"
        )
        self.assertEqual(str(PathConverter._resolve_base_path("/Games/Other/game.exe", "Doom (2016)")), "/Games/Other")

    def test_transform_path_root_expansion(self):
        from nosteam2steam.steam.environment import STEAM_ROOT
        game_data = {"app_id_short": "550"}
        result = transform_path_from_windows_to_proton("<root>/userdata/12345/remote", game_data)

        self.assertTrue(str(result).startswith(str(STEAM_ROOT)))
        self.assertNotIn("compatdata", str(result))

    def test_search_paths_case_insensitive(self):
        from pathlib import Path
        import tempfile

        with tempfile.TemporaryDirectory() as tmp_dir:
            # Create a path with different casing on disk: lowercase "my games" and "game"
            pfx = Path(tmp_dir) / "12345" / "pfx" / "drive_c"
            save_dir = pfx / "users" / "steamuser" / "Documents" / "my games" / "indiegame"
            save_dir.mkdir(parents=True)
            save_file = save_dir / "slot1.sav"
            save_file.write_bytes(b"savedata")

            game_data = {
                "app_id_short": "12345",
                "files": {
                    "<winDocuments>/My Games/IndieGame/slot1.sav": {"tags": ["save"]}
                }
            }

            from unittest.mock import patch
            with patch("nosteam2steam.backup.path_converter.STEAM_COMPATDATA_DIR", Path(tmp_dir)):
                results = PathConverter.search_paths("<winDocuments>/My Games/IndieGame/slot1.sav", game_data)
                self.assertEqual(len(results), 1)
                self.assertEqual(results[0]["path"].resolve(), save_file.resolve())


class TestLudusaviPrefixPaths(unittest.TestCase):
    """Ludusavi placeholders and absolute paths as they appear in the manifest."""

    def _found(self, manifest_path, relative_on_disk):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "12345" / "pfx" / "drive_c" / relative_on_disk / "slot.sav"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"save")
            game = {"app_id_short": "12345", "files": {manifest_path: {"tags": ["save"]}}}
            with patch("nosteam2steam.backup.path_converter.STEAM_COMPATDATA_DIR", Path(tmp_dir)):
                found = [r["path"].resolve() for r in PathConverter.search_paths(manifest_path, game)]
            return target.resolve() in found

    def test_program_data_is_drive_c_program_data(self):
        self.assertTrue(self._found("<winProgramData>/Studio/Game/slot.sav", "ProgramData/Studio/Game"))

    def test_absolute_paths_with_the_os_user_name(self):
        self.assertTrue(self._found(
            "C:/Users/<osUserName>/Documents/My Games/Game/slot.sav", "users/steamuser/Documents/My Games/Game"
        ))

    def test_drive_letter_paths_are_windows_only(self):
        self.assertEqual(PathConverter._determine_target_systems("C:/Program Files/Game"), ["windows"])

    def test_absolute_program_files_paths(self):
        self.assertTrue(self._found("C:/Program Files (x86)/Game/slot.sav", "Program Files (x86)/Game"))


class TestGbmPathResolution(unittest.TestCase):
    GAME = {"app_id_short": "3000000001", "exe_path": "/games/Foo/bin/foo.exe", "install_dir": "Foo"}

    def resolve(self, path, game=None):
        from pathlib import Path

        return Path(transform_path_from_windows_to_proton(path, self.GAME if game is None else game))

    def test_relative_paths_are_relative_to_the_executable_folder_as_in_gbm(self):
        from pathlib import Path

        self.assertEqual(self.resolve("save"), Path("/games/Foo/bin/save"))
        self.assertEqual(self.resolve("..\\save"), Path("/games/Foo/save"))
        self.assertEqual(self.resolve("Saves\\Slot 1"), Path("/games/Foo/bin/Saves/Slot 1"))
        self.assertEqual(self.resolve(""), Path("/games/Foo/bin"))

    def test_variables_and_drive_letters_resolve_inside_the_prefix(self):
        appdata = self.resolve("%APPDATA%\\Foo")
        self.assertEqual(appdata.parts[-5:], ("users", "steamuser", "AppData", "Roaming", "Foo"))
        self.assertEqual(self.resolve("C:\\Games\\Foo").parts[-3:], ("drive_c", "Games", "Foo"))
        self.assertEqual(self.resolve("%PROGRAMDATA%\\Steam\\Zuma").parts[-4:], ("drive_c", "ProgramData", "Steam", "Zuma"))

    def test_unresolvable_paths_raise_instead_of_pointing_at_the_working_directory(self):
        for path, game in [
            ("save", {}),
            ("", {}),
            ("%APPDATA%\\Foo", {}),
            ("<base>/save", {"app_id_short": "1"}),
        ]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.resolve(path, game)

    def test_gbm_relative_detection(self):
        from nosteam2steam.backup.path_converter import is_gbm_relative_path

        for path in ("", "save", "..\\save", "data/save"):
            self.assertTrue(is_gbm_relative_path(path), path)
        for path in ("%APPDATA%\\X", "<base>/x", "C:\\X", "/home/x", "~/x", "HKEY_CURRENT_USER\\X", "$XDG_DATA_HOME/x"):
            self.assertFalse(is_gbm_relative_path(path), path)


class TestGbmEmptyPathMetadata(unittest.TestCase):
    def test_empty_path_is_valid_metadata(self):
        from pathlib import Path
        import tempfile

        import py7zr

        from nosteam2steam.backup.metadata import load_metadata_from_7z

        xml = (
            b'<?xml version="1.0" encoding="UTF-8"?><GBM_Backup AppVer="146"><BackupData /><GameData>'
            b"<ID>x</ID><Name>Foo</Name><Path /><FolderSave>false</FolderSave><FileType>*.sav</FileType>"
            b"</GameData></GBM_Backup>"
        )
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "Foo.7z"
            with py7zr.SevenZipFile(archive, "w") as z:
                z.writestr(xml, "_gbm_backup_metadata.xml")
            metadata = load_metadata_from_7z(archive)
        self.assertIsNotNone(metadata)
        assert metadata is not None
        self.assertEqual(metadata["original_path"], "")
        self.assertEqual(metadata["FileType"], "*.sav")


if __name__ == "__main__":
    unittest.main()
