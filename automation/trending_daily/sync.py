"""Dual-machine synchronization: fetch → claim → direct/backfill → aggregate → publish."""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import platform
import socket
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .aggregate import compute_derived, load_all_dailies, write_derived
from .archive import ArchiveSource
from .direct import build_direct_selection, fetch_direct_repos
from .gitrepo import GitCommandError, GitError, GitRepo, is_rejection
from .intros import INTROS_REL, auto_fill_intros
from .publish import build_public_artifacts
from .sitegen import SITE_ROOT_PATHS
from .models import (
    SOURCE_DIRECT,
    build_daily_document,
    validate_daily_document,
)
from .util import (
    SCHEMA_VERSION,
    DataValidationError,
    ensure_utc,
    iso_utc,
    local_today,
    read_json,
    write_json_exclusive,
)

logger = logging.getLogger("trending_daily.sync")

DEFAULT_CONFIG: Dict[str, Any] = {
    "schemaVersion": 1,
    "timezone": "Asia/Shanghai",
    "timezoneOffsetMinutes": 480,
    "deviceId": "",
    "direct": {
        "url": "https://github.com/trending?since=daily",
        "timeoutSeconds": 30,
        "retries": 2,
        "retryDelaySeconds": 2,
        "userAgent": "Mozilla/5.0 GitHubTrendingDaily/1.0",
    },
    "archive": {
        "repository": "furkankoykiran/awesome-trending-repos",
        "url": "https://github.com/furkankoykiran/awesome-trending-repos.git",
        "branch": "main",
        "snapshotDir": ".data/snapshots",
        "cacheDir": ".cache/upstream/awesome-trending-repos",
        "maxSnapshotBytes": 5242880,
        "fetchTimeoutSeconds": 120,
    },
    "git": {"remote": "origin", "branch": "main"},
    "claims": {"prefix": "claims/", "leaseSeconds": 300, "pollIntervalSeconds": 3, "waitSeconds": 45},
    "local": {"lockStaleSeconds": 1800},
}


