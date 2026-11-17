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
import sys
import json
import os
import time
import re
import subprocess

# zhihu-cli 路径：优先读环境变量 ZHIHU_CLI，否则用 Windows 默认安装位置
ZHIHU_CLI = os.environ.get("ZHIHU_CLI", r"C:/Users/1/AppData/Local/ZhihuCLI/current/zhihu-cli.exe")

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


def build_queries(theme: str, mode: str) -> list[str]:
    return [f"{theme}{s}" for s in MODES[mode]["suffixes"]]


def search(query: str, count: int = 6) -> list[dict]:
    try:
        result = subprocess.run(
            [ZHIHU_CLI, "search", "zhihu", "--query", query, "--count", str(count)],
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
                [ZHIHU_CLI, "answer", "--query", prompt, "--model", "zhida-thinking-1p5"],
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


def main():
    args = sys.argv[1:]
    mode = "real"
    if "--mode" in args:
        i = args.index("--mode")
        mode = args[i + 1]
        args = args[:i] + args[i + 2:]
    theme = args[0] if args else "裸辞"

    queries = build_queries(theme, mode)
    seen = set()
    storylines = {}
    opinions = []

    for q in queries:
        for it in search(q):
            cid = it.get("ContentID") or ""
            if cid in seen:
                continue
            seen.add(cid)
            title = (it.get("Title") or "").strip()
            text = it.get("ContentText") or ""

            if title_is_opinion(title):
                opinions.append({"title": title, "reason": "标题观点词"})
                continue
            if not body_is_story(text, mode):
                opinions.append({"title": title, "reason": "非叙事"})
                continue

            line = classify_storyline_llm(text, mode)
            storylines.setdefault(line, []).append({
                "title": title,
                "author": it.get("AuthorName"),
                "url": it.get("Url"),
                "content": text,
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
