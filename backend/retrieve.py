# -*- coding: utf-8 -*-
"""
《人生岔路口》检索管道核心（成员2）v4
支持两种模式：
  real   真实主题（裸辞/创业/分手/考研）—— 归纳「结局走向」
  horror 虚幻主题（恐怖/灵异/悬疑）     —— 归纳「恐怖类型」

用法：
    python retrieve.py "裸辞"            # 默认 real 模式
    python retrieve.py "恐怖" --mode horror

输出：按走向/类型分类的故事库，写出 JSON。
"""
import hashlib
import sys
import json
import os
import shutil
import time
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterable


def _version_key(path: Path) -> tuple[int, ...]:
    """按版本号排序，避免依赖文件时间。"""
    parts = re.findall(r"\d+", path.name)
    return tuple(int(part) for part in parts) if parts else (0,)


def _candidate_cli_paths() -> list[Path]:
    """本机可能的安装位置，按优先级排列（环境变量与 PATH 之外的兜底）。"""
    candidates: list[Path] = []

    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        candidates.append(Path(local_app_data) / "ZhihuCLI" / "current" / "zhihu-cli.exe")
    candidates.append(Path.home() / "AppData" / "Local" / "ZhihuCLI" / "current" / "zhihu-cli.exe")

    # 看山工作台（WorkBuddy 客户端）自带的 CLI：~/.box-agent-kanshan/cli/zhihu
    box_cli_dir = Path.home() / ".box-agent-kanshan" / "cli" / "zhihu"
    candidates.append(box_cli_dir / "current" / "zhihu-cli.exe")
    versions_dir = box_cli_dir / "versions"
    if versions_dir.is_dir():
        try:
            newest_first = sorted(versions_dir.iterdir(), key=_version_key, reverse=True)
        except OSError:
            newest_first = []
        for version_dir in newest_first:
            exe = version_dir / "zhihu-cli.exe"
            if exe.exists():
                candidates.append(exe)
                break

    return candidates


def resolve_zhihu_cli() -> str | None:
    """按约定顺序查找 zhihu-cli：ZHIHU_CLI 环境变量 -> PATH -> 本机安装目录。

    安装目录依次为 %LOCALAPPDATA%\\ZhihuCLI\\current、看山工作台自带的
    ~/.box-agent-kanshan/cli/zhihu/current（版本目录取最新一个）。
    """
    env_path = os.environ.get("ZHIHU_CLI", "").strip()
    if env_path:
        if Path(env_path).exists() or shutil.which(env_path):
            return env_path

    in_path = shutil.which("zhihu-cli")
    if in_path:
        return in_path

    for cand in _candidate_cli_paths():
        if cand.exists():
            return str(cand)
    return None


# 向后兼容旧常量名，供外部调用或单测覆盖
ZHIHU_CLI = resolve_zhihu_cli() or r"C:/Users/1/AppData/Local/ZhihuCLI/current/zhihu-cli.exe"

MODES = {
    "real": {
        "labels": ["翻身上岸", "后悔迷茫", "转型自由", "挣扎中"],
        "desc": (
            "翻身上岸(熬过来/过得更好/找到工作) "
            "后悔迷茫(后悔/空窗焦虑/走不出来) "
            "转型自由(转行/自由职业/创业) "
            "挣扎中(没找到/躺平/走投无路)"
        ),
        "suffixes": ["后来怎么样了", "后的真实经历", "现在过得怎么样", "后悔吗"],
    },
    "horror": {
        "labels": ["灵异超自然", "现实危险", "心理惊悚", "都市传说"],
        "desc": (
            "灵异超自然(鬼怪/超自然现象) "
            "现实危险(事故/犯罪/遇险) "
            "心理惊悚(细思极恐/心理阴影) "
            "都市传说(传闻/诡异事件)"
        ),
        "suffixes": ["真实经历", "亲身经历", "恐怖故事"],
    },
}

OPINION_TITLE_WORDS = [
    "为什么", "如何", "是不是", "该不该", "怎么看待", "怎么评价",
    "值得", "正确", "怎样", "要不要", "攻略", "指南",
]


