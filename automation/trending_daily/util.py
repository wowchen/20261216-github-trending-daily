"""Shared helpers for dates, canonical JSON, hashing and atomic writes."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

SCHEMA_VERSION = 1
SHANGHAI_TZ = timezone(timedelta(hours=8))
UTC = timezone.utc


class DataValidationError(ValueError):
    """Raised when a snapshot does not satisfy the data contract."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def ensure_utc(value: Optional[datetime]) -> datetime:
    if value is None:
        return utc_now()
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def iso_utc(value: Optional[datetime] = None) -> str:
    dt = ensure_utc(value)
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def local_today(now: Optional[datetime] = None) -> date:
    """Calendar date in Asia/Shanghai (fixed UTC+8, no DST)."""
    return ensure_utc(now).astimezone(SHANGHAI_TZ).date()


def parse_date(value: str) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise DataValidationError(f"invalid ISO date: {value!r}")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise DataValidationError(f"invalid ISO date: {value!r}") from exc
    if parsed.isoformat() != value:
        raise DataValidationError(f"invalid ISO date: {value!r}")
    return parsed


def parse_datetime(value: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise DataValidationError(f"invalid timestamp: {value!r}")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise DataValidationError(f"invalid timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def pretty_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def write_json_if_changed(path: Path, value: Any) -> bool:
    """Atomically write stable pretty JSON; return True only when bytes changed."""
    data = pretty_json(value).encode("utf-8")
    path = Path(path)
    try:
        if path.read_bytes() == data:
            return False
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return True


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def write_text_if_changed(path: Path, text: str) -> bool:
    """Atomically write UTF-8 text; return True only when bytes changed."""
    data = text.encode("utf-8")
    path = Path(path)
    try:
        if path.read_bytes() == data:
            return False
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return True


def write_compact_json_if_changed(path: Path, value: Any) -> bool:
    return write_text_if_changed(path, compact_json(value))


def write_json_exclusive(path: Path, value: Any) -> bool:
    """Create an immutable JSON file. Never overwrites; returns False if present."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = pretty_json(value).encode("utf-8")
    try:
        with path.open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        return False
    return True


def read_json(path: Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)

