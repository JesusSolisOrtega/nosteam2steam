"""Unit tests for atomic game identification components."""

import os
from pathlib import Path
import tempfile
import unittest

from nosteam2steam.identification.candidates import CandidateResolver
from nosteam2steam.identification.data_manager import GameDataManager
from nosteam2steam.identification.manifests import ManifestRepository
from nosteam2steam.identification.matcher import GameMatcher
from nosteam2steam.identification.platform import PlatformResolver


class TestIdentificationComponents(unittest.TestCase):
    def setUp(self):
        self.mock_indexes = {
            "xml": {"deadcells": "Dead Cells", "hades": "Hades"},
            "yaml": {
                "_metadata": [
                    {
                        "game_name": "Dead Cells",
                        "steam_id": "588650",
                        "gog_id": "1940986061",
                        "lutris_id": "dead-cells",
                        "files": {},
                    },
                    {
                        "game_name": "Hades",
                        "steam_id": "1145360",
                        "gog_id": "1440782390",
                        "lutris_id": "hades",
                        "files": {},
                    },
                ],
                "by_exe": {"deadcells.exe": 0, "hades.exe": 1},
                "by_path": {"dead cells/deadcells.exe": 0, "hades/hades.exe": 1},
                "by_install_dir": {
                    "dead cells": {"_meta": 0, "launch": {"deadcells.exe": []}},
                    "hades": {"_meta": 1, "launch": {"hades.exe": []}},
                },
                "by_steam_id": {"588650": 0, "1145360": 1},
                "by_gog_id": {"1940986061": 0, "1440782390": 1},
                "by_name": {"dead cells": 0, "hades": 1},
                "by_name_fuzzy": {"dead": [0], "cells": [0], "hades": [1]},
            },
        }
        self.repo = ManifestRepository(preloaded=self.mock_indexes)

    def test_manifest_repository_lookups(self):
        steam_entry = self.repo.get_by_steam_id("588650")
        assert steam_entry is not None
        self.assertEqual(steam_entry["game_name"], "Dead Cells")

        gog_entry = self.repo.get_by_gog_id("1440782390")
        assert gog_entry is not None
        self.assertEqual(gog_entry["game_name"], "Hades")

        exe_entry = self.repo.get_by_exe("deadcells.exe")
        assert exe_entry is not None
        self.assertEqual(exe_entry["game_name"], "Dead Cells")

        self.assertEqual(self.repo.get_xml_game_name("deadcells"), "Dead Cells")
        self.assertEqual(len(self.repo.get_fuzzy_matches("hades")), 1)

        # Backward compatibility interface
        self.assertEqual(self.repo["xml"]["deadcells"], "Dead Cells")
        self.assertIn("deadcells.exe", self.repo["yaml_by_exe"])
        yaml_steam = self.repo.get("yaml_by_steam_id")
        assert yaml_steam is not None
        self.assertEqual(yaml_steam["588650"]["game_name"], "Dead Cells")

    def test_platform_detector_and_resolver(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            game_dir = Path(tmp_dir) / "Hades"
            game_dir.mkdir()
            (game_dir / "steam_appid.txt").write_text("1145360", encoding="utf-8")
            (game_dir / "Hades.exe").write_bytes(b"mock_binary")

            resolver = PlatformResolver(repository=self.repo)
            match = resolver.resolve("Hades", str(game_dir))

            self.assertIsNotNone(match)
            assert match is not None
            self.assertEqual(match["steam_id"], "1145360")
            self.assertEqual(match["game_name"], "Hades")
            self.assertTrue(match["exe_path"].endswith("Hades.exe"))

    def test_candidate_resolver_direct_yaml(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            sync_dir = Path(tmp_dir)
            game_dir = sync_dir / "Dead Cells"
            game_dir.mkdir()
            exe_file = game_dir / "deadcells.exe"
            exe_file.write_bytes(b"mock_binary")

            resolver = CandidateResolver(repository=self.repo, sync_folder=str(sync_dir))
            match = resolver.resolve("Dead Cells", str(game_dir))

            self.assertIsNotNone(match)
            assert match is not None
            self.assertEqual(match["game_name"], "Dead Cells")
            self.assertEqual(match["steam_id"], "588650")

    def test_candidate_resolver_fuzzy(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            sync_dir = Path(tmp_dir)
            game_dir = sync_dir / "Hades Game Folder"
            game_dir.mkdir()
            exe_file = game_dir / "Hades.exe"
            exe_file.write_bytes(b"mock_binary")

            resolver = CandidateResolver(repository=self.repo, sync_folder=str(sync_dir))
            match = resolver.resolve("Hades Game Folder", str(game_dir))

            self.assertIsNotNone(match)
            assert match is not None
            self.assertEqual(match["game_name"], "Hades")

    def test_data_manager_exclusions(self):
        user_games = {
            "Witcher3": {
                "user_selected": True,
                "exe_path": "/Games/Witcher3/bin/x64/witcher3.exe",
            }
        }
        excluded = GameDataManager.get_excluded_folders("/Games", user_games)
        self.assertIn("witcher3", excluded)

    def test_game_matcher_orchestration(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            sync_dir = Path(tmp_dir)
            game_dir = sync_dir / "Dead Cells"
            game_dir.mkdir()
            (game_dir / "deadcells.exe").write_bytes(b"mock_binary")

            matcher = GameMatcher(sync_folder=str(sync_dir), indexes=self.mock_indexes)
            results = matcher.associate_exes_with_ids()

            self.assertIn("Dead Cells", results)
            self.assertEqual(results["Dead Cells"]["game_name"], "Dead Cells")

    def test_lutris_data_enhancer_enrichment(self):
        from unittest.mock import patch

        from nosteam2steam.identification.lutris import LutrisDataEnhancer

        mock_associate_data = {
            "DeadCells": {
                "game_name": "Dead Cells",
                "exe_path": "/Games/DeadCells/deadcells.exe",
                "steam_id": "588650",
            }
        }

        mock_lutris_results = [
            {
                "name": "Dead Cells",
                "slug": "dead-cells",
                "year": 2018,
                "coverart": "http://img.lutris.net/cover.jpg",
                "provider_games": [{"service": "steam", "slug": "588650"}],
            }
        ]

        with patch("nosteam2steam.identification.lutris.search_lutris_games", return_value=mock_lutris_results):
            enhancer = LutrisDataEnhancer(mock_associate_data)
            enhanced = enhancer.enhance_with_lutris_data()

            self.assertIn("DeadCells", enhanced)
            dc = enhanced["DeadCells"]
            self.assertEqual(dc["name"], "Dead Cells")
            self.assertEqual(dc["source"], "Lutris")
            self.assertEqual(dc["coverart"], "http://img.lutris.net/cover.jpg")
            provider_services = [p["service"] for p in dc["providers"]]
            self.assertIn("steam", provider_services)

    def test_pruning_asset_and_hidden_directories(self):
        from nosteam2steam.identification.scanner import explore_directory_tree

        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir) / "MyGame"
            base.mkdir()
            (base / "MyGame.exe").write_bytes(b"bin")

            # Asset directories to prune
            unity_data = base / "MyGame_Data" / "Managed"
            unity_data.mkdir(parents=True)
            (unity_data / "junk.exe").write_bytes(b"junk")

            unreal_content = base / "Content" / "Paks"
            unreal_content.mkdir(parents=True)
            (unreal_content / "assets.pak").write_bytes(b"data")

            hidden_dir = base / ".wine" / "drive_c"
            hidden_dir.mkdir(parents=True)
            (hidden_dir / "notepad.exe").write_bytes(b"junk")

            items = explore_directory_tree(str(base), max_depth=7)
            item_paths = [i["path"] for i in items]

            self.assertIn(str(base / "MyGame.exe"), item_paths)
            self.assertNotIn(str(unity_data / "junk.exe"), item_paths)
            self.assertNotIn(str(unreal_content / "assets.pak"), item_paths)
            self.assertNotIn(str(hidden_dir / "notepad.exe"), item_paths)

    def test_platform_detector_depth_limit_for_generic_configs(self):
        from nosteam2steam.identification.platform import PlatformDetector

        with tempfile.TemporaryDirectory() as tmp_dir:
            ini_path = Path(tmp_dir) / "config.ini"
            ini_path.write_text("AppId = 123456\n", encoding="utf-8")

            # Shallow config (depth 1) -> detected
            shallow_items = [
                {"path": str(ini_path), "depth": 1, "type": "file"}
            ]
            info_shallow = PlatformDetector.identify_platform(shallow_items)
            self.assertIsNotNone(info_shallow)
            assert info_shallow is not None
            self.assertEqual(info_shallow["data"]["appid"], "123456")

            # Deep config (depth 4) -> ignored to avoid reading thousands of asset files
            deep_items = [
                {"path": str(ini_path), "depth": 4, "type": "file"}
            ]
            info_deep = PlatformDetector.identify_platform(deep_items)
            self.assertIsNone(info_deep)

    def test_generic_executable_stem_protection(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            sync_dir = Path(tmp_dir)
            game_dir = sync_dir / "My Custom RPG"
            game_dir.mkdir()
            (game_dir / "Game.exe").write_bytes(b"mock_binary")

            resolver = CandidateResolver(repository=self.repo, sync_folder=str(sync_dir))
            match = resolver.resolve("My Custom RPG", str(game_dir))

            self.assertIsNotNone(match)
            assert match is not None
            # Must keep legitimate folder name instead of false matching random catalog titles
            self.assertEqual(match["game_name"], "My Custom RPG")
            self.assertEqual(match["steam_id"], "")

    def test_download_file_ttl_freshness(self):
        from unittest.mock import patch

        from nosteam2steam.identification.manifests import download_file

        with tempfile.TemporaryDirectory() as tmp_dir:
            tf_path = Path(tmp_dir) / "manifest.yaml"
            tf_path.write_bytes(b"existing manifest data")

            with patch("requests.head") as mock_head:
                # File is brand new (well within 24h TTL)
                result = download_file("https://example.com/manifest.yaml", str(tf_path), force=False)
                self.assertFalse(result)
                mock_head.assert_not_called()

    def test_manifest_views_pickle_caching(self):
        import json

        from nosteam2steam.identification.manifests import ManifestRepository

        with tempfile.TemporaryDirectory() as tmp_dir:
            index_dir = Path(tmp_dir)
            # Create dummy JSON indexes
            (index_dir / "xml_index.json").write_text(json.dumps({"testgame": "Test Game"}))
            (index_dir / "yaml_index.json").write_text(
                json.dumps({
                    "_metadata": [{"game_name": "Test Game", "steam_id": "111", "gog_id": "222", "lutris_id": "tg", "files": {}}],
                    "by_exe": {"test.exe": 0},
                    "by_path": {},
                    "by_install_dir": {},
                    "by_steam_id": {"111": 0},
                    "by_gog_id": {"222": 0},
                    "by_name": {"test game": 0},
                    "by_name_fuzzy": {},
                })
            )

            # First load should generate manifest_views.pkl
            ManifestRepository(index_dir=str(index_dir))
            pickle_path = index_dir / "manifest_views.pkl"
            self.assertTrue(pickle_path.exists())

            # Delete the JSON index to prove that subsequent loads resolve from the binary pickle cache
            (index_dir / "yaml_index.json").unlink()
            repo2 = ManifestRepository(index_dir=str(index_dir))
            entry = repo2.get_by_steam_id("111")
            self.assertIsNotNone(entry)
            assert entry is not None
            self.assertEqual(entry["game_name"], "Test Game")

    def test_sqlite_manifest_compilation_and_queries(self):
        import yaml

        from nosteam2steam.identification.manifest_db import build_manifest_database
        from nosteam2steam.identification.manifests import ManifestRepository

        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_path = Path(tmp_dir)
            yaml_path = temp_path / "manifest.yaml"
            xml_path = temp_path / "GBM_Official.xml"
            sqlite_path = temp_path / "manifest.sqlite3"

            sample_yaml = {
                "Hades": {
                    "installDir": {"Hades": {}},
                    "launch": {"<base>/Hades.exe": []},
                    "steam": {"id": 1145360},
                    "gog": {"id": 1440782390},
                    "id": {"lutris": "hades"},
                    "alias": ["Hades 1"],
                    "files": {"<winAppData>/Supergiant Games/Hades": {}},
                },
                "Dead Cells": {
                    "installDir": {"Dead Cells": {}},
                    "launch": {"<base>/deadcells.exe": []},
                    "steam": {"id": 588650},
                    "files": {},
                },
            }
            yaml_path.write_text(yaml.dump(sample_yaml), encoding="utf-8")

            sample_xml = (
                "<gbm><Game><Name>Hades</Name><ProcessName>Hades</ProcessName><Path>%APPDATA%\\Hades</Path><FolderSave>true</FolderSave></Game>"
                "<Game><Name>Alcatraz</Name><ProcessName>1954</ProcessName><Path>%LOCALAPPDATA%\\Alcatraz</Path><FolderSave>true</FolderSave></Game></gbm>"
            )
            xml_path.write_text(sample_xml, encoding="utf-8")

            # Build SQLite database
            build_manifest_database(str(sqlite_path), str(yaml_path), str(xml_path))
            self.assertTrue(sqlite_path.exists())

            # Load repo pointing to directory with manifest.sqlite3
            repo = ManifestRepository(index_dir=str(temp_path))
            self.assertIsNotNone(repo.sqlite_db)

            # Query by steam_id - should be enriched with gbm_config
            steam_entry = repo.get_by_steam_id("1145360")
            self.assertIsNotNone(steam_entry)
            assert steam_entry is not None
            self.assertEqual(steam_entry["game_name"], "Hades")
            self.assertEqual(steam_entry["lutris_id"], "hades")
            self.assertIsNotNone(steam_entry.get("gbm_config"))
            assert steam_entry["gbm_config"] is not None
            self.assertEqual(steam_entry["gbm_config"]["windows_path"], "%APPDATA%\\Hades")

            # Query executable coming from GBM process name (1954.exe)
            alcatraz_entry = repo.get_by_exe("1954.exe")
            self.assertIsNotNone(alcatraz_entry)
            assert alcatraz_entry is not None
            self.assertEqual(alcatraz_entry["game_name"], "Alcatraz")
            self.assertIsNotNone(alcatraz_entry.get("gbm_config"))

            # Query by gog_id
            gog_entry = repo.get_by_gog_id("1440782390")
            self.assertIsNotNone(gog_entry)
            assert gog_entry is not None
            self.assertEqual(gog_entry["game_name"], "Hades")

            # Query by exe
            exe_entry = repo.get_by_exe("deadcells.exe")
            self.assertIsNotNone(exe_entry)
            assert exe_entry is not None
            self.assertEqual(exe_entry["game_name"], "Dead Cells")

            # Query by path
            path_entry = repo.get_by_path("hades.exe")
            self.assertIsNotNone(path_entry)
            assert path_entry is not None
            self.assertEqual(path_entry["game_name"], "Hades")

            # Query by name
            name_entry = repo.get_by_name("hades 1")
            self.assertIsNotNone(name_entry)
            assert name_entry is not None
            self.assertEqual(name_entry["game_name"], "Hades")

            # Query XML game process
            self.assertEqual(repo.get_xml_game_name("hades"), "Hades")
            self.assertEqual(repo.get_xml_game_name("1954"), "Alcatraz")

            # Direct GBM config lookup
            hades_gbm = repo.get_gbm_config_by_name("Hades")
            self.assertIsNotNone(hades_gbm)
            assert hades_gbm is not None
            self.assertEqual(hades_gbm["windows_path"], "%APPDATA%\\Hades")
            self.assertEqual(hades_gbm["original_name"], "Hades")

            # GBM config lookup via alias
            alias_gbm = repo.get_gbm_config_by_name("hades 1")
            self.assertIsNotNone(alias_gbm)

            # Fuzzy match
            fuzzy_matches = repo.get_fuzzy_matches("hades")
            self.assertGreaterEqual(len(fuzzy_matches), 1)

            # Mapping interface for install dirs
            self.assertIn("hades", repo.by_install_dir)
            self.assertIn("dead cells", repo.by_install_dir)
            self.assertNotIn("nonexistent", repo.by_install_dir)
            self.assertEqual(repo.by_install_dir["hades"]["game_name"], "Hades")

            # Backward compatibility views
            self.assertEqual(repo["xml"]["hades"], "Hades")
            self.assertIn("deadcells.exe", repo["yaml_by_exe"])
            self.assertEqual(repo.get("yaml_by_steam_id")["588650"]["game_name"], "Dead Cells")

    def test_add_files_to_user_selected_enrichment(self):
        from unittest.mock import MagicMock

        from nosteam2steam.identification.identifier import add_files_to_user_selected

        mock_repo = MagicMock()
        mock_repo.get_by_name.return_value = {
            "game_name": "Test Game",
            "files": {"<winAppData>/TestGame": {}},
            "gbm_config": {"original_name": "Test Game", "windows_path": "%APPDATA%\\TestGame"},
        }
        mock_matcher = MagicMock()
        mock_matcher.indexes = mock_repo

        games_data = {
            "FolderA": {
                "name": "Test Game",
                "user_selected": True,
            },
            "FolderB": {
                "name": "Other Game",
                "user_selected": False,
            },
        }

        enriched = add_files_to_user_selected(games_data, mock_matcher)
        self.assertIn("files", enriched["FolderA"])
        self.assertIn("gbm_config", enriched["FolderA"])
        self.assertEqual(enriched["FolderA"]["gbm_config"]["original_name"], "Test Game")
        self.assertNotIn("files", enriched["FolderB"])

    def test_merge_game_data_retains_gbm_config_and_files(self):
        from nosteam2steam.identification.data_manager import GameDataManager

        with tempfile.TemporaryDirectory() as tmp_dir:
            from nosteam2steam.user_state import UserStateDatabase

            mgr = GameDataManager(UserStateDatabase(str(Path(tmp_dir) / "state.sqlite3"), auto_migrate=False))
            existing = {
                "name": "Game A",
                "exe_path": "/games/a.exe",
                "files": {},
            }
            new = {
                "name": "Game A",
                "files": {"<winAppData>/GameA": {}},
                "gbm_config": {"original_name": "Game A", "windows_path": "%APPDATA%\\GameA"},
            }
            merged = mgr._merge_game_data(existing, new)
            self.assertIn("<winAppData>/GameA", merged["files"])
            self.assertIsNotNone(merged.get("gbm_config"))
            self.assertEqual(merged["gbm_config"]["original_name"], "Game A")

    def test_manifest_repository_close(self):
        from nosteam2steam.identification.manifests import ManifestRepository

        with tempfile.TemporaryDirectory() as tmp_dir:
            repo = ManifestRepository(index_dir=tmp_dir)
            # Should not raise exception
            repo.close()

    def test_batch_xml_game_names(self):
        result = self.repo.get_xml_game_names(["deadcells", "nonexistent"])
        self.assertEqual(result, {"deadcells": "Dead Cells"})

    def test_game_matcher_single_pass_cascade(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            sync_dir = Path(tmp_dir)

            # Folder 1: Platform match (Steam appid)
            g1 = sync_dir / "Hades"
            g1.mkdir()
            (g1 / "steam_appid.txt").write_text("1145360", encoding="utf-8")
            (g1 / "Hades.exe").write_bytes(b"mock")

            # Folder 2: Candidate match (YAML / XML)
            g2 = sync_dir / "Dead Cells"
            g2.mkdir()
            (g2 / "deadcells.exe").write_bytes(b"mock")

            # Folder 3: Unmatched game
            g3 = sync_dir / "Indie Mystery Game"
            g3.mkdir()
            (g3 / "mystery.exe").write_bytes(b"mock")
            (g3 / "unins000.exe").write_bytes(b"mock")

            matcher = GameMatcher(sync_folder=str(sync_dir), indexes=self.mock_indexes)
            results = matcher.associate_exes_with_ids()

            self.assertIn("Hades", results)
            self.assertEqual(results["Hades"]["steam_id"], "1145360")
            self.assertIn("Dead Cells", results)
            self.assertEqual(results["Dead Cells"]["game_name"], "Dead Cells")
            self.assertIn("Indie Mystery Game", results)
            self.assertEqual(results["Indie Mystery Game"]["steam_id"], "")

    def test_extract_unmatched_from_items(self):
        items = [
            {"path": "/games/test/bin/game.exe", "depth": 2, "type": "file"},
            {"path": "/games/test/bin/unins000.exe", "depth": 2, "type": "file"},
            {"path": "/games/test/bin/crash_reporter.exe", "depth": 2, "type": "file"},
            {"path": "/games/test/deep/sub/dir/extra/tool.exe", "depth": 5, "type": "file"},
        ]
        candidate = GameMatcher._extract_unmatched_from_items("test", "/games/test", items)
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertEqual(candidate["exe_path"], "/games/test/bin/game.exe")
        self.assertEqual(candidate["all_exes"], ["/games/test/bin/game.exe"])

    def test_get_fuzzy_matches_by_tokens(self):
        results = self.repo.get_fuzzy_matches_by_tokens(["dead", "hades", "nonexistent"])
        self.assertGreaterEqual(len(results), 2)
        names = {r["game_name"] for r in results}
        self.assertIn("Dead Cells", names)
        self.assertIn("Hades", names)

    def test_lutris_early_exit_by_slug(self):
        from unittest.mock import patch

        from nosteam2steam.identification.lutris import LutrisDataEnhancer

        mock_data = {
            "DeadCells": {
                "game_name": "Dead Cells",
                "exe_path": "/games/dc.exe",
                "lutris_id": "dead-cells",
                "steam_id": "588650",
            }
        }
        with patch("nosteam2steam.identification.lutris.query_lutris_game_by_slug") as mock_slug, \
             patch("nosteam2steam.identification.lutris.search_lutris_games") as mock_search:
            mock_slug.return_value = {
                "name": "Dead Cells",
                "slug": "dead-cells",
                "provider_games": [{"service": "steam", "slug": "588650"}],
            }
            enhancer = LutrisDataEnhancer(mock_data)
            results = enhancer.enhance_with_lutris_data()
            self.assertIn("DeadCells", results)
            mock_slug.assert_called_once_with("dead-cells", session=enhancer.session)
            mock_search.assert_not_called()



class TestRobustnessRegressions(unittest.TestCase):
    def test_same_folder_name_in_two_sync_folders_keeps_both_games(self):
        from nosteam2steam.identification.identifier import merge_matches

        all_matches = {}
        merge_matches(all_matches, {"Game": {"exe_path": "/a/Game/game.exe"}}, "/a")
        merge_matches(all_matches, {"Game": {"exe_path": "/b/Game/game.exe"}}, "/b")
        merge_matches(all_matches, {"Game": {"exe_path": "/a/Game/game.exe"}}, "/a")
        self.assertEqual(
            {k: v["exe_path"] for k, v in all_matches.items()},
            {"Game": "/a/Game/game.exe", "Game (/b)": "/b/Game/game.exe"},
        )

    def test_ignored_dirs_are_lowercase(self):
        from nosteam2steam.config import IGNORED_DIRS

        self.assertIn("nosteam2steam", IGNORED_DIRS)
        self.assertTrue(all(d == d.lower() for d in IGNORED_DIRS))

    def test_manifest_repository_does_not_recurse_when_offline(self):
        from unittest.mock import patch

        from nosteam2steam.identification.manifests import ManifestRepository

        with tempfile.TemporaryDirectory() as tmp_dir, patch(
            "nosteam2steam.identification.manifests.download_file", return_value=False
        ) as mock_download, patch("nosteam2steam.identification.manifests.INDEX_DIR", tmp_dir):
            repo = ManifestRepository(index_dir=tmp_dir)
            repo.close()
        self.assertLessEqual(mock_download.call_count, 2)

    def test_scanner_skips_symlinked_directories(self):
        from nosteam2steam.identification.scanner import explore_directory_tree

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            (root / "Game").mkdir()
            (root / "Game" / "game.exe").touch()
            os.symlink(root, root / "Game" / "loop")
            paths = {Path(i["path"]).relative_to(root).as_posix() for i in explore_directory_tree(str(root))}
        self.assertEqual(paths, {"Game", "Game/game.exe"})


if __name__ == "__main__":
    unittest.main()
