from __future__ import annotations

import asyncio

from app.core.genre_prompts import NOVEL_PARAGRAPH_GUIDANCE
from app.core.main_agent import MainAgent
from app.core.models import Choice, Intent, Ledger, PersonRecord, SpeechSegment, StoryNode
from app.core.pipeline.ledger_updater import LedgerUpdaterAgent
from app.core.pipeline.schemas import ProtagonistPrototype
from app.core.pipeline.visual_plan_agent import VisualPlanAgent
from app.core.protagonist_name import _FEMALE_CHAR_NAMES, ensure_ledger_persons_named, is_placeholder_character_name
from app.core.run_store import StoryRunStore
from app.core.speech_segments import build_speech_segments


def test_build_speech_segments_two_groups_and_cross_pairing() -> None:
    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="林舟", role="主角", locked=True),
            PersonRecord(person_id="p_npc", name="顾沉", role="配角", locked=True),
        ]
    )
    page = (
        "---SCENE:图书馆·清晨·晴---\n"
        "窗外阳光正好，你心里一紧，皱眉，伸手按住桌面，你低声问：「这记录怎么合在一起了？」"
        "顾沉抬头看了眼时间：「时候不早了，我送你先回去吧。」\n"
        "后来他们沿走廊往回走。\n"
        "顾沉挑了挑眉。"
    )
    segs = build_speech_segments(
        node_id="node-two-group",
        pages=[page],
        narrative=page,
        ledger=ledger,
        path_id="shared",
    )

    assert segs
    beat_types = [seg.beat_type for seg in segs]
    assert "environment" in beat_types
    assert "inner" in beat_types
    assert "expression" in beat_types
    assert any(seg.beat_type == "inner" and seg.text == "【皱眉】 你心里一紧" and seg.speaker_name == "你" for seg in segs)
    assert "dialogue" in beat_types
    assert "narration" in beat_types

    # 第一类内部不并列：「皱眉」与「伸手按住桌面」不合卡；仅紧邻台词的「伸手按住桌面」并入【...】台词卡
    # 第二类内部不并列：「你心里一紧」与对白分卡
    dialogue_segs = [seg for seg in segs if seg.beat_type == "dialogue"]
    assert len(dialogue_segs) == 2
    assert dialogue_segs[0].speaker_name == "你"
    assert dialogue_segs[0].text == "【伸手按住桌面】 这记录怎么合在一起了？"
    assert dialogue_segs[1].speaker_name == "顾沉"
    assert dialogue_segs[1].text == "【抬头看了眼时间】 时候不早了，我送你先回去吧"

    # 环境卡单独且不包含人物或台词；心理卡归属「你」且不包含对白
    env_segs = [seg for seg in segs if seg.beat_type == "environment"]
    assert all("「" not in seg.text and "这记录" not in seg.text for seg in env_segs)
    inner_seg = next(seg for seg in segs if seg.beat_type == "inner")
    assert inner_seg.speaker_name == "你"
    assert "这记录怎么合在一起了" not in inner_seg.text

    # 动作/神态与心理跨组并列（【动作/神态】 心理）且结尾无句号
    inner_paired_page = "林晚攥紧衣角，心里一沉，这下被看穿了。"
    inner_ledger = Ledger(persons=[PersonRecord(person_id="p_lw", name="林晚", role="配角", gender="女")])
    inner_segs = build_speech_segments(
        node_id="node-inner",
        pages=[inner_paired_page],
        narrative=inner_paired_page,
        ledger=inner_ledger,
        path_id="shared",
    )
    assert len(inner_segs) == 1
    assert inner_segs[0].beat_type == "inner"
    assert inner_segs[0].speaker_name == "林晚"
    assert inner_segs[0].text == "【攥紧衣角】 心里一沉，这下被看穿了"


