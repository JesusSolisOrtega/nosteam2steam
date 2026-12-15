"""Unit tests for Steam shortcuts.vdf binary manipulation."""

import unittest
import tempfile
import os
from pathlib import Path

from nosteam2steam.steam.shortcuts import (
    load_shortcuts,
    save_shortcuts,
    reindex_shortcuts_alphabetically,
    game_exists,
    find_entry_index,
)


class TestShortcuts(unittest.TestCase):
    def setUp(self):
        self.sample_shortcuts = {
            "0": {
                "appid": -12345678,
                "appname": "Zelda",
                "Exe": '"/path/to/zelda.exe"',
                "StartDir": '"/path/to/"',
                "icon": "",
                "ShortcutPath": "",
                "LaunchOptions": "",
                "IsHidden": 0,
                "AllowDesktopConfig": 1,
                "AllowOverlay": 1,
                "OpenVR": 0,
                "Devkit": 0,
                "DevkitGameID": "",
                "DevkitOverrideAppID": 0,
                "LastPlayTime": 0,
                "FlatpakAppID": "",
                "tags": {},
            },
            "1": {
                "appid": -87654321,
                "appname": "Apex",
                "Exe": '"/path/to/apex.exe"',
                "StartDir": '"/path/to/"',
                "icon": "",
                "ShortcutPath": "",
                "LaunchOptions": "",
                "IsHidden": 0,
                "AllowDesktopConfig": 1,
                "AllowOverlay": 1,
                "OpenVR": 0,
                "Devkit": 0,
                "DevkitGameID": "",
                "DevkitOverrideAppID": 0,
                "LastPlayTime": 0,
                "FlatpakAppID": "",
                "tags": {},
            },
        }

    def test_binary_vdf_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_path = str(Path(tmp_dir) / "shortcuts.vdf")
            save_shortcuts(temp_path, self.sample_shortcuts)
            loaded = load_shortcuts(temp_path)

            self.assertEqual(len(loaded), 2)
            self.assertEqual(loaded["0"]["appname"], "Zelda")
            self.assertEqual(loaded["1"]["appname"], "Apex")

    def test_reindex_shortcuts_alphabetically(self):
        reindexed = reindex_shortcuts_alphabetically(self.sample_shortcuts)
        # Apex should be first (index "0"), Zelda second (index "1")
        self.assertEqual(reindexed["0"]["appname"], "Apex")
        self.assertEqual(reindexed["1"]["appname"], "Zelda")

    def test_find_entry_index(self):
        next_str_idx, next_int_idx = find_entry_index(self.sample_shortcuts)
        self.assertEqual(next_str_idx, "2")
        self.assertEqual(next_int_idx, 2)

    def test_game_exists(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_path = str(Path(tmp_dir) / "shortcuts.vdf")
            save_shortcuts(temp_path, self.sample_shortcuts)

            # Check existing game by Exe and AppName from file path
            self.assertTrue(game_exists(temp_path, "/path/to/zelda.exe", "Zelda"))
            # Non-existent game from file path
            self.assertFalse(game_exists(temp_path, "/path/to/other.exe", "Other"))

            # Check directly from in-memory dictionary
            self.assertTrue(game_exists(self.sample_shortcuts, "/path/to/zelda.exe", "Zelda"))
            self.assertFalse(game_exists(self.sample_shortcuts, "/path/to/other.exe", "Other"))

    def test_process_user_selected_games_trigger(self):
        from unittest.mock import patch

        from nosteam2steam.steam.shortcuts import process_user_selected_games

        with tempfile.TemporaryDirectory() as tmp_dir:
            from nosteam2steam.user_state import UserStateDatabase

            db = UserStateDatabase(str(Path(tmp_dir) / "state.sqlite3"), auto_migrate=False)
            db.save_installed_games({
                "Game1": {
                    "name": "Game 1",
                    "exe_path": "/games/game1.exe",
                    "user_selected": True,
                    "files": {},
                    # Missing gbm_config
                }
            })

            with patch("nosteam2steam.identification.identifier.add_files_to_user_selected") as mock_add:
                mock_add.return_value = {
                    "Game1": {
                        "name": "Game 1",
                        "user_selected": True,
                        "files": {},
                        "gbm_config": {"original_name": "Game 1"},
                    }
                }
                process_user_selected_games(db)
                mock_add.assert_called_once()

    def test_process_user_selected_games_user_state_db(self):
        from unittest.mock import patch

        from nosteam2steam.steam.shortcuts import _add_games_to_steam, process_user_selected_games
        from nosteam2steam.user_state import UserStateDatabase

        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = os.path.join(tmp_dir, "test_user_state.sqlite3")
            db = UserStateDatabase(db_path=db_path, auto_migrate=False)
            db.save_installed_games({
                "CustomGame": {
                    "name": "CustomGame",
                    "exe_path": "/nonexistent/custom.exe",
                    "user_selected": True,
                    "files": {},
                }
            })

            with patch("nosteam2steam.identification.identifier.add_files_to_user_selected") as mock_add, \
                 patch("nosteam2steam.steam.shortcuts.get_current_user", return_value=None):
                mock_add.return_value = {
                    "CustomGame": {
                        "name": "CustomGame",
                        "exe_path": "/nonexistent/custom.exe",
                        "user_selected": True,
                        "files": {"<winAppData>/Custom": {}},
                        "gbm_config": {"original_name": "CustomGame"},
                    }
                }
                process_user_selected_games(db)
                mock_add.assert_called_once()
                updated_games = db.get_installed_games()
                self.assertIn("<winAppData>/Custom", updated_games["CustomGame"]["files"])

                res = _add_games_to_steam(db)
                self.assertEqual(res, {"added": 0, "updated": 0, "total": 0})
            db.close()

    def test_preload_all_game_artwork(self):
        from unittest.mock import patch
        from nosteam2steam.steam.shortcuts import _preload_all_game_artwork

        games = [
            ("Game1", {"name": "Game 1", "exe_path": "/fake/game1.exe"}),
            ("Game2", {"name": "Game 2", "exe_path": "/fake/game2.exe"}),
        ]
        with patch("nosteam2steam.steam.shortcuts.save_grid_images") as mock_save:
            mock_save.return_value = {"header": "/path/header.jpg"}
            updated = _preload_all_game_artwork(games, "/fake/config")
            self.assertEqual(updated, 2)
            self.assertEqual(mock_save.call_count, 2)


if __name__ == "__main__":
    unittest.main()
