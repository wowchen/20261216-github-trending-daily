"""Fetch and parse the live GitHub Trending daily page (today's fact)."""
from __future__ import annotations

import html as html_lib
import re
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from .models import SOURCE_DIRECT, normalize_repo
from .util import ensure_utc, iso_utc


class DirectFetchError(RuntimeError):
    """GitHub Trending could not be reached or its HTML was not recognized."""


_ARTICLE_RE = re.compile(
    r'<article\b(?=[^>]*\bclass="[^"]*\bBox-row\b[^"]*")[^>]*>(.*?)</article>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
_COUNT_TOKEN_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*([kKmM]?)")


def _plain_text(fragment: str) -> str:
    text = _TAG_RE.sub(" ", fragment)
    text = html_lib.unescape(text)
    return _SPACE_RE.sub(" ", text).strip()


def parse_count(text: str) -> Optional[int]:
    """Parse GitHub's display counts: 12,345 / 1.2k / 3M."""
    if not text:
        return None
    match = _COUNT_TOKEN_RE.search(text.replace("\u00a0", " "))
    if not match:
        return None
    number = float(match.group(1).replace(",", ""))
    suffix = match.group(2).lower()
    multiplier = 1_000_000 if suffix == "m" else 1_000 if suffix == "k" else 1
    return int(number * multiplier)


def _anchor_text(block: str, href_pattern: str) -> Optional[str]:
    pattern = re.compile(
        r'<a\b[^>]*\bhref="' + href_pattern + r'"[^>]*>(.*?)</a>',
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(block)
    return match.group(1) if match else None


def parse_trending_html(html: str, fetched_at: Optional[str] = None) -> List[Dict[str, Any]]:
    """Return normalized repositories in the order shown by GitHub."""
    if not isinstance(html, str) or not html:
        raise DirectFetchError("GitHub Trending returned an empty document")
    fetched = fetched_at or iso_utc()
    blocks = _ARTICLE_RE.findall(html)
    if not blocks:
        raise DirectFetchError(
            "No repository rows were found in the GitHub Trending page (page layout changed or rate limited)"
        )
    repos: List[Dict[str, Any]] = []
    for position, block in enumerate(blocks, start=1):
        heading = re.search(r"<h[12]\b[^>]*>(.*?)</h[12]>", block, re.IGNORECASE | re.DOTALL)
        link = re.search(r'<a\b[^>]*\bhref="/([^/"?]+)/([^/"?]+)/?"', heading.group(1) if heading else "", re.IGNORECASE)
        if not link:
            raise DirectFetchError(f"Trending row #{position} has no owner/repository link")
        owner, name = html_lib.unescape(link.group(1)), html_lib.unescape(link.group(2))
        description_match = re.search(r"<p\b[^>]*>(.*?)</p>", block, re.IGNORECASE | re.DOTALL)
        description = _plain_text(description_match.group(1)) if description_match else ""
        language_match = re.search(
            r'<span\b[^>]*itemprop="programmingLanguage"[^>]*>(.*?)</span>',
            block,
            re.IGNORECASE | re.DOTALL,
        )
        language = _plain_text(language_match.group(1)) if language_match else None
        stars_anchor = _anchor_text(block, r"/[^/\"?]+/[^/\"?]+/stargazers")
        forks_anchor = _anchor_text(block, r"/[^/\"?]+/[^/\"?]+/forks")
        stars = parse_count(_plain_text(stars_anchor)) if stars_anchor is not None else None
        forks = parse_count(_plain_text(forks_anchor)) if forks_anchor is not None else None
        if stars is None:
            raise DirectFetchError(f"Trending row #{position} ({owner}/{name}) has no star count")
        today_match = re.search(
            r'<span\b[^>]*class="[^"]*float-sm-right[^"]*"[^>]*>(.*?)</span>',
            block,
            re.IGNORECASE | re.DOTALL,
        )
        stars_today = parse_count(_plain_text(today_match.group(1))) if today_match else None
        raw = {
            "owner": owner,
            "name": name,
            "description": description,
            "language": language,
            "stars": stars,
            "forks": forks if forks is not None else 0,
            "starsToday": stars_today if stars_today is not None else 0,
            "rank": position,
            "url": f"https://github.com/{owner}/{name}",
            "fetchedAt": fetched,
            "source": "github-trending",
        }
        try:
            repos.append(normalize_repo(raw, position, SOURCE_DIRECT))
        except Exception as exc:
            raise DirectFetchError(f"Trending row #{position} is malformed: {exc}") from exc
    keys = [repo["key"] for repo in repos]
    if len(keys) != len(set(keys)):
        raise DirectFetchError("GitHub Trending returned duplicate repositories")
    return repos


def fetch_trending_html(config: Dict[str, Any]) -> str:
    direct = config["direct"]
    url = direct["url"]
    timeout = float(direct.get("timeoutSeconds", 30))
    retries = int(direct.get("retries", 2))
    delay = float(direct.get("retryDelaySeconds", 2))
    headers = {
        "User-Agent": direct.get("userAgent", "GitHubTrendingDaily/1.0"),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "identity",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    last_error: Optional[BaseException] = None
    for attempt in range(retries + 1):
        try:
            request = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = getattr(response, "status", 200)
                if status != 200:
                    raise DirectFetchError(f"GitHub Trending returned HTTP {status}")
                charset = response.headers.get_content_charset() or "utf-8"
                body = response.read()
                return body.decode(charset, errors="replace")
        except (urllib.error.URLError, TimeoutError, OSError, DirectFetchError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(delay)
    raise DirectFetchError(f"Unable to fetch GitHub Trending after {retries + 1} attempt(s): {last_error}")


def fetch_direct_repos(
    config: Dict[str, Any],
    now: Optional[datetime] = None,
    *,
    opener: Optional[Callable[[Dict[str, Any]], str]] = None,
) -> Tuple[List[Dict[str, Any]], str]:
    """Fetch today's direct snapshot; return (normalized repos, fetchedAt UTC)."""
    html = (opener or fetch_trending_html)(config)
    fetched_at = iso_utc(ensure_utc(now))
    repos = parse_trending_html(html, fetched_at=fetched_at)
    return repos, fetched_at


def build_direct_selection(config: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "policy": "live-github-trending",
        "url": config["direct"]["url"],
        "since": "daily",
        "note": "当天从 GitHub Trending 页面直接采集；历史日期不回写 GitHub。",
    }

