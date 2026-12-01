"""正文纯净度与防模型思考/创作方案外泄回归测试。"""

from __future__ import annotations

import asyncio

import pytest

from app.modules.story.schemas import opening_title
from app.infrastructure.llm import LLMCallError
from app.modules.story.models import Intent
from app.modules.story.agents.continuation import ContinuationWriterAgent
from app.modules.story.agents.compose import StoryComposeAgent
from app.common.text_utils import (
    ThinkTagStreamFilter,
    clean_markdown_title,
    looks_like_planning_outline,
    sanitize_story_prose,
    strip_think_tags,
)


def test_text_guards_strip_think_and_detect_planning_outline():
    # 跨 chunk 边界的 <think> 标签剥离
    flt = ThinkTagStreamFilter()
    chunks = ["<thi", "nk>先梳理大纲\n1. 设定\n", "</th", "ink>\n\n你推开图书馆", "厚重的木门。"]
    emitted = "".join(flt.feed(c) for c in chunks) + flt.flush()
    assert emitted == "你推开图书馆厚重的木门。"

    assert strip_think_tags("<think>思考</think>故事正文。") == "故事正文。"
    assert looks_like_planning_outline(
        "## 言情小说创作方案：欢喜冤家\n\n"
        "### 一、章节定位与情感基调\n\n"
        "本章是全书开篇。\n\n"
        "### 六、本章结束时读者应获得的信号\n\n1. 先开口"
    )
    assert not looks_like_planning_outline(
        "你站在图书馆公告栏前，手指还停在打印纸边缘。\n\n「这数据有问题。」"
    )
    assert sanitize_story_prose("# 第一章 忙\n\n电话是周三下午打来的。") == "电话是周三下午打来的。"
    assert clean_markdown_title("## **书单上的名字**") == "书单上的名字"
    assert opening_title("## 言情小说创作方案", "你低头核对那份借阅清单上的签名。", Intent(theme="恋爱")) == "你低头核对那份借阅清单上的签名"


def test_compose_opening_rejects_outline_and_retries_cleanly():
    bad_outline = (
        "## 言情小说创作方案：欢喜冤家·借阅记录对账开局\n\n"
        "### 一、章节定位与情感基调\n\n用一次现实麻烦把胜负欲逼出来。\n\n"
        "### 二、开场事件设计（补齐缺口）\n\n- **核心现实理由：**系统合并了学号。"
    )
    good_story = (
        "你盯着公告栏最上面那个刺眼的名字，指节把借阅清单捏出了折痕。\n\n"
        "---PAGE---\n\n"
        "身后传来一声轻笑：「第一名先生，需要我给你念一下排名吗？」\n\n"
        "<<<CHOICES>>>\n"
        "当场拍出明细表｜直接要求核对原始借阅记录\n"
        "冷着脸收起清单｜先找管理员问清并档原因\n"
        "<<<FORESHADOW>>>\n"
        "埋｜借书卡背面夹着半张写了一半的纸条\n"
        "<<<TITLE>>>\n"
        "排名掉到第二的那天"
    )

    class OutlineThenStoryLLM:
        is_live = True
        calls = 0
        flags: list[bool] = []

        async def chat_json(self, system, user, **_kwargs):
            return {
                "strategy": "create",
                "fit_score": 0.4,
                "use_points": [],
                "drop_points": [],
                "fill_plan": "从对账冲突切入",
                "foreshadow_seed": ["半张纸条"],
                "reason": "直接写",
            }

        async def stream_text(self, system, user, **kwargs):
            self.calls += 1
            self.flags.append(bool(kwargs.get("disable_thinking")))
            payload = bad_outline if self.calls == 1 else good_story
            for i in range(0, len(payload), 25):
                yield payload[i : i + 25]

    async def _run():
        llm = OutlineThenStoryLLM()
        agent = StoryComposeAgent(llm)
        events = [ev async for ev in agent.compose_opening_stream(
            Intent(theme="恋爱", tone="欢喜冤家", genre="romance"), None, [],
        )]
        assert llm.calls == 2
        assert llm.flags == [True, True]
        streamed_deltas = "".join(ev["text"] for ev in events if ev.get("event") == "delta")
        assert "创作方案" not in streamed_deltas
        assert "章节定位" not in streamed_deltas
        composed = next(ev for ev in events if ev.get("event") == "composed")
        assert "你盯着公告栏" in composed["body"]
        assert "创作方案" not in composed["body"]
        assert composed["title"] == "排名掉到第二的那天"
        assert composed["choices"][0]["label"] == "当场拍出明细表"

    asyncio.run(_run())


