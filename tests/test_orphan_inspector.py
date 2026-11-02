"""Unit and integration tests for Orphan Proton Prefix Inspector subsystem."""

from pathlib import Path
from unittest.mock import patch

from nosteam2steam.steam.ids import generate_short_app_id
from nosteam2steam.steam.vdf_binary import write_object
from nosteam2steam.storage.orphan_inspector import (
    OrphanPrefixInspector,
    PrefixInfo,
    _extract_shortcut_ids,
    _get_installed_steam_appids,
    _get_shortcuts_appids_from_userdata,
    calculate_dir_size,
    format_bytes_human,
)


def test_format_bytes_human():
    assert format_bytes_human(500) == "500.00 B"
    assert format_bytes_human(1024) == "1.00 KiB"
    assert format_bytes_human(1024 * 1024) == "1.00 MiB"
    assert format_bytes_human(1024 * 1024 * 1024) == "1.00 GiB"
    assert format_bytes_human(1024 * 1024 * 1024 * 1024) == "1.00 TiB"


def test_calculate_dir_size_with_files_and_symlinks(tmp_path: Path):
    test_dir = tmp_path / "prefix"
    test_dir.mkdir()
    (test_dir / "file1.bin").write_bytes(b"a" * 1000)

    sub = test_dir / "sub"
    sub.mkdir()
    (sub / "file2.bin").write_bytes(b"b" * 2000)

    # Symlink to outside file should not be counted or followed recursively
    outside_file = tmp_path / "outside.bin"
    outside_file.write_bytes(b"c" * 5000)
    try:
        (test_dir / "symlink.bin").symlink_to(outside_file)
    except OSError:
        pass

    size = calculate_dir_size(test_dir)
    assert size == 3000


def test_get_installed_steam_appids(tmp_path: Path):
    lib1 = tmp_path / "lib1"
    steamapps1 = lib1 / "steamapps"
    steamapps1.mkdir(parents=True)
    (steamapps1 / "appmanifest_108600.acf").write_text("AppState {}")
    (steamapps1 / "appmanifest_292030.acf").write_text("AppState {}")
    (steamapps1 / "other_file.txt").write_text("irrelevant")

    lib2 = tmp_path / "lib2"
    steamapps2 = lib2 / "steamapps"
    steamapps2.mkdir(parents=True)
    (steamapps2 / "appmanifest_590380.acf").write_text("AppState {}")

    appids = _get_installed_steam_appids([lib1, lib2])
    assert appids == {"108600", "292030", "590380"}


def test_extract_shortcut_ids():
    entry = {
        "appid": 12345678,
        "AppName": "My Game",
        "Exe": "/path/to/mygame.exe",
        "DevkitGameID": "devkit_99",
    }
    ids = _extract_shortcut_ids(entry)
    expected_short = generate_short_app_id("/path/to/mygame.exe", "My Game")
    assert expected_short in ids
    assert "12345678" in ids
    assert "devkit_99" in ids


def test_get_shortcuts_appids_from_multi_account_userdata(tmp_path: Path):
    userdata = tmp_path / "userdata"

    # Account 1
    acc1_cfg = userdata / "111111" / "config"
    acc1_cfg.mkdir(parents=True)
    vdf1 = acc1_cfg / "shortcuts.vdf"
    with open(vdf1, "wb") as f:
        write_object(f, {
            "shortcuts": {
                "0": {"AppName": "Game A", "Exe": "/games/a.exe", "appid": 1001}
            }
        })

    # Account 2
    acc2_cfg = userdata / "222222" / "config"
    acc2_cfg.mkdir(parents=True)
    vdf2 = acc2_cfg / "shortcuts.vdf"
    with open(vdf2, "wb") as f:
        write_object(f, {
            "shortcuts": {
                "0": {"AppName": "Game B", "Exe": "/games/b.exe", "appid": 2002}
            }
        })

    # Account 0 (ignored by convention)
    acc0_cfg = userdata / "0" / "config"
    acc0_cfg.mkdir(parents=True)

    appids = _get_shortcuts_appids_from_userdata([userdata])
    assert "1001" in appids
    assert "2002" in appids


