"""Unit tests for Steam shortcuts.vdf binary manipulation."""

import os
from pathlib import Path
import tempfile
import unittest

from nosteam2steam.steam.shortcuts import (
    find_entry_index,
    game_exists,
    load_shortcuts,
    reindex_shortcuts_alphabetically,
    save_shortcuts,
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
        from pathlib import Path
        import tempfile
        from unittest.mock import patch

        from nosteam2steam.steam.shortcuts import _preload_all_game_artwork

        games = [
            ("Game1", {"name": "Game 1", "exe_path": "/fake/game1.exe"}),
            ("Game2", {"name": "Game 2", "exe_path": "/fake/game2.exe"}),
        ]

        def fake_save(app_id_short, user_config_dir, *args):
            # Only Game 1 gets new artwork; Game 2 finds nothing.
            if app_id_short == games_ids[0]:
                grid = Path(user_config_dir) / "grid"
                grid.mkdir(parents=True, exist_ok=True)
                (grid / f"{app_id_short}.jpg").write_bytes(b"x")
            return {}

        from nosteam2steam.steam.ids import generate_short_app_id

        games_ids = [generate_short_app_id(d["exe_path"], d["name"]) for _, d in games]
        with tempfile.TemporaryDirectory() as tmp, patch(
            "nosteam2steam.steam.shortcuts.save_grid_images", side_effect=fake_save
        ) as mock_save:
            updated = _preload_all_game_artwork(games, tmp)
            self.assertEqual(updated, 1, "only games that received new files count as updated")
            self.assertEqual(mock_save.call_count, 2)

            # A second run downloads nothing new.
            self.assertEqual(_preload_all_game_artwork(games, tmp), 0)


if __name__ == "__main__":
    unittest.main()


class TestShortcutPruning(unittest.TestCase):
    def _write(self, path, shortcuts):
        from nosteam2steam.steam.vdf_binary import save_shortcuts

        save_shortcuts(path, shortcuts)

    def test_only_owned_stale_shortcuts_are_removed(self):
        import os
        import tempfile

        from nosteam2steam.steam.ids import generate_short_app_id, generate_shortcut_id
        from nosteam2steam.steam.shortcuts import create_shortcut_dict
        from nosteam2steam.steam.vdf_binary import get_valid_shortcuts

        with tempfile.TemporaryDirectory() as tmp:
            existing_exe = os.path.join(tmp, "present.exe")
            open(existing_exe, "wb").close()
            gone_exe = os.path.join(tmp, "gone", "game.exe")
            foreign_exe = os.path.join(tmp, "emulator", "missing.AppImage")
            unplugged_exe = "/run/media/nobody-n2s-test/UNPLUGGED/Games/game.exe"

            entries = {
                "0": create_shortcut_dict(generate_shortcut_id(existing_exe, "Present"), "Present", existing_exe),
                "1": create_shortcut_dict(generate_shortcut_id(gone_exe, "Gone"), "Gone", gone_exe),
                "2": create_shortcut_dict(generate_shortcut_id(foreign_exe, "Foreign"), "Foreign", foreign_exe),
                "3": create_shortcut_dict(generate_shortcut_id(unplugged_exe, "SD"), "SD", unplugged_exe),
            }
            path = os.path.join(tmp, "shortcuts.vdf")
            self._write(path, entries)

            owned = {
                int(generate_short_app_id(existing_exe, "Present")),
                int(generate_short_app_id(gone_exe, "Gone")),
                int(generate_short_app_id(unplugged_exe, "SD")),
            }
            valid, removed = get_valid_shortcuts(path, owned)
            names = sorted(v["appname"] for v in valid.values())
            self.assertEqual(removed, 1)
            self.assertEqual(names, ["Foreign", "Present", "SD"])

            # Without ownership information nothing is pruned.
            valid, removed = get_valid_shortcuts(path)
            self.assertEqual(removed, 0)
            self.assertEqual(len(valid), 4)

    def test_owned_shortcuts_to_installers_are_removed_unless_registered(self):
        import os
        import tempfile

        from nosteam2steam.steam.ids import generate_short_app_id, generate_shortcut_id
        from nosteam2steam.steam.shortcuts import _not_a_game_check, create_shortcut_dict
        from nosteam2steam.steam.vdf_binary import get_valid_shortcuts

        with tempfile.TemporaryDirectory() as tmp:
            exes = {}
            for name, rel in (("Old", "old/setup_old_1.0_(1).exe"), ("Manual", "manual/unins000.exe"),
                              ("Foreign", "foreign/setup_x.exe"), ("Game", "game/game.exe")):
                exes[name] = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(exes[name]))
                open(exes[name], "wb").close()
            entries = {
                str(i): create_shortcut_dict(generate_shortcut_id(exe, name), name, exe)
                for i, (name, exe) in enumerate(exes.items())
            }
            path = os.path.join(tmp, "shortcuts.vdf")
            self._write(path, entries)
            owned = {int(generate_short_app_id(exes[n], n)) for n in ("Old", "Manual", "Game")}
            registered = {"Manual": {"exe_path": exes["Manual"], "user_selected": True},
                          "Game": {"exe_path": exes["Game"]}}

            valid, removed = get_valid_shortcuts(path, owned, _not_a_game_check(registered))
            self.assertEqual(removed, 1)
            self.assertEqual(sorted(v["appname"] for v in valid.values()), ["Foreign", "Game", "Manual"])

    def test_unavailable_volume_detection(self):
        from nosteam2steam.steam.vdf_binary import is_on_unavailable_volume

        self.assertTrue(is_on_unavailable_volume("/run/media/nobody-n2s-test/CARD/Games/x.exe"))
        self.assertTrue(is_on_unavailable_volume("/mnt/n2s-missing-disk/Games/x.exe"))
        self.assertFalse(is_on_unavailable_volume("/home/nobody/Games/x.exe"))
