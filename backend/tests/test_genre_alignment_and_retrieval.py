"""题材结构分流、抽象分支检索与防悬疑偏航回归测试（覆盖 1 / 2 / 4 三项改造）。"""

from __future__ import annotations

import pytest

from app.core.config import EngineSettings
from app.modules.retrieval import service as sa
from app.infrastructure.llm import LLMGateway
from app.modules.story.models import Intent
from app.modules.retrieval.branch_retrieval import BranchRetrievalAgent
from app.modules.story.agents.continuation import (
    ContinuationWriterAgent,
    structure_prompt_block,
)
from app.modules.story.agents.schemas import (
    BranchPoint,
    CandidateChoiceSpec,
    ContinuityContext,
    ProtagonistPrototype,
    RawPostItem,
)
from app.modules.story.agents.compose import StoryComposeAgent
from app.modules.story.agents.validator import StoryValidatorAgent


def _make_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STRICT_LLM", "false")
    monkeypatch.setattr(LLMGateway, "is_live", property(lambda self: False))


def test_structure_prompt_splits_romance_from_suspense() -> None:
    """言情题材结构指令应引导情感推拉，而非悬疑/恐怖的线索套路。"""
    rom_hook = structure_prompt_block("hook", genre_id="romance", tone="欢喜冤家")
    rom_twist = structure_prompt_block("twist", genre_id="romance", tone="欢喜冤家")
    rom_end = structure_prompt_block("double_twist", genre_id="romance", tone="欢喜冤家")
    sus_hook = structure_prompt_block("hook", genre_id="suspense")

    assert "言情" in rom_hook
    assert "贵重物品神秘失踪" in rom_hook and "禁止" in rom_hook
    assert "欢喜冤家" in rom_hook
    assert "情感与认知层面" in rom_twist
    assert "双向奔赴" in rom_end
    assert "反常细节" in sus_hook

    composer = StoryComposeAgent()
    rom_sys, _ = composer._build_opening_prompt(
        Intent(theme="恋爱", tone="欢喜冤家", genre="romance"),
        digest=None,
        posts=[],
    )
    assert "首幕开场铁律（言情）" in rom_sys
    assert "异常物件开场" not in rom_sys


def test_romance_aliases_and_abstract_queries() -> None:
    """语料库『恋爱/感情与亲密关系』桶可被 romance 命中，且检索词不含主角姓名。"""
    assert sa.infer_topic("我们欢喜冤家整天斗嘴，但一起熬夜做项目时突然心动了", "") == "romance"
    preferred = sa.infer_preferred_themes(
        Intent(theme="恋爱", tone="欢喜冤家", genre="romance", keywords=["恋爱"]),
        [],
        None,
    )
    assert "恋爱" in preferred
    assert "感情与亲密关系" in preferred


