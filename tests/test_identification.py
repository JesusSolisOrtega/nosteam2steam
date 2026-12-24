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

            # Must not false-match random catalog titles: the folder is left to the user.
            self.assertIsNone(match)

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
            ranked = repo.get_fuzzy_matches_by_tokens(["dead", "cells", "hades"], limit=1)
            self.assertEqual([r["game_name"] for r in ranked], ["Dead Cells"])

            # Mapping interface for install dirs
            self.assertIn("hades", repo.by_install_dir)
            self.assertIn("dead cells", repo.by_install_dir)
            self.assertNotIn("nonexistent", repo.by_install_dir)
            self.assertEqual(repo.by_install_dir["hades"]["game_name"], "Hades")

            # Backward compatibility views
            self.assertEqual(repo["xml"]["hades"], "Hades")
            self.assertIn("deadcells.exe", repo["yaml_by_exe"])
            self.assertEqual(repo.get("yaml_by_steam_id")["588650"]["game_name"], "Dead Cells")

    def test_ludusavi_alias_entries_resolve_to_the_game_they_name(self):
        import yaml

        from nosteam2steam.identification.manifest_compiler import manifest_db_is_current
        from nosteam2steam.identification.manifest_db import build_manifest_database

        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_path = Path(tmp_dir)
            yaml_path = temp_path / "manifest.yaml"
            xml_path = temp_path / "GBM_Official.xml"
            # The manifest lists alternative titles as entries holding only ``alias``.
            sample_yaml = {
                "Aces": {"alias": "Aces and Adventures"},
                "Aces and Adventures": {
                    "files": {"<winLocalAppDataLow>/Triple.B.Titles/Aces and Adventures": {}},
                    "steam": {"id": 1317860},
                },
                "Baldur's Gate III": {"alias": "Baldur's Gate 3"},
                "BG 3": {"alias": "Baldur's Gate III"},
                "Baldur's Gate 3": {
                    "files": {"<home>/Documents/Larian Studios/Baldur's Gate 3": {}},
                    "steam": {"id": 1086940},
                },
                "Loop A": {"alias": "Loop B"},
                "Loop B": {"alias": "Loop A"},
            }
            yaml_path.write_text(yaml.dump(sample_yaml), encoding="utf-8")
            xml_path.write_text(
                "<gbm><Game><Name>Baldur's Gate III</Name><ProcessName>bg3</ProcessName>"
                "<Path>%USERPROFILE%\\Documents\\Larian Studios\\Baldur's Gate 3</Path>"
                "<FolderSave>true</FolderSave></Game></gbm>",
                encoding="utf-8",
            )
            build_manifest_database(str(temp_path / "manifest.sqlite3"), str(yaml_path), str(xml_path))
            self.assertTrue(manifest_db_is_current(str(temp_path / "manifest.sqlite3")))
            repo = ManifestRepository(index_dir=str(temp_path))

            for title in ("Aces", "aces and adventures"):
                entry = repo.get_by_name(title)
                assert entry is not None
                self.assertEqual(entry["game_name"], "Aces and Adventures")
                self.assertEqual(entry["steam_id"], "1317860")
                self.assertTrue(entry["files"])

            for title in ("Baldur's Gate III", "BG 3", "Baldur's Gate 3"):
                entry = repo.get_by_name(title)
                assert entry is not None
                self.assertEqual(entry["game_name"], "Baldur's Gate 3")
                self.assertTrue(entry["files"])
                # The GBM entry is named like the alias; it belongs to the same game.
                assert entry["gbm_config"] is not None
                self.assertEqual(entry["gbm_config"]["original_name"], "Baldur's Gate III")

            entry = repo.get_by_exe("bg3.exe")
            assert entry is not None
            self.assertEqual(entry["game_name"], "Baldur's Gate 3")
            # A cycle of aliases has no game to point to: the entries stay as they are.
            self.assertIsNotNone(repo.get_by_name("Loop A"))
            # A GBM name written with other punctuation or spacing, as the first versions matched.
            gbm = repo.get_gbm_config_by_name("Baldurs Gate III")
            assert gbm is not None
            self.assertEqual(gbm["original_name"], "Baldur's Gate III")
            self.assertIsNone(repo.get_gbm_config_by_name("Baldur's Gate II"))
            repo.close()

    def test_manifest_database_from_an_older_version_is_rebuilt(self):
        import sqlite3
        from unittest.mock import patch

        import yaml

        from nosteam2steam.identification.manifest_compiler import manifest_db_is_current
        from nosteam2steam.identification.manifest_db import build_manifest_database

        with tempfile.TemporaryDirectory() as tmp_dir:
            temp_path = Path(tmp_dir)
            yaml_path = temp_path / "manifest.yaml"
            xml_path = temp_path / "GBM_Official.xml"
            sqlite_path = temp_path / "manifest.sqlite3"
            yaml_path.write_text(
                yaml.dump({
                    "Aces": {"alias": "Aces and Adventures"},
                    "Aces and Adventures": {"files": {"<home>/aces": {}}, "steam": {"id": 1317860}},
                }),
                encoding="utf-8",
            )
            build_manifest_database(str(sqlite_path), str(yaml_path), str(xml_path))
            conn = sqlite3.connect(sqlite_path)
            conn.execute("PRAGMA user_version = 0")
            conn.commit()
            conn.close()
            self.assertFalse(manifest_db_is_current(str(sqlite_path)))

            # The manifests did not change, so only the version tells that it is stale.
            with patch("nosteam2steam.identification.manifests.YAML_FILE", str(yaml_path)), patch(
                "nosteam2steam.identification.manifests.XML_FILE", str(xml_path)
            ):
                repo = ManifestRepository(index_dir=str(temp_path))
            self.assertTrue(manifest_db_is_current(str(sqlite_path)))
            entry = repo.get_by_name("Aces")
            assert entry is not None
            self.assertEqual(entry["game_name"], "Aces and Adventures")
            repo.close()

    def test_remote_manifest_newer_than_the_local_copy_is_downloaded(self):
        import calendar

        from nosteam2steam.identification.manifests import _is_remote_unchanged

        with tempfile.TemporaryDirectory() as tmp_dir:
            local = Path(tmp_dir) / "manifest.yaml"
            local.write_text("old", encoding="utf-8")
            saved = calendar.timegm((2026, 12, 7, 9, 0, 0))  # a Monday
            os.utime(local, (saved, saved))

            # Compared as text, "Fri, ..." sorted before "Mon ..." and this looked unchanged.
            self.assertFalse(_is_remote_unchanged(str(local), "Fri, 11 Dec 2026 10:00:00 GMT", None))
            self.assertTrue(_is_remote_unchanged(str(local), "Sun, 06 Dec 2026 10:00:00 GMT", None))
            self.assertFalse(_is_remote_unchanged(str(local), "not a date", None))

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

            from nosteam2steam.user_state import get_user_state_db

            get_user_state_db().save_unmatched_candidates([])
            matcher = GameMatcher(sync_folder=str(sync_dir), indexes=self.mock_indexes)
            results = matcher.associate_exes_with_ids()

            self.assertIn("Hades", results)
            self.assertEqual(results["Hades"]["steam_id"], "1145360")
            self.assertIn("Dead Cells", results)
            self.assertEqual(results["Dead Cells"]["game_name"], "Dead Cells")
            # Unknown to the catalog: offered in the manual addition assistant instead.
            self.assertNotIn("Indie Mystery Game", results)
            candidates = get_user_state_db().get_unmatched_candidates()
            self.assertEqual([c["folder_name"] for c in candidates], ["Indie Mystery Game"])
            self.assertEqual(candidates[0]["exe_path"], str(g3 / "mystery.exe"))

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

    def test_unmatched_candidate_executable_is_the_one_named_like_the_folder(self):
        """The executable offered for an unidentified folder is ranked as for identified
        games, not the shortest name: Run.exe is a helper here."""
        root = "/games/Hollow Knight v1.5.78"
        items = [
            {"path": f"{root}/Run.exe", "depth": 1, "type": "file"},
            {"path": f"{root}/hollow_knight.exe", "depth": 1, "type": "file"},
            {"path": f"{root}/tools/hollow_knight_editor.exe", "depth": 2, "type": "file"},
        ]
        candidate = GameMatcher._extract_unmatched_from_items("Hollow Knight v1.5.78", root, items)
        assert candidate is not None
        self.assertEqual(candidate["exe_path"], f"{root}/hollow_knight.exe")
        self.assertEqual(candidate["all_exes"][0], f"{root}/hollow_knight.exe")
        self.assertEqual(sorted(candidate["all_exes"]), sorted(item["path"] for item in items))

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

    def test_lutris_enhancement_keeps_the_gbm_configuration_found_by_identification(self):
        from unittest.mock import patch

        from nosteam2steam.identification.lutris import LutrisDataEnhancer

        gbm_config = {"original_name": "Game (GBM title)", "GBM_ID": "x", "windows_path": "%APPDATA%\\Game"}
        found = {
            "Game": {
                "game_name": "Game",
                "exe_path": "/games/Game/bin/game.exe",
                "lutris_id": "game",
                "gbm_config": gbm_config,
            }
        }
        with patch("nosteam2steam.identification.lutris.query_lutris_game_by_slug") as mock_slug:
            mock_slug.return_value = {"name": "Game: The Lutris Title", "slug": "game"}
            results = LutrisDataEnhancer(found).enhance_with_lutris_data()
        # Backups would look the configuration up by the Lutris title and miss it.
        self.assertEqual(results["Game"]["gbm_config"], gbm_config)

    def test_lutris_result_is_chosen_by_store_id_or_alternative_name(self):
        from unittest.mock import patch

        from nosteam2steam.identification.lutris import LutrisDataEnhancer

        catalog = {
            "iratus lord of the dead": [
                {"name": "Iratus: Necromancer Edition", "slug": "iratus-necromancer-edition"},
                {
                    "name": "Iratus: Lord of the Dead",
                    "slug": "iratus-lord-of-the-dead",
                    "provider_games": [
                        {"service": "gog", "slug": "1447412730"},
                        {"service": "steam", "slug": "807120"},
                    ],
                },
            ],
            "witcher 3": [
                {"name": "The Witcher 3 REDkit", "slug": "the-witcher-3-redkit"},
                {"name": "The Witcher 3: Wild Hunt", "slug": "the-witcher-3-wild-hunt",
                 "aliases": [{"slug": "witcher-3", "name": "Witcher 3"}]},
            ],
        }
        queries = []

        def search(term, session=None):
            queries.append(term)
            return catalog.get(term.lower(), [])  # like the real API: store IDs find nothing

        found = {
            "Iratus": {"game_name": "Iratus Lord of the Dead", "exe_path": "/g/i.exe", "steam_id": "807120",
                       "gog_id": "1447412730"},
            "W3": {"game_name": "Witcher 3", "exe_path": "/g/w.exe"},
        }
        with patch("nosteam2steam.identification.lutris.search_lutris_games", side_effect=search):
            results = LutrisDataEnhancer(found).enhance_with_lutris_data()
        self.assertEqual((results["Iratus"]["name"], results["Iratus"]["source"]), ("Iratus: Lord of the Dead", "Lutris"))
        self.assertEqual((results["W3"]["name"], results["W3"]["source"]), ("The Witcher 3: Wild Hunt", "Lutris"))
        # One search per game: searching a store ID never finds anything.
        self.assertEqual(sorted(queries), ["Iratus Lord of the Dead", "Witcher 3"])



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


