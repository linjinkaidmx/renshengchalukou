# -*- coding: utf-8 -*-
"""
检索管道 → 叙事引擎 · 素材转换器

把成员2 的 retrieve.py 产物（_retrieve_{主题}_{模式}.json，按走向分组的字典）
转换成叙事引擎 LocalZhihuSourceRetriever 能直接吃的格式（扁平数组）。

为什么要转：引擎的 _load_all_posts() 只认「顶格是数组」的文件，且每条必须有
id/content，否则被静默丢弃；retrieve.py 的输出是 {"storylines": {...}} 分组结构、
帖子里也没有 id 字段。详见 app/engine/adapters.py:104-153。

用法：
    python convert_retrieve.py _retrieve_裸辞_real.json
    python convert_retrieve.py _retrieve_*.json --out ../rensheng-demo/src/data/sources
    python convert_retrieve.py --dry-run _retrieve_裸辞_real.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

# 主题词 → 引擎的 theme 键（引擎用这三个键做主题倾向加权，见 adapters.py:195-200）
THEME_MAP = {
    "裸辞": "quit_job", "辞职": "quit_job", "离职": "quit_job",
    "空窗": "quit_job", "失业": "quit_job", "工作": "quit_job", "转行": "quit_job",
    "创业": "startup", "开店": "startup", "摆摊": "startup",
    "副业": "startup", "合伙": "startup", "生意": "startup",
    "考研": "kaoyan", "二战": "kaoyan", "保研": "kaoyan",
    "上岸": "kaoyan", "复试": "kaoyan", "秋招": "kaoyan",
}

# 引擎的 story_filter.min_content_length 默认 200，短于这个会被再次过滤掉
MIN_LEN = 200


def _stable_id(post: dict) -> str:
    """按 url 生成稳定 id；没有 url 就退回 标题+作者+正文 的哈希。

    必须稳定：引擎用 content_id 做 exclude 去重，重跑一次就换 id 会导致同一帖子被重复采纳。
    """
    url = (post.get("url") or "").strip()
    key = url or f"{post.get('title','')}|{post.get('author','')}|{post.get('content','')}"
    return "rt_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def _flatten(data) -> list[tuple[str, dict]]:
    """把两种形态都展平成 [(走向标签, 帖子)]。"""
    out: list[tuple[str, dict]] = []

    if isinstance(data, list):                      # 已经是扁平数组
        return [("", p) for p in data if isinstance(p, dict)]

    if not isinstance(data, dict):
        raise ValueError("输入既不是数组也不是对象，无法解析")

    storylines = data.get("storylines")
    if isinstance(storylines, dict):
        for label, posts in storylines.items():
            for p in posts or []:
                if isinstance(p, dict):
                    out.append((label, p))
        return out

    # 兜底：老版本可能是 {"posts": [...]}
    for key in ("posts", "items", "data"):
        if isinstance(data.get(key), list):
            return [("", p) for p in data[key] if isinstance(p, dict)]
    return out


def _to_source_item(post: dict, label: str, fallback_theme: str) -> dict:
    """转成 demo sources 同款字段（id/theme/query/title/type/content/author/url/vote/comment/time）。"""
    content = str(post.get("content") or post.get("content_text") or "").replace("\r", "")
    theme_word = str(post.get("theme") or fallback_theme or "").strip()
    theme_key = THEME_MAP.get(theme_word) or THEME_MAP.get(theme_word[:2]) or theme_word

    raw_type = str(post.get("type") or post.get("content_type") or "answer").strip().lower()
    content_type = raw_type if raw_type in ("answer", "article") else "answer"

    return {
        "id": post.get("id") or post.get("content_id") or _stable_id(post),
        "theme": theme_key,
        "query": post.get("query") or "",
        "title": str(post.get("title") or "").replace(" - 知乎", "").strip(),
        "type": content_type,
        "content": content,
        # retrieve.py 用的是 author，demo 也是 author，引擎两个都认
        "author": str(post.get("author") or post.get("author_name") or "知乎答主").strip() or "知乎答主",
        "url": str(post.get("url") or "").strip(),
        # vote/comment 决定引擎的 rank_score，retrieve.py 已从知乎返回里带出来；
        # 老产物没有这两个字段时退回 0（能入库，但排序会靠后）
        "vote": int(post.get("vote") or post.get("vote_up") or 0),
        "comment": int(post.get("comment") or post.get("comment_count") or 0),
        "time": str(post.get("time") or ""),
        # 走向标签引擎不认，单独留一份方便回溯；_normalize_raw_item 会忽略它
        "storyline": label,
    }


def convert(path: Path) -> tuple[list[dict], dict]:
    # utf-8-sig：容忍记事本/Windows 工具写出的 BOM
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    theme_word = str(raw.get("theme", "")).strip() if isinstance(raw, dict) else ""
    mode = str(raw.get("mode", "")).strip() if isinstance(raw, dict) else ""

    items: list[dict] = []
    by_label: dict[str, int] = {}
    for label, post in _flatten(raw):
        items.append(_to_source_item(post, label, theme_word))
        by_label[label or "(未分组)"] = by_label.get(label or "(未分组)", 0) + 1

    stats = {
        "file": path.name,
        "theme": theme_word,
        "mode": mode,
        "total": len(items),
        "by_label": by_label,
        "short": sum(1 for it in items if len(it["content"]) < MIN_LEN),
        "no_url": sum(1 for it in items if not it["url"]),
        "themes": sorted({it["theme"] for it in items}),
    }
    return items, stats


def _dedupe_key(item: dict) -> str:
    """跨源去重的键：优先 url，没有 url 就用标题。"""
    url = (item.get("url") or "").strip().lower().rstrip("/")
    if url:
        return "u:" + url.split("#")[0]
    return "t:" + (item.get("title") or "").strip()


def _existing_keys(out_dir: Path) -> set[str]:
    """收集目标目录里已有素材的去重键，避免同一篇文章被两边各存一份。"""
    keys: set[str] = set()
    if not out_dir.exists():
        return keys
    for f in out_dir.glob("*.json"):
        if f.name.startswith("_"):
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(data, list):
            continue
        for it in data:
            if isinstance(it, dict):
                keys.add(_dedupe_key(it))
    return keys


def main() -> int:
    # Windows 控制台默认 GBK，重定向时遇到中文/符号会直接抛 UnicodeEncodeError
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="把 retrieve.py 的产物转成叙事引擎可读的素材数组")
    ap.add_argument("inputs", nargs="+", help="_retrieve_*.json 文件（支持多个）")
    ap.add_argument("--out", default=None,
                    help="输出目录，默认 ../rensheng-demo/src/data/sources")
    ap.add_argument("--dry-run", action="store_true", help="只打印统计，不写文件")
    ap.add_argument("--no-dedupe", action="store_true",
                    help="不跟目标目录已有素材去重（默认会跳过重复的文章）")
    args = ap.parse_args()

    backend_dir = Path(__file__).resolve().parent
    out_dir = Path(args.out) if args.out else (backend_dir.parent / "rensheng-demo" / "src" / "data" / "sources")

    merged: dict[str, dict] = {}
    all_stats = []
    for name in args.inputs:
        p = Path(name)
        if not p.exists():
            print(f"[跳过] 文件不存在: {p}", file=sys.stderr)
            continue
        items, stats = convert(p)
        all_stats.append(stats)
        for it in items:
            merged.setdefault(it["id"], it)      # 跨文件按 id 去重，先到先得

    if not all_stats:
        print("没有任何可转换的输入文件。", file=sys.stderr)
        return 1

    # 跟目标目录里已有的素材去重：同一条回答常常既在 demo 的采集结果里、又在检索管道里
    skipped_dup = 0
    if not args.no_dedupe:
        existing = _existing_keys(out_dir)
        if existing:
            before = len(merged)
            merged = {k: v for k, v in merged.items() if _dedupe_key(v) not in existing}
            skipped_dup = before - len(merged)

    for s in all_stats:
        print(f"\n=== {s['file']}  theme={s['theme'] or '?'} mode={s['mode'] or '?'} ===")
        print(f"  故事 {s['total']} 条，按走向: " + "、".join(f"{k}×{v}" for k, v in s["by_label"].items()))
        print(f"  映射到引擎 theme: {', '.join(s['themes']) or '(空)'}")
        if s["short"]:
            print(f"  [!] {s['short']} 条正文短于 {MIN_LEN} 字，引擎会二次过滤掉")
        if s["no_url"]:
            print(f"  [!] {s['no_url']} 条没有原帖链接，结算页的证据链会缺")

    total_in = sum(s["total"] for s in all_stats)
    print(f"\n合计 {total_in} 条，按 id 去重后 {len(merged) + skipped_dup} 条", end="")
    if skipped_dup:
        print(f"，其中 {skipped_dup} 条与目标目录已有素材重复，已跳过")
    else:
        print()

    if args.dry_run:
        print("(--dry-run，未写文件)")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    group: dict[str, list[dict]] = {}
    for it in merged.values():
        key = it["theme"] or "misc"
        group.setdefault(key, []).append(it)

    for key, items in group.items():
        fn = out_dir / f"retrieve_{key}.json"
        fn.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  写出 {fn}  ({len(items)} 条)")

    print(f"\n完成。引擎下次启动会自动加载 {out_dir}")
    print("注意：文件名不能以 _ 开头，否则会被 adapters.py:141 跳过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
