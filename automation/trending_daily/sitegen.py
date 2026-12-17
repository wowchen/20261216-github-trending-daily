"""Static pre-rendered pages, feeds, sitemap and exports generated from facts + views.

No server, template engine or third-party package is used.  Every output is a
pure deterministic function of immutable daily snapshots, derived aggregate
tables and the intro registry, so verify can compare files byte-for-byte.
"""
from __future__ import annotations

import csv
import html
import io
import json
import re
import shutil
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

from .util import compact_json, read_json, write_text_if_changed

DEFAULT_SITE_BASE = "https://wowchen.github.io/20261216-github-trending-daily"
SITE_ROOT_PATHS = ["data", "p", "d", "exports", "sitemap.xml", "feed.xml", "feed.json", "robots.txt", "changes.html"]
SOURCE_LABELS = {
    "github-trending-direct": "GitHub Trending 当日直采",
    "awesome-trending-repos": "awesome-trending-repos 历史归档",
}
SOURCE_SHORT = {
    "github-trending-direct": "当日直采",
    "awesome-trending-repos": "历史归档",
}
LANG_COLORS = {
    "TypeScript": "#3178c6", "JavaScript": "#e8c547", "Python": "#3572a5", "Go": "#00add8",
    "Rust": "#dea584", "C++": "#f34b7d", "C": "#6f7b7a", "C#": "#178600",
    "Shell": "#89e051", "HTML": "#e34c26", "CSS": "#563d7c", "Java": "#b07219",
    "Ruby": "#e05050", "PHP": "#7a86b8", "Swift": "#f05138", "Kotlin": "#a97bff",
    "Dart": "#00b4ab", "Vue": "#41b883", "Svelte": "#ff5c35", "MDX": "#1b1f24",
    "Jupyter Notebook": "#da5b0b", "Jupyter": "#da5b0b", "Zig": "#ec915c",
    "Lua": "#51a0cf", "R": "#276dc3", "Julia": "#a270ba", "Nix": "#7e9ad4",
    "Dockerfile": "#2f8dc4", "Astro": "#ff7a3d", "Scala": "#c22d40", "Elixir": "#6e4a7e",
    "Haskell": "#5e5086", "Solidity": "#aa6746", "PowerShell": "#5391c8",
    "Vim Script": "#199f4b", "Makefile": "#6d8086", "Assembly": "#6e7b7c",
}
BADGE_CLASSES = {"github-trending-direct": "source-direct", "awesome-trending-repos": "source-archive"}
THEME_BOOT = "<script>(function(){var t='dark';try{if(localStorage.getItem('trending-daily-theme')==='light')t='light';}catch(e){}document.documentElement.dataset.theme=t;})();</script>"
THEME_TOGGLE_JS = "<script>(function(){var b=document.querySelector('.theme-toggle');if(!b)return;b.addEventListener('click',function(){var r=document.documentElement;var n=r.dataset.theme==='dark'?'light':'dark';r.dataset.theme=n;try{localStorage.setItem('trending-daily-theme',n);}catch(e){}var m=document.querySelector('meta[name=theme-color]');if(m)m.setAttribute('content',n==='dark'?'#0c1410':'#f5f1e8');});})();</script>"
SUN_ICON = '<svg class="theme-icon sun" viewBox="0 0 24 24" width="19" height="19" aria-hidden="true"><circle cx="12" cy="12" r="4.2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.6 1.6M17.1 17.1l1.6 1.6M18.7 5.3l-1.6 1.6M6.9 17.1l-1.6 1.6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>'
MOON_ICON = '<svg class="theme-icon moon" viewBox="0 0 24 24" width="19" height="19" aria-hidden="true"><path d="M20.4 14.2A8.7 8.7 0 0 1 9.8 3.6a8.8 8.8 0 1 0 10.6 10.6Z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>'
BRAND_ICON = '<svg viewBox="0 0 24 24" width="19" height="19" aria-hidden="true"><path d="M4 17.5 9.2 12l3.4 3.2L20 7.2M15.2 7.2H20v4.8" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>'


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def fmt_num(value: Any) -> str:
    try:
        return format(int(round(float(value))), ",")
    except (TypeError, ValueError):
        return "—"


def fmt_signed(value: Any) -> str:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return "—"
    return ("+" if number > 0 else "") + format(number, ",")


