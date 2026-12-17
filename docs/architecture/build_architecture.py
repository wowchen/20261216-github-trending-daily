#!/usr/bin/env python3
"""Build the static Diagram Design architecture plate for GitHub Trending Daily.

The generated HTML is self-contained: inline SVG + inline CSS, no JavaScript,
no external fonts and no remote assets.  The SVG is the primary deliverable;
export_svg.py / export_png.py turn it into the static SVG and PNG copies.
"""
from __future__ import annotations

import html
import math
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "architecture.html"
SLUG = "trending-daily-architecture"

W, H = 1440, 1480

# Project-derived light skin (from assets/styles.css: warm paper, forest ink, coral).
PAPER = "#f5f1e8"
SURFACE = "#fffcf6"
PAPER_2 = "#ebe4d5"
INK = "#18251f"
INK_SOFT = "#34463c"
MUTED = "#5b6d63"
ACCENT = "#b3381b"
ACCENT_TINT = "#fbe6dc"
LINK = "#3267c8"
RULE = "#dcd3c2"

SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Microsoft YaHei', 'Noto Sans SC', sans-serif"
SERIF = "'Iowan Old Style', 'Noto Serif SC', 'Songti SC', STSong, Georgia, serif"
MONO = "ui-monospace, 'SF Mono', SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"

ZONE_FILL = "rgba(24,37,31,0.022)"
ZONE_STROKE = "rgba(24,37,31,0.10)"
EXTERNAL_FILL = "rgba(24,37,31,0.03)"
EXTERNAL_STROKE = "rgba(24,37,31,0.34)"
STORE_FILL = "rgba(24,37,31,0.055)"
OPTIONAL_FILL = "rgba(24,37,31,0.02)"
OPTIONAL_STROKE = "rgba(24,37,31,0.30)"


def esc(value: str) -> str:
    return html.escape(value, quote=True)


def text_width(value: str, size: float, *, mono: bool = False) -> float:
    """Conservative width budget: CJK/full-width = 1em; Latin = 0.62em mono / 0.6em sans."""
    width = 0.0
    for ch in value:
        code = ord(ch)
        if code >= 0x2E80 or ch in "“”‘’…—":
            width += 1.0
        elif ch == "·":
            width += 0.62 if mono else 0.6
        else:
            width += (0.62 if mono else 0.60)
    return width * size


def round_up4(value: float) -> int:
    return int(math.ceil(value / 4.0) * 4)


def label_mask_width(value: str, size: float = 8.0, pad: float = 12.0) -> int:
    return round_up4(text_width(value, size, mono=True) + pad)


def text_el(
    x: float,
    y: float,
    value: str,
    *,
    size: float,
    fill: str = INK,
    family: str = SANS,
    weight: int | None = None,
    anchor: str | None = None,
    spacing: str | None = None,
) -> str:
    attrs = [
        f'x="{x}"',
        f'y="{y}"',
        f'font-family="{esc(family)}"',
        f'font-size="{size}"',
        f'fill="{fill}"',
    ]
    if weight is not None:
        attrs.append(f'font-weight="{weight}"')
    if anchor:
        attrs.append(f'text-anchor="{anchor}"')
    if spacing:
        attrs.append(f'letter-spacing="{spacing}"')
    return f'<text {" ".join(attrs)}>{esc(value)}</text>'


def rounded_path(points: Sequence[Tuple[float, float]], radius: float = 8.0) -> str:
    """Orthogonal polyline with quarter-arc (quadratic) corners."""
    if len(points) < 2:
        raise ValueError("need at least two points")
    pts = [(float(x), float(y)) for x, y in points]
    parts = [f"M {pts[0][0]:g} {pts[0][1]:g}"]
    for index in range(1, len(pts) - 1):
        px, py = pts[index - 1]
        cx, cy = pts[index]
        nx, ny = pts[index + 1]
        v1x, v1y = cx - px, cy - py
        v2x, v2y = nx - cx, ny - cy
        len1 = math.hypot(v1x, v1y)
        len2 = math.hypot(v2x, v2y)
        r = min(radius, len1 / 2, len2 / 2)
        bx, by = cx - (v1x / len1) * r, cy - (v1y / len1) * r
        ax, ay = cx + (v2x / len2) * r, cy + (v2y / len2) * r
        parts.append(f"L {bx:g} {by:g}")
        parts.append(f"Q {cx:g} {cy:g} {ax:g} {ay:g}")
    parts.append(f"L {pts[-1][0]:g} {pts[-1][1]:g}")
    return " ".join(parts)


