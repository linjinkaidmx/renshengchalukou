"""站外搜索兜底：知乎 CLI 不可用或额度用尽时，从公开搜索里取真实经历长文。

设计取舍：
- 只做兜底，不替代知乎检索；调用方在实时源不足时才用。
- 搜索用百度网页搜索（免 key、中文结果好），正文靠抓详情页后按段落抽文本。
- 抓取天然会失败（反爬、失效链接），所以整条链路任何一步失败都只返回空列表，
  由调用方继续降级到本地语料，不抛异常、不阻塞主流程。
- 输出结构与 search_agent._search_cli 一致，便于共用后续过滤与打分。
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from typing import Any
from urllib.parse import urlparse

SEARCH_ENDPOINT = "https://www.baidu.com/s"
HOME_ENDPOINT = "https://www.baidu.com/"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": HOME_ENDPOINT,
}

# 百度自家跳转页、视频站等拿不到可用正文的域名
SKIP_HOST_FRAGMENTS = (
    "baidu.com/link",
    "top.baidu.com",
    "recommend_list",
    "nourl",
    "bilibili.com",
    "douyin.com",
    "youtube.com",
    "iqiyi.com",
    "youku.com",
)

MIN_INTERVAL_SECONDS = 1.2
FETCH_INTERVAL_SECONDS = 0.35
FETCH_TIMEOUT = 8.0
SEARCH_TIMEOUT = 10.0
MAX_WORKERS = 4

_lock = threading.Lock()
_last_request_at = 0.0
_client: Any = None


def _get_client() -> Any:
    """复用连接；httpx.Client 线程安全，可用作全局单例。"""
    global _client
    if _client is None:
        import httpx

        _client = httpx.Client(
            timeout=FETCH_TIMEOUT,
            follow_redirects=True,
            headers=HEADERS,
        )
    return _client


def _throttle(min_interval: float = MIN_INTERVAL_SECONDS) -> None:
    """对同一站点保持最小请求间隔，降低被反爬的概率。"""
    global _last_request_at
    with _lock:
        wait = min_interval - (time.time() - _last_request_at)
        if wait > 0:
            time.sleep(wait)
        _last_request_at = time.time()


def _clean_text(raw: str) -> str:
    text = re.sub(r"(?s)<[^>]+>", "", raw)
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_article_text(html: str) -> str:
    """按段落抽正文：先取 <p>，不足时退到 <article> / 常见正文容器的整块文本。"""
    html = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    paragraphs: list[str] = []
    for block in re.findall(r"<p[^>]*>(.*?)</p>", html, re.S):
        text = _clean_text(block)
        if len(text) >= 20:
            paragraphs.append(text)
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
        text = _clean_text(body.replace("\n", " \n "))
        lines = [line.strip() for line in text.split("\n") if len(line.strip()) >= 20]
        candidate = "\n".join(lines)
        if len(candidate) > len(joined):
            joined = candidate
    return joined


_PAGE_NOISE = ("百度一下", "百度首页", "登录", "搜索", "复制", "打开App查看", "关注")
_PUNCT = "，。！？、：；,.!?:;\"'“”‘’|｜-—"
_AD_MARKERS = (
    "联系电话", "咨询电话", "免费咨询", "为您提供", "律师团队", "加微信",
    "扫码关注", "点击关注", "报名热线", "服务热线",
)


def _looks_like_prose(text: str) -> bool:
    """挡掉把 JS/CSS 当正文的页面和营销落地页。"""
    if not text or len(text) > 60000:
        return False
    cjk = len(re.findall(r"[\u4e00-\u9fa5]", text))
    if len(text) < 200 or cjk / len(text) < 0.3:
        return False
    code_marks = ("function(", "=>", "this.", "var ", "document.", "window.", "undefined")
    if sum(text.count(mark) for mark in code_marks) >= 2:
        return False
    head = text[:600]
    return sum(1 for marker in _AD_MARKERS if marker in head) < 2


def _trim_boilerplate(content: str, title: str) -> str:
    """去掉详情页顶部的站内导航、标题回显和作者署名。

    百度给的标题用半角标点、页面正文用全角，所以匹配时允许字间插入标点。
    """
    text = content
    for _ in range(8):
        stripped = False
        for noise in _PAGE_NOISE:
            if text.startswith(noise):
                text = text[len(noise):]
                stripped = True
        if not stripped:
            break
    text = text.lstrip()

    if not title:
        return text.strip()

    escaped_punct = re.escape(_PUNCT)
    chars = [c for c in re.sub(rf"[{escaped_punct}\s]", "", title)]
    matched_head = False
    for width in (len(chars), 8):
        probe = chars[:width]
        if not probe:
            continue
        pattern = "".join(re.escape(c) + rf"[{escaped_punct}]?" for c in probe)
        match = re.match(pattern, text)
        if match:
            text = text[match.end():]
            matched_head = True
            break

    if matched_head:
        text = text.lstrip(" " + _PUNCT + "\u3000\n\r\t")
        # 标题后面常紧跟站点/作者署名，跳到下一个空白（含换行）
        author_match = re.match(rf"[^{escaped_punct}\s]{{1,16}}\s+", text)
        if author_match:
            text = text[author_match.end():]
    return text.strip()


def _parse_results(html: str) -> list[dict[str, str]]:
    """两种解析并存：mu 属性给真实 URL，h3 块给标题，缺失时退回 h3 链接。"""
    results: list[dict[str, str]] = []
    marks = list(re.finditer(r'mu="(https?://[^"]+)"', html))
    for index, mark in enumerate(marks):
        url = unescape(mark.group(1))
        if any(fragment in url for fragment in SKIP_HOST_FRAGMENTS):
            continue
        chunk_end = marks[index + 1].start() if index + 1 < len(marks) else len(html)
        chunk = html[mark.end():chunk_end]
        title_match = re.search(r"<h3[^>]*>(.*?)</h3>", chunk, re.S)
        results.append({
            "url": url,
            "title": _clean_text(title_match.group(1)) if title_match else "",
        })

    if results:
        return results

    # 兜底：直接从 h3 里取链接（部分结果页没有 mu 属性）
    for href, title_html in re.findall(
        r'<h3[^>]*>\s*<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>', html, re.S
    ):
        url = unescape(href)
        if any(fragment in url for fragment in SKIP_HOST_FRAGMENTS):
            continue
        results.append({"url": url, "title": _clean_text(title_html)})
    return results


def _search_once(client: Any, query: str, limit: int) -> list[dict[str, str]]:
    _throttle()
    try:
        resp = client.get(SEARCH_ENDPOINT, params={"wd": query}, timeout=SEARCH_TIMEOUT)
    except Exception:
        return []
    if resp.status_code != 200:
        return []
    return _parse_results(resp.text)[:limit]


def _fetch_article(client: Any, item: dict[str, str]) -> dict[str, Any] | None:
    url = item.get("url") or ""
    if not url:
        return None
    _throttle(FETCH_INTERVAL_SECONDS)
    try:
        resp = client.get(url)
    except Exception:
        return None
    if resp.status_code != 200:
        return None
    content = _trim_boilerplate(_extract_article_text(resp.text), item.get("title") or "")
    if len(content) < 200 or not _looks_like_prose(content):
        return None
    final_url = str(resp.url) or url
    host = urlparse(final_url).netloc or urlparse(url).netloc
    return {
        "id": "web-" + hashlib.md5(final_url.encode("utf-8")).hexdigest()[:16],
        "title": item.get("title") or content[:30],
        "author": host,
        "url": final_url,
        "content": content,
        "vote": 0,
        "comment": 0,
    }


def search_web_stories(
    queries: list[str],
    count: int,
    *,
    per_query: int = 6,
    min_length: int = 200,
) -> list[dict[str, Any]]:
    """按检索词取站外长文，失败返回空列表（由调用方继续降级）。"""
    if count <= 0 or not queries:
        return []

    client = _get_client()
    candidates: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for query in queries[:2]:
        for item in _search_once(client, query, per_query):
            url = item.get("url") or ""
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            candidates.append(item)
        if len(candidates) >= per_query * 2:
            break

    if not candidates:
        return []

    stories: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for story in pool.map(lambda item: _fetch_article(client, item), candidates):
            if not story:
                continue
            if len(story["content"]) < min_length:
                continue
            stories.append(story)
            if len(stories) >= count:
                break
    return stories
