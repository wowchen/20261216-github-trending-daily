"""Orchestrates deterministic public artifacts: page views + static pages/feeds/exports."""
from __future__ import annotations
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .aggregate import compute_derived, load_all_dailies
from .intros import load_intro_registry
from .sitegen import compute_site_artifacts, site_base_url, write_site_artifacts
from .views import compute_views, write_views


def build_public_artifacts(
    repo_root: Path,
    *,
    dailies: Optional[Dict[str, Dict[str, Any]]] = None,
    derived: Optional[Dict[str, Any]] = None,
    intros_doc: Optional[Dict[str, Any]] = None,
    write: bool = True,
) -> Tuple[Dict[str, Any], Dict[str, str], List[str], Dict[str, Any]]:
    root = Path(repo_root)
    if dailies is None:
        dailies = load_all_dailies(root)
    if derived is None:
        derived = compute_derived(dailies)
    if intros_doc is None:
        intros_doc = load_intro_registry(root)
    views = compute_views(dailies, derived, intros_doc)
    artifacts = compute_site_artifacts(views, dailies, site_base_url(root))
    changed: List[str] = []
    if write:
        changed = write_views(root, views)
        changed = sorted(set(changed) | set(write_site_artifacts(root, artifacts)))
    return views, artifacts, changed, derived