def rounded_rect_outline(x: float, y: float, w: float, h: float, radius: float = 8.0) -> str:
    """Rounded rectangle as a path so the geometry checker does not mistake a zone for a node."""
    r = min(radius, w / 2, h / 2)
    return " ".join(
        [
            f"M {x + r:g} {y:g}",
            f"H {x + w - r:g}",
            f"Q {x + w:g} {y:g} {x + w:g} {y + r:g}",
            f"V {y + h - r:g}",
            f"Q {x + w:g} {y + h:g} {x + w - r:g} {y + h:g}",
            f"H {x + r:g}",
            f"Q {x:g} {y + h:g} {x:g} {y + h - r:g}",
            f"V {y + r:g}",
            f"Q {x:g} {y:g} {x + r:g} {y:g}",
            "Z",
        ]
    )


NODES: List[Dict[str, object]] = [
    # Zone 1 — trigger and coordination
    dict(id="client", x=72, y=276, w=216, h=88, tag="RENDERER", name="DSH Client 事件面",
         subs=["focus / visible / online", "pageshow -> 650ms debounce"], kind="backend"),
    dict(id="host", x=360, y=276, w=248, h=88, tag="DSH HOST", name="DSH Host 调度器",
         subs=["SyncCoordinator · single-flight", "startup · wake · 3min cooldown"], kind="backend"),
    dict(id="sync", x=680, y=276, w=248, h=88, tag="PYTHON", name="sync_repository()",
         subs=["LocalLock · fetch · claim", "direct / archive / rebuild"], kind="focal"),
    dict(id="remote", x=1088, y=276, w=264, h=88, tag="GIT REMOTE", name="GitHub 远端 · origin/main",
         subs=["claims/YYYY-MM-DD · lease 300s", "fetch / push / force-with-lease"], kind="external"),

    # Zone 2 — acquisition, immutable facts, deterministic rebuild, artifacts
    dict(id="direct", x=104, y=548, w=240, h=100, tag="TODAY SOURCE", name="GitHub Trending 直采",
         subs=["urllib.request · retries=2", "regex parse Box-row HTML"], kind="external"),
    dict(id="facts", x=680, y=548, w=256, h=100, tag="SOURCE OF TRUTH", name="不可变日事实",
         subs=["data/daily/YYYY-MM-DD.json", "write_json_exclusive · SHA-256"], kind="focal"),
    dict(id="archive", x=1000, y=548, w=216, h=100, tag="HISTORY SOURCE", name="awesome-trending-repos",
         subs=["shallow mirror · final snapshot", "backfill dates < today"], kind="external"),
    dict(id="aggregate", x=72, y=752, w=216, h=112, tag="PURE REBUILD", name="compute_derived()",
         subs=["latest / series / changes", "manifest · sourceFingerprint"], kind="backend"),
    dict(id="derived", x=384, y=752, w=232, h=112, tag="DERIVED TABLES", name="派生表与增量",
         subs=["starsLatest · deltaSincePrevious", "appearances · avgDailyDelta"], kind="store"),
    dict(id="publish", x=704, y=752, w=240, h=112, tag="DETERMINISTIC", name="build_public_artifacts()",
         subs=["data/views/* · p/ · d/", "feed.* · sitemap · exports"], kind="backend"),
    dict(id="artifacts", x=1040, y=752, w=224, h=112, tag="PUBLIC ARTIFACTS", name="发布产物与视图分片",
         subs=["home · projects/page-001", "day/* · repo/* · static"], kind="store"),

    # Zone 3 — hosting and reading
    dict(id="pages", x=1088, y=1072, w=256, h=104, tag="STATIC HOST", name="GitHub Pages",
         subs=["main -> / · no build step", "HTTPS static delivery"], kind="external"),
    dict(id="browser", x=1088, y=1212, w=256, h=120, tag="NO BUILD", name="浏览器原生前端",
         subs=["app.js · styles.css", "fetch home.json / view shards", "p/ d/ static pages need no JS"], kind="backend"),

    # Zone 4 — optional post-publish enrichment
    dict(id="intros", x=104, y=1096, w=360, h=132, tag="OPTIONAL ENRICH", name="intros.py 中文介绍补全",
         subs=["README + original description", "Chat Completions -> zh", "intros.json · rebuild views"], kind="optional"),
    dict(id="llm", x=632, y=1112, w=288, h=104, tag="OPTIONAL LLM", name="兼容 OpenAI 的模型接口",
         subs=["POST /chat/completions", "timeout 60s · retry / backoff"], kind="external"),
]
NODE_BY_ID: Dict[str, Dict[str, object]] = {str(n["id"]): n for n in NODES}

