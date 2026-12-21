"""Heuristic scoring, string similarity metrics, and executable candidate selection."""

import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from nosteam2steam.config import IGNORED_FILES

# Executables that ship next to a game but never launch it: uninstallers (unins000,
# uninstall), installers (setup, GOG offline installers setup_<slug>_<version>_(<id>).exe,
# dxwebsetup, ue4prereqsetup_x64), runtime redistributables and engine crash reporters.
_NON_GAME_EXECUTABLE = re.compile(
    r"^(?:unins\d+|uninstall|setup(?:[ _-].+)?|.*setup(?:[ _-]?x(?:64|86))?|.*redist.*|dotnetfx.*"
    r"|.*crash[ _-]?(?:handler|reporter|report[ _-]?client|pad[ _-]?handler).*)$"
)

# Release noise found in folder names of downloaded games ("Emberward.v1.0",
# "Game-SteamRIP.com", "Game GOG"): never part of a catalogue title.
_RELEASE_NOISE_TOKENS = {
    "gog", "steamrip", "com", "repack", "portable", "fitgirl", "dodi", "elamigos",
    "multi", "proper", "goldberg",
}
_VERSION_TOKEN = re.compile(r"^(?:v\d+|build\d+)$")

PREFIXES = ["Launcher_", "Game_", "Steam_", "Uplay_", "Epic_", "GOG_", "Retail_", "Demo_"]
SUFFIXES = [
    "_Launcher",
    "_Game",
    "_Win",
    "_64",
    "_x64",
    "_32",
    "_x86",
    "_Main",
    "_Shipping",
    "_Final",
    "_Beta",
    "_Test",
    "_Trial",
    "_DX11",
    "_DX12",
    "_VR",
    "-Win64-Shipping",
    "Win64-Shipping",
]
GENERIC_NAMES = {
    "game",
    "launcher",
    "start",
    "play",
    "run",
    "main",
    "shipping",
    "app",
    "x64",
    "x86",
    "win64",
    "win32",
    "64",
    "32",
}


def clean_executable_name(exe_path: str) -> str:
    """Normalizes executable names by stripping launcher/architecture affixes and casing."""
    path_obj = Path(exe_path)
    stem = path_obj.stem
    changed = True
    while changed:
        changed = False
        for prefix in PREFIXES:
            if stem.lower().startswith(prefix.lower()):
                stem = stem[len(prefix) :]
                changed = True
        for suffix in SUFFIXES:
            if stem.lower().endswith(suffix.lower()):
                stem = stem[: -len(suffix)]
                changed = True

    stem = re.sub(r"([a-z])([A-Z])", r"\1 \2", stem)
    stem = stem.replace("_", " ").replace("-", " ").strip()

    if not stem or stem.lower() in GENERIC_NAMES:
        parent = path_obj.parent
        if parent.name.lower() in {"bin", "x64", "x86", "win64", "win32", "shipping", "retail"}:
            parent = parent.parent
        stem = parent.name
    if stem.islower():
        stem = stem.title()
    return stem


def is_ignored_executable(stem: str) -> bool:
    """True for executables that are never the game itself (installers, tools, crash handlers)."""
    stem_lower = stem.lower()
    return stem_lower in IGNORED_FILES or bool(_NON_GAME_EXECUTABLE.match(stem_lower))


def is_installer_executable(path: str) -> bool:
    """True when the file name alone proves an executable is not a game.

    Only the strict patterns (uninstallers, GOG installers, redistributables, crash
    reporters) count: the broader ``IGNORED_FILES`` also holds names such as
    ``launcher`` that are the real entry point of some games.
    """
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    return bool(_NON_GAME_EXECUTABLE.match(stem))


def normalize_title(text: str) -> str:
    """Lowercases a title and turns punctuation and separators into single spaces."""
    return " ".join(re.sub(r"[\W_]+", " ", text.lower()).split())


def clean_folder_name(folder_name: str) -> str:
    """Normalizes a folder name and drops release noise (version tags, scene/store suffixes)."""
    title = normalize_title(re.sub(r"\((?:19|20)\d\d\)", " ", folder_name))
    # Re-join dotted versions split by normalize_title ("v1 0 3" -> one token) before filtering.
    title = re.sub(r"\bv(\d+(?: \d+)*)\b", lambda m: "v" + m.group(1).replace(" ", ""), title)
    tokens = [t for t in title.split() if t not in _RELEASE_NOISE_TOKENS and not _VERSION_TOKEN.match(t)]
    return " ".join(tokens) or title


def calculate_name_similarity(name1: str, name2: str) -> int:
    """Calculates numerical similarity score based on substring containment and common prefix."""
    n1, n2 = name1.lower(), name2.lower()
    if n1 in n2 or n2 in n1:
        return max(len(n1), len(n2))

    prefix = 0
    for c1, c2 in zip(n1, n2, strict=False):  # prefixes of different lengths
        if c1 == c2:
            prefix += 1
        else:
            break
    return prefix


def simple_match_score(a: str, b: str) -> int:
    """Scores how well two titles match, from 0 to 100.

    100 is the same title, 95 the same title with different spacing ("DeadCells" and
    "Dead Cells"). A title contained in the other one counts only on whole words and
    scores 60-90 depending on how much of the longer title it covers, so "Deep" inside
    "Menace from the Deep" scores 66 and "Hades" inside "Hades II" 78. Otherwise the
    share of common words scores up to 80.
    """
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return 0
    if na == nb:
        return 100
    if na.replace(" ", "") == nb.replace(" ", ""):
        return 95
    short, long_ = sorted((na, nb), key=len)
    if re.search(rf"(?:^| ){re.escape(short)}(?: |$)", long_):
        return 60 + int(30 * len(short) / len(long_))
    sa, sb = set(na.split()), set(nb.split())
    return int(80 * len(sa & sb) / max(len(sa), len(sb)))


def rank_executables(exe_paths: List[str], reference_name: str) -> List[str]:
    """Orders executables from most to least likely to launch ``reference_name``.

    The cleaned executable name is scored against the title; ties go to the shallower
    path, then to non-generic names, then alphabetically so the choice is stable.
    """
    def key(path: str) -> Tuple[int, int, int, str]:
        stem = os.path.splitext(os.path.basename(path))[0]
        score = simple_match_score(clean_executable_name(path), reference_name) if reference_name else 0
        generic = 1 if stem.lower() in GENERIC_NAMES else 0
        return (-score, len(Path(path).parts), generic, path.lower())

    return sorted(exe_paths, key=key)


def find_best_exe_in_folder(
    folder_path: str,
    reference_name: str,
    search_subdirs: bool = False,
    items_to_search: Optional[List[Dict[str, Any]]] = None,
    ignored_files: Optional[Set[str]] = None,
) -> Optional[str]:
    """Finds executable (.exe) in folder best matching the reference title by lexical similarity."""
    ignored = ignored_files or IGNORED_FILES
    candidates: List[str] = []
    if items_to_search:
        candidates = [
            str(item["path"])
            for item in items_to_search
            if item.get("type") == "file" and str(item.get("path", "")).lower().endswith(".exe")
        ]
    elif os.path.isdir(folder_path):
        try:
            candidates = [
                os.path.join(folder_path, f)
                for f in os.listdir(folder_path)
                if f.lower().endswith(".exe") and os.path.isfile(os.path.join(folder_path, f))
            ]
        except OSError:
            pass

    candidates = [
        p for p in candidates
        if not (is_ignored_executable(stem := os.path.splitext(os.path.basename(p))[0]) or stem.lower() in ignored)
    ]
    ranked = rank_executables(candidates, reference_name)
    return ranked[0] if ranked else None