def test_protagonist_and_unlisted_speaker_name_labels() -> None:
    empty_ledger = Ledger()
    page = (
        "你说：「门锁先别动。」\n"
        "苏晴低声说道：「刚才灯闪了一下。」\n"
        "你打字：「马上回来。」"
    )
    segs = build_speech_segments(
        node_id="node-names",
        pages=[page],
        narrative=page,
        ledger=empty_ledger,
        path_id="shared",
    )

    dialogues = [seg for seg in segs if seg.speaker_type == "character"]
    assert [(d.speaker_name, d.text) for d in dialogues] == [
        ("你", "门锁先别动"),
        ("苏晴", "刚才灯闪了一下"),
        ("你", "马上回来"),
    ]
    assert dialogues[1].character_id == "speaker:苏晴"


def test_heroine_pronoun_and_action_lead_in_and_alternating_dialogues() -> None:
    # 复现真实剧情场景：账本里女主名为「她」或有唯一女性配角「林晚」，动作铺垫后换行直接出对白 + 连续交替对话
    ledger_pronoun = Ledger(
        persons=[
            PersonRecord(person_id="p-protagonist", name="何砚", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p-heroine", name="她", role="配角", identity="同校女生"),
        ]
    )
    real_like_page = (
        "她正往桌角贴一张课程表，透明胶带按了两遍才对齐，头也没抬。\n\n"
        "「后面黑板反光，我忍很久了。正好换个前排试试。」\n\n"
        "下课铃响的时候，你终于把书翻到下一页，她突然把笔记往你这边推了两公分。\n\n"
        "「第三题我跳步了，你要看就趁现在。」\n\n"
        "「我没说要借。」\n\n"
        "「那你盯着我本子看了半节课？」\n\n"
        "你张了张嘴，她把笔记又往回收，嘴角那点弧度收得很及时。\n\n"
        "你低头翻自己的草稿纸，听见自己说：「……放这儿吧，我晚上还你。」"
    )
    segs = build_speech_segments(
        node_id="node-real-p0",
        pages=[real_like_page],
        narrative=real_like_page,
        ledger=ledger_pronoun,
        path_id="root",
    )
    dlgs = [s for s in segs if s.beat_type == "dialogue"]
    assert len(dlgs) == 5
    her_name = dlgs[0].speaker_name
    assert her_name is not None
    assert her_name in _FEMALE_CHAR_NAMES
    assert not is_placeholder_character_name(her_name)
    assert [(d.speaker_name, d.text) for d in dlgs] == [
        (her_name, "【头也没抬】 后面黑板反光，我忍很久了。正好换个前排试试"),
        (her_name, "【突然把笔记往你这边推了两公分】 第三题我跳步了，你要看就趁现在"),
        ("你", "我没说要借"),
        (her_name, "那你盯着我本子看了半节课？"),
        ("你", "【低头翻自己的草稿纸】 ……放这儿吧，我晚上还你"),
    ]
    all_speakers = {s.speaker_name for s in segs if s.speaker_name}
    assert all_speakers <= {her_name, "你"}

    # 当账本已有明确女主名字「林晚」时，「她」同样映射到「林晚」
    named_ledger = Ledger(
        persons=[
            PersonRecord(person_id="p-protagonist", name="何砚", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p-linwan", name="林晚", role="配角", gender="女", identity="同校女生"),
        ]
    )
    named_segs = build_speech_segments(
        node_id="node-named",
        pages=["林晚【抬头看了眼时间】「时候不早了，我送你先回去吧。」\n\n「好。」"],
        narrative="",
        ledger=named_ledger,
        path_id="root",
    )
    assert [(s.beat_type, s.speaker_name, s.text) for s in named_segs] == [
        ("dialogue", "林晚", "【抬头看了眼时间】 时候不早了，我送你先回去吧"),
        ("dialogue", "你", "好"),
    ]


def test_visual_plan_preserves_paired_bracket_cues_and_scene_marks() -> None:
    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="林舟", role="主角", locked=True),
            PersonRecord(person_id="p_lw", name="林晚", role="配角", gender="女", locked=True),
        ]
    )
    page = "---SCENE:老街巷口·傍晚·小雨---\n林晚抬头看了眼时间：「时候不早了，我送你先回去吧。」"
    segs = build_speech_segments(
        node_id="node-plan",
        pages=[page],
        narrative=page,
        ledger=ledger,
        path_id="shared",
    )

    plan = VisualPlanAgent().build_plan(
        node_id="node-plan",
        pages=[page],
        speech_segments=segs,
        bible=None,
        scene_registry={},
        ledger=ledger,
        path_id="shared",
    )

    assert len(plan.beats) == len(segs)
    assert any(seg.beat_type == "environment" and "老街巷口" in seg.text for seg in segs)
    assert any(
        b.mode == "dialogue" and b.text == "【抬头看了眼时间】 时候不早了，我送你先回去吧"
        for b in plan.beats
    )