def fmt_compact(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if number >= 100000000:
        return (("%.1f" % (number / 100000000)).replace(".0", "")) + " 亿"
    if number >= 10000:
        return (("%.1f" % (number / 10000)).replace(".0", "")) + " 万"
    return format(int(round(number)), ",")


def parse_day(value: str) -> Optional[datetime]:
    try:
        return datetime.strptime(str(value), "%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def fmt_date_cn(value: str, weekday: bool = False) -> str:
    day = parse_day(value)
    if not day:
        return esc(value or "—")
    base = "%d年%d月%d日" % (day.year, day.month, day.day)
    if weekday:
        names = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
        return base + " · " + names[day.weekday()]
    return base


def fmt_short(value: str) -> str:
    day = parse_day(value)
    return "%d月%d日" % (day.month, day.day) if day else esc(value or "—")


def lang_color(language: str) -> str:
    if not language:
        return "#8b968f"
    if language in LANG_COLORS:
        return LANG_COLORS[language]
    total = 0
    for ch in language:
        total = (total * 31 + ord(ch)) % 360
    return "hsl(%d,48%%,52%%)" % total


def lang_pill(language: str, small: bool = False) -> str:
    name = language or "未标注"
    cls = "lang-pill small" if small else "lang-pill"
    return '<span class="%s"><i style="--lang-color:%s" aria-hidden="true"></i>%s</span>' % (
        cls, esc(lang_color(language or "")), esc(name)
    )


def source_badge(source: str) -> str:
    cls = BADGE_CLASSES.get(source, "source-archive")
    label = SOURCE_LABELS.get(source, "未知来源")
    return '<span class="source-badge %s">%s</span>' % (cls, esc(label))


def intro_original(en: str) -> str:
    return '<span class="intro-original-label">英文原简介</span>' + esc(en)


def render_shell(
    *,
    prefix: str,
    title: str,
    description: str,
    page: str,
    body: str,
    canonical: str = "",
    extra_head: str = "",
) -> str:
    canonical_tag = ('<link rel="canonical" href="%s">' % esc(canonical)) if canonical else ""
    return (
        '<!doctype html>\n'
        '<html lang="zh-CN" data-theme="dark">\n<head>\n'
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'  <meta name="description" content="{esc(description)}">\n'
        '  <meta name="theme-color" content="#0c1410">\n'
        f'  <title>{esc(title)}</title>\n'
        f'  {canonical_tag}\n{extra_head}'
        f'  <link rel="icon" href="{prefix}assets/favicon.svg" type="image/svg+xml">\n'
        f'  <link rel="alternate" type="application/rss+xml" title="热榜日报 RSS" href="{prefix}feed.xml">\n'
        f'  <link rel="alternate" type="application/feed+json" title="热榜日报 JSON Feed" href="{prefix}feed.json">\n'
        f'  <link rel="stylesheet" href="{prefix}assets/styles.css">\n'
        f'  {THEME_BOOT}\n'
        '</head>\n'
        f'<body data-page="{page}">\n'
        '  <a class="skip-link" href="#main">跳到主要内容</a>\n'
        '  <header class="site-header"><div class="container header-inner">\n'
        f'    <a class="brand" href="{prefix}index.html" aria-label="热榜日报首页"><span class="brand-mark" aria-hidden="true">{BRAND_ICON}</span><span class="brand-text"><strong>热榜日报</strong><small>GITHUB TRENDING DAILY</small></span></a>\n'
        f'    <nav class="primary-nav" aria-label="主导航"><a href="{prefix}index.html#today">今日热榜</a><a href="{prefix}day.html">每日详情</a><a href="{prefix}index.html#all-projects">工程图谱</a><a href="{prefix}day.html#changes">增量记录</a></nav>\n'
        f'    <button class="theme-toggle" type="button" aria-label="切换深浅色主题" title="切换深浅色主题">{SUN_ICON}{MOON_ICON}</button>\n'
        '  </div></header>\n'
        f'  <main id="main" class="container inner-main">\n{body}\n  </main>\n'
        f'  <footer class="site-footer"><div class="container footer-bottom"><span>© 热榜日报 · 数据来自 GitHub Trending 与社区归档</span><span><a href="{prefix}feed.xml">RSS</a> · <a href="{prefix}exports/projects.csv">CSV</a> · <a href="{prefix}exports/projects.ndjson">NDJSON</a></span></div></footer>\n'
        f'  {THEME_TOGGLE_JS}\n'
        '</body>\n</html>\n'
    )

def _chart_svg(project: Dict[str, Any], observations: List[Dict[str, Any]]) -> str:
    if not observations:
        return '<div class="empty-state">暂无观测记录</div>'
    W, H, pad_l, pad_r, pad_t, pad_b = 760, 300, 68, 26, 24, 44
    plot_w, plot_h = W - pad_l - pad_r, H - pad_t - pad_b
    dates = [parse_day(item["date"]) or datetime(2026, 1, 1) for item in observations]
    stamps = [d.timestamp() for d in dates]
    t_min, t_max = (stamps[0], stamps[-1]) if len(stamps) > 1 else (stamps[0] - 86400, stamps[0] + 86400)
    stars = [item["stars"] for item in observations]
    lo, hi = min(stars), max(stars)
    raw_range = hi - lo or max(1, hi * 0.04)
    lower = max(0, lo - raw_range * 0.15)
    upper = hi + raw_range * 0.15
    if upper <= lower:
        upper = lower + 1
    def x_for(i: int) -> float:
        if len(observations) == 1:
            return pad_l + plot_w / 2
        return pad_l + ((stamps[i] - t_min) / max(1, t_max - t_min)) * plot_w
    def y_for(v: float) -> float:
        return pad_t + plot_h - ((v - lower) / (upper - lower)) * plot_h
    parts = ['<svg viewBox="0 0 %d %d" role="img" aria-label="%s">' % (W, H, esc(project["owner"] + "/" + project["name"] + " 的 Star 观测轨迹"))]
    parts.append('<defs><linearGradient id="staticLineGradient" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--accent)" stop-opacity="0.28"/><stop offset="1" stop-color="var(--accent)" stop-opacity="0.015"/></linearGradient></defs>')
    for i in range(5):
        value = lower + (upper - lower) * i / 4
        y = y_for(value)
        parts.append('<line class="svg-grid" x1="%d" y1="%.2f" x2="%d" y2="%.2f"/>' % (pad_l, y, W - pad_r, y))
        parts.append('<text class="svg-axis-text" x="%d" y="%.2f" text-anchor="end">%s</text>' % (pad_l - 10, y + 3.5, esc(fmt_compact(value))))
    points = [(x_for(i), y_for(item["stars"])) for i, item in enumerate(observations)]
    bottom = pad_t + plot_h
    if len(points) > 1:
        line = " ".join(("%s%.2f %.2f" % ("M" if i == 0 else "L", x, y)) for i, (x, y) in enumerate(points))
        area = "M%.2f %.2f " % (points[0][0], bottom) + " ".join("L%.2f %.2f" % (x, y) for x, y in points) + " L%.2f %.2f Z" % (points[-1][0], bottom)
        parts.append('<path class="line-chart-area" d="%s"/>' % area)
        parts.append('<path class="line-chart-path" d="%s"/>' % line)
    for i, (x, y) in enumerate(points):
        cls = "line-chart-dot latest" if i == len(points) - 1 else "line-chart-dot"
        parts.append('<circle class="%s" cx="%.2f" cy="%.2f" r="%s"><title>%s · 观测 %s Star</title></circle>' % (
            cls, x, y, "5.6" if i == len(points) - 1 else "3.4", esc(fmt_date_cn(observations[i]["date"])), esc(fmt_num(observations[i]["stars"]))
        ))
    label_indexes = sorted(set([0, len(observations) - 1] + [int((len(observations) - 1) * r) for r in (0.25, 0.5, 0.75)]))
    last_x = -9999.0
    for i in label_indexes:
        if i < 0 or i >= len(observations):
            continue
        x = x_for(i)
        if len(label_indexes) > 2 and i not in (0, len(observations) - 1) and x - last_x < 74:
            continue
        last_x = x
        day = dates[i]
        anchor = "start" if len(observations) == 1 else ("start" if i == 0 else ("end" if i == len(observations) - 1 else "middle"))
        parts.append('<text class="svg-axis-text" x="%.2f" y="%d" text-anchor="%s">%d/%d</text>' % (x, H - 16, anchor, day.month, day.day))
    parts.append('</svg>')
    return "".join(parts)


def _repo_history_rows(project: Dict[str, Any], observations: List[Dict[str, Any]], prefix: str) -> str:
    if not observations:
        return ""
    first_stars = observations[0]["stars"]
    rows: List[str] = []
    for index, obs in enumerate(observations):
        prev = observations[index - 1]["stars"] if index > 0 else None
        delta_prev = obs["stars"] - prev if prev is not None else None
        delta_first = obs["stars"] - first_stars
        def cls(v: Optional[int]) -> str:
            if v is None or v == 0:
                return "delta-none"
            return "delta-pos" if v > 0 else "delta-neg"
        source_cls = "direct" if obs.get("source") == "github-trending-direct" else "archive"
        rows.append(
            '<tr%s><td class="history-date"><a href="%sd/%s/index.html">%s</a></td>'
            '<td><span class="history-source %s"><i aria-hidden="true"></i>%s</span></td>'
            '<td class="num">#%s</td><td class="num num-strong">%s</td>'
            '<td class="num %s">%s</td><td class="num %s">%s</td><td class="num %s">%s</td></tr>' % (
                ' class="history-latest"' if index == len(observations) - 1 else "",
                prefix, esc(obs["date"]), esc(fmt_date_cn(obs["date"])), source_cls,
                esc(SOURCE_SHORT.get(obs.get("source"), "未知来源")), esc(fmt_num(obs.get("order", 0))),
                esc(fmt_num(obs["stars"])), "delta-pos" if obs.get("starsToday", 0) > 0 else "delta-none",
                esc("+" + fmt_num(obs.get("starsToday", 0)) if obs.get("starsToday", 0) > 0 else "0"),
                cls(delta_prev), "—" if delta_prev is None else esc(fmt_signed(delta_prev)),
                cls(delta_first), "—" if index == 0 else esc(fmt_signed(delta_first)),
            )
        )
    return "".join(rows)


def render_static_project(view: Dict[str, Any], prefix: str, base_url: str) -> str:
    project = view["project"]
    observations = view.get("series") or []
    intro = view.get("intro") or {}
    key = project["key"]
    owner, name = project["owner"], project["name"]
    zh = (intro.get("zh") or "").strip()
    en = (project.get("description") or "").strip()
    canonical = "%s/p/%s/%s/" % (base_url.rstrip("/"), owner.lower(), name.lower())
    title = "%s/%s · 项目档案 · 热榜日报" % (owner, name)
    description = zh or en or ("%s/%s 的 GitHub 热榜观测轨迹" % (owner, name))
    observations_count = len(observations)
    prev = project.get("starsAtPrevious")
    delta_prev = project.get("deltaSincePrevious")
    delta_first = project.get("deltaSinceFirst")
    compare_rows = [("首次上榜 · " + fmt_short(project["firstSeen"]), project.get("starsAtFirst") or 0, "first")]
    if delta_prev is not None and prev is not None:
        compare_rows.append(("上次上榜 · " + fmt_short(project.get("starsPreviousDate") or ""), prev, "prev"))
    compare_rows.append(("最近上榜 · " + fmt_short(project["lastSeen"]), project.get("starsLatest") or 0, "latest"))
    max_compare = max([row[1] for row in compare_rows] + [1])
    compare_html = "".join(
        '<div class="compare-row"><div class="compare-row-head"><span class="compare-label">%s</span><span class="compare-val">%s <small>Star</small></span></div><div class="compare-track"><div class="compare-fill %s" style="width:%.2f%%"></div></div></div>' % (
            esc(label), esc(fmt_num(value)), cls, max(4, value / max_compare * 100)
        )
        for label, value, cls in compare_rows
    )
    if observations_count <= 1:
        compare_note = "目前只有一次观测，暂无可比较的历史增量。"
    elif observations_count == 2:
        compare_note = "第二次上榜相对首次观测 %s Star，相隔 %s 天。" % (fmt_signed(delta_first), project.get("elapsedDays", 0))
    else:
        compare_note = "本次相对上次观测 %s Star，相隔 %s 天，日均 %s Star；相对首次观测 %s Star。" % (
            fmt_signed(delta_prev), project.get("elapsedDays", 0), fmt_signed(project.get("avgDailyDelta")), fmt_signed(delta_first)
        )
    chart_note = (
        "共 %d 次上榜观测，覆盖 %s 至 %s。折线只连接真实上榜观测点，不代表两次上榜之间的实时 Star。" % (
            observations_count, fmt_short(project["firstSeen"]), fmt_short(project["lastSeen"])
        )
        if observations_count > 1 else "目前只有一次上榜观测，因此图上只有一个观测点。"
    )
    zh_block = '<p class="repo-desc repo-desc-zh" id="repo-desc-zh">%s</p>' % esc(zh) if zh else '<p class="repo-desc repo-desc-zh" id="repo-desc-zh" hidden>%s</p>' % esc(zh)
    en_block = (
        '<p class="repo-desc repo-desc-en" id="repo-desc" lang="en">%s</p>' % intro_original(en)
        if en else '<p class="repo-desc repo-desc-en no-desc" id="repo-desc">这个项目暂时没有填写简介。</p>'
    )
    readme = intro.get("readme") if isinstance(intro.get("readme"), dict) else None
    intro_note = ""
    if readme and readme.get("url"):
        intro_note = '<p class="chart-footnote">中文介绍结合原始英文简介与 <a href="%s" target="_blank" rel="noopener noreferrer">GitHub README</a> 整理。</p>' % esc(readme["url"])
    body = (
        '<nav class="breadcrumb" aria-label="面包屑"><a href="%sindex.html">首页</a><span aria-hidden="true">/</span><a href="%sindex.html#all-projects">工程图谱</a><span aria-hidden="true">/</span><span>%s/%s</span></nav>\n'
        '<section class="repo-hero card"><div class="repo-identity">'
        '<p class="eyebrow">PROJECT TRACE · 项目档案</p>'
        '<h1 class="repo-title"><span class="repo-owner-wrap"><span>%s</span><span class="repo-slash">/</span></span><strong>%s</strong></h1>'
        '%s%s%s'
        '<div class="repo-tags">%s<span class="badge badge-neutral">最近来源：%s</span><a class="btn btn-dark btn-small" href="%s" target="_blank" rel="noopener noreferrer">在 GitHub 打开 <span aria-hidden="true">↗</span></a></div>'
        '</div><div class="repo-star-focus"><p class="agg-label">最近观测 Star</p><p class="repo-big-star">%s</p>'
        '<p class="repo-star-date">观测于 <strong>%s</strong> 的上榜记录</p><p class="repo-star-caveat">这是最近一次上榜时的 Star，并非实时 Star。</p></div></section>\n'
        '<section class="repo-metrics" aria-label="项目关键指标">'
        '<article class="metric-card"><p class="metric-label">首次上榜</p><p class="metric-value">%s</p><p class="metric-sub">我们收录的最早观测</p></article>'
        '<article class="metric-card"><p class="metric-label">最近上榜</p><p class="metric-value">%s</p><p class="metric-sub">%s</p></article>'
        '<article class="metric-card"><p class="metric-label">累计上榜</p><p class="metric-value">%s 次</p><p class="metric-sub">每日原始榜单记录数</p></article>'
        '<article class="metric-card"><p class="metric-label">较首次观测</p><p class="metric-value %s">%s</p><p class="metric-sub">从 %s 到 %s · 相隔 %s 天</p></article>'
        '<article class="metric-card"><p class="metric-label">较上次观测</p><p class="metric-value %s">%s</p><p class="metric-sub">%s</p></article>'
        '<article class="metric-card"><p class="metric-label">历史最高单日新增</p><p class="metric-value">+%s</p><p class="metric-sub">发生在 %s 的上榜</p></article>'
        '</section>\n'
        '<div class="repo-grid"><section class="card line-chart-card"><header class="card-head"><div><h3>Star 观测轨迹</h3><p>只连接实际上榜的观测点；两次上榜之间没有观测数据，因此不推断中间的实时变化。</p></div><span class="chart-legend"><i aria-hidden="true"></i>观测 Star</span></header>'
        '<div class="line-chart-wrap">%s</div><p class="chart-footnote">%s</p>%s</section>'
        '<aside class="card compare-card"><header class="card-head"><h3>三次关键观测</h3><p>把最新数值放回它的历史里</p></header><div class="compare-bars">%s</div>'
        '<div class="compare-extra"><div><span>最佳榜单位次</span><strong>#%s</strong></div><div><span>累计「涨星日」</span><strong>%s 天</strong></div></div>'
        '<p class="compare-note">%s</p></aside></div>\n'
        '<section class="card history-card" aria-labelledby="history-title"><header class="card-head"><div><h3 id="history-title">每一次上榜</h3><p>原始记录全部保留。相邻两次观测可能相隔数天，「较上次」为跨期变化。</p></div><span class="badge badge-neutral">共 %d 次观测</span></header>'
        '<div class="table-shell plain"><table class="history-table"><thead><tr><th scope="col">观测日期</th><th scope="col">来源</th><th scope="col" class="num">榜单顺位</th><th scope="col" class="num">观测 Star</th><th scope="col" class="num">当日新增</th><th scope="col" class="num">较上次观测</th><th scope="col" class="num">较首次观测</th></tr></thead><tbody>%s</tbody></table></div></section>\n'
        '<p class="section-desc"><a href="%srepo.html?repo=%s">打开交互轨迹图 →</a> · <a href="%sday.html?date=%s#changes">查看最近上榜日的增量 →</a></p>'
    ) % (
        prefix, prefix, esc(owner), esc(name),
        esc(owner), esc(name), zh_block, en_block, intro_note,
        lang_pill(project.get("language") or "", True), esc(SOURCE_LABELS.get(project.get("latestSource"), "未知来源")), esc(project["url"]),
        esc(fmt_num(project.get("starsLatest"))), esc(fmt_date_cn(project.get("starsLatestDate") or "")),
        esc(fmt_short(project["firstSeen"])), esc(fmt_short(project["lastSeen"])), esc(fmt_date_cn(project["lastSeen"], True)),
        esc(fmt_num(project.get("appearances"))), "positive" if (delta_first or 0) > 0 else "negative" if (delta_first or 0) < 0 else "",
        esc(fmt_signed(delta_first)), esc(fmt_num(project.get("starsAtFirst"))), esc(fmt_num(project.get("starsLatest"))), esc(project.get("elapsedDays") or 0),
        "positive" if (delta_prev or 0) > 0 else "negative" if (delta_prev or 0) < 0 else "",
        "—" if delta_prev is None else esc(fmt_signed(delta_prev)),
        "仅一次观测，暂无上次可比较" if delta_prev is None else "上次观测 %s · 相隔 %s 天 · 日均 %s" % (fmt_short(project.get("starsPreviousDate") or ""), project.get("elapsedDays") or 0, fmt_signed(project.get("avgDailyDelta"))),
        esc(fmt_num(project.get("bestStarsToday"))), esc(fmt_date_cn(project.get("bestStarsTodayDate") or "")),
        _chart_svg(project, observations), esc(chart_note), intro_note and "", compare_html,
        esc(fmt_num(project.get("bestRank"))), esc(fmt_num(project.get("boostDays"))), esc(compare_note),
        observations_count, _repo_history_rows(project, observations, prefix),
        prefix, esc(quote(key, safe="/")), prefix, esc(project["lastSeen"]),
    )
    # intro_note already placed inside hero; avoid duplicating after chart by keeping the placeholder empty.
    schema = {
        "@context": "https://schema.org",
        "@type": "SoftwareSourceCode",
        "name": "%s/%s" % (owner, name),
        "url": project["url"],
        "codeRepository": project["url"],
        "programmingLanguage": project.get("language") or "",
        "description": description,
    }
    extra_head = '<script type="application/ld+json">%s</script>\n' % json.dumps(schema, ensure_ascii=False).replace("</", "<\\/")
    return render_shell(prefix=prefix, title=title, description=description, page="static-repo", body=body, canonical=canonical, extra_head=extra_head)


def _render_day_repo_card(repo: Dict[str, Any], rank: int, prefix: str, intros: Dict[str, str], is_new: bool) -> str:
    key = repo["key"]
    owner, name = repo["owner"], repo["name"]
    zh = (intros.get(key) or "").strip()
    en = (repo.get("description") or "").strip()
    desc_parts: List[str] = []
    if zh:
        desc_parts.append('<p class="trend-desc trend-desc-zh">%s</p>' % esc(zh))
        if en:
            desc_parts.append('<p class="trend-desc trend-desc-en" lang="en">%s</p>' % intro_original(en))
    elif en:
        desc_parts.append('<p class="trend-desc" lang="en">%s</p>' % esc(en))
    else:
        desc_parts.append('<p class="trend-desc no-desc">这个项目暂时没有填写简介。</p>')
    growth = repo.get("starsToday", 0)
    rank_cls = " rank-%d" % rank if rank <= 3 else ""
    return (
        '<article class="trend-card%s"><div class="trend-rank" aria-label="热度第 %d 位">%02d</div><div class="trend-main">'
        '<div class="trend-title-row"><a class="repo-link" href="%sp/%s/%s/index.html"><span class="owner">%s/</span><strong>%s</strong></a>%s%s</div>%s'
        '<div class="trend-meta"><span>总 Star <strong>%s</strong></span><span>Fork <strong>%s</strong></span><span>榜单来源顺位 <strong>#%s</strong></span></div></div>'
        '<div class="trend-growth%s"><span class="growth-value">%s</span><span class="growth-label">今日新增 Star</span></div></article>'
    ) % (
        rank_cls, rank, rank, prefix, esc(owner.lower()), esc(name.lower()), esc(owner), esc(name),
        lang_pill(repo.get("language") or "", True),
        '<span class="badge badge-new">今日新上榜</span>' if is_new else "",
        "".join(desc_parts), esc(fmt_num(repo.get("stars"))), esc(fmt_num(repo.get("forks"))),
        esc(fmt_num(repo.get("order"))), "" if growth > 0 else " zero", esc(fmt_signed(growth)),
    )


def _render_change_new_card(item: Dict[str, Any], prefix: str, intros: Dict[str, str]) -> str:
    key = item["key"]
    owner, name = item["owner"], item["name"]
    zh = (intros.get(key) or "").strip()
    en = (item.get("description") or "").strip()
    desc = ""
    if zh:
        desc += '<p class="change-card-desc change-card-desc-zh">%s</p>' % esc(zh)
    if en:
        desc += '<p class="change-card-desc change-card-desc-en%s" lang="en">%s</p>' % (
            "" if zh else " no-desc", intro_original(en) if zh else esc(en)
        )
    if not zh and not en:
        desc = '<p class="change-card-desc no-desc">这个项目暂时没有填写简介。</p>'
    return (
        '<article class="change-card"><div class="change-card-top"><a class="repo-link" href="%sp/%s/%s/index.html"><span class="owner">%s/</span><strong>%s</strong></a>%s</div>%s'
        '<div class="change-card-stats"><div><span>最近观测 Star</span><strong>%s</strong></div><div><span>当日新增 Star</span><strong class="gain">%s</strong></div>'
        '<div><span>来源顺位</span><strong>#%s</strong></div><div><span>首次上榜</span><strong>%s</strong></div></div></article>'
    ) % (
        prefix, esc(owner.lower()), esc(name.lower()), esc(owner), esc(name), lang_pill(item.get("language") or "", True), desc,
        esc(fmt_num(item.get("starsLatest"))), esc("+" + fmt_num(item.get("starsToday")) if item.get("starsToday", 0) > 0 else "0"),
        esc(fmt_num(item.get("order"))), esc(fmt_short(item.get("firstSeen") or "")),
    )


def _render_change_updated_card(item: Dict[str, Any], prefix: str, intros: Dict[str, str], date: str) -> str:
    key = item["key"]
    owner, name = item["owner"], item["name"]
    zh = (intros.get(key) or "").strip()
    en = (item.get("description") or "").strip()
    desc = ""
    if zh:
        desc += '<p class="updated-desc updated-desc-zh">%s</p>' % esc(zh)
    if en:
        desc += '<p class="updated-desc updated-desc-en%s" lang="en">%s</p>' % (
            "" if zh else " no-desc", intro_original(en) if zh else esc(en)
        )
    if not zh and not en:
        desc = '<p class="updated-desc no-desc">这个项目暂时没有填写简介。</p>'
    delta = item.get("deltaSincePrevious") or 0
    return (
        '<article class="updated-card"><div class="updated-main"><div class="updated-title-row"><a class="repo-link" href="%sp/%s/%s/index.html"><span class="owner">%s/</span><strong>%s</strong></a>%s<span class="today-chip">今日新增 %s</span></div>%s</div>'
        '<div class="updated-path"><div class="path-node"><span>上次观测 · %s</span><strong>%s Star</strong></div><span class="path-arrow" aria-hidden="true">→</span>'
        '<div class="path-node latest"><span>本次观测 · %s</span><strong>%s Star</strong></div></div>'
        '<div class="updated-delta"><strong class="%s">%s</strong><small>%s · 第 %s 次上榜</small></div></article>'
    ) % (
        prefix, esc(owner.lower()), esc(name.lower()), esc(owner), esc(name), lang_pill(item.get("language") or "", True),
        esc(fmt_signed(item.get("starsToday"))), desc,
        esc(fmt_short(item.get("starsPreviousDate") or "")), esc(fmt_num(item.get("starsAtPrevious"))),
        esc(fmt_short(date)), esc(fmt_num(item.get("starsLatest"))),
        "negative" if delta < 0 else "", esc(fmt_signed(delta)),
        "相隔 %s 天，跨期变化" % item.get("elapsedDays", 1) if (item.get("elapsedDays") or 1) > 1 else "相对上次观测",
        esc(fmt_num(item.get("appearances"))),
    )


def render_static_day(view: Dict[str, Any], prefix: str, base_url: str) -> str:
    date = view["date"]
    day = view["day"]
    changes = view["changes"]
    intros = view.get("intros") or {}
    dates = view.get("dates") or []
    repos = day.get("repos") or []
    index = dates.index(date) if date in dates else 0
    prev_date = dates[index - 1] if index > 0 else None
    next_date = dates[index + 1] if index < len(dates) - 1 else None
    languages = sorted(set((repo.get("language") or "未标注") for repo in repos))
    total_today = sum(repo.get("starsToday", 0) for repo in repos)
    total_stars = sum(repo.get("stars", 0) for repo in repos)
    ranked = sorted(repos, key=lambda r: (-r.get("starsToday", 0), -r.get("stars", 0), r["key"]))
    hot_ranks = {repo["key"]: idx + 1 for idx, repo in enumerate(ranked)}
    new_keys = {item["key"] for item in changes.get("newProjects", [])}
    canonical = "%s/d/%s/" % (base_url.rstrip("/"), date)
    title = "%s 热榜与增量 · 热榜日报" % fmt_date_cn(date, True)
    description = "查看 %s 的 GitHub Trending 完整榜单与整合表增量，共 %d 个上榜项目。" % (fmt_date_cn(date), len(repos))
    cards = "".join(_render_day_repo_card(repo, hot_ranks.get(repo["key"], idx + 1), prefix, intros, repo["key"] in new_keys)
                    for idx, repo in enumerate(repos))
    new_cards = "".join(_render_change_new_card(item, prefix, intros) for item in changes.get("newProjects", []))
    updated_cards = "".join(_render_change_updated_card(item, prefix, intros, date) for item in changes.get("updatedProjects", []))
    if not new_cards:
        new_cards = '<div class="empty-state"><strong>今天没有全新的工程</strong>当天上榜的每一个项目，都曾在更早的榜单里留下过记录。</div>'
    if not updated_cards:
        updated_cards = '<div class="empty-state"><strong>暂无“再次上榜”的项目</strong>这一天没有可比较的历史项目。</div>'
    langs_html = "".join(
        '<span class="lang-pill small"><i style="--lang-color:%s" aria-hidden="true"></i>%s</span>' % (esc(lang_color(lang if lang != "未标注" else "")), esc(lang))
        for lang in languages
    )
    summary = changes.get("summary") or {}
    change_lead = (
        "相对 %s 的整合总表：新发现 %s 个工程，%s 个再次上榜并更新，%s 个未上榜项目保持原观测值。" % (
            fmt_date_cn(changes.get("comparedWith") or ""), fmt_num(summary.get("newProjects")),
            fmt_num(summary.get("updatedProjects")), fmt_num(summary.get("unchangedProjects")),
        ) if changes.get("comparedWith") else "这是目前最早的一份观测：%s 个工程均为首次记录。" % fmt_num(summary.get("newProjects"))
    )
    prev_link = ('<a class="icon-btn" href="../%s/index.html" aria-label="前一天" title="前一天">←</a>' % esc(prev_date)) if prev_date else '<span class="icon-btn" aria-disabled="true">←</span>'
    next_link = ('<a class="icon-btn" href="../%s/index.html" aria-label="后一天" title="后一天">→</a>' % esc(next_date)) if next_date else '<span class="icon-btn" aria-disabled="true">→</span>'
    provenance = day.get("provenance") or {}
    archive_link = ""
    if provenance.get("archiveCommit"):
        commit = str(provenance["archiveCommit"])[:10]
        archive_link = '<a href="https://github.com/furkankoykiran/awesome-trending-repos/commit/%s" target="_blank" rel="noopener noreferrer">%s ↗</a>' % (esc(provenance["archiveCommit"]), esc(commit))
    source_link = (
        '<a href="%s" target="_blank" rel="noopener noreferrer">github.com/trending ↗</a>' % esc((day.get("selection") or {}).get("url") or "https://github.com/trending?since=daily")
        if day.get("source") == "github-trending-direct" else (archive_link or "—")
    )
    body = (
        '<nav class="breadcrumb" aria-label="面包屑"><a href="%sindex.html">首页</a><span aria-hidden="true">/</span><a href="%sday.html">每日详情</a><span aria-hidden="true">/</span><span>%s</span></nav>\n'
        '<section class="page-hero day-hero"><div><p class="eyebrow">DAILY SNAPSHOT · 每日榜单</p><h1>%s</h1>'
        '<p class="page-lead">这是 %s 的完整榜单快照，共 %d 个上榜项目。每日快照一经写入即冻结，后续运行不会覆盖。</p>'
        '<div class="badge-row">%s<span class="badge badge-neutral">%d 个上榜项目</span><span class="badge badge-neutral">%d 种语言</span></div></div>'
        '<div class="date-nav" aria-label="切换日期"><div class="date-nav-row">%s<a class="icon-btn" href="%sday.html?date=%s" title="交互版">↗</a>%s</div><span class="date-nav-hint">第 %d 天 / 共 %d 天</span></div></section>\n'
        '<section class="mini-stats-grid" aria-label="当日核心数据">'
        '<article class="mini-stat"><div><p class="stat-label">上榜项目</p><p class="mini-stat-value">%s</p></div></article>'
        '<article class="mini-stat"><div><p class="stat-label">当日新增 Star 合计</p><p class="mini-stat-value">%s</p></div></article>'
        '<article class="mini-stat"><div><p class="stat-label">当日观测总 Star</p><p class="mini-stat-value">%s</p></div></article>'
        '<article class="mini-stat"><div><p class="stat-label">覆盖编程语言</p><p class="mini-stat-value">%d 种</p></div></article></section>\n'
        '<p class="section-desc"><a href="#changes">跳到当日增量 ↓</a> · <a href="%sday.html?date=%s">打开交互式日期档案 →</a></p>\n'
        '<div class="day-layout"><section class="day-main"><div class="section-head compact-head"><div><p class="eyebrow">THE FULL LIST</p><h2>完整榜单</h2>'
        '<p class="section-desc">%s</p></div></div><div id="daily-list" class="trend-list">%s</div></section>'
        '<aside class="day-aside"><section class="card chart-card"><header class="card-head"><h3>覆盖语言</h3><p>按上榜项目出现</p></header><div class="legend">%s</div></section>'
        '<section class="card provenance-card"><header class="card-head"><h3>数据档案</h3><p>这一天从哪里来</p></header><dl class="provenance-list">'
        '<div><dt>数据来源</dt><dd>%s</dd></div><div><dt>快照抓取时间</dt><dd>%s</dd></div><div><dt>归档写入时间</dt><dd>%s</dd></div>'
        '<div><dt>采集设备标识</dt><dd>%s</dd></div><div><dt>页面来源</dt><dd>%s</dd></div><div><dt>内容校验值</dt><dd title="%s">%s…</dd></div></dl></section></aside></div>\n'
        '<section class="change-section" id="changes" aria-labelledby="static-changes-title"><div class="section-head"><div><p class="eyebrow">CHANGE LOG · 整合表增量</p><h2 id="static-changes-title">%s 工程变化</h2><p class="section-desc">%s</p></div>%s</div>'
        '<div class="change-summary-grid">'
        '<article class="change-summary-card new"><div><p class="stat-label">首次上榜的新工程</p><p class="mini-stat-value">%s</p></div></article>'
        '<article class="change-summary-card updated"><div><p class="stat-label">再次上榜并更新</p><p class="mini-stat-value">%s</p></div></article>'
        '<article class="change-summary-card delta"><div><p class="stat-label">更新项目相对上次净增</p><p class="mini-stat-value">%s</p></div></article>'
        '<article class="change-summary-card steady"><div><p class="stat-label">今日未上榜 · 原值保持</p><p class="mini-stat-value">%s</p></div></article></div>'
        '<div class="change-section" aria-labelledby="new-title"><div class="section-head compact-head"><div><p class="eyebrow">NEW ENTRANTS</p><h2 id="new-title">今天新发现的工程</h2></div><span class="badge badge-new">%d 个</span></div><div id="new-list" class="change-list">%s</div></div>'
        '<div class="change-section" aria-labelledby="updated-title"><div class="section-head compact-head"><div><p class="eyebrow">RETURNING PROJECTS</p><h2 id="updated-title">再次上榜，数值更新</h2></div><span class="badge badge-update">%d 个</span></div><div id="updated-list" class="updated-list">%s</div></div>'
        '</section>'
    ) % (
        prefix, prefix, esc(date), esc(fmt_date_cn(date, True)), esc(fmt_date_cn(date)), len(repos),
        source_badge(day.get("source")), len(repos), len(languages),
        prev_link, prefix, esc(date), next_link, index + 1, len(dates),
        esc(fmt_num(len(repos))), esc(fmt_num(total_today)), esc(fmt_num(total_stars)), len(languages),
        prefix, esc(date), esc(change_lead), cards, langs_html,
        esc(SOURCE_LABELS.get(day.get("source"), "未知来源")), esc(day.get("fetchedAt") or "—"), esc(day.get("archivedAt") or "—"),
        esc(day.get("collectedBy") or "—"), source_link, esc(day.get("contentHash") or ""), esc((day.get("contentHash") or "")[:12]),
        esc(fmt_date_cn(date)), esc(change_lead), esc(changes.get("comparedWith") or "空白起点"),
        esc(fmt_num(summary.get("newProjects"))), esc(fmt_num(summary.get("updatedProjects"))),
        esc(fmt_signed(summary.get("updatedNetDelta"))), esc(fmt_num(summary.get("unchangedProjects"))),
        len(changes.get("newProjects", [])), new_cards, len(changes.get("updatedProjects", [])), updated_cards,
    )
    schema = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": title,
        "description": description,
        "url": canonical,
        "datePublished": date,
    }
    extra_head = '<script type="application/ld+json">%s</script>\n' % json.dumps(schema, ensure_ascii=False).replace("</", "<\\/")
    return render_shell(prefix=prefix, title=title, description=description, page="static-day", body=body, canonical=canonical, extra_head=extra_head)


def render_redirect_alias() -> str:
    return (
        '<!doctype html>\n<html lang="zh-CN" data-theme="dark"><head><meta charset="utf-8">'
        '<meta name="robots" content="noindex"><meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>正在跳转到日期档案…</title><script>(function(){var p=new URLSearchParams(location.search);var d=p.get("date");location.replace("day.html"+(d?"?date="+encodeURIComponent(d):"")+"#changes");})();</script>'
        '<meta http-equiv="refresh" content="0;url=day.html#changes"></head><body><p>增量记录已合并到 <a href="day.html#changes">每日详情 · 当日增量</a>。</p></body></html>\n'
    )


def _feed_days(views: Dict[str, Any], limit: int = 60) -> List[Dict[str, Any]]:
    days = views["days"]
    dates = list(views["meta"]["dates"])
    out: List[Dict[str, Any]] = []
    for date in reversed(dates[-limit:]):
        view = days[date]
        day = view["day"]
        changes = view["changes"]
        repos = sorted(day.get("repos") or [], key=lambda r: (-r.get("starsToday", 0), r["key"]))[:3]
        top_names = "、".join(r["key"] for r in repos)
        summary = "上榜 %d 个项目，当日新增 Star 合计 %s；新发现 %d 个，再次上榜并更新 %d 个。%s" % (
            len(day.get("repos") or []), fmt_num(sum((r.get("starsToday") or 0) for r in day.get("repos") or [])),
            len(changes.get("newProjects") or []), len(changes.get("updatedProjects") or []),
            ("领涨：" + top_names + "。") if top_names else "",
        )
        out.append({"date": date, "summary": summary, "day": day})
    return out


def _render_feed_xml(views: Dict[str, Any], base_url: str) -> str:
    base = base_url.rstrip("/")
    entries = _feed_days(views)
    parts = ['<?xml version="1.0" encoding="UTF-8"?>', '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>',
             '<title>热榜日报 · GitHub Trending Daily</title>', '<link>%s/</link>' % esc(base),
             '<description>每天，看见开源世界正在流行什么。GitHub Trending 每日热榜、历史轨迹与中文介绍。</description>',
             '<language>zh-CN</language>', '<atom:link href="%s/feed.xml" rel="self" type="application/rss+xml"/>' % esc(base)]
    for item in entries:
        day = item["day"]
        stamp = parse_day(item["date"]) or datetime(2026, 1, 1)
        pub = format_datetime((stamp + timedelta(hours=8)).replace(tzinfo=timezone(timedelta(hours=8))))
        link = "%s/d/%s/" % (base, item["date"])
        parts.extend([
            '<item><title>%s · GitHub 热榜日报</title><link>%s</link><guid isPermaLink="true">%s</guid><pubDate>%s</pubDate><description>%s</description></item>' % (
                esc(fmt_date_cn(item["date"])), esc(link), esc(link), esc(pub), esc(item["summary"])
            )
        ])
    parts.append('</channel></rss>')
    return "\n".join(parts) + "\n"


def _render_feed_json(views: Dict[str, Any], base_url: str) -> str:
    base = base_url.rstrip("/")
    entries = _feed_days(views)
    items = []
    for item in entries:
        link = "%s/d/%s/" % (base, item["date"])
        items.append({
            "id": link,
            "url": link,
            "title": "%s · GitHub 热榜日报" % fmt_date_cn(item["date"]),
            "summary": item["summary"],
            "date_published": item["date"] + "T08:00:00+08:00",
        })
    feed = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": "热榜日报 · GitHub Trending Daily",
        "home_page_url": base + "/",
        "feed_url": base + "/feed.json",
        "description": "每天，看见开源世界正在流行什么。",
        "items": items,
    }
    return json.dumps(feed, ensure_ascii=False, indent=2) + "\n"


