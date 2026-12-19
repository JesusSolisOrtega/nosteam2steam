"""Property-based tests using Hypothesis for mathematical invariants and binary VDF roundtrips."""

import io
from typing import Any, Dict

from hypothesis import given, settings
from hypothesis import strategies as st

from nosteam2steam.steam.ids import (
    generate_app_id,
    generate_short_app_id,
    generate_shortcut_id,
)
from nosteam2steam.steam.vdf_binary import (
    read_object,
    write_object,
)


def vdf_clean_text():
    return st.text(
        alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters=("\x00",)),
        min_size=0,
        max_size=50,
    )


def vdf_key_names():
    return st.text(
        alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters=("\x00",)),
        min_size=1,
        max_size=25,
    )


vdf_leaf_values = st.one_of(
    vdf_clean_text(),
    st.integers(min_value=0, max_value=4294967295),
)

vdf_sub_dictionaries = st.dictionaries(vdf_key_names(), vdf_leaf_values, max_size=4)

vdf_root_dictionaries = st.dictionaries(
    vdf_key_names(),
    st.one_of(vdf_leaf_values, vdf_sub_dictionaries),
    max_size=5,
)


class TestVDFBinaryProperties:
    @given(vdf_dict=vdf_root_dictionaries)
    @settings(max_examples=100)
    def test_vdf_binary_roundtrip_invariance(self, vdf_dict: Dict[str, Any]):
        """Property: read_object(write_object(dict)) == dict for arbitrary valid structures."""
        buf = io.BytesIO()
        write_object(buf, vdf_dict)
        buf.seek(0)
        parsed = read_object(buf)
        assert parsed == vdf_dict


class TestSteamIDProperties:
    @given(
        exe_path=st.text(min_size=0, max_size=200),
        app_name=st.text(min_size=0, max_size=100),
    )
    @settings(max_examples=100)
    def test_steam_shortcut_id_bounds_and_idempotence(self, exe_path: str, app_name: str):
        """Property: generate_shortcut_id produces deterministic signed 32-bit integers."""
        id1 = generate_shortcut_id(exe_path, app_name)
        id2 = generate_shortcut_id(exe_path, app_name)

        # Idempotence
        assert id1 == id2
        assert isinstance(id1, int)
        # Signed 32-bit range [-2^31, 2^31 - 1]
        assert -2147483648 <= id1 <= 2147483647

    @given(
        exe_path=st.text(min_size=0, max_size=200),
        app_name=st.text(min_size=0, max_size=100),
    )
    @settings(max_examples=100)
    def test_steam_app_id_bounds_and_idempotence(self, exe_path: str, app_name: str):
        """Property: generate_app_id produces deterministic numeric string for 64-bit ID."""
        id1 = generate_app_id(exe_path, app_name)
        id2 = generate_app_id(exe_path, app_name)

        # Idempotence
        assert id1 == id2
        assert isinstance(id1, str)
        assert id1.isdigit()
        val = int(id1)
        assert 0 <= val < (1 << 64)

    @given(
        exe_path=st.text(min_size=0, max_size=200),
        app_name=st.text(min_size=0, max_size=100),
    )
    @settings(max_examples=100)
    def test_short_app_id_format_and_range(self, exe_path: str, app_name: str):
        """Property: generate_short_app_id produces a numeric string in unsigned 32-bit range."""
        short_id = generate_short_app_id(exe_path, app_name)
        assert isinstance(short_id, str)
        assert short_id.isdigit()

        val = int(short_id)
        # Unsigned 32-bit range [0, 2^32 - 1]
        assert 0 <= val <= 4294967295

    @given(
        app_id_short=st.integers(min_value=0, max_value=4294967295)
    )
    @settings(max_examples=100)
    def test_short_app_id_prefix_compatibility(self, app_id_short: int):
        """Property: AppID directory strings in compatdata are non-negative decimal strings."""
        s = str(app_id_short)
        assert s.isdigit()
        assert not s.startswith("-")
        assert len(s) <= 10


class TestStorageProperties:
    @given(size_bytes=st.integers(min_value=0, max_value=10**18))
    @settings(max_examples=100)
    def test_format_bytes_human_soundness(self, size_bytes: int):
        """Property: format_bytes_human produces valid units and numeric prefixes for all byte magnitudes."""
        from nosteam2steam.storage.orphan_inspector import format_bytes_human

        formatted = format_bytes_human(size_bytes)
        assert isinstance(formatted, str)
        parts = formatted.split()
        assert len(parts) == 2
        num_str, unit = parts
        assert unit in {"B", "KiB", "MiB", "GiB", "TiB"}
        val = float(num_str)
        assert val >= 0.0

    @given(
        entry=st.dictionaries(
            keys=st.sampled_from(["appid", "AppName", "Exe", "DevkitGameID", "LaunchOptions"]),
            values=st.one_of(
                st.integers(min_value=-2147483648, max_value=4294967295),
                st.text(min_size=0, max_size=50),
            ),
            max_size=5,
        )
    )
    @settings(max_examples=100)
    def test_extract_shortcut_ids_property(self, entry: Dict[str, Any]):
        """Property: _extract_shortcut_ids always returns a valid Set[str] without exceptions."""
        from nosteam2steam.storage.orphan_inspector import _extract_shortcut_ids

        ids = _extract_shortcut_ids(entry)
        assert isinstance(ids, set)
        for i in ids:
            assert isinstance(i, str)
            assert len(i) > 0