def test_ensure_node_visual_upgrades_legacy_segments_without_beat_type(tmp_path) -> None:
    store = StoryRunStore(db_path=tmp_path / "upgrade.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save)
    run = agent.create_run(Intent(theme="青春", genre="romance"), entry_mode="direct")
    run.ledger.persons = [
        PersonRecord(person_id="p-protagonist", name="何砚", role="protagonist", gender="男", locked=True),
        PersonRecord(person_id="p-her", name="她", role="配角", identity="同校女生"),
    ]
    node = StoryNode(
        node_id="node-legacy",
        run_id=run.run_id,
        path_id="root",
        pages=["她抬头看了眼时间：\n\n「正好换个前排试试。」"],
        narrative="她抬头看了眼时间：\n\n「正好换个前排试试。」",
        choices=[Choice(choice_id="c1", label="继续")],
        speech_segments=[
            SpeechSegment(
                segment_id="old-1",
                page_index=0,
                order=1,
                speaker_type="narrator",
                character_id=None,
                text="她抬头看了眼时间：正好换个前排试试。",
            )
        ],
    )
    run.tree.root_id = node.node_id
    run.tree.current_node_id = node.node_id
    run.tree.add(node)
    store.save(run)

    asyncio.run(agent.ensure_node_visual(run, node))
    resolved_her = next(p for p in run.ledger.persons if p.person_id == "p-her")
    assert resolved_her.name in _FEMALE_CHAR_NAMES
    assert "她" in resolved_her.aliases
    assert any(
        s.beat_type == "dialogue" and s.speaker_name == resolved_her.name and "正好换个前排试试" in s.text
        for s in node.speech_segments
    )


def test_novel_paragraph_guidance_includes_two_group_and_heroine_naming_rule() -> None:
    assert "【两类表达边界与逻辑】" in NOVEL_PARAGRAPH_GUIDANCE
    assert "语言（直接对白）、动作、神态、心理、旁白、环境" in NOVEL_PARAGRAPH_GUIDANCE
    assert "第一类为【动作描写、神态描写】" in NOVEL_PARAGRAPH_GUIDANCE
    assert "第二类为【语言描写（直接对白）、心理描写】" in NOVEL_PARAGRAPH_GUIDANCE
    assert "严禁写「【数着】」「【伸手】」" in NOVEL_PARAGRAPH_GUIDANCE
    assert "严禁整段只写「她/他」「前同事」「老板」「对象」等无名代称" in NOVEL_PARAGRAPH_GUIDANCE


def test_removes_redundant_speech_predicates_and_avoids_over_fragmentation() -> None:
    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p-protagonist", name="何砚", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p-her", name="林晚", role="配角", gender="女", identity="同校女生"),
        ]
    )
    page = (
        "林晚：「明天不是周三。」\n\n"
        "「我知道。」你说。\n\n"
        "「所以呢？」你问。\n\n"
        "你哦了一声，坐下。\n\n"
        "她把书包从旁边空桌的抽屉里抽出来，动作干脆，连问一句“行不行”的意思都没有。"
    )
    segs = build_speech_segments(
        node_id="node-concise",
        pages=[page],
        narrative=page,
        ledger=ledger,
        path_id="root",
    )

    texts = [s.text for s in segs]
    assert not any(t.strip("。，： ") in {"你说", "你问", "她说", "他问"} for t in texts)
    assert "【哦了一声，坐下】" in texts
    assert "【把书包从旁边空桌的抽屉里抽出来，动作干脆，连问一句“行不行”的意思都没有】" in texts

    sit_seg = next(s for s in segs if s.text == "【哦了一声，坐下】")
    assert sit_seg.beat_type == "action"
    assert sit_seg.speaker_name == "你"

    bag_seg = next(s for s in segs if "把书包从旁边空桌的抽屉里抽出来" in s.text)
    assert bag_seg.beat_type == "action"
    assert bag_seg.speaker_name == "林晚"