ZONES: List[Dict[str, object]] = [
    dict(x=56, y=176, w=1328, h=232, label="01 / 触发与协作 · DSH 插件", label_x=80, label_y=186),
    dict(x=56, y=440, w=1328, h=504, label="02 / 采集、事实与确定性重建", label_x=80, label_y=448),
    dict(x=1020, y=976, w=364, h=368, label="03 / 托管与读取", label_x=1044, label_y=988),
    dict(x=56, y=976, w=932, h=368, label="可选分支 / 发布后中文介绍", label_x=80, label_y=988),
]


def node_style(kind: str) -> Tuple[str, str, str, str | None]:
    if kind == "focal":
        return ACCENT_TINT, ACCENT, "1.2", None
    if kind == "store":
        return STORE_FILL, MUTED, "1", None
    if kind == "external":
        return EXTERNAL_FILL, EXTERNAL_STROKE, "1", None
    if kind == "optional":
        return OPTIONAL_FILL, OPTIONAL_STROKE, "1", "4 3"
    return SURFACE, INK, "1", None


def validate_node_text() -> None:
    for node in NODES:
        w = int(node["w"])
        name = str(node["name"])
        if text_width(name, 12) > w - 20:
            raise ValueError(f"name too wide for {node['id']}: {name!r} needs {text_width(name, 12):.1f} > {w - 20}")
        for sub in node["subs"]:
            if text_width(str(sub), 9, mono=True) > w - 24:
                raise ValueError(
                    f"sublabel too wide for {node['id']}: {sub!r} needs "
                    f"{text_width(str(sub), 9, mono=True):.1f} > {w - 24}"
                )
        tag = str(node["tag"])
        if text_width(tag, 7, mono=True) + 14 > w - 16:
            raise ValueError(f"tag too wide for {node['id']}: {tag!r}")


def render_node(node: Dict[str, object]) -> str:
    x, y, w, h = int(node["x"]), int(node["y"]), int(node["w"]), int(node["h"])
    kind = str(node["kind"])
    fill, stroke, sw, dash = node_style(kind)
    tag = str(node["tag"])
    name = str(node["name"])
    subs: Iterable[str] = node["subs"]  # type: ignore[assignment]
    chip_w = round_up4(text_width(tag, 7, mono=True) + 10)
    tag_color = ACCENT if kind == "focal" else MUTED
    name_color = INK
    sub_color = MUTED if kind != "focal" else INK_SOFT
    lines: List[str] = []
    lines.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{PAPER}"/>')
    dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
    lines.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="{sw}"{dash_attr}/>'
    )
    lines.append(
        f'<rect x="{x + 8}" y="{y + 8}" width="{chip_w}" height="12" rx="2" '
        f'fill="none" stroke="{stroke}" stroke-opacity="0.55" stroke-width="0.8"/>'
    )
    lines.append(
        text_el(x + 8 + chip_w / 2, y + 16, tag, size=7, fill=tag_color, family=MONO, anchor="middle", spacing="0.08em")
    )
    lines.append(text_el(x + w / 2, y + 42, name, size=12, fill=name_color, family=SANS, weight=600, anchor="middle"))
    first_sub_y = y + (60 if h <= 104 else 62)
    for index, sub in enumerate(subs):
        lines.append(
            text_el(x + w / 2, first_sub_y + index * 16, str(sub), size=9, fill=sub_color, family=MONO, anchor="middle")
        )
    return "\n".join(lines)