def _catalog_repo() -> ManifestRepository:
    """A small catalogue with the shapes that broke identification on real folders."""
    games = [
        {"game_name": "7th Deep", "steam_id": "111", "files": {"<home>/7th": {}}},
        {"game_name": "Space Haven", "steam_id": "979110", "files": {"<base>/savegames": {}},
         "gbm_config": {"process_name": "spacehaven", "windows_path": "savegames"}},
        {"game_name": "Spacewar", "steam_id": "480", "files": {}},
        {"game_name": "Emberward", "steam_id": "222", "files": {"<winLocalAppData>/Emberward": {}}},
        {"game_name": "Iratus: Lord of the Dead", "gog_id": "1207664893", "files": {"<home>/iratus": {}},
         "gbm_config": {"process_name": "Iratus"}},
        {"game_name": "Hero Quest", "steam_id": "333", "files": {"<home>/hq": {}}},
    ]
    for g in games:
        g.setdefault("steam_id", "")
        g.setdefault("gog_id", "")
        g.setdefault("lutris_id", "")
    return ManifestRepository(preloaded={
        "xml": {},
        "yaml": {
            "_metadata": games,
            "by_exe": {},
            "by_path": {"binaries/win64/hq.exe": 5},
            "by_install_dir": {},
            "by_steam_id": {"111": 0, "979110": 1, "480": 2, "222": 3, "333": 5},
            "by_gog_id": {"1207664893": 4},
            "by_name": {"7th deep": 0, "space haven": 1, "spacewar": 2, "emberward": 3,
                        "iratus: lord of the dead": 4, "hero quest": 5},
            "by_name_fuzzy": {"7th": [0], "deep": [0], "space": [1, 2], "haven": [1], "spacewar": [2],
                              "emberward": [3], "iratus": [4], "lord": [4], "dead": [4],
                              "hero": [5], "quest": [5]},
        },
    })


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ")
    return path


