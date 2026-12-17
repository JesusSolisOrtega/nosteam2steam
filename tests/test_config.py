"""Unit tests for configuration, path resolution, and ID generation."""

import os
from pathlib import Path
import unittest
from unittest.mock import patch

from nosteam2steam.config import get_nosteam2steam_dir
from nosteam2steam.steam.ids import (
    STEAMID64_BASE,
    accountid_to_steamid64,
    generate_app_id,
    generate_short_app_id,
    generate_shortcut_id,
    steamid64_to_accountid,
)


class TestConfig(unittest.TestCase):
    def test_app_id_generation_consistency(self):
        exe = '"/home/deck/Games/Hades/Hades.exe"'
        app_name = "Hades"

        id1 = generate_app_id(exe, app_name)
        id2 = generate_app_id(exe, app_name)
        self.assertEqual(id1, id2, "App ID generation must be deterministic.")

        short_id1 = generate_short_app_id(exe, app_name)
        short_id2 = generate_short_app_id(exe, app_name)
        self.assertEqual(short_id1, short_id2, "Short App ID generation must be deterministic.")

        shortcut_id = generate_shortcut_id(exe, app_name)
        self.assertIsInstance(shortcut_id, int)

        # App IDs must be non-empty numeric strings
        self.assertTrue(id1.isdigit())
        self.assertTrue(short_id1.isdigit())

    def test_steamid_conversions(self):
        account_id = "12345678"
        steamid64 = accountid_to_steamid64(account_id)
        self.assertEqual(steamid64, int(account_id) + STEAMID64_BASE)

        recovered_acc_id = steamid64_to_accountid(steamid64)
        self.assertEqual(recovered_acc_id, int(account_id))

    def test_get_nosteam2steam_dir_fallback(self):
        with patch.dict(os.environ, {"XDG_DATA_HOME": "/tmp/test_xdg_data"}):
            dir_path = get_nosteam2steam_dir()
            self.assertIsInstance(dir_path, Path)
            self.assertTrue(str(dir_path).endswith("noSteam2Steam"))

    def test_cli_argument_parsing(self):
        from nosteam2steam.app import parse_arguments

        args = parse_arguments(["--sync"])
        self.assertTrue(args.sync)
        self.assertFalse(args.add_games)

        args = parse_arguments(["--add-games", "--quiet"])
        self.assertTrue(args.add_games)
        self.assertTrue(args.quiet)

        args = parse_arguments(["--sync-saves"])
        self.assertTrue(args.sync_saves)

        args = parse_arguments(["--clean-config"])
        self.assertTrue(args.clean_config)

    def test_main_menu_dispatcher_and_exit(self):
        from nosteam2steam.app import _get_menu_dispatcher, main

        dispatcher = _get_menu_dispatcher(quiet=True)
        self.assertEqual(len(dispatcher), 6)
        for key in ["1", "2", "3", "4", "5", "6"]:
            self.assertIn(key, dispatcher)

        # Exiting main menu with "7" or None
        with patch("nosteam2steam.ui.get_dialog_backend", return_value="zenity"), \
             patch("nosteam2steam.app.show_main_menu", side_effect=["7"]):
            main([])

    def test_settings_menu_and_dispatch(self):
        from nosteam2steam.dialogs import _dispatch_settings_option, show_settings_menu

        with patch("nosteam2steam.dialogs.manage_sync_folders") as m1:
            _dispatch_settings_option("1")
            m1.assert_called_once()

        with patch("nosteam2steam.desktop.manage_desktop_shortcut") as m2:
            _dispatch_settings_option("2")
            m2.assert_called_once()

        with patch("nosteam2steam.services.manage_syncthing_service") as m3:
            _dispatch_settings_option("3")
            m3.assert_called_once()

        with patch("nosteam2steam.i18n.select_language_dialog") as m4:
            _dispatch_settings_option("4")
            m4.assert_called_once()

        with patch("nosteam2steam.dialogs.show_cleanup_dialog") as m5:
            _dispatch_settings_option("5")
            m5.assert_called_once()

        # Exiting with "6" or None
        with patch("nosteam2steam.ui.show_menu", side_effect=["6"]):
            show_settings_menu()

        with patch("nosteam2steam.ui.show_menu", side_effect=[None]):
            show_settings_menu()


if __name__ == "__main__":
    unittest.main()
