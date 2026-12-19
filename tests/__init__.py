"""Test suite package for NoSteam2Steam.

Imported before any test module, so the environment is isolated before the
``nosteam2steam`` package computes its paths:

* HOME and the XDG directories point to a throw-away directory, so tests can never
  read or write the real ``~/.local/share/noSteam2Steam`` or Steam installation.
* Dialogs use the headless backend; graphical sessions are hidden.
"""

import atexit
import os
import shutil
import tempfile

_TEST_HOME = tempfile.mkdtemp(prefix="nosteam2steam-tests-")
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)

os.environ["HOME"] = _TEST_HOME
os.environ["XDG_DATA_HOME"] = os.path.join(_TEST_HOME, ".local", "share")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_TEST_HOME, ".config")
os.environ["XDG_CACHE_HOME"] = os.path.join(_TEST_HOME, ".cache")
os.environ["NOSTEAM2STEAM_DIALOG"] = "none"
for _var in ("STEAM_DIR", "STEAM_HOME", "STEAM_ROOT", "DISPLAY", "WAYLAND_DISPLAY", "NOSTEAM2STEAM_UI_BACKEND"):
    os.environ.pop(_var, None)

TEST_HOME = _TEST_HOME
