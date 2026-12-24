"""Regression tests for the archive layer and the three-way sync engine.

They cover the data-loss bugs of <= 2.0.1: append-mode updates restoring stale data,
corrupted archives wiping the local save, subfolders being flattened and filters
(FileType / ExcludeList) being ignored.
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import py7zr
from py7zr.exceptions import ArchiveError

from nosteam2steam.backup.archive import (
    LAYOUT_ELEMENT,
    build_archive,
    hash_archive_contents,
    read_archive,
    read_manifest_xml,
    restore_archive,
    xml_for_archive,
)
from nosteam2steam.backup.saveset import (
    ARCHIVE_METADATA_NAME,
    ARCHIVE_REGISTRY_NAME,
    SaveSpec,
    compute_content_hash,
    hash_local_save,
)
from nosteam2steam.backup.sync import SyncAction, SyncOutcome, SyncRecord, make_record, plan_sync, sync_save
from nosteam2steam.utils import compute_hash

META = {
    "config_id": "cfg",
    "game_name": "Game",
    "process_name": "game.exe",
    "original_path": "<winAppData>/Game",
    "meta_path": "<winAppData>/Game",
    "is_folder": True,
    "os_code": 1,
}


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def tree(base: Path) -> dict:
    return {
        p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()
    }


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.local = self.tmp / "pfx" / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "Game"
        self.archive = self.tmp / "backups" / "Game" / "Game.7z"

    def tearDown(self):
        self._tmp.cleanup()

    def spec(self, **kwargs) -> SaveSpec:
        return SaveSpec.from_metadata(self.local, folder_save=kwargs.pop("folder_save", True), **kwargs)

    def build(self, spec=None):
        return build_archive(spec or self.spec(), self.archive, xml_for_archive(META))


class TestArchiveRoundTrip(TempDirTestCase):
    def test_create_update_restore_returns_latest_version(self):
        write(self.local / "slot.sav", b"v1")
        self.build()
        for version in (b"v2", b"v3"):
            write(self.local / "slot.sav", version)
            self.build()

        write(self.local / "slot.sav", b"local edit")
        result = restore_archive(self.archive, self.spec(), take_snapshot=False)
        self.assertTrue(result.success)
        self.assertEqual((self.local / "slot.sav").read_bytes(), b"v3")

        with py7zr.SevenZipFile(self.archive, "r") as z:
            names = z.getnames()
        self.assertEqual(sorted(names), ["_gbm_backup_metadata.xml", "slot.sav"], "no duplicated members")

    def test_restore_mirrors_deleted_files_and_keeps_subfolders(self):
        write(self.local / "a.sav", b"a")
        write(self.local / "profiles" / "p1" / "b.sav", b"b")
        self.build()

        write(self.local / "stale.sav", b"created after the backup")
        result = restore_archive(self.archive, self.spec(), take_snapshot=False)
        self.assertTrue(result.success)
        self.assertEqual(tree(self.local), {"a.sav": b"a", "profiles/p1/b.sav": b"b"})

    def test_corrupted_archive_never_touches_local_save(self):
        write(self.local / "precious.sav", b"keep me")
        write(self.archive, b"7z\xbc\xaf\x27\x1c garbage")
        result = restore_archive(self.archive, self.spec(), take_snapshot=False)
        self.assertFalse(result.success)
        self.assertEqual(tree(self.local), {"precious.sav": b"keep me"})

    def test_failed_build_keeps_previous_archive(self):
        write(self.local / "slot.sav", b"good")
        self.build()
        before = self.archive.read_bytes()

        write(self.local / "slot.sav", b"newer")
        with patch("nosteam2steam.backup.archive.hash_archive_contents", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                self.build()
        self.assertEqual(self.archive.read_bytes(), before)
        self.assertEqual(list(self.archive.parent.glob(".*tmp*")), [], "temporary files are cleaned up")

    def test_file_type_and_exclude_list_are_honoured(self):
        write(self.local / "slot1.sav", b"1")
        write(self.local / "sub" / "slot2.SAV", b"2")
        write(self.local / "cache.tmp", b"x")
        write(self.local / "logs" / "debug.sav", b"log")
        spec = SaveSpec.from_metadata(self.local, folder_save=False, file_type="*.sav", exclude_list="logs")
        self.build(spec)
        with read_archive(self.archive) as contents:
            self.assertEqual(sorted(contents.files), ["slot1.sav", "sub/slot2.SAV"])

    def test_single_file_save_round_trip(self):
        save = self.local / "settings.ini"
        write(save, b"[cfg]")
        spec = SaveSpec.from_metadata(save, folder_save=False)
        self.build(spec)
        save.write_bytes(b"changed")
        self.assertTrue(restore_archive(self.archive, spec, take_snapshot=False).success)
        self.assertEqual(save.read_bytes(), b"[cfg]")

    def test_legacy_append_mode_archive_restores_newest_duplicate(self):
        # <= 2.0.1 appended new members, leaving several copies of the same name.
        write(self.archive, b"")
        self.archive.unlink()
        with py7zr.SevenZipFile(self.archive, "w") as z:
            z.writestr(b"old", "slot.sav")
        for content in (b"middle", b"newest"):
            with py7zr.SevenZipFile(self.archive, "a") as z:
                z.writestr(content, "slot.sav")
        write(self.local / "slot.sav", b"local")
        self.assertTrue(restore_archive(self.archive, self.spec(), take_snapshot=False).success)
        self.assertEqual((self.local / "slot.sav").read_bytes(), b"newest")

    def test_empty_files_are_preserved(self):
        write(self.local / "empty.flag", b"")
        write(self.local / "data.sav", b"d")
        self.build()
        (self.local / "empty.flag").unlink()
        self.assertTrue(restore_archive(self.archive, self.spec(), take_snapshot=False).success)
        self.assertTrue((self.local / "empty.flag").exists())

    def test_restore_takes_snapshot_of_local_save(self):
        from nosteam2steam.backup.snapshots import list_snapshots, restore_snapshot

        write(self.local / "slot.sav", b"from backup")
        self.build()
        write(self.local / "slot.sav", b"local progress")
        with patch("nosteam2steam.backup.snapshots.snapshots_root", return_value=self.tmp / "snapshots"):
            self.assertTrue(restore_archive(self.archive, self.spec(), game_name="Game").success)
            snapshots = list_snapshots("Game")
            self.assertEqual(len(snapshots), 1)
            self.assertTrue(restore_snapshot(snapshots[0]))
        self.assertEqual((self.local / "slot.sav").read_bytes(), b"local progress")

    def test_manifest_marks_new_layout(self):
        write(self.local / "slot.sav", b"x")
        self.build()
        with read_archive(self.archive) as contents:
            self.assertIn(LAYOUT_ELEMENT.encode(), contents.metadata_xml or b"")
            self.assertEqual(contents.layout_version, "2")

    def test_content_hash_matches_between_local_and_archive(self):
        write(self.local / "a.sav", b"a")
        write(self.local / "dir" / "b.sav", b"b")
        result = self.build()
        self.assertEqual(result.local_hash, result.archive_hash)
        self.assertEqual(hash_local_save(self.spec()), hash_archive_contents(self.archive, self.spec()))

        os.rename(self.local / "dir" / "b.sav", self.local / "dir" / "c.sav")
        self.assertNotEqual(hash_local_save(self.spec()), result.local_hash, "renames change the hash")


class TestPlanSync(unittest.TestCase):
    def record(self, local, backup):
        return {"hash_format": 2, "content_hash_local": local, "content_hash_backup": backup}

    def test_decision_table(self):
        rec = self.record("L0", "B0")
        cases = [
            ((None, None, rec), SyncAction.NOOP),
            ((None, "B0", rec), SyncAction.PULL),
            (("L0", None, rec), SyncAction.PUSH),
            (("X", "X", rec), SyncAction.NOOP),
            (("L1", "B0", rec), SyncAction.PUSH),
            (("L0", "B1", rec), SyncAction.PULL),
            (("L1", "B1", rec), SyncAction.CONFLICT),
            (("L0", "B0", rec), SyncAction.NOOP),
            (("L1", "B1", None), SyncAction.CONFLICT),
        ]
        for (local, backup, record), expected in cases:
            self.assertEqual(plan_sync(local, backup, record).action, expected, (local, backup, record))

    def test_legacy_records(self):
        legacy: SyncRecord = {"hash_backup": "old-b", "hash_local": "old-l"}
        cases = [
            ((False, False), SyncAction.PUSH),
            ((True, False), SyncAction.PUSH),
            ((False, True), SyncAction.PULL),
            ((True, True), SyncAction.CONFLICT),
        ]
        for changes, expected in cases:
            plan = plan_sync("L", "B", legacy, legacy_changes=lambda c=changes: c)
            self.assertEqual(plan.action, expected, changes)


class TestSyncSave(TempDirTestCase):
    def run_sync(self, record, resolver=None):
        return sync_save("Game", self.archive, self.spec(), META, record, resolver)

    def test_push_then_pull_cycle(self):
        write(self.local / "slot.sav", b"v1")
        build = self.build()
        record = {str(self.archive): make_record(None, "local", self.archive, build.local_hash, build.archive_hash)}

        write(self.local / "slot.sav", b"v2 local")
        self.assertEqual(self.run_sync(record).outcome, SyncOutcome.PUSHED)
        self.assertEqual(self.run_sync(record).outcome, SyncOutcome.UNCHANGED)

        # another device updates the backup
        other = self.tmp / "other_device"
        write(other / "slot.sav", b"v3 other device")
        build_archive(SaveSpec.from_metadata(other, folder_save=True), self.archive, xml_for_archive(META))
        self.assertEqual(self.run_sync(record).outcome, SyncOutcome.PULLED)
        self.assertEqual((self.local / "slot.sav").read_bytes(), b"v3 other device")
        self.assertEqual(self.run_sync(record).outcome, SyncOutcome.UNCHANGED)

    def test_conflict_resolver_choice_is_applied(self):
        write(self.local / "slot.sav", b"base")
        build = self.build()
        record = {str(self.archive): make_record(None, "local", self.archive, build.local_hash, build.archive_hash)}
        other = self.tmp / "other"
        write(other / "slot.sav", b"remote change")
        build_archive(SaveSpec.from_metadata(other, folder_save=True), self.archive, xml_for_archive(META))
        write(self.local / "slot.sav", b"local change")

        seen = []
        outcome = self.run_sync(record, resolver=lambda info: seen.append(info) or "local").outcome
        self.assertEqual(outcome, SyncOutcome.PUSHED)
        self.assertTrue(seen[0].local_changed and seen[0].backup_changed)
        with read_archive(self.archive) as contents:
            self.assertEqual(contents.files["slot.sav"].read_bytes(), b"local change")

    def test_legacy_record_unchanged_rewrites_backup_from_local(self):
        write(self.local / "slot.sav", b"synced")
        self.build()
        # Simulate a <= 2.0.1 archive holding stale data plus an old-style record.
        with py7zr.SevenZipFile(self.archive, "a") as z:
            z.writestr(b"stale", "slot.sav")
        record = {
            str(self.archive): {
                "last_sync": "2026-01-01T00:00:00",
                "hash_backup": compute_hash(self.archive),
                "hash_local": compute_hash(self.local),
            }
        }
        self.assertEqual(self.run_sync(record).outcome, SyncOutcome.PUSHED)
        with read_archive(self.archive) as contents:
            self.assertEqual(contents.files["slot.sav"].read_bytes(), b"synced")
        self.assertEqual(record[str(self.archive)]["hash_format"], 2)

    def test_cached_archive_hash_avoids_decompression(self):
        write(self.local / "slot.sav", b"v1")
        build = self.build()
        record = {str(self.archive): make_record(None, "local", self.archive, build.local_hash, build.archive_hash)}
        with patch("nosteam2steam.backup.sync.hash_archive_contents") as mock_hash:
            self.assertEqual(self.run_sync(record).outcome, SyncOutcome.UNCHANGED)
            mock_hash.assert_not_called()


class TestCliSyncSaves(unittest.TestCase):
    def test_sync_saves_flag_runs_headless_sync_instead_of_menu(self):
        from nosteam2steam import app

        report = {"synced": 1, "created": 0, "pushed": 0, "pulled": 0, "conflicts": ["Celeste"], "failed": []}
        with patch("nosteam2steam.app.run_sync", return_value=report) as mock_sync, patch(
            "nosteam2steam.backup.manager.show_sync_options_dialog"
        ) as mock_menu:
            app.main(["--sync-saves", "--quiet"])
        mock_sync.assert_called_once_with()
        mock_menu.assert_not_called()



class TestInventoryFreshness(TempDirTestCase):
    """The cached inventory must notice archives that arrive from another device."""

    def setUp(self):
        super().setUp()
        from nosteam2steam.user_state import UserStateDatabase

        self.db = UserStateDatabase(str(self.tmp / "state.sqlite3"), auto_migrate=False)
        self.backups = self.tmp / "backups"
        patcher = patch("nosteam2steam.backup.inventory.get_backups_directory", return_value=self.backups)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.db.close()
        super().tearDown()

    def add_game(self, name: str, mtime=None) -> Path:
        save = self.tmp / "saves" / name
        write(save / "slot.sav", name.encode())
        archive = self.backups / name / f"{name}.7z"
        build_archive(
            SaveSpec.from_metadata(save, folder_save=True), archive, xml_for_archive({**META, "game_name": name})
        )
        if mtime is not None:
            os.utime(archive, (mtime, mtime))
        return archive

    def load(self):
        from nosteam2steam.backup.inventory import load_games_backup_inventory

        return load_games_backup_inventory(self.db) or {}

    def test_synced_archive_with_old_mtime_is_picked_up(self):
        self.add_game("First")
        self.assertEqual(set(self.load()), {"First"})

        # Unrelated database write after the inventory was built, flushed into the main
        # database file by a WAL checkpoint (so the database file gets a newer mtime)...
        self.db.save_sync_records({"First": {}})
        self.db.get_connection().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        # ...then an archive arrives through Syncthing, keeping its original, older mtime.
        self.add_game("Second", mtime=1_000_000_000)

        self.assertEqual(set(self.load()), {"First", "Second"})

    def test_unchanged_folder_reuses_cached_inventory(self):
        self.add_game("First")
        self.load()
        with patch("nosteam2steam.backup.inventory.generate_games_inventory") as regenerate:
            self.assertEqual(set(self.load()), {"First"})
        regenerate.assert_not_called()

    def test_modified_archive_invalidates_cache(self):
        archive = self.add_game("First")
        self.load()
        os.utime(archive, ns=(archive.stat().st_atime_ns, archive.stat().st_mtime_ns + 1))
        with patch(
            "nosteam2steam.backup.inventory.generate_games_inventory", return_value={"First": []}
        ) as regenerate:
            self.load()
        regenerate.assert_called_once()


class TestMissingBackupCreation(TempDirTestCase):
    """Creating a "missing" backup must never overwrite an intact archive already on disk."""

    def create(self):
        from nosteam2steam.backup.creator import create_backup_gbm

        config_save = {
            "physical_path": str(self.local),
            "original_path": "<winAppData>/Game",
            "meta_path": "<winAppData>/Game",
        }
        with patch("nosteam2steam.backup.creator._record_gbm_history"):
            return create_backup_gbm("Game", config_save, "game.exe", self.tmp / "backups")

    def test_intact_archive_is_not_overwritten(self):
        from nosteam2steam.backup.creator import ExistingBackupError

        write(self.local / "slot.sav", b"other device progress")
        archive = Path(self.create()["backup_file"])
        before = archive.read_bytes()

        write(self.local / "slot.sav", b"older local save")
        with self.assertRaises(ExistingBackupError):
            self.create()
        self.assertEqual(archive.read_bytes(), before)

    def test_damaged_archive_is_replaced_and_kept_as_previous_version(self):
        write(self.local / "slot.sav", b"v1")
        archive = Path(self.create()["backup_file"])
        archive.write_bytes(b"truncated")

        self.create()
        with read_archive(archive) as contents:
            self.assertEqual(contents.files["slot.sav"].read_bytes(), b"v1")
        self.assertEqual(Path(f"{archive}.bak").read_bytes(), b"truncated")

    def test_run_sync_rebuilds_outdated_inventory_and_syncs_instead(self):
        from nosteam2steam.backup import manager
        from nosteam2steam.backup.creator import ExistingBackupError

        game = {"Game": {"app_id_short": "123"}}
        with patch.object(manager, "load_games_mapping", return_value=game), patch.object(
            manager, "load_games_backup_inventory", return_value={}
        ), patch.object(manager, "load_sync_record", return_value={}), patch.object(
            manager, "save_sync_record"
        ), patch.object(
            manager, "verify_and_create_missing_backup", side_effect=ExistingBackupError(self.archive)
        ), patch.object(
            manager, "generate_games_inventory", return_value={"Game": [{}]}
        ) as rebuild, patch.object(manager, "_sync_game") as sync_game:
            report = manager.run_sync(backups_path=self.tmp / "backups", interactive=False)

        rebuild.assert_called_once()
        sync_game.assert_called_once()
        self.assertEqual(report["created"], 0)
        self.assertEqual(report["failed"], [])


class TestSyncthingConflictCopies(TestInventoryFreshness):
    def add_conflict_copy(self, name: str) -> Path:
        archive = self.backups / name / f"{name}.7z"
        copy = archive.with_name(f"{name}.sync-conflict-20261213-101010-ABCDEFG.7z")
        copy.write_bytes(archive.read_bytes())
        newer = archive.stat().st_mtime + 60  # newer than the real archive
        os.utime(copy, (newer, newer))
        return copy

    def test_conflict_copy_is_not_an_inventory_backup(self):
        self.add_game("First")
        copy = self.add_conflict_copy("First")
        entries = self.load()["First"]
        self.assertEqual([list(e["7z_files"]) for e in entries], [["First.7z"]])

        from nosteam2steam.backup.inventory import find_sync_conflict_copies

        self.assertEqual(find_sync_conflict_copies(self.backups), [copy])

    def test_run_sync_reports_conflict_copies(self):
        from nosteam2steam.backup import manager

        self.add_game("First")
        self.add_conflict_copy("First")
        with patch.object(manager, "load_games_mapping", return_value={"Other": {}}), patch.object(
            manager, "verify_and_create_missing_backup", return_value=False
        ):
            report = manager.run_sync(db=self.db, backups_path=self.backups, interactive=False)
        self.assertEqual(report["conflict_copies"], ["First/First.sync-conflict-20261213-101010-ABCDEFG.7z"])

    def test_rollback_candidates_skip_conflict_copies(self):
        from nosteam2steam.backup.archive import rotate_versions
        from nosteam2steam.backup.restore import list_rollback_candidates

        archive = self.add_game("First")
        rotate_versions(archive)
        copy = self.add_conflict_copy("First")
        rotate_versions(copy)
        self.assertEqual(list_rollback_candidates(self.backups), [archive])


class TestStagingOutsideSyncedFolder(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.stage = self.tmp / "app-tmp"
        self.stage.mkdir()
        patcher = patch("nosteam2steam.backup.archive.staging_root", return_value=self.stage)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_archive_is_staged_in_app_dir_and_folder_only_holds_final_files(self):
        from nosteam2steam.backup import archive as archive_module

        staged_paths = []
        real_install = archive_module.install_file

        def spy(staged, target):
            staged_paths.append(Path(staged))
            real_install(staged, target)

        write(self.local / "slot.sav", b"v1")
        with patch.object(archive_module, "install_file", side_effect=spy):
            self.build()
            write(self.local / "slot.sav", b"v2")
            self.build()

        self.assertTrue(staged_paths)
        self.assertTrue(all(p.parent == self.stage for p in staged_paths))
        self.assertEqual(sorted(p.name for p in self.archive.parent.iterdir()), ["Game.7z", "Game.7z.bak"])
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_cross_mount_rename_falls_back_to_a_sibling_copy(self):
        import errno

        real_replace = os.replace
        calls = []

        def replace(src, dst):
            calls.append(Path(src))
            if Path(src).parent == self.stage:
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            return real_replace(src, dst)

        write(self.local / "slot.sav", b"v1")
        with patch("os.replace", side_effect=replace):
            self.build()

        with read_archive(self.archive) as contents:
            self.assertEqual(contents.files["slot.sav"].read_bytes(), b"v1")
        self.assertTrue(any(p.parent == self.archive.parent for p in calls))
        self.assertEqual(list(self.stage.iterdir()), [])
        self.assertEqual([p.name for p in self.archive.parent.iterdir()], ["Game.7z"])


class TestSnapshotPruning(TempDirTestCase):
    def make(self, stamp: str, size: int) -> Path:
        archive = self.tmp / "snaps" / f"{stamp}.7z"
        write(archive, b"x" * size)
        archive.with_suffix(".json").write_text("{}")
        return archive

    def remaining(self):
        return sorted(p.stem for p in (self.tmp / "snaps").glob("*.7z"))

    def test_keeps_newest_count(self):
        from nosteam2steam.backup.snapshots import _prune

        for stamp in ("1", "2", "3", "4"):
            self.make(stamp, 10)
        _prune(self.tmp / "snaps", keep=2, max_bytes=1000)
        self.assertEqual(self.remaining(), ["3", "4"])
        self.assertEqual(sorted(p.stem for p in (self.tmp / "snaps").glob("*.json")), ["3", "4"])

    def test_byte_budget_drops_older_snapshots_but_never_the_newest(self):
        from nosteam2steam.backup.snapshots import _prune

        self.make("1", 10)
        self.make("2", 60)
        self.make("3", 50)
        _prune(self.tmp / "snaps", keep=5, max_bytes=100)
        self.assertEqual(self.remaining(), ["3"])

        self.make("4", 500)  # larger than the whole budget on its own
        _prune(self.tmp / "snaps", keep=5, max_bytes=100)
        self.assertEqual(self.remaining(), ["4"])


class TestArchiveCompression(TempDirTestCase):
    def test_archives_use_plain_lzma2_without_the_x86_filter(self):
        write(self.local / "slot.sav", b"save data " * 1000)
        self.build()

        with py7zr.SevenZipFile(self.archive, "r") as z:
            self.assertEqual(z.archiveinfo().method_names, ["LZMA2"])
        with read_archive(self.archive) as contents:
            self.assertEqual(contents.files["slot.sav"].read_bytes(), b"save data " * 1000)

    def test_manifest_is_the_first_member(self):
        write(self.local / "slot.sav", b"slot")
        self.build()
        with py7zr.SevenZipFile(self.archive, "r") as z:
            self.assertEqual(z.getnames()[0], ARCHIVE_METADATA_NAME)
        self.assertIsNotNone(read_manifest_xml(self.archive))


class TestStreamingArchiveHash(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.stage = self.tmp / "app-tmp"
        self.stage.mkdir()
        patcher = patch("nosteam2steam.backup.archive.staging_root", return_value=self.stage)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_archive_hash_matches_local_hash_without_writing_to_disk(self):
        write(self.local / "slot.sav", b"slot")
        write(self.local / "profiles/p1/b.sav", b"b" * 5000)
        write(self.local / "empty.flag", b"")
        result = self.build()
        self.assertEqual(result.archive_hash, hash_local_save(self.spec()))

        with patch("nosteam2steam.backup.archive.read_archive", side_effect=AssertionError("extracted to disk")):
            self.assertEqual(hash_archive_contents(self.archive, self.spec()), result.local_hash)
        self.assertEqual(list(self.stage.iterdir()), [])

    def test_hash_uses_the_newest_copy_of_repeated_members(self):
        write(self.local / "slot.sav", b"newest")
        expected = hash_local_save(self.spec())
        self.archive.parent.mkdir(parents=True)
        with py7zr.SevenZipFile(self.archive, "w") as z:
            z.writestr(b"old", "slot.sav")
        with py7zr.SevenZipFile(self.archive, "a") as z:
            z.writestr(b"newest", "slot.sav")
        self.assertEqual(hash_archive_contents(self.archive, self.spec()), expected)

    def test_registry_text_is_part_of_the_hash(self):
        spec = SaveSpec.from_metadata(self.tmp, original_path="<winreg>HKCU\\Software\\Game", pfx_dir=self.tmp)
        self.archive.parent.mkdir(parents=True)
        hashes = []
        for text in ("[Software\\\\Game] 1700000000\n\"a\"=\"1\"\n", "[Software\\\\Game] 1800000000\n\"a\"=\"2\"\n"):
            with py7zr.SevenZipFile(self.archive, "w") as z:
                z.writestr(text.encode(), ARCHIVE_REGISTRY_NAME)
            with read_archive(self.archive) as contents:
                expected = compute_content_hash([], contents.registry_text)
            self.assertIsNotNone(expected)
            self.assertEqual(hash_archive_contents(self.archive, spec), expected)
            hashes.append(expected)
        self.assertNotEqual(hashes[0], hashes[1])

    def test_corrupted_data_raises_instead_of_hashing(self):
        write(self.local / "slot.sav", os.urandom(200_000))
        self.build()
        data = bytearray(self.archive.read_bytes())
        data[len(data) // 2] ^= 0xFF
        self.archive.write_bytes(bytes(data))
        with self.assertRaises(ArchiveError):
            hash_archive_contents(self.archive, self.spec())


class TestDifferentialRestore(TempDirTestCase):
    def setUp(self):
        super().setUp()
        patcher = patch("nosteam2steam.backup.snapshots.snapshots_root", return_value=self.tmp / "snapshots")
        patcher.start()
        self.addCleanup(patcher.stop)

    def snapshots(self):
        from nosteam2steam.backup.snapshots import list_snapshots

        return list_snapshots("Game")

    def test_only_differing_files_are_written_and_snapshotted(self):
        write(self.local / "big.sav", b"unchanged" * 1000)
        write(self.local / "slot.sav", b"from backup")
        write(self.local / "gone.sav", b"removed later on the other device")
        self.build()
        (self.local / "gone.sav").unlink()
        self.build()
        write(self.local / "slot.sav", b"local progress")
        write(self.local / "gone.sav", b"local only")
        os.utime(self.local / "big.sav", ns=(1_000_000_000, 1_000_000_000))

        result = restore_archive(self.archive, self.spec(), game_name="Game")

        self.assertTrue(result.success)
        self.assertEqual(result.restored_files, 1)
        self.assertEqual(tree(self.local), {"big.sav": b"unchanged" * 1000, "slot.sav": b"from backup"})
        self.assertEqual((self.local / "big.sav").stat().st_mtime_ns, 1_000_000_000)
        snapshots = self.snapshots()
        self.assertEqual(len(snapshots), 1)
        self.assertTrue(snapshots[0].partial)
        with read_archive(snapshots[0].archive) as contents:
            self.assertEqual(sorted(contents.files), ["gone.sav", "slot.sav"])

    def test_rolling_back_a_partial_snapshot_undoes_the_restore(self):
        from nosteam2steam.backup.snapshots import restore_snapshot

        write(self.local / "keep.sav", b"same")
        write(self.local / "slot.sav", b"from backup")
        write(self.local / "new.sav", b"created by the restore")
        self.build()
        (self.local / "new.sav").unlink()
        write(self.local / "slot.sav", b"local progress")
        write(self.local / "local_only.sav", b"mine")
        before = tree(self.local)

        self.assertTrue(restore_archive(self.archive, self.spec(), game_name="Game").success)
        self.assertNotEqual(tree(self.local), before)
        snapshot = self.snapshots()[0]
        self.assertEqual(snapshot.created, ("new.sav",))

        self.assertTrue(restore_snapshot(snapshot))
        self.assertEqual(tree(self.local), before)

    def test_identical_save_writes_nothing_and_takes_no_snapshot(self):
        write(self.local / "slot.sav", b"same")
        self.build()
        result = restore_archive(self.archive, self.spec(), game_name="Game")
        self.assertTrue(result.success)
        self.assertEqual(result.restored_files, 0)
        self.assertIsNone(result.snapshot_path)
        self.assertEqual(self.snapshots(), [])

    def test_partial_snapshot_fails_rather_than_leave_a_file_out(self):
        from nosteam2steam.backup.snapshots import create_snapshot

        write(self.local / "slot.sav", b"x")
        self.assertIsNone(create_snapshot(self.spec(), "Game", only={"slot.sav", "not_in_set.sav"}))
        self.assertEqual(self.snapshots(), [])

    def test_paths_outside_the_save_folder_are_refused(self):
        outside = self.tmp / "outside.txt"
        write(outside, b"not a save")
        write(self.local / "slot.sav", b"x")
        self.build()
        with self.assertRaises(ValueError):
            self.spec().local_path_for("../outside.txt")
        rel_to_outside = "/".join([".."] * len(self.local.relative_to(self.tmp).parts)) + "/outside.txt"
        result = restore_archive(self.archive, self.spec(), take_snapshot=False, remove=[rel_to_outside])
        self.assertFalse(result.success)
        self.assertEqual(outside.read_bytes(), b"not a save")

    def test_restore_that_only_adds_files_needs_no_snapshot(self):
        write(self.local / "slot.sav", b"same")
        write(self.local / "extra.sav", b"new on the other device")
        self.build()
        (self.local / "extra.sav").unlink()
        result = restore_archive(self.archive, self.spec(), game_name="Game")
        self.assertTrue(result.success)
        self.assertIsNone(result.snapshot_path)
        self.assertEqual(tree(self.local), {"slot.sav": b"same", "extra.sav": b"new on the other device"})


if __name__ == "__main__":
    unittest.main()


class TestBackupOfAGameNamedOtherwise(TestInventoryFreshness):
    """A GBM archive carries GBM's name for the game, which can differ from the name the
    game is registered under (Lutris': "Baldur's Gate 3" / GBM's "Baldur's Gate III")."""

    def setUp(self):
        super().setUp()
        exe = self.tmp / "Games" / "BG3" / "bin" / "bg3.exe"
        write(exe, b"MZ")
        self.save = exe.parent / "save"
        write(self.save / "slot.sav", b"v1")
        gbm = {
            "original_name": "Baldur's Gate III",
            "GBM_ID": "bg3-gbm-id",
            "ProcessName": "bg3",
            "windows_path": "save",
            "is_folder": True,
            "FileType": "",
            "ExcludeList": "",
            "OS": 1,
            "Tags": [],
        }
        self.mapping = {
            "Baldur's Gate 3": {"app_id_short": "123", "exe_path": str(exe), "install_dir": "BG3", "gbm_config": gbm}
        }

    def sync(self):
        from nosteam2steam.backup import manager

        with patch.object(manager, "load_games_mapping", return_value=self.mapping), patch(
            "nosteam2steam.backup.creator.get_backups_directory", return_value=self.backups
        ), patch("nosteam2steam.backup.creator._record_gbm_history"):
            return manager.run_sync(db=self.db, backups_path=self.backups, interactive=False)

    def test_later_runs_synchronize_with_the_archive_created_under_the_gbm_name(self):
        self.assertEqual(self.sync()["created"], 1)
        archive = self.backups / "Baldur's Gate III" / "Baldur's Gate III.7z"
        self.assertTrue(archive.exists())

        write(self.save / "slot.sav", b"v2")
        report = self.sync()
        self.assertEqual((report["failed"], report["pushed"], report["created"]), ([], 1, 0))
        with read_archive(archive) as contents:
            self.assertEqual(contents.files["slot.sav"].read_bytes(), b"v2")

        report = self.sync()
        self.assertEqual((report["failed"], report["synced"]), ([], 1))

    def test_a_renamed_game_finds_its_archive_by_the_recorded_configuration_id(self):
        from nosteam2steam.backup.inventory import find_inventory_name

        archive = self.add_game("Old Title")  # config_id "cfg" (META)
        inventory = self.load()
        self.assertIsNone(find_inventory_name("New Title", {"install_dir": "Folder"}, inventory, self.db))
        self.db.record_id_association("Folder", "gbm_config", "cfg")
        self.assertEqual(find_inventory_name("New Title", {"install_dir": "Folder"}, inventory, self.db), "Old Title")
        # A similar name alone is not enough: it could be another game.
        self.assertIsNone(find_inventory_name("old title", {}, inventory, self.db))
        self.assertTrue(archive.exists())

    def test_lost_saves_search_skips_a_game_whose_archive_has_the_gbm_name(self):
        from nosteam2steam.backup import lost_saves

        self.sync()
        with patch.object(lost_saves, "load_games_mapping", return_value=self.mapping), patch.object(
            lost_saves, "_restore_via_historical", return_value=(False, [])
        ) as historical:
            lost_saves.restore_lost_saves(db=self.db, backups_path=self.backups, search_mode="historical")
        historical.assert_not_called()
