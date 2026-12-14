"""Dialog abstraction over Zenity, KDialog and a headless (non-interactive) backend.

The backend is resolved per call, in this order:

1. An explicit override set with :func:`set_backend` (the CLI ``--quiet`` flag uses it).
2. The ``NOSTEAM2STEAM_DIALOG`` / ``NOSTEAM2STEAM_UI_BACKEND`` environment variables.
3. Zenity, then KDialog, when installed.
4. The headless backend (``"none"``), which never blocks: messages go to the log,
   questions return their ``default`` and selections return nothing.

Zenity renders dialog text as Pango markup. Every function takes ``markup=False`` by
default, in which case the text is escaped so that names such as ``Ratchet & Clank``
are displayed verbatim. Callers that pass ``markup=True`` must escape the dynamic
values they interpolate with :func:`escape`.
"""

from functools import wraps
import html
import logging
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Callable, List, Optional, Tuple, TypeVar

logger = logging.getLogger(__name__)

HEADLESS = "none"
_SUPPORTED_BACKENDS = ("zenity", "kdialog", HEADLESS)
_TAG_RE = re.compile(r"<[^<>]+>")

_backend_override: Optional[str] = None

F = TypeVar("F", bound=Callable[..., Any])


def is_zenity_available() -> bool:
    """Returns True if zenity is available on the system PATH."""
    return shutil.which("zenity") is not None


def is_kdialog_available() -> bool:
    """Returns True if kdialog is available on the system PATH."""
    return shutil.which("kdialog") is not None


def _normalize_backend_name(name: str) -> str:
    normalized = name.strip().lower()
    if normalized in ("headless", "cli", "quiet"):
        return HEADLESS
    return normalized


def set_backend(name: Optional[str]) -> None:
    """Forces a dialog backend ('zenity', 'kdialog' or 'none'); ``None`` restores autodetection."""
    global _backend_override
    if name is None:
        _backend_override = None
        return
    normalized = _normalize_backend_name(name)
    if normalized not in _SUPPORTED_BACKENDS:
        raise ValueError(f"Unsupported dialog backend: {name!r}")
    _backend_override = normalized


def get_dialog_backend() -> str:
    """Returns the active dialog backend: 'zenity', 'kdialog' or 'none' (headless)."""
    if _backend_override is not None:
        return _backend_override

    custom = os.getenv("NOSTEAM2STEAM_DIALOG") or os.getenv("NOSTEAM2STEAM_UI_BACKEND")
    if custom:
        normalized = _normalize_backend_name(custom)
        if normalized == HEADLESS:
            return HEADLESS
        if normalized == "zenity" and is_zenity_available():
            return "zenity"
        if normalized == "kdialog" and is_kdialog_available():
            return "kdialog"

    if is_zenity_available():
        return "zenity"
    if is_kdialog_available():
        return "kdialog"
    return HEADLESS


def is_interactive() -> bool:
    """Returns True when dialogs can be shown to the user."""
    return get_dialog_backend() != HEADLESS


def escape(value: object) -> str:
    """Escapes a dynamic value for interpolation into a ``markup=True`` dialog text."""
    return html.escape(str(value), quote=False)


def _zenity_text(text: str, markup: bool) -> str:
    return text if markup else escape(text)


def _console_text(text: str, markup: bool) -> str:
    """Returns text suitable for logs and terminals."""
    if markup:
        return html.unescape(_TAG_RE.sub("", text))
    return text


def _run(cmd: List[str], **kwargs: Any) -> Optional[subprocess.CompletedProcess]:
    try:
        return subprocess.run(cmd, check=False, **kwargs)
    except Exception as e:
        logger.error(f"Error running dialog command {cmd[0]}: {e}")
        return None


def show_info(
    title: str, text: str, timeout: Optional[int] = None, width: int = 300, markup: bool = False
) -> bool:
    backend = get_dialog_backend()
    if backend == HEADLESS:
        logger.info(f"[{title}] {_console_text(text, markup)}")
        return True
    if backend == "kdialog":
        cmd = ["kdialog", f"--title={title}", f"--msgbox={text}"]
    else:
        cmd = ["zenity", "--info", f"--title={title}", f"--text={_zenity_text(text, markup)}", f"--width={width}"]
        if timeout:
            cmd.append(f"--timeout={timeout}")
    return _run(cmd) is not None


