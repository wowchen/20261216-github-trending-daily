"""Deterministic page-specific view artifacts built from immutable facts.

The immutable daily snapshots remain the source of truth.  Existing aggregate
files (latest/series/changes/manifest) remain available as internal tables and
verification fixtures, while pages fetch only the small view files generated
here (see data/views/*).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .intros import load_intro_registry
from .util import (
    DataValidationError,
    read_json,
    write_compact_json_if_changed,
    write_json_if_changed,
)

VIEWS_DIR = "data/views"
VIEWS_SCHEMA_VERSION = 1
PROJECT_PAGE_SIZE = 24


def view_key_filename(key: str) -> str:
    return str(key).lower().replace("/", "__")


def _intro_zh(intros_projects: Dict[str, Any], key: str) -> str:
    entry = intros_projects.get(key)
    if isinstance(entry, dict) and isinstance(entry.get("zh"), str):
        return entry["zh"].strip()
    return ""


def _manifest_meta(manifest: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "schemaVersion": VIEWS_SCHEMA_VERSION,
        "firstDate": manifest.get("firstDate"),
        "lastDate": manifest.get("lastDate"),
        "totalDays": manifest.get("totalDays"),
        "totalProjects": manifest.get("totalProjects"),
        "totalObservations": manifest.get("totalObservations"),
        "sourceFingerprint": manifest.get("sourceFingerprint"),
        "aggregate": manifest.get("aggregate"),
    }


def compute_views(
    dailies: Dict[str, Dict[str, Any]],
    derived: Dict[str, Any],
    intros_doc: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Pure view computation from dailies + aggregate tables + intro registry."""
    files = derived["files"]
    manifest = files["data/manifest.json"]
    latest_doc = files["data/projects/latest.json"]
    series_doc = files["data/projects/series.json"]
    dates = list(derived["dates"])
    projects: List[Dict[str, Any]] = latest_doc["projects"]
    series_projects: Dict[str, List[Dict[str, Any]]] = series_doc.get("projects") or {}
    intros_projects = (intros_doc or {}).get("projects") or {}
    changes_by_date: Dict[str, Dict[str, Any]] = {
        date: files[f"data/projects/changes/{date}.json"] for date in dates
    }
    meta = _manifest_meta(manifest)
    meta["dates"] = dates

    def intros_for(keys: Iterable[str]) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for key in sorted(set(keys)):
            out[key] = _intro_zh(intros_projects, key)
        return out

    # Compact project index and bilingual text corpus.
    index_rows: List[List[Any]] = []
    project_text: Dict[str, List[str]] = {}
    for project in projects:
        key = project["key"]
        index_rows.append([
            key,
            project.get("language") or "",
            project["starsLatest"],
            project["appearances"],
            project["firstSeen"],
            project["lastSeen"],
            project.get("deltaSincePrevious"),
        ])
        project_text[key] = [_intro_zh(intros_projects, key), project.get("description") or ""]

    def table_row(project: Dict[str, Any]) -> Dict[str, Any]:
        key = project["key"]
        text = project_text.get(key) or ["", ""]
        return {
            "key": key,
            "owner": project["owner"],
            "name": project["name"],
            "language": project.get("language") or "",
            "starsLatest": project["starsLatest"],
            "appearances": project["appearances"],
            "firstSeen": project["firstSeen"],
            "lastSeen": project["lastSeen"],
            "deltaSincePrevious": project.get("deltaSincePrevious"),
            "zh": text[0],
            "en": text[1],
        }

    default_sorted = sorted(
        projects,
        key=lambda p: (-p["starsLatest"], -p["appearances"], p["key"]),
    )
    pages: List[Dict[str, Any]] = []
    total = len(default_sorted)
    for page_index in range(0, max(total, 1), PROJECT_PAGE_SIZE):
        chunk = default_sorted[page_index: page_index + PROJECT_PAGE_SIZE]
        pages.append({
            "schemaVersion": VIEWS_SCHEMA_VERSION,
            "page": len(pages) + 1,
            "pageSize": PROJECT_PAGE_SIZE,
            "total": total,
            "rows": [table_row(p) for p in chunk],
        })

    latest_date = manifest["lastDate"]
    day_latest = dailies[latest_date]
    change_latest = changes_by_date[latest_date]
    home_keys = [repo["key"] for repo in day_latest["repos"]]
    home_keys += [item["key"] for item in change_latest.get("newProjects", [])]
    home_keys += [item["key"] for item in change_latest.get("updatedProjects", [])]
    home = {
        "schemaVersion": VIEWS_SCHEMA_VERSION,
        "meta": meta,
        "trend": [
            [day["date"], day.get("starsTodayTotal", 0), day.get("count", 0)]
            for day in manifest.get("dates", [])[-30:]
        ],
        "day": {
            "date": latest_date,
            "source": day_latest["source"],
            "count": day_latest.get("count", len(day_latest["repos"])),
            "repos": day_latest["repos"],
        },
        "changes": change_latest,
        "intros": intros_for(home_keys),
    }

    project_pages = pages
    day_views: Dict[str, Dict[str, Any]] = {}
    for date in dates:
        day_doc = dailies[date]
        changes_doc = changes_by_date[date]
        keys = [repo["key"] for repo in day_doc["repos"]]
        keys += [item["key"] for item in changes_doc.get("newProjects", [])]
        keys += [item["key"] for item in changes_doc.get("updatedProjects", [])]
        day_views[date] = {
            "schemaVersion": VIEWS_SCHEMA_VERSION,
            "date": date,
            "dates": dates,
            "day": day_doc,
            "changes": changes_doc,
            "intros": intros_for(keys),
        }

    repo_views: Dict[str, Dict[str, Any]] = {}
    for project in projects:
        key = project["key"]
        entry = intros_projects.get(key) if isinstance(intros_projects.get(key), dict) else {}
        repo_views[key] = {
            "schemaVersion": VIEWS_SCHEMA_VERSION,
            "key": key,
            "totalProjects": len(projects),
            "project": project,
            "series": series_projects.get(key, []),
            "intro": {
                "zh": _intro_zh(intros_projects, key),
                "readme": entry.get("readme"),
                "generatedAt": entry.get("generatedAt"),
            },
        }

    return {
        "meta": meta,
        "home": home,
        "projects_index": {
            "schemaVersion": VIEWS_SCHEMA_VERSION,
            "total": len(projects),
            "rows": index_rows,
        },
        "projects_text": {
            "schemaVersion": VIEWS_SCHEMA_VERSION,
            "projects": project_text,
        },
        "project_pages": pages,
        "days": day_views,
        "repos": repo_views,
        "latest_date": latest_date,
    }


