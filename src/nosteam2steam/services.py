"""System service management and systemd integration across Linux distributions."""

import logging
from pathlib import Path
import subprocess
from typing import Optional

import requests

from nosteam2steam import ui
from nosteam2steam.config import SERVICE_FILE
from nosteam2steam.i18n import _

logger = logging.getLogger(__name__)


def get_syncthing_service_name() -> str:
    """Detects whether host distribution uses standard syncthing.service or SteamOS syncthingy.service."""
    for service in ("syncthing.service", "syncthingy.service"):
        if is_service_active(service) or is_service_enabled(service):
            return service

    user_systemd = Path.home() / ".config/systemd/user"
    if (user_systemd / "syncthing.service").exists():
        return "syncthing.service"
    if (user_systemd / "syncthingy.service").exists():
        return "syncthingy.service"

    return "syncthing.service"


def is_service_active(service_name: str = "syncthing.service") -> bool:
    """Checks whether the specified systemd user unit is active."""
    return (
        subprocess.run(
            ["systemctl", "--user", "is-active", service_name],
            capture_output=True,
        ).returncode
        == 0
    )


def is_service_enabled(service_name: str = "syncthing.service") -> bool:
    """Checks whether the specified systemd user unit is enabled."""
    return (
        subprocess.run(
            ["systemctl", "--user", "is-enabled", service_name],
            capture_output=True,
        ).returncode
        == 0
    )


def _check_syncthing_service_present(service_name: str) -> bool:
    user_systemd = Path.home() / ".config/systemd/user"
    return (
        is_service_active(service_name)
        or is_service_enabled(service_name)
        or (user_systemd / service_name).exists()
        or SERVICE_FILE.exists()
    )


def _install_syncthingy_service() -> bool:
    install = ui.ask_question(
        title=_("Service Not Found"),
        text=_(
            "Neither Syncthing nor SyncThingy service was detected.\nInstall SyncThingy user service in background?"
        ),
        ok_label=_("Install"),
        cancel_label=_("Cancel"),
    )
    if not install:
        return False

    try:
        SERVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
        resp = requests.get(
            "https://raw.githubusercontent.com/zocker-160/SyncThingy/master/linux_packaging/syncthingy.service",
            timeout=10,
        )
        resp.raise_for_status()
        SERVICE_FILE.write_text(resp.text, encoding="utf-8")
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, timeout=10)
        ui.show_info(
            title=_("Service Installed"),
            text=_("Service installed. Run again to manage its state."),
            timeout=2,
        )
    except Exception as e:
        logger.error(f"Failed to install service: {e}")
        ui.show_error(title=_("Service Error"), text=f"{e}")
    return False


def _show_syncthing_dialog(service_name: str, display_label: str) -> Optional[str]:
    active = is_service_active(service_name)
    status_text = _("ACTIVE") if active else _("INACTIVE")
    toggle_label = (
        _("Deactivate {service}", service=display_label)
        if active
        else _("Activate {service}", service=display_label)
    )
    return ui.show_radiolist(
        title=_("{service} Service Control", service=display_label),
        text=_(
            "Service: {name}\nStatus: {status}\nSystem restart required for complete application.",
            name=service_name,
            status=status_text,
        ),
        items=[
            (toggle_label, "", True),
            (_("Exit"), "", False),
        ],
        width=380,
        height=250,
    )


def _toggle_service_state(service_name: str, display_label: str) -> bool:
    active = is_service_active(service_name)
    try:
        if active:
            subprocess.run(["systemctl", "--user", "stop", service_name], check=True)
            subprocess.run(["systemctl", "--user", "disable", service_name], check=True)
        else:
            subprocess.run(["systemctl", "--user", "enable", service_name], check=True)
            subprocess.run(["systemctl", "--user", "start", service_name], check=True)

        action_text = _("deactivated") if active else _("activated")
        ui.show_info(
            title=_("Service Updated"),
            text=_(
                "{service} ({name}) {action}.\nRestart recommended.",
                service=display_label,
                name=service_name,
                action=action_text,
            ),
            timeout=2,
        )
        return True
    except subprocess.CalledProcessError:
        ui.show_error(
            title=_("Service Error"),
            text=_("Error changing status for {service}.", service=service_name),
        )
        return False


def manage_syncthing_service() -> bool:
    """
    Displays an interactive dialog allowing the user to inspect,
    install, activate, or deactivate the background Syncthing/SyncThingy systemd user service.
    """
    service_name = get_syncthing_service_name()
    display_label = "SyncThingy" if "syncthingy" in service_name else "Syncthing"

    if not _check_syncthing_service_present(service_name):
        return _install_syncthingy_service()

    choice = _show_syncthing_dialog(service_name, display_label)
    if not choice or choice == _("Exit") or "Exit" in choice:
        return False

    toggle_pattern = (
        "Deactivate",
        "Activate",
        _("Deactivate {service}", service=display_label),
        _("Activate {service}", service=display_label),
    )
    if any(pat in choice for pat in toggle_pattern):
        return _toggle_service_state(service_name, display_label)

    return False
