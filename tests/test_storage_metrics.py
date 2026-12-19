"""Unit and integration tests for Storage Metrics & Audit subsystem."""

import argparse
from pathlib import Path
from unittest.mock import MagicMock, patch

from nosteam2steam.app import _run_storage_cli_commands
from nosteam2steam.storage.metrics import (
    BackupGameMetric,
    StorageAuditor,
    StorageAuditReport,
    collect_backup_metrics,
)
from nosteam2steam.storage.orphan_inspector import PrefixInfo


def test_collect_backup_metrics(tmp_path: Path):
    backups_dir = tmp_path / "Backups"
    backups_dir.mkdir()

    # Game 1: 2 archives
    game1_dir = backups_dir / "Hades [123]"
    game1_dir.mkdir()
    (game1_dir / "Hades.7z").write_bytes(b"a" * 1500)
    (game1_dir / "Hades_v2.7z").write_bytes(b"b" * 2500)
    (game1_dir / "Hades.7z.bak").write_bytes(b"c" * 1000)

    # Game 2: 1 archive
    game2_dir = backups_dir / "Dead Weight [456]"
    game2_dir.mkdir()
    (game2_dir / "Dead Weight.7z").write_bytes(b"d" * 3000)

    # Empty folder -> ignored
    (backups_dir / "Empty [789]").mkdir()

    metrics = collect_backup_metrics(backups_dir)
    assert len(metrics) == 2
    by_name = {m.game_name: m for m in metrics}

    hades = by_name["Hades [123]"]
    assert hades.archive_count == 2
    assert hades.total_bytes == 5000
    assert hades.has_rollback is True

    dw = by_name["Dead Weight [456]"]
    assert dw.archive_count == 1
    assert dw.total_bytes == 3000
    assert dw.has_rollback is False


def test_storage_auditor_report_generation(tmp_path: Path):
    backups_dir = tmp_path / "Backups"
    backups_dir.mkdir()
    gdir = backups_dir / "Game [1]"
    gdir.mkdir()
    (gdir / "save.7z").write_bytes(b"0" * 2000)

    steam_root = tmp_path / "steam_root"
    compat_dir = steam_root / "steamapps" / "compatdata"
    compat_dir.mkdir(parents=True)

    # Active prefix (Valve runtime)
    active_dir = compat_dir / "1493710"
    active_dir.mkdir()
    (active_dir / "data.bin").write_bytes(b"1" * 8000)

    # Orphan prefix
    orphan_dir = compat_dir / "99999"
    orphan_dir.mkdir()
    (orphan_dir / "data.bin").write_bytes(b"2" * 2000)

    auditor = StorageAuditor(steam_root=steam_root, backups_dir=backups_dir)
    auditor.inspector.library_folders = [steam_root]
    auditor.inspector.compatdata_dirs = [compat_dir]

    report = auditor.generate_report()

    assert report.total_backup_bytes == 2000
    assert report.total_backup_archives == 1
    assert len(report.active_prefixes) == 1
    assert len(report.orphan_prefixes) == 1
    assert report.total_active_prefix_bytes == 8000
    assert report.total_orphan_prefix_bytes == 2000
    # waste_pct = 2000 / (8000 + 2000) * 100 = 20.0%
    assert abs(report.waste_percentage - 20.0) < 0.01
    assert report.total_managed_bytes == 2000 + 8000 + 2000  # 12000


def test_storage_auditor_format_text_report(tmp_path: Path):
    auditor = StorageAuditor(steam_root=tmp_path / "steam", backups_dir=tmp_path / "backups")
    report = StorageAuditReport(
        backup_games=[
            BackupGameMetric(
                game_name="TestGame",
                archive_count=2,
                total_bytes=1048576,
                latest_timestamp=1700000000.0,
                has_rollback=True,
            )
        ],
        total_backup_bytes=1048576,
        total_backup_archives=2,
        total_bak_bytes=524288,
        total_bak_archives=1,
        all_prefixes=[],
        active_prefixes=[],
        orphan_prefixes=[
            PrefixInfo(
                appid="88888",
                path=Path("/steam/compatdata/88888"),
                size_bytes=5242880,
                is_active=False,
                protection_reason=None,
                last_modified=1700000000.0,
            )
        ],
        total_active_prefix_bytes=0,
        total_orphan_prefix_bytes=5242880,
        waste_percentage=100.0,
        total_managed_bytes=1048576 + 5242880,
    )

    formatted = auditor.format_text_report(report)
    assert "STORAGE METRICS & AUDIT REPORT" in formatted
    assert "[1] SAVE GAME BACKUPS" in formatted
    assert "TestGame" in formatted
    assert "[2] PROTON COMPATDATA PREFIXES" in formatted
    assert "AppID 88888" in formatted
    assert "[3] GLOBAL STORAGE BALANCE" in formatted