def test_compose_opening_raises_if_retry_still_returns_outline():
    outline = (
        "## 言情小说创作方案\n\n### 一、章节定位与情感基调\n\n测试\n\n"
        "### 三、本章情节推进\n\n第一段"
    )

    class AlwaysOutlineLLM:
        is_live = True

        async def chat_json(self, system, user, **_kwargs):
            return {"strategy": "create", "fit_score": 0.2, "reason": "test"}

        async def stream_text(self, system, user, **_kwargs):
            yield outline

    async def _run():
        agent = StoryComposeAgent(AlwaysOutlineLLM())
        with pytest.raises(RuntimeError, match="大纲"):
            _ = [ev async for ev in agent.compose_opening_stream(Intent(theme="恋爱", genre="romance"), None, [])]

    asyncio.run(_run())


def test_continuation_stream_rejects_outline_and_retries():
    outline = (
        "## 本章写作方案\n\n### 一、章节定位与情感基调\n\n铺垫悬念。\n\n"
        "### 五、明确弃用的素材\n\n- **原因：**无关"
    )
    prose = (
        "<think>思考过程不应出现</think>"
        "你推开档案室虚掩的门，门轴发出一声细微的轻响，桌面摊着半份没有盖章的移交表。\n\n"
        "---PAGE---\n\n"
        "对方抬头看你一眼，把钢笔扣回笔帽：「这么快就找过来了？我还以为你要拖到明天。」\n\n"
        "---PAGE---\n\n"
        "你没有接话，只是把带来的借阅回执放到他手边，纸角刚好压住那行被涂改过的日期。"
    )

    class RetryContinuationLLM:
        is_live = True
        calls = 0

        async def stream_text(self, system, user, **_kwargs):
            self.calls += 1
            text = outline if self.calls == 1 else prose
            for i in range(0, len(text), 20):
                yield text[i : i + 20]

        async def chat_text(self, *_args, **_kwargs):
            return prose

    async def _run():
        from app.modules.guide.prompts import select_genre

        llm = RetryContinuationLLM()
        writer = ContinuationWriterAgent(llm)
        pack = select_genre(Intent(theme="恋爱", genre="romance"))
        pages, narrative = await writer._stream_chapter(
            "请以第二人称续写。",
            "续写这一章",
            pack,
            (2, 5),
            (40, 120),
            4000,
            None,
        )
        assert llm.calls == 2
        assert pages and "写作方案" not in narrative
        assert "思考过程" not in narrative
        assert "你推开档案室虚掩的门" in narrative

        # 两次都返回大纲时应抛 LLMCallError
        class BadLLM:
            is_live = True

            async def stream_text(self, *_args, **_kwargs):
                yield outline

        with pytest.raises(LLMCallError):
            await ContinuationWriterAgent(BadLLM())._stream_chapter(
                "sys", "usr", pack, (2, 5), (40, 120), 4000, None,
            )

    asyncio.run(_run())


def test_parse_composed_flexible_separators_and_no_cope_fallback():
    class _DummyLLM:
        is_live = False

    agent = StoryComposeAgent(_DummyLLM())

    # 支持冒号、破折号以及纯动词选项行，且忽略末尾标题
    raw = (
        "你站在教室门口，手里还捏着那张没签名的报名表。\n\n"
        "<<<CHOICES>>>\n"
        "1. 当场签下自己的名字：直接把名单递回给她\n"
        "2. 转身先去操场找老友—把昨晚约好的事交代清楚\n"
        "3. 先收进书包明天再决定\n"
        "<<<TITLE>>>\n"
        "报名表上的墨水还没干"
    )
    body, choices, _fs = agent.parse_composed(raw)
    assert "报名表" in body
    assert [c["label"] for c in choices] == [
        "当场签下自己的名字",
        "转身先去操场找老友",
        "先收进书包明天再决定",
    ]

    # 即使完全没有 <<<CHOICES>>>，parse_composed 也绝不塞入 "先 cope 眼前的处境" 等垃圾兜底
    body2, choices2, _ = agent.parse_composed("你把球捡起来。")
    assert body2 == "你把球捡起来。"
    assert choices2 == []


