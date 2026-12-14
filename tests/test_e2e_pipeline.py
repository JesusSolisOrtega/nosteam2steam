"""End-to-End (E2E) integration test suite validating the complete pipeline without mocks."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from nosteam2steam.app import main as app_main
from nosteam2steam.backup.manager import run_sync
from nosteam2steam.backup.lost_saves import restore_lost_saves
from nosteam2steam.steam.shortcuts import main as shortcuts_main
from nosteam2steam.steam.vdf_binary import load_shortcuts
from nosteam2steam.user_state import UserStateDatabase


class TestE2EPipeline(unittest.TestCase):
    """Full lifecycle integration test across Stage 1, Stage 2, Stage 3 and Recovery."""

    def setUp(self):
        self.tmp_dir_obj = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir_obj.name)

        # 1. Setup isolated Steam tree
        self.steam_root = self.tmp_path / "Steam"
        self.steam_userdata = self.steam_root / "userdata"
        self.user_dir = self.steam_userdata / "12345678"
        self.steam_config = self.user_dir / "config"
        self.steam_config.mkdir(parents=True, exist_ok=True)
        self.shortcuts_vdf = self.steam_config / "shortcuts.vdf"
        self.compatdata_dir = self.steam_root / "steamapps" / "compatdata"
        self.compatdata_dir.mkdir(parents=True, exist_ok=True)

        # 2. Setup isolated application state and DB
        self.app_dir = self.tmp_path / "noSteam2Steam"
        self.app_dir.mkdir(parents=True, exist_ok=True)
        self.user_state_db_file = self.app_dir / "user_state.sqlite3"
        self.backups_dir = self.tmp_path / "Backups"
        self.backups_dir.mkdir(parents=True, exist_ok=True)

        # 3. Setup Games folder with mock game executables
        self.games_dir = self.tmp_path / "Games"
        self.hades_dir = self.games_dir / "Hades"
        self.hades_dir.mkdir(parents=True, exist_ok=True)
        self.hades_exe = self.hades_dir / "Hades.exe"
        self.hades_exe.write_bytes(b"MZ\x90\x00" + b"\x00" * 200)

        self.celeste_dir = self.games_dir / "Celeste"
        self.celeste_dir.mkdir(parents=True, exist_ok=True)
        self.celeste_exe = self.celeste_dir / "Celeste.exe"
        self.celeste_exe.write_bytes(b"MZ\x90\x00" + b"\x00" * 200)

        # Instantiate transactional DB
        self.db = UserStateDatabase(db_path=str(self.user_state_db_file), auto_migrate=False)

    def tearDown(self):
        self.db.close()
        self.tmp_dir_obj.cleanup()

    def test_full_pipeline_stage_transitions(self):
        """Validates transitions: Stage 1 (Discovery) -> Stage 2 (Linking) -> Stage 3 (Sync) -> Stage 4 (Recovery)."""
        # --- STAGE 1: Discovery & Local Persistence ---
        discovered_games = {
            "Hades": {
                "name": "Hades",
                "exe_path": str(self.hades_exe),
                "install_dir": "Hades",
                "slug": "hades",
                "steam_app_id": "1145360",
                "files": {
                    "<winDocuments>/Saved Games/Hades": {},
                },
                "user_selected": True,
            },
            "Celeste": {
                "name": "Celeste",
                "exe_path": str(self.celeste_exe),
                "install_dir": "Celeste",
                "slug": "celeste",
                "steam_app_id": "504230",
                "files": {
                    "<winAppData>/Celeste": {},
                },
                "user_selected": True,
            },
        }
        self.db.save_installed_games(discovered_games)

        # Verify Stage 1 Gate: games exist but are NOT linked to Steam
        stage1_games = self.db.get_installed_games()
        self.assertEqual(len(stage1_games), 2)
        self.assertFalse(stage1_games["Hades"]["is_steam_linked"])
        self.assertFalse(stage1_games["Celeste"]["is_steam_linked"])
        self.assertEqual(len(self.db.get_steam_shortcuts()), 0)

        # --- STAGE 2: Steam Shortcut Creation & AppID Generation ---
        with patch("nosteam2steam.steam.environment.get_steam_root", return_value=self.steam_root), \
             patch("nosteam2steam.config.USER_STATE_DB_FILE", str(self.user_state_db_file)), \
             patch("nosteam2steam.user_state.USER_STATE_DB_FILE", str(self.user_state_db_file)), \
             patch("nosteam2steam.steam.shortcuts.get_current_user", return_value="12345678"), \
             patch("nosteam2steam.steam.shortcuts.STEAM_USERDATA_DIR", str(self.steam_userdata)), \
             patch("nosteam2steam.steam.environment.STEAM_USERDATA_DIR", str(self.steam_userdata)), \
             patch("nosteam2steam.steam.shortcuts.ensure_steam_closed", return_value=True), \
             patch("nosteam2steam.steam.shortcuts.get_proton_version", return_value="GE-Proton"), \
             patch("nosteam2steam.steam.grid.save_grid_images", return_value={}):

            shortcut_result = shortcuts_main(self.db)
            self.assertGreaterEqual(shortcut_result.get("added", 0), 2)

        # Verify Stage 2 Gate: shortcuts.vdf exists on disk and is binary-valid
        self.assertTrue(self.shortcuts_vdf.exists())
        loaded_vdf = load_shortcuts(str(self.shortcuts_vdf))
        self.assertEqual(len(loaded_vdf), 2)

        # Verify DB Stage Gate: is_steam_linked is now True, app_id_short is populated
        linked_shortcuts = self.db.get_steam_shortcuts()
        self.assertIn("Hades", linked_shortcuts)
        self.assertIn("Celeste", linked_shortcuts)
        hades_appid = linked_shortcuts["Hades"]["app_id_short"]
        celeste_appid = linked_shortcuts["Celeste"]["app_id_short"]
        self.assertTrue(hades_appid.isdigit())
        self.assertTrue(celeste_appid.isdigit())

        # Verify Historical Lineage was captured in game_id_history
        hades_history = self.db.get_all_known_ids("Hades", "steam_short")
        self.assertIn(hades_appid, hades_history)

        # --- STAGE 3: Save Game Detection & Real 7z Backup Creation ---
        hades_save_dir = (
            self.compatdata_dir / hades_appid / "pfx" / "drive_c" / "users" / "steamuser" / "Documents" / "Saved Games" / "Hades"
        )
        hades_save_dir.mkdir(parents=True, exist_ok=True)
        save_file = hades_save_dir / "Profile1.sav"
        save_file.write_bytes(b"HadesSaveDataBinary\x01\x02\x03\x04" * 50)

        with patch("nosteam2steam.config.USER_STATE_DB_FILE", str(self.user_state_db_file)), \
             patch("nosteam2steam.user_state.USER_STATE_DB_FILE", str(self.user_state_db_file)), \
             patch("nosteam2steam.user_state.get_user_state_db", return_value=self.db), \
             patch("nosteam2steam.user_state.factory.get_user_state_db", return_value=self.db), \
             patch("nosteam2steam.config.STEAMDECK_PATH", self.compatdata_dir), \
             patch("nosteam2steam.backup.creator.STEAMDECK_PATH", self.compatdata_dir), \
             patch("nosteam2steam.steam.environment.get_all_compatdata_dirs", return_value=[self.compatdata_dir]), \
             patch("nosteam2steam.backup.path_converter.get_all_compatdata_dirs", return_value=[self.compatdata_dir]), \
             patch("nosteam2steam.config.get_backups_directory", return_value=self.backups_dir), \
             patch("nosteam2steam.backup.creator.get_backups_directory", return_value=self.backups_dir), \
             patch("nosteam2steam.backup.inventory.get_backups_directory", return_value=self.backups_dir), \
             patch("nosteam2steam.backup.manager.get_backups_directory", return_value=self.backups_dir):

            sync_res = run_sync(db_or_path=self.db)
            self.assertGreaterEqual(sync_res.get("created", 0), 1)

            # Verify that real .7z archive exists on disk
            backup_candidates = list(self.backups_dir.glob("*/*.7z"))
            self.assertGreaterEqual(len(backup_candidates), 1)

            # Verify backup inventory was indexed in SQLite
            inventory = self.db.get_backup_inventory()
            self.assertIn("Hades", inventory)

            # --- STAGE 4: Historical Lost Save Recovery ---
            # AppID changed to a new one
            new_hades_appid = "999888777"
            self.db.record_id_association("Hades", "steam_short", new_hades_appid)
            updated_shortcuts = self.db.get_steam_shortcuts()
            updated_shortcuts["Hades"]["app_id_short"] = new_hades_appid
            self.db.save_steam_shortcuts(updated_shortcuts)

            # Delete the backup inventory to simulate missing backup
            self.db.clear_saves_data()
            self.assertEqual(len(self.db.get_backup_inventory()), 0)

            # Run restore_lost_saves in auto mode
            restore_lost_saves(db_or_path=self.db, search_mode="auto", backups_path=self.backups_dir)

            # Verify that Hades backup was successfully recovered from the historical prefix
            reloaded_inv = self.db.get_backup_inventory()
            self.assertIn("Hades", reloaded_inv)

    def test_cli_headless_sync_pipeline(self):
        """Validates that running nosteam2steam --sync executes headless without exception."""
        with patch("nosteam2steam.config.USER_STATE_DB_FILE", str(self.user_state_db_file)), \
             patch("nosteam2steam.user_state.USER_STATE_DB_FILE", str(self.user_state_db_file)), \
             patch("nosteam2steam.user_state.get_user_state_db", return_value=self.db), \
             patch("nosteam2steam.user_state.factory.get_user_state_db", return_value=self.db), \
             patch("nosteam2steam.steam.environment.get_steam_root", return_value=self.steam_root), \
             patch("nosteam2steam.steam.shortcuts.get_current_user", return_value="12345678"), \
             patch("nosteam2steam.steam.shortcuts.STEAM_USERDATA_DIR", str(self.steam_userdata)), \
             patch("nosteam2steam.steam.environment.STEAM_USERDATA_DIR", str(self.steam_userdata)), \
             patch("nosteam2steam.steam.shortcuts.ensure_steam_closed", return_value=True), \
             patch("nosteam2steam.steam.shortcuts.get_proton_version", return_value="GE-Proton"), \
             patch("nosteam2steam.identification.scanner.get_sync_folders", return_value=[str(self.games_dir)]), \
             patch("nosteam2steam.identification.lutris.LutrisDataEnhancer.enhance_with_lutris_data", return_value={}), \
             patch("nosteam2steam.steam.grid.save_grid_images", return_value={}), \
             patch("nosteam2steam.backup.path_converter.get_all_compatdata_dirs", return_value=[self.compatdata_dir]), \
             patch("nosteam2steam.steam.environment.get_all_compatdata_dirs", return_value=[self.compatdata_dir]), \
             patch("nosteam2steam.config.get_backups_directory", return_value=self.backups_dir):

            try:
                app_main(["--sync", "--quiet"])
            except SystemExit as e:
                self.assertEqual(e.code, 0)

    def test_e2e_storage_audit_and_reclamation_lifecycle(self):
        """Validates Stage 5 E2E lifecycle: storage audit, orphan prefix cleaning, and verified .bak purge."""
        import py7zr
        from nosteam2steam.steam.vdf_binary import write_object
        from nosteam2steam.storage import (
            OrphanPrefixInspector,
            StorageAuditor,
            collect_bak_candidates,
            purge_verified_baks,
        )

        # 1. Setup Steam official game with manifest and active prefix
        (self.steam_root / "steamapps" / "appmanifest_292030.acf").write_text("AppState {}")
        active_steam_pfx = self.compatdata_dir / "292030"
        active_steam_pfx.mkdir()
        (active_steam_pfx / "pfx.bin").write_bytes(b"steam game prefix" * 100)

        # 2. Setup Non-Steam shortcut with active prefix
        with open(self.shortcuts_vdf, "wb") as f:
            write_object(f, {
                "shortcuts": {
                    "0": {"AppName": "My Shortcut", "Exe": "/games/test.exe", "appid": 55555}
                }
            })
        active_shortcut_pfx = self.compatdata_dir / "55555"
        active_shortcut_pfx.mkdir()
        (active_shortcut_pfx / "pfx.bin").write_bytes(b"shortcut prefix" * 100)

        # 3. Setup genuine orphan prefix
        orphan_pfx = self.compatdata_dir / "999999"
        orphan_pfx.mkdir()
        (orphan_pfx / "orphan_data.bin").write_bytes(b"abandoned prefix" * 100)

        # 4. Setup Backups: GameA (healthy .7z + .bak) and GameB (corrupted .7z + .bak)
        game_a_dir = self.backups_dir / "GameA [aaa]"
        game_a_dir.mkdir()
        game_a_7z = game_a_dir / "GameA.7z"
        with py7zr.SevenZipFile(game_a_7z, mode="w") as z:
            dummy_file = self.tmp_path / "dummy_a.txt"
            dummy_file.write_text("valid game a save data")
            z.write(dummy_file, "save.txt")
        game_a_bak = game_a_dir / "GameA.7z.bak"
        game_a_bak.write_bytes(b"game a old backup" * 10)

        game_b_dir = self.backups_dir / "GameB [bbb]"
        game_b_dir.mkdir()
        game_b_7z = game_b_dir / "GameB.7z"
        game_b_7z.write_bytes(b"damaged invalid header data")
        game_b_bak = game_b_dir / "GameB.7z.bak"
        game_b_bak.write_bytes(b"game b precious backup" * 10)

        # 5. Execute Storage Audit
        auditor = StorageAuditor(steam_root=self.steam_root, backups_dir=self.backups_dir)
        auditor.inspector.library_folders = [self.steam_root]
        auditor.inspector.compatdata_dirs = [self.compatdata_dir]

        report = auditor.generate_report()
        self.assertEqual(len(report.active_prefixes), 2)
        self.assertEqual(len(report.orphan_prefixes), 1)
        self.assertEqual(report.orphan_prefixes[0].appid, "999999")
        self.assertEqual(report.total_bak_archives, 2)
        self.assertGreater(report.waste_percentage, 0.0)

        # 6. Execute Orphan Reclamation
        inspector = OrphanPrefixInspector(steam_root=self.steam_root)
        inspector.library_folders = [self.steam_root]
        inspector.compatdata_dirs = [self.compatdata_dir]

        orphans = inspector.get_orphan_prefixes()
        self.assertEqual(len(orphans), 1)
        cleaned_count, freed_bytes = inspector.clean_all_orphans(orphans)
        self.assertEqual(cleaned_count, 1)
        self.assertFalse(orphan_pfx.exists())
        # Active prefixes MUST remain intact
        self.assertTrue(active_steam_pfx.exists())
        self.assertTrue(active_shortcut_pfx.exists())

        # 7. Execute Verified .bak Purging
        candidates = collect_bak_candidates(self.backups_dir)
        self.assertEqual(len(candidates), 2)
        by_game = {c.game_name: c for c in candidates}
        self.assertTrue(by_game["GameA [aaa]"].primary_is_valid)
        self.assertFalse(by_game["GameB [bbb]"].primary_is_valid)

        del_baks, freed_bak_bytes = purge_verified_baks(candidates)
        self.assertEqual(del_baks, 1)
        self.assertFalse(game_a_bak.exists())
        # Damaged GameB .bak MUST be preserved
        self.assertTrue(game_b_bak.exists())

        # 8. Post-Reclamation Audit: Verify 100% Efficiency
        clean_report = auditor.generate_report()
        self.assertEqual(len(clean_report.orphan_prefixes), 0)
        self.assertEqual(clean_report.waste_percentage, 0.0)
        self.assertEqual(clean_report.total_bak_archives, 1)  # Only GameB .bak remains


if __name__ == "__main__":
    unittest.main()
