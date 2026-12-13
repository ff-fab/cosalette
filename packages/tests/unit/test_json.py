"""Tests for cosalette._json — centralised JSON helpers.

Test Techniques Used:
    - Specification-based Testing: return types, round-trip fidelity
    - Compatibility Testing: output matches stdlib json for stores migration
    - Exception Safety: JSONDecodeError hierarchy matches expectations
    - Boundary Value Analysis / Error Guessing: the wire contract kept from
      orjson when the backend moved to the stdlib (PYSEC-2026-4403..4406)
"""

from __future__ import annotations

import dataclasses
import enum
import json
import math
import uuid
from datetime import UTC, date, datetime, time

import pytest

from cosalette._json import JSONDecodeError, dumps, dumps_pretty, loads

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# dumps
# ---------------------------------------------------------------------------


class TestDumps:
    """Tests for the ``dumps`` wrapper."""

    def test_dumps_returns_str(self) -> None:
        """dumps() must return a str, not bytes."""
        result = dumps({"a": 1})
        assert isinstance(result, str)

    def test_dumps_round_trip(self) -> None:
        """dumps → loads must recover the original dict."""
        original = {"key": "value", "number": 42, "nested": [1, 2, 3]}
        assert loads(dumps(original)) == original

    def test_dumps_with_default(self) -> None:
        """A custom *default* callback serializes otherwise-unserializable types."""
        dt = datetime(2025, 7, 1, 12, 0, 0, tzinfo=UTC)
        result = dumps({"ts": dt}, default=str)
        parsed = loads(result)
        assert parsed["ts"] == dt.isoformat()


# ---------------------------------------------------------------------------
# dumps_pretty
# ---------------------------------------------------------------------------


class TestDumpsPretty:
    """Tests for the ``dumps_pretty`` wrapper."""

    def test_dumps_pretty_indentation(self) -> None:
        """Output must contain 2-space indentation."""
        result = dumps_pretty({"a": 1})
        # Two-space indent; verify the key is indented
        assert '  "a"' in result

    def test_dumps_pretty_matches_stdlib_indent2(self) -> None:
        """dumps_pretty must produce identical output to json.dumps(indent=2).

        This is critical for the stores migration — existing JSON files were
        written with the stdlib, and we must not introduce spurious diffs.
        """
        obj = {"alpha": 1, "beta": [True, False, None], "gamma": "hello"}
        expected = json.dumps(obj, indent=2)
        assert dumps_pretty(obj) == expected

    def test_dumps_pretty_non_ascii_emits_utf8(self) -> None:
        """Non-ASCII is emitted as raw UTF-8, unlike stdlib's ensure_ascii default.

        This is intentional — RFC 8259 Section 8.1 mandates UTF-8 encoding.
        Store files may differ from legacy stdlib output for non-ASCII values,
        but the result is valid, spec-compliant JSON.
        """
        obj = {"name": "Außentemperatur", "city": "Zürich"}
        result = dumps_pretty(obj)
        # Raw UTF-8 characters are preserved
        assert "Außentemperatur" in result
        assert "Zürich" in result
        # stdlib would escape these to \uXXXX sequences
        stdlib_result = json.dumps(obj, indent=2)
        assert "Au\\u00df" in stdlib_result  # stdlib escapes ß


# ---------------------------------------------------------------------------
# loads
# ---------------------------------------------------------------------------


class TestLoads:
    """Tests for the ``loads`` wrapper."""

    def test_loads_accepts_str(self) -> None:
        """loads() must accept a str."""
        assert loads("{}") == {}

    def test_loads_accepts_bytes(self) -> None:
        """loads() must accept bytes."""
        assert loads(b'{"x": 1}') == {"x": 1}

    def test_loads_raises_json_decode_error(self) -> None:
        """Malformed input must raise JSONDecodeError (a ValueError subclass)."""
        with pytest.raises(JSONDecodeError):
            loads("{bad")

        # Also verify the stdlib invariant: JSONDecodeError is a ValueError
        assert issubclass(JSONDecodeError, ValueError)


# ---------------------------------------------------------------------------
# JSONDecodeError compatibility
# ---------------------------------------------------------------------------


class TestJSONDecodeErrorCompat:
    """Verify JSONDecodeError interoperability with the stdlib."""

    def test_json_decode_error_is_subclass_of_stdlib(self) -> None:
        """JSONDecodeError must be catchable as json.JSONDecodeError.

        This matters for stores code that currently catches the stdlib exception.
        """
        with pytest.raises(json.JSONDecodeError):
            loads("{bad")


# ---------------------------------------------------------------------------
# Wire contract kept from orjson (ADR-021): pinned after the stdlib switch
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class _Reading:
    celsius: float
    _secret: str = "hidden"


@dataclasses.dataclass(slots=True)
class _SlottedReading:
    celsius: float
    _secret: str = "hidden"


class _Colour(enum.Enum):
    RED = "red"
    POINT = (1, 2)


class _Mode(enum.StrEnum):
    AUTO = "auto"


class TestDumpsContract:
    """Output shape that MQTT payloads and store files depend on.

    Test Techniques Used:
        - Specification-based Testing: the type mapping orjson defined
        - Boundary Value Analysis: 64-bit integer range, nesting limit
        - Error Guessing: NaN, non-str keys, lone surrogates, circular data
    """

    def test_compact_separators(self) -> None:
        """dumps() emits no whitespace between tokens."""
        assert dumps({"a": [1, 2], "b": {"c": None}}) == '{"a":[1,2],"b":{"c":null}}'

    def test_non_ascii_is_literal_utf8(self) -> None:
        """Non-ASCII is written literally, never as ``\\uXXXX``."""
        assert dumps({"name": "Zürich ☀ 😀"}) == '{"name":"Zürich ☀ 😀"}'

    def test_control_characters_are_escaped(self) -> None:
        """Control characters still get JSON escapes; ``/`` does not."""
        assert dumps("a\x00\n\t/") == '"a\\u0000\\n\\t/"'

    @pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
    def test_non_finite_float_is_null(self, value: float) -> None:
        """NaN and Infinity have no JSON spelling and become null."""
        assert dumps([value]) == "[null]"
        assert dumps_pretty({"v": value}) == '{\n  "v": null\n}'

    @pytest.mark.parametrize("key", [1, 1.5, None, True, _Mode.AUTO])
    def test_non_str_key_is_rejected(self, key: object) -> None:
        """Only exact ``str`` keys are allowed, as with orjson."""
        with pytest.raises(TypeError, match="Dict key must be str"):
            dumps({key: 1})
        with pytest.raises(TypeError, match="Dict key must be str"):
            dumps_pretty({"outer": {key: 1}})

    @pytest.mark.parametrize("value", [-(2**63), 2**64 - 1])
    def test_int_at_64_bit_bounds(self, value: int) -> None:
        """Both ends of the signed/unsigned 64-bit range serialize."""
        assert dumps(value) == str(value)

    @pytest.mark.parametrize("value", [-(2**63) - 1, 2**64])
    def test_int_beyond_64_bits_is_rejected(self, value: int) -> None:
        """One past either bound is rejected."""
        with pytest.raises(TypeError, match="64-bit"):
            dumps(value)

    def test_native_types(self) -> None:
        """datetime, date, time, UUID, Enum, tuple and dataclass need no hook."""
        payload = {
            "at": datetime(2025, 7, 1, 12, 0, 0, 5, tzinfo=UTC),
            "naive": datetime(2025, 7, 1, 12, 0),
            "day": date(2025, 7, 1),
            "clock": time(8, 30),
            "id": uuid.UUID(int=255),
            "colour": _Colour.RED,
            "point": _Colour.POINT,
            "mode": _Mode.AUTO,
            "pair": (1, (2,)),
            "reading": _Reading(21.5),
            "slotted": _SlottedReading(3.0),
        }

        assert dumps(payload) == (
            '{"at":"2025-07-01T12:00:00.000005+00:00",'
            '"naive":"2025-07-01T12:00:00",'
            '"day":"2025-07-01","clock":"08:30:00",'
            '"id":"00000000-0000-0000-0000-0000000000ff",'
            '"colour":"red","point":[1,2],"mode":"auto","pair":[1,[2]],'
            '"reading":{"celsius":21.5},"slotted":{"celsius":3.0}}'
        )

    def test_aware_time_is_rejected(self) -> None:
        """A ``time`` with tzinfo has no unambiguous ISO form."""
        with pytest.raises(TypeError, match="tzinfo"):
            dumps(time(8, 30, tzinfo=UTC))

    @pytest.mark.parametrize("value", [{1, 2}, b"raw", object()])
    def test_unsupported_type_without_default(self, value: object) -> None:
        """Anything else raises TypeError naming the type."""
        with pytest.raises(TypeError, match="not JSON serializable"):
            dumps(value)

    def test_default_result_is_serialized_recursively(self) -> None:
        """default() may return another unsupported object; it is called again."""
        result = dumps({"s": {3}}, default=sorted)
        assert result == '{"s":[3]}'

    def test_default_returning_none_is_null(self) -> None:
        """A hook that returns None yields null, as orjson did."""
        assert dumps(object(), default=lambda _: None) == "null"

    def test_default_raising_is_wrapped(self) -> None:
        """An error inside default() surfaces as TypeError with the cause kept."""

        def hook(_: object) -> object:
            raise ValueError("boom")

        with pytest.raises(TypeError) as excinfo:
            dumps(object(), default=hook)
        assert isinstance(excinfo.value.__cause__, ValueError)

    def test_default_loop_is_bounded(self) -> None:
        """A hook that never converges stops instead of recursing forever."""
        with pytest.raises(TypeError, match="recursion limit"):
            dumps(object(), default=lambda _: object())

    def test_nesting_limit(self) -> None:
        """254 levels serialize; 255 levels (or a cycle) raise TypeError."""
        deep: list[object] = []
        for _ in range(253):
            deep = [deep]
        assert dumps(deep).count("[") == 254
        with pytest.raises(TypeError, match="Recursion limit"):
            dumps([deep])

        cycle: list[object] = []
        cycle.append(cycle)
        with pytest.raises(TypeError, match="Recursion limit"):
            dumps(cycle)

    def test_lone_surrogate_is_rejected(self) -> None:
        """A str that is not valid UTF-8 cannot be published."""
        with pytest.raises(TypeError, match="surrogates"):
            dumps({"k": "\ud800"})

    def test_pretty_nested_layout(self) -> None:
        """dumps_pretty keeps empty containers inline, like orjson."""
        assert dumps_pretty({"a": [1, {}], "b": []}) == (
            '{\n  "a": [\n    1,\n    {}\n  ],\n  "b": []\n}'
        )


class TestLoadsContract:
    """Inbound documents (MQTT command payloads, stores, schema files).

    Test Techniques Used:
        - Specification-based Testing: accepted input types
        - Boundary Value Analysis: 1024-level depth, 64-bit integers
        - Error Guessing: non-standard literals, bad UTF-8, surrogates
    """

    @pytest.mark.parametrize(
        "data", [b'{"a":1}', bytearray(b'{"a":1}'), memoryview(b'{"a":1}')]
    )
    def test_accepts_bytes_like(self, data: bytes | bytearray | memoryview) -> None:
        """bytes, bytearray and memoryview are all accepted."""
        assert loads(data) == {"a": 1}

    def test_duplicate_key_last_wins(self) -> None:
        """A repeated key keeps the last value."""
        assert loads('{"a":1,"a":2}') == {"a": 2}

    def test_int_beyond_64_bits_becomes_float(self) -> None:
        """Integers outside the 64-bit range decode as float, like orjson."""
        assert loads(str(2**64 - 1)) == 2**64 - 1
        assert loads(str(2**64)) == float(2**64)
        assert isinstance(loads(str(2**64)), float)

    @pytest.mark.parametrize(
        "text",
        [
            "NaN",
            "[Infinity]",
            "-Infinity",
            "1e999",
            "1" + "0" * 5000,
            '"\\ud800"',
            '"\ud800"',
            "﻿{}",
            "",
            "[1,]",
            '"\x00"',
            "[1] x",
        ],
        ids=[
            "nan",
            "infinity",
            "neg-infinity",
            "float-overflow",
            "huge-int",
            "escaped-lone-surrogate",
            "raw-lone-surrogate",
            "bom",
            "empty",
            "trailing-comma",
            "control-char",
            "trailing-data",
        ],
    )
    def test_rejected_documents(self, text: str) -> None:
        """Non-standard or malformed input raises JSONDecodeError."""
        with pytest.raises(JSONDecodeError):
            loads(text)

    @pytest.mark.parametrize(
        "data",
        [b"\xef\xbb\xbf{}", b'"\xff"', b'"\xed\xa0\x80"', b"\xff\xfe[\x00]\x00"],
        ids=["utf8-bom", "invalid-byte", "encoded-surrogate", "utf16"],
    )
    def test_bytes_must_be_strict_utf8(self, data: bytes) -> None:
        """Only BOM-less UTF-8 is accepted; no encoding sniffing."""
        with pytest.raises(JSONDecodeError):
            loads(data)

    def test_surrogate_pair_escape_is_accepted(self) -> None:
        """A valid escaped pair decodes to one astral character."""
        assert loads('"\\ud83d\\ude00"') == "😀"

    def test_depth_limit(self) -> None:
        """1024 levels decode; 1025 raise JSONDecodeError, not RecursionError."""
        assert loads("[" * 1024 + "]" * 1024) is not None
        with pytest.raises(JSONDecodeError, match="depth"):
            loads("[" * 1025 + "]" * 1025)
        with pytest.raises(JSONDecodeError):
            loads('{"a":' * 100_000)

    def test_brackets_inside_strings_do_not_count_as_depth(self) -> None:
        """Bracket characters in string values are not nesting."""
        assert loads('["' + "[" * 2000 + '"]') == ["[" * 2000]

    def test_wrong_input_type(self) -> None:
        """A non-text input raises JSONDecodeError, as orjson did."""
        with pytest.raises(JSONDecodeError):
            loads(5)  # ty: ignore[invalid-argument-type]