def test_bidirectional_cross_group_pairs_and_mandatory_character_nameplates() -> None:
    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="何砚", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_lw", name="林晚", role="配角", gender="女", locked=True),
        ]
    )
    page = (
        "---SCENE:教学楼走廊·傍晚·晴---\n"
        "走廊风声有点凉。\n\n"
        "林晚皱了皱眉。\n\n"
        "她伸手推开楼梯间铁门。\n\n"
        "「怎么还没走？」\n\n"
        "「时候不早了，我送你先回去吧。」林晚抬头看了眼时间。\n\n"
        "林晚心里一沉，攥紧了衣角。\n\n"
        "苏晴微笑着站在拐角。\n\n"
        "你挑了挑眉，把门拉住。"
    )
    segs = build_speech_segments(
        node_id="node-bidir-mandatory",
        pages=[page],
        narrative=page,
        ledger=ledger,
        path_id="root",
    )

    assert any(
        s.beat_type == "dialogue"
        and s.speaker_name == "林晚"
        and s.text == "【抬头看了眼时间】 时候不早了，我送你先回去吧"
        for s in segs
    )
    assert any(
        s.beat_type == "inner"
        and s.speaker_name == "林晚"
        and s.text == "【攥紧了衣角】 林晚心里一沉"
        for s in segs
    )
    assert any(s.beat_type == "expression" and s.speaker_name == "苏晴" for s in segs)
    assert any(s.beat_type == "expression" and s.speaker_name == "你" and "挑了挑眉" in s.text for s in segs)
    assert any(s.beat_type == "action" and s.speaker_name == "你" and "把门拉住" in s.text for s in segs)

    # 原则底线：凡出现语言/动作/神态/心理四种描写之一，左上角必须标出对应人物
    char_beats = [s for s in segs if s.beat_type in ("dialogue", "action", "expression", "inner")]
    assert char_beats
    for seg in char_beats:
        assert seg.speaker_type == "character", f"missing character speaker_type on {seg}"
        assert seg.character_id, f"missing character_id on {seg}"
        assert seg.speaker_name, f"missing speaker_name on {seg}"


def test_mid_split_quotes_coalesce_and_trailing_statement_punctuation_cleaned() -> None:
    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="何砚", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_lz", name="路知遥", role="配角", gender="女", locked=True),
        ]
    )
    page = (
        "---SCENE:教学楼三层走廊·午休·晴---\n"
        "「上钩这词用得，」路知遥【歪了歪头】「我又不是鱼。」\n\n"
        "你【把报名表往怀里收了收】，我还没开始动员，你就主动上钩了？\n\n"
        "「巧克力，」你举着那板东西，「你的？」\n\n"
        "「便利贴上写『别低血糖』，」你说，「全年级知道的就几个。」\n\n"
        "你【停下脚步】。\n\n"
        "路知遥【摆摆手】「比赛完再说！」"
    )
    segs = build_speech_segments(
        node_id="node-clean-punct",
        pages=[page],
        narrative=page,
        ledger=ledger,
        path_id="root",
    )

    assert all(not s.text.endswith(("。", "，", ",", "；", ";", "：", ":", "、")) for s in segs)
    pairs = [(s.beat_type, s.speaker_name, s.text) for s in segs]
    assert ("dialogue", "路知遥", "【歪了歪头】 上钩这词用得，我又不是鱼") in pairs
    assert ("dialogue", "你", "【把报名表往怀里收了收】 我还没开始动员，你就主动上钩了？") in pairs
    assert ("dialogue", "你", "【举着那板东西】 巧克力，你的？") in pairs
    assert ("dialogue", "你", "便利贴上写『别低血糖』，全年级知道的就几个") in pairs
    assert ("action", "你", "【停下脚步】") in pairs
    assert ("dialogue", "路知遥", "【摆摆手】 比赛完再说！") in pairs

    plan = VisualPlanAgent().build_plan(
        node_id="node-clean-punct",
        pages=[page],
        speech_segments=segs,
        bible=None,
        scene_registry={},
        ledger=ledger,
        path_id="root",
    )
    assert len(plan.beats) == len(segs)


