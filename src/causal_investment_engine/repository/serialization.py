from __future__ import annotations

from dataclasses import fields, is_dataclass
from datetime import datetime, timezone
from enum import Enum
from hashlib import sha256
import json
from typing import Any


def encode_datetime(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def decode_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("stored datetime must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def encode_optional_datetime(value: datetime | None) -> str | None:
    return None if value is None else encode_datetime(value)


def decode_optional_datetime(value: str | None) -> datetime | None:
    return None if value is None else decode_datetime(value)


def encode_string_tuple(values: tuple[str, ...]) -> str:
    return json.dumps(values, separators=(",", ":"), ensure_ascii=False)


def decode_string_tuple(value: str) -> tuple[str, ...]:
    parsed = json.loads(value)
    if not isinstance(parsed, list) or any(not isinstance(item, str) for item in parsed):
        raise ValueError("stored value is not a JSON string array")
    return tuple(parsed)


def _jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return {item.name: _jsonable(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return encode_datetime(value)
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return value


def canonical_record_json(record: Any) -> str:
    """Encode records whose contracts normalize numeric fields and content hashes."""
    return json.dumps(
        _jsonable(record),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def immutable_record_hash(record: Any) -> str:
    return sha256(canonical_record_json(record).encode("utf-8")).hexdigest()
