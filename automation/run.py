#!/usr/bin/env python3
"""Command line entry for GitHub Trending Daily (Python 3.9+, stdlib only)."""
from __future__ import annotations

import argparse
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from trending_daily import __version__  # noqa: E402
from trending_daily.aggregate import compute_derived, load_all_dailies, rebuild  # noqa: E402
from trending_daily.publish import build_public_artifacts  # noqa: E402
from trending_daily.intros import (  # noqa: E402
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    INTROS_REL,
    dsh_llm_bridge_settings,
    generate_intros,
    load_intro_registry,
    missing_project_keys,
    validate_intro_registry,
)
from trending_daily.sync import load_config, sync_repository  # noqa: E402
from trending_daily.util import DataValidationError, compact_json, iso_utc, local_today, read_json  # noqa: E402
from trending_daily.views import view_documents  # noqa: E402


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _setup_logging(repo_root: Path, quiet: bool = False) -> logging.Logger:
    log_dir = repo_root / ".logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("trending_daily")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(logging.WARNING if quiet else logging.INFO)
    stderr_handler.setFormatter(formatter)
    logger.addHandler(stderr_handler)
    file_handler = logging.FileHandler(log_dir / "automation.log", encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    return logger


def _emit(payload: Any, as_json: bool, human: str) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(human)


def cmd_sync(args: argparse.Namespace, repo: Path) -> int:
    logger = _setup_logging(repo, quiet=args.quiet)
    try:
        config = load_config(repo)
    except DataValidationError as exc:
        payload = {"ok": False, "status": "error", "message": str(exc), "errors": [{"stage": "config", "message": str(exc)}]}
        _emit(payload, args.json, f"配置错误：{exc}")
        return 1
    result = sync_repository(repo, config=config, trigger=args.trigger, logger_override=logger)
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        icon = "OK" if result.get("ok") else "FAILED"
        print(f"[{icon}] {result.get('status')}: {result.get('message')}")
        totals = result.get("totals") or {}
        if totals:
            print(f"覆盖 {totals.get('totalDays', '?')} 天 · 去重工程 {totals.get('totalProjects', '?')} 个 · 最新日期 {totals.get('lastDate', '?')}")
        for warning in result.get("warnings", []):
            print(f"提示：{warning}", file=sys.stderr)
        for error in result.get("errors", []):
            print(f"错误：{error.get('stage')}: {error.get('message')}", file=sys.stderr)
    return 0 if result.get("ok") else 1


def cmd_aggregate(args: argparse.Namespace, repo: Path) -> int:
    try:
        derived, changed = rebuild(repo)
        _, _, public_changed, _ = build_public_artifacts(repo, derived=derived, write=True)
        changed = sorted(set(changed) | set(public_changed))
    except Exception as exc:
        _emit({"ok": False, "error": str(exc)}, args.json, f"重建失败：{exc}")
        return 1
    files = derived["files"]
    manifest = files["data/manifest.json"]
    payload = {
        "ok": True,
        "changedFiles": len(changed),
        "fingerprint": derived["fingerprint"],
        "totalDays": manifest["totalDays"],
        "totalProjects": manifest["totalProjects"],
        "totalObservations": manifest["totalObservations"],
        "viewsAndSiteChanged": len(public_changed),
    }
    _emit(
        payload,
        args.json,
        f"整合完成：{manifest['totalDays']} 天 · {manifest['totalObservations']} 条上榜观测 · {manifest['totalProjects']} 个去重工程 · 重写 {len(changed)} 个派生/视图/静态文件",
    )
    return 0


def cmd_verify(args: argparse.Namespace, repo: Path) -> int:
    errors: List[str] = []
    missing_dates: List[str] = []
    try:
        dailies = load_all_dailies(repo)
        derived = compute_derived(dailies)
        dates = derived["dates"]
        expected_dates = set(dates)
        start = datetime.fromisoformat(dates[0]).date().toordinal()
        end = datetime.fromisoformat(dates[-1]).date().toordinal()
        for ordinal in range(start, end + 1):
            day = datetime.fromordinal(ordinal).date().isoformat()
            if day not in expected_dates:
                missing_dates.append(day)
        if missing_dates:
            errors.append(f"日历日期缺口（{len(missing_dates)} 天）：{', '.join(missing_dates[:10])}")
        checked = 0
        for relative, expected in derived["files"].items():
            path = repo / relative
            checked += 1
            if not path.is_file():
                errors.append(f"缺少派生文件：{relative}")
                continue
            try:
                actual = json.loads(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                errors.append(f"{relative} 不是有效 JSON：{exc}")
                continue
            if actual != expected:
                errors.append(f"派生文件与全量重算不一致：{relative}")
        changes_dir = repo / "data" / "projects" / "changes"
        if changes_dir.is_dir():
            expected_names = {Path(name).name for name in derived["files"] if name.startswith("data/projects/changes/")}
            for path in changes_dir.glob("*.json"):
                if path.name not in expected_names:
                    errors.append(f"存在多余的变更文件：{path.name}")
        manifest = derived["files"]["data/manifest.json"]
        latest_projects = derived["files"]["data/projects/latest.json"]["projects"]
        intro_doc = None
        missing_intros: List[str] = []
        intro_path = repo / INTROS_REL
        try:
            if not intro_path.is_file():
                errors.append("缺少中文介绍文件：" + INTROS_REL)
            else:
                intro_doc = load_intro_registry(repo)
                intro_problems = validate_intro_registry(intro_doc)
                errors.extend("中文介绍格式错误：" + item for item in intro_problems[:20])
                missing_intros = missing_project_keys(intro_doc, latest_projects)
                if missing_intros:
                    errors.append("缺少中文介绍的工程（%d 个）：%s" % (len(missing_intros), ", ".join(missing_intros[:10])))
        except Exception as exc:
            errors.append("无法校验中文介绍：" + str(exc))
        views_checked = 0
        site_checked = 0
        try:
            views, site_artifacts, _, _ = build_public_artifacts(
                repo, dailies=dailies, derived=derived, intros_doc=intro_doc or {"projects": {}}, write=False
            )
            for relative, expected_doc in view_documents(views).items():
                views_checked += 1
                path = repo / relative
                expected_text = compact_json(expected_doc)
                if not path.is_file():
                    errors.append("缺少页面视图：" + relative)
                    continue
                try:
                    actual_text = path.read_text(encoding="utf-8")
                except Exception as exc:
                    errors.append(f"{relative} 无法读取：{exc}")
                    continue
                if actual_text != expected_text:
                    errors.append("页面视图与全量重算不一致：" + relative)
            for relative, expected_text in site_artifacts.items():
                site_checked += 1
                path = repo / relative
                if not path.is_file():
                    errors.append("缺少静态页面/导出文件：" + relative)
                    continue
                try:
                    actual_text = path.read_text(encoding="utf-8")
                except Exception as exc:
                    errors.append(f"{relative} 无法读取：{exc}")
                    continue
                if actual_text != expected_text:
                    errors.append("静态页面/导出文件与重算不一致：" + relative)
        except Exception as exc:
            errors.append("无法校验页面视图/静态页面：" + str(exc))
        payload = {
            "ok": not errors,
            "dailyFiles": len(dailies),
            "totalProjects": manifest["totalProjects"],
            "totalObservations": manifest["totalObservations"],
            "derivedFilesChecked": checked,
            "viewsChecked": views_checked,
            "siteFilesChecked": site_checked,
            "introsTotal": len((intro_doc or {}).get("projects") or {}),
            "introsMissing": missing_intros[:50],
            "missingCalendarDates": missing_dates,
            "errors": errors,
            "fingerprint": derived["fingerprint"],
        }
        human = (
            f"验证通过：{len(dailies)} 个日文件 · {manifest['totalProjects']} 个去重工程 · {checked} 个派生文件、{views_checked} 个页面视图、{site_checked} 个静态页面/导出文件与重算一致 · {len((intro_doc or {}).get('projects') or {})} 条中文介绍"
            if not errors
            else "验证失败：\n" + "\n".join(f"- {error}" for error in errors)
        )
    except Exception as exc:
        payload = {"ok": False, "errors": [str(exc)]}
        human = f"验证失败：{exc}"
    _emit(payload, args.json, human)
    return 0 if payload["ok"] else 1


def _load_local_intro_config(repo: Path) -> Dict[str, Any]:
    path = repo / ".state" / "intro-config.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _resolve_intro_cli_settings(args: argparse.Namespace, repo: Path) -> Dict[str, Any]:
    settings = dict(_load_local_intro_config(repo))
    explicit_endpoint = bool(
        getattr(args, "base_url", None)
        or os.environ.get("INTRO_BASE_URL")
        or getattr(args, "model", None)
        or os.environ.get("INTRO_MODEL")
    )
    bridge = None if explicit_endpoint else dsh_llm_bridge_settings(repo)
    if bridge is not None:
        # While DSH is running, translate with the model the user currently has selected.
        settings.update(bridge)
        api_key_file = getattr(args, "api_key_file", None)
        if api_key_file:
            settings["apiKey"] = Path(api_key_file).expanduser().read_text(encoding="utf-8").strip()
        github_token_env = getattr(args, "github_token_env", None) or "GITHUB_TOKEN"
        settings["githubToken"] = os.environ.get(github_token_env) or os.environ.get("GH_TOKEN") or settings.get("githubToken") or ""
        return settings
    settings["baseUrl"] = getattr(args, "base_url", None) or os.environ.get("INTRO_BASE_URL") or settings.get("baseUrl") or DEFAULT_BASE_URL
    settings["model"] = getattr(args, "model", None) or os.environ.get("INTRO_MODEL") or settings.get("model") or DEFAULT_MODEL
    api_key = ""
    api_key_file = getattr(args, "api_key_file", None)
    if api_key_file:
        api_key = Path(api_key_file).expanduser().read_text(encoding="utf-8").strip()
    env_name = getattr(args, "api_key_env", None) or settings.get("apiKeyEnv") or "INTRO_API_KEY"
    if not api_key:
        api_key = os.environ.get(env_name) or os.environ.get("INTRO_API_KEY") or ""
    if not api_key:
        api_key = str(settings.get("apiKey") or "")
    if api_key:
        settings["apiKey"] = api_key
    settings["apiKeyEnv"] = env_name
    github_token_env = getattr(args, "github_token_env", None) or "GITHUB_TOKEN"
    settings["githubToken"] = os.environ.get(github_token_env) or os.environ.get("GH_TOKEN") or settings.get("githubToken") or ""
    return settings


def cmd_intros(args: argparse.Namespace, repo: Path) -> int:
    logger = _setup_logging(repo, quiet=args.quiet)
    try:
        settings = _resolve_intro_cli_settings(args, repo)
        keys = [item.strip() for item in (args.keys or "").split(",") if item.strip()] or None
        workers = int(args.workers or settings.get("workers") or 4)
        summary = generate_intros(
            repo,
            settings=settings,
            workers=workers,
            limit=args.limit,
            refresh=bool(args.refresh),
            refresh_stale=bool(getattr(args, "refresh_stale", False)),
            max_age_days=args.max_age_days,
            keys=keys,
            logger=logger,
        )
    except Exception as exc:
        payload = {"ok": False, "error": str(exc), "generated": 0, "failed": []}
        _emit(payload, args.json, "中文介绍生成失败：" + str(exc))
        return 1
    payload = {
        "ok": bool(summary.get("ok")),
        "requested": summary.get("requested", 0),
        "generated": summary.get("generated", 0),
        "failed": summary.get("failed", []),
        "remaining": summary.get("remaining", 0),
        "total": summary.get("total", 0),
    }
    human = "中文介绍：新生成 %d 条，失败 %d 条，仍缺 %d 条，登记总数 %d 条" % (
        payload["generated"], len(payload["failed"]), payload["remaining"], payload["total"]
    )
    if payload["failed"]:
        human += "\n" + "\n".join("- %s: %s" % (item.get("key"), item.get("error")) for item in payload["failed"][:10])
    _emit(payload, args.json, human)
    return 0 if payload["ok"] else 1


def cmd_status(args: argparse.Namespace, repo: Path) -> int:
    payload: Dict[str, Any] = {"ok": True, "today": local_today().isoformat(), "repo": str(repo)}
    try:
        manifest_path = repo / "data" / "manifest.json"
        if manifest_path.is_file():
            manifest = read_json(manifest_path)
            payload["data"] = {
                "firstDate": manifest.get("firstDate"),
                "lastDate": manifest.get("lastDate"),
                "totalDays": manifest.get("totalDays"),
                "totalProjects": manifest.get("totalProjects"),
                "totalObservations": manifest.get("totalObservations"),
                "aggregate": manifest.get("aggregate"),
                "sourceCounts": manifest.get("sourceCounts"),
            }
        plugin_status = repo / ".state" / "plugin-status.json"
        if plugin_status.is_file():
            payload["plugin"] = read_json(plugin_status)
    except Exception as exc:
        payload["ok"] = False
        payload["error"] = str(exc)
    data = payload.get("data") or {}
    lines = []
    if data:
        lines.append(
            f"数据：{data.get('firstDate')} → {data.get('lastDate')} · {data.get('totalDays')} 天 · {data.get('totalProjects')} 个去重工程 · {data.get('totalObservations')} 条观测"
        )
    else:
        lines.append("尚未生成数据")
    plugin = payload.get("plugin")
    if plugin:
        last = plugin.get("lastRun") or {}
        lines.append(
            f"DSH 插件：running={plugin.get('running')} · 上次触发 {last.get('trigger')} · 状态 {(last.get('result') or {}).get('status') or last.get('error')}"
        )
    else:
        lines.append("DSH 插件：尚无运行状态记录")
    _emit(payload, args.json, "\n".join(lines))
    return 0 if payload["ok"] else 1


def cmd_doctor(args: argparse.Namespace, repo: Path) -> int:
    checks: List[Dict[str, Any]] = []
    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
    check("python>=3.9", sys.version_info >= (3, 9), f"{platform.python_implementation()} {platform.python_version()} @ {sys.executable}")
    check("git", shutil.which("git") is not None, shutil.which("git") or "git not found on PATH")
    check("repository", (repo / ".git").exists(), str(repo))
    try:
        cfg = load_config(repo)
        check("config", True, f"trigger=DSH lifecycle; timezone={cfg.get('timezone')}; archive={cfg['archive'].get('repository')}")
    except Exception as exc:
        check("config", False, str(exc))
    remote_ok = False
    remote_detail = "origin not configured"
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "remote", "get-url", "origin"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        remote_ok = proc.returncode == 0 and bool(proc.stdout.strip())
        url = proc.stdout.strip()
        remote_detail = ("origin → " + url) if remote_ok else "origin not configured"
    except Exception as exc:
        remote_detail = str(exc)
    check("git-remote", remote_ok, remote_detail)
    check("runner", (repo / "automation" / "run.py").is_file(), str(repo / "automation" / "run.py"))
    check("plugin", (repo / "plugin" / "index.js").is_file() and (repo / "plugin" / "client.js").is_file(), str(repo / "plugin"))
    check("site", (repo / "index.html").is_file() and (repo / "assets" / "app.js").is_file(), str(repo / "index.html"))
    try:
        intro_doc = load_intro_registry(repo)
        intro_problems = validate_intro_registry(intro_doc)
        latest_path = repo / "data" / "projects" / "latest.json"
        latest_projects = read_json(latest_path).get("projects", []) if latest_path.is_file() else []
        intro_missing = missing_project_keys(intro_doc, latest_projects)
        intro_ok = (repo / INTROS_REL).is_file() and not intro_problems and not intro_missing
        intro_detail = "%d 条中文介绍，缺失 %d 条" % (len(intro_doc.get("projects") or {}), len(intro_missing))
        if intro_problems:
            intro_detail += "；问题：" + "; ".join(intro_problems[:3])
    except Exception as exc:
        intro_ok = False
        intro_detail = str(exc)
    check("intros", intro_ok, intro_detail)
    views_ok = all((repo / rel).is_file() for rel in ("data/views/home.json", "sitemap.xml", "feed.xml", "feed.json", "exports/projects.csv")) and (repo / "p").is_dir() and (repo / "d").is_dir()
    project_pages = sum(1 for _ in (repo / "p").glob("*/*/index.html")) if (repo / "p").is_dir() else 0
    day_pages = sum(1 for _ in (repo / "d").glob("*/index.html")) if (repo / "d").is_dir() else 0
    check("views", views_ok, f"页面视图 + {project_pages} 个项目静态页 + {day_pages} 个日期静态页 + 导出")
    ok = all(item["ok"] for item in checks)
    payload = {"ok": ok, "version": __version__, "platform": platform.platform(), "repo": str(repo), "checks": checks}
    lines = [("全部通过" if ok else "存在问题") + "："] + [
        f"  [{'OK' if item['ok'] else '!!'}] {item['name']}: {item['detail']}" for item in checks
    ]
    _emit(payload, args.json, "\n".join(lines))
    return 0 if ok else 1


def main(argv: Optional[List[str]] = None) -> int:
    _utf8_stdio()
    default_repo = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(prog="run.py", description="GitHub 每日热榜 · 双机自动采集与整合")
    parser.add_argument("command", nargs="?", default="sync", choices=["sync", "aggregate", "verify", "status", "doctor", "intros"])
    parser.add_argument("--repo", default=str(default_repo), help="工程根目录（默认自动定位）")
    parser.add_argument("--trigger", default="manual", help="触发来源：startup / system-wake / window-active / manual …")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--quiet", action="store_true", help="stderr 仅输出警告与错误")
    parser.add_argument("--limit", type=int, default=None, help="intros：本次最多生成多少条")
    parser.add_argument("--refresh", action="store_true", help="intros：重新生成已有中文介绍")
    parser.add_argument("--refresh-stale", action="store_true", help="intros：刷新描述已变化或超龄的中文介绍")
    parser.add_argument("--max-age-days", type=int, default=None, help="intros：与 --refresh-stale 配合的年龄阈值（默认 90 天）")
    parser.add_argument("--workers", type=int, default=None, help="intros：并发请求数")
    parser.add_argument("--keys", default="", help="intros：只处理逗号分隔的 owner/name 列表")
    parser.add_argument("--base-url", default=None, help="intros：OpenAI 兼容接口地址")
    parser.add_argument("--model", default=None, help="intros：模型名称")
    parser.add_argument("--api-key-env", default=None, help="intros：保存模型密钥的环境变量名")
    parser.add_argument("--api-key-file", default=None, help="intros：从文件读取模型密钥（不写入仓库）")
    parser.add_argument("--github-token-env", default=None, help="intros：读取 GitHub Token 的环境变量名")
    args = parser.parse_args(argv)
    repo = Path(args.repo).expanduser().resolve()
    if args.command == "sync":
        return cmd_sync(args, repo)
    if args.command == "aggregate":
        return cmd_aggregate(args, repo)
    if args.command == "verify":
        return cmd_verify(args, repo)
    if args.command == "status":
        return cmd_status(args, repo)
    if args.command == "doctor":
        return cmd_doctor(args, repo)
    if args.command == "intros":
        return cmd_intros(args, repo)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