def show_text_info(
    title: str,
    text: str,
    geometry: Tuple[int, int] = (700, 520),
) -> bool:
    """Displays scrollable, selectable plain text in a dedicated text viewer dialog."""
    width, height = geometry
    backend = get_dialog_backend()
    if backend == "kdialog":
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as tf:
                tf.write(text)
                tf_name = tf.name
            try:
                result = _run(["kdialog", f"--title={title}", f"--textbox={tf_name}", str(width), str(height)])
            finally:
                try:
                    os.remove(tf_name)
                except OSError:
                    pass
            return result is not None
        except OSError as e:
            logger.error(f"Error displaying text info via kdialog: {e}")
            return False
    if backend == "zenity":
        cmd = [
            "zenity",
            "--text-info",
            f"--title={title}",
            f"--width={width}",
            f"--height={height}",
            "--font=Monospace 10",
        ]
        return _run(cmd, input=text, text=True) is not None

    print(f"\n--- {title} ---\n{text}\n")
    return True


def show_error(title: str, text: str, width: int = 350, markup: bool = False) -> bool:
    backend = get_dialog_backend()
    if backend == HEADLESS:
        logger.error(f"[{title}] {_console_text(text, markup)}")
        return True
    if backend == "kdialog":
        cmd = ["kdialog", f"--title={title}", f"--error={text}"]
    else:
        cmd = ["zenity", "--error", f"--title={title}", f"--text={_zenity_text(text, markup)}", f"--width={width}"]
    return _run(cmd) is not None


def show_warning(title: str, text: str, width: int = 350, markup: bool = False) -> bool:
    backend = get_dialog_backend()
    if backend == HEADLESS:
        logger.warning(f"[{title}] {_console_text(text, markup)}")
        return True
    if backend == "kdialog":
        cmd = ["kdialog", f"--title={title}", f"--sorry={text}"]
    else:
        cmd = ["zenity", "--warning", f"--title={title}", f"--text={_zenity_text(text, markup)}", f"--width={width}"]
    return _run(cmd) is not None


def ask_question(
    title: str,
    text: str,
    ok_label: Optional[str] = None,
    cancel_label: Optional[str] = None,
    width: int = 350,
    default: bool = False,
    markup: bool = False,
) -> bool:
    """Asks a yes/no question. Headless mode answers ``default`` without blocking."""
    backend = get_dialog_backend()
    if backend == HEADLESS:
        answer = (ok_label or "yes") if default else (cancel_label or "no")
        logger.info(f"[{title}] {_console_text(text, markup)} -> non-interactive answer: {answer}")
        return default
    if backend == "kdialog":
        cmd = ["kdialog", f"--title={title}", f"--yesno={text}"]
        if ok_label:
            cmd.append(f"--yes-label={ok_label}")
        if cancel_label:
            cmd.append(f"--no-label={cancel_label}")
    else:
        cmd = ["zenity", "--question", f"--title={title}", f"--text={_zenity_text(text, markup)}", f"--width={width}"]
        if ok_label:
            cmd.append(f"--ok-label={ok_label}")
        if cancel_label:
            cmd.append(f"--cancel-label={cancel_label}")
    res = _run(cmd)
    return res is not None and res.returncode == 0


def show_entry(title: str, text: str, default: str = "") -> Optional[str]:
    backend = get_dialog_backend()
    if backend == HEADLESS:
        logger.info(f"[{title}] {text} -> no input available in non-interactive mode")
        return None
    if backend == "kdialog":
        cmd = ["kdialog", f"--title={title}", f"--inputbox={text}", default]
    else:
        cmd = ["zenity", "--entry", f"--title={title}", f"--text={escape(text)}", f"--entry-text={default}"]
    res = _run(cmd, capture_output=True, text=True)
    if res is not None and res.returncode == 0:
        return res.stdout.strip()
    return None