def build_queries(theme: str, mode: str = "real") -> list[str]:
    eff_mode = mode if mode in MODES else "real"
    return [f"{theme}{s}" for s in MODES[eff_mode]["suffixes"]]


def _active_cli() -> str | None:
    if ZHIHU_CLI and (Path(ZHIHU_CLI).exists() or shutil.which(ZHIHU_CLI)):
        return ZHIHU_CLI
    return resolve_zhihu_cli()


def search(query: str, count: int = 6) -> list[dict]:
    cli = _active_cli()
    if not cli:
        return []
    try:
        result = subprocess.run(
            [cli, "search", "zhihu", "--query", query, "--count", str(count)],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        data = json.loads(result.stdout)
        return (data.get("Data") or {}).get("Items") or []
    except Exception:
        return []


def title_is_opinion(title: str) -> bool:
    return any(w in (title or "") for w in OPINION_TITLE_WORDS)


def body_is_story(text: str, mode: str) -> bool:
    long_enough = len(text) >= 120
    if mode == "horror":
        # 恐怖故事可能是第三人称，放宽第一人称要求
        timeline_words = ["后来", "然后", "突然", "当时", "结果", "最后", "发现"]
        has_narrative = any(w in text for w in timeline_words)
        return long_enough and has_narrative
    head = text[:300]
    first_person = "我" in head
    timeline_words = ["后来", "现在", "最后", "过了", "几年", "那时候", "当时", "终于", "然后"]
    has_timeline = any(w in text for w in timeline_words)
    return first_person and has_timeline and long_enough


def classify_storyline_llm(text: str, mode: str) -> str:
    """用知乎直答深度思考模型归纳走向/类型（含限流重试）"""
    cli = _active_cli() or ZHIHU_CLI
    labels = MODES[mode]["labels"]
    desc = MODES[mode]["desc"]
    ending = text[-800:] if len(text) > 800 else text
    prompt = (
        f"判断下面这段回答，作者最终的结局或内容类型属于哪一类，"
        f"只能回复以下标签之一、不要解释：\n{desc}\n\n"
        f"回答结尾：\n{ending}"
    )
    for attempt in range(3):
        try:
            result = subprocess.run(
                [cli, "answer", "--query", prompt, "--model", "zhida-thinking-1p5"],
                capture_output=True, text=True, encoding="utf-8", timeout=180,
            )
            data = json.loads(result.stdout)
            if "choices" in data:
                out = data["choices"][0]["message"]["content"].strip()
                time.sleep(5)
                for label in labels:
                    if label in out:
                        return label
                return out[:12] if out else labels[-1]
        except Exception:
            pass
        time.sleep(6)
    return labels[-1]


def filter_story_items(
    items: Iterable[dict],
    *,
    mode: str = "real",
    seen_ids: set[str] | None = None,
    query: str = "",
) -> tuple[list[dict], list[dict]]:
    """
    复用 retrieve.py 的两道核心过滤逻辑（标题观点词过滤 + 正文叙事性过滤），
    返回 (通过过滤的原始帖子列表, 被过滤原因列表)，供上游引擎直接调用。
    """
    eff_mode = mode if mode in MODES else "real"
    seen = seen_ids if seen_ids is not None else set()
    accepted: list[dict] = []
    opinions: list[dict] = []

    for it in items:
        if not isinstance(it, dict):
            continue
        cid = str(it.get("ContentID") or it.get("id") or "").strip()
        if cid and cid in seen:
            continue
        if cid:
            seen.add(cid)

        title = str(it.get("Title") or it.get("title") or "").strip()
        text = str(it.get("ContentText") or it.get("content") or "").replace("\r", "")

        if title_is_opinion(title):
            opinions.append({"title": title, "reason": "标题观点词"})
            continue
        if not body_is_story(text, eff_mode):
            opinions.append({"title": title, "reason": "非叙事"})
            continue

        enriched = dict(it)
        if query and not enriched.get("_query"):
            enriched["_query"] = query
        accepted.append(enriched)

    return accepted, opinions


def retrieve_stories(
    queries: Iterable[str],
    *,
    mode: str = "real",
    count_per_query: int = 6,
    exclude_ids: Iterable[str] | None = None,
    classify: bool = False,
) -> dict:
    """
    面向下游叙事引擎的上游统一抓取接口：
    按 queries 调 zhihu-cli 搜索 -> 经 title_is_opinion / body_is_story 过滤 ->
    默认跳过耗时的 zhida-thinking-1p5 分类以保证实时性（classify=True 时补充归纳走向）。
    """
    eff_mode = mode if mode in MODES else "real"
    seen: set[str] = {str(x) for x in (exclude_ids or []) if x}
    posts: list[dict] = []
    opinions: list[dict] = []

    clean_queries = [str(q or "").strip() for q in queries if str(q or "").strip()]
    if len(clean_queries) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(clean_queries))) as pool:
            raw_batches = list(pool.map(lambda q: search(q, count=count_per_query), clean_queries))
    else:
        raw_batches = [search(q, count=count_per_query) for q in clean_queries]

    for q_clean, raw_items in zip(clean_queries, raw_batches):
        accepted, rejected = filter_story_items(
            raw_items, mode=eff_mode, seen_ids=seen, query=q_clean
        )
        opinions.extend(rejected)
        for it in accepted:
            text = str(it.get("ContentText") or it.get("content") or "")
            title = (it.get("Title") or it.get("title") or "").strip()
            author = it.get("AuthorName") or it.get("author") or "知乎答主"
            url = it.get("Url") or it.get("url") or ""
            raw_id = str(it.get("ContentID") or it.get("id") or "").strip()
            if not raw_id:
                key = str(url).strip() or f"{title}|{author}|{text}"
                raw_id = "rt_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
            storyline = classify_storyline_llm(text, eff_mode) if classify else ""
            posts.append({
                "id": raw_id,
                "type": it.get("ContentType") or it.get("type") or "answer",
                "title": title,
                "author": author,
                "url": url,
                "content": text,
                "vote": int(it.get("VoteUpCount") or it.get("vote") or 0),
                "comment": int(it.get("CommentCount") or it.get("comment") or 0),
                "time": str(it.get("EditTime") or it.get("time") or ""),
                "query": it.get("_query") or q_clean,
                "storyline": storyline,
            })

    return {
        "mode": eff_mode,
        "posts": posts,
        "opinions": opinions,
    }


