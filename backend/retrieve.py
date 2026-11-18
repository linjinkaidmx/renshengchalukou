# -*- coding: utf-8 -*-
"""
《人生岔路口》检索管道核心（成员2）v6
支持两种模式：
  real   真实主题（裸辞/创业/分手/考研）—— 归纳「结局走向」
  horror 虚幻主题（恐怖/灵异/悬疑）     —— 归纳「恐怖类型」

v6 改动（关键）：
  1. 用「预置母问题清单」替代 question recommend（recommend 对真实主题跑偏）
  2. 新增「回答摘要批量拉取」——对母问题一次拉 50 条 Summary（铺量，不耗 LLM）
  3. 知乎搜索保留，补 1000 字全文 + 作者 + 赞同数（补质量，LLM 归纳走向）

用法：
    python retrieve.py "裸辞"
    python retrieve.py "恐怖" --mode horror

输出：母问题回答摘要（铺量）+ 知乎搜索全文（补质，按走向分类）
"""
import sys
import json
import os
import time
import subprocess

ZHIHU_CLI = os.environ.get("ZHIHU_CLI", r"C:/Users/1/AppData/Local/ZhihuCLI/current/zhihu-cli.exe")

# ---- 预置母问题清单（故事型，素材聚集地，URL 人工确认）----
MOTHER_QUESTIONS = {
    "裸辞": [
        "https://www.zhihu.com/question/327281104",             # 那些裸辞的人现在的生活状态如何
        "https://www.zhihu.com/question/483581589",             # 在裸辞后你过得怎么样呢
        "https://www.zhihu.com/question/330091086",             # 裸辞之后的那段时期你是怎么度过的
        "https://www.zhihu.com/question/480953186",             # 裸辞后大家都有哪些感受
        "https://www.zhihu.com/question/2003430785668117252",   # 裸辞后的大家现在过得好吗
        "https://www.zhihu.com/question/429737914",             # 裸辞之后几个月的空档期你是什么心情
    ],
    "创业": [
        "https://www.zhihu.com/question/30261645",              # 那些创业失败的人后来怎么样了
        "https://www.zhihu.com/question/353029919",             # 您见过创业失败最惨的是什么结果
        "https://www.zhihu.com/question/47463477",              # 创业能有多艰辛
    ],
    "分手": [
        "https://www.zhihu.com/question/63400784",              # 那些谈了很久恋爱却分手的后来怎么样了
        "https://www.zhihu.com/question/288724594",             # 男生们说说分手后的感受呗
        "https://www.zhihu.com/question/268472811",             # 说说你们分手三个月后的状态
        "https://www.zhihu.com/question/363036173",             # 你分手多久了现在怎么样了
        "https://www.zhihu.com/question/365496191",             # 分手之后的你是什么生活状态
        "https://www.zhihu.com/question/342887125",             # 那些分手了又复合的人后来怎么样了
    ],
    "考研": [
        "https://www.zhihu.com/question/54119585",              # 那些努力考上研究生的你们后来怎么样了
        "https://www.zhihu.com/question/28704135",              # 工作两三年后考研究生的人现在过得怎么样
        "https://www.zhihu.com/question/2100972233611130066",   # 回头看考研那段日子
        "https://www.zhihu.com/question/8454413688",            # 研究生毕业却没有好工作会后悔读研吗
    ],
    "恐怖": [
        "https://www.zhihu.com/question/451653984",   # 有什么真实经历的恐怖诡异故事
        "https://www.zhihu.com/question/282220630",   # 你经历过哪些恐怖的事
        "https://www.zhihu.com/question/454282020",   # 你有什么恐怖的亲身经历嘛
        "https://www.zhihu.com/question/31172239",    # 大家都有过什么恐怖经历
        "https://www.zhihu.com/question/435200799",   # 能讲一个你经历的最恐怖的事情吗
    ],
    "灵异": [
        "https://www.zhihu.com/question/2065193995622519483",  # 有没有经历过真实灵异事件
        "https://www.zhihu.com/question/660520363",            # 有哪些你曾亲身经历过的灵异事件
        "https://www.zhihu.com/question/62858788",             # 你经历过最灵异的事情有哪些
    ],
    "悬疑": [
        "https://www.zhihu.com/question/627790916",   # 有什么好看的悬疑故事？多反转的那种
    ],
}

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