class TestTitleHeuristics(unittest.TestCase):
    def test_one_shared_word_is_not_a_match(self):
        from nosteam2steam.identification.candidates import FUZZY_ACCEPT_SCORE
        from nosteam2steam.identification.heuristics import simple_match_score

        self.assertLess(simple_match_score("Menace from the Deep", "7th Deep"), FUZZY_ACCEPT_SCORE)
        self.assertLess(simple_match_score("deep", "Menace from the Deep"), FUZZY_ACCEPT_SCORE)
        self.assertEqual(simple_match_score("Space Haven", "space haven"), 100)
        self.assertEqual(simple_match_score("DeadCells", "Dead Cells"), 95)
        self.assertGreaterEqual(simple_match_score("Battle Brothers 2017", "Battle Brothers"), FUZZY_ACCEPT_SCORE)
        # Containment counts on whole words only.
        self.assertLess(simple_match_score("Hades", "Shades of Doom"), 50)

    def test_installers_and_crash_handlers_are_never_the_game(self):
        from nosteam2steam.identification.heuristics import is_ignored_executable, is_installer_executable

        for stem in ("unins000", "unins042", "setup_iratus_lord_of_the_dead_181.13.00_(64bit)_(47982)",
                     "UnityCrashHandler64", "CrashReportClient", "crash_reporter", "VC_redist.x64",
                     "setup", "Uninstall", "dxwebsetup", "UE4PrereqSetup_x64", "dotnetfx35"):
            self.assertTrue(is_ignored_executable(stem), stem)
            self.assertTrue(is_installer_executable(f"/games/x/{stem}.exe"), stem)
        for stem in ("CrashBandicoot", "Setupper", "Iratus", "spacehaven"):
            self.assertFalse(is_ignored_executable(stem), stem)
        # Generic names are skipped while identifying, but some games really launch
        # through them: they are not installers, so the user can still pick them.
        self.assertTrue(is_ignored_executable("Launcher"))
        self.assertFalse(is_installer_executable("/games/x/Launcher.exe"))

    def test_folder_release_noise_is_dropped(self):
        from nosteam2steam.identification.heuristics import clean_folder_name

        self.assertEqual(clean_folder_name("Emberward.v1.0"), "emberward")
        self.assertEqual(clean_folder_name("Queens.Domain.v1.01.03"), "queens domain")
        self.assertEqual(clean_folder_name("Slotbound-SteamRIP.com"), "slotbound")
        self.assertEqual(clean_folder_name("Iratus Lord of the Dead GOG"), "iratus lord of the dead")
        self.assertEqual(clean_folder_name("Battle Brothers (2017)"), "battle brothers")

    def test_executable_ranking_prefers_the_title_then_the_shallowest(self):
        from nosteam2steam.identification.heuristics import rank_executables

        ranked = rank_executables(
            ["/g/Space Haven/jre/bin/java.exe", "/g/Space Haven/spacehaven.exe", "/g/Space Haven/x/spacehaven.exe"],
            "Space Haven",
        )
        self.assertEqual(ranked[0], "/g/Space Haven/spacehaven.exe")


