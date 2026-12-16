"""Read historical final snapshots from furkankoykiran/awesome-trending-repos."""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import SOURCE_ARCHIVE, build_daily_document, normalize_repo
from .util import DataValidationError, parse_date, parse_datetime


class ArchiveError(RuntimeError):
    """The historical archive could not be cloned, refreshed or read."""


def _git(args: List[str], *, cwd: Optional[Path] = None, timeout: float = 120) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat"})
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


class ArchiveSource:
    """A shallow local mirror of the upstream archive (cached outside Git)."""

    def __init__(self, repo_root: Path, config: Dict[str, Any], logger: Optional[logging.Logger] = None):
        self.repo_root = Path(repo_root)
        self.config = config
        self.archive_cfg = config["archive"]
        self.logger = logger or logging.getLogger("trending_daily.archive")
        self.mirror = (self.repo_root / self.archive_cfg["cacheDir"]).resolve()
        self._commit: Optional[str] = None

    def ensure(self) -> str:
        """Clone or refresh the mirror, returning its commit SHA."""
        branch = self.archive_cfg.get("branch", "main")
        url = self.archive_cfg["url"]
        timeout = float(self.archive_cfg.get("fetchTimeoutSeconds", 120))
        if not (self.mirror / ".git").exists():
            if self.mirror.exists():
                # Only our disposable cache directory may be replaced here.
                import shutil

                shutil.rmtree(self.mirror)
            self.mirror.parent.mkdir(parents=True, exist_ok=True)
            result = _git(
                ["clone", "--quiet", "--depth", "1", "--single-branch", "--branch", branch, url, str(self.mirror)],
                timeout=timeout,
            )
            if result.returncode != 0:
                raise ArchiveError(f"archive clone failed: {result.stderr.strip() or result.stdout.strip()}")
        else:
            try:
                fetched = _git(
                    ["-C", str(self.mirror), "fetch", "--quiet", "--depth", "1", "origin", branch],
                    timeout=timeout,
                )
            except subprocess.TimeoutExpired as exc:
                raise ArchiveError(f"archive fetch timed out after {timeout}s") from exc
            if fetched.returncode != 0:
                # Reuse a previously verified mirror if GitHub is temporarily unavailable.
                previous = _git(["-C", str(self.mirror), "rev-parse", "HEAD"], timeout=15)
                if previous.returncode == 0:
                    self._commit = previous.stdout.strip()
                    self.logger.warning("archive refresh failed, using cached commit %s: %s", self._commit[:12], fetched.stderr.strip())
                    return self._commit
                raise ArchiveError(f"archive fetch failed: {fetched.stderr.strip()}")
            reset = _git(["-C", str(self.mirror), "reset", "--quiet", "--hard", "FETCH_HEAD"], timeout=30)
            if reset.returncode != 0:
                raise ArchiveError(f"archive cache reset failed: {reset.stderr.strip()}")
        commit = _git(["-C", str(self.mirror), "rev-parse", "HEAD"], timeout=15)
        if commit.returncode != 0 or not commit.stdout.strip():
            raise ArchiveError("unable to resolve archive commit")
        self._commit = commit.stdout.strip()
        return self._commit

    @property
    def commit(self) -> Optional[str]:
        return self._commit

    @property
    def snapshots_dir(self) -> Path:
        return self.mirror / self.archive_cfg.get("snapshotDir", ".data/snapshots")

    def available_dates(self) -> List[str]:
        directory = self.snapshots_dir
        if not directory.is_dir():
            raise ArchiveError(f"archive snapshot directory not found: {directory}")
        dates: List[str] = []
        for path in directory.iterdir():
            if not path.is_file() or path.suffix != ".json":
                continue
            try:
                parse_date(path.stem)
            except DataValidationError:
                continue
            dates.append(path.stem)
        dates.sort()
        if not dates:
            raise ArchiveError("archive contains no dated snapshots")
        return dates

    def load_document(self, date_str: str, *, archived_at: str, collected_by: str) -> Dict[str, Any]:
        if self._commit is None:
            self.ensure()
        parse_date(date_str)
        path = self.snapshots_dir / f"{date_str}.json"
        if not path.is_file():
            raise ArchiveError(f"archive snapshot {date_str} is missing")
        max_bytes = int(self.archive_cfg.get("maxSnapshotBytes", 5 * 1024 * 1024))
        if path.stat().st_size > max_bytes:
            raise ArchiveError(f"archive snapshot {date_str} exceeds {max_bytes} bytes")
        import json

        try:
            raw_repos = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ArchiveError(f"cannot read archive snapshot {date_str}: {exc}") from exc
        if not isinstance(raw_repos, list) or not raw_repos:
            raise ArchiveError(f"archive snapshot {date_str} is not a non-empty list")
        repos = [normalize_repo(raw, index, SOURCE_ARCHIVE) for index, raw in enumerate(raw_repos, start=1)]
        fetched_values = [parse_datetime(repo["fetchedAt"]) for repo in repos]
        fetched_index = max(range(len(fetched_values)), key=lambda i: fetched_values[i])
        raw_fetched = repos[fetched_index]["fetchedAt"]
        snapshot_rel = f"{self.archive_cfg.get('snapshotDir', '.data/snapshots').strip('/')}/{date_str}.json"
        return build_daily_document(
            date_str=date_str,
            source=SOURCE_ARCHIVE,
            repos=repos,
            fetched_at=raw_fetched,
            archived_at=archived_at,
            collected_by=collected_by,
            selection={
                "policy": "archive-final-snapshot",
                "reason": "historical-backfill",
                "note": "仅补齐严格早于采集日的缺失日期；已入库日期永不覆盖。",
            },
            provenance={
                "archiveRepository": self.archive_cfg.get("repository"),
                "archiveCommit": self._commit,
                "archivePath": snapshot_rel,
            },
        )

