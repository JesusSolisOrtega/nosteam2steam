"""Unit tests for save backup, hashing, manifest generation, and archive I/O."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import py7zr

import tests.conftest  # noqa: F401
from nosteam2steam.backup.archive import (
    create_file_7z_gbm,
    extract_archive,
    load_metadata_from_7z,
)
from nosteam2steam.backup.creator import (
    assign_os_code,
    generate_config_id,
)
from nosteam2steam.backup.inventory import (
    get_files_date,
    load_sync_record,
    save_sync_record,
)
from nosteam2steam.utils import compute_hash


class TestBackup(unittest.TestCase):
    def test_compute_hash_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_path = Path(tmp_dir) / "sample.txt"
            temp_path.write_bytes(b"Test content for hashing")

            h1 = compute_hash(str(temp_path))
            h2 = compute_hash(str(temp_path))
            self.assertEqual(h1, h2)
            assert h1 is not None
            self.assertEqual(len(h1), 64)

    def test_compute_hash_directory(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_a = Path(tmp_dir) / "save1.dat"
            file_b = Path(tmp_dir) / "save2.dat"
            file_a.write_bytes(b"data1")
            file_b.write_bytes(b"data2")

            h = compute_hash(tmp_dir)
            self.assertIsInstance(h, str)
            assert h is not None
            self.assertEqual(len(h), 64)

    def test_generate_config_id(self):
        config_save = {"meta_path": "<winAppData>/Saves"}
        cid1 = generate_config_id("TestGame", config_save)
        cid2 = generate_config_id("TestGame", config_save)

        self.assertEqual(cid1, cid2)
        self.assertEqual(len(cid1), 36)

    def test_assign_os_code(self):
        self.assertEqual(assign_os_code([{"os": "windows"}]), 1)
        self.assertEqual(assign_os_code([{"os": "linux"}]), 2)
        self.assertEqual(assign_os_code([{"os": "mac"}]), 3)
        self.assertEqual(assign_os_code([]), 1)

    def test_archive_roundtrip_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            source_dir = tmp_path / "save_data"
            source_dir.mkdir()
            (source_dir / "savegame.sav").write_bytes(b"Sample save binary data")

            target_archive_dir = tmp_path / "backups"
            archive_path = create_file_7z_gbm(
                source_paths=[source_dir],
                metadata={
                    "config_id": "test-uuid-1234",
                    "game_name": "Hollow Knight",
                    "process_name": "hollow_knight.exe",
                    "original_path": "C:\\Games\\Saves",
                    "meta_path": "<winAppData>\\Saves",
                    "is_folder": True,
                    "os_code": 1,
                    "tags": ["Ludusavi"],
                    "ExcludeList": "",
                    "FileType": "",
                },
                target_dir=target_archive_dir,
                file_name="Hollow Knight [test-uuid-1234].7z",
            )

            self.assertTrue(archive_path.exists())

            metadata = load_metadata_from_7z(archive_path)
            self.assertIsNotNone(metadata)
            assert metadata is not None
            self.assertEqual(metadata["game_name"], "Hollow Knight")
            self.assertEqual(metadata["original_path"], "<winAppData>\\Saves")
            self.assertEqual(metadata["process_name"], "hollow_knight.exe")

            extracted_dir = tmp_path / "restored"
            success = extract_archive(archive_path, extracted_dir, is_folder=True)
            self.assertTrue(success)
            self.assertTrue((extracted_dir / "savegame.sav").exists())
            self.assertEqual((extracted_dir / "savegame.sav").read_bytes(), b"Sample save binary data")

    def test_sync_record_persistence(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            record_path = Path(tmp_dir) / "sync_record.json"
            sample_record = {
                "Hollow Knight": {
                    "/path/to/backup.7z": {
                        "last_sync": "2026-10-29T12:00:00",
                        "updated_from": "local",
                        "hash_backup": "abc123hash",
                        "hash_local": "def456hash",
                    }
                }
            }
            save_sync_record(sample_record, record_path)
            loaded = load_sync_record(record_path)
            self.assertEqual(loaded, sample_record)

    def test_get_files_date(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            p = Path(tmp_dir) / "sample.txt"
            p.write_text("test", encoding="utf-8")
            mtime = get_files_date(p)
            self.assertIsNotNone(mtime)

    def test_backup_rotation_to_bak(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            source_dir = tmp_path / "save_data"
            source_dir.mkdir()
            (source_dir / "save1.sav").write_bytes(b"First version")

            target_archive_dir = tmp_path / "backups"
            meta = {
                "config_id": "test-uuid-rot",
                "game_name": "TestGame",
                "process_name": "test.exe",
                "original_path": "C:\\Saves",
                "meta_path": "<winAppData>\\Saves",
                "is_folder": True,
                "os_code": 1,
            }

            # First backup creation
            first_archive = create_file_7z_gbm(
                source_paths=[source_dir],
                metadata=meta,
                target_dir=target_archive_dir,
                file_name="TestGame [test-uuid-rot].7z",
            )
            self.assertTrue(first_archive.exists())

            # Update save data and create second backup
            (source_dir / "save1.sav").write_bytes(b"Second version")
            second_archive = create_file_7z_gbm(
                source_paths=[source_dir],
                metadata=meta,
                target_dir=target_archive_dir,
                file_name="TestGame [test-uuid-rot].7z",
            )

            bak_file = target_archive_dir / "TestGame [test-uuid-rot].7z.bak"
            self.assertTrue(second_archive.exists())
            self.assertTrue(bak_file.exists())

            # Extract bak file to verify it contains the original version
            restored_bak_dir = tmp_path / "restored_bak"
            extract_archive(bak_file, restored_bak_dir, is_folder=True)
            self.assertEqual((restored_bak_dir / "save1.sav").read_bytes(), b"First version")

    def test_sync_game_no_changes(self):
        from datetime import datetime, timedelta
        from nosteam2steam.backup.restore import sync_game

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            source_dir = tmp_path / "save_source"
            source_dir.mkdir()
            (source_dir / "save.dat").write_bytes(b"identical save data")

            target_dir = tmp_path / "backups"
            archive_path = create_file_7z_gbm(
                source_paths=[source_dir],
                metadata={
                    "config_id": "id-identical",
                    "game_name": "IdenticalGame",
                    "process_name": "game.exe",
                    "original_path": "C:\\Save",
                    "meta_path": "<winAppData>\\Save",
                    "is_folder": True,
                    "os_code": 1,
                },
                target_dir=target_dir,
                file_name="IdenticalGame.7z",
            )

            local_save_dir = tmp_path / "local_save"
            local_save_dir.mkdir()
            (local_save_dir / "save.dat").write_bytes(b"identical save data")

            # Future sync record matching hashes avoids conflict dialog
            future_sync = datetime.now() + timedelta(days=1)
            record = {
                "IdenticalGame": {
                    str(archive_path): {
                        "last_sync": future_sync.isoformat(),
                        "updated_from": "local",
                        "hash_backup": compute_hash(archive_path),
                        "hash_local": compute_hash(local_save_dir),
                    }
                }
            }
            metadata = {"folder_save": "true"}

            result = sync_game("IdenticalGame", archive_path, local_save_dir, record, metadata)
            self.assertTrue(result)

    def test_verify_archive_integrity(self):
        from nosteam2steam.backup.archive import verify_archive_integrity

        with tempfile.TemporaryDirectory() as tmp_dir:
            good_archive = Path(tmp_dir) / "good.7z"
            with py7zr.SevenZipFile(good_archive, "w") as z:
                z.writestr("sample data", "file.txt")
            self.assertTrue(verify_archive_integrity(good_archive))

            bad_archive = Path(tmp_dir) / "bad.7z"
            bad_archive.write_bytes(b"corrupted 7z archive content")
            self.assertFalse(verify_archive_integrity(bad_archive))

    def test_windows_registry_save_export_and_merge(self):
        from nosteam2steam.backup.registry import (
            export_proton_registry_section,
            merge_proton_registry_section,
            normalize_registry_key,
        )

        hive, subkey = normalize_registry_key("<winRegistry>/HKEY_CURRENT_USER/Software/Developer/MyGame")
        self.assertEqual(hive, "user")
        self.assertEqual(subkey, "Software\\Developer\\MyGame")

        with tempfile.TemporaryDirectory() as tmp_dir:
            pfx = Path(tmp_dir)
            sample_user_reg = """WINE REGISTRY Version 2