class TestIdentificationRegressions(unittest.TestCase):
    """Cases found running identification on a real game library."""

    def setUp(self):
        self.repo = _catalog_repo()
        self.tmp = tempfile.TemporaryDirectory()
        self.sync = Path(self.tmp.name) / "Games"
        self.sync.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _resolve(self, folder: str):
        return CandidateResolver(repository=self.repo, sync_folder=str(self.sync)).resolve(
            folder, str(self.sync / folder)
        )

    def test_single_shared_word_does_not_pick_another_game(self):
        folder = self.sync / "Menace from the Deep"
        exe = _touch(folder / "Menace from the Deep.exe")
        _touch(folder / "UnityCrashHandler64.exe")
        self.assertIsNone(self._resolve(folder.name))
        matcher = GameMatcher(sync_folder=str(self.sync), indexes=self.repo)
        _, match, candidate = matcher._resolve_single_folder(folder.name, str(folder))
        self.assertIsNone(match)
        assert candidate is not None
        self.assertEqual(candidate["all_exes"], [str(exe)])

    def test_folder_with_release_tag_matches_and_keeps_real_casing(self):
        exe = _touch(self.sync / "Emberward.v1.0" / "Emberward.v1.0" / "Emberward.exe")
        match = self._resolve("Emberward.v1.0")
        assert match is not None
        self.assertEqual(match["game_name"], "Emberward")
        self.assertEqual(match["exe_path"], str(exe))
        self.assertTrue(os.path.exists(match["exe_path"]))

    def test_app_id_in_an_emulator_config_next_to_a_deep_executable(self):
        folder = self.sync / "HQ Repack"
        binaries = folder / "HQGame" / "Binaries" / "Win64"
        exe = _touch(binaries / "HQGame-Win64-Shipping.exe")
        (binaries / "steam_emu.ini").write_text("[Settings]\nAppId=333\n")
        match = PlatformResolver(repository=self.repo).resolve(folder.name, str(folder))
        assert match is not None
        self.assertEqual((match["game_name"], match["steam_id"], match["exe_path"]), ("Hero Quest", "333", str(exe)))

    def test_deep_config_files_away_from_executables_or_too_large_are_not_read(self):
        folder = self.sync / "Other Repack"
        _touch(folder / "Game" / "Binaries" / "Win64" / "Other.exe")
        (folder / "Game" / "Content" / "Config" / "Sub").mkdir(parents=True)
        (folder / "Game" / "Content" / "Config" / "Sub" / "steam_emu.ini").write_text("AppId=333\n")
        (folder / "Game" / "Binaries" / "Win64" / "data.json").write_text('{"appid": 333, "x": "' + "a" * 1024 * 1024 + '"}')
        self.assertIsNone(PlatformResolver(repository=self.repo).resolve(folder.name, str(folder)))

    def test_nested_launch_path_is_looked_up_relative_to_the_install_folder(self):
        exe = _touch(self.sync / "Release Folder" / "Binaries" / "Win64" / "HQ.exe")
        match = self._resolve("Release Folder")
        assert match is not None
        self.assertEqual(match["game_name"], "Hero Quest")
        self.assertEqual(match["exe_path"], str(exe))

    def test_bundled_java_runtime_does_not_name_the_game(self):
        meta = [{"game_name": "8BitMMO", "steam_id": "1", "gog_id": "", "lutris_id": "", "files": {}}]
        repo = ManifestRepository(preloaded={"xml": {}, "yaml": {
            "_metadata": meta, "by_exe": {"javaw.exe": 0}, "by_path": {}, "by_install_dir": {},
            "by_steam_id": {}, "by_gog_id": {}, "by_name": {}, "by_name_fuzzy": {},
        }})
        resolver = CandidateResolver(repository=repo, sync_folder=str(self.sync))
        for folder in ("Some Java Game", "8BitMMO"):
            _touch(self.sync / folder / "jre" / "bin" / "javaw.exe")
            _touch(self.sync / folder / (folder.replace(" ", "") + ".exe"))
        other = resolver.resolve("Some Java Game", str(self.sync / "Some Java Game"))
        self.assertNotEqual((other or {}).get("game_name"), "8BitMMO")
        own = resolver.resolve("8BitMMO", str(self.sync / "8BitMMO"))
        self.assertEqual((own or {}).get("game_name"), "8BitMMO")

    def test_launcher_only_folder_is_offered_for_manual_addition(self):
        folder = self.sync / "Obscure Game"
        exe = _touch(folder / "Launcher.exe")
        matcher = GameMatcher(sync_folder=str(self.sync), indexes=self.repo)
        _, match, candidate = matcher._resolve_single_folder(folder.name, str(folder))
        self.assertIsNone(match)
        assert candidate is not None
        self.assertEqual(candidate["all_exes"], [str(exe)])

    def test_installer_only_folder_is_not_a_game(self):
        folder = self.sync / "Iratus Lord of the Dead GOG"
        _touch(folder / "setup_iratus_lord_of_the_dead_181.13.00_(64bit)_(47982).exe")
        (folder / "setup_iratus_lord_of_the_dead_181.13.00_(64bit)_(47982)-1.bin").write_bytes(b"x")
        matcher = GameMatcher(sync_folder=str(self.sync), indexes=self.repo)
        folder_name, match, candidate = matcher._resolve_single_folder(folder.name, str(folder))
        self.assertIsNone(match)
        self.assertIsNone(candidate)

    def test_unknown_steam_appid_falls_back_to_the_title(self):
        folder = self.sync / "Space Haven"
        _touch(folder / "spacehaven.exe")
        (folder / "steam_appid.txt").write_text("3928990", encoding="utf-8")
        match = PlatformResolver(repository=self.repo).resolve("Space Haven", str(folder))
        assert match is not None
        self.assertEqual(match["game_name"], "Space Haven")
        self.assertEqual(match["steam_id"], "979110")
        self.assertIn("<base>/savegames", match["files"])
        self.assertIn("gbm_config", match)

    def test_placeholder_appid_480_is_not_spacewar(self):
        folder = self.sync / "Emberward"
        _touch(folder / "Emberward.exe")
        (folder / "steam_appid.txt").write_text("480", encoding="utf-8")
        match = PlatformResolver(repository=self.repo).resolve("Emberward", str(folder))
        assert match is not None
        self.assertEqual(match["game_name"], "Emberward")
        self.assertEqual(match["steam_id"], "222")

    def test_gog_info_carries_the_gbm_config(self):
        import json

        folder = self.sync / "Iratus Lord of the Dead"
        _touch(folder / "Iratus.exe")
        (folder / "goggame-1207664893.info").write_text(json.dumps({
            "gameId": "1207664893", "rootGameId": "1207664893", "name": "Iratus: Lord of the Dead",
            "playTasks": [{"isPrimary": True, "path": "Iratus.exe"}],
        }), encoding="utf-8")
        match = PlatformResolver(repository=self.repo).resolve(folder.name, str(folder))
        assert match is not None
        self.assertEqual(match["gog_id"], "1207664893")
        self.assertEqual(match["gbm_config"], {"process_name": "Iratus"})

    def test_fuzzy_candidates_sharing_more_words_come_first(self):
        results = self.repo.get_fuzzy_matches_by_tokens(["space", "haven"], limit=1)
        self.assertEqual([r["game_name"] for r in results], ["Space Haven"])