def test_page_pronoun_mapping_and_llm_generation_attribution(tmp_path) -> None:
    from app.core.speech_segments import attribute_speech_segments_with_llm

    # 账本里有多个无 gender 标注的配角时，当前页只出现了「路知遥」，页内「她」应精确归属到「路知遥」
    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="谢临", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_lz", name="路知遥", role="配角", gender=""),
            PersonRecord(person_id="p_boss", name="旧书店老板", role="配角", gender=""),
        ]
    )
    page = (
        "说话的人叫路知遥。\n\n"
        "走廊那头有人抱着篮球跑过，地板咚咚响。\n\n"
        "她【停下脚步】「嗯？」\n\n"
        "你看着她。\n\n"
        "你忽然想起来——她今天怎么知道你没吃午饭。\n\n"
        "她把拖把往肩上一扛，走得比刚才快。\n\n"
        "一只手把水杯往你这边推了两寸。\n\n"
        "门框边忽然多了一道影子。"
    )
    segs = build_speech_segments(
        node_id="node-page-pron",
        pages=[page],
        narrative=page,
        ledger=ledger,
        path_id="root",
    )
    by_text = {s.text: s for s in segs}
    assert by_text["走廊那头有人抱着篮球跑过，地板咚咚响"].beat_type == "environment"
    assert by_text["走廊那头有人抱着篮球跑过，地板咚咚响"].speaker_name is None
    assert by_text["【停下脚步】 嗯？"].speaker_name == "路知遥"
    assert by_text["【看着她】"].beat_type == "expression"
    assert by_text["【看着她】"].speaker_name == "你"
    assert by_text["你忽然想起来——她今天怎么知道你没吃午饭"].beat_type == "inner"
    assert by_text["你忽然想起来——她今天怎么知道你没吃午饭"].speaker_name == "你"
    assert by_text["【把拖把往肩上一扛，走得比刚才快】"].beat_type == "action"
    assert by_text["【把拖把往肩上一扛，走得比刚才快】"].speaker_name == "路知遥"
    assert by_text["【一只手把水杯往你这边推了两寸】"].beat_type == "action"
    assert by_text["门框边忽然多了一道影子"].beat_type == "narration"

    # 生成期结构化 LLM 校准：所有人物卡带归属人名，旁白与环境描写归属清空；升级为动作/神态时自动加【】
    class _FakeLiveLLM:
        is_live = True

        async def chat_json(self, system: str, user: str, **kwargs):
            import json

            payload = json.loads(user)
            cards = []
            for card in payload["cards"]:
                txt = card["text"]
                if "说话的人" in txt:
                    cards.append({"idx": card["idx"], "beat_type": "narration", "speaker": "路知遥"})  # 旁白应强制清空
                elif "有人抱着篮球" in txt:
                    cards.append({"idx": card["idx"], "beat_type": "environment", "speaker": "你"})  # 环境应强制清空
                elif "一只手" in txt:
                    cards.append({"idx": card["idx"], "beat_type": "action", "speaker": "路知遥"})
                elif "多了一道影子" in txt:
                    cards.append({"idx": card["idx"], "beat_type": "expression", "speaker": "路知遥"})
                elif "把拖把" in txt:
                    cards.append({"idx": card["idx"], "beat_type": "action", "speaker": "路知遥"})
                else:
                    cards.append({"idx": card["idx"], "beat_type": card["hint_type"], "speaker": card["hint_speaker"] or "你"})
            return {"cards": cards}

    changed = asyncio.run(
        attribute_speech_segments_with_llm(
            _FakeLiveLLM(),
            pages=[page],
            segments=segs,
            ledger=ledger,
            path_id="root",
        )
    )
    assert changed is True
    assert by_text["说话的人叫路知遥"].beat_type == "narration"
    assert by_text["说话的人叫路知遥"].speaker_name is None
    assert by_text["走廊那头有人抱着篮球跑过，地板咚咚响"].speaker_name is None
    water_seg = next(s for s in segs if "把水杯往你这边推了两寸" in s.text)
    assert water_seg.beat_type == "action"
    assert water_seg.speaker_name == "路知遥"
    assert water_seg.text == "【一只手把水杯往你这边推了两寸】"
    shadow_seg = next(s for s in segs if "多了一道影子" in s.text)
    assert shadow_seg.beat_type == "expression"
    assert shadow_seg.speaker_name == "路知遥"
    assert shadow_seg.text == "【门框边忽然多了一道影子】"

    # ensure_node_visual 会自动修复旧版带卡尾标点或裸【...】旁白的缓存存档
    store = StoryRunStore(db_path=tmp_path / "stale-upgrade.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save)
    run = agent.create_run(Intent(theme="青春", genre="romance"), entry_mode="direct")
    run.ledger.persons = ledger.persons
    node = StoryNode(
        node_id="node-stale",
        run_id=run.run_id,
        path_id="root",
        pages=["你【把报名表往怀里收了收】，我还没开始动员，你就主动上钩了？"],
        narrative="你【把报名表往怀里收了收】，我还没开始动员，你就主动上钩了？",
        choices=[Choice(choice_id="c1", label="继续")],
        speech_segments=[
            SpeechSegment(
                segment_id="old-1",
                page_index=0,
                order=1,
                speaker_type="narrator",
                character_id=None,
                beat_type="narration",
                text="你【把报名表往怀里收了收】，我还没开始动员，你就主动上钩了？",
            )
        ],
    )
    run.tree.root_id = node.node_id
    run.tree.current_node_id = node.node_id
    run.tree.add(node)
    store.save(run)

    asyncio.run(agent.ensure_node_visual(run, node))
    assert node.speech_segments[0].beat_type == "dialogue"
    assert node.speech_segments[0].speaker_name == "你"
    assert node.speech_segments[0].text == "【把报名表往怀里收了收】 我还没开始动员，你就主动上钩了？"
    # _needs_segment_upgrade 应能识别旧版含 "】," 的残余格式
    assert MainAgent._needs_segment_upgrade([
        SpeechSegment(
            segment_id="legacy-comma",
            page_index=0,
            order=1,
            speaker_type="character",
            character_id="p_pro",
            speaker_name="你",
            beat_type="dialogue",
            text="【把报名表往怀里收了收】，我还没开始动员",
        )
    ]) is True


def test_no_placeholder_names_or_common_noun_speakers_across_ledger_and_pages(tmp_path) -> None:
    # 1. 账本兜底：把「前同事」「旧书店老板」「对象」「她」全部换成真实中文名并保留原称谓在 aliases；「她」严格取女生名
    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="沈知", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_colleague", name="前同事", role="supporting", identity="前同事"),
            PersonRecord(person_id="p_boss", name="旧书店老板", role="supporting", identity="旧书店老板"),
            PersonRecord(person_id="p_her", name="她", role="supporting", identity="他高中的同学"),
        ]
    )
    changed = ensure_ledger_persons_named(ledger, seed_prefix="run-check")
    assert changed is True
    by_id = {p.person_id: p for p in ledger.persons}
    assert not is_placeholder_character_name(by_id["p_colleague"].name)
    assert "前同事" in by_id["p_colleague"].aliases
    assert not is_placeholder_character_name(by_id["p_boss"].name)
    assert "旧书店老板" in by_id["p_boss"].aliases
    assert by_id["p_her"].name in _FEMALE_CHAR_NAMES
    assert "她" in by_id["p_her"].aliases

    # 2. 账本确定性角色抽取：出现「前同事/老板」等关系词时直接起真实姓名而非把职业词写进 person.name
    updater = LedgerUpdaterAgent()
    delta = updater._deterministic_extract(
        chosen_label="",
        narrative="前同事把辞职信搁在桌上，旧书店老板抬头看了你一眼。",
        prototype=ProtagonistPrototype(name="沈知", gender="男"),
        existing_persons=[PersonRecord(person_id="p_pro", name="沈知", role="protagonist", locked=True)],
        step_index=0,
        prior_active_tags=None,
        branch_post=None,
    )
    added_names = [c["name"] for c in delta.new_characters]
    assert len(added_names) == 2
    assert all(not is_placeholder_character_name(n) for n in added_names)
    all_aliases = {alias for c in delta.new_characters for alias in (c.get("aliases") or [])}
    assert {"前同事", "老板"} <= all_aliases

    # 3. 多页正文跨页识别真实人物「温知许」「陆则衍」，同时严禁把普通名词/短语误抽为人名
    pages = [
        (
            "温知许坐在窗边，手里拿着杯子。\n\n"
            "「你妈打电话给我妈，我妈又打给我。」\n\n"
            "透明胶带按了两遍，声音有点轻：「我先走了。」\n\n"
            "旁边的陆则衍伸手把椅子拉开。"
        ),
        (
            "温知许没抬头，指节有点白：「等一下。」\n\n"
            "估计很快就有消息。\n\n"
            "她把笔记本合上，递了过来。\n\n"
            "「但你别告诉别人。」\n\n"
            "手里拎着的袋子晃了一下，她转身进了走廊。"
        ),
    ]
    segs = build_speech_segments(
        node_id="node-no-noise",
        pages=pages,
        narrative="\n\n".join(pages),
        ledger=Ledger(persons=[PersonRecord(person_id="p_pro", name="沈知", role="protagonist", gender="男", locked=True)]),
        path_id="root",
    )
    speakers = {s.speaker_name for s in segs if s.speaker_name}
    assert "温知许" in speakers
    assert "陆则衍" in speakers
    forbidden_noise = {
        "她", "他", "前同事", "老板", "对象", "透明胶带", "声音有", "指节有",
        "语气和", "手里", "旁边", "估计", "但你", "发现她", "再打", "很快", "是你妈", "温知许没",
    }
    assert not (speakers & forbidden_noise), f"unexpected speakers leaked: {speakers & forbidden_noise}"

    # 4. 旧存档卡片自带占位名时，ensure_node_visual 会自动重修为真实中文姓名
    store = StoryRunStore(db_path=tmp_path / "placeholder-upgrade.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save)
    run = agent.create_run(Intent(theme="职场", genre="urban"), entry_mode="direct")
    run.ledger.persons = [
        PersonRecord(person_id="p-pro", name="沈知", role="protagonist", gender="男", locked=True),
        PersonRecord(person_id="p-col", name="前同事", role="配角", identity="前同事"),
    ]
    node = StoryNode(
        node_id="node-old-placeholder",
        run_id=run.run_id,
        path_id="root",
        pages=["他把咖啡推过来：\n\n「明天记得签字。」"],
        narrative="他把咖啡推过来：\n\n「明天记得签字。」",
        choices=[Choice(choice_id="c1", label="继续")],
        speech_segments=[
            SpeechSegment(
                segment_id="old-p1",
                page_index=0,
                order=1,
                speaker_type="character",
                character_id="p-col",
                speaker_name="前同事",
                beat_type="dialogue",
                text="明天记得签字",
            )
        ],
    )
    run.tree.root_id = node.node_id
    run.tree.current_node_id = node.node_id
    run.tree.add(node)
    store.save(run)

    asyncio.run(agent.ensure_node_visual(run, node))
    upgraded_col = next(p for p in run.ledger.persons if p.person_id == "p-col")
    assert not is_placeholder_character_name(upgraded_col.name)
    assert all(
        s.speaker_name == upgraded_col.name
        for s in node.speech_segments
        if s.beat_type in ("dialogue", "action", "expression", "inner")
    )


def test_short_dialogue_and_inner_cards_merge_without_mixing_speakers() -> None:
    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="沈知", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_her", name="温知许", role="配角", gender="女", locked=True),
        ]
    )
    page = (
        "温知许：「算了。」\n\n"
        "温知许：「当我没问。」\n\n"
        "你回了一个字：「嗯。」\n\n"
        "你按灭屏幕。\n\n"
        "温知许：「嗯？」\n\n"
        "她补充道：「我们走吧。」\n\n"
        "你心里一沉。\n\n"
        "糟了。\n\n"
        "这下肯定被她看穿了。\n\n"
        "你：「你先坐。」\n\n"
        "温知许：「不用。」\n\n"
        "你：「那我走了。」"
    )
    segs = build_speech_segments(
        node_id="node-short-merge",
        pages=[page],
        narrative=page,
        ledger=ledger,
        path_id="root",
    )
    pairs = [(s.beat_type, s.speaker_name, s.text) for s in segs]

    assert ("dialogue", "温知许", "算了，当我没问") in pairs
    assert ("dialogue", "你", "【按灭屏幕】 嗯") in pairs
    assert ("dialogue", "温知许", "嗯？我们走吧") in pairs
    assert any(
        bt == "inner" and spk == "你" and "糟了" in txt and "你心里一沉" in txt
        for bt, spk, txt in pairs
    )
    # 不同说话人的交替短句严禁混并到别人名下
    assert ("dialogue", "温知许", "不用") in pairs
    assert ("dialogue", "你", "那我走了") in pairs
    # 未配对成「【按灭屏幕】，嗯」的孤立超短片段「嗯」已消除
    assert not any(bt == "dialogue" and txt == "嗯" for bt, _spk, txt in pairs)


