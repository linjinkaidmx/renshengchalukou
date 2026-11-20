"""站外搜索兜底：知乎 CLI 不可用或额度用尽时，从公开搜索抓真实经历长文。

与 backend/app/core/web_fallback.py 同一套策略，但只用标准库（skill 运行环境
不保证有 httpx）。任何一步失败都返回空列表，由调用方继续降级，不抛异常。
"""

from __future__ import annotations

import gzip
import hashlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

SEARCH_ENDPOINT = "https://www.baidu.com/s"
HOME_ENDPOINT = "https://www.baidu.com/"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Accept-Encoding": "gzip",
    "Referer": HOME_ENDPOINT,
}

SKIP_HOST_FRAGMENTS = (
    "baidu.com/link", "top.baidu.com", "recommend_list", "nourl",
    "bilibili.com", "douyin.com", "youtube.com", "iqiyi.com", "youku.com",
)

PUNCT = "，。！？、：；,.!?:;\"'“”‘’|｜-—"
PAGE_NOISE = ("百度一下", "百度首页", "登录", "搜索", "复制", "打开App查看", "关注")
# 营销/法律咨询类落地页，对故事写作没有价值
AD_MARKERS = (
    "联系电话", "咨询电话", "免费咨询", "为您提供", "律师团队", "加微信",
    "扫码关注", "点击关注", "广告", "报名热线", "服务热线",
)

SEARCH_INTERVAL = 2.0
RETRY_INTERVAL = 3.0
FETCH_INTERVAL = 0.35
TIMEOUT = 8.0
MAX_WORKERS = 4

_lock = threading.Lock()
_last_request_at = 0.0


def _throttle(min_interval: float) -> None:
    global _last_request_at
    with _lock:
        wait = min_interval - (time.time() - _last_request_at)
        if wait > 0:
            time.sleep(wait)
        _last_request_at = time.time()


def _get(url: str, timeout: float = TIMEOUT) -> str:
    request = Request(url, headers=HEADERS)
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - 固定目标站点
        raw = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        charset = response.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, "replace")


def _clean(raw: str) -> str:
    text = re.sub(r"(?s)<[^>]+>", "", raw)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _looks_like_prose(text: str) -> bool:
    """挡掉把 JS/CSS 当正文的页面（例如公众号页面的内联脚本）和营销落地页。"""
    if not text:
        return False
    if len(text) > 60000:
        return False
    cjk = len(re.findall(r"[\u4e00-\u9fa5]", text))
    if len(text) < 200 or cjk / len(text) < 0.3:
        return False
    code_marks = ("function(", "=>", "this.", "var ", "document.", "window.", "undefined")
    if sum(text.count(mark) for mark in code_marks) >= 2:
        return False
    head = text[:600]
    return sum(1 for marker in AD_MARKERS if marker in head) < 2


def _extract_article_text(html: str) -> str:
    """按段落抽正文：先取 <p>，不足时退到 <article> / 常见正文容器的整块文本。"""
    html = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    paragraphs = [
        _clean(block)
        for block in re.findall(r"<p[^>]*>(.*?)</p>", html, re.S)
    ]
    paragraphs = [p for p in paragraphs if len(p) >= 20]
    joined = "\n".join(paragraphs)
    if len(joined) >= 200:
        return joined

    for pattern in (
        r"(?is)<article[^>]*>(.*?)</article>",
        r'(?is)<div[^>]+(?:id|class)="[^"]*(?:article|content|post|rich_media)[^"]*"[^>]*>(.*?)</div>',
    ):
        match = re.search(pattern, html)
        if not match:
            continue
        body = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", match.group(1))
        body = re.sub(r"(?is)<br\s*/?>|</p>|</div>", "\n", body)
        text = _clean(body.replace("\n", " \n "))
        lines = [line.strip() for line in text.split("\n") if len(line.strip()) >= 20]
        candidate = "\n".join(lines)
        if len(candidate) > len(joined):
            joined = candidate
    return joined