def arrow(
    *,
    path: str | None = None,
    line: Tuple[float, float, float, float] | None = None,
    variant: str = "default",
) -> str:
    if variant == "accent":
        color, width, dash, marker = ACCENT, "1.5", None, "arrow-accent"
    elif variant == "link":
        color, width, dash, marker = LINK, "1.2", None, "arrow-link"
    elif variant == "link-dashed":
        color, width, dash, marker = LINK, "1.0", "5 4", "arrow-link"
    elif variant == "dashed":
        color, width, dash, marker = MUTED, "1.0", "5 4", "arrow"
    else:
        color, width, dash, marker = MUTED, "1.2", None, "arrow"
    dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
    common = f'fill="none" stroke="{color}" stroke-width="{width}"{dash_attr} marker-end="url(#{marker})"'
    if path is not None:
        return f'<path d="{path}" {common}/>'
    if line is None:
        raise ValueError("arrow needs a path or line")
    x1, y1, x2, y2 = line
    return f'<line x1="{x1:g}" y1="{y1:g}" x2="{x2:g}" y2="{y2:g}" {common}/>'


def label_above(text: str, cx: float, line_y: float, *, color: str = INK_SOFT) -> str:
    mask_w = label_mask_width(text)
    x = round_up4(cx - mask_w / 2)
    y = line_y - 20
    return "\n".join(
        [
            f'<rect x="{x}" y="{y:g}" width="{mask_w}" height="12" rx="2" fill="{PAPER}"/>',
            text_el(x + mask_w / 2, line_y - 11, text, size=8, fill=color, family=MONO, anchor="middle", spacing="0.06em"),
        ]
    )


def label_beside(text: str, line_x: float, top: float, *, side: str = "right", color: str = INK_SOFT) -> str:
    mask_w = label_mask_width(text)
    if side == "right":
        x = line_x + 8
    else:
        x = line_x - 8 - mask_w
    return "\n".join(
        [
            f'<rect x="{x:g}" y="{top:g}" width="{mask_w}" height="12" rx="2" fill="{PAPER}"/>',
            text_el(x + mask_w / 2, top + 9, text, size=8, fill=color, family=MONO, anchor="middle", spacing="0.06em"),
        ]
    )


def zone_heading(value: str, x: int, y: int) -> str:
    mask_w = round_up4(text_width(value, 14) + 16)
    return "\n".join(
        [
            f'<rect x="{x}" y="{y}" width="{mask_w}" height="20" rx="2" fill="{PAPER}"/>',
            text_el(x + 8, y + 15, value, size=14, fill=INK_SOFT, family=SANS, weight=600),
        ]
    )