def test_action_and_expression_brackets_and_logical_cue_polishing() -> None:
    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="沈知", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_her", name="温知许", role="supporting", gender="女", locked=True),
        ]
    )
    page = (
        "「那就，前同事，高中同学，」你数着，「双重关系，加个病号慰问，合理吧。」\n\n"
        "温知许偏过头看向窗外。\n\n"
        "她咬着吸管，含糊地，「那我要是感冒了怎么办。」\n\n"
        "温知许忽然开口：「算了，不提了。」\n\n"
        "但你低头看英语书的时候，她语气平常得让你怀疑刚才的问题是不是自己听错了。"
    )
    segs = build_speech_segments(
        node_id="node-logical-cue",
        pages=[page],
        narrative=page,
        ledger=ledger,
        path_id="root",
    )
    pairs = [(s.beat_type, s.speaker_name, s.text) for s in segs]

    assert ("dialogue", "你", "【掰着手指头数着】 那就，前同事，高中同学，双重关系，加个病号慰问，合理吧") in pairs
    assert ("action", "温知许", "【偏过头看向窗外】") in pairs
    assert ("dialogue", "温知许", "【咬着吸管】 那我要是感冒了怎么办") in pairs
    # 独立动作/神态卡片一律使用【...】括起
    for seg in segs:
        if seg.beat_type in ("action", "expression"):
            assert seg.text.startswith("【") and seg.text.endswith("】"), seg
    # 「忽然开口」作为说话谓词不输出残缺【忽然开口】
    assert not any("【忽然开口】" in s.text or "【数着】" in s.text for s in segs)
    # 「但你……让你怀疑……」归属 protagonists「你」而非错标给温知许
    doubt_seg = next(s for s in segs if "怀疑刚才的问题" in s.text)
    assert doubt_seg.beat_type == "inner"
    assert doubt_seg.speaker_name == "你"