def _trim_boilerplate(content: str, title: str) -> str:
    text = content
    for _ in range(8):
        stripped = False
        for noise in PAGE_NOISE:
            if text.startswith(noise):
                text = text[len(noise):]
                stripped = True
        if not stripped:
            break
    text = text.lstrip()

    if not title:
        return text.strip()

    escaped = re.escape(PUNCT)
    chars = [c for c in re.sub(rf"[{escaped}\s]", "", title)]
    matched_head = False
    for width in (len(chars), 8):
        probe = chars[:width]
        if not probe:
            continue
        pattern = "".join(re.escape(c) + rf"[{escaped}]?" for c in probe)
        match = re.match(pattern, text)
        if match:
            text = text[match.end():]
            matched_head = True
            break

    if matched_head:
        text = text.lstrip(" " + PUNCT + "\u3000\n\r\t")
        author = re.match(rf"[^{escaped}\s]{{1,16}}\s+", text)
        if author:
            text = text[author.end():]
    return text.strip()


def _parse_results(html: str) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    marks = list(re.finditer(r'mu="(https?://[^"]+)"', html))
    for index, mark in enumerate(marks):
        url = unescape(mark.group(1))
        if any(fragment in url for fragment in SKIP_HOST_FRAGMENTS):
            continue
        end = marks[index + 1].start() if index + 1 < len(marks) else len(html)
        chunk = html[mark.end():end]
        title = re.search(r"<h3[^>]*>(.*?)</h3>", chunk, re.S)
        results.append({"url": url, "title": _clean(title.group(1)) if title else ""})

    if results:
        return results

    for href, title_html in re.findall(
        r'<h3[^>]*>\s*<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>', html, re.S
    ):
        url = unescape(href)
        if any(fragment in url for fragment in SKIP_HOST_FRAGMENTS):
            continue
        results.append({"url": url, "title": _clean(title_html)})
    return results


def _search_once(query: str, limit: int) -> list[dict[str, str]]:
    """搜一次；空结果通常是被限流，退避后重试一轮。"""
    url = SEARCH_ENDPOINT + "?" + "wd=" + _quote(query)
    for attempt in range(2):
        _throttle(SEARCH_INTERVAL if attempt == 0 else RETRY_INTERVAL)
        try:
            html = _get(url, timeout=10.0)
        except Exception:
            continue
        results = _parse_results(html)[:limit]
        if results:
            return results
    return []


def _quote(value: str) -> str:
    from urllib.parse import quote

    return quote(value, safe="")


def _fetch_article(item: dict[str, str]) -> dict[str, Any] | None:
    url = item.get("url") or ""
    if not url:
        return None
    _throttle(FETCH_INTERVAL)
    try:
        html = _get(url)
    except Exception:
        return None
    content = _trim_boilerplate(_extract_article_text(html), item.get("title") or "")
    if len(content) < 200 or not _looks_like_prose(content):
        return None
    host = urlparse(url).netloc
    return {
        "id": "web-" + hashlib.md5(url.encode("utf-8")).hexdigest()[:16],
        "title": item.get("title") or content[:30],
        "author": host,
        "url": url,
        "content": content,
    }


LAST_DIAGNOSTIC: dict[str, Any] = {"queries": [], "search_hits": 0, "fetched": 0, "kept": 0}


def search_web_fallback(
    queries: list[str],
    count: int,
    *,
    per_query: int = 6,
    min_length: int = 200,
    max_queries: int = 4,
) -> list[dict[str, Any]]:
    """按检索词取站外长文；取不到就返回空列表。"""
    LAST_DIAGNOSTIC.update({"queries": [], "search_hits": 0, "fetched": 0, "kept": 0})
    if count <= 0 or not queries:
        return []

    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    tried: list[dict[str, Any]] = []
    for query in queries[:max_queries]:
        hits = _search_once(query, per_query)
        tried.append({"query": str(query)[:60], "hits": len(hits)})
        for item in hits:
            url = item.get("url") or ""
            if not url or url in seen:
                continue
            seen.add(url)
            candidates.append(item)
        # 一轮结果就够抓了，避免过度请求
        if len(candidates) >= per_query + 2:
            break

    LAST_DIAGNOSTIC["queries"] = tried
    LAST_DIAGNOSTIC["search_hits"] = len(candidates)
    if not candidates:
        return []

    stories: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for story in pool.map(_fetch_article, candidates[: per_query + 4]):
            LAST_DIAGNOSTIC["fetched"] += 1
            if not story or len(story["content"]) < min_length:
                continue
            stories.append(story)
            if len(stories) >= count:
                break
    LAST_DIAGNOSTIC["kept"] = len(stories)
    return stories