def build_svg() -> str:
    validate_node_text()
    parts: List[str] = []
    parts.append(
        f'<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" role="img" '
        f'aria-labelledby="{SLUG}-title {SLUG}-desc">'
    )
    parts.append(f'<title id="{SLUG}-title">热榜日报 · 从 DSH 唤醒到静态站点的确定性架构</title>')
    parts.append(
        f'<desc id="{SLUG}-desc">技术架构图：DSH 插件触发 Python 同步，Git 认领协调双机，'
        '不可变日事实驱动派生表、页面分片与静态站点，发布后可选用模型补全中文介绍。</desc>'
    )
    parts.append("<defs>")
    parts.append(
        f'<marker id="arrow" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
        f'<polygon points="0 0, 8 3, 0 6" fill="{MUTED}"/></marker>'
    )
    parts.append(
        f'<marker id="arrow-accent" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
        f'<polygon points="0 0, 8 3, 0 6" fill="{ACCENT}"/></marker>'
    )
    parts.append(
        f'<marker id="arrow-link" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
        f'<polygon points="0 0, 8 3, 0 6" fill="{LINK}"/></marker>'
    )
    parts.append("</defs>")

    # Paper
    parts.append(f'<rect width="100%" height="100%" fill="{PAPER}"/>')

    # Title block
    parts.append(
        text_el(56, 44, "GITHUB TRENDING DAILY  /  TECHNICAL ARCHITECTURE  /  REV 34990d9", size=9, fill=MUTED, family=MONO, spacing="0.16em")
    )
    parts.append(
        text_el(1384, 44, "2026-12-17 · 15 NODES · 4 ZONES", size=9, fill=MUTED, family=MONO, anchor="end", spacing="0.16em")
    )
    parts.append(
        text_el(56, 102, "热榜日报：从 DSH 唤醒到静态站点的确定性架构", size=40, fill=INK, family=SERIF, weight=400)
    )
    parts.append(
        text_el(
            56,
            136,
            "DSH 插件回答“何时同步”，Python 标准库流水线回答“如何发布”；Git 同时是双机协调介质与 Pages 发布通道。",
            size=15,
            fill=INK_SOFT,
            family=SANS,
        )
    )
    parts.append(
        text_el(
            56,
            158,
            "单一事实源：今日只直采、历史只补缺口、日文件只写一次；派生表、视图、静态页与导出全部重算。",
            size=15,
            fill=MUTED,
            family=SANS,
        )
    )

    # Zones
    for zone in ZONES:
        parts.append(
            f'<rect x="{zone["x"]}" y="{zone["y"]}" width="{zone["w"]}" height="{zone["h"]}" rx="8" '
            f'fill="{ZONE_FILL}"/>'
        )
        parts.append(
            f'<path d="{rounded_rect_outline(float(zone["x"]), float(zone["y"]), float(zone["w"]), float(zone["h"]))}" '
            f'fill="none" stroke="{ZONE_STROKE}" stroke-width="0.8"/>'
        )
    for zone in ZONES:
        parts.append(zone_heading(str(zone["label"]), int(zone["label_x"]), int(zone["label_y"])))

    # Arrows (behind labels and nodes)
    parts.append(arrow(line=(288, 320, 360, 320)))
    parts.append(arrow(line=(608, 320, 680, 320)))
    parts.append(arrow(line=(928, 320, 1088, 320), variant="link"))
    parts.append(arrow(path=rounded_path([(720, 364), (720, 484), (224, 484), (224, 548)]), variant="link"))
    parts.append(arrow(path=rounded_path([(880, 364), (880, 508), (1108, 508), (1108, 548)]), variant="link"))
    parts.append(arrow(line=(808, 364, 808, 548), variant="accent"))
    parts.append(arrow(path=rounded_path([(720, 648), (720, 704), (180, 704), (180, 752)])))
    parts.append(arrow(line=(288, 808, 384, 808)))
    parts.append(arrow(line=(616, 808, 704, 808)))
    parts.append(arrow(line=(944, 808, 1040, 808)))
    parts.append(arrow(line=(1240, 752, 1240, 364), variant="link"))
    parts.append(arrow(line=(1320, 364, 1320, 1072), variant="link"))
    parts.append(arrow(line=(1216, 1176, 1216, 1212), variant="link"))
    parts.append(arrow(path=rounded_path([(1088, 864), (1088, 960), (360, 960), (360, 1096)]), variant="dashed"))
    parts.append(arrow(line=(464, 1164, 632, 1164), variant="link-dashed"))

    # Arrow labels (opaque paper masks)
    parts.append(label_above("RPC TRIGGER", 324, 320))
    parts.append(label_above("SPAWN CLI", 644, 320))
    parts.append(label_above("FETCH / CLAIM / PUSH", 1008, 320, color=LINK))
    parts.append(label_above("GET /TRENDING", 520, 484, color=LINK))
    parts.append(label_above("BACKFILL HISTORY", 994, 508, color=LINK))
    parts.append(label_beside("WRITE EXCLUSIVE", 808, 432, side="right", color=ACCENT))
    parts.append(label_above("READ ALL DAILIES", 460, 704))
    parts.append(label_above("WRITE DERIVED", 336, 808))
    parts.append(label_above("PASS TABLES", 660, 808))
    parts.append(label_above("VIEWS + SITE", 992, 808))
    parts.append(label_beside("COMMIT + PUSH", 1240, 408, side="left", color=LINK))
    parts.append(label_beside("MAIN -> PAGES", 1320, 980, side="right", color=LINK))
    parts.append(label_beside("HTTPS", 1216, 1188, side="right", color=LINK))
    parts.append(label_above("POST-PUBLISH (OPTIONAL)", 780, 960, color=MUTED))
    parts.append(label_above("CHAT COMPLETIONS", 548, 1164, color=LINK))

    # Nodes
    for node in NODES:
        parts.append(render_node(node))

    # Legend
    parts.append(f'<line x1="56" y1="1372" x2="1384" y2="1372" stroke="rgba(24,37,31,0.16)" stroke-width="0.8"/>')
    parts.append(text_el(56, 1399, "LEGEND", size=8, fill=MUTED, family=MONO, spacing="0.18em"))

    def legend_box(x: int, fill: str, stroke: str, dash: str | None = None) -> str:
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        return f'<rect x="{x}" y="1388" width="16" height="12" rx="2" fill="{fill}" stroke="{stroke}" stroke-width="1"{dash_attr}/>'

    parts.append(legend_box(132, ACCENT_TINT, ACCENT))
    parts.append(text_el(156, 1399, "核心写入点", size=12, fill=INK_SOFT, family=SANS))
    parts.append(legend_box(248, SURFACE, INK))
    parts.append(text_el(272, 1399, "确定性处理", size=12, fill=INK_SOFT, family=SANS))
    parts.append(legend_box(376, STORE_FILL, MUTED))
    parts.append(text_el(400, 1399, "持久化产物", size=12, fill=INK_SOFT, family=SANS))
    parts.append(legend_box(504, EXTERNAL_FILL, EXTERNAL_STROKE))
    parts.append(text_el(528, 1399, "外部系统", size=12, fill=INK_SOFT, family=SANS))
    parts.append(legend_box(608, OPTIONAL_FILL, OPTIONAL_STROKE, "4 3"))
    parts.append(text_el(632, 1399, "可选路径", size=12, fill=INK_SOFT, family=SANS))
    parts.append(
        f'<line x1="720" y1="1394" x2="748" y2="1394" stroke="{MUTED}" stroke-width="1.2" marker-end="url(#arrow)"/>'
    )
    parts.append(text_el(756, 1399, "主链路", size=12, fill=INK_SOFT, family=SANS))
    parts.append(
        f'<line x1="824" y1="1394" x2="852" y2="1394" stroke="{MUTED}" stroke-width="1.0" stroke-dasharray="5 4" marker-end="url(#arrow)"/>'
    )
    parts.append(text_el(860, 1399, "可选 / 异步", size=12, fill=INK_SOFT, family=SANS))
    parts.append(
        f'<line x1="964" y1="1394" x2="992" y2="1394" stroke="{LINK}" stroke-width="1.2" marker-end="url(#arrow-link)"/>'
    )
    parts.append(text_el(1000, 1399, "HTTP / Git 外部调用", size=12, fill=INK_SOFT, family=SANS))

    # Footer
    parts.append(f'<line x1="56" y1="1432" x2="1384" y2="1432" stroke="rgba(24,37,31,0.10)" stroke-width="0.8"/>')
    parts.append(
        text_el(56, 1454, "SOURCE  automation/trending_daily/*.py · plugin/*.js · assets/app.js · commit 34990d9", size=9, fill=MUTED, family=MONO)
    )
    parts.append(
        text_el(1384, 1454, "DIAGRAM DESIGN  project-derived light skin · system fonts · no JS", size=9, fill=MUTED, family=MONO, anchor="end")
    )

    parts.append("</svg>")
    return "\n".join(parts)


