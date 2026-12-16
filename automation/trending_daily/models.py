"""Normalized repository records and the daily snapshot contract."""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

from .util import (
    SCHEMA_VERSION,
    DataValidationError,
    canonical_json,
    parse_date,
    parse_datetime,
    sha256_text,
)

SOURCE_DIRECT = "github-trending-direct"
SOURCE_ARCHIVE = "awesome-trending-repos"
VALID_SOURCES = (SOURCE_DIRECT, SOURCE_ARCHIVE)
_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def normalize_key(owner: str, name: str) -> str:
    return f"{owner}/{name}".lower()


def _slug(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise DataValidationError(f"{field} must be a non-empty string")
    text = value.strip()
    if text in (".", "..") or not _SLUG_RE.match(text) or len(text) > 100:
        raise DataValidationError(f"invalid {field}: {value!r}")
    return text


def _int_field(raw: Dict[str, Any], field: str, default: Optional[int] = None) -> int:
    value = raw.get(field, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DataValidationError(f"{field} must be a non-negative integer, got {value!r}")
    return value


def normalize_repo(raw: Dict[str, Any], order: int, source: str) -> Dict[str, Any]:
    """Validate one upstream record and return the stable normalized shape."""
    if not isinstance(raw, dict):
        raise DataValidationError("repository record must be an object")
    owner = _slug(raw.get("owner"), "owner")
    name = _slug(raw.get("name"), "name")
    description = raw.get("description")
    if description is None:
        description = ""
    if not isinstance(description, str):
        raise DataValidationError("description must be a string or null")
    language = raw.get("language")
    if not isinstance(language, str) or not language.strip():
        language = None
    else:
        language = language.strip()
    fetched_at = raw.get("fetchedAt")
    if fetched_at is None:
        raise DataValidationError("fetchedAt is required")
    parse_datetime(fetched_at)
    rank = raw.get("rank")
    if rank is not None:
        rank = _int_field(raw, "rank")
    stars = _int_field(raw, "stars")
    forks = _int_field(raw, "forks", 0)
    stars_today = _int_field(raw, "starsToday", 0)
    return {
        "key": normalize_key(owner, name),
        "owner": owner,
        "name": name,
        "url": f"https://github.com/{owner}/{name}",
        "description": description.strip(),
        "language": language,
        "stars": stars,
        "forks": forks,
        "starsToday": stars_today,
        "rank": rank,
        "order": order,
        "fetchedAt": fetched_at,
        "source": source,
    }


def repos_content_hash(repos: Iterable[Dict[str, Any]]) -> str:
    """Hash only observations, excluding collection metadata."""
    keys = (
        "key",
        "owner",
        "name",
        "description",
        "language",
        "stars",
        "forks",
        "starsToday",
        "rank",
        "order",
    )
    compact = [{key: repo.get(key) for key in keys} for repo in repos]
    return sha256_text(canonical_json(compact))


def build_daily_document(
    *,
    date_str: str,
    source: str,
    repos: List[Dict[str, Any]],
    fetched_at: str,
    archived_at: str,
    collected_by: str,
    selection: Dict[str, Any],
    provenance: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    doc: Dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "date": date_str,
        "timezone": "Asia/Shanghai",
        "source": source,
        "fetchedAt": fetched_at,
        "archivedAt": archived_at,
        "collectedBy": collected_by,
        "selection": selection,
        "count": len(repos),
        "contentHash": repos_content_hash(repos),
        "repos": repos,
    }
    if provenance:
        doc["provenance"] = provenance
    validate_daily_document(doc, expected_date=date_str)
    return doc


def validate_daily_document(
    doc: Any, *, expected_date: Optional[str] = None, expected_source: Optional[str] = None
) -> Dict[str, Any]:
    """Strictly validate a daily document and return it for convenient chaining."""
    if not isinstance(doc, dict):
        raise DataValidationError("daily document must be a JSON object")
    if doc.get("schemaVersion") != SCHEMA_VERSION:
        raise DataValidationError("unsupported schemaVersion")
    date_str = doc.get("date")
    parse_date(date_str)
    if expected_date is not None and date_str != expected_date:
        raise DataValidationError(f"date mismatch: expected {expected_date}, got {date_str}")
    if doc.get("timezone") != "Asia/Shanghai":
        raise DataValidationError("timezone must be Asia/Shanghai")
    source = doc.get("source")
    if source not in VALID_SOURCES:
        raise DataValidationError(f"unknown source: {source!r}")
    if expected_source is not None and source != expected_source:
        raise DataValidationError(f"source mismatch: expected {expected_source}, got {source}")
    parse_datetime(doc.get("fetchedAt"))
    parse_datetime(doc.get("archivedAt"))
    if not isinstance(doc.get("archivedAt"), str) or not doc["archivedAt"]:
        raise DataValidationError("archivedAt is required")
    if not isinstance(doc.get("collectedBy"), str) or not doc["collectedBy"]:
        raise DataValidationError("collectedBy is required")
    if not isinstance(doc.get("selection"), dict):
        raise DataValidationError("selection must be an object")
    repos = doc.get("repos")
    if not isinstance(repos, list) or not repos:
        raise DataValidationError("repos must be a non-empty list")
    if doc.get("count") != len(repos):
        raise DataValidationError("count does not match repos length")
    if len(repos) > 1000:
        raise DataValidationError("too many repositories in one daily snapshot")
    seen = set()
    for index, repo in enumerate(repos, start=1):
        if not isinstance(repo, dict):
            raise DataValidationError(f"repo #{index} must be an object")
        owner = _slug(repo.get("owner"), "owner")
        name = _slug(repo.get("name"), "name")
        key = normalize_key(owner, name)
        if repo.get("key") != key:
            raise DataValidationError(f"repo #{index} key mismatch: {repo.get('key')!r}")
        if key in seen:
            raise DataValidationError(f"duplicate repository in snapshot: {key}")
        seen.add(key)
        if repo.get("url") != f"https://github.com/{owner}/{name}":
            raise DataValidationError(f"repo #{index} has non-canonical URL")
        if not isinstance(repo.get("description"), str):
            raise DataValidationError(f"repo #{index} description must be a string")
        language = repo.get("language")
        if language is not None and (not isinstance(language, str) or not language):
            raise DataValidationError(f"repo #{index} has invalid language")
        for field in ("stars", "forks", "starsToday"):
            value = repo.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise DataValidationError(f"repo #{index} {field} must be a non-negative integer")
        rank = repo.get("rank")
        if rank is not None and (isinstance(rank, bool) or not isinstance(rank, int) or rank < 0):
            raise DataValidationError(f"repo #{index} rank must be null or a non-negative integer")
        if repo.get("order") != index:
            raise DataValidationError(f"repo #{index} order mismatch")
        if repo.get("source") != source:
            raise DataValidationError(f"repo #{index} source mismatch")
        parse_datetime(repo.get("fetchedAt"))
    expected_hash = repos_content_hash(repos)
    if doc.get("contentHash") != expected_hash:
        raise DataValidationError("contentHash does not match repos content")
    return doc

