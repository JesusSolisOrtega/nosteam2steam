"""Manifest cascade and heuristic candidate resolution subsystem."""

import logging
import os
from typing import Any, Dict, List, Optional, Set, Tuple

from nosteam2steam.config import GENERIC_EXECUTABLE_STEMS
from nosteam2steam.identification.heuristics import (
    clean_executable_name,
    clean_folder_name,
    is_ignored_executable,
    normalize_title,
    rank_executables,
    simple_match_score,
)
from nosteam2steam.identification.manifests import ManifestRepository
from nosteam2steam.identification.scanner import (
    DirectoryCache,
    explore_directory_tree,
    is_64bit_system,
    normalize_path,
)

logger = logging.getLogger(__name__)

# Minimum simple_match_score for a fuzzy catalogue match: a whole-word containment must
# cover at least a third of the longer title, so one shared word ("Deep") is not enough.
FUZZY_ACCEPT_SCORE = 70


class CandidateResolver:
    """Evaluates filesystem structures against manifests via XML, YAML, JRE, and fuzzy heuristics."""

    def __init__(
        self,
        repository: ManifestRepository,
        sync_folder: str,
        dir_cache: Optional[DirectoryCache] = None,
        max_depth: int = 7,
    ):
        self.repository = repository
        self.sync_folder = sync_folder
        self.dir_cache = dir_cache
        self.max_depth = max_depth

    def _fast_probe(self, folder_name: str, folder_path: str) -> Optional[Dict[str, Any]]:
        """Quickly checks root folder (depth 0) for direct XML/YAML executable matches."""
        try:
            entries = os.listdir(folder_path)
        except OSError:
            return None

        root_items: List[Dict[str, Any]] = []
        for f in entries:
            stem, ext = os.path.splitext(f)
            if ext.lower() == ".exe" and not is_ignored_executable(stem):
                full_path = os.path.join(folder_path, f)
                if os.path.isfile(full_path):
                    root_items.append({"path": full_path, "depth": 0, "type": "file"})

        if not root_items:
            return None

        exes, _ = self._filter_items(root_items)
        if not exes:
            return None

        # Exclude generic executable stems from fast-probe direct matching
        # to prevent generic names (e.g. Game.exe) from false-matching random catalog entries
        specific_exes = [e for e in exes if e["stem_lower"] not in GENERIC_EXECUTABLE_STEMS]
        if not specific_exes:
            return None

        if match := self._match_xml(specific_exes, folder_name=folder_name):
            return match
        if match := self._match_yaml_direct(specific_exes, folder_name=folder_name):
            return match

        return None

    def resolve(
        self,
        folder_name: str,
        folder_path: str,
        items: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Resolves root folder through manifest and heuristic matching cascade."""
        try:
            if items is None:
                if fast_match := self._fast_probe(folder_name, folder_path):
                    return fast_match
                items = explore_directory_tree(folder_path, dir_cache=self.dir_cache, max_depth=self.max_depth)

            exes, jre_paths = self._filter_items(items)
            if not exes and not jre_paths["jre"] and not jre_paths["jre_x64"]:
                return None

            # 1. XML manifest candidates
            if match := self._match_xml(exes, folder_name=folder_name):
                return match

            # 2. Direct YAML match (prioritizing shallower depths)
            if match := self._match_yaml_direct(exes, folder_name=folder_name):
                return match

            # 3. Java runtime match
            if match := self._match_java(jre_paths, folder_name):
                return match

            # 4. Fuzzy lexical matching
            return self._match_fuzzy(folder_name, exes)

        except Exception as e:
            logger.error(f"Error resolving candidates for {folder_name}: {e}")
            return None

    def _filter_items(self, items: List[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], Dict[str, Optional[str]]]:
        exes: List[Dict[str, Any]] = []
        jre: Dict[str, Optional[str]] = {"jre": None, "jre_x64": None}

        for item in items:
            itype = item.get("type")
            path_str = str(item.get("path", ""))

            if itype == "file":
                fname = os.path.basename(path_str)
                stem, ext = os.path.splitext(fname)
                if ext.lower() == ".exe" and not is_ignored_executable(stem):
                    # Keep the real casing: the path is launched on a case-sensitive
                    # filesystem. Only the lookup key is lowercased.
                    real_path = os.path.normpath(path_str)
                    exes.append(
                        {
                            "path": real_path,
                            "filename": fname,
                            "stem": stem,
                            "stem_lower": stem.lower(),
                            "rel_path": normalize_path(os.path.relpath(real_path, self.sync_folder)),
                            "depth": int(item.get("depth", 0)),
                        }
                    )
            elif itype == "directory":
                dname = os.path.basename(path_str)
                if dname in jre:
                    jre[dname] = path_str

        return exes, jre

    def _collect_xml_candidates(
        self, exes: List[Dict[str, Any]], folder_name: Optional[str]
    ) -> List[Tuple[Dict[str, Any], str]]:
        stems = [e["stem_lower"] for e in exes]
        names = (
            self.repository.get_xml_game_names(stems)
            if hasattr(self.repository, "get_xml_game_names")
            else {s: name for s in stems if (name := self.repository.get_xml_game_name(s))}
        )
        candidates: List[Tuple[Dict[str, Any], str]] = []
        for e in exes:
            stem = e["stem_lower"]
            name = names.get(stem)
            if not name:
                continue
            if stem in GENERIC_EXECUTABLE_STEMS and folder_name:
                if simple_match_score(folder_name, name) < 50:
                    continue
            candidates.append((e, name))
        return candidates

    @staticmethod
    def _build_xml_match_dict(
        best_exe: Dict[str, Any], xml_game_name: str, meta: Optional[Dict[str, Any]]
    ) -> Dict[str, Any]:
        match = {
            "exe_path": best_exe["path"],
            "game_name": meta["game_name"] if meta else xml_game_name,
            "steam_id": meta.get("steam_id") if meta else None,
            "lutris_id": meta.get("lutris_id") if meta else None,
            "gog_id": meta.get("gog_id") if meta else None,
            "files": meta.get("files", {}) if meta else {},
        }
        if meta and meta.get("gbm_config"):
            match["gbm_config"] = meta["gbm_config"]
        return match

    def _match_xml(
        self, exes: List[Dict[str, Any]], folder_name: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        candidates = self._collect_xml_candidates(exes, folder_name)
        if not candidates:
            return None

        candidates.sort(key=lambda c: len(c[0]["rel_path"]), reverse=True)
        best_exe, xml_game_name = candidates[0]
        meta = (
            self._get_by_launch_path(best_exe["rel_path"])
            or self.repository.get_by_exe(best_exe["filename"])
            or self.repository.get_by_name(xml_game_name)
        )

        return self._build_xml_match_dict(best_exe, xml_game_name, meta)

    def _match_yaml_direct(
        self, exes: List[Dict[str, Any]], folder_name: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        exe_filenames = [e["filename"] for e in exes]
        matches = self.repository.get_by_exes(exe_filenames) if hasattr(self.repository, "get_by_exes") else {}

        for exe in sorted(exes, key=lambda x: x["depth"]):
            meta = (
                matches.get(exe["filename"].lower())
                or self._get_by_launch_path(exe["rel_path"])
                or self.repository.get_by_exe(exe["filename"])
            )
            if meta:
                stem = exe["stem_lower"]
                if stem in GENERIC_EXECUTABLE_STEMS and folder_name:
                    if simple_match_score(folder_name, meta.get("game_name", "")) < 50:
                        continue
                return self._format_match(exe["path"], meta)
        return None

    def _match_java(
        self, jre_paths: Dict[str, Optional[str]], folder_name: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """Matches a game shipped with its own Java runtime through ``jre*/bin/java(w).exe``.

        Many catalogue games launch a bundled ``javaw.exe``, so the executable name alone
        does not tell them apart: the catalogue title must also fit the folder name.
        """
        search_order = ["jre_x64", "jre"] if is_64bit_system() else ["jre", "jre_x64"]
        for jre_key in search_order:
            if not (base := jre_paths.get(jre_key)):
                continue
            for jexe in ("javaw.exe", "java.exe"):
                jpath = os.path.join(base, "bin", jexe)
                if not os.path.exists(jpath):
                    continue
                rel = normalize_path(os.path.relpath(jpath, self.sync_folder))
                meta = self._get_by_launch_path(rel) or self.repository.get_by_exe(jexe)
                if meta and folder_name and simple_match_score(folder_name, meta.get("game_name", "")) >= 50:
                    return self._format_match(jpath, meta)
        return None

    def _get_by_launch_path(self, rel_path: str) -> Optional[Dict[str, Any]]:
        """Looks an executable up by its Ludusavi launch path.

        Ludusavi launch paths are relative to the install folder (``<base>/bin/game.exe``
        is indexed as ``bin/game.exe``), and that folder can be any ancestor of the
        executable below the sync folder, so every suffix of two or more components is
        tried, longest first. A bare file name is left to ``get_by_exe``.
        """
        parts = [p for p in rel_path.split("/") if p not in ("", ".", "..")]
        for start in range(len(parts) - 1):
            if meta := self.repository.get_by_path("/".join(parts[start:])):
                return meta
        return None

    def _find_direct_exe_match(self, exes: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        for exe in exes:
            stem = exe["stem_lower"]
            if stem in GENERIC_EXECUTABLE_STEMS:
                continue
            meta = (
                self._get_by_launch_path(exe["rel_path"])
                or self.repository.get_by_exe(exe["filename"])
                or self.repository.get_by_name(exe["stem_lower"])
            )
            if meta:
                return self._format_match(exe["path"], meta)
        return None

    @staticmethod
    def _collect_fuzzy_search_terms(folder_name: str, exes: List[Dict[str, Any]]) -> Set[str]:
        """Whole titles the folder may carry: its name (raw and cleaned) and its executable names."""
        search_terms = {normalize_title(folder_name), clean_folder_name(folder_name)}
        for exe in exes:
            stem = exe["stem_lower"]
            if stem in GENERIC_EXECUTABLE_STEMS:
                continue
            search_terms.add(normalize_title(stem))
            cleaned = normalize_title(clean_executable_name(exe["path"]))
            if cleaned and cleaned not in GENERIC_EXECUTABLE_STEMS:
                search_terms.add(cleaned)
        search_terms.discard("")
        return search_terms

    @staticmethod
    def _best_exe_path(exes: List[Dict[str, Any]], game_name: str) -> str:
        return rank_executables([e["path"] for e in exes], game_name)[0]

    def _find_best_fuzzy_match(
        self, search_terms: Set[str], exes: List[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        # Words only fetch candidates; each candidate is then scored against whole titles,
        # so a single shared word cannot pick a game on its own.
        tokens = sorted({word for term in search_terms for word in term.split() if len(word) > 2})
        candidates = (
            self.repository.get_fuzzy_matches_by_tokens(tokens)
            if hasattr(self.repository, "get_fuzzy_matches_by_tokens")
            else [m for t in tokens for m in self.repository.get_fuzzy_matches(t)]
        )

        best_match, best_score = None, 0
        for match in candidates:
            game_name = match.get("game_name", "")
            score = max(simple_match_score(term, game_name) for term in search_terms)
            if score > best_score:
                best_score, best_match = score, match
                if best_score == 100:
                    break

        if best_match and best_score >= FUZZY_ACCEPT_SCORE:
            return self._format_match(self._best_exe_path(exes, best_match.get("game_name", "")), best_match)
        return None

    def _match_by_folder_name(self, folder_name: str, exes: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        for name in dict.fromkeys((folder_name, clean_folder_name(folder_name))):
            if name and (meta := self.repository.get_by_name(name)):
                return self._format_match(self._best_exe_path(exes, meta.get("game_name", name)), meta)
        return None

    def _match_fuzzy(self, folder_name: str, exes: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not exes:
            return None

        direct_match = self._find_direct_exe_match(exes)
        if direct_match:
            return direct_match

        if name_match := self._match_by_folder_name(folder_name, exes):
            return name_match

        search_terms = self._collect_fuzzy_search_terms(folder_name, exes)
        fuzzy_match = self._find_best_fuzzy_match(search_terms, exes)
        if fuzzy_match:
            return fuzzy_match

        # Unknown to the catalogue: still a game (it gets a shortcut), with no save paths.
        return {
            "exe_path": self._best_exe_path(exes, folder_name),
            "game_name": folder_name,
            "steam_id": "",
            "lutris_id": "",
            "gog_id": "",
            "files": {},
        }

    @staticmethod
    def _format_match(exe_path: str, meta: Dict[str, Any]) -> Dict[str, Any]:
        match = {
            "exe_path": exe_path,
            "game_name": meta.get("game_name", os.path.basename(exe_path)),
            "steam_id": meta.get("steam_id", ""),
            "lutris_id": meta.get("lutris_id", ""),
            "gog_id": meta.get("gog_id", ""),
            "files": meta.get("files", {}),
        }
        if meta.get("gbm_config"):
            match["gbm_config"] = meta["gbm_config"]
        return match