def build_html(svg: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="description" content="热榜日报（GitHub Trending Daily）静态技术架构图：DSH 触发、Git 双机认领、不可变事实、确定性重建与按页分片交付。">
  <title>热榜日报 · 技术架构</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; }}
    :root {{
      --paper: {PAPER};
      --paper-2: {PAPER_2};
      --surface: {SURFACE};
      --ink: {INK};
      --ink-soft: {INK_SOFT};
      --muted: {MUTED};
      --accent: {ACCENT};
      --link: {LINK};
      --rule: {RULE};
      --font-sans: {SANS};
      --font-serif: {SERIF};
      --font-mono: {MONO};
    }}
    html {{ background: var(--paper); }}
    body {{ margin: 0; color: var(--ink); background: var(--paper); font-family: var(--font-sans); -webkit-font-smoothing: antialiased; }}
    .page {{ max-width: 1504px; margin: 0 auto; padding: 24px 32px 40px; }}
    .diagram-container {{ width: 100%; overflow-x: auto; }}
    svg {{ display: block; width: 100%; min-width: {W}px; height: auto; }}
    .notes {{ display: grid; grid-template-columns: 1.15fr 1fr 0.95fr; gap: 16px; margin-top: 24px; }}
    .note {{ background: var(--surface); border: 1px solid var(--rule); border-radius: 6px; padding: 20px 22px; }}
    .note .eyebrow {{ margin: 0 0 10px; font-family: var(--font-mono); font-size: 10px; font-weight: 500; letter-spacing: 0.16em; color: var(--muted); }}
    .note h2 {{ display: flex; align-items: center; gap: 8px; margin: 0 0 10px; font-size: 16px; font-weight: 600; letter-spacing: -0.005em; }}
    .dot {{ width: 7px; height: 7px; border-radius: 50%; flex: 0 0 auto; background: var(--accent); }}
    .dot.ink {{ background: var(--ink); }}
    .dot.muted {{ background: var(--muted); }}
    .note p {{ margin: 0; color: var(--ink-soft); font-size: 14px; line-height: 1.7; }}
    .note code {{ font-family: var(--font-mono); font-size: 0.86em; color: var(--ink); background: var(--paper-2); padding: 1px 4px; border-radius: 3px; }}
    .colophon {{ display: flex; justify-content: space-between; gap: 16px; flex-wrap: wrap; margin-top: 24px; padding-top: 16px; border-top: 1px solid var(--rule); color: var(--muted); font-family: var(--font-mono); font-size: 11px; line-height: 1.65; }}
    @media (max-width: 900px) {{ .notes {{ grid-template-columns: 1fr; }} .page {{ padding: 16px 16px 28px; }} }}
    @media print {{ .diagram-container {{ overflow-x: visible; }} svg {{ min-width: 0; }} .notes {{ grid-template-columns: 1fr 1fr 1fr; }} }}
  </style>