class TestLaunchPathSelection(unittest.TestCase):
    def test_vulkan_is_only_probed_for_vulkan_variants(self):
        from unittest.mock import patch

        from nosteam2steam.identification import paths

        with tempfile.TemporaryDirectory() as tmp_dir:
            x64 = _touch(Path(tmp_dir) / "game_x64.exe")
            _touch(Path(tmp_dir) / "game_x86.exe")
            with patch.object(paths, "supports_vulkan", side_effect=AssertionError("vulkaninfo was run")), \
                    patch.object(paths, "is_64bit_system", return_value=True):
                self.assertEqual(paths.select_best_path("game_x86.exe", tmp_dir), str(x64))

    def test_a_folder_name_does_not_count_as_a_build(self):
        """Only the game's own path tells its builds apart: the whole path was compared, so a
        folder above them named ``vkQuake`` or ``Win64 Games`` counted for every build."""
        from unittest.mock import patch

        from nosteam2steam.identification import paths

        with tempfile.TemporaryDirectory() as tmp_dir:
            vk_folder = Path(tmp_dir) / "vkQuake"
            x64 = _touch(vk_folder / "game_x64.exe")
            _touch(vk_folder / "game_x86.exe")
            with patch.object(paths, "supports_vulkan", side_effect=AssertionError("vulkaninfo was run")), \
                    patch.object(paths, "is_64bit_system", return_value=True):
                self.assertEqual(paths.select_best_path("game_x86.exe", str(vk_folder)), str(x64))

            win64_folder = Path(tmp_dir) / "Win64 Games"
            x64 = _touch(win64_folder / "game_x64.exe")
            _touch(win64_folder / "game_x86vk.exe")
            with patch.object(paths, "supports_vulkan", return_value=True), \
                    patch.object(paths, "is_64bit_system", return_value=True):
                self.assertEqual(paths.select_best_path("game_x64.exe", str(win64_folder)), str(x64))

    def test_mac_only_launch_paths_are_skipped(self):
        from unittest.mock import patch

        from nosteam2steam.identification import paths

        launch = {
            "<base>/Game.app/Contents/MacOS/Game": [{"when": [{"os": "mac"}]}],
            "<base>/Game.app": [{"when": [{"os": "mac"}]}],
            "<base>/Game.exe": [{"when": [{"os": "windows", "bit": 64}]}],
            "<base>/shared/run": [{"when": [{"os": "mac"}]}, {"when": [{"os": "linux"}]}],
            "<base>/any.exe": [],
        }
        with patch.object(paths.platform, "system", return_value="Linux"):
            self.assertEqual(
                sorted(paths.sort_launch_paths(launch)), ["<base>/Game.exe", "<base>/any.exe", "<base>/shared/run"]
            )

    def test_vulkan_drivers_count_when_vulkaninfo_is_not_installed(self):
        from unittest.mock import patch

        from nosteam2steam.identification import paths

        with tempfile.TemporaryDirectory() as icd_dir:
            paths.supports_vulkan.cache_clear()
            try:
                with patch.object(paths.subprocess, "run", side_effect=FileNotFoundError), \
                        patch.object(paths, "VULKAN_ICD_DIR", icd_dir):
                    self.assertFalse(paths.supports_vulkan())
                    paths.supports_vulkan.cache_clear()
                    _touch(Path(icd_dir) / "radeon_icd.x86_64.json")
                    self.assertTrue(paths.supports_vulkan())
            finally:
                paths.supports_vulkan.cache_clear()


