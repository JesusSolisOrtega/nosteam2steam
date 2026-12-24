"""Interactive storage management menu for NoSteam2Steam."""

import logging

from nosteam2steam import ui
from nosteam2steam.i18n import _
from nosteam2steam.storage.metrics import interactive_purge_baks, interactive_storage_audit
from nosteam2steam.storage.orphan_inspector import interactive_orphan_inspector

logger = logging.getLogger(__name__)


def _dispatch_storage_option(choice: str) -> None:
    if choice == "1":
        interactive_storage_audit()
    elif choice == "2":
        interactive_orphan_inspector()
    elif choice == "3":
        interactive_purge_baks()


def show_storage_menu() -> None:
    """Interactive GUI controller for storage auditing, prefix reclamation, and snapshot purging."""
    while True:
        menu_items = [
            ("1", _("Storage Metrics and Audit")),
            ("2", _("Inspect & Clean Orphan Proton Prefixes")),
            ("3", _("Purge Verified Snapshots (.bak)")),
            ("4", _("Back")),
        ]
        choice = ui.show_menu(
            title=_("Storage Management"),
            text=_("Select a storage maintenance task:"),
            menu_items=menu_items,
            width=540,
            height=300,
        )
        if not choice or choice == "4":
            break
        _dispatch_storage_option(choice)