def test_cli_storage_audit_flag(capsys):
    args = argparse.Namespace(storage_audit=True, inspect_orphans=False, clean_orphans=False)
    with patch("nosteam2steam.storage.StorageAuditor.generate_report") as mock_report, \
         patch("nosteam2steam.storage.StorageAuditor.format_text_report", return_value="MOCK REPORT"):
        mock_report.return_value = None
        result = _run_storage_cli_commands(args)
        assert result is True
        captured = capsys.readouterr()
        assert "MOCK REPORT" in captured.out


def test_cli_inspect_orphans_flag(capsys):
    args = argparse.Namespace(storage_audit=False, inspect_orphans=True, clean_orphans=False)
    with patch("nosteam2steam.storage.OrphanPrefixInspector.get_orphan_prefixes", return_value=[]):
        result = _run_storage_cli_commands(args)
        assert result is True
        captured = capsys.readouterr()
        assert "No orphan Proton prefixes detected." in captured.out


def test_verify_archive_integrity(tmp_path: Path):
    import py7zr

    from nosteam2steam.storage.metrics import verify_archive_integrity

    # Valid archive
    valid_7z = tmp_path / "valid.7z"
    with py7zr.SevenZipFile(valid_7z, mode="w") as z:
        dummy_file = tmp_path / "data.txt"
        dummy_file.write_text("valid content")
        z.write(dummy_file, "data.txt")

    assert verify_archive_integrity(valid_7z) is True

    # Corrupt archive
    corrupt_7z = tmp_path / "corrupt.7z"
    corrupt_7z.write_bytes(b"not a valid 7z header")
    assert verify_archive_integrity(corrupt_7z) is False

    # Missing archive
    assert verify_archive_integrity(tmp_path / "missing.7z") is False


def test_collect_bak_candidates_and_purge(tmp_path: Path):
    import py7zr

    from nosteam2steam.storage.metrics import (
        collect_bak_candidates,
        purge_verified_baks,
    )

    backups_dir = tmp_path / "Backups"
    backups_dir.mkdir()

    # Game 1: Valid .7z with .bak
    g1 = backups_dir / "Game1 [1]"
    g1.mkdir()
    valid_7z = g1 / "save.7z"
    with py7zr.SevenZipFile(valid_7z, mode="w") as z:
        df = tmp_path / "data.txt"
        df.write_text("content")
        z.write(df, "data.txt")
    bak_valid = g1 / "save.7z.bak"
    bak_valid.write_bytes(b"old snapshot" * 10)

    # Game 2: Corrupted .7z with .bak
    g2 = backups_dir / "Game2 [2]"
    g2.mkdir()
    corrupt_7z = g2 / "save.7z"
    corrupt_7z.write_bytes(b"bad 7z data")
    bak_corrupt = g2 / "save.7z.bak"
    bak_corrupt.write_bytes(b"essential backup" * 10)

    # Game 3: Missing primary .7z with .bak
    g3 = backups_dir / "Game3 [3]"
    g3.mkdir()
    bak_missing = g3 / "save.7z.bak"
    bak_missing.write_bytes(b"orphaned snapshot" * 10)

    candidates = collect_bak_candidates(backups_dir)
    assert len(candidates) == 3

    by_game = {c.game_name: c for c in candidates}
    assert by_game["Game1 [1]"].primary_is_valid is True
    assert by_game["Game2 [2]"].primary_is_valid is False
    assert by_game["Game3 [3]"].primary_is_valid is False

    # Purge only verified
    deleted_count, freed_bytes = purge_verified_baks(candidates)
    assert deleted_count == 1
    assert freed_bytes == len(b"old snapshot" * 10)

    # Game 1 .bak was deleted
    assert not bak_valid.exists()
    # Game 2 and Game 3 .bak were safely preserved
    assert bak_corrupt.exists()
    assert bak_missing.exists()


def test_cli_purge_bak_flag(capsys):
    args = argparse.Namespace(
        storage_audit=False,
        inspect_orphans=False,
        clean_orphans=False,
        purge_bak=True,
    )
    with patch("nosteam2steam.storage.metrics.collect_bak_candidates", return_value=[]):
        result = _run_storage_cli_commands(args)
        assert result is True
        captured = capsys.readouterr()
        assert "No rollback snapshots (.bak) found." in captured.out


