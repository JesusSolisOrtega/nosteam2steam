"""Main application orchestration module for NoSteam2Steam."""

import argparse
import logging
import sys
from typing import Any, Callable, Dict, List, Optional

# Verify dependencies before importing project modules
missing_deps = []
for mod in ["vdf", "py7zr", "requests", "yaml"]:
    try:
        __import__(mod)
    except ImportError:
        missing_deps.append(mod)

if missing_deps:
    msg = (
        f"Missing required Python packages: {', '.join(missing_deps)}.\n"
        "Please run via launch.sh or install requirements.txt into your environment."
    )
    print(f"Error: {msg}", file=sys.stderr)
    sys.exit(1)

from nosteam2steam import ui
from nosteam2steam.i18n import _, select_language_dialog, set_language
from nosteam2steam.steam import shortcuts
from nosteam2steam.backup import manager as backup_manager, run_sync
from nosteam2steam.desktop import install_desktop_entry, manage_desktop_shortcut, uninstall_desktop_entry
from nosteam2steam.identification import manual_adder
from nosteam2steam.identification import data_manager
from nosteam2steam.dialogs import manage_sync_folders, show_cleanup_dialog
from nosteam2steam.services import manage_syncthing_service

logger = logging.getLogger(__name__)


def parse_arguments(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """Parses optional command-line arguments for headless non-interactive operation."""
    parser = argparse.ArgumentParser(
        prog="nosteam2steam",
        description="Non-Steam game manager and save game synchronization tool for Linux & SteamOS.",
    )
    parser.add_argument(
        "--sync",
        "--auto",
        action="store_true",
        help="Run full automated pipeline: discover games, add to Steam, and sync save files.",
    )
    parser.add_argument(
        "--add-games",
        action="store_true",
        help="Discover games and update Steam shortcuts without syncing saves.",
    )
    parser.add_argument(
        "--sync-saves",
        action="store_true",
        help="Synchronize save files with the backup folder without scanning for new games.",
    )
    parser.add_argument(
        "--clean-config",
        action="store_true",
        help="Clear detected games configuration non-interactively.",
    )
    parser.add_argument(
        "--install-desktop",
        action="store_true",
        help="Install standard XDG desktop entry to application launcher and desktop.",
    )
    parser.add_argument(
        "--uninstall-desktop",
        action="store_true",
        help="Remove installed XDG desktop entries.",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="Suppress graphical dialog notifications and progress prompts.",
    )
    parser.add_argument(
        "--migrate",
        action="store_true",
        help="Migrate legacy JSON databases and configurations to SQLite.",
    )
    parser.add_argument(
        "--restore-lost-saves",
        choices=["auto", "historical", "exhaustive"],
        nargs="?",
        const="auto",
        help="Restore lost save files using targeted historical lookup, exhaustive scan, or automatic fallback.",
    )
    parser.add_argument(
        "--storage-audit",
        action="store_true",
        help="Perform storage audit and print detailed metrics for backups and Proton prefixes.",
    )
    parser.add_argument(
        "--inspect-orphans",
        action="store_true",
        help="Scan and list orphan Proton prefixes without deleting.",
    )
    parser.add_argument(
        "--clean-orphans",
        action="store_true",
        help="Scan and reclaim disk space from verified orphan Proton prefixes.",
    )
    parser.add_argument(
        "--purge-bak",
        action="store_true",
        help="Verify primary save archives integrity and purge redundant .bak snapshots.",
    )
    parser.add_argument(
        "--lang",
        "--language",
        type=str,
        help="Specify interface language code (e.g. en, es, gl, eu, ca, de, fr, it, pt, ru, tr, ko, ar, id, sw, hi, ur, zh, ja).",
    )
    return parser.parse_args(argv)


def show_main_menu() -> Optional[str]:
    menu_items = [
        ("1", _("Automatic sync (add games and sync saves)")),
        ("2", _("Add games to Steam automatically")),
        ("3", _("Game saves synchronization")),
        ("4", _("Manually add a game to Steam")),
        ("5", _("Clean NoSteam2Steam configuration")),
        ("6", _("Enable/disable Syncthing")),
        ("7", _("Enable/disable Desktop shortcut")),
        ("8", _("Change synchronized game folders")),
        ("9", _("Change interface language")),
        ("10", _("Exit")),
    ]
    return ui.show_menu(
        title=_("NoSteam2Steam - Non-Steam Games Management"),
        text=_('Select an option:\n<span foreground="red">Note: Steam needs restart after adding games</span>'),
        menu_items=menu_items,
        width=650,
        height=460,
    )


def _run_cli_commands(args: argparse.Namespace) -> bool:
    """Executes headless command line tasks if corresponding flags are passed."""
    if args.sync:
        logger.info("Executing automated sync pipeline via CLI...")
        data_manager.main()
        shortcuts.main()
        try:
            run_sync()
        except Exception as e:
            logger.error(f"Sync error: {e}")
        return True

    if args.add_games:
        logger.info("Executing game discovery and Steam shortcut addition via CLI...")
        data_manager.main()
        shortcuts.main()
        return True

    if args.sync_saves:
        logger.info("Executing save game synchronization via CLI...")
        backup_manager.main()
        return True

    if args.clean_config:
        from nosteam2steam.dialogs import delete_current_config

        delete_current_config(game_data=True, saves=False)
        logger.info("Configuration cleared via CLI.")
        return True

    if args.install_desktop:
        success = install_desktop_entry()
        print("Desktop entry installation " + ("succeeded." if success else "failed."))
        return True

    if args.uninstall_desktop:
        success = uninstall_desktop_entry()
        print("Desktop entry uninstallation " + ("succeeded." if success else "failed."))
        return True

    if getattr(args, "migrate", False):
        from nosteam2steam.user_state import get_user_state_db

        logger.info("Executing database migration from legacy JSON files...")
        get_user_state_db().run_legacy_auto_migrations()
        print("Migration to SQLite completed successfully.")
        return True

    if getattr(args, "restore_lost_saves", None):
        from nosteam2steam.backup.lost_saves import restore_lost_saves

        mode = args.restore_lost_saves
        logger.info(f"Executing lost save restoration via CLI (mode: {mode})...")
        restore_lost_saves(search_mode=mode)
        return True

    return _run_storage_cli_commands(args)


def _cli_clean_orphans() -> bool:
    from nosteam2steam.storage import OrphanPrefixInspector, format_bytes_human

    inspector = OrphanPrefixInspector()
    orphans = inspector.get_orphan_prefixes()
    if not orphans:
        print("No orphan Proton prefixes detected. Nothing to clean.")
        return True

    total_bytes = sum(o.size_bytes for o in orphans)
    print(f"Discovered {len(orphans)} orphan prefix(es) totaling {format_bytes_human(total_bytes)}.")
    print("WARNING: Deleting orphan prefixes permanently erases Wine prefixes and unbacked-up data.")
    if not sys.stdin.isatty():
        print("Non-interactive shell detected: aborting deletion for safety.")
        return True

    confirm = input("Confirm permanent deletion of these orphan prefixes? (yes/no): ").strip().lower()
    if confirm in ("y", "yes"):
        count, freed = inspector.clean_all_orphans(orphans)
        print(f"Successfully cleaned {count} prefix(es), reclaimed {format_bytes_human(freed)}.")
    else:
        print("Operation cancelled.")
    return True


def _cli_purge_baks() -> bool:
    from nosteam2steam.storage import collect_bak_candidates, format_bytes_human, purge_verified_baks

    candidates = collect_bak_candidates()
    if not candidates:
        print("No rollback snapshots (.bak) found.")
        return True

    verified = [c for c in candidates if c.primary_is_valid]
    corrupted = [c for c in candidates if not c.primary_is_valid]
    print(f"Discovered {len(candidates)} snapshot(s): {len(verified)} verified intact, {len(corrupted)} protected/damaged.")

    if not verified:
        print("No snapshots can be safely purged. Preserved for data safety.")
        return True

    total_bytes = sum(c.bak_size_bytes for c in verified)
    print(f"Reclaimable space: {format_bytes_human(total_bytes)}")
    if not sys.stdin.isatty():
        print("Non-interactive shell detected: aborting purge for safety.")
        return True

    confirm = input("Confirm permanent deletion of verified .bak snapshots? (yes/no): ").strip().lower()
    if confirm in ("y", "yes"):
        count, freed = purge_verified_baks(verified)
        print(f"Successfully purged {count} snapshot(s), reclaimed {format_bytes_human(freed)}.")
    else:
        print("Operation cancelled.")
    return True


def _run_storage_cli_commands(args: argparse.Namespace) -> bool:
    """Executes storage audit and orphan prefix inspection CLI tasks."""
    if getattr(args, "storage_audit", False):
        from nosteam2steam.storage import StorageAuditor

        auditor = StorageAuditor()
        report = auditor.generate_report()
        print(auditor.format_text_report(report))
        return True

    if getattr(args, "inspect_orphans", False):
        from nosteam2steam.storage import OrphanPrefixInspector, format_bytes_human

        inspector = OrphanPrefixInspector()
        orphans = inspector.get_orphan_prefixes()
        if not orphans:
            print("No orphan Proton prefixes detected.")
        else:
            print(f"Discovered {len(orphans)} orphan Proton prefix(es):")
            for o in orphans:
                print(f"  • AppID {o.appid}: {format_bytes_human(o.size_bytes)} ({o.path})")
        return True

    if getattr(args, "clean_orphans", False):
        return _cli_clean_orphans()

    if getattr(args, "purge_bak", False):
        return _cli_purge_baks()

    return False


def _handle_menu_auto_sync(quiet: bool = False) -> None:
    res_ident = data_manager.main() or {}
    res_shortcuts = shortcuts.main() or {}
    res_sync: Dict[str, Any] = {}
    try:
        res_sync = run_sync() or {}
    except Exception as e:
        logger.error(f"Sync error: {e}")

    if not quiet:
        summary_text = _(
            "Automatic sync finished successfully:\n\n"
            "• Identified titles: {identified}\n"
            "• Added Steam shortcuts: {added}\n"
            "• Updated artwork & icons: {updated}\n"
            "• Synchronized/verified saves: {synced}\n"
            "• New backups created: {created}\n\n"
            "Note: If Steam was running, please restart it to display the new games in your library.",
            identified=res_ident.get("identified", 0),
            added=res_shortcuts.get("added", 0),
            updated=res_shortcuts.get("updated", 0),
            synced=res_sync.get("synced", 0),
            created=res_sync.get("created", 0),
        )
        ui.show_info(
            title=_("Synchronization Completed"),
            text=summary_text,
            width=460,
        )


def _handle_menu_add_games(quiet: bool = False) -> None:
    res_ident = data_manager.main() or {}
    res_shortcuts = shortcuts.main() or {}
    if not quiet:
        summary_text = _(
            "Steam shortcut addition finished successfully:\n\n"
            "• Identified titles: {identified}\n"
            "• New shortcuts created: {added}\n"
            "• Updated artwork & icons: {updated}\n\n"
            "Note: Please restart Steam to display the new shortcuts in your library.",
            identified=res_ident.get("identified", 0),
            added=res_shortcuts.get("added", 0),
            updated=res_shortcuts.get("updated", 0),
        )
        ui.show_info(
            title=_("Games added to Steam"),
            text=summary_text,
            width=440,
        )


def _handle_menu_action(action_func: Callable[[], Any], error_msg: str) -> None:
    try:
        action_func()
    except Exception as e:
        logger.error(f"{error_msg}: {e}")


def _get_menu_dispatcher(quiet: bool = False) -> Dict[str, Callable[[], Any]]:
    return {
        "1": lambda: _handle_menu_auto_sync(quiet),
        "2": lambda: _handle_menu_add_games(quiet),
        "3": backup_manager.main,
        "4": manual_adder.manual_add_game,
        "5": lambda: _handle_menu_action(show_cleanup_dialog, "Error cleaning configuration"),
        "6": lambda: _handle_menu_action(manage_syncthing_service, "Error managing Syncthing service"),
        "7": lambda: _handle_menu_action(manage_desktop_shortcut, "Error managing desktop shortcut"),
        "8": lambda: _handle_menu_action(manage_sync_folders, "Error managing sync folders"),
        "9": select_language_dialog,
    }


def main(argv=None):
    args = parse_arguments(argv)

    if args.lang:
        set_language(args.lang, persist=False)

    if _run_cli_commands(args):
        return

    # Interactive GUI mode
    backend = ui.get_dialog_backend()
    if backend == "none":
        logger.error(
            "Error: Neither Zenity nor KDialog is installed on this system.\n"
            "Please install zenity or kdialog, or run NoSteam2Steam with CLI arguments (e.g., --sync, --add-games, --sync-saves)."
        )
        sys.exit(1)

    dispatcher = _get_menu_dispatcher(quiet=args.quiet)
    while True:
        option = show_main_menu()

        if not option or option == "10":
            break

        handler = dispatcher.get(option)
        if handler:
            handler()


if __name__ == "__main__":
    main()
