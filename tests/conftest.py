"""Common test fixtures and mocks for the test suite."""

import subprocess
from unittest.mock import MagicMock, patch

import pytest

import tests  # noqa: F401  (isolates HOME/XDG before the package is imported)


@pytest.fixture(autouse=True)
def prevent_zenity_gui_in_tests():
    """Globally intercepts any subprocess call to Zenity, preventing GUI windows during tests."""
    orig_run = subprocess.run
    orig_popen = subprocess.Popen

    def safe_run(*args, **kwargs):
        cmd = args[0] if args else kwargs.get("args", [])
        if isinstance(cmd, (list, tuple)) and cmd and any(t in str(cmd[0]) for t in ("zenity", "kdialog")):
            mock_res = MagicMock()
            mock_res.returncode = 0
            mock_res.stdout = ""
            mock_res.stderr = ""
            return mock_res
        return orig_run(*args, **kwargs)

    def safe_popen(*args, **kwargs):
        cmd = args[0] if args else kwargs.get("args", [])
        if isinstance(cmd, (list, tuple)) and cmd and any(t in str(cmd[0]) for t in ("zenity", "kdialog")):
            mock_proc = MagicMock()
            mock_proc.poll.return_value = None
            mock_proc.stdin = MagicMock()
            mock_proc.terminate.return_value = None
            mock_proc.wait.return_value = 0
            return mock_proc
        return orig_popen(*args, **kwargs)

    with patch("subprocess.run", side_effect=safe_run), patch("subprocess.Popen", side_effect=safe_popen):
        yield


@pytest.fixture(autouse=True)
def enforce_english_locale_in_tests():
    """Guarantees tests execute with default English language regardless of host state."""
    from nosteam2steam import i18n

    orig_lang = i18n._current_language
    i18n.set_language("en", persist=False)
    yield
    i18n._current_language = orig_lang


@pytest.fixture(autouse=True)
def reset_ui_backend():
    """Each test starts with the headless dialog backend unless it selects another one."""
    from nosteam2steam import ui

    ui.set_backend(None)
    yield
    ui.set_backend(None)


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    """Tests never reach the Internet: outgoing TCP/UDP connections fail immediately."""
    import socket

    real_connect = socket.socket.connect

    def guarded_connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            raise OSError("Network access is disabled during tests")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    yield
