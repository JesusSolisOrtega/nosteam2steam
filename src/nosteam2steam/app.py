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

from nosteam2steam import config, ui
from nosteam2steam.backup import manager as backup_manager
from nosteam2steam.backup import run_sync
from nosteam2steam.desktop import install_desktop_entry, uninstall_desktop_entry
from nosteam2steam.dialogs import show_settings_menu
from nosteam2steam.i18n import _, set_language
from nosteam2steam.identification import data_manager, manual_adder
from nosteam2steam.steam import shortcuts
from nosteam2steam.storage import show_storage_menu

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
        help="Never open dialogs in CLI mode (conflicts are skipped and logged); in menu mode, hide summaries.",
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
        ("3", _("Manually add a game to Steam")),
        ("4", _("Game saves manager")),
        ("5", _("Storage & disk maintenance")),
        ("6", _("Settings and system tools")),
        ("7", _("Exit")),
    ]
    return ui.show_menu(
        title=_("NoSteam2Steam - Non-Steam Games Management"),
        text=_('Select an option:\n<span foreground="red">Note: Steam needs restart after adding games</span>'),
        menu_items=menu_items,
        width=650,
        height=380,
    )


def _print_sync_report(report: Dict[str, Any]) -> None:
    print(
        f"Saves synchronized/verified: {report.get('synced', 0)} "
        f"(uploaded {report.get('pushed', 0)}, restored {report.get('pulled', 0)}), "
        f"new backups: {report.get('created', 0)}"
    )
    if report.get("conflicts"):
        print("Conflicts left unresolved (run the save manager to decide): " + ", ".join(report["conflicts"]))
    if report.get("failed"):
        print("Errors (see log): " + ", ".join(sorted(set(report["failed"]))))
    if report.get("conflict_copies"):
        print(
            "Syncthing conflict copies (ignored; keep the right version and delete the rest): "
            + ", ".join(report["conflict_copies"])
        )


def _run_save_sync() -> Dict[str, Any]:
    try:
        report = run_sync()
    except Exception as e:
        logger.error(f"Sync error: {e}", exc_info=True)
        return {}
    _print_sync_report(report)
    return report


def _run_cli_commands(args: argparse.Namespace) -> bool:
    """Executes headless command line tasks if corresponding flags are passed."""
    if args.sync:
        logger.info("Executing automated sync pipeline via CLI...")
        data_manager.main()
        shortcuts.main()
        _run_save_sync()
        return True

    if args.add_games:
        logger.info("Executing game discovery and Steam shortcut addition via CLI...")
        data_manager.main()
        shortcuts.main()
        return True

    if args.sync_saves:
        logger.info("Executing save game synchronization via CLI...")
        _run_save_sync()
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
        res_sync = run_sync(interactive=True) or {}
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
        if res_sync.get("conflicts"):
            summary_text += "\n\n" + _("Conflicts left for later: {names}", names=", ".join(res_sync["conflicts"]))
        if res_sync.get("conflict_copies"):
            summary_text += "\n\n" + _(
                "Syncthing conflict copies (ignored; keep the right version and delete the rest): {names}", names=", ".join(res_sync["conflict_copies"])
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


def _get_menu_dispatcher(quiet: bool = False) -> Dict[str, Callable[[], Any]]:
    return {
        "1": lambda: _handle_menu_auto_sync(quiet),
        "2": lambda: _handle_menu_add_games(quiet),
        "3": manual_adder.manual_add_game,
        "4": backup_manager.main,
        "5": show_storage_menu,
        "6": show_settings_menu,
    }


_CLI_FLAGS = (
    "sync",
    "add_games",
    "sync_saves",
    "clean_config",
    "install_desktop",
    "uninstall_desktop",
    "migrate",
    "restore_lost_saves",
    "storage_audit",
    "inspect_orphans",
    "clean_orphans",
    "purge_bak",
)


def _startup() -> None:
    """Process-wide initialization, run once before any command."""
    migrated = config.migrate_legacy_data_dir()
    config.ensure_data_dirs()
    config.configure_logging()
    if migrated:
        logger.info(f"Migrated legacy data directory into {migrated}")


def main(argv=None):
    args = parse_arguments(argv)
    _startup()

    if args.lang:
        set_language(args.lang, persist=False)

    if any(getattr(args, flag, None) for flag in _CLI_FLAGS) and args.quiet:
        ui.set_backend("none")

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

        if not option or option == "7":
            break

        handler = dispatcher.get(option)
        if handler:
            handler()


if __name__ == "__main__":
    main()