def select_path(
    title: str = "Select Path", directory: bool = False, file_filter: Optional[str] = None
) -> Optional[str]:
    backend = get_dialog_backend()
    if backend == HEADLESS:
        logger.info(f"[{title}] path selection skipped in non-interactive mode")
        return None
    if backend == "kdialog":
        cmd = ["kdialog", f"--title={title}"]
        if directory:
            cmd.append("--getexistingdirectory")
        else:
            cmd.append("--getopenfilename")
    else:
        cmd = ["zenity", "--file-selection", f"--title={title}"]
        if directory:
            cmd.append("--directory")
        if file_filter:
            cmd.append(f"--file-filter={file_filter}")
    res = _run(cmd, capture_output=True, text=True)
    if res is not None and res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip()
    return None


def show_menu(
    title: str,
    text: str,
    menu_items: List[Tuple[str, str]],
    geometry: Tuple[int, int] = (650, 400),
    **options: Any,
) -> Optional[str]:
    """Shows a single-choice menu and returns the selected option key (``None`` on cancel)."""
    width = options.get("width", geometry[0])
    height = options.get("height", geometry[1])
    hide_header = options.get("hide_header", False)
    cancel_label = options.get("cancel_label")
    markup = options.get("markup", False)
    backend = get_dialog_backend()
    if backend == HEADLESS:
        logger.info(f"[{title}] menu skipped in non-interactive mode")
        return None
    if backend == "kdialog":
        flat_items: List[str] = []
        for opt, desc in menu_items:
            flat_items.extend([opt, desc if desc else opt])
        cmd = ["kdialog", f"--title={title}", f"--menu={text}"] + flat_items
    else:
        flat_items = []
        for opt, desc in menu_items:
            flat_items.append(opt)
            if desc:
                flat_items.append(desc)
        columns = ["--column=Option"]
        if any(desc for _key, desc in menu_items):
            columns.append("--column=Description")

        cmd = [
            "zenity",
            "--list",
            f"--title={title}",
            f"--text={_zenity_text(text, markup)}",
            f"--width={width}",
            f"--height={height}",
        ] + columns
        if hide_header:
            cmd.append("--hide-header")
        if cancel_label:
            cmd.append(f"--cancel-label={cancel_label}")
        cmd.extend(flat_items)

    res = _run(cmd, capture_output=True, text=True)
    if res is not None and res.returncode == 0:
        return res.stdout.strip()
    return None


def show_checklist(
    title: str,
    text: str,
    items: List[Tuple[str, bool]],
    column_name: str = "Folder",
    geometry: Tuple[int, int] = (500, 350),
) -> List[str]:
    """Displays a checklist dialog and returns the list of checked item labels."""
    width, height = geometry
    backend = get_dialog_backend()
    if backend == HEADLESS:
        logger.info(f"[{title}] checklist skipped in non-interactive mode")
        return []
    if backend == "kdialog":
        flat_items: List[str] = []
        for item, checked in items:
            flat_items.extend([item, item, "on" if checked else "off"])
        # --separate-output prints one tag per line, so labels with spaces survive intact.
        cmd = ["kdialog", f"--title={title}", "--separate-output", f"--checklist={text}"] + flat_items
        res = _run(cmd, capture_output=True, text=True)
        if res is not None and res.returncode == 0 and res.stdout.strip():
            return [line.strip() for line in res.stdout.splitlines() if line.strip()]
        return []

    formatted_input = "\n".join([f"{'TRUE' if checked else 'FALSE'}\n{item}" for item, checked in items])
    cmd = [
        "zenity",
        "--list",
        f"--title={title}",
        f"--text={escape(text)}",
        "--column=Selection",
        f"--column={column_name}",
        "--checklist",
        "--separator=\n",
        "--multiple",
        f"--width={width}",
        f"--height={height}",
    ]
    res = _run(cmd, input=formatted_input, capture_output=True, text=True)
    if res is not None and res.returncode == 0 and res.stdout.strip():
        return [line for line in res.stdout.strip().split("\n") if line]
    return []