def test_compose_opening_retries_short_unpaged_and_repairs_missing_choices():
    short_bad = "笔尖悬在纸上，你先签了名，字占满整格，然后站起来去还篮球。"
    full_without_choices = (
        "你先在报名表第一格落了笔，黑水在纸面微微洇开一点毛边。\n\n"
        "---PAGE---\n\n"
        "前排女生接过表，指尖轻敲了一下你的桌角：「等会儿校门口见？」\n\n"
        "---PAGE---\n\n"
        "走廊尽头老友抱着篮球冲你挥手，两边只隔着三十米。"
    )

    class _RepairingLLM:
        is_live = True
        strict_required = True
        stream_calls = 0
        repair_calls = 0

        async def chat_json(self, system, user, **_kwargs):
            if "分发" in system or "契合度" in system or "适配导演" in system:
                return {"strategy": "original", "fit_score": 0.5, "reason": "direct"}
            if "序章" in system:
                return {"pages": []}
            self.repair_calls += 1
            assert "报名表" in user or "篮球" in user
            return {
                "choices": [
                    {"label": "留下来陪她核对名单", "hint": "先回应眼前这条刚发芽的线索"},
                    {"label": "跑过去赴老友的球约", "hint": "把旧交情放在眼前先接住"},
                ]
            }

        async def stream_text(self, system, user, **_kwargs):
            self.stream_calls += 1
            payload = short_bad if self.stream_calls == 1 else full_without_choices
            yield payload

    async def _run():
        llm = _RepairingLLM()
        agent = StoryComposeAgent(llm)
        events = [
            ev
            async for ev in agent.compose_opening_stream(
                Intent(theme="青春成长", tone="甜蜜", genre="romance"), None, []
            )
        ]
        assert llm.stream_calls == 2
        assert llm.repair_calls == 1
        composed = next(ev for ev in events if ev.get("event") == "composed")
        assert "---PAGE---" in composed["body"]
        assert [c["label"] for c in composed["choices"]] == [
            "留下来陪她核对名单",
            "跑过去赴老友的球约",
        ]
        assert all("cope" not in c["label"].lower() for c in composed["choices"])

    asyncio.run(_run())


def test_ensure_paginated_pages_never_pads_unrelated_templates_in_live_mode():
    from app.modules.guide.prompts import select_genre
    from app.modules.story.service import MainAgent

    pack = select_genre(Intent(theme="青春成长", genre="romance"))
    short_real = "你拿起笔，在名单最前面写下自己的名字。"
    pages = MainAgent._ensure_paginated_pages(
        short_real,
        pack=pack,
        pages_range=(8, 10),
        page_chars=(70, 110),
        theme="青春成长",
        step_index=0,
        allow_heuristic_padding=False,
    )
    joined = "\n".join(pages)
    assert "你拿起笔" in joined
    assert "聚会散场走到地铁口" not in joined
    assert "牵动全局的事" not in joined
    assert "把桌上的账本和消息再翻了一遍" not in joined
    assert "钟表走针的声音" not in joined


def test_continuation_stream_handles_paired_body_markers_without_losing_prose():
    from app.modules.story.agents.compose import completed_stream_pages
    from app.modules.guide.prompts import select_genre
    from app.modules.story.agents.continuation import ContinuationWriterAgent

    pack = select_genre(Intent(theme="职场", genre="realistic"))
    page1 = "你把加班补贴明细单拍在工位隔板上，对面工位的老周手一抖，咖啡差点洒进键盘缝里。" * 2
    page2 = "会议室玻璃门外有人敲了两下，行政主管探进半个身子，冲你比了个十分钟后楼下谈的手势。" * 2

    paired_raw = f"<<<PLAN>>>写清楚对质经过<<<BODY>>>\n{page1}\n---PAGE---\n{page2}\n<<<BODY>>>"
    stream_pages = completed_stream_pages(paired_raw, pack, 6, final=True)
    assert len(stream_pages) == 2
    assert "明细单" in stream_pages[0]
    assert "会议室" in stream_pages[1]

    closing_raw = f"<<<PLAN>>>写清楚对质经过<<<BODY>>>\n{page1}\n---PAGE---\n{page2}\n<<</BODY>>>"
    assert len(completed_stream_pages(closing_raw, pack, 6, final=True)) == 2

    class PairedMarkerLLM:
        is_live = True
        calls = 0

        async def stream_text(self, system, user, **_kwargs):
            self.calls += 1
            yield paired_raw

    async def _run():
        llm = PairedMarkerLLM()
        writer = ContinuationWriterAgent(llm)
        pages, narrative = await writer._stream_chapter(
            "请以第二人称续写。", "续写这一章", pack, (2, 5), (40, 120), 4000, None,
        )
        assert llm.calls == 1
        assert len(pages) == 2
        assert "明细单" in narrative and "会议室" in narrative

    asyncio.run(_run())


def test_continuation_stream_retries_on_empty_body_truncated_markers_and_unclosed_plan(caplog):
    import logging
    from app.modules.guide.prompts import select_genre
    from app.infrastructure.llm import LLMCallError
    from app.modules.story.agents.continuation import ContinuationWriterAgent

    pack = select_genre(Intent(theme="现实", genre="realistic"))
    good_prose = (
        "你拎着便利店塑料袋走回出租屋楼梯间，声控灯慢半拍才亮起来，门缝上还贴着上个月的催缴单。\n\n"
        "---PAGE---\n\n"
        "房东发来一条语音，说今晚九点前要是没补齐差额，明天一早就得另找地方腾屋子。\n\n"
        "---PAGE---\n\n"
        "你蹲在门槛边翻开记账本，把下周能预支的报销单一项项划掉，手里只剩最后一通能打的电话。"
    )

    class ScriptedRetryLLM:
        is_live = True

        def __init__(self, first_output: str) -> None:
            self.first_output = first_output
            self.calls = 0
            self.prompts: list[tuple[str, str]] = []

        async def stream_text(self, system, user, **_kwargs):
            self.calls += 1
            self.prompts.append((system, user))
            yield self.first_output if self.calls == 1 else good_prose

    async def _run():
        # 1. 仅输出 <<<PLAN>>>（含 ---PAGE--- 字样）+ 空 <<<BODY>>>
        plan_with_page_mention = (
            "<<<PLAN>>>本章先写还钱压力，严格分5页并用 ---PAGE--- 分隔，最后停在电话响起。" * 4
            + "\n<<<BODY>>>\n"
        )
        llm1 = ScriptedRetryLLM(plan_with_page_mention)
        pages1, nar1 = await ContinuationWriterAgent(llm1)._stream_chapter(
            "sys", "usr", pack, (2, 5), (40, 120), 4000, None,
        )
        assert llm1.calls == 2
        assert "<<<PLAN>>>" not in llm1.prompts[1][0] and "<<<BODY>>>" not in llm1.prompts[1][0]
        assert "<<<PLAN>>>" not in llm1.prompts[1][1] and "<<<BODY>>>" not in llm1.prompts[1][1]
        assert len(pages1) == 3 and "催缴单" in nar1

        # 2. <<<BODY>>> 后正文被 ---CHOICES--- / ---KANSHAN--- 截空
        choices_only = "<<<PLAN>>>计划<<<BODY>>>\n---CHOICES---\n1. 硬扛到底\n2. 先去借钱\n---KANSHAN---\n旁白"
        llm2 = ScriptedRetryLLM(choices_only)
        pages2, _ = await ContinuationWriterAgent(llm2)._stream_chapter(
            "sys", "usr", pack, (2, 5), (40, 120), 4000, None,
        )
        assert llm2.calls == 2 and len(pages2) == 3

        # 3. 首轮规划未闭合（有 <<<PLAN>>> 无 <<<BODY>>>）
        unclosed_plan = "<<<PLAN>>>" + ("先写主角下楼买菜再接到通知的因果线，一共写两百多字。" * 8)
        llm3 = ScriptedRetryLLM(unclosed_plan)
        pages3, _ = await ContinuationWriterAgent(llm3)._stream_chapter(
            "sys", "usr", pack, (2, 5), (40, 120), 4000, None,
        )
        assert llm3.calls == 2 and len(pages3) == 3

        # 4. 连续两次 <<<BODY>>> 后为空正文时，抛 LLMCallError("续写正文为空") 并记录诊断日志
        class AlwaysEmptyBodyLLM:
            is_live = True

            async def stream_text(self, *_args, **_kwargs):
                yield "<<<PLAN>>>只有计划没有正文<<<BODY>>>   "

        caplog.clear()
        with caplog.at_level(logging.WARNING):
            with pytest.raises(LLMCallError, match="续写正文为空"):
                await ContinuationWriterAgent(AlwaysEmptyBodyLLM())._stream_chapter(
                    "sys", "usr", pack, (2, 5), (40, 120), 4000, None,
                )
        assert any("markers(plan=" in rec.message and "parsed pages empty" in rec.message for rec in caplog.records)

    asyncio.run(_run())