def build_queries(theme: str, mode: str, gender: str = None, worldview: str = None) -> list[str]:
    suffixes = MODES[mode]["suffixes"]
    queries = [f"{theme}{s}" for s in suffixes]
    if worldview:
        queries.insert(0, f"{worldview}{theme}经历")
    if gender:
        g = "女" if "女" in gender else "男"
        queries.insert(0, f"{g}生{theme}经历")
    return queries


def search(query: str, count: int = 10) -> list[dict]:
    try:
        result = subprocess.run(
            [ZHIHU_CLI, "search", "zhihu", "--query", query, "--count", str(count)],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        data = json.loads(result.stdout)
        return (data.get("Data") or {}).get("Items") or []
    except Exception:
        return []


def fetch_answers(question_url: str, limit: int = 50, max_pages: int = 2) -> list[dict]:
    """回答摘要批量拉取：对母问题一次拿 limit 条 Summary，支持翻页"""
    answers = []
    offset = 0
    for _ in range(max_pages):
        try:
            result = subprocess.run(
                [ZHIHU_CLI, "question", "answers", "--question-url", question_url,
                 "--offset", str(offset), "--limit", str(limit)],
                capture_output=True, text=True, encoding="utf-8", timeout=60,
            )
            data = json.loads(result.stdout)
        except Exception:
            break
        d = data.get("Data") or {}
        items = d.get("Items") or []
        answers.extend(items)
        paging = d.get("Paging") or {}
        if paging.get("IsEnd"):
            break
        offset = paging.get("NextOffset", 0)
        if not offset:
            break
    return answers


def title_is_opinion(title: str) -> bool:
    return any(w in (title or "") for w in OPINION_TITLE_WORDS)


def body_is_story(text: str, mode: str) -> bool:
    long_enough = len(text) >= 120
    if mode == "horror":
        timeline_words = ["后来", "然后", "突然", "当时", "结果", "最后", "发现"]
        return long_enough and any(w in text for w in timeline_words)
    head = text[:300]
    first_person = "我" in head
    timeline_words = ["后来", "现在", "最后", "过了", "几年", "那时候", "当时", "终于", "然后"]
    return first_person and any(w in text for w in timeline_words) and long_enough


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
    opts = {"mode": "real", "gender": None, "worldview": None, "personality": None}
    positionals = []
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith("--") and a[2:] in opts:
            opts[a[2:]] = args[i + 1]
            i += 2
        else:
            positionals.append(a)
            i += 1
    theme = positionals[0] if positionals else "裸辞"
    mode = opts["mode"]
    gender = opts["gender"]
    worldview = opts["worldview"]

    # ===== 阶段一：母问题回答摘要铺量（不耗 LLM）=====
    mother_answers = []
    for qurl in MOTHER_QUESTIONS.get(theme, []):
        for ans in fetch_answers(qurl):
            summary = ans.get("Summary") or ""
            if len(summary) >= 40:  # 太短直接丢弃
                mother_answers.append({
                    "summary": summary,
                    "url": ans.get("Url"),
                    "type": ans.get("ContentType"),
                })

    # ===== 阶段二：知乎搜索补长文本（LLM 归纳走向）=====
    queries = build_queries(theme, mode, gender, worldview)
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
                "vote_up": it.get("VoteUpCount") or 0,
                "content": text,
            })

    for line in storylines:
        storylines[line].sort(key=lambda p: p["vote_up"], reverse=True)

    print(f"\n===== 主题「{theme}」({mode}) 检索结果 =====")
    print(f"母问题回答摘要 {len(mother_answers)} 条（铺量）| 搜索全文 {sum(len(v) for v in storylines.values())} 条（补质）| 过滤 {len(opinions)} 条\n")

    for line, posts in storylines.items():
        print(f"【{line}】({len(posts)})")
        for p in posts:
            print(f"  - {p['title']}  @{p['author'] or '?'}  👍{p['vote_up']}")

    out = {
        "theme": theme, "mode": mode,
        "gender": gender, "worldview": worldview,
        "mother_answers": mother_answers,
        "storylines": storylines, "opinions": opinions,
    }
    fn = f"_retrieve_{theme}_{mode}.json"
    with open(fn, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"\n已写出: {fn}")


if __name__ == "__main__":
    main()