def _render_sitemap(views: Dict[str, Any], base_url: str) -> str:
    base = base_url.rstrip("/")
    meta = views["meta"]
    latest = meta["lastDate"]
    urls: List[Tuple[str, str]] = [
        (base + "/", latest), (base + "/day.html", latest), (base + "/repo.html", latest),
    ]
    for date in meta["dates"]:
        urls.append(("%s/d/%s/" % (base, date), date))
    for key in sorted(views["repos"]):
        project = views["repos"][key]["project"]
        urls.append(("%s/p/%s/%s/" % (base, project["owner"].lower(), project["name"].lower()), project["lastSeen"]))
    parts = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lastmod in urls:
        parts.append('<url><loc>%s</loc><lastmod>%s</lastmod></url>' % (esc(loc), esc(lastmod)))
    parts.append('</urlset>')
    return "\n".join(parts) + "\n"


def _render_exports(views: Dict[str, Any], dailies: Dict[str, Dict[str, Any]]) -> Dict[str, str]:
    projects = views["projects_index"]["rows"]
    text = views["projects_text"]["projects"]
    repo_views = views["repos"]
    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf, lineterminator="\n")
    writer.writerow([
        "key", "owner", "name", "url", "language", "starsLatest", "starsLatestDate",
        "firstSeen", "lastSeen", "appearances", "bestRank", "bestStarsToday",
        "bestStarsTodayDate", "deltaSinceFirst", "deltaSincePrevious", "elapsedDays",
        "avgDailyDelta", "description", "descriptionZh",
    ])
    ndjson_lines: List[str] = []
    for row in sorted(projects, key=lambda r: r[0]):
        key = row[0]
        project = repo_views[key]["project"]
        zh, en = text.get(key) or ["", ""]
        values = [
            key, project["owner"], project["name"], project["url"], project.get("language") or "",
            project["starsLatest"], project["starsLatestDate"], project["firstSeen"], project["lastSeen"],
            project["appearances"], project["bestRank"], project["bestStarsToday"], project["bestStarsTodayDate"],
            project["deltaSinceFirst"], "" if project.get("deltaSincePrevious") is None else project["deltaSincePrevious"],
            "" if project.get("elapsedDays") is None else project["elapsedDays"],
            "" if project.get("avgDailyDelta") is None else project["avgDailyDelta"],
            en, zh,
        ]
        writer.writerow(values)
        ndjson_lines.append(compact_json({
            "key": key, "owner": project["owner"], "name": project["name"], "url": project["url"],
            "language": project.get("language") or "", "starsLatest": project["starsLatest"],
            "starsLatestDate": project["starsLatestDate"], "firstSeen": project["firstSeen"],
            "lastSeen": project["lastSeen"], "appearances": project["appearances"],
            "bestRank": project["bestRank"], "bestStarsToday": project["bestStarsToday"],
            "deltaSinceFirst": project["deltaSinceFirst"], "deltaSincePrevious": project.get("deltaSincePrevious"),
            "description": en, "descriptionZh": zh,
        }))
    observation_lines: List[str] = []
    for date in sorted(dailies):
        doc = dailies[date]
        for repo in doc["repos"]:
            observation_lines.append(compact_json({
                "date": date, "key": repo["key"], "stars": repo["stars"], "forks": repo["forks"],
                "starsToday": repo["starsToday"], "rank": repo.get("rank"), "order": repo.get("order"),
                "source": doc["source"],
            }))
    return {
        "exports/projects.csv": csv_buf.getvalue(),
        "exports/projects.ndjson": "\n".join(ndjson_lines) + "\n",
        "exports/observations.ndjson": "\n".join(observation_lines) + "\n",
    }