def test_cli_clean_orphans_flag_no_orphans(capsys):
    args = argparse.Namespace(
        storage_audit=False,
        inspect_orphans=False,
        clean_orphans=True,
        purge_bak=False,
    )
    with patch("nosteam2steam.storage.OrphanPrefixInspector.get_orphan_prefixes", return_value=[]):
        result = _run_storage_cli_commands(args)
        assert result is True
        captured = capsys.readouterr()
        assert "No orphan Proton prefixes detected." in captured.out


def test_cli_clean_orphans_flag_non_interactive_aborts(capsys):
    args = argparse.Namespace(
        storage_audit=False,
        inspect_orphans=False,
        clean_orphans=True,
        purge_bak=False,
    )
    from nosteam2steam.storage.orphan_inspector import PrefixInfo

    fake_orphan = PrefixInfo(
        path=Path("/tmp/pfx/12345"),
        appid="12345",
        is_active=False,
        size_bytes=1024,
        protection_reason=None,
        last_modified=0.0,
    )
    with patch("nosteam2steam.storage.OrphanPrefixInspector.get_orphan_prefixes", return_value=[fake_orphan]), \
         patch("sys.stdin.isatty", return_value=False):
        result = _run_storage_cli_commands(args)
        assert result is True
        captured = capsys.readouterr()
        assert "Non-interactive shell detected: aborting deletion for safety." in captured.out


def test_cli_clean_orphans_flag_with_confirmation(capsys):
    args = argparse.Namespace(
        storage_audit=False,
        inspect_orphans=False,
        clean_orphans=True,
        purge_bak=False,
    )
    from nosteam2steam.storage.orphan_inspector import PrefixInfo

    fake_orphan = PrefixInfo(
        path=Path("/tmp/pfx/12345"),
        appid="12345",
        is_active=False,
        size_bytes=1024,
        protection_reason=None,
        last_modified=0.0,
    )
    with patch("nosteam2steam.storage.OrphanPrefixInspector.get_orphan_prefixes", return_value=[fake_orphan]), \
         patch("sys.stdin.isatty", return_value=True), \
         patch("builtins.input", return_value="yes"), \
         patch("nosteam2steam.storage.OrphanPrefixInspector.clean_all_orphans", return_value=(1, 1024)):
        result = _run_storage_cli_commands(args)
        assert result is True
        captured = capsys.readouterr()
        assert "Successfully cleaned 1 prefix(es)" in captured.out



def test_interactive_storage_audit_flow():
    from nosteam2steam.storage.metrics import interactive_storage_audit

    with patch("nosteam2steam.ui.progress_dialog"), \
         patch("nosteam2steam.storage.StorageAuditor.generate_report") as mock_report, \
         patch("nosteam2steam.storage.StorageAuditor.format_text_report", return_value="REPORT"), \
         patch("nosteam2steam.ui.show_text_info") as mock_text_info, \
         patch("nosteam2steam.ui.ask_question", return_value=False):
        mock_report.return_value = MagicMock(orphan_prefixes=[], total_bak_archives=0)
        interactive_storage_audit()
        mock_text_info.assert_called_once()


def test_interactive_purge_baks_flow(tmp_path: Path):
    from nosteam2steam.storage.metrics import BakCandidateInfo, interactive_purge_baks

    candidate = BakCandidateInfo(
        game_name="GameA",
        primary_7z_path=tmp_path / "GameA.7z",
        bak_path=tmp_path / "GameA.7z.bak",
        bak_size_bytes=512,
        primary_is_valid=True,
    )
    with patch("nosteam2steam.ui.progress_dialog"), \
         patch("nosteam2steam.storage.metrics.collect_bak_candidates", return_value=[candidate]), \
         patch("nosteam2steam.ui.ask_question", return_value=True), \
         patch("nosteam2steam.storage.metrics.purge_verified_baks", return_value=(1, 512)), \
         patch("nosteam2steam.ui.show_info") as mock_info:
        interactive_purge_baks(backups_dir=tmp_path)
        mock_info.assert_called_once()


def test_show_storage_menu_options_and_exit():
    from nosteam2steam.storage.menu import _dispatch_storage_option, show_storage_menu

    with patch("nosteam2steam.storage.menu.interactive_storage_audit") as m1:
        _dispatch_storage_option("1")
        m1.assert_called_once()

    with patch("nosteam2steam.storage.menu.interactive_orphan_inspector") as m2:
        _dispatch_storage_option("2")
        m2.assert_called_once()

    with patch("nosteam2steam.storage.menu.interactive_purge_baks") as m3:
        _dispatch_storage_option("3")
        m3.assert_called_once()

    # Exiting with "4" or None
    with patch("nosteam2steam.ui.show_menu", side_effect=["4"]):
        show_storage_menu()

    with patch("nosteam2steam.ui.show_menu", side_effect=[None]):
        show_storage_menu()




