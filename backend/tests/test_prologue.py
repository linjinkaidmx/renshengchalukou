"""开局序章（纸嫁衣式沉浸开场）回归测试。

锁三件事：
1. compose_prologue 能解析 LLM 的分页 JSON，并过滤非法页；
2. 序章失败/LLM 不可用时返回空列表，绝不挡开局；
3. compose_opening_stream 会先吐 prologue 事件，并把序章全文注入首幕
   prompt 要求无缝承接（用户明确要求序章与正文强关联）。
"""

import asyncio

import pytest

from app.modules.story.models import Intent
from app.modules.story.agents.compose import StoryComposeAgent


def _prologue_llm(pages_payload, fail=False):
    class PrologueLLM:
        is_live = True
        chat_json_calls: list[dict] = []

        async def chat_json(self, system, user, **kwargs):
            self.chat_json_calls.append({"system": system, "user": user, **kwargs})
            if fail:
                raise RuntimeError("boom")
            return pages_payload

        async def stream_text(self, system, user, **_kwargs):
            yield ""

    return PrologueLLM()


def test_compose_prologue_parses_and_filters_pages():
    llm = _prologue_llm({
        "pages": [
            "腊月二十八，我带未婚妻回门。",
            "红绸是娘亲手系的，鞭炮一路响到院门口。",
            "姑婆拉着她的手夸面相好，娘把祖传的镯子戴上她的腕子。",  # 合法
            "短",                                       # 太短，过滤
            123,                                        # 非字符串，过滤
            "x" * 200,                                  # 太长，过滤
            "拜堂时，司仪的声音忽然哑了。满堂笑脸，全变成了纸糊的白脸。",
        ],
    })
    agent = StoryComposeAgent(llm)
    pages = asyncio.run(agent.compose_prologue(Intent(theme="回乡", genre="horror")))
    assert len(pages) == 4
    assert pages[0].startswith("腊月二十八")
    # prompt 里必须带着题材翻转方向和素材拆分稿
    user_prompt = llm.chat_json_calls[0]["user"]
    assert "翻转方向" in user_prompt
    assert "逐页大字" in user_prompt


def test_compose_prologue_fails_soft():
    llm = _prologue_llm({"pages": ["a"]}, fail=True)
    agent = StoryComposeAgent(llm)
    assert asyncio.run(agent.compose_prologue(Intent(theme="x", genre="realistic"))) == []

    llm2 = _prologue_llm({"pages": ["只有一页，太短"]})
    agent2 = StoryComposeAgent(llm2)
    assert asyncio.run(agent2.compose_prologue(Intent(theme="x", genre="realistic"))) == []


_GOOD_STORY = (
    "你推开宁府的大门，长街静得没有一个人。\n\n---PAGE---\n\n"
    "月亮躲进云层，你朝着南边深山走去，怀里的玉簪冰凉。\n\n---PAGE---\n\n"
    "山风带着纸霉味，铃铛声慢悠悠地响。\n\n---PAGE---\n\n"
    "村口的老槐树上挂满铜铃，树皮上刻满暗红符文。\n\n"
    "<<<CHOICES>>>\n"
    "摸黑进村｜顺着铃声往村子深处走\n"
    "先探槐树｜凑近看那些符文写了什么\n"
    "<<<FORESHADOW>>>\n"
    "埋｜玉簪在靠近村子时越来越凉\n"
    "<<<TITLE>>>\n"
    "奘铃村的铃铛声"
)


def test_opening_stream_yields_prologue_and_injects_into_prompt():
    class OpeningLLM:
        is_live = True
        prompts: list[str] = []

        async def chat_json(self, system, user, *, required_keys=None, **_kwargs):
            if required_keys == ("strategy",):
                return {"strategy": "original", "fit_score": 0.0, "reason": "test"}
            if required_keys == ("pages",):
                return {"pages": [
                    "腊月二十八，我带未婚妻回门。",
                    "红绸是娘亲手系的，鞭炮一路响到院门口。",
                    "姑婆拉着她的手夸面相好，娘把祖传的镯子戴上她的腕子。",
                    "一切都是再圆满不过的喜气。",
                    "拜堂时，司仪唱喏的声音忽然哑了半拍。",
                    "我抬起头——满堂宾客还在笑，可那一张张笑脸，全变成了纸糊的白脸。",
                ]}
            raise AssertionError(f"unexpected chat_json call: {required_keys}")

        async def stream_text(self, system, user, **_kwargs):
            self.prompts.append(user)
            payload = _GOOD_STORY
            for i in range(0, len(payload), 25):
                yield payload[i: i + 25]

    async def _run():
        llm = OpeningLLM()
        agent = StoryComposeAgent(llm)
        events = [ev async for ev in agent.compose_opening_stream(
            Intent(theme="冥婚", tone="中式恐怖", genre="horror"), None, [],
        )]
        prologue_events = [ev for ev in events if ev.get("event") == "prologue"]
        assert len(prologue_events) == 1
        pages = prologue_events[0]["pages"]
        assert len(pages) == 6
        assert "纸糊的白脸" in pages[-1]
        # 序章全文必须注入首幕 prompt，并明确承接要求
        prompt = llm.prompts[0]
        assert "已呈现给玩家的序章" in prompt
        assert "纸糊的白脸" in prompt
        assert "不得重复叙述序章内容" in prompt
        # 正文事件照常存在
        assert any(ev.get("event") == "composed" for ev in events)

    asyncio.run(_run())


def test_prologue_reused_from_draft_on_reconnect():
    """断线重连：draft 里已有序章时直接复用，不再调一次序章 LLM。"""
    prologue = ["第一页。", "第二页。", "第三页。", "第四页。", "第五页。"]
    reused = {"count": 0}

    class DraftLLM:
        is_live = True

        async def chat_json(self, system, user, *, required_keys=None, **_kwargs):
            if required_keys == ("strategy",):
                return {"strategy": "original", "fit_score": 0.0, "reason": "t"}
            if required_keys == ("pages",):
                reused["count"] += 1
                return {"pages": prologue}
            raise AssertionError("unexpected")

        async def stream_text(self, system, user, **_kwargs):
            payload = _GOOD_STORY
            for i in range(0, len(payload), 30):
                yield payload[i: i + 30]

    async def _run():
        draft = {"decision": {"strategy": "original", "fit_score": 0.0, "reason": "t"},
                 "prologue": prologue}
        agent = StoryComposeAgent(DraftLLM())
        events = [ev async for ev in agent.compose_opening_stream(
            Intent(theme="x", genre="horror"), None, [], draft=draft,
        )]
        assert reused["count"] == 0
        prologue_events = [ev for ev in events if ev.get("event") == "prologue"]
        assert len(prologue_events) == 1 and prologue_events[0]["pages"] == prologue

    asyncio.run(_run())


def test_protagonist_gender_rule_injected_in_decide_prologue_and_opening():
    """男主选到女性视角相亲素材时，决策、序章与首幕均必须注入对象性别同步翻转规则。"""
    recorded: dict[str, str] = {}

    class GenderCheckLLM:
        is_live = True

        async def chat_json(self, system, user, *, required_keys=None, **_kwargs):
            if required_keys == ("strategy",):
                recorded["decide"] = user
                return {"strategy": "blend", "fit_score": 0.8, "reason": "ok"}
            if required_keys == ("pages",):
                recorded["prologue"] = user
                return {
                    "pages": [
                        "咖啡馆靠窗的位置摆着两杯美式。",
                        "对面姑娘把相亲简历折了一角，抬眼打量你。",
                        "你正准备递出自己那份，她忽然把一张账单推了过来。",
                        "空气一下子绷住了。",
                    ]
                }
            raise AssertionError("unexpected")

        async def stream_text(self, system, user, **_kwargs):
            recorded["opening"] = user
            payload = _GOOD_STORY
            for i in range(0, len(payload), 40):
                yield payload[i : i + 40]

    async def _run():
        agent = StoryComposeAgent(GenderCheckLLM())
        male_intent = Intent(
            theme="相亲",
            genre="realistic",
            protagonist_hint={"gender": "男", "name": "陈屿"},
        )
        [ev async for ev in agent.compose_opening_stream(male_intent, None, [])]
        for stage in ("decide", "prologue", "opening"):
            assert "主角与感情对象性别铁律" in recorded[stage]
            assert "相亲对象" in recorded[stage]
            assert "必须为女性" in recorded[stage]
            assert "同步将该对象翻转为女性" in recorded[stage]

        # 显式要求双男主时，不应强行要求对象为女性
        same_sex_llm = _prologue_llm({"pages": ["a" * 12] * 4})
        same_sex_agent = StoryComposeAgent(same_sex_llm)
        await same_sex_agent.compose_prologue(
            Intent(theme="双男主相亲", genre="romance", protagonist_hint={"gender": "男"})
        )
        assert "必须为女性" not in same_sex_llm.chat_json_calls[0]["user"]

    asyncio.run(_run())


def test_normalize_narration_second_person_and_prologue_guard():
    """引号外叙述漏出「我/我的/我们」必须净化为「你/你的/你们」，引号内对白与成语固定词保持原样。"""
    from app.common.text_utils import normalize_narration_second_person, sanitize_story_prose

    raw = (
        "---SCENE:街角·傍晚·晴---\n"
        "我站在路灯底下，手心攥着我的旧钥匙。“这是我的伞，我先走了。”\n\n"
        "自我安慰之后，我们之间的距离像是你来我往的试探。---PAGE---\n"
        "我低头看了眼你的消息，其实我早就知道了。"
    )
    cleaned = sanitize_story_prose(raw)
    assert "你站在路灯底下，手心攥着你的旧钥匙。“这是我的伞，我先走了。”" in cleaned
    assert "自我安慰之后，你们之间的距离像是你来我往的试探。" in cleaned
    assert "你低头看了眼你的消息，其实你早就知道了。" in cleaned

    # 序章生成时不仅包含第二人称铁律，若返回引号外漏出「我/我的」也会被自动净化
    async def _run():
        llm = _prologue_llm(
            {
                "pages": [
                    "我端起杯子走向她。",
                    "我听见自己说：「这是我的座位。」",
                    "我的手指顿在半空。",
                    "我们的视线撞在一起。",
                ]
            }
        )
        agent = StoryComposeAgent(llm)
        pages = await agent.compose_prologue(Intent(theme="重逢", genre="romance"))
        assert "全程必须使用第二人称「你/你的」称呼主角" in llm.chat_json_calls[0]["user"]
        assert pages == [
            "你端起杯子走向她。",
            "你听见自己说：「这是我的座位。」",
            "你的手指顿在半空。",
            "你们的视线撞在一起。",
        ]
        assert normalize_narration_second_person("你我之间的旧账算不清。") == "你我之间的旧账算不清。"

    asyncio.run(_run())


