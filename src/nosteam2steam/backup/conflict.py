"""Interactive conflict resolution and backup disambiguation dialogs."""

from datetime import datetime
import logging
from typing import Optional, Tuple

from nosteam2steam import ui
from nosteam2steam.backup.sync import ConflictInfo
from nosteam2steam.i18n import _

logger = logging.getLogger(__name__)


def show_backup_selection_dialog(backups_info):
    """
    Displays a Zenity radiolist dialog allowing the user to disambiguate
    between multiple existing backups for the same target save path.
    """
    try:
        if not backups_info:
            return -1

        items = []
        default_option = 0

        for i, backup in enumerate(backups_info):
            is_recent = backup.get("most_recent", False)
            recent_text = _(" (MOST RECENT)") if is_recent else ""
            reg_text = _(" [REGISTRY]") if backup.get("has_registry") else ""

            size_bytes = backup.get("size_bytes", 0)
            if size_bytes >= 1024 * 1024:
                size_str = f"{size_bytes / (1024 * 1024):.2f} MB"
            elif size_bytes >= 1024:
                size_str = f"{size_bytes / 1024:.1f} KB"
            elif size_bytes > 0:
                size_str = f"{size_bytes} B"
            else:
                size_str = ""
            size_part = f" | {_('Size')}: {size_str}" if size_str else ""

            backup_text = (
                f"{backup['file'].name}{recent_text}{reg_text}{size_part} | "
                f"{_('Folder')}: {backup['folder']} | "
                f"{_('Date')}: {backup['modification_date']} | "
                f"{_('Path')}: {backup['original_path']}"
            )

            items.append((str(i), backup_text, is_recent))
            if is_recent:
                default_option = i

        choice = ui.show_radiolist(
            title=_("Backup Selection"),
            text=_("Multiple backups found for the same path. Select which one to keep:"),
            items=items,
            width=800,
            height=600,
        )

        if choice is None:
            return -1

        return int(choice) if choice.isdigit() else default_option

    except Exception as e:
        logger.error(f"Error in backup selection dialog: {e}")
        ui.show_error(title=_("Error"), text=_("Error selecting backup: {error}", error=str(e)))
        return -1


def _build_conflict_date_texts(backup_date: Optional[datetime], local_date: Optional[datetime]) -> Tuple[str, str]:
    b_str = backup_date.strftime("%Y-%m-%d %H:%M:%S") if backup_date else "?"
    l_str = local_date.strftime("%Y-%m-%d %H:%M:%S") if local_date else "?"
    if backup_date and local_date and backup_date > local_date:
        return _("Backup (newer: {date})", date=b_str), _("Local save (older: {date})", date=l_str)
    if backup_date and local_date and local_date > backup_date:
        return _("Backup (older: {date})", date=b_str), _("Local save (newer: {date})", date=l_str)
    return _("Backup (same date: {date})", date=b_str), _("Local save (same date: {date})", date=l_str)


def _change_label(changed: Optional[bool]) -> str:
    if changed is None:
        return "?"
    return _(" (changes)") if changed else _(" (same)")


def format_conflict_message(info: ConflictInfo) -> str:
    """Pango markup describing a conflict. Every interpolated value is escaped."""
    transfer_info = ""
    if info.last_action:
        if info.last_action == "local":
            dir_desc = _("Local save -> Backup repository")
        elif info.last_action == "backup":
            dir_desc = _("Backup repository -> Local save")
        else:
            dir_desc = str(info.last_action)
        date_str = f" ({info.last_sync})" if info.last_sync else ""
        transfer_info = (
            f"\n\n<b>{ui.escape(_('Last synchronization transfer'))}:</b>\n"
            f"• {ui.escape(_('Direction'))}: {ui.escape(dir_desc + date_str)}"
        )

    additional = ""
    if info.local_changed is None and info.backup_changed is None:
        additional = "\n\n⚠️ " + ui.escape(_("No previous sync record exists for this game."))

    header = _("Changes detected in save files for:\n<b>{game}</b>", game=ui.escape(info.game_name))
    details = ui.escape(
        f"{_('Backup files (hash): {status}', status=_change_label(info.backup_changed))}\n"
        f"{_('Local files (hash): {status}', status=_change_label(info.local_changed))}\n"
        f"{_('Path')}: {info.local_path}\n"
        f"{_('Folder')}: {info.archive.parent.name}"
    )
    return f"{header}{additional}{transfer_info}\n\n<b>{ui.escape(_('Which file do you want to preserve?'))}</b>\n\n{details}"


def show_sync_conflict_dialog(info: ConflictInfo) -> Optional[str]:
    """Asks which side of a conflict to keep: ``"backup"``, ``"local"`` or ``None`` (skip).

    The skip option is the default, so dismissing the dialog never overwrites data.
    """
    try:
        text_backup, text_local = _build_conflict_date_texts(info.archive_mtime, info.local_mtime)
        choice = ui.show_radiolist(
            title=_("Save Game Conflict"),
            text=format_conflict_message(info),
            items=[
                ("backup", text_backup, False),
                ("local", text_local, False),
                ("skip", _("Skip this game for now (decide later)"), True),
            ],
            width=720,
            height=460,
            markup=True,
        )
    except Exception as e:
        logger.error(f"Error in conflict dialog: {e}")
        ui.show_error(title=_("Error"), text=_("Error showing conflict dialog: {error}", error=str(e)))
        return None
    return choice if choice in ("backup", "local") else None
