"""Unit tests for user state database management, stage separation, and debug export."""

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from nosteam2steam.user_state import UserStateDatabase


class TestUserState(unittest.TestCase):
    def test_schema_and_crud(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = os.path.join(tmp_dir, "test_user_state.sqlite3")
            db = UserStateDatabase(db_path=db_path, auto_migrate=False)

            # Stage 1: Installed games (detected locally)
            sample_games = {
                "Hades": {
                    "name": "Hades",
                    "exe_path": "/games/Hades/Hades.exe",
                    "user_selected": True,
                    "gbm_config": {"original_name": "Hades"},
                    "files": {"<winAppData>/Hades": {}},
                }
            }
            db.save_installed_games(sample_games)
            loaded_games = db.get_installed_games()
            self.assertIn("Hades", loaded_games)
            self.assertEqual(loaded_games["Hades"]["name"], "Hades")
            assert loaded_games["Hades"]["gbm_config"] is not None
            self.assertEqual(loaded_games["Hades"]["gbm_config"]["original_name"], "Hades")
            self.assertTrue(loaded_games["Hades"]["user_selected"])
            self.assertFalse(loaded_games["Hades"]["is_steam_linked"])

            # Verify stage gate: Stage 2 (steam_shortcuts) is currently empty
            shortcuts = db.get_steam_shortcuts()
            self.assertEqual(len(shortcuts), 0)

            # Stage 2: Link to Steam shortcuts
            sample_shortcuts = {
                "Hades": {
                    "app_id_long": 123456789,
                    "app_id_short": "123456",
                    "shortcut_id": 987654321,
                    "exe_path": "/games/Hades/Hades.exe",
                    "install_dir": "Hades",
                    "steam_app_id": "1145360",
                    "files": {"<winAppData>/Hades": {}},
                    "gbm_config": {"original_name": "Hades"},
                }
            }
            db.save_steam_shortcuts(sample_shortcuts)
            loaded_shortcuts = db.get_steam_shortcuts()
            self.assertIn("Hades", loaded_shortcuts)
            self.assertEqual(loaded_shortcuts["Hades"]["app_id_short"], "123456")

            # Check installed_games row now has is_steam_linked = True
            loaded_games_after = db.get_installed_games()
            self.assertTrue(loaded_games_after["Hades"]["is_steam_linked"])
            self.assertEqual(loaded_games_after["Hades"]["app_id_short"], "123456")

            # Re-saving installed games preserves steam linking information
            sample_games["Hades"]["rating"] = 9.5
            db.save_installed_games(sample_games)
            reloaded_games = db.get_installed_games()
            self.assertEqual(reloaded_games["Hades"]["rating"], 9.5)
            self.assertTrue(reloaded_games["Hades"]["is_steam_linked"])
            self.assertEqual(reloaded_games["Hades"]["app_id_short"], "123456")
            self.assertEqual(len(db.get_steam_shortcuts()), 1)

            # Unmatched candidates
            candidates = [{"exe_path": "/games/Unknown/game.exe", "folder_name": "Unknown"}]
            db.save_unmatched_candidates(candidates)
            self.assertEqual(len(db.get_unmatched_candidates()), 1)
            db.purge_unmatched_candidate("/games/Unknown/game.exe")
            self.assertEqual(len(db.get_unmatched_candidates()), 0)

            # Sync audit records
            records = {"Hades": {"/backups/Hades.7z": {"last_sync": "2026-10-31", "hash_local": "abc"}}}
            db.save_sync_records(records)
            loaded_records = db.get_sync_records()
            self.assertIn("Hades", loaded_records)
            self.assertEqual(loaded_records["Hades"]["/backups/Hades.7z"]["hash_local"], "abc")

            # Clearing methods
            db.clear_saves_data()
            self.assertEqual(len(db.get_sync_records()), 0)
            db.clear_game_data()
            self.assertEqual(len(db.get_installed_games()), 0)
            self.assertEqual(len(db.get_steam_shortcuts()), 0)
            db.close()

    def test_legacy_auto_migration(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            games_json = tmp_path / "games.json"
            games_json.write_text(json.dumps({
                "Celeste": {
                    "name": "Celeste",
                    "exe_path": "/games/Celeste/Celeste.exe",
                    "user_selected": False,
                }
            }), encoding="utf-8")

            shortcuts_json = tmp_path / "steam_id_mapping.json"
            shortcuts_json.write_text(json.dumps({
                "Celeste": {
                    "app_id_long": 111,
                    "app_id_short": "222",
                    "shortcut_id": 333,
                    "exe_path": "/games/Celeste/Celeste.exe",
                    "install_dir": "Celeste",
                }
            }), encoding="utf-8")

            db_path = str(tmp_path / "user_state.sqlite3")
            with patch("nosteam2steam.user_state.DEFAULT_GAMES_INFO_PATH", str(games_json)), \
                 patch("nosteam2steam.user_state.STEAM_ID_MAPPING_FILE", str(shortcuts_json)):
                db = UserStateDatabase(db_path=db_path, auto_migrate=True)
                games = db.get_installed_games()
                shortcuts = db.get_steam_shortcuts()
                self.assertIn("Celeste", games)
                self.assertIn("Celeste", shortcuts)
                self.assertEqual(shortcuts["Celeste"]["app_id_short"], "222")
                self.assertTrue(games["Celeste"]["is_steam_linked"])
                db.close()

    def test_legacy_table_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = os.path.join(tmp_dir, "legacy_user_state.sqlite3")
            conn = sqlite3.connect(db_path)
            conn.execute("""
                CREATE TABLE installed_games (
                    folder TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    exe_path TEXT NOT NULL,
                    slug TEXT,
                    source TEXT,
                    released TEXT,
                    background_image TEXT,
                    rating REAL,
                    metacritic INTEGER,
                    banner_url TEXT,
                    icon_url TEXT,
                    coverart TEXT,
                    user_selected INTEGER DEFAULT 0,
                    platforms_json TEXT,
                    providers_json TEXT,
                    files_json TEXT,
                    gbm_config_json TEXT
                )
            """)
            conn.execute("""
                CREATE TABLE steam_shortcuts (
                    game_name TEXT PRIMARY KEY,
                    app_id_long INTEGER,
                    app_id_short TEXT,
                    shortcut_id INTEGER,
                    exe_path TEXT,
                    install_dir TEXT,
                    steam_app_id TEXT,
                    files_json TEXT,
                    gbm_config_json TEXT
                )
            """)
            conn.execute("INSERT INTO installed_games (folder, name, exe_path) VALUES ('Portal', 'Portal', '/games/portal.exe')")
            conn.execute("INSERT INTO steam_shortcuts VALUES ('Portal', 999, '888', 777, '/games/portal.exe', 'Portal', '400', '{}', NULL)")
            conn.commit()
            conn.close()

            # Now open with UserStateDatabase
            db = UserStateDatabase(db_path=db_path, auto_migrate=False)
            shortcuts = db.get_steam_shortcuts()
            self.assertIn("Portal", shortcuts)
            self.assertEqual(shortcuts["Portal"]["app_id_short"], "888")
            games = db.get_installed_games()
            self.assertTrue(games["Portal"]["is_steam_linked"])

            # Verify steam_shortcuts table was dropped
            cur = db.get_connection().cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='steam_shortcuts'")
            self.assertIsNone(cur.fetchone())
            db.close()

    def test_independent_table_migration_and_non_clobber(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            db_path = str(tmp_path / "user_state.sqlite3")
            db = UserStateDatabase(db_path=db_path, auto_migrate=False)

            # Pre-populate a linked game in SQLite
            db.save_installed_games({
                "Hades": {
                    "name": "Hades",
                    "exe_path": "/games/Hades/Hades.exe",
                    "is_steam_linked": True,
                    "app_id_short": "999888",
                }
            })

            # Create legacy JSON files
            games_json = tmp_path / "games.json"
            games_json.write_text(json.dumps({
                "Hades": {
                    "name": "Hades",
                    "exe_path": "/games/Hades/Hades.exe",
                    "rating": 10.0,
                },
                "Celeste": {
                    "name": "Celeste",
                    "exe_path": "/games/Celeste/Celeste.exe",
                },
            }), encoding="utf-8")

            inv_json = tmp_path / "games_backups_inventory.json"
            inv_json.write_text(json.dumps({
                "Hades": [{"path": "/backups/hades.7z", "date": "2026-10-31"}]
            }), encoding="utf-8")

            sync_json = tmp_path / "sync_record.json"
            sync_json.write_text(json.dumps({
                "Hades": {"/backups/hades.7z": {"hash": "abc12345"}}
            }), encoding="utf-8")

            with patch("nosteam2steam.user_state.DEFAULT_GAMES_INFO_PATH", str(games_json)), \
                 patch("nosteam2steam.user_state.INVENTORY_FILE", str(inv_json)), \
                 patch("nosteam2steam.user_state.SYNC_RECORD_FILE", str(sync_json)):
                db.run_legacy_auto_migrations()

            # Verify existing linked game was preserved (not clobbered by INSERT OR IGNORE)
            games = db.get_installed_games()
            self.assertIn("Hades", games)
            self.assertTrue(games["Hades"]["is_steam_linked"])
            self.assertEqual(games["Hades"]["app_id_short"], "999888")

            # Verify backup inventory was independently migrated
            inventory = db.get_backup_inventory()
            self.assertIn("Hades", inventory)
            self.assertEqual(inventory["Hades"][0]["path"], "/backups/hades.7z")

            # Verify sync audit records were independently migrated
            records = db.get_sync_records()
            self.assertIn("Hades", records)
            self.assertEqual(records["Hades"]["/backups/hades.7z"]["hash"], "abc12345")
            db.close()

    def test_legacy_dir_sync(self):
        from nosteam2steam.config import _sync_legacy_dir_files

        with tempfile.TemporaryDirectory() as tmp_legacy, tempfile.TemporaryDirectory() as tmp_xdg:
            legacy_path = Path(tmp_legacy)
            xdg_path = Path(tmp_xdg)

            (legacy_path / "sync_folders.txt").write_text("/home/user/Games\n", encoding="utf-8")
            (legacy_path / "games.json").write_text("{}", encoding="utf-8")
            (legacy_path / "language.txt").write_text("es\n", encoding="utf-8")

            (xdg_path / "language.txt").write_text("en\n", encoding="utf-8")

            _sync_legacy_dir_files(legacy_path, xdg_path)

            self.assertTrue((xdg_path / "sync_folders.txt").exists())
            self.assertTrue((xdg_path / "games.json").exists())
            self.assertEqual((xdg_path / "language.txt").read_text(encoding="utf-8").strip(), "en")

    def test_cli_migrate(self):
        import argparse

        from nosteam2steam.app import _run_cli_commands

        args = argparse.Namespace(
            sync=False,
            add_games=False,
            sync_saves=False,
            clean_config=False,
            install_desktop=False,
            uninstall_desktop=False,
            migrate=True,
        )
        with patch("nosteam2steam.user_state.UserStateDatabase.run_legacy_auto_migrations") as mock_migrate:
            handled = _run_cli_commands(args)
            self.assertTrue(handled)
            self.assertGreaterEqual(mock_migrate.call_count, 1)

    def test_game_id_history_tracking(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = os.path.join(tmp_dir, "test_history.sqlite3")
            db = UserStateDatabase(db_path=db_path, auto_migrate=False)

            # Record initial association
            db.record_id_association("/games/Celeste", "steam_short", "1001", context_signature="/games/Celeste/Celeste.exe")
            db.record_id_association("/games/Celeste", "steam_store", "504230")

            all_known = db.get_all_known_ids("/games/Celeste", "steam_short")
            self.assertIn("1001", all_known)
            self.assertEqual(db.get_historical_ids("/games/Celeste", "steam_short", include_active=False), [])

            # Simulate shortcut AppID change
            db.record_id_association("/games/Celeste", "steam_short", "1002", context_signature="/games/Celeste/Celeste.exe")

            # Active should be 1002, historical inactive should be 1001
            hist_inactive = db.get_historical_ids("/games/Celeste", "steam_short", include_active=False)
            self.assertEqual(hist_inactive, ["1001"])

            all_ids = db.get_all_known_ids("/games/Celeste", "steam_short")
            self.assertEqual(set(all_ids), {"1001", "1002"})

            # Resolve folder by historical ID
            found_folder = db.find_game_by_historical_id("steam_short", "1001")
            self.assertEqual(found_folder, "/games/Celeste")

            found_store = db.find_game_by_historical_id("steam_store", "504230")
            self.assertEqual(found_store, "/games/Celeste")

            # Purge history
            db.clear_id_history()
            self.assertEqual(db.get_all_known_ids("/games/Celeste"), [])
            db.close()

    def test_shortcut_evolution_preserves_history(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = os.path.join(tmp_dir, "test_evolution.sqlite3")
            db = UserStateDatabase(db_path=db_path, auto_migrate=False)

            # First shortcut generation
            db.save_steam_shortcuts({
                "Hades": {
                    "app_id_short": "333444",
                    "app_id_long": 12345,
                    "shortcut_id": 987,
                    "steam_app_id": "1145360",
                    "install_dir": "Hades",
                    "exe_path": "/games/Hades/Hades.exe",
                }
            })

            # Verify active association
            all_known = db.get_all_known_ids("Hades", "steam_short")
            self.assertIn("333444", all_known)
            self.assertEqual(db.get_historical_ids("Hades", "steam_short", include_active=False), [])

            # Second shortcut generation with changed AppID (e.g. CRC change or updated path)
            db.save_steam_shortcuts({
                "Hades": {
                    "app_id_short": "555666",
                    "app_id_long": 67890,
                    "shortcut_id": 988,
                    "steam_app_id": "1145360",
                    "install_dir": "Hades",
                    "exe_path": "/games/Hades/Hades_updated.exe",
                }
            })

            # Check that previous AppID is preserved as historical
            historical = db.get_historical_ids("Hades", "steam_short", include_active=False)
            self.assertIn("333444", historical)
            self.assertNotIn("555666", historical)

            all_known = db.get_all_known_ids("Hades", "steam_short")
            self.assertEqual(set(all_known), {"333444", "555666"})
            db.close()


if __name__ == "__main__":
    unittest.main()


class TestOneShotLegacyImport(unittest.TestCase):
    def test_legacy_json_is_imported_once_and_not_resurrected(self):
        import json
        from unittest.mock import patch

        from nosteam2steam.user_state import UserStateDatabase

        with tempfile.TemporaryDirectory() as tmp_dir:
            games_json = Path(tmp_dir) / "games.json"
            games_json.write_text(json.dumps({"Hades": {"name": "Hades", "exe_path": "/g/Hades.exe"}}), encoding="utf-8")
            db_path = str(Path(tmp_dir) / "state.sqlite3")
            with patch("nosteam2steam.user_state.DEFAULT_GAMES_INFO_PATH", str(games_json)):
                db = UserStateDatabase(db_path)
                self.assertIn("Hades", db.get_installed_games())
                db.clear_game_data()
                db.close()

                reopened = UserStateDatabase(db_path)
                self.assertEqual(reopened.get_installed_games(), {}, "cleared data must stay cleared")
                reopened.close()


class TestDataDirMigration(unittest.TestCase):
    def test_legacy_dir_is_migrated_once(self):
        from unittest.mock import patch

        from nosteam2steam import config

        with tempfile.TemporaryDirectory() as tmp_home:
            legacy = Path(tmp_home) / "noSteam2Steam_Data"
            legacy.mkdir()
            (legacy / "sync_folders.txt").write_text("/games\n", encoding="utf-8")
            xdg = Path(tmp_home) / "xdg"
            with patch.dict(os.environ, {"XDG_DATA_HOME": str(xdg)}), patch("pathlib.Path.home", return_value=Path(tmp_home)):
                self.assertEqual(config.get_nosteam2steam_dir(), xdg / "noSteam2Steam")
                migrated = config.migrate_legacy_data_dir()
                assert migrated is not None
                self.assertEqual(migrated, xdg / "noSteam2Steam")
                self.assertTrue((migrated / "sync_folders.txt").exists())

                (migrated / "sync_folders.txt").unlink()
                self.assertIsNone(config.migrate_legacy_data_dir(), "migration runs only once")
                self.assertFalse((migrated / "sync_folders.txt").exists())

    def test_importing_config_has_no_side_effects(self):
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as tmp_home:
            env = {**os.environ, "HOME": tmp_home, "XDG_DATA_HOME": os.path.join(tmp_home, "data")}
            src = str(Path(__file__).resolve().parents[1] / "src")
            env["PYTHONPATH"] = src
            code = "import logging, nosteam2steam.config as c; print(len(logging.getLogger().handlers))"
            out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(out.stdout.strip(), "0", "importing config must not configure logging")
            self.assertFalse(os.path.exists(os.path.join(tmp_home, "data", "noSteam2Steam")), "nor create directories")