class TestUnmatchedCandidates(unittest.TestCase):
    def setUp(self):
        from nosteam2steam.user_state import get_user_state_db

        self.db = get_user_state_db()
        self.db.save_unmatched_candidates([])
        self.db.save_installed_games({})
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.db.save_unmatched_candidates([])
        self.db.save_installed_games({})
        self.tmp.cleanup()

    def _scan(self, sync: Path):
        GameMatcher(sync_folder=str(sync), indexes=_catalog_repo()).associate_exes_with_ids()
        return sorted(c["folder_name"] for c in self.db.get_unmatched_candidates())

    def test_each_sync_folder_keeps_its_own_candidates(self):
        internal, sd_card = self.root / "Games", self.root / "SD"
        _touch(internal / "Unknown One" / "one.exe")
        _touch(sd_card / "Unknown Two" / "two.exe")
        self._scan(internal)
        self.assertEqual(self._scan(sd_card), ["Unknown One", "Unknown Two"])

    def test_candidates_of_removed_folders_are_cleared(self):
        sync = self.root / "Games"
        exe = _touch(sync / "Unknown One" / "one.exe")
        self.assertEqual(self._scan(sync), ["Unknown One"])
        exe.unlink()
        self.assertEqual(self._scan(sync), [])

    def test_registered_games_are_not_offered_again(self):
        sync = self.root / "Games"
        exe = _touch(sync / "Old Unknown" / "old.exe")
        self.db.save_installed_games({"Old Unknown": {"name": "Old Unknown", "exe_path": str(exe)}})
        self.assertEqual(self._scan(sync), [])

    def test_user_selected_game_with_its_executable_at_the_top_is_excluded(self):
        excluded = GameDataManager.get_excluded_folders(
            "/Games", {"Hades": {"user_selected": True, "exe_path": "/Games/Hades/Hades.exe"}}
        )
        self.assertEqual(excluded, {"hades"})
        self.assertEqual(
            GameDataManager.get_excluded_folders("/Games", {"X": {"exe_path": "/Games/loose.exe"}}), set()
        )