def compute_site_artifacts(
    views: Dict[str, Any],
    dailies: Dict[str, Dict[str, Any]],
    base_url: Optional[str] = None,
) -> Dict[str, str]:
    base = (base_url or DEFAULT_SITE_BASE).rstrip("/")
    files: Dict[str, str] = {}
    for key, repo_view in sorted(views["repos"].items()):
        project = repo_view["project"]
        owner, name = project["owner"].lower(), project["name"].lower()
        files["p/%s/%s/index.html" % (owner, name)] = render_static_project(repo_view, "../../../", base)
    for date, day_view in sorted(views["days"].items()):
        files["d/%s/index.html" % date] = render_static_day(day_view, "../../", base)
    files["sitemap.xml"] = _render_sitemap(views, base)
    files["feed.xml"] = _render_feed_xml(views, base)
    files["feed.json"] = _render_feed_json(views, base)
    files["robots.txt"] = "User-agent: *\nAllow: /\nSitemap: %s/sitemap.xml\n" % base
    files["changes.html"] = render_redirect_alias()
    files.update(_render_exports(views, dailies))
    return files


def write_site_artifacts(repo_root: Path, artifacts: Dict[str, str]) -> List[str]:
    root = Path(repo_root)
    changed: List[str] = []
    for rel, text in artifacts.items():
        if write_text_if_changed(root / rel, text):
            changed.append(rel)
    # Remove stale generated day/project pages that are no longer backed by data.
    expected = set(artifacts)
    for base_rel, pattern in (("p", "*/*/index.html"), ("d", "*/index.html")):
        base_dir = root / base_rel
        if not base_dir.is_dir():
            continue
        for path in base_dir.glob(pattern):
            rel = path.relative_to(root).as_posix()
            if rel not in expected:
                try:
                    path.unlink()
                    changed.append(rel)
                    parent = path.parent
                    while parent != root and parent != base_dir:
                        try:
                            parent.rmdir()
                        except OSError:
                            break
                        parent = parent.parent
                except OSError:
                    pass
    return sorted(changed)


def site_base_url(repo_root: Path) -> str:
    path = Path(repo_root) / "automation" / "config.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        value = (raw.get("site") or {}).get("baseUrl") if isinstance(raw, dict) else None
        if isinstance(value, str) and value.strip():
            return value.strip().rstrip("/")
    except Exception:
        pass
    return DEFAULT_SITE_BASE