def view_documents(views: Dict[str, Any]) -> Dict[str, Any]:
    """Map each browser-facing view path to its exact JSON document."""
    docs: Dict[str, Any] = {}
    docs[f"{VIEWS_DIR}/meta.json"] = views["meta"]
    docs[f"{VIEWS_DIR}/home.json"] = views["home"]
    docs[f"{VIEWS_DIR}/projects-index.json"] = views["projects_index"]
    docs[f"{VIEWS_DIR}/projects-text.json"] = views["projects_text"]
    for page in views["project_pages"]:
        docs[f"{VIEWS_DIR}/projects/page-%03d.json" % int(page["page"])] = page
    for date, doc in sorted(views["days"].items()):
        docs[f"{VIEWS_DIR}/day/{date}.json"] = doc
    docs[f"{VIEWS_DIR}/day/latest.json"] = views["days"][views["latest_date"]]
    for key, doc in sorted(views["repos"].items()):
        docs[f"{VIEWS_DIR}/repo/{view_key_filename(key)}.json"] = doc
    return docs


def write_views(repo_root: Path, views: Dict[str, Any]) -> List[str]:
    """Write only changed view files. Return sorted relative paths that changed."""
    root = Path(repo_root)
    base = root / VIEWS_DIR
    changed: List[str] = []
    docs = view_documents(views)
    for rel, value in docs.items():
        if write_compact_json_if_changed(root / rel, value):
            changed.append(rel)
    # Remove stale generated files in the three managed subdirectories.
    managed = {
        "projects": {Path(rel).name for rel in docs if rel.startswith(f"{VIEWS_DIR}/projects/")},
        "day": {Path(rel).name for rel in docs if rel.startswith(f"{VIEWS_DIR}/day/")},
        "repo": {Path(rel).name for rel in docs if rel.startswith(f"{VIEWS_DIR}/repo/")},
    }
    patterns = {"projects": "page-*.json", "day": "*.json", "repo": "*.json"}
    for sub, names in managed.items():
        directory = base / sub
        if not directory.is_dir():
            continue
        for path in directory.glob(patterns[sub]):
            if path.name not in names:
                path.unlink()
                changed.append(f"{VIEWS_DIR}/{sub}/{path.name}")
    return sorted(changed)

def build_views(
    repo_root: Path,
    dailies: Optional[Dict[str, Dict[str, Any]]] = None,
    derived: Optional[Dict[str, Any]] = None,
    intros_doc: Optional[Dict[str, Any]] = None,
    *,
    write: bool = True,
) -> Tuple[Dict[str, Any], List[str]]:
    """Load inputs if needed, compute views and optionally write changed files."""
    from .aggregate import compute_derived, load_all_dailies

    root = Path(repo_root)
    if dailies is None:
        dailies = load_all_dailies(root)
    if derived is None:
        derived = compute_derived(dailies)
    if intros_doc is None:
        intros_doc = load_intro_registry(root)
    views = compute_views(dailies, derived, intros_doc)
    changed = write_views(root, views) if write else []
    return views, changed