class TestExecutableStability(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.game = Path(self.tmp.name) / "Games" / "Dead Weight"

    def tearDown(self):
        self.tmp.cleanup()

    def _keep(self, old: str, new: str) -> str:
        from nosteam2steam.identification.data_manager import keep_known_executable

        return keep_known_executable("Dead Weight", {"exe_path": old}, {"exe_path": new})["exe_path"]

    def test_existing_executable_is_kept(self):
        old = _touch(self.game / "Dead_weight.console.exe")
        new = _touch(self.game / "Dead_weight.exe")
        self.assertEqual(self._keep(str(old), str(new)), str(old))

    def test_missing_or_non_game_executables_are_replaced(self):
        new = _touch(self.game / "Dead_weight.exe")
        self.assertEqual(self._keep(str(self.game / "dead_weight.exe").lower(), str(new)), str(new))
        installer = _touch(self.game / "setup_dead_weight_1.0_(123).exe")
        self.assertEqual(self._keep(str(installer), str(new)), str(new))

    def test_executable_of_another_folder_is_not_kept(self):
        other = _touch(Path(self.tmp.name) / "Games" / "Other" / "other.exe")
        new = _touch(self.game / "Dead_weight.exe")
        self.assertEqual(self._keep(str(other), str(new)), str(new))


class TestNonLaunchableGames(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.games = Path(self.tmp.name) / "Games"

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_launchable_games_get_shortcuts_and_records_are_kept(self):
        from nosteam2steam.identification.data_manager import is_launchable
        from nosteam2steam.steam.shortcuts import load_games
        from nosteam2steam.user_state import get_user_state_db

        alive = _touch(self.games / "Alive" / "alive.exe")
        installer = _touch(self.games / "Iratus GOG" / "setup_iratus_1.0_(47982).exe")
        manual_installer = _touch(self.games / "Odd" / "setup_odd_launcher.exe")
        games = {
            "Alive": {"name": "Alive", "exe_path": str(alive)},
            "Gone": {"name": "Gone", "exe_path": str(self.games / "Gone" / "gone.exe")},
            "Gone manual": {"name": "Gone manual", "exe_path": str(self.games / "G2" / "x.exe"), "user_selected": True},
            "Iratus GOG": {"name": "Iratus GOG", "exe_path": str(installer)},
            "Odd": {"name": "Odd", "exe_path": str(manual_installer), "user_selected": True},
        }
        self.assertEqual(sorted(k for k, g in games.items() if is_launchable(g)), ["Alive", "Odd"])

        db = get_user_state_db()
        try:
            db.save_installed_games(games)
            self.assertEqual(sorted(load_games(db)), ["Alive", "Odd"])
            self.assertEqual(sorted(db.get_installed_games()), sorted(games))  # nothing deleted
        finally:
            db.save_installed_games({})

    def test_registered_game_with_a_missing_executable_is_offered_again(self):
        from nosteam2steam.user_state import get_user_state_db

        db = get_user_state_db()
        try:
            _touch(self.games / "Menace" / "Menace.exe")
            db.save_installed_games({"Menace": {"exe_path": str(self.games / "menace" / "menace.exe")}})
            db.save_unmatched_candidates([])
            GameMatcher(sync_folder=str(self.games), indexes=_catalog_repo()).associate_exes_with_ids()
            self.assertEqual([c["folder_name"] for c in db.get_unmatched_candidates()], ["Menace"])
        finally:
            db.save_installed_games({})
            db.save_unmatched_candidates([])
