"""Unit tests for save backup, hashing, manifest generation, and archive I/O."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import py7zr

from nosteam2steam.backup.archive import build_archive, extract_archive, xml_for_archive
from nosteam2steam.backup.creator import (
    assign_os_code,
    generate_config_id,
)
from nosteam2steam.backup.inventory import (
    get_files_date,
    load_sync_record,
    save_sync_record,
)
from nosteam2steam.backup.metadata import load_metadata_from_7z
from nosteam2steam.backup.saveset import SaveSpec
from nosteam2steam.utils import compute_hash


def make_archive(source, archive, metadata, is_folder=True):
    """Builds a GBM archive of ``source`` the way the application does."""
    meta = {
        "process_name": "game.exe",
        "os_code": 1,
        "meta_path": metadata.get("original_path", ""),
        "is_folder": is_folder,
        **metadata,
    }
    spec = SaveSpec.from_metadata(
        source,
        folder_save=is_folder,
        file_type=meta.get("FileType", ""),
        exclude_list=meta.get("ExcludeList", ""),
        # Registry manifests are exercised separately; here only files are archived.
        original_path="" if "<winreg" in meta.get("original_path", "").lower() else meta.get("original_path", ""),
    )
    return build_archive(spec, Path(archive), xml_for_archive(meta)).archive_path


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
            (source_dir / "slot1").mkdir(parents=True)
            (source_dir / "savegame.sav").write_bytes(b"Sample save binary data")
            (source_dir / "slot1" / "progress.dat").write_bytes(b"nested")

            archive_path = make_archive(
                source_dir,
                tmp_path / "backups" / "Hollow Knight [test-uuid-1234].7z",
                {
                    "config_id": "test-uuid-1234",
                    "game_name": "Hollow Knight",
                    "process_name": "hollow_knight.exe",
                    "original_path": "<winAppData>\\Saves",
                    "tags": ["Ludusavi"],
                },
            )
            self.assertTrue(archive_path.exists())

            metadata = load_metadata_from_7z(archive_path)
            assert metadata is not None
            self.assertEqual(metadata["game_name"], "Hollow Knight")
            self.assertEqual(metadata["original_path"], "<winAppData>\\Saves")
            self.assertEqual(metadata["process_name"], "hollow_knight.exe")

            with py7zr.SevenZipFile(archive_path, "r") as z:
                names = set(z.getnames())
            self.assertIn("savegame.sav", names)
            self.assertIn("slot1/progress.dat", names, "subfolders must keep their structure (GBM layout)")

            extracted_dir = tmp_path / "restored"
            self.assertTrue(extract_archive(archive_path, extracted_dir, is_folder=True))
            self.assertEqual((extracted_dir / "savegame.sav").read_bytes(), b"Sample save binary data")
            self.assertEqual((extracted_dir / "slot1" / "progress.dat").read_bytes(), b"nested")

    def test_sync_record_persistence(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            from nosteam2steam.backup.sync import SyncRecords
            from nosteam2steam.user_state import UserStateDatabase

            record_db = UserStateDatabase(str(Path(tmp_dir) / "state.sqlite3"), auto_migrate=False)
            sample_record: SyncRecords = {
                "Hollow Knight": {
                    "/path/to/backup.7z": {
                        "last_sync": "2026-10-29T12:00:00",
                        "updated_from": "local",
                        "hash_backup": "abc123hash",
                        "hash_local": "def456hash",
                    }
                }
            }
            save_sync_record(sample_record, record_db)
            loaded = load_sync_record(record_db)
            self.assertEqual(loaded, sample_record)

    def test_get_files_date(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            p = Path(tmp_dir) / "sample.txt"
            p.write_text("test", encoding="utf-8")
            mtime = get_files_date(p)
            self.assertIsNotNone(mtime)

    def test_backup_rotation_to_bak(self):
        from nosteam2steam.backup.archive import list_versions

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            source_dir = tmp_path / "save_data"
            source_dir.mkdir()
            archive = tmp_path / "backups" / "TestGame [rot].7z"
            meta = {"config_id": "rot", "game_name": "TestGame", "original_path": "<winAppData>\\Saves"}

            for version in range(1, 6):
                (source_dir / "save1.sav").write_bytes(f"version {version}".encode())
                make_archive(source_dir, archive, meta)

            versions = list_versions(archive)
            self.assertEqual([v.name for v in versions], [archive.name + ".bak"])
            self.assertEqual(sorted(p.name for p in archive.parent.iterdir()), [archive.name, archive.name + ".bak"])

            expected = {versions[0]: b"version 4", archive: b"version 5"}
            for path, content in expected.items():
                restored = tmp_path / f"restored_{path.name}"
                self.assertTrue(extract_archive(path, restored, is_folder=True))
                self.assertEqual((restored / "save1.sav").read_bytes(), content)

    def test_sync_identical_save_is_noop(self):
        from nosteam2steam.backup.sync import SyncOutcome, sync_save

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            local_save_dir = tmp_path / "local_save"
            local_save_dir.mkdir()
            (local_save_dir / "save.dat").write_bytes(b"identical save data")
            archive = make_archive(
                local_save_dir, tmp_path / "backups" / "IdenticalGame.7z",
                {"config_id": "id", "game_name": "IdenticalGame", "original_path": "<winAppData>\\Save"},
            )
            mtime = archive.stat().st_mtime_ns

            game_record = {}
            spec = SaveSpec.from_metadata(local_save_dir, folder_save=True)
            result = sync_save("IdenticalGame", archive, spec, {}, game_record)
            self.assertEqual(result.outcome, SyncOutcome.UNCHANGED)
            self.assertEqual(archive.stat().st_mtime_ns, mtime, "an identical save must not rewrite the archive")
            self.assertEqual(game_record[str(archive)]["hash_format"], 2)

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
            tmp_path = Path(tmp_dir)
            source = tmp_path / "save"
            source.mkdir()
            archive = tmp_path / "game_save.7z"
            meta = {"config_id": "rb", "game_name": "G", "original_path": "<winAppData>\\G"}
            (source / "s.dat").write_bytes(b"pristine")
            make_archive(source, archive, meta)
            (source / "s.dat").write_bytes(b"newer")
            make_archive(source, archive, meta)

            self.assertTrue(rollback_backup(archive))
            restored = tmp_path / "restored"
            extract_archive(archive, restored)
            self.assertEqual((restored / "s.dat").read_bytes(), b"pristine")
            # the replaced archive is kept as the newest version, so the rollback can be undone
            undo = tmp_path / "undo"
            extract_archive(Path(f"{archive}.bak"), undo)
            self.assertEqual((undo / "s.dat").read_bytes(), b"newer")

            # A damaged previous version is refused
            Path(f"{archive}.bak").write_bytes(b"not an archive")
            self.assertFalse(rollback_backup(archive))

            for version in tmp_path.glob("game_save.7z.bak*"):
                version.unlink()
            self.assertFalse(rollback_backup(archive))

    def test_generate_games_inventory_metrics(self):
        from nosteam2steam.backup.inventory import generate_games_inventory

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            source_dir = tmp_path / "save_data"
            source_dir.mkdir()
            (source_dir / "savegame.sav").write_bytes(b"Sample save binary data for metrics")

            archive_path = make_archive(
                source_dir,
                tmp_path / "backups" / "HollowKnight" / "Hollow Knight [metrics-test-123].7z",
                {
                    "config_id": "metrics-test-123",
                    "game_name": "Hollow Knight",
                    "original_path": "<winRegistry>/HKEY_CURRENT_USER/Software/Team Cherry",
                    "FileType": "*.sav",
                    "ExcludeList": "*.tmp",
                },
            )

            from nosteam2steam.user_state import UserStateDatabase

            inv_db = UserStateDatabase(str(tmp_path / "state.sqlite3"), auto_migrate=False)
            inv = generate_games_inventory(backups_path=tmp_path / "backups", db=inv_db)
            assert inv is not None
            self.assertIn("Hollow Knight", inv)
            file_meta = inv["Hollow Knight"][0]["7z_files"][archive_path.name]

            self.assertGreater(file_meta["size_bytes"], 0)
            self.assertTrue(file_meta["has_registry"])
            self.assertEqual(file_meta["FileType"], "*.sav")
            self.assertEqual(file_meta["ExcludeList"], "*.tmp")

    def test_show_sync_conflict_dialog_direction_and_details(self):
        from datetime import datetime
        from unittest.mock import Mock, patch

        from nosteam2steam import ui
        from nosteam2steam.backup.conflict import show_sync_conflict_dialog
        from nosteam2steam.backup.sync import ConflictInfo

        info = ConflictInfo(
            game_name="Celeste <Deluxe> & Co",
            archive=Path("/b/Celeste/Celeste.7z"),
            local_path=Path("/l/Celeste"),
            local_mtime=datetime(2026, 1, 2, 12, 0, 0),
            archive_mtime=datetime(2026, 1, 1, 12, 0, 0),
            local_changed=True,
            backup_changed=True,
            last_action="local",
            last_sync="2026-01-01T12:00:00",
        )
        ui.set_backend("zenity")
        try:
            with patch("subprocess.run") as mock_run:
                mock_run.return_value = Mock(returncode=0, stdout="backup\n", stderr="")
                self.assertEqual(show_sync_conflict_dialog(info), "backup")
                cmd_str = " ".join(mock_run.call_args[0][0])
                self.assertIn("Local save -&gt; Backup repository", cmd_str)
                self.assertIn("Celeste &lt;Deluxe&gt; &amp; Co", cmd_str, "game names must be escaped for Pango")

                # Closing the dialog or choosing "skip" never picks a side.
                mock_run.return_value = Mock(returncode=1, stdout="", stderr="")
                self.assertIsNone(show_sync_conflict_dialog(info))
                mock_run.return_value = Mock(returncode=0, stdout="skip\n", stderr="")
                self.assertIsNone(show_sync_conflict_dialog(info))
        finally:
            ui.set_backend(None)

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
        from unittest.mock import MagicMock, patch

        from nosteam2steam.backup.creator import _ensure_game_files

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

    def test_load_games_backup_inventory_reuses_inventory_of_unchanged_folder(self):
        from nosteam2steam.backup.inventory import backups_fingerprint, load_games_backup_inventory
        from nosteam2steam.user_state import UserStateDatabase

        with tempfile.TemporaryDirectory() as tmp_dir:
            backups = Path(tmp_dir) / "backups"
            backups.mkdir()
            db = UserStateDatabase(db_path=os.path.join(tmp_dir, "state.sqlite3"), auto_migrate=False)
            cached = {"Hades": [{"folder": "Hades", "archive": "Hades.7z"}]}
            with patch("nosteam2steam.backup.inventory.get_backups_directory", return_value=backups):
                # Stored for the current folder state: served from the cache.
                db.save_backup_inventory(cached, fingerprint=backups_fingerprint(backups))
                self.assertEqual(load_games_backup_inventory(db), cached)
                # Stored without a fingerprint (2.0.1 database): rebuilt from the folder.
                db.save_backup_inventory(cached)
                self.assertEqual(load_games_backup_inventory(db), {})
            db.close()

    def test_search_config_gbm_conclusive_sqlite(self):
        from unittest.mock import MagicMock, patch

        from nosteam2steam.backup.creator import search_config_gbm

        mock_repo = MagicMock()
        mock_repo.sqlite_db = MagicMock()
        mock_repo.get_gbm_config_by_name.return_value = None

        with patch("nosteam2steam.identification.manifests.get_manifest_repository", return_value=mock_repo), \
             patch("nosteam2steam.backup.creator.load_gbm_configs") as mock_load_gbm:
            res = search_config_gbm("NonExistentGame")
            self.assertIsNone(res)
            mock_load_gbm.assert_not_called()

    def test_registry_backup_extraction_in_deep_pfx(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            pfx_dir = tmp_path / "12345" / "pfx"
            pfx_dir.mkdir(parents=True)
            user_reg = pfx_dir / "user.reg"
            user_reg.write_text("WINE REGISTRY Version 2\n\n", encoding="utf-8")

            dest_folder = pfx_dir / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "Game"
            dest_folder.mkdir(parents=True)

            archive_path = tmp_path / "reg_test.7z"
            with py7zr.SevenZipFile(archive_path, "w") as z:
                z.writestr("save.dat", arcname="save.dat")
                z.writestr('[Software\\\\Developer\\\\Game]\n"SaveData"="123"\n', arcname="_registry_backup.reg")

            self.assertTrue(extract_archive(archive_path, dest_folder))
            self.assertTrue((dest_folder / "save.dat").exists())
            self.assertIn("SaveData", user_reg.read_text(encoding="utf-8"))

    def test_transform_path_from_windows_to_proton_multidrive(self):
        from unittest.mock import patch

        from nosteam2steam.backup.path_converter import transform_path_from_windows_to_proton

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            alt_compat_dir = tmp_path / "sdcard_steam" / "steamapps" / "compatdata"
            pfx_drive_c = alt_compat_dir / "99999" / "pfx" / "drive_c"
            pfx_drive_c.mkdir(parents=True)

            with patch("nosteam2steam.backup.path_converter.get_all_compatdata_dirs", return_value=[alt_compat_dir]):
                game_data = {"app_id_short": "99999"}
                resolved = transform_path_from_windows_to_proton("<winAppData>/Game/save.dat", game_data)
                self.assertTrue(str(resolved).startswith(str(pfx_drive_c)))

    def test_conflict_is_skipped_without_resolver(self):
        from nosteam2steam.backup.sync import SyncOutcome, sync_save

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            local = tmp_path / "local"
            local.mkdir()
            (local / "s.dat").write_bytes(b"backup side")
            archive = make_archive(local, tmp_path / "G.7z", {"config_id": "c", "game_name": "G", "original_path": "<winAppData>\\G"})
            (local / "s.dat").write_bytes(b"local side")

            game_record = {}
            spec = SaveSpec.from_metadata(local, folder_save=True)
            result = sync_save("G", archive, spec, {}, game_record)
            self.assertEqual(result.outcome, SyncOutcome.CONFLICT_SKIPPED)
            self.assertEqual((local / "s.dat").read_bytes(), b"local side")
            self.assertNotIn(str(archive), game_record)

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
                restore_lost_saves(db=db, search_mode="historical")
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
                restore_lost_saves(db=db, search_mode="exhaustive")
                self.assertEqual(mock_hist.call_count, 0)
                self.assertEqual(mock_exh.call_count, 1)
                self.assertEqual(mock_restore.call_count, 1)

            # Test search_mode='auto' falls back to exhaustive when historical fails
            with patch("nosteam2steam.backup.lost_saves.load_games_mapping", return_value=games_mapping), \
                 patch("nosteam2steam.backup.lost_saves.load_games_backup_inventory", return_value={}), \
                 patch("nosteam2steam.backup.lost_saves._get_historical_appids", return_value=["999888"]), \
                 patch("nosteam2steam.backup.lost_saves._get_alternative_appids", return_value=["777666"]) as mock_exh, \
                 patch("nosteam2steam.backup.lost_saves.restore_game_saves", side_effect=[False, True]) as mock_restore:
                restore_lost_saves(db=db, search_mode="auto")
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

        with patch("nosteam2steam.backup.manager.handle_rollback_dialog") as m3:
            _dispatch_sync_option("3")
            m3.assert_called_once()

        with patch("nosteam2steam.backup.manager.select_backup_directory") as m4:
            _dispatch_sync_option("4")
            m4.assert_called_once()

    def test_show_sync_options_dialog_exit(self):
        from nosteam2steam.backup.manager import show_sync_options_dialog

        # Selecting "5" should exit the loop immediately
        with patch("nosteam2steam.ui.show_menu", side_effect=["5"]):
            show_sync_options_dialog()

        # Selecting None (cancel) should exit the loop immediately
        with patch("nosteam2steam.ui.show_menu", side_effect=[None]):
            show_sync_options_dialog()



if __name__ == "__main__":
    unittest.main()