</head>
<body>
  <main class="page">
    <div class="diagram-container">
{svg}
    </div>

    <section class="notes" aria-label="实现注记">
      <article class="note">
        <p class="eyebrow">DETERMINISTIC GATES</p>
        <h2><span class="dot"></span>确定性闸门</h2>
        <p><code>verify</code> 从日事实全量重算派生表、页面视图与静态产物并逐字节比对；中文介绍登记表同时校验格式与覆盖率。测试覆盖 HTML 解析、全量重算、临时 Git 远端的双机场景、视图载荷预算与插件调度。</p>
      </article>
      <article class="note">
        <p class="eyebrow">FAILURE SEMANTICS</p>
        <h2><span class="dot ink"></span>失败语义</h2>
        <p><code>LocalLock</code> 跨进程互斥；<code>claims/DATE</code> 租约 300 秒，过期用 <code>--force-with-lease</code> 原子接管；推送冲突远端优先；直采失败仍可发布历史并标记 <code>partial</code>；无变化不产生提交。</p>
      </article>
      <article class="note">
        <p class="eyebrow">PAYLOAD BY PAGE</p>
        <h2><span class="dot muted"></span>按页交付</h2>
        <p>首屏只取 <code>home.json</code>；工程图谱滚动到视口才取 <code>page-001</code> 与索引；搜索、排序、加载更多才取文本语料；日期与项目档案只取各自分片，静态项目页与日期页无 JS 也可阅读。</p>
      </article>
    </section>

    <div class="colophon">
      <span>事实来源：commit 34990d9d1d5ec9383a992b0e15162aa2cb112fba · automation/trending_daily/ · plugin/ · assets/app.js</span>
      <span>Archify candidate → Diagram Design static plate · project-derived light skin · offline system fonts</span>
    </div>
  </main>
</body>
</html>
"""


def main() -> None:
    svg = build_svg()
    OUT.write_text(build_html(svg), encoding="utf-8", newline="\n")
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes, viewBox {W}x{H})")


if __name__ == "__main__":
    main()
