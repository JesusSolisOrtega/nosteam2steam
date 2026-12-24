"""Unit tests for Steam grid artwork downloading and fallback cascade."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from nosteam2steam.steam.grid import (
    get_gog_images,
    get_steam_images,
    save_grid_images,
    search_steam_app_id,
)


class TestGrid(unittest.TestCase):
    def setUp(self):
        from nosteam2steam.steam.grid import miss_cache

        miss_cache.reset()

    def test_get_steam_images(self):
        urls = get_steam_images("367520")
        self.assertIn("header", urls)
        self.assertIn("library_hero", urls)
        self.assertIn("logo", urls)
        self.assertIn("library_600x900", urls)
        self.assertEqual(urls["library_600x900"], "https://cdn.akamai.steamstatic.com/steam/apps/367520/library_600x900.jpg")

    @patch("requests.Session.get")
    def test_get_gog_images(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "images": {
                "icon": "//images-1.gog-statics.com/icon.png",
                "background": "//images-1.gog-statics.com/bg.jpg",
                "logo": "//images-1.gog-statics.com/logo.png",
            }
        }
        mock_get.return_value = mock_resp

        gog_imgs = get_gog_images("1308320804")
        self.assertEqual(gog_imgs["icon"], "https://images-1.gog-statics.com/icon.png")
        self.assertEqual(gog_imgs["background"], "https://images-1.gog-statics.com/bg.jpg")
        self.assertEqual(gog_imgs["logo"], "https://images-1.gog-statics.com/logo.png")

    @patch("requests.Session.get")
    def test_search_steam_app_id_success(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "total": 1,
            "items": [{"id": 367520, "name": "Hollow Knight"}]
        }
        mock_get.return_value = mock_resp

        appid = search_steam_app_id("Hollow Knight")
        self.assertEqual(appid, "367520")

    @patch("requests.Session.get")
    def test_search_steam_app_id_needs_the_same_title(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "items": [
                {"id": 1030300, "name": "Hollow Knight: Silksong"},
                {"id": 598190, "name": "Hollow Knight - Official Soundtrack"},
                {"id": 367520, "name": "Hollow Knight"},
            ]
        }
        mock_get.return_value = mock_resp
        self.assertEqual(search_steam_app_id("Hollow Knight"), "367520")

        mock_resp.json.return_value = {"items": [{"id": 2146170, "name": "Baten Kaitos I & II HD Remaster"}]}
        self.assertIsNone(search_steam_app_id("Baten Kaitos"))

    @patch("requests.Session.get")
    def test_search_steam_app_id_not_found(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"total": 0, "items": []}
        mock_get.return_value = mock_resp

        appid = search_steam_app_id("NonexistentGame123456")
        self.assertIsNone(appid)

    @patch("nosteam2steam.steam.grid.download_image")
    @patch("nosteam2steam.steam.grid.search_steam_app_id")
    def test_save_grid_images_steam_and_fallback(self, mock_search, mock_download):
        mock_search.return_value = "367520"

        # Simulate download_image returning True for all requests
        mock_download.return_value = True

        with tempfile.TemporaryDirectory() as tmp_dir:
            game_data = {
                "name": "Hollow Knight",
                "providers": [],
                "banner_url": "https://lutris.net/banner.jpg",
                "background_image": "https://lutris.net/bg.jpg",
                "coverart": "https://lutris.net/cover.jpg",
                "icon_url": "https://lutris.net/icon.png",
            }

            result = save_grid_images(
                app_id_short="12345678",
                user_config_dir=tmp_dir,
                game_data=game_data,
                bigpicture_appid="87654321",
                exe_path=None
            )

            # Check that files were assigned
            self.assertIn("header", result)
            self.assertIn("library_hero", result)
            self.assertIn("logo", result)
            self.assertIn("library_600x900", result)
            self.assertIn("icon", result)

            self.assertTrue(result["library_600x900"].endswith("12345678p.jpg"))
            self.assertTrue(result["library_hero"].endswith("12345678_hero.jpg"))
            self.assertTrue(result["logo"].endswith("12345678_logo.png"))
            self.assertTrue(result["header"].endswith("12345678.jpg"))
            self.assertTrue(result["icon"].endswith("12345678.png"))

    @patch("nosteam2steam.steam.grid.extract_icon")
    @patch("nosteam2steam.steam.grid.download_image")
    @patch("nosteam2steam.steam.grid.search_steam_app_id")
    def test_icon_emergency_fallback_to_exe(self, mock_search, mock_download, mock_extract):
        mock_search.return_value = None
        # Network download fails
        mock_download.return_value = False
        mock_extract.return_value = True

        with tempfile.TemporaryDirectory() as tmp_dir:
            dummy_exe = Path(tmp_dir) / "game.exe"
            dummy_exe.touch()

            game_data = {
                "name": "Local Game",
                "providers": [],
                "icon_url": "https://lutris.net/failed_icon.png",
            }

            result = save_grid_images(
                app_id_short="9999",
                user_config_dir=tmp_dir,
                game_data=game_data,
                exe_path=str(dummy_exe)
            )

            # extract_icon should have been called as fallback
            mock_extract.assert_called_once()
            self.assertIn("icon", result)
            self.assertTrue(result["icon"].endswith("9999.ico"))

    @patch("nosteam2steam.steam.grid.download_image")
    @patch("nosteam2steam.steam.grid.search_steam_app_id")
    def test_save_grid_images_fast_path_avoids_network(self, mock_search, mock_download):
        with tempfile.TemporaryDirectory() as tmp_dir:
            grid_dir = Path(tmp_dir) / "grid"
            icons_dir = Path(tmp_dir) / "icons"
            grid_dir.mkdir()
            icons_dir.mkdir()

            app_id = "5555"
            # Pre-create all images
            (grid_dir / f"{app_id}.jpg").write_bytes(b"header")
            (grid_dir / f"{app_id}_hero.jpg").write_bytes(b"hero")
            (grid_dir / f"{app_id}_logo.png").write_bytes(b"logo")
            (grid_dir / f"{app_id}p.jpg").write_bytes(b"poster")
            (icons_dir / f"{app_id}.ico").write_bytes(b"icon")

            game_data = {"name": "Cached Game", "providers": []}

            result = save_grid_images(
                app_id_short=app_id,
                user_config_dir=tmp_dir,
                game_data=game_data,
                exe_path=None,
            )

            # Assert fast path was taken without any network lookups or downloads
            mock_search.assert_not_called()
            mock_download.assert_not_called()
            self.assertEqual(len(result), 5)
            self.assertIn("icon", result)


if __name__ == "__main__":
    unittest.main()


class TestArtworkMissCache(unittest.TestCase):
    def setUp(self):
        from nosteam2steam.steam.grid import miss_cache

        miss_cache.reset()

    @patch("requests.Session.get")
    def test_404_is_not_requested_again_and_survives_restart(self, mock_get):
        from nosteam2steam.steam.grid import download_image, miss_cache

        mock_get.return_value = MagicMock(status_code=404, content=b"")
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = str(Path(tmp) / "misses.json")
            miss_cache.load(cache_file)
            target = str(Path(tmp) / "img.jpg")
            self.assertFalse(download_image("https://example.invalid/a.jpg", target))
            self.assertFalse(download_image("https://example.invalid/a.jpg", target))
            self.assertEqual(mock_get.call_count, 1)
            miss_cache.save()

            miss_cache.reset()
            miss_cache.load(cache_file)
            self.assertFalse(download_image("https://example.invalid/a.jpg", target))
            self.assertEqual(mock_get.call_count, 1)

    @patch("requests.Session.get")
    def test_network_errors_are_not_cached(self, mock_get):
        from nosteam2steam.steam.grid import download_image

        mock_get.side_effect = OSError("offline")
        with tempfile.TemporaryDirectory() as tmp:
            target = str(Path(tmp) / "img.jpg")
            download_image("https://example.invalid/b.jpg", target)
            download_image("https://example.invalid/b.jpg", target)
        self.assertEqual(mock_get.call_count, 2)


class TestDeleteGameImages(unittest.TestCase):
    def test_only_artwork_of_nosteam2steam_shortcuts_is_deleted(self):
        """The grid and icons folders also hold the artwork of Steam games and of shortcuts
        made by the user or other tools (Steam ROM Manager); only ours is deleted, also
        the artwork of an AppID a game had before."""
        from nosteam2steam import dialogs
        from nosteam2steam.steam.ids import generate_app_id, generate_short_app_id
        from nosteam2steam.user_state import UserStateDatabase

        with tempfile.TemporaryDirectory() as tmp:
            db = UserStateDatabase(str(Path(tmp) / "state.sqlite3"), auto_migrate=False)
            exe, old_exe = "/games/Iratus/Iratus.exe", "/games/Iratus/bin/Iratus.exe"
            short, long_id = generate_short_app_id(exe, "Iratus"), generate_app_id(exe, "Iratus")
            old_short, old_long = generate_short_app_id(old_exe, "Iratus"), generate_app_id(old_exe, "Iratus")
            db.save_steam_shortcuts({
                "Iratus": {"install_dir": "Iratus", "exe_path": exe, "app_id_short": short, "app_id_long": long_id}
            })
            db.record_id_association("Iratus", "steam_short", old_short)
            foreign_short = generate_short_app_id("/roms/snes/game.sfc", "SNES Game")
            foreign_long = generate_app_id("/roms/snes/game.sfc", "SNES Game")

            config = Path(tmp) / "userdata" / "123" / "config"
            ours = [
                f"grid/{short}.jpg", f"grid/{short}p.jpg", f"grid/{short}_hero.jpg", f"grid/{short}_logo.png",
                f"grid/{short}.json", f"grid/{long_id}.jpg", f"icons/{short}.ico",
                f"grid/{old_short}p.jpg", f"grid/{old_long}.jpg", f"icons/{old_short}.png",
            ]
            kept = [
                "grid/588650.jpg", "grid/588650p.png", "grid/588650_hero.jpg", "grid/588650_logo.png",
                f"grid/{foreign_short}p.png", f"grid/{foreign_long}.png", f"icons/{foreign_short}.png",
                f"grid/{short}_notes.txt", "grid/readme.txt",
            ]
            for rel in ours + kept:
                (config / rel).parent.mkdir(parents=True, exist_ok=True)
                (config / rel).write_bytes(b"x")

            with patch.object(dialogs, "STEAM_USERDATA_DIR", str(Path(tmp) / "userdata")), \
                 patch.object(dialogs, "get_current_user", return_value="123"), \
                 patch("nosteam2steam.user_state.get_user_state_db", return_value=db):
                self.assertTrue(dialogs.delete_games_images())

            remaining = sorted(str(p.relative_to(config)) for p in config.rglob("*") if p.is_file())
            self.assertEqual(remaining, sorted(kept))
            db.close()