def main():
    cli = resolve_zhihu_cli()
    if not cli:
        print(
            "未找到 zhihu-cli：请设置环境变量 ZHIHU_CLI，或将其加入 PATH，"
            "或安装至 %LOCALAPPDATA%\\ZhihuCLI\\current\\zhihu-cli.exe",
            file=sys.stderr,
        )
        sys.exit(2)

    args = sys.argv[1:]
    mode = "real"
    if "--mode" in args:
        i = args.index("--mode")
        mode = args[i + 1]
        args = args[:i] + args[i + 2:]
    theme = args[0] if args else "裸辞"

    queries = build_queries(theme, mode)
    res = retrieve_stories(queries, mode=mode, count_per_query=6, classify=True)
    storylines = {}
    opinions = res["opinions"]

    for p in res["posts"]:
        line = p.get("storyline") or MODES[mode]["labels"][-1]
        storylines.setdefault(line, []).append({
            "id": p["id"],
            "type": p["type"],
            "title": p["title"],
            "author": p["author"],
            "url": p["url"],
            "content": p["content"],
            "vote": p["vote"],
            "comment": p["comment"],
            "time": p["time"],
            "query": p["query"],
        })

    print(f"\n===== 主题「{theme}」({mode}) 检索结果 =====")
    print(f"故事 {sum(len(v) for v in storylines.values())} 条 / 过滤 {len(opinions)} 条\n")
    for line, posts in storylines.items():
        print(f"【{line}】({len(posts)})")
        for p in posts:
            print(f"  - {p['title']}  @{p['author'] or '?'}")

    out = {"theme": theme, "mode": mode, "storylines": storylines, "opinions": opinions}
    fn = f"_retrieve_{theme}_{mode}.json"
    with open(fn, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"\n已写出: {fn}")


if __name__ == "__main__":
    main()