def test_orphan_inspector_classification(tmp_path: Path):
    steam_root = tmp_path / "steam_root"
    compat_dir = steam_root / "steamapps" / "compatdata"
    compat_dir.mkdir(parents=True)

    # 1. Valve runtime prefix (e.g. Proton 9: 2805730)
    (compat_dir / "2805730").mkdir()
    # 2. Official Steam Game (appmanifest_292030)
    (compat_dir / "292030").mkdir()
    (steam_root / "steamapps" / "appmanifest_292030.acf").write_text("AppState {}")
    # 3. Non-numeric prefix (System / corrupt)
    (compat_dir / "system_prefix").mkdir()
    # 4. Verified orphan prefix
    orphan_dir = compat_dir / "99999999"
    orphan_dir.mkdir()
    (orphan_dir / "data.bin").write_bytes(b"x" * 4096)

    inspector = OrphanPrefixInspector(steam_root=steam_root)
    # Patch library folders and compatdata dirs
    inspector.library_folders = [steam_root]
    inspector.compatdata_dirs = [compat_dir]

    prefixes = inspector.scan_prefixes(calculate_sizes=True)
    by_appid = {p.appid: p for p in prefixes}

    assert by_appid["2805730"].is_active is True
    assert by_appid["292030"].is_active is True
    assert by_appid["system_prefix"].is_active is True
    assert by_appid["99999999"].is_active is False
    assert by_appid["99999999"].size_bytes == 4096

    orphans = inspector.get_orphan_prefixes()
    assert len(orphans) == 1
    assert orphans[0].appid == "99999999"


def test_deletion_safety_guardrails(tmp_path: Path):
    steam_root = tmp_path / "steam_root"
    compat_dir = steam_root / "steamapps" / "compatdata"
    compat_dir.mkdir(parents=True)

    inspector = OrphanPrefixInspector(steam_root=steam_root)
    inspector.library_folders = [steam_root]
    inspector.compatdata_dirs = [compat_dir]

    # Non-absolute path -> rejected
    assert inspector.validate_deletion_safety(Path("relative/path")) is False

    # Non-numeric directory name -> rejected
    non_num = compat_dir / "backup_folder"
    non_num.mkdir()
    assert inspector.validate_deletion_safety(non_num) is False

    # Directory outside compatdata -> rejected
    outside = tmp_path / "outside_compat" / "12345"
    outside.mkdir(parents=True)
    assert inspector.validate_deletion_safety(outside) is False

    # Symlink directory -> rejected
    real_target = compat_dir / "real_dir"
    real_target.mkdir()
    sym_dir = compat_dir / "88888"
    try:
        sym_dir.symlink_to(real_target)
        assert inspector.validate_deletion_safety(sym_dir) is False
    except OSError:
        pass

    # Protected Valve AppID -> rejected
    valve_pfx = compat_dir / "0"
    valve_pfx.mkdir()
    assert inspector.validate_deletion_safety(valve_pfx) is False

    # Legitimate orphan directory -> accepted
    valid_orphan = compat_dir / "777777"
    valid_orphan.mkdir()
    assert inspector.validate_deletion_safety(valid_orphan) is True


def test_clean_orphan_execution(tmp_path: Path):
    steam_root = tmp_path / "steam_root"
    compat_dir = steam_root / "steamapps" / "compatdata"
    compat_dir.mkdir(parents=True)

    orphan_dir = compat_dir / "555555"
    orphan_dir.mkdir()
    (orphan_dir / "file.txt").write_text("game data")

    inspector = OrphanPrefixInspector(steam_root=steam_root)
    inspector.library_folders = [steam_root]
    inspector.compatdata_dirs = [compat_dir]

    orphan_info = PrefixInfo(
        appid="555555",
        path=orphan_dir,
        size_bytes=9,
        is_active=False,
        protection_reason=None,
        last_modified=0.0,
    )

    count, freed = inspector.clean_all_orphans([orphan_info])
    assert count == 1
    assert freed == 9
    assert not orphan_dir.exists()


def test_interactive_orphan_inspector_no_orphans():
    from nosteam2steam.storage.orphan_inspector import interactive_orphan_inspector

    with patch("nosteam2steam.ui.progress_dialog"), \
         patch("nosteam2steam.storage.OrphanPrefixInspector.get_orphan_prefixes", return_value=[]), \
         patch("nosteam2steam.ui.show_info") as mock_info:
        interactive_orphan_inspector()
        mock_info.assert_called_once()


def test_interactive_orphan_inspector_with_orphans_confirm():
    from nosteam2steam.storage.orphan_inspector import interactive_orphan_inspector

    fake_orphan = PrefixInfo(
        path=Path("/tmp/pfx/99999"),
        appid="99999",
        is_active=False,
        size_bytes=2048,
        protection_reason=None,
        last_modified=0.0,
    )
    with patch("nosteam2steam.ui.progress_dialog"), \
         patch("nosteam2steam.storage.OrphanPrefixInspector.get_orphan_prefixes", return_value=[fake_orphan]), \
         patch("nosteam2steam.storage.orphan_inspector._prompt_orphan_action", return_value="1"), \
         patch("nosteam2steam.ui.ask_question", return_value=True), \
         patch("nosteam2steam.storage.OrphanPrefixInspector.clean_all_orphans", return_value=(1, 2048)), \
         patch("nosteam2steam.ui.show_info") as mock_info:
        interactive_orphan_inspector()
        mock_info.assert_called_once()

