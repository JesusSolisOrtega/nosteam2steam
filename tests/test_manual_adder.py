"""Unit tests for manual game addition and heuristic name cleanup."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from nosteam2steam.identification.heuristics import clean_executable_name as clean_from_heuristics
from nosteam2steam.identification.lutris import format_lutris_game_data
from nosteam2steam.identification.manual_adder import (
    clean_executable_name,
    manual_add_game,
    search_lutris_games,
)


class TestManualAdder(unittest.TestCase):
    def test_clean_executable_name_patterns(self):
        # Verify backwards-compatibility re-export as well as heuristics import
        self.assertEqual(clean_executable_name("/Games/HollowKnight/hollow_knight.exe"), "Hollow Knight")
        self.assertEqual(clean_from_heuristics("/Games/HollowKnight/hollow_knight.exe"), "Hollow Knight")

        # Case 2: CamelCase splitting
        self.assertEqual(clean_executable_name("/Games/Cyberpunk2077/Cyberpunk2077.exe"), "Cyberpunk2077")

        # Case 3: Launcher prefixes and architecture suffixes
        self.assertEqual(clean_executable_name("/Games/DeadCells/Launcher_DeadCells_x64.exe"), "Dead Cells")

        # Case 4: Generic executable name falling back to folder name
        self.assertEqual(clean_executable_name("/Games/Hades/Launcher.exe"), "Hades")
        self.assertEqual(clean_executable_name("/Games/Hades/Game.exe"), "Hades")
        self.assertEqual(clean_executable_name("/Games/Hades/Launcher_x64.exe"), "Hades")

        # Case 5: Executable in bin/subfolder falling back to root game folder
        self.assertEqual(clean_executable_name("/Games/Witcher3/bin/x64/witcher3.exe"), "Witcher3")
        self.assertEqual(clean_executable_name("/Games/Control/bin/shipping/Control.exe"), "Control")

    @patch("requests.get")
    def test_search_lutris_games(self, mock_get):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "results": [
                {
                    "name": "Hollow Knight",
                    "slug": "hollow-knight",
                    "year": 2017,
                    "coverart": "http://example.com/cover.jpg",
                }
            ]
        }
        mock_get.return_value = mock_response

        results = search_lutris_games("hollow knight")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["name"], "Hollow Knight")
        self.assertEqual(results[0]["year"], 2017)

    def test_format_lutris_game_data(self):
        # 1. With full Lutris data
        sample_lutris = {
            "name": "Celeste",
            "slug": "celeste",
            "year": 2018,
            "background_image": "http://example.com/bg.jpg",
            "coverart": "http://example.com/cover.jpg",
            "banner_url": "http://example.com/banner.jpg",
            "icon_url": "http://example.com/icon.png",
            "steamid": "504230",
            "provider_games": [{"service": "gog", "slug": "12345"}],
        }
        entry = format_lutris_game_data(sample_lutris, fallback_name="Celeste")
        self.assertEqual(entry["name"], "Celeste")
        self.assertEqual(entry["source"], "Lutris")
        self.assertEqual(entry["background_image"], "http://example.com/bg.jpg")
        provider_services = {p["service"] for p in entry["providers"]}
        self.assertIn("steam", provider_services)
        self.assertIn("gog", provider_services)

        # 2. Without Lutris data (fallback)
        fallback_entry = format_lutris_game_data(None, fallback_name="Custom Game")
        self.assertEqual(fallback_entry["name"], "Custom Game")
        self.assertEqual(fallback_entry["slug"], "custom-game")
        self.assertEqual(fallback_entry["source"], "Manual")
        self.assertEqual(fallback_entry["platforms"], ["PC"])

    @patch("nosteam2steam.identification.manual_adder.ui")
    @patch("nosteam2steam.identification.manual_adder.search_lutris_games")
    @patch("nosteam2steam.identification.manual_adder.ManifestRepository")
    def test_manual_add_game_full_flow(self, mock_repo_cls, mock_search, mock_ui):
        import os

        with tempfile.TemporaryDirectory() as tmp_dir:
            os.makedirs(f"{tmp_dir}/SubFolder", exist_ok=True)
            exe_path = f"{tmp_dir}/SubFolder/Game.exe"
            with open(exe_path, "w") as f:
                f.write("")

            mock_ui.select_path.return_value = exe_path
            mock_ui.show_entry.return_value = "SubFolder"
            mock_search.return_value = []
            # No match: the title is registered without catalog data.
            mock_ui.show_menu.return_value = "register"
            mock_ui.ask_question.return_value = False

            mock_repo = MagicMock()
            mock_repo.get_by_name.return_value = {"files": {"saves": ["AppData/save.dat"]}}
            mock_repo_cls.return_value = mock_repo

            from nosteam2steam.user_state import UserStateDatabase

            db = UserStateDatabase(f"{tmp_dir}/state.sqlite3", auto_migrate=False)
            with patch("nosteam2steam.identification.manual_adder.load_sync_folders", return_value=[tmp_dir]):
                success = manual_add_game(db)
            self.assertTrue(success)

            data = db.get_installed_games()
            self.assertIn("SubFolder", data)
            self.assertTrue(data["SubFolder"]["user_selected"])
            self.assertEqual(data["SubFolder"]["files"], {"saves": ["AppData/save.dat"]})

    def _add_by_hand(self, db, sync_dir, exe_path, title):
        with patch("nosteam2steam.identification.manual_adder.ui") as mock_ui, patch(
            "nosteam2steam.identification.manual_adder.search_lutris_games", return_value=[]
        ), patch("nosteam2steam.identification.manual_adder.ManifestRepository") as mock_repo_cls, patch(
            "nosteam2steam.identification.manual_adder.load_sync_folders", return_value=[str(sync_dir)]
        ):
            mock_ui.select_path.return_value = str(exe_path)
            mock_ui.show_entry.return_value = title
            mock_ui.show_menu.return_value = "register"
            mock_ui.ask_question.return_value = False
            mock_repo_cls.return_value.get_by_name.return_value = None
            mock_repo_cls.return_value.get_by_exe.return_value = None
            self.assertTrue(manual_add_game(db))

    def test_manual_games_are_stored_under_their_install_folder(self):
        from nosteam2steam.user_state import UserStateDatabase

        with tempfile.TemporaryDirectory() as tmp_dir:
            sync_dir = Path(tmp_dir) / "Games"
            exes = {}
            for game in ("AlphaGame", "BetaGame"):
                binaries = sync_dir / game / game / "Binaries" / "Win64"
                binaries.mkdir(parents=True)
                exes[game] = binaries / f"{game}-Win64-Shipping.exe"
                exes[game].touch()
            db = UserStateDatabase(f"{tmp_dir}/state.sqlite3", auto_migrate=False)

            self._add_by_hand(db, sync_dir, exes["AlphaGame"], "Alpha Game")
            self._add_by_hand(db, sync_dir, exes["BetaGame"], "Beta Game")

            # Both were stored as "Win64", the second replacing the first.
            data = db.get_installed_games()
            self.assertEqual(data["AlphaGame"]["exe_path"], str(exes["AlphaGame"]))
            self.assertEqual(data["BetaGame"]["exe_path"], str(exes["BetaGame"]))
            self.assertNotIn("Win64", data)

    def test_game_folder_key_outside_the_sync_folders_skips_binaries_folders(self):
        from nosteam2steam.identification.manual_adder import game_folder_key

        self.assertEqual(game_folder_key("/mnt/disk/Witcher3/bin/x64/witcher3.exe", ["/home/u/Games"]), "Witcher3")
        self.assertEqual(game_folder_key("/mnt/disk/Hades/Hades.exe", []), "Hades")
        # The innermost sync folder decides.
        self.assertEqual(
            game_folder_key("/home/u/Games/Heroic/Hades/x64/Hades.exe", ["/home/u/Games", "/home/u/Games/Heroic"]),
            "Hades",
        )

    def test_two_games_added_by_hand_from_one_folder_are_both_kept(self):
        from nosteam2steam.user_state import UserStateDatabase

        with tempfile.TemporaryDirectory() as tmp_dir:
            sync_dir = Path(tmp_dir) / "Games"
            collection = sync_dir / "Collection"
            collection.mkdir(parents=True)
            first, second, fixed = (collection / f"{n}.exe" for n in ("first", "second", "second_x64"))
            for exe in (first, second, fixed):
                exe.touch()
            db = UserStateDatabase(f"{tmp_dir}/state.sqlite3", auto_migrate=False)

            self._add_by_hand(db, sync_dir, first, "First Game")
            self._add_by_hand(db, sync_dir, second, "Second Game")
            # Adding the same game again with another executable corrects it.
            self._add_by_hand(db, sync_dir, fixed, "Second Game")

            data = db.get_installed_games()
            self.assertEqual(data["Collection"]["exe_path"], str(first))
            self.assertEqual(data["Collection"]["name"], "First Game")
            self.assertEqual(data["Collection (Second Game)"]["exe_path"], str(fixed))
            self.assertEqual(len(data), 2)

    def test_title_search_variants_split_digits_and_drop_sequel_numbers(self):
        from nosteam2steam.identification.manual_adder import title_search_variants

        self.assertEqual(
            title_search_variants("Witcher3", "/g/Witcher3/bin/x64/witcher3.exe"), ["Witcher3", "Witcher 3", "Witcher"]
        )
        self.assertEqual(
            title_search_variants("Final Fantasy VII", "/g/FF7/FF7_Launcher.exe"),
            ["Final Fantasy VII", "FF7", "FF 7", "Final Fantasy"],
        )
        # The detected title is searched too; capitals that are not a numeral stay.
        self.assertEqual(title_search_variants("MAX", "/g/MAX/max.exe", "M.A.X."), ["MAX", "M.A.X."])
        self.assertEqual(title_search_variants("Ys", "/g/Ys/ys.exe"), ["Ys"])

    def test_results_with_the_detected_store_id_or_the_closest_title_come_first(self):
        from nosteam2steam.identification.manual_adder import rank_lutris_results

        # Lutris finds nothing for "Darksiders 3": these come from searching "Darksiders".
        results = [
            {"name": "Darksiders", "slug": "darksiders"},
            {"name": "Darksiders 4", "slug": "darksiders-4"},
            {"name": "Darksiders Genesis", "slug": "darksiders-genesis"},
            {"name": "Darksiders III", "slug": "darksiders-iii"},
            {"name": "Darksiders III", "slug": "darksiders-iii"},  # found by two queries
        ]
        ranked = rank_lutris_results(results, ["Darksiders 3", "", "Darksiders3"])
        self.assertEqual(
            [r["slug"] for r in ranked], ["darksiders-iii", "darksiders", "darksiders-4", "darksiders-genesis"]
        )

        with_ids = [
            {"name": "Hades", "slug": "hades", "provider_games": [{"service": "steam", "slug": "1145360"}]},
            {"name": "Hades II", "slug": "hades-ii", "provider_games": [{"service": "steam", "slug": "1145350"}]},
        ]
        ranked = rank_lutris_results(with_ids, ["Hades"], {"steam": "1145350"})
        self.assertEqual(ranked[0]["slug"], "hades-ii")

    def test_title_hints_come_from_the_game_files(self):
        import json

        from nosteam2steam.identification.manual_adder import detect_title_hints

        with tempfile.TemporaryDirectory() as tmp_dir:
            gog = Path(tmp_dir) / "GogGame"
            gog.mkdir()
            (gog / "goggame-1207658691.info").write_text(
                json.dumps({"gameId": "1207658691", "rootGameId": "1207658691", "name": "Unreal Tournament 2004"})
            )
            self.assertEqual(
                detect_title_hints(str(gog / "UT2004.exe"), str(gog)),
                {"gog_id": "1207658691", "title": "Unreal Tournament 2004"},
            )

            unity = Path(tmp_dir) / "UnityGame"
            (unity / "hk_Data").mkdir(parents=True)
            (unity / "hk_Data" / "app.info").write_text("Team Cherry\nHollow Knight")
            self.assertEqual(detect_title_hints(str(unity / "hk.exe"), str(unity)), {"title": "Hollow Knight"})

            steam = Path(tmp_dir) / "SteamGame"
            steam.mkdir()
            (steam / "steam_appid.txt").write_text("1145360")
            repo = MagicMock()
            repo.get_by_steam_id.return_value = {"game_name": "Hades"}
            self.assertEqual(
                detect_title_hints(str(steam / "x.exe"), str(steam), repo), {"steam_id": "1145360", "title": "Hades"}
            )
            # Valve's test app says nothing about the game.
            (steam / "steam_appid.txt").write_text("480")
            self.assertEqual(detect_title_hints(str(steam / "x.exe"), str(steam), repo), {})

    def test_search_another_title_then_choose_a_result(self):
        from nosteam2steam.user_state import UserStateDatabase

        with tempfile.TemporaryDirectory() as tmp_dir:
            sync_dir = Path(tmp_dir) / "Games"
            game = sync_dir / "D3"
            game.mkdir(parents=True)
            exe = game / "D3.exe"
            exe.touch()
            db = UserStateDatabase(f"{tmp_dir}/state.sqlite3", auto_migrate=False)

            def search(query, session=None):
                if query == "Darksiders":
                    return [{"name": "Darksiders III", "slug": "darksiders-iii", "year": 2018}]
                return []

            with patch("nosteam2steam.identification.manual_adder.ui") as mock_ui, patch(
                "nosteam2steam.identification.manual_adder.search_lutris_games", side_effect=search
            ) as mock_search, patch("nosteam2steam.identification.manual_adder.ManifestRepository") as mock_repo_cls, patch(
                "nosteam2steam.identification.manual_adder.load_sync_folders", return_value=[str(sync_dir)]
            ):
                mock_ui.select_path.return_value = str(exe)
                mock_ui.show_entry.side_effect = ["D3", "Darksiders 3"]
                mock_ui.show_menu.side_effect = ["retry", "1"]
                mock_ui.ask_question.return_value = False
                mock_repo_cls.return_value.get_by_name.return_value = None
                mock_repo_cls.return_value.get_by_exe.return_value = None
                self.assertTrue(manual_add_game(db))

            # The second title was searched without its number as well.
            self.assertIn("Darksiders", [c.args[0] for c in mock_search.call_args_list])
            self.assertEqual(mock_ui.show_entry.call_args_list[1].kwargs["default"], "D3")
            self.assertEqual(db.get_installed_games()["D3"]["name"], "Darksiders III")

    def test_generic_executable_names_do_not_pick_save_paths(self):
        from nosteam2steam.identification.manual_adder import _load_save_manifest_metadata

        repo = MagicMock()
        repo.get_by_name.return_value = None
        repo.get_by_exe.return_value = {"game_name": "Some Other Game", "files": {"<base>/save": {}}}
        self.assertEqual(_load_save_manifest_metadata("My Game", "Game.exe", repo), ({}, None))
        self.assertEqual(_load_save_manifest_metadata("My Game", "javaw.exe", repo), ({}, None))
        repo.get_by_exe.assert_not_called()

        # The store ID of the chosen game is exact, whatever the title is called.
        repo.get_by_steam_id.return_value = {"game_name": "Hades", "files": {"<home>/hades": {}}}
        files, _ = _load_save_manifest_metadata("HADES (2020)", "Hades.exe", repo, {"steam": "1145360"})
        self.assertEqual(files, {"<home>/hades": {}})

    def test_load_unmatched_candidates(self):
        from pathlib import Path

        from nosteam2steam.identification.manual_adder import load_unmatched_candidates

        with tempfile.TemporaryDirectory() as tmp_dir:
            from nosteam2steam.user_state import UserStateDatabase

            real_exe = Path(tmp_dir) / "game.exe"
            real_exe.touch()

            cand_data = [
                {"folder_name": "GameA", "exe_path": str(real_exe)},
                {"folder_name": "GameB", "exe_path": str(Path(tmp_dir) / "nonexistent.exe")},
            ]
            db = UserStateDatabase(f"{tmp_dir}/state.sqlite3", auto_migrate=False)
            db.save_unmatched_candidates(cand_data)

            loaded = load_unmatched_candidates(db)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["folder_name"], "GameA")

    @patch("nosteam2steam.identification.manual_adder.ui")
    @patch("nosteam2steam.identification.manual_adder.search_lutris_games")
    @patch("nosteam2steam.identification.manual_adder.ManifestRepository")
    def test_manual_add_game_unmatched_cleanup(self, mock_repo_cls, mock_search, mock_ui):
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp_dir:
            game_folder = Path(tmp_dir) / "MyGame"
            game_folder.mkdir()
            exe_path = str(game_folder / "game.exe")
            Path(exe_path).touch()

            from nosteam2steam.user_state import UserStateDatabase

            cand_data = [
                {"folder_name": "MyGame", "exe_path": exe_path},
                {"folder_name": "OtherGame", "exe_path": "/some/other/game.exe"},
            ]
            db = UserStateDatabase(f"{tmp_dir}/state.sqlite3", auto_migrate=False)
            db.save_unmatched_candidates(cand_data)

            # Menu choice '1' selects the candidate
            mock_ui.show_menu.side_effect = ["1", "register"]
            mock_ui.show_entry.return_value = "MyGame"
            mock_search.return_value = []
            mock_ui.ask_question.return_value = False

            mock_repo = MagicMock()
            mock_repo.get_by_name.return_value = None
            mock_repo.get_by_exe.return_value = None
            mock_repo_cls.return_value = mock_repo

            with patch("nosteam2steam.identification.manual_adder.load_sync_folders", return_value=[tmp_dir]):
                success = manual_add_game(db)
            self.assertTrue(success)

            # Verify the selected candidate was removed
            remaining = db.get_unmatched_candidates()
            self.assertEqual(len(remaining), 1)
            self.assertEqual(remaining[0]["folder_name"], "OtherGame")

    @patch("nosteam2steam.identification.manual_adder.ui")
    @patch("nosteam2steam.identification.manual_adder.search_lutris_games")
    @patch("nosteam2steam.identification.manual_adder.ManifestRepository")
    def test_candidate_with_several_executables_lets_the_user_pick_one(self, mock_repo_cls, mock_search, mock_ui):
        """The executable guessed for an unidentified folder can be wrong (a 32-bit build,
        a tool): the user picks among the folder's executables, and the folder leaves the
        candidates even though another executable than the guessed one was registered."""
        from nosteam2steam.user_state import UserStateDatabase

        with tempfile.TemporaryDirectory() as tmp_dir:
            folder = Path(tmp_dir) / "MyGame"
            (folder / "x64").mkdir(parents=True)
            guessed, wanted = str(folder / "MyGame.exe"), str(folder / "x64" / "MyGame64.exe")
            Path(guessed).touch()
            Path(wanted).touch()
            db = UserStateDatabase(f"{tmp_dir}/state.sqlite3", auto_migrate=False)
            db.save_unmatched_candidates([
                {"folder_name": "MyGame", "folder_path": str(folder), "exe_path": guessed, "all_exes": [guessed, wanted]},
                {"folder_name": "OtherGame", "folder_path": f"{tmp_dir}/OtherGame", "exe_path": "/some/other/game.exe"},
            ])

            mock_ui.show_menu.side_effect = ["1", "2", "register"]
            mock_ui.show_entry.return_value = "MyGame"
            mock_ui.ask_question.return_value = False
            mock_search.return_value = []
            mock_repo = MagicMock()
            mock_repo.get_by_name.return_value = None
            mock_repo.get_by_exe.return_value = None
            mock_repo.get_by_store_id.return_value = None
            mock_repo_cls.return_value = mock_repo

            with patch("nosteam2steam.identification.manual_adder.load_sync_folders", return_value=[tmp_dir]):
                self.assertTrue(manual_add_game(db))

            executables_menu = mock_ui.show_menu.call_args_list[1].kwargs["menu_items"]
            self.assertEqual(
                [label for _key, label in executables_menu[:2]], ["MyGame.exe", os.path.join("x64", "MyGame64.exe")]
            )
            self.assertEqual(db.get_installed_games()["MyGame"]["exe_path"], wanted)
            self.assertEqual([c["folder_name"] for c in db.get_unmatched_candidates()], ["OtherGame"])

    def test_unmatched_candidates_pure_user_state_db(self):
        from nosteam2steam.identification.manual_adder import _purge_unmatched_candidate, load_unmatched_candidates
        from nosteam2steam.user_state import UserStateDatabase

        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = os.path.join(tmp_dir, "test_candidates.sqlite3")
            user_db = UserStateDatabase(db_path=db_path, auto_migrate=False)

            real_exe = os.path.join(tmp_dir, "game.exe")
            Path(real_exe).touch()

            candidates = [
                {"folder_name": "Game1", "exe_path": real_exe},
                {"folder_name": "Game2", "exe_path": "/nonexistent/game.exe"},
            ]
            user_db.save_unmatched_candidates(candidates)

            # Test loading via UserStateDatabase
            loaded = load_unmatched_candidates(user_db)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["folder_name"], "Game1")

            # Test purging via UserStateDatabase
            _purge_unmatched_candidate(real_exe, user_db)
            remaining_db = user_db.get_unmatched_candidates()
            self.assertEqual(len(remaining_db), 1)
            self.assertEqual(remaining_db[0]["folder_name"], "Game2")



if __name__ == "__main__":
    unittest.main()
