"""Deterministically rebuild all derived tables from immutable daily facts.

Daily files are the only source of truth. Every aggregation starts from the full
set of day files, then emits:
  * data/projects/latest.json          one row per deduplicated project
  * data/projects/series.json          per-project observation history
  * data/projects/changes/DATE.json    what changed on each coverage date
  * data/manifest.json                 date index and site-level statistics
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .models import SOURCE_ARCHIVE, SOURCE_DIRECT, validate_daily_document
from .util import (
    SCHEMA_VERSION,
    DataValidationError,
    canonical_json,
    parse_date,
    sha256_text,
    write_json_if_changed,
)

_DAILY_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})\.json$")


def load_all_dailies(repo_root: Path) -> Dict[str, Dict[str, Any]]:
    """Load and validate every daily file; return an insertion-ordered dict."""
    directory = Path(repo_root) / "data" / "daily"
    if not directory.is_dir():
        raise DataValidationError(f"daily data directory not found: {directory}")
    dailies: Dict[str, Dict[str, Any]] = {}
    for path in sorted(directory.iterdir()):
        if not path.is_file():
            continue
        match = _DAILY_NAME.match(path.name)
        if not match:
            continue
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            validate_daily_document(doc, expected_date=match.group(1))
        except Exception as exc:
            raise DataValidationError(f"{path.name}: {exc}") from exc
        dailies[match.group(1)] = doc
    if not dailies:
        raise DataValidationError("no daily snapshots found")
    return dailies


def _days_between(earlier: str, later: str) -> int:
    return (parse_date(later) - parse_date(earlier)).days


def compute_derived(dailies: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Pure recomputation. Returns all generated documents keyed by relative path."""
    dates = sorted(dailies.keys())
    if not dates:
        raise DataValidationError("no daily snapshots found")
    for date_str in dates:
        validate_daily_document(dailies[date_str], expected_date=date_str)

    fingerprint = sha256_text(canonical_json([[day, dailies[day]["contentHash"]] for day in dates]))

    # First pass: collect every observation per normalized key.
    observations: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for date_str in dates:
        doc = dailies[date_str]
        for repo in doc["repos"]:
            observations[repo["key"]].append(
                {
                    "date": date_str,
                    "owner": repo["owner"],
                    "name": repo["name"],
                    "url": repo["url"],
                    "description": repo["description"],
                    "language": repo["language"],
                    "stars": repo["stars"],
                    "forks": repo["forks"],
                    "starsToday": repo["starsToday"],
                    "rank": repo["rank"],
                    "order": repo["order"],
                    "source": doc["source"],
                }
            )

    projects: List[Dict[str, Any]] = []
    series_projects: Dict[str, List[Dict[str, Any]]] = {}
    for key in sorted(observations.keys()):
        obs = observations[key]
        first, last = obs[0], obs[-1]
        previous = obs[-2] if len(obs) > 1 else None
        best_today = max(item["starsToday"] for item in obs)
        best_today_date = next(item["date"] for item in obs if item["starsToday"] == best_today)
        delta_prev = (last["stars"] - previous["stars"]) if previous is not None else None
        elapsed = _days_between(previous["date"], last["date"]) if previous is not None else None
        average = round(delta_prev / elapsed, 2) if delta_prev is not None and elapsed else None
        projects.append(
            {
                "key": key,
                "owner": last["owner"],
                "name": last["name"],
                "url": last["url"],
                "description": last["description"],
                "language": last["language"],
                "firstSeen": first["date"],
                "lastSeen": last["date"],
                "appearances": len(obs),
                "bestRank": min(item["order"] for item in obs),
                "bestStarsToday": best_today,
                "bestStarsTodayDate": best_today_date,
                "boostDays": sum(1 for item in obs if item["starsToday"] > 0),
                "starsLatest": last["stars"],
                "starsLatestDate": last["date"],
                "starsAtFirst": first["stars"],
                "starsAtPrevious": previous["stars"] if previous is not None else None,
                "starsPreviousDate": previous["date"] if previous is not None else None,
                "deltaSinceFirst": last["stars"] - first["stars"],
                "deltaSincePrevious": delta_prev,
                "elapsedDays": elapsed,
                "avgDailyDelta": average,
                "latestStarsToday": last["starsToday"],
                "firstSource": first["source"],
                "latestSource": last["source"],
            }
        )
        series_projects[key] = [
            {
                "date": item["date"],
                "stars": item["stars"],
                "forks": item["forks"],
                "starsToday": item["starsToday"],
                "order": item["order"],
                "rank": item["rank"],
                "source": item["source"],
            }
            for item in obs
        ]

    latest_projects = {
        "schemaVersion": SCHEMA_VERSION,
        "aggregation": "all-daily-recomputed",
        "sourceFingerprint": fingerprint,
        "firstDate": dates[0],
        "lastDate": dates[-1],
        "days": len(dates),
        "summary": {
            "totalProjects": len(projects),
            "totalObservations": sum(len(item) for item in observations.values()),
            "starsLatestTotal": sum(project["starsLatest"] for project in projects),
            "returningProjects": sum(1 for project in projects if project["appearances"] > 1),
            "latestDate": dates[-1],
            "note": "starsLatest 是最近一次上榜观测值，不是实时 Star；未上榜项目保留上次观测值。",
        },
        "projects": projects,
    }

    series_doc = {
        "schemaVersion": SCHEMA_VERSION,
        "sourceFingerprint": fingerprint,
        "description": "每个项目按日期升序排列的上榜观测序列，由全部日数据重建。",
        "projects": series_projects,
    }

    # Second pass: deterministic day-over-day change tables.
    previous_obs: Dict[str, Dict[str, Any]] = {}
    first_obs: Dict[str, Dict[str, Any]] = {}
    appearance_count: Dict[str, int] = defaultdict(int)
    changes_by_date: Dict[str, Dict[str, Any]] = {}
    manifest_dates: List[Dict[str, Any]] = []
    for position, date_str in enumerate(dates):
        doc = dailies[date_str]
        compared_with = dates[position - 1] if position > 0 else None
        tracked_before = len(previous_obs)
        new_items: List[Dict[str, Any]] = []
        updated_items: List[Dict[str, Any]] = []
        for repo in doc["repos"]:
            key = repo["key"]
            observation = {
                "date": date_str,
                "stars": repo["stars"],
                "starsToday": repo["starsToday"],
                "order": repo["order"],
                "rank": repo["rank"],
                "source": doc["source"],
            }
            if key not in previous_obs:
                first_obs[key] = observation
                new_items.append(
                    {
                        "key": key,
                        "owner": repo["owner"],
                        "name": repo["name"],
                        "url": repo["url"],
                        "description": repo["description"],
                        "language": repo["language"],
                        "starsLatest": repo["stars"],
                        "starsToday": repo["starsToday"],
                        "starsAtFirst": repo["stars"],
                        "order": repo["order"],
                        "rank": repo["rank"],
                    }
                )
            else:
                before = previous_obs[key]
                gap_days = _days_between(before["date"], date_str)
                delta = repo["stars"] - before["stars"]
                updated_items.append(
                    {
                        "key": key,
                        "owner": repo["owner"],
                        "name": repo["name"],
                        "url": repo["url"],
                        "description": repo["description"],
                        "language": repo["language"],
                        "starsLatest": repo["stars"],
                        "starsToday": repo["starsToday"],
                        "starsAtPrevious": before["stars"],
                        "starsPreviousDate": before["date"],
                        "deltaSincePrevious": delta,
                        "elapsedDays": gap_days,
                        "avgDailyDelta": round(delta / gap_days, 2) if gap_days else None,
                        "starsAtFirst": first_obs[key]["stars"],
                        "deltaSinceFirst": repo["stars"] - first_obs[key]["stars"],
                        "appearances": appearance_count[key] + 1,
                        "order": repo["order"],
                        "rank": repo["rank"],
                    }
                )
            appearance_count[key] += 1
            previous_obs[key] = observation

        unchanged = tracked_before - len(updated_items)
        changes_doc = {
            "schemaVersion": SCHEMA_VERSION,
            "date": date_str,
            "comparedWith": compared_with,
            "sourceFingerprint": fingerprint,
            "summary": {
                "todayOnList": len(doc["repos"]),
                "trackedBefore": tracked_before,
                "trackedAfter": len(previous_obs),
                "newProjects": len(new_items),
                "updatedProjects": len(updated_items),
                "unchangedProjects": unchanged,
                "updatedNetDelta": sum(item["deltaSincePrevious"] for item in updated_items),
                "todayStarsTodayTotal": sum(repo["starsToday"] for repo in doc["repos"]),
            },
            "newProjects": sorted(new_items, key=lambda item: (item["order"], item["key"])),
            "updatedProjects": sorted(updated_items, key=lambda item: (item["order"], item["key"])),
        }
        changes_by_date[date_str] = changes_doc
        languages = Counter(repo["language"] or "未标注" for repo in doc["repos"])
        manifest_dates.append(
            {
                "date": date_str,
                "count": len(doc["repos"]),
                "starsTotal": sum(repo["stars"] for repo in doc["repos"]),
                "starsTodayTotal": sum(repo["starsToday"] for repo in doc["repos"]),
                "languageCount": len(languages),
                "newProjects": len(new_items),
                "updatedProjects": len(updated_items),
                "source": doc["source"],
                "fetchedAt": doc["fetchedAt"],
                "archivedAt": doc["archivedAt"],
                "contentHash": doc["contentHash"],
            }
        )

    latest_change = changes_by_date[dates[-1]]
    latest_doc = dailies[dates[-1]]
    archive_days = sum(1 for day in dates if dailies[day]["source"] == SOURCE_ARCHIVE)
    direct_days = sum(1 for day in dates if dailies[day]["source"] == SOURCE_DIRECT)
    manifest = {
        "schemaVersion": SCHEMA_VERSION,
        "site": "GitHub 每日热榜",
        "timezone": "Asia/Shanghai",
        "sourceFingerprint": fingerprint,
        "firstDate": dates[0],
        "lastDate": dates[-1],
        "totalDays": len(dates),
        "totalProjects": len(projects),
        "totalObservations": sum(len(item) for item in observations.values()),
        "sourceCounts": {"github-trending-direct": direct_days, "awesome-trending-repos": archive_days},
        "sources": [
            {
                "id": SOURCE_DIRECT,
                "label": "GitHub Trending 当日直采",
                "shortLabel": "当日直采",
                "url": "https://github.com/trending?since=daily",
            },
            {
                "id": SOURCE_ARCHIVE,
                "label": "awesome-trending-repos 历史归档",
                "shortLabel": "历史归档",
                "url": "https://github.com/furkankoykiran/awesome-trending-repos",
            },
        ],
        "aggregate": {
            "totalProjects": len(projects),
            "starsLatestTotal": sum(project["starsLatest"] for project in projects),
            "latestDate": dates[-1],
            "latestListCount": latest_change["summary"]["todayOnList"],
            "latestNewProjects": latest_change["summary"]["newProjects"],
            "latestUpdatedProjects": latest_change["summary"]["updatedProjects"],
            "latestUnchangedProjects": latest_change["summary"]["unchangedProjects"],
            "latestUpdatedNetDelta": latest_change["summary"]["updatedNetDelta"],
            "latestStarsTodayTotal": sum(repo["starsToday"] for repo in latest_doc["repos"]),
            "latestDailyStarsTotal": sum(repo["stars"] for repo in latest_doc["repos"]),
            "latestLanguageCount": len(set(repo["language"] or "未标注" for repo in latest_doc["repos"])),
            "note": "全部工程按 owner/name 小写去重；Star 为最近一次上榜观测值，不是实时 Star。",
        },
        "dates": manifest_dates,
    }

    derived: Dict[str, Any] = {
        "data/projects/latest.json": latest_projects,
        "data/projects/series.json": series_doc,
        "data/manifest.json": manifest,
    }
    for date_str, doc in changes_by_date.items():
        derived[f"data/projects/changes/{date_str}.json"] = doc
    return {"files": derived, "fingerprint": fingerprint, "dates": dates}


def write_derived(repo_root: Path, derived: Dict[str, Any]) -> List[str]:
    """Write changed generated files only; returns relative paths that changed."""
    root = Path(repo_root)
    files: Dict[str, Any] = derived["files"]
    changed: List[str] = []
    for relative, value in files.items():
        if write_json_if_changed(root / relative, value):
            changed.append(relative)
    changes_dir = root / "data" / "projects" / "changes"
    if changes_dir.is_dir():
        desired = {Path(relative).name for relative in files if relative.startswith("data/projects/changes/")}
        for path in changes_dir.glob("*.json"):
            if path.name not in desired:
                path.unlink()
                changed.append(str(path.relative_to(root)))
    return sorted(changed)


def rebuild(repo_root: Path) -> Tuple[Dict[str, Any], List[str]]:
    dailies = load_all_dailies(repo_root)
    derived = compute_derived(dailies)
    changed = write_derived(repo_root, derived)
    return derived, changed
