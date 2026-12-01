"""文风问答与 Few-shot 写作限制回归测试。"""

from __future__ import annotations

import asyncio

from app.modules.guide.prompts import (
    WRITING_STYLE_PACKS,
    build_system_prompt,
    resolve_writing_style,
    select_genre,
)
from app.modules.story.models import Intent
from app.modules.guide import service as guide_skill
from app.modules.story.agents.continuation import ContinuityContext, ContinuationWriterAgent
from app.modules.story.legacy_opening.opening_candidates import OpeningSelectorAgent
from app.modules.story.agents.schemas import ProtagonistPrototype
from app.modules.story.agents.compose import StoryComposeAgent


def test_guide_collects_writing_style_with_default_last_and_no_custom():
    async def _run():
        r1 = await guide_skill.chat_turn(None, [])
        assert r1["missing_fields"] == [
            "story_wish", "tone", "time_budget", "protagonist_gender", "writing_style",
        ]

        # 一句话带前四项，但没指定文风（“修仙爽文”不应误判成网文文风）
        r2 = await guide_skill.chat_turn(
            None,
            [{"role": "user", "content": "修仙爽文，一路打脸，二十分钟，男主"}],
            r1["tables"],
            meta=r1["meta"],
        )
        assert r2["missing_fields"] == ["writing_style"]
        q = r2["ask_user"]["questions"][0]
        assert q["targetField"] == "writing_style"
        assert q["allowCustom"] is False
        assert [o["label"] for o in q["options"]] == ["古风", "网文", "现代", "日轻", "默认"]

        # 自定义非预设词应被拒绝（不会跳过）
        r_bad = await guide_skill.chat_turn(
            None,
            [{"role": "user", "content": "随随便便自定义一种"}],
            r2["tables"],
            answers={"writing_style": "随随便便自定义一种"},
            meta=r2["meta"],
        )
        assert r_bad["missing_fields"] == ["writing_style"]

        # 选「默认」进入确认，Intent.writing_style 留空以走主题默认文风
        r_def = await guide_skill.chat_turn(
            None,
            [{"role": "user", "content": "默认"}],
            r2["tables"],
            answers={"writing_style": "默认"},
            meta=r2["meta"],
        )
        assert r_def["missing_fields"] == []
        assert r_def["need_confirm"] is True
        assert r_def["tables"]["user_facts"]["writing_style"] == "default"
        assert Intent.from_blueprint_tables(r_def["tables"]).writing_style == ""

        # 选「日轻」写入 light_novel
        r_ln = await guide_skill.chat_turn(
            None,
            [{"role": "user", "content": "日轻"}],
            r2["tables"],
            answers={"writing_style": "日轻"},
            meta=r2["meta"],
        )
        assert r_ln["need_confirm"] is True
        assert r_ln["tables"]["user_facts"]["writing_style"] == "light_novel"
        assert "日轻" in r_ln["ask_user"]["questions"][0]["recap"]
        assert Intent.from_blueprint_tables(r_ln["tables"]).writing_style == "light_novel"

    asyncio.run(_run())


def test_writing_style_prompts_and_few_shot_injection():
    romance_intent_default = Intent(theme="恋爱", tone="温情", genre="romance")
    pack = select_genre(romance_intent_default)
    default_sys = build_system_prompt(pack, "step")
    assert "指定文风硬性限制" not in default_sys
    assert resolve_writing_style("default") is None
    assert resolve_writing_style("") is None

    for style_id, expected_snippet in (
        ("ancient", "古风文风示范微片段"),
        ("webnovel", "网文文风示范微片段"),
        ("modern", "现代文风示范微片段"),
        ("light_novel", "日轻文风示范微片段"),
    ):
        style_pack = WRITING_STYLE_PACKS[style_id]
        styled_sys = build_system_prompt(pack, "step", writing_style=style_id)
        assert f"指定文风硬性限制：{style_pack.label}" in styled_sys
        assert expected_snippet in styled_sys
        assert style_pack.few_shot in styled_sys
        for word in style_pack.banned:
            assert word in styled_sys

    # 日轻需开放高频短对白，不保留冲突的“避免频繁一句话一段”
    ln_sys = build_system_prompt(pack, "step", writing_style="light_novel")
    assert "避免频繁一句话一段" not in ln_sys
    assert "轻小说节奏优先" in ln_sys

    # StoryComposeAgent._build_opening_prompt 应完整带上指定文风与 few-shot
    composer = StoryComposeAgent()
    sys_open, usr_open = composer._build_opening_prompt(
        Intent(theme="恋爱", tone="欢喜冤家", genre="romance", writing_style="light_novel"),
        None,
        [],
    )
    assert "指定文风硬性限制：日轻" in sys_open
    assert "日轻文风示范微片段" in sys_open
    assert "指定文风：日轻" in usr_open