;; All keys relative to \\\\User\\\\S-1-5-21-0-0-0-1000

[Software\\\\Developer\\\\MyGame] 1700000000
"SaveSlot"=dword:00000001
"PlayerName"="Hero"

[Software\\\\OtherCompany\\\\OtherApp] 1600000000
"Config"=dword:00000002
"""
            (pfx / "user.reg").write_text(sample_user_reg, encoding="utf-8")

            exported = export_proton_registry_section(pfx, "<winRegistry>/HKEY_CURRENT_USER/Software/Developer/MyGame")
            self.assertIsNotNone(exported)
            assert exported is not None
            self.assertIn('"SaveSlot"=dword:00000001', exported)
            self.assertIn('"PlayerName"="Hero"', exported)
            self.assertNotIn("OtherCompany", exported)

            # Test merging into clean prefix
            target_pfx = Path(tmp_dir) / "new_pfx"
            target_pfx.mkdir()
            (target_pfx / "user.reg").write_text("WINE REGISTRY Version 2\n", encoding="utf-8")

            success = merge_proton_registry_section(target_pfx, exported, hive="user")
            self.assertTrue(success)
            merged_content = (target_pfx / "user.reg").read_text(encoding="utf-8")
            self.assertIn('"PlayerName"="Hero"', merged_content)

    def test_insufficient_disk_space_guard(self):
        from unittest.mock import Mock, patch
        from nosteam2steam.backup.archive import check_available_disk_space

        with tempfile.TemporaryDirectory() as tmp_dir:
            # Mock usage to return free space less than required
            with patch("shutil.disk_usage") as mock_usage:
                mock_usage.return_value = Mock(free=10 * 1024 * 1024)  # 10 MB free
                has_space = check_available_disk_space(Path(tmp_dir), required_bytes=20 * 1024 * 1024, safety_margin_mb=50)
                self.assertFalse(has_space)

                mock_usage.return_value = Mock(free=500 * 1024 * 1024)  # 500 MB free
                has_space_ok = check_available_disk_space(Path(tmp_dir), required_bytes=10 * 1024 * 1024, safety_margin_mb=50)
                self.assertTrue(has_space_ok)

    def test_delete_current_config_purges_bak_files(self):
        from unittest.mock import patch
        from nosteam2steam.dialogs import delete_current_config

        with tempfile.TemporaryDirectory() as tmp_dir:
            test_dir = Path(tmp_dir)
            (test_dir / "games.json").write_text("{}")
            (test_dir / "games.json.bak").write_text("{}")
            (test_dir / "sync_folders.txt").write_text("dummy")
            (test_dir / "sync_folders.txt.bak").write_text("dummy")

            with patch("nosteam2steam.dialogs.SCRIPT_DIR", test_dir):
                success = delete_current_config(game_data=True, saves=False)
                self.assertTrue(success)
                self.assertFalse((test_dir / "games.json").exists())
                self.assertFalse((test_dir / "games.json.bak").exists())
                self.assertFalse((test_dir / "sync_folders.txt").exists())
                self.assertFalse((test_dir / "sync_folders.txt.bak").exists())

    def test_rollback_backup_success_and_failure(self):
        from nosteam2steam.backup.restore import rollback_backup

        with tempfile.TemporaryDirectory() as tmp_dir:
            archive_path = Path(tmp_dir) / "game_save.7z"
            bak_path = Path(tmp_dir) / "game_save.7z.bak"

            archive_path.write_bytes(b"corrupted or newer content")
            bak_path.write_bytes(b"pristine snapshot content")

            # Rollback succeeds
            success = rollback_backup(archive_path)
            self.assertTrue(success)
            self.assertEqual(archive_path.read_bytes(), b"pristine snapshot content")

            # Rollback fails when .bak missing
            bak_path.unlink()
            success_missing = rollback_backup(archive_path)
            self.assertFalse(success_missing)

    def test_generate_games_inventory_metrics(self):
        from nosteam2steam.backup.inventory import generate_games_inventory

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            source_dir = tmp_path / "save_data"
            source_dir.mkdir()
            (source_dir / "savegame.sav").write_bytes(b"Sample save binary data for metrics")

            backup_folder = tmp_path / "backups" / "HollowKnight"
            backup_folder.mkdir(parents=True)

            archive_path = create_file_7z_gbm(
                source_paths=[source_dir],
                metadata={
                    "config_id": "metrics-test-123",
                    "game_name": "Hollow Knight",
                    "process_name": "hollow_knight.exe",
                    "original_path": "<winRegistry>/HKEY_CURRENT_USER/Software/Team Cherry",
                    "meta_path": "<winRegistry>/HKEY_CURRENT_USER/Software/Team Cherry",
                    "is_folder": True,
                    "os_code": 1,
                    "tags": ["Ludusavi"],
                    "ExcludeList": "",
                    "FileType": "",
                },
                target_dir=backup_folder,
                file_name="Hollow Knight [metrics-test-123].7z",
            )

            inv_file = tmp_path / "inventory.json"
            inv = generate_games_inventory(backups_path=tmp_path / "backups", inventory_path=inv_file)

            self.assertIsNotNone(inv)
            assert inv is not None
            self.assertIn("Hollow Knight", inv)
            entry = inv["Hollow Knight"][0]
            file_meta = entry["7z_files"][archive_path.name]

            self.assertGreater(file_meta["size_bytes"], 0)
            self.assertTrue(file_meta["has_registry"])

    def test_show_sync_conflict_dialog_direction_and_details(self):
        from datetime import datetime
        from unittest.mock import Mock, patch
        from nosteam2steam.backup.conflict import SaveConflictContext, show_sync_conflict_dialog

        d1 = datetime(2026, 1, 1, 12, 0, 0)
        d2 = datetime(2026, 1, 2, 12, 0, 0)

        with patch("subprocess.run") as mock_run:
            mock_run.return_value = Mock(returncode=0, stderr="")
            ctx = SaveConflictContext(
                game_name="Celeste",
                backup_date=d1,
                steamdeck_date=d2,
                hash_backup="hash_b",
                hash_local="hash_l",
                hash_backup_record="hash_b",
                hash_local_record="hash_old",
                last_action="local",
                last_sync_date="2026-01-01T12:00:00",
            )
            choice = show_sync_conflict_dialog(ctx)
            self.assertEqual(choice, "backup")
            mock_run.assert_called_once()
            cmd_args = mock_run.call_args[0][0]
            cmd_str = " ".join(cmd_args)
            self.assertIn("Local save -&gt; Backup repository", cmd_str.replace("->", "-&gt;"))
            self.assertIn("Celeste", cmd_str)

    def test_search_config_gbm(self):
        from nosteam2steam.backup.creator import search_config_gbm

        sample_configs = {
            "hollowknight": {
                "original_name": "Hollow Knight",
                "windows_path": "%APPDATA%\\Hollow_Knight",
                "is_folder": True,
            }
        }
        res_exact = search_config_gbm("Hollow Knight", sample_configs)
        self.assertIsNotNone(res_exact)
        assert res_exact is not None
        self.assertEqual(res_exact["original_name"], "Hollow Knight")

        res_norm = search_config_gbm("hollow knight", sample_configs)
        self.assertIsNotNone(res_norm)
        assert res_norm is not None
        self.assertEqual(res_norm["original_name"], "Hollow Knight")

        res_none = search_config_gbm("Unknown Game XYZ", sample_configs)
        self.assertIsNone(res_none)

    def test_ensure_game_files(self):
        from nosteam2steam.backup.creator import _ensure_game_files
        from unittest.mock import patch, MagicMock

        # If files already present
        data_with_files = {"files": {"<winAppData>/Game": {}}, "exe_path": "/game.exe"}
        res = _ensure_game_files("Game", data_with_files)
        self.assertEqual(res, data_with_files)

        # If files missing, fallback to ManifestRepository
        mock_repo = MagicMock()
        mock_repo.get_by_name.return_value = {"files": {"<winAppData>/Discovered": {}}}
        with patch("nosteam2steam.identification.manifests.get_manifest_repository", return_value=mock_repo):
            data_empty = {"files": {}, "exe_path": "/game.exe"}
            res2 = _ensure_game_files("DiscoveredGame", data_empty)
            self.assertIn("<winAppData>/Discovered", res2["files"])

    def test_load_games_backup_inventory_without_json_file(self):
        from nosteam2steam.backup.inventory import load_games_backup_inventory
        from nosteam2steam.user_state import UserStateDatabase

        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = os.path.join(tmp_dir, "test_user_state.sqlite3")
            db = UserStateDatabase(db_path=db_path, auto_migrate=False)
            db.save_backup_inventory({"Hades": [{"folder": "Hades", "archive": "Hades.7z"}]})

            inv = load_games_backup_inventory(db)
            self.assertIsNotNone(inv)
            assert inv is not None
            self.assertIn("Hades", inv)
            db.close()

    def test_search_config_gbm_conclusive_sqlite(self):
        from nosteam2steam.backup.creator import search_config_gbm
        from unittest.mock import patch, MagicMock

        mock_repo = MagicMock()
        mock_repo.sqlite_db = MagicMock()
        mock_repo.get_gbm_config_by_name.return_value = None

        with patch("nosteam2steam.identification.manifests.get_manifest_repository", return_value=mock_repo), \
             patch("nosteam2steam.backup.creator.load_gbm_configs") as mock_load_gbm:
            res = search_config_gbm("NonExistentGame")
            self.assertIsNone(res)
            mock_load_gbm.assert_not_called()

    def test_registry_backup_extraction_in_deep_pfx(self):
        from nosteam2steam.backup.archive import _copy_folder_7z
        import py7zr

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            pfx_dir = tmp_path / "12345" / "pfx"
            pfx_dir.mkdir(parents=True)
            user_reg = pfx_dir / "user.reg"
            user_reg.write_text("WINE REGISTRY Version 2\n\n", encoding="utf-8")

            dest_folder = pfx_dir / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "Game"
            dest_folder.mkdir(parents=True)

            # Create test 7z with _registry_backup.reg
            archive_path = tmp_path / "reg_test.7z"
            with py7zr.SevenZipFile(archive_path, "w") as z:
                z.writestr("save.dat", arcname="save.dat")
                z.writestr('[Software\\\\Developer\\\\Game]\n"SaveData"="123"\n', arcname="_registry_backup.reg")

            success = _copy_folder_7z(archive_path, dest_folder)
            self.assertTrue(success)
            self.assertIn("SaveData", user_reg.read_text(encoding="utf-8"))

    def test_transform_path_from_windows_to_proton_multidrive(self):
        from nosteam2steam.backup.path_converter import transform_path_from_windows_to_proton
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            alt_compat_dir = tmp_path / "sdcard_steam" / "steamapps" / "compatdata"
            pfx_drive_c = alt_compat_dir / "99999" / "pfx" / "drive_c"
            pfx_drive_c.mkdir(parents=True)

            with patch("nosteam2steam.steam.environment.get_all_compatdata_dirs", return_value=[alt_compat_dir]):
                game_data = {"app_id_short": "99999"}
                resolved = transform_path_from_windows_to_proton("<winAppData>/Game/save.dat", game_data)
                self.assertTrue(str(resolved).startswith(str(pfx_drive_c)))

    def test_conflict_dialog_zenity_cancel_handling(self):
        from nosteam2steam.backup.conflict import _execute_conflict_dialog
        from unittest.mock import patch, MagicMock

        # Simulated zenity stdout with 'Cancel' extra button
        mock_proc = MagicMock()
        mock_proc.stdout = "Cancel\n"
        mock_proc.stderr = ""
        mock_proc.returncode = 1

        with patch("subprocess.run", return_value=mock_proc), patch("nosteam2steam.ui.get_dialog_backend", return_value="zenity"):
            action = _execute_conflict_dialog("Test conflict message")
            self.assertEqual(action, "cancel")

        # Simulated window closed with 'X' (returncode 1, stdout empty)
        mock_proc_esc = MagicMock()
        mock_proc_esc.stdout = ""
        mock_proc_esc.stderr = ""
        mock_proc_esc.returncode = 2  # or closed

        with patch("subprocess.run", return_value=mock_proc_esc), patch("nosteam2steam.ui.get_dialog_backend", return_value="zenity"):
            action = _execute_conflict_dialog("Test conflict message")
            self.assertEqual(action, "cancel")

    def test_compute_hash_content_invariance_on_mtime_touch(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_path = Path(tmp_dir) / "static_save.dat"
            temp_path.write_bytes(b"Static save file contents" * 1000)

            h1 = compute_hash(temp_path)
            # Touch mtime
            os.utime(temp_path, (1000000.0, 1000000.0))
            h2 = compute_hash(temp_path)
            self.assertEqual(h1, h2, "Cryptographic content hash must not vary when mtime is updated.")

    def test_historical_vs_exhaustive_lost_saves_recovery(self):
        from nosteam2steam.backup.lost_saves import (
            _get_historical_appids,
            restore_lost_saves,
        )
        from nosteam2steam.user_state import UserStateDatabase

        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = os.path.join(tmp_dir, "test_backup_history.sqlite3")
            db = UserStateDatabase(db_path=db_path, auto_migrate=False)

            # Record historical IDs
            db.record_id_association("Hollow Knight", "steam_short", "999888")
            db.record_id_association("Hollow Knight", "steam_short", "111222")  # active is 111222, 999888 is historical
            db.record_id_association("Hollow Knight", "steam_store", "367520")

            games_mapping = {
                "Hollow Knight": {
                    "name": "Hollow Knight",
                    "install_dir": "Hollow Knight",
                    "app_id_short": "111222",
                }
            }

            hist_ids = _get_historical_appids("Hollow Knight", games_mapping, user_db=db)
            self.assertIn("999888", hist_ids)
            self.assertIn("367520", hist_ids)
            self.assertNotIn("111222", hist_ids)

            # Test search_mode='historical' executes targeted search
            with patch("nosteam2steam.backup.lost_saves.load_games_mapping", return_value=games_mapping), \
                 patch("nosteam2steam.backup.lost_saves.load_games_backup_inventory", return_value={}), \
                 patch("nosteam2steam.backup.lost_saves._get_historical_appids", return_value=["999888"]), \
                 patch("nosteam2steam.backup.lost_saves._get_alternative_appids") as mock_exh, \
                 patch("nosteam2steam.backup.lost_saves.restore_game_saves", return_value=True) as mock_restore:
                restore_lost_saves(db_or_path=db, search_mode="historical")
                self.assertEqual(mock_restore.call_count, 1)
                self.assertEqual(mock_exh.call_count, 0)
                mock_restore.assert_called_with(
                    "Hollow Knight",
                    games_mapping,
                    {},
                    alternative_appids=["999888"],
                    backups_path=mock_restore.call_args[1]["backups_path"],
                )

            # Test search_mode='exhaustive' bypasses historical lookup
            with patch("nosteam2steam.backup.lost_saves.load_games_mapping", return_value=games_mapping), \
                 patch("nosteam2steam.backup.lost_saves.load_games_backup_inventory", return_value={}), \
                 patch("nosteam2steam.backup.lost_saves._get_historical_appids") as mock_hist, \
                 patch("nosteam2steam.backup.lost_saves._get_alternative_appids", return_value=["777666"]) as mock_exh, \
                 patch("nosteam2steam.backup.lost_saves.restore_game_saves", return_value=True) as mock_restore:
                restore_lost_saves(db_or_path=db, search_mode="exhaustive")
                self.assertEqual(mock_hist.call_count, 0)
                self.assertEqual(mock_exh.call_count, 1)
                self.assertEqual(mock_restore.call_count, 1)

            # Test search_mode='auto' falls back to exhaustive when historical fails
            with patch("nosteam2steam.backup.lost_saves.load_games_mapping", return_value=games_mapping), \
                 patch("nosteam2steam.backup.lost_saves.load_games_backup_inventory", return_value={}), \
                 patch("nosteam2steam.backup.lost_saves._get_historical_appids", return_value=["999888"]), \
                 patch("nosteam2steam.backup.lost_saves._get_alternative_appids", return_value=["777666"]) as mock_exh, \
                 patch("nosteam2steam.backup.lost_saves.restore_game_saves", side_effect=[False, True]) as mock_restore:
                restore_lost_saves(db_or_path=db, search_mode="auto")
                self.assertEqual(mock_restore.call_count, 2)
                self.assertEqual(mock_exh.call_count, 1)
            db.close()

    def test_handle_lost_saves_dialog(self):
        from nosteam2steam.backup.manager import handle_lost_saves_dialog

        with patch("nosteam2steam.ui.show_menu", return_value="1"), \
             patch("nosteam2steam.backup.manager.restore_lost_saves") as mock_restore:
            handle_lost_saves_dialog()
            mock_restore.assert_called_once_with(search_mode="auto")

        with patch("nosteam2steam.ui.show_menu", return_value="2"), \
             patch("nosteam2steam.backup.manager.restore_lost_saves") as mock_restore:
            handle_lost_saves_dialog()
            mock_restore.assert_called_once_with(search_mode="historical")

        with patch("nosteam2steam.ui.show_menu", return_value="3"), \
             patch("nosteam2steam.backup.manager.restore_lost_saves") as mock_restore:
            handle_lost_saves_dialog()
            mock_restore.assert_called_once_with(search_mode="exhaustive")

    def test_cli_restore_lost_saves(self):
        import argparse
        from nosteam2steam.app import _run_cli_commands

        args = argparse.Namespace(
            sync=False,
            add_games=False,
            sync_saves=False,
            clean_config=False,
            install_desktop=False,
            uninstall_desktop=False,
            migrate=False,
            restore_lost_saves="exhaustive",
        )
        with patch("nosteam2steam.backup.lost_saves.restore_lost_saves") as mock_restore:
            handled = _run_cli_commands(args)
            self.assertTrue(handled)
            mock_restore.assert_called_once_with(search_mode="exhaustive")

    def test_dispatch_sync_options(self):
        from nosteam2steam.backup.manager import _dispatch_sync_option

        with patch("nosteam2steam.backup.manager.run_sync") as m1:
            _dispatch_sync_option("1")
            m1.assert_called_once()

        with patch("nosteam2steam.backup.manager.handle_lost_saves_dialog") as m2:
            _dispatch_sync_option("2")
            m2.assert_called_once()

        with patch("nosteam2steam.storage.interactive_storage_audit") as m3:
            _dispatch_sync_option("3")
            m3.assert_called_once()

        with patch("nosteam2steam.storage.interactive_orphan_inspector") as m4:
            _dispatch_sync_option("4")
            m4.assert_called_once()

        with patch("nosteam2steam.storage.interactive_purge_baks") as m5:
            _dispatch_sync_option("5")
            m5.assert_called_once()

        with patch("nosteam2steam.backup.manager.select_backup_directory") as m6:
            _dispatch_sync_option("6")
            m6.assert_called_once()

        with patch("nosteam2steam.backup.manager.handle_rollback_dialog") as m7:
            _dispatch_sync_option("7")
            m7.assert_called_once()

    def test_show_sync_options_dialog_exit(self):
        from nosteam2steam.backup.manager import show_sync_options_dialog

        # Selecting "8" should exit the loop immediately
        with patch("nosteam2steam.ui.show_menu", side_effect=["8"]):
            show_sync_options_dialog()

        # Selecting None (cancel) should exit the loop immediately
        with patch("nosteam2steam.ui.show_menu", side_effect=[None]):
            show_sync_options_dialog()



if __name__ == "__main__":
    unittest.main()