@pytest.mark.asyncio
async def test_branch_retrieval_allows_same_genre_beat_and_blocks_horror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _make_offline(monkeypatch)
    agent = BranchRetrievalAgent()
    intent = Intent(theme="恋爱", tone="欢喜冤家", genre="romance", keywords=["欢喜冤家恋爱"])
    proto = ProtagonistPrototype(name="程野", identity="大学生", source_post_id="p0")
    ctx = ContinuityContext(
        genre="romance",
        world="realistic",
        current_narrative="两人从剪辑室出来，走在教学楼路灯下谁也没先说话。",
        established_facts=["程野和搭档在剪辑室嘴硬拌嘴"],
    )

    qs = await agent.build_branch_queries(
        "按住程野递过来的盒子先问清楚",
        ctx,
        intent,
        prototype=proto,
    )
    assert qs
    assert all("程野" not in q for q in qs)

    # 1. 同题材（theme="恋爱"）关系转折帖，即使无虚构道具重合词，也应准予嫁接
    love_post = RawPostItem(
        content_id="love-1",
        title="和讨厌的人搭档一个月后突然心动了",
        theme="恋爱",
        story_signal=0.78,
        content_text=(
            "刚开始我和他见面就互相挑刺，连选个靠窗座位都能拌嘴三句，谁也不肯先低头。"
            "后来因为一个共同策划连续跑了两周校内外采访，他嘴上嫌我步子慢、要求多，"
            "自己却会在我忙到忘吃晚饭时默默买好热豆浆和三明治放到我手边，还会顺手帮我把散落的笔记理齐。"
            "那天散会后走夜路吹风，他突然停下来等我系鞋带，路灯照在肩膀上那一秒，"
            "我忽然意识到自己原来已经习惯了他在旁边拌嘴，甚至开始悄悄在意他跟别人说话的语气。"
        ),
    )
    ok_love, score_love, _ = await agent.evaluate_suitability(
        love_post,
        "顺势接过她拎着的塑料袋",
        ctx,
        proto,
        intent,
        topic_hint="romance",
    )
    assert ok_love is True
    assert score_love >= 0.38

    # 2. 恐怖/悬疑帖禁止混入言情局
    horror_post = RawPostItem(
        content_id="hor-1",
        title="深夜楼道监控拍到黑影敲门",
        theme="horror",
        story_signal=0.82,
        content_text=(
            "凌晨两点我发现门把手上夹着的头发不见了，从猫眼看见走廊尽头站着个不敲门的诡异黑影，正贴着墙角缓缓挪过来。"
            "我屏住呼吸不敢开灯，隔了十分钟那阵细碎的抓门声才慢慢退回楼梯井，门口却多了一张没有落款的泛黄字条。"
            "第二天一早我去找物业值班室调取监控，老保安盯着昨晚那个时间段的回放画面脸色发白，说那一层前年就空置停电了，劝我立刻收拾东西退租搬走。"
        ),
    )
    ok_hor, _, reason_hor = await agent.evaluate_suitability(
        horror_post,
        "顺势接过她拎着的塑料袋",
        ctx,
        proto,
        intent,
        topic_hint="romance",
    )
    assert ok_hor is False
    assert "主线基调" in reason_hor or "偏离" in reason_hor


@pytest.mark.asyncio
async def test_validator_catches_and_repairs_genre_drift_in_romance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非悬疑题材遇到跟踪/匿名便签/盗号选项时拦截并替补为言情安全选项，但悬疑题材正常放行。"""
    _make_offline(monkeypatch)
    validator = StoryValidatorAgent()

    thriller_choices = [
        CandidateChoiceSpec(choice_id="c1", label="反锁门蹲在门缝听外面脚步余音并查门把手头发", tension="bold"),
        CandidateChoiceSpec(choice_id="c2", label="拎包溜下负一层拍下登记簿缺页并追踪黑影", tension="twist"),
        CandidateChoiceSpec(choice_id="c3", label="发消息约她明天当面把误会和顾虑说清楚", tension="steady"),
    ]

    romance_ctx = ContinuityContext(
        genre="romance",
        world="realistic",
        step_index=3,
        total_stages=8,
        phase_score=0.4,
        current_narrative="雨停了，两人在楼下站定，手机屏幕亮着她发来的「到了，晚安」。",
    )
    rep_rom = await validator.audit_choices(romance_ctx, thriller_choices)
    assert rep_rom.passed is False
    drift_ids = {i.choice_id for i in rep_rom.issues if i.conflict_type == "genre_drift"}
    assert drift_ids == {"c1", "c2"}

    repaired, final_rep = await validator.audit_and_repair_choices(romance_ctx, thriller_choices)
    assert final_rep.passed is True
    assert set(final_rep.repaired_choice_ids) == {"c1", "c2"}
    assert repaired[2].label == thriller_choices[2].label
    assert all(i.conflict_type != "genre_drift" for i in final_rep.issues)

    # 同组选项放在 suspense 题材下不得误杀
    suspense_ctx = romance_ctx.model_copy(update={"genre": "suspense"})
    rep_sus = await validator.audit_choices(suspense_ctx, thriller_choices)
    assert not any(i.conflict_type == "genre_drift" for i in rep_sus.issues)


@pytest.mark.asyncio
async def test_continuation_rewrites_once_on_narrative_genre_drift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """言情局若首稿写出多条密室惊悚特征，ContinuationWriterAgent 会触发一次纠偏重写。"""
    monkeypatch.setenv("STRICT_LLM", "true")
    monkeypatch.setattr(LLMGateway, "is_live", property(lambda self: True))
    gw = LLMGateway(EngineSettings(deepseek_api_key="sk-fake", strict_llm=True))

    calls: list[str] = []

    async def fake_stream(system: str, user: str, **_kwargs):
        calls.append(user)
        if len(calls) == 1:
            yield (
                "<<<PLAN>>>计划<<<BODY>>>\n"
                "走廊尽头的灯闪烁了两下，你退回剪辑室后小心翼翼地把门反锁，抬手把台灯拧灭再贴近门板仔细听着外头若隐若现的脚步声。\n\n"
                "过了十秒，门缝底下忽然悄无声息地推进来一张白色匿名便签，上面用歪斜铅笔写着明天别带她，你蹲下来抽起纸条对照门口裁口方向，紧接着手机信号掉格跳了一下，她说刚才竟有人用你的号提前两分钟发了同样三个字的消息，而门把手上先前夹过的那根头发也不见了。"
                "你把便签翻到背面，纸纤维里还粘着一小截潮湿的头发；走廊监控灯忽然熄灭，手机又跳出一条来自你自己号码的未读短信，时间显示却比现在早了整整两分钟。"
            )
            return
        yield (
            "<<<PLAN>>>改回言情<<<BODY>>>\n"
            "你紧走几步推开楼道玻璃门时，看见她正抱着背包坐在石阶边低头看手机，听到你的动静她立刻把攥在手里的温热纸杯往身后藏了一半。\n\n"
            "「不是说好先打车回宿舍了，怎么一个人傻坐在这儿吹风？」你在她旁边半格台阶坐下来，故意把外套边往她那侧拉了半寸。\n\n"
            "「怕某人嘴硬又忘带伞，等下淋成落汤鸡还得回头来找我借吹风机。」她别开眼不看你，耳根却悄悄泛红，手指顺手把那杯热可可塞进你手里。"
                "你接过杯子时碰到她微凉的指尖，她立刻装作低头整理背包，嘴上催你快喝，自己却把伞柄往你手边挪了挪。石阶上的积水映着路灯，两个人都没有急着起身，刚才那点别扭也在热气里慢慢散开。"
        )

    async def fake_json(system: str, user: str, **_kwargs):
        if "conflict_type" in user or "时间线与上下文逻辑" in system:
            return {"passed": True, "irreversible_states": [], "issues": []}
        return {
            "choices": [
                {"choice_id": "c1", "tension": "bold", "label": "接过热可可问她刚才藏了什么", "hint": "直球拆穿她的口是心非"},
                {"choice_id": "c2", "tension": "steady", "label": "先陪她喝完可可再慢慢送她回宿舍", "hint": "克制却多留一段同行路"},
            ]
        }

    monkeypatch.setattr(gw, "stream_text", fake_stream)
    monkeypatch.setattr(gw, "chat_json", fake_json)

    writer = ContinuationWriterAgent(gw)
    pages, narrative, _bp, choices, val_report = await writer.continue_to_next_branch(
        chosen_label="下楼去追上她把话说明白",
        current_branch_point=BranchPoint(
            branch_id="bp1", order=1, what_happened_before="两人在楼梯口闹别扭",
            background="校园夜色", decision_trigger="停在门口", canonical_direction="追上去",
        ),
        next_planned_bp=None,
        prototype=ProtagonistPrototype(name="程野", gender="男", age="21岁", identity="大学生"),
        intent=Intent(theme="恋爱", tone="欢喜冤家", genre="romance"),
        context_before=ContinuityContext(genre="romance", current_narrative="她拎着包走出了门。"),
        step_index=1,
        total_rounds=6,
        pages_per_node=(2, 3),
        page_chars=(70, 120),
    )

    assert len(calls) == 2
    assert "严重偏航纠偏" in calls[1]
    assert "热可可" in narrative
    assert val_report.passed is True
    assert len(choices) == 2
    assert pages