def _deep_merge(base: Dict[str, Any], update: Dict[str, Any]) -> Dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in update.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(repo_root: Path, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    config = copy.deepcopy(DEFAULT_CONFIG)
    path = Path(repo_root) / "automation" / "config.json"
    if path.is_file():
        try:
            file_config = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise DataValidationError(f"invalid config file {path}: {exc}") from exc
        if not isinstance(file_config, dict):
            raise DataValidationError("config.json must contain an object")
        config = _deep_merge(config, file_config)
    if overrides:
        config = _deep_merge(config, overrides)
    return config


def resolve_device(config: Dict[str, Any]) -> str:
    """Stable, non-identifying device label used in provenance and claims."""
    configured = str(config.get("deviceId") or "").strip()
    if configured:
        return configured
    system = platform.system().lower()
    prefix = {"darwin": "macos", "windows": "windows"}.get(system, system or "device")
    digest = hashlib.sha256(socket.gethostname().encode("utf-8")).hexdigest()[:8]
    return f"{prefix}-{digest}"


class AlreadyRunning(RuntimeError):
    pass


class LocalLock:
    """Cross-platform per-clone lock; the plugin additionally runs single-flight."""

    def __init__(self, repo_root: Path, stale_seconds: int):
        self.path = Path(repo_root) / ".state" / "sync.lock"
        self.stale_seconds = stale_seconds
        self.token = uuid.uuid4().hex

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except FileNotFoundError:
                    continue
                if age > self.stale_seconds:
                    try:
                        self.path.unlink()
                    except FileNotFoundError:
                        pass
                    continue
                raise AlreadyRunning(str(self.path))
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"pid": os.getpid(), "token": self.token, "createdAt": time.time()}, handle)
            return
        raise AlreadyRunning(str(self.path))

    def release(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("token") != self.token:
                return
            self.path.unlink()
        except (FileNotFoundError, ValueError, OSError):
            pass


def _base_result(trigger: str, device: str, now_dt: datetime) -> Dict[str, Any]:
    today = local_today(now_dt).isoformat()
    return {
        "ok": False,
        "status": "error",
        "message": "",
        "trigger": trigger,
        "device": device,
        "today": today,
        "startedAt": iso_utc(now_dt),
        "finishedAt": None,
        "durationMs": None,
        "directFetched": False,
        "directCount": 0,
        "backfilled": [],
        "backfilledCount": 0,
        "commits": [],
        "via": None,
        "totals": {},
        "errors": [],
        "warnings": [],
        "intros": {"enabled": False, "generated": 0, "remaining": 0},
    }


def _finalize(result: Dict[str, Any], started_monotonic: float) -> Dict[str, Any]:
    result["finishedAt"] = iso_utc()
    result["durationMs"] = int((time.monotonic() - started_monotonic) * 1000)
    return result


def _describe_exception(exc: BaseException) -> str:
    if isinstance(exc, GitCommandError):
        return str(exc)
    text = str(exc).strip()
    return text or exc.__class__.__name__


def _remote_ref(remote: str, branch: str) -> str:
    return f"refs/remotes/{remote}/{branch}"


def _align_local_before_sync(git: GitRepo, remote_sha: str, result: Dict[str, Any]) -> None:
    local_sha = git.rev_parse("HEAD")
    if not local_sha:
        raise GitError("local repository HEAD is missing")
    if local_sha == remote_sha:
        return
    if git.status_porcelain():
        raise GitError("working tree has uncommitted changes; refusing to overwrite them during automatic sync")
    if git.is_ancestor(local_sha, remote_sha):
        git.merge_fast_forward(_remote_ref(git.remote, git.branch))
        result["warnings"].append("本地 main 落后于远端，已快进到 origin/main")
        return
    raise GitError("local main has unpushed or diverged commits; resolve them manually before automatic sync")


def _fast_forward_to_remote(git: GitRepo) -> None:
    local_sha = git.rev_parse("HEAD")
    remote = _remote_ref(git.remote, git.branch)
    remote_sha = git.rev_parse(remote)
    if not remote_sha:
        raise GitError("origin/main is missing after fetch")
    if local_sha == remote_sha:
        return
    if local_sha and git.is_ancestor(local_sha, remote_sha) and not git.status_porcelain():
        git.merge_fast_forward(remote)
        return
    # The caller has verified a clean automation working tree; adopting the remote is the conflict rule.
    if git.status_porcelain():
        raise GitError("working tree changed while syncing; cannot adopt remote main")
    git.reset_hard(remote)


def _acquire_claim(
    git: GitRepo,
    config: Dict[str, Any],
    today: str,
    device: str,
    clock: Callable[[], datetime],
    daily_rel: str,
    result: Dict[str, Any],
    log: logging.Logger,
) -> Dict[str, Any]:
    """Try to atomically own today's claim branch; wait for a live peer if necessary."""
    claims = config["claims"]
    prefix = str(claims.get("prefix", "claims/"))
    lease_seconds = int(claims.get("leaseSeconds", 300))
    poll_seconds = float(claims.get("pollIntervalSeconds", 3))
    wait_seconds = float(claims.get("waitSeconds", 45))
    deadline = time.monotonic() + wait_seconds
    nonce = uuid.uuid4().hex
    holder: Optional[str] = None
    first = True
    while first or time.monotonic() < deadline:
        first = False
        # A peer may have published and deleted its claim between our poll and now.
        # Always re-check remote main before trying to create/claim the day branch.
        try:
            remote_sha = git.fetch_main()
            if git.file_at(remote_sha, daily_rel) is not None:
                _fast_forward_to_remote(git)
                log.info("远端 main 已有今日数据，直接快进并采用 date=%s", today)
                return {"state": "pulled", "holder": holder or "remote-main"}
        except GitError as exc:
            log.warning("检查远端 main 失败，稍后重试：%s", _describe_exception(exc))
            if time.monotonic() >= deadline:
                break
            time.sleep(min(poll_seconds, 1.0))
            continue
        base_sha = git.rev_parse("HEAD")
        if not base_sha:
            raise GitError("cannot create claim without a base commit")
        now_dt = clock()
        epoch = int(now_dt.timestamp())
        payload = {
            "date": today,
            "device": device,
            "nonce": nonce,
            "createdEpoch": epoch,
            "createdAt": iso_utc(now_dt),
            "expiresEpoch": epoch + lease_seconds,
            "expiresAt": iso_utc(now_dt + timedelta(seconds=lease_seconds)),
        }
        claim_sha = git.make_claim_commit(base_sha, today, payload)
        pushed = git.push_claim(claim_sha, today, prefix)
        if pushed.returncode == 0:
            log.info("认领成功 date=%s claim=%s", today, claim_sha[:12])
            return {"state": "acquired", "sha": claim_sha, "payload": payload}

        # The branch may have been created by a peer between ls-remote and push.
        try:
            oid, info = git.read_claim(today, prefix)
        except GitError:
            oid, info = None, None
        if oid is None:
            if pushed.returncode != 0 and not is_rejection(pushed):
                # Network error: surface it rather than spinning forever.
                raise GitError(f"claim push failed: {(pushed.stderr or pushed.stdout).strip()}")
            if time.monotonic() < deadline:
                time.sleep(min(poll_seconds, 0.5))
                continue
            break
        info = info or {}
        if info.get("nonce") == nonce and info.get("device") == device:
            log.info("认领已存在且属于本机 date=%s claim=%s", today, oid[:12])
            return {"state": "acquired", "sha": oid, "payload": payload}
        holder = str(info.get("device") or "unknown")
        try:
            expires_epoch = int(info.get("expiresEpoch", "0"))
        except (TypeError, ValueError):
            expires_epoch = 0
        if expires_epoch > 0 and epoch >= expires_epoch:
            log.warning("发现过期认领，尝试原子接管 date=%s old_claim=%s", today, oid[:12])
            takeover = git.push_claim(claim_sha, today, prefix, expected_old=oid)
            if takeover.returncode == 0:
                log.info("接管认领成功 date=%s claim=%s", today, claim_sha[:12])
                return {"state": "acquired", "sha": claim_sha, "payload": payload}
            time.sleep(min(poll_seconds, 0.2))
            continue

        # A live peer holds the claim. Poll main for its published result.
        if time.monotonic() >= deadline:
            break
        time.sleep(poll_seconds)
        try:
            remote_sha = git.fetch_main()
        except GitError as exc:
            log.warning("等待对端时拉取 main 失败，稍后重试：%s", _describe_exception(exc))
            continue
        if git.file_at(remote_sha, daily_rel) is not None:
            _fast_forward_to_remote(git)
            log.info("对端已发布今日数据，本机快进并采用 date=%s", today)
            return {"state": "pulled", "holder": holder}

    return {"state": "waiting", "holder": holder}


def _release_claim(git: GitRepo, config: Dict[str, Any], today: str, expected_oid: str, log: logging.Logger) -> None:
    prefix = str(config["claims"].get("prefix", "claims/"))
    try:
        removed = git.delete_claim(today, prefix, expected_oid)
        if removed.returncode != 0:
            log.warning("清理认领分支失败（租约到期后可被接管）：%s", (removed.stderr or removed.stdout).strip())
    except Exception as exc:  # cleanup is best effort; main is already authoritative
        log.warning("清理认领分支异常：%s", _describe_exception(exc))


def _auto_enrich_intros(repo_root: Path, projects: List[Dict[str, Any]], result: Dict[str, Any], log: logging.Logger) -> bool:
    """Optionally fill missing Chinese intros (local-only config); never blocks the sync."""
    try:
        summary = auto_fill_intros(repo_root, projects or [], logger=log)
    except Exception as exc:
        message = _describe_exception(exc)
        result["warnings"].append("自动补全中文介绍失败（不影响榜单同步）：" + message)
        log.warning("自动补全中文介绍失败：%s", message)
        return False
    result["intros"] = {
        "enabled": bool(summary.get("enabled")),
        "generated": int(summary.get("generated") or 0),
        "remaining": int(summary.get("remaining") or 0),
        "attempted": int(summary.get("attempted") or 0),
    }
    if not summary.get("enabled"):
        reason = str(summary.get("disabledReason") or "config-disabled")
        result["intros"]["reason"] = reason
        remaining = int(summary.get("remaining") or 0)
        if remaining > 0:
            labels = {
                "config-missing": "未找到本机 .state/intro-config.json，且 DSH 模型桥不可用",
                "config-disabled": "本机 .state/intro-config.json 中 enabled 不为 true",
                "config-invalid": "本机 .state/intro-config.json 无法解析",
                "no-model-channel": "没有可用的 DSH 模型桥、主模型凭证或本地回退模型",
            }
            message = "自动补全中文介绍未启用（%s），仍有 %d 个项目缺中文介绍" % (
                labels.get(reason, reason),
                remaining,
            )
            result["warnings"].append(message)
            log.warning(message)
    failed = summary.get("failed") or []
    if failed:
        first = failed[0].get("error") if isinstance(failed[0], dict) else str(failed[0])
        result["warnings"].append("有 %d 个项目的中文介绍生成失败：%s" % (len(failed), first))
    return bool(summary.get("generated"))


def _publish_intro_enrichment(repo_root: Path, git: GitRepo, result: Dict[str, Any], log: logging.Logger) -> None:
    """After pulling a peer snapshot, fill missing intros and publish them as a separate data commit."""
    latest_path = repo_root / "data" / "projects" / "latest.json"
    if not latest_path.is_file():
        return
    try:
        latest = read_json(latest_path)
        projects = latest.get("projects") or []
    except Exception as exc:
        result["warnings"].append("读取工程表失败，跳过中文介绍补全：" + _describe_exception(exc))
        return
    if not _auto_enrich_intros(repo_root, projects, result, log):
        return
    new_commit = None
    try:
        commit_paths = [INTROS_REL]
        try:
            _, _, public_changed, _ = build_public_artifacts(repo_root, write=True)
            commit_paths.extend(public_changed)
        except Exception as exc:
            result["warnings"].append("中文介绍已生成，但刷新页面视图失败：" + _describe_exception(exc))
            log.warning("刷新页面视图失败：%s", _describe_exception(exc))
        commit_paths = sorted({rel for rel in commit_paths if (repo_root / rel).exists()})
        new_commit = git.commit_paths(commit_paths, "data: add Chinese introductions and refresh page views\n")
        if new_commit:
            result["commits"].append(new_commit)
        pushed = git.push_main()
        if pushed.returncode == 0:
            log.info("中文介绍已发布 commit=%s", (new_commit or "")[:12])
            return
        log.warning("中文介绍推送未成功，重新拉取远端判定：%s", (pushed.stderr or pushed.stdout).strip())
        remote_sha = git.fetch_main()
        if new_commit and not git.is_ancestor(new_commit, remote_sha):
            git.reset_hard(_remote_ref(git.remote, git.branch))
            result["commits"] = [item for item in result["commits"] if item != new_commit]
            result["warnings"].append("中文介绍提交与远端更新冲突，已回滚本次介绍文件，下次触发会重新补全")
        elif new_commit:
            log.info("远端已包含中文介绍提交 %s", new_commit[:12])
    except Exception as exc:
        message = _describe_exception(exc)
        result["warnings"].append("发布中文介绍失败（不影响榜单数据）：" + message)
        log.warning("发布中文介绍失败：%s", message)


def _publication_paths(repo_root: Path) -> List[str]:
    return [rel for rel in SITE_ROOT_PATHS if (repo_root / rel).exists()]


def _sync_once(
    repo_root: Path,
    git: GitRepo,
    config: Dict[str, Any],
    *,
    trigger: str,
    now: Optional[datetime],
    clock: Callable[[], datetime],
    direct_fetcher: Optional[Callable[[str, datetime], Tuple[List[Dict[str, Any]], str]]],
    archive_source: Optional[Any],
    result: Dict[str, Any],
    log: logging.Logger,
) -> Dict[str, Any]:
    remote = git.remote
    branch = git.branch
    today = result["today"]
    device = result["device"]
    daily_rel = f"data/daily/{today}.json"

    # 1. Always inspect the shared remote first.
    try:
        remote_sha = git.fetch_main()
        _align_local_before_sync(git, remote_sha, result)
    except Exception as exc:
        result["errors"].append({"stage": "git-fetch", "message": _describe_exception(exc)})
        result["status"] = "error"
        result["message"] = "无法同步远端 main；本次未抓取 GitHub Trending"
        return result

    # 2. Peer already published today: fast-forward and stop without touching upstream sites.
    if git.file_at(remote_sha, daily_rel) is not None:
        log.info("远端 main 已有今日数据 date=%s main=%s；本机快进拉取，不访问 GitHub Trending 或归档", today, remote_sha[:12])
        result.update(
            ok=True,
            status="pulled-existing",
            via="remote-main",
            message="远端 main 已有今日数据，已同步到本机；未访问 GitHub Trending 或历史归档",
        )
        try:
            manifest = read_json(repo_root / "data" / "manifest.json")
            result["totals"] = {
                "totalDays": manifest.get("totalDays"),
                "totalProjects": manifest.get("totalProjects"),
                "lastDate": manifest.get("lastDate"),
            }
        except Exception:
            pass
        _publish_intro_enrichment(repo_root, git, result, log)
        return result

    # 3. Compete fairly for today's collection claim.
    try:
        claim = _acquire_claim(git, config, today, device, clock, daily_rel, result, log)
    except Exception as exc:
        result["errors"].append({"stage": "claim", "message": _describe_exception(exc)})
        result["status"] = "error"
        result["message"] = "无法认领今日采集权"
        return result
    if claim["state"] == "pulled":
        result.update(
            ok=True,
            status="pulled-existing",
            via=f"claim-wait:{claim.get('holder', 'peer')}",
            message="另一台设备已完成今日采集，本机在等待期间拉取了结果；本机未访问 GitHub Trending",
        )
        return result
    if claim["state"] == "waiting":
        holder = claim.get("holder") or "另一台设备"
        log.info("今日采集权由 %s 持有且租约仍有效 date=%s；本次返回 waiting，不重复抓取", holder, today)
        result.update(
            ok=True,
            status="waiting",
            via=f"claim-held:{holder}",
            message=f"{holder} 正在采集今日数据，本次不重复抓取；下次触发会先检查远端结果",
        )
        return result

    owned_sha = claim["sha"]
    try:
        return _publish_new_data(
            repo_root,
            git,
            config,
            trigger=trigger,
            clock=clock,
            direct_fetcher=direct_fetcher,
            archive_source=archive_source,
            result=result,
            log=log,
        )
    finally:
        _release_claim(git, config, today, owned_sha, log)


def _publish_new_data(
    repo_root: Path,
    git: GitRepo,
    config: Dict[str, Any],
    *,
    trigger: str,
    clock: Callable[[], datetime],
    direct_fetcher: Optional[Callable[[str, datetime], Tuple[List[Dict[str, Any]], str]]],
    archive_source: Optional[Any],
    result: Dict[str, Any],
    log: logging.Logger,
) -> Dict[str, Any]:
    today = result["today"]
    device = result["device"]
    today_date = local_today(clock())
    daily_path = repo_root / "data" / "daily" / f"{today}.json"
    direct_ok = False

    # 4a. Today's fact comes only from live GitHub Trending.
    if daily_path.exists():
        try:
            existing = validate_daily_document(read_json(daily_path), expected_date=today)
            if existing["source"] != SOURCE_DIRECT:
                raise DataValidationError("local today's file is not a direct snapshot")
            direct_ok = True
            result["directCount"] = existing["count"]
            result["warnings"].append("本机已存在今日直采文件，未重复抓取")
        except Exception as exc:
            result["errors"].append({"stage": "direct-existing", "message": _describe_exception(exc)})
    else:
        try:
            fetcher = direct_fetcher or (lambda _day, _now: fetch_direct_repos(config))
            repos, fetched_at = fetcher(today, clock())
            archive_time = iso_utc(clock())
            doc = build_daily_document(
                date_str=today,
                source=SOURCE_DIRECT,
                repos=repos,
                fetched_at=fetched_at,
                archived_at=archive_time,
                collected_by=device,
                selection=build_direct_selection(config),
                provenance={"trigger": trigger, "device": device},
            )
            created = write_json_exclusive(daily_path, doc)
            if not created:
                raise DataValidationError("today's daily file appeared concurrently; immutable file was not overwritten")
            direct_ok = True
            result["directFetched"] = True
            result["directCount"] = doc["count"]
            log.info("今日直采成功 date=%s repos=%d", today, doc["count"])
        except Exception as exc:
            message = _describe_exception(exc)
            result["errors"].append({"stage": "direct", "message": message})
            log.error("今日直采失败：%s", message)

    # 4b. Strictly earlier missing dates are filled from the archive's latest snapshot.
    archive = archive_source or ArchiveSource(repo_root, config, log)
    try:
        archive.ensure()
        available = archive.available_dates()
        missing = [day for day in available if day < today and not (repo_root / "data" / "daily" / f"{day}.json").exists()]
        log.info("历史归档可用 %d 天，本次缺口 %d 天", len(available), len(missing))
        for day in missing:
            try:
                doc = archive.load_document(day, archived_at=iso_utc(clock()), collected_by=device)
                if write_json_exclusive(repo_root / "data" / "daily" / f"{day}.json", doc):
                    result["backfilled"].append(day)
                    log.info("回填历史 date=%s repos=%d archive=%s", day, doc["count"], doc.get("provenance", {}).get("archiveCommit", "")[:12])
            except Exception as exc:
                message = f"{day}: {_describe_exception(exc)}"
                result["warnings"].append(f"历史归档单日回填失败 {message}")
                log.warning("历史归档单日回填失败 %s", message)
        result["backfilledCount"] = len(result["backfilled"])
    except Exception as exc:
        message = _describe_exception(exc)
        result["warnings"].append(f"历史归档不可用，保留缺口待下次重试：{message}")
        log.warning("历史归档不可用：%s", message)

    # 5. Recompute everything from immutable facts; only changed files are rewritten.
    try:
        dailies = load_all_dailies(repo_root)
        derived = compute_derived(dailies)
        changed_files = write_derived(repo_root, derived)
        _, _, public_changed, _ = build_public_artifacts(repo_root, dailies=dailies, derived=derived, write=True)
        for rel in public_changed:
            if rel not in changed_files:
                changed_files.append(rel)
    except Exception as exc:
        result["errors"].append({"stage": "aggregate", "message": _describe_exception(exc)})
        result["status"] = "error"
        result["message"] = "日数据整合失败，未提交任何结果"
        return result

    manifest = derived["files"]["data/manifest.json"]
    aggregate = manifest["aggregate"]
    result["totals"] = {
        "totalDays": manifest["totalDays"],
        "totalProjects": manifest["totalProjects"],
        "totalObservations": manifest["totalObservations"],
        "lastDate": manifest["lastDate"],
        "latestListCount": aggregate["latestListCount"],
        "latestNewProjects": aggregate["latestNewProjects"],
        "latestUpdatedProjects": aggregate["latestUpdatedProjects"],
    }
    if not changed_files:
        result["status"] = "partial" if result["errors"] else "no-change"
        result["ok"] = direct_ok and not result["errors"]
        result["message"] = "日数据与派生表均无变化，未产生新版本" if not result["errors"] else "今日直采失败；历史与派生表无新增，未提交"
        return result

    # 6. Commit only data outputs and publish. Remote wins every push race.
    message_lines = [f"data: sync trending snapshots through {today}"]
    if result["backfilled"]:
        message_lines.append(f"- backfilled {len(result['backfilled'])} historical day(s) from awesome-trending-repos")
    if result["directFetched"]:
        message_lines.append(f"- direct GitHub Trending snapshot: {result['directCount']} repositories")
    commit_message = "\n".join(message_lines) + "\n"
    try:
        new_commit = git.commit_paths(_publication_paths(repo_root), commit_message)
    except Exception as exc:
        result["errors"].append({"stage": "commit", "message": _describe_exception(exc)})
        result["status"] = "error"
        result["message"] = "生成数据提交失败"
        return result
    if new_commit:
        result["commits"].append(new_commit)
    pushed = git.push_main()
    if pushed.returncode == 0:
        result["ok"] = direct_ok and not result["errors"]
        result["status"] = "published" if result["ok"] else "partial"
        parts = []
        if result["directFetched"]:
            parts.append(f"今日直采 {result['directCount']} 个项目")
        if result["backfilled"]:
            parts.append(f"补齐 {result['backfilledCount']} 天历史")
        parts.append(f"去重工程共 {manifest['totalProjects']} 个")
        if not result["ok"]:
            parts.append("今日直采未成功，已发布可用的历史数据")
        result["message"] = "，".join(parts)
        log.info("发布成功 commit=%s %s", (new_commit or "")[:12], result["message"])
        _publish_intro_enrichment(repo_root, git, result, log)
        return result

    # Push failed or lost a race. Inspect the authoritative remote.
    log.warning("推送 main 未成功，重新拉取远端判定：%s", (pushed.stderr or pushed.stdout).strip())
    try:
        remote_sha = git.fetch_main()
        if git.file_at(remote_sha, f"data/daily/{today}.json") is not None:
            git.reset_hard(_remote_ref(git.remote, git.branch))
            result.update(
                ok=True,
                status="pulled-after-conflict",
                via="push-conflict-remote-wins",
                message="推送时发现对端已经发布今日数据，已丢弃本机结果并采用远端版本",
            )
            result["commits"] = []
            result["directFetched"] = False
            _publish_intro_enrichment(repo_root, git, result, log)
            return result
        if not git.is_ancestor(new_commit or "HEAD", remote_sha):
            # Remote advanced in another file (e.g. a concurrent historical backfill). Retry from new base.
            git.reset_hard(_remote_ref(git.remote, git.branch))
            result["_retry_conflict"] = True
            return result
        # Our commit is actually present on remote although push reported failure.
        result["ok"] = direct_ok and not result["errors"]
        result["status"] = "published" if result["ok"] else "partial"
        result["message"] = "远端已包含本次提交（推送响应异常）"
        _publish_intro_enrichment(repo_root, git, result, log)
        return result
    except Exception as exc:
        # Leave no unpushed local commit blocking the next trigger; regenerate from facts next time.
        try:
            git.reset_hard(_remote_ref(git.remote, git.branch))
        except Exception:
            pass
        result["errors"].append({"stage": "push", "message": _describe_exception(exc)})
        result["status"] = "error"
        result["message"] = "推送失败且无法确认远端状态；本机已回滚到远端基线，下次触发重试"
        return result


def sync_repository(
    repo_root: Path,
    *,
    config: Optional[Dict[str, Any]] = None,
    trigger: str = "manual",
    now: Optional[datetime] = None,
    now_fn: Optional[Callable[[], datetime]] = None,
    direct_fetcher: Optional[Callable[[str, datetime], Tuple[List[Dict[str, Any]], str]]] = None,
    archive_source: Optional[Any] = None,
    logger_override: Optional[logging.Logger] = None,
) -> Dict[str, Any]:
    """Run one synchronization attempt. Safe to call repeatedly; never throws for normal failures."""
    root = Path(repo_root).resolve()
    log = logger_override or logger
    started_monotonic = time.monotonic()
    clock: Callable[[], datetime]
    if now_fn is not None:
        clock = lambda: ensure_utc(now_fn())
    elif now is not None:
        clock = lambda: ensure_utc(now)
    else:
        clock = lambda: datetime.now(tz=timezone.utc)
    started_dt = clock()
    try:
        cfg = copy.deepcopy(config) if config is not None else load_config(root)
    except Exception as exc:
        result = _base_result(trigger, "unknown", started_dt)
        result["errors"].append({"stage": "config", "message": _describe_exception(exc)})
        result["message"] = "配置无效"
        return _finalize(result, started_monotonic)
    device = resolve_device(cfg)
    result = _base_result(trigger, device, started_dt)
    lock = LocalLock(root, int(cfg["local"].get("lockStaleSeconds", 1800)))
    try:
        lock.acquire()
    except AlreadyRunning:
        result.update(ok=True, status="already-running", message="本机已有同步任务在执行，本次合并跳过")
        return _finalize(result, started_monotonic)

    try:
        git = GitRepo(root, remote=cfg["git"].get("remote", "origin"), branch=cfg["git"].get("branch", "main"))
        for attempt in range(2):
            outcome = _sync_once(
                root,
                git,
                cfg,
                trigger=trigger,
                now=now,
                clock=clock,
                direct_fetcher=direct_fetcher,
                archive_source=archive_source,
                result=result,
                log=log,
            )
            if not outcome.pop("_retry_conflict", False):
                return _finalize(outcome, started_monotonic)
            if attempt == 1:
                outcome["ok"] = False
                outcome["status"] = "error"
                outcome["message"] = "推送冲突重试后仍未成功"
                outcome["errors"].append({"stage": "push-conflict", "message": "remote advanced twice while publishing"})
                return _finalize(outcome, started_monotonic)
            log.warning("远端在发布期间前进了其他提交，基于最新 main 重试一次")
            result["commits"] = []
            result["backfilled"] = []
            result["backfilledCount"] = 0
            result["directFetched"] = False
            result["directCount"] = 0
        result["status"] = "error"
        return _finalize(result, started_monotonic)
    except Exception as exc:  # last-resort containment for background automation
        result["errors"].append({"stage": "unexpected", "message": _describe_exception(exc)})
        result["status"] = "error"
        result["message"] = "同步过程中出现未预期错误，详见日志"
        log.exception("unexpected sync error")
        return _finalize(result, started_monotonic)
    finally:
        lock.release()