def test_continuation_and_ending_propagate_writing_style():
    seen_systems: list[str] = []

    class CaptureLLM:
        is_live = True
        strict_required = True

        def ensure_live(self):
            return None

        async def stream_text(self, system, user, **_kwargs):
            seen_systems.append(system)
            pages = (
                "檐角残雪化作水珠滴在青砖上，你把温过的瓷盏推到桌案对面，茶烟正袅袅升起，窗外石阶还泛着湿润的寒意。\n\n"
                "「这桩搁置十年的旧案，你如今当真要亲手翻出来查个水落石出？」\n\n"
                "---PAGE---\n\n"
                "他垂下眼帘没有立刻作声，只慢条斯理地将袖口那半截褪色流苏往里收了收，指节却停在木案边缘没有移开。\n\n"
                "「既冒雨敲了这扇门，总不好连茶都没喝完就空手回姑苏去。」"
            )
            yield pages

        async def chat_json(self, *_args, **_kwargs):
            return {
                "choices": [
                    {"label": "顺手抢走那罐汤", "hint": "先占便宜再拌嘴", "tension": "bold"},
                    {"label": "转身去按另一罐", "hint": "嘴硬着保持距离", "tension": "steady"},
                    {"label": "直接问他怎么在这", "hint": "打探他大半夜出现的原因", "tension": "twist"},
                ]
            }

        async def chat_text(self, system, user, **_kwargs):
            seen_systems.append(system)
            return (
                "===TITLE===\n雨夜旧案\n"
                "===OPENING===\n檐角残雪化作水珠滴在青砖上。你推开那扇半掩的木门时，堂内茶烟正袅袅散开，案头那半盏温过的青瓷茶盏还留着几分余热。\n\n"
                "「这桩搁置多年的旧账，你如今真打算亲自翻出来仔细问问？」茶台那头的人并未抬头，只慢条斯理地将袖口折进三分。\n"
                "===STORYLINE===\n旧案重查，各方试探与微末线索逐步浮出水面。"
            )

    async def _run():
        llm = CaptureLLM()
        writer = ContinuationWriterAgent(llm)
        intent = Intent(theme="恋爱", tone="欢喜冤家", genre="romance", writing_style="ancient")
        proto = ProtagonistPrototype(
            name="沈知意", gender="女", age="20岁", identity="书画学徒",
            background="清贫学徒", source_post_id="p1",
        )
        ctx = ContinuityContext(
            step_index=1, total_stages=5,
            current_narrative="你踏进雨夜的书肆。",
            established_facts=[],
        )
        await writer.continue_to_next_branch(
            chosen_label="推门进去", current_branch_point=None, next_planned_bp=None,
            prototype=proto, intent=intent, context_before=ctx, step_index=1, total_rounds=5,
            pages_per_node=(2, 3), page_chars=(40, 120),
        )
        await writer.write_final_ending(
            chosen_label="收下那半幅画", prototype=proto, intent=intent,
            context_before=ctx, pages_per_node=(2, 3), page_chars=(40, 120),
        )
        await OpeningSelectorAgent(llm).generate_llm_predicted_openings(intent, count=1)
        assert len(seen_systems) >= 3
        assert all("指定文风硬性限制：古风" in s for s in seen_systems)
        assert all("古风文风示范微片段" in s for s in seen_systems)

    asyncio.run(_run())