def show_radiolist(
    title: str,
    text: str,
    items: List[Tuple[str, str, bool]],
    width: int = 350,
    height: int = 250,
    markup: bool = False,
) -> Optional[str]:
    """Displays a single-selection radiolist and returns the selected tag (``None`` on cancel)."""
    backend = get_dialog_backend()
    if backend == HEADLESS:
        logger.info(f"[{title}] {_console_text(text, markup)} -> selection skipped in non-interactive mode")
        return None
    if backend == "kdialog":
        flat_items: List[str] = []
        for tag, desc, checked in items:
            flat_items.extend([tag, desc, "on" if checked else "off"])
        cmd = ["kdialog", f"--title={title}", f"--radiolist={text}"] + flat_items
        res = _run(cmd, capture_output=True, text=True)
        if res is not None and res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip().replace('"', "")
        return None

    flat_items = []
    for tag, desc, checked in items:
        flat_items.extend(["TRUE" if checked else "FALSE", tag, desc])
    cmd = [
        "zenity",
        "--list",
        "--radiolist",
        f"--title={title}",
        f"--text={_zenity_text(text, markup)}",
        "--column=Select",
        "--column=Option",
        "--column=Description",
        "--hide-column=2",
        "--print-column=2",
        f"--width={width}",
        f"--height={height}",
    ] + flat_items
    res = _run(cmd, capture_output=True, text=True)
    if res is not None and res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip()
    return None


class ProgressDialog:
    """Context manager for a modal progress dialog with dynamic text updates."""

    def __init__(
        self,
        title: str,
        text: str = "Processing...",
        pulsate: bool = True,
        width: int = 350,
    ) -> None:
        self.title = title
        self.text = text
        self.pulsate = pulsate
        self.width = width
        self.backend = get_dialog_backend()
        self.process: Optional[subprocess.Popen] = None

    def __enter__(self) -> "ProgressDialog":
        if self.backend == "zenity":
            cmd = [
                "zenity",
                "--progress",
                f"--title={self.title}",
                f"--text={escape(self.text)}",
                "--no-cancel",
                f"--width={self.width}",
            ]
            if self.pulsate:
                cmd.append("--pulsate")
            try:
                self.process = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
            except Exception as e:
                logger.error(f"Failed to start Zenity progress dialog: {e}")
                self.process = None
        elif self.backend == "kdialog":
            try:
                self.process = subprocess.Popen(
                    ["kdialog", f"--title={self.title}", f"--passivepopup={self.text}", "10"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception as e:
                logger.error(f"Failed to start KDialog notification: {e}")
                self.process = None
        else:
            logger.info(f"[{self.title}] {self.text}")
        return self

    def update(self, text: str, percentage: Optional[int] = None) -> None:
        """Updates the displayed status message and optional percentage."""
        self.text = text
        logger.info(f"[{self.title}] {text}")
        if self.process and self.process.poll() is None:
            if self.backend == "zenity" and self.process.stdin:
                try:
                    if percentage is not None:
                        self.process.stdin.write(f"{percentage}\n")
                    single_line = escape(text).replace("\n", " ")
                    self.process.stdin.write(f"# {single_line}\n")
                    self.process.stdin.flush()
                except (IOError, BrokenPipeError):
                    pass

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self.process:
            try:
                if self.process.stdin and not self.process.stdin.closed:
                    self.process.stdin.close()
                self.process.terminate()
                self.process.wait(timeout=1.0)
            except Exception:
                try:
                    self.process.kill()
                except Exception:
                    pass
            self.process = None


def progress_dialog(
    title: str,
    text: str = "Processing...",
    pulsate: bool = True,
    width: int = 350,
) -> ProgressDialog:
    """Returns a ProgressDialog context manager for real-time operation feedback."""
    return ProgressDialog(title=title, text=text, pulsate=pulsate, width=width)


def with_progress(title: str, message: Any) -> Callable[[F], F]:
    """Decorator that shows a pulsating progress dialog while the wrapped function runs."""

    def decorator(func: F) -> F:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            text_val = str(message(*args, **kwargs)) if callable(message) else str(message)
            with progress_dialog(title=str(title), text=text_val, pulsate=True):
                return func(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorator
