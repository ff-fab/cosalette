"""Centralised JSON helpers built on the standard library :mod:`json`.

Every module that needs JSON serialisation imports from here rather than
from ``json`` directly.  This gives us a single choke-point for
configuration and a trivial swap-path if the backend ever changes.

The helpers keep the wire contract the framework had with *orjson*
(ADR-021) so that MQTT payloads, store files and error messages do not
change shape:

Encoding (:func:`dumps`, :func:`dumps_pretty`)
    * Literal UTF-8 output (no ``\\uXXXX`` escaping of non-ASCII), compact
      separators, or a 2-space indent for :func:`dumps_pretty`.
    * ``NaN``/``Infinity`` are written as ``null``.
    * Dict keys must be exactly ``str`` (subclasses such as ``StrEnum``
      are rejected too).
    * Integers must fit in 64 bits (signed minimum to unsigned maximum).
    * ``datetime``/``date``/``time`` (ISO 8601), ``uuid.UUID``, ``enum.Enum``
      (its value), tuples and dataclass instances are serialised natively.
      Dataclasses use the instance ``__dict__`` (or the declared fields for
      slotted classes) and skip names starting with ``_``.
    * The *default* hook is called for anything else; it may return another
      unsupported object, and is called again up to 254 times.
    * Nesting deeper than 254 levels, a circular reference, a lone surrogate
      or any unsupported type raises :class:`TypeError`.  If *default*
      raises, the :class:`TypeError` carries it as ``__cause__``.

Decoding (:func:`loads`)
    * Accepts ``str``, ``bytes``, ``bytearray`` and ``memoryview``.  Bytes
      must be strict UTF-8 without a byte order mark.
    * Rejects ``NaN``/``Infinity`` literals, numbers that overflow a double,
      lone surrogates and nesting deeper than 1024 levels.
    * Integers outside the 64-bit range decode to ``float``.
    * Every rejection raises :class:`JSONDecodeError` (a :class:`ValueError`),
      never :class:`RecursionError` or :class:`UnicodeError`.

Error messages are the stdlib's, and floats can be spelled differently
(``2.5e-05`` where orjson wrote ``0.000025``); both spellings round-trip to
the same double.
"""

from __future__ import annotations

import dataclasses
import datetime
import enum
import json
import math
import re
import uuid
from collections.abc import Callable
from typing import Any, cast

# Re-export so callers can ``except JSONDecodeError`` without an extra import.
JSONDecodeError = json.JSONDecodeError

_MAX_ENCODE_DEPTH = 254
_MAX_DEFAULT_CALLS = 254
_MAX_DECODE_DEPTH = 1024
_INT_MIN = -(2**63)
_INT_MAX = 2**64 - 1
# Longest decimal spelling of a 64-bit integer: "-9223372036854775808".
_MAX_INT_DIGITS = 20

_ESCAPED_SURROGATE = re.compile(r"\\u[dD][89a-fA-F]")
_DEPTH_TOKEN = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"|[\[\]{}]', re.DOTALL)

_COMPACT = json.JSONEncoder(
    ensure_ascii=False, allow_nan=False, separators=(",", ":"), check_circular=False
)
_PRETTY = json.JSONEncoder(
    ensure_ascii=False, allow_nan=False, indent=2, check_circular=False
)


# ---------------------------------------------------------------------------
# Encoding
# ---------------------------------------------------------------------------


_PASSTHROUGH = frozenset({str, bool, type(None)})


def _finite_or_null(value: float) -> float | None:
    """Write NaN and Infinity as null, as orjson did."""
    return value if math.isfinite(value) else None


def _not_serializable(obj: object) -> TypeError:
    return TypeError(f"Type is not JSON serializable: {type(obj).__name__}")


class _Normaliser:
    """Turn *obj* into a tree of plain JSON types, enforcing the contract."""

    __slots__ = ("_default",)

    def __init__(self, default: Callable[[Any], Any] | None) -> None:
        self._default = default

    def convert(self, obj: object, depth: int = 0, default_calls: int = 0) -> Any:
        cls = type(obj)
        if cls in _PASSTHROUGH:
            return obj
        if cls is float:
            return _finite_or_null(cast("float", obj))
        if isinstance(obj, dict):
            return self._convert_dict(obj, depth)
        if isinstance(obj, list) or cls is tuple:
            return self._convert_list(cast("list[Any]", obj), depth)
        return self._convert_other(obj, depth, default_calls)

    def _convert_other(self, obj: object, depth: int, default_calls: int) -> Any:
        """Handle the non-JSON types orjson serialised natively, then *default*."""
        if isinstance(obj, enum.Enum):
            return self.convert(obj.value, depth, default_calls)
        if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
            return self._convert_dict(_dataclass_items(obj), depth)
        native = _native_scalar(obj)
        if native is not _UNSUPPORTED:
            return native
        return self._call_default(obj, depth, default_calls)

    def _convert_list(self, obj: list[Any], depth: int) -> list[Any]:
        if depth >= _MAX_ENCODE_DEPTH:
            raise TypeError("Recursion limit reached")
        return [self.convert(item, depth + 1) for item in obj]

    def _convert_dict(self, obj: dict[Any, Any], depth: int) -> dict[str, Any]:
        if depth >= _MAX_ENCODE_DEPTH:
            raise TypeError("Recursion limit reached")
        out: dict[str, Any] = {}
        for key, value in obj.items():
            if type(key) is not str:
                raise TypeError("Dict key must be str")
            out[key] = self.convert(value, depth + 1)
        return out

    def _call_default(self, obj: object, depth: int, default_calls: int) -> Any:
        if self._default is None:
            raise _not_serializable(obj)
        if default_calls >= _MAX_DEFAULT_CALLS:
            raise TypeError("default serializer exceeds recursion limit")
        try:
            replacement = self._default(obj)
        except Exception as exc:
            raise _not_serializable(obj) from exc
        return self.convert(replacement, depth, default_calls + 1)


_UNSUPPORTED = object()


def _native_scalar(obj: object) -> object:
    """Return the JSON scalar orjson wrote for *obj*, or ``_UNSUPPORTED``."""
    if isinstance(obj, int):
        if not _INT_MIN <= obj <= _INT_MAX:
            raise TypeError("Integer exceeds 64-bit range")
        return obj  # int subclasses are written by value, like orjson
    if isinstance(obj, str):
        return obj  # str subclass: the encoder writes its characters
    if isinstance(obj, datetime.datetime | datetime.date):
        return obj.isoformat()
    if isinstance(obj, datetime.time):
        if obj.tzinfo is not None:
            raise TypeError("datetime.time must not have tzinfo set")
        return obj.isoformat()
    if isinstance(obj, uuid.UUID):
        return str(obj)
    return _UNSUPPORTED


def _dataclass_items(obj: Any) -> dict[str, Any]:
    """Return the public attributes orjson would emit for a dataclass."""
    instance_dict = getattr(obj, "__dict__", None)
    if instance_dict is not None:
        names = list(instance_dict)
        source = instance_dict
    else:
        names = [f.name for f in dataclasses.fields(obj)]
        source = {name: getattr(obj, name) for name in names}
    return {name: source[name] for name in names if not name.startswith("_")}


def _encode(
    encoder: json.JSONEncoder, obj: object, default: Callable[[Any], Any] | None
) -> str:
    result = encoder.encode(_Normaliser(default).convert(obj))
    if not result.isascii():
        try:
            result.encode("utf-8")
        except UnicodeEncodeError as exc:
            msg = "str is not valid UTF-8: surrogates not allowed"
            raise TypeError(msg) from exc
    return result


def dumps(obj: object, *, default: Callable[[Any], Any] | None = None) -> str:
    """Serialize *obj* to a compact JSON string.

    Returns ``str`` because every call-site in cosalette (MQTT publish,
    to_json(), …) expects a string.  Raises :class:`TypeError` for anything
    that cannot be represented (see the module docstring).
    """
    return _encode(_COMPACT, obj, default)


def dumps_pretty(obj: object) -> str:
    """Serialize *obj* with 2-space indentation (for human-readable stores)."""
    return _encode(_PRETTY, obj, None)


# ---------------------------------------------------------------------------
# Decoding
# ---------------------------------------------------------------------------


class _RejectedNumberError(ValueError):
    """A number literal JSON may spell but a double cannot hold."""


def _reject_constant(name: str) -> Any:
    msg = f"{name} is not valid JSON"
    raise _RejectedNumberError(msg)


def _parse_float(text: str) -> float:
    value = float(text)
    if math.isinf(value):
        msg = "number is infinity when parsed as double"
        raise _RejectedNumberError(msg)
    return value


def _parse_int(text: str) -> int | float:
    if len(text) <= _MAX_INT_DIGITS:
        value = int(text)
        if _INT_MIN <= value <= _INT_MAX:
            return value
    return _parse_float(text)


_DECODER = json.JSONDecoder(
    parse_float=_parse_float,
    parse_int=_parse_int,
    parse_constant=_reject_constant,
)


def _exceeds_depth(text: str) -> bool:
    """Return True if *text* nests arrays/objects deeper than the limit."""
    if text.count("[") + text.count("{") <= _MAX_DECODE_DEPTH:
        return False
    depth = 0
    for match in _DEPTH_TOKEN.finditer(text):
        lexeme = match.group()
        if lexeme in "[{":
            depth += 1
            if depth > _MAX_DECODE_DEPTH:
                return True
        elif lexeme in "]}":
            depth -= 1
    return False


def _has_surrogate(value: Any) -> bool:
    if isinstance(value, str):
        return not value.isascii() and not _encodable(value)
    if isinstance(value, dict):
        return any(_has_surrogate(k) or _has_surrogate(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_surrogate(item) for item in value)
    return False


def _encodable(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _to_text(data: object) -> str:
    if isinstance(data, str):
        if not data.isascii() and not _encodable(data):
            msg = "str is not valid UTF-8: surrogates not allowed"
            raise JSONDecodeError(msg, "", 0)
        return data
    if isinstance(data, bytes | bytearray | memoryview):
        try:
            return bytes(data).decode("utf-8")
        except (UnicodeDecodeError, ValueError) as exc:
            msg = "str is not valid UTF-8: surrogates not allowed"
            raise JSONDecodeError(msg, "", 0) from exc
    msg = "Input must be bytes, bytearray, memoryview, or str"
    raise JSONDecodeError(msg, "", 0)


def loads(data: str | bytes | bytearray | memoryview) -> Any:
    """Deserialize a JSON document from ``str`` or UTF-8 bytes.

    Raises :class:`JSONDecodeError` for every invalid document.
    """
    text = _to_text(data)
    if _exceeds_depth(text):
        raise JSONDecodeError("depth limit exceeded", text, 0)
    try:
        result = _DECODER.decode(text)
    except JSONDecodeError:
        raise
    except (ValueError, RecursionError) as exc:
        raise JSONDecodeError(str(exc), text, 0) from exc
    if _ESCAPED_SURROGATE.search(text) and _has_surrogate(result):
        msg = "lone surrogate in string"
        raise JSONDecodeError(msg, text, 0)
    return result
