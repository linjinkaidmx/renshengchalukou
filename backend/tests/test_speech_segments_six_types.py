from __future__ import annotations

import asyncio

from app.modules.guide.prompts import NOVEL_PARAGRAPH_GUIDANCE
from app.modules.story.service import MainAgent
from app.modules.story.models import Choice, Intent, Ledger, PersonRecord, SpeechSegment, StoryNode
from app.modules.story.agents.ledger import LedgerUpdaterAgent
from app.modules.story.agents.schemas import ProtagonistPrototype
from app.modules.story.agents.visual import VisualPlanAgent
from app.common.text_utils import _FEMALE_CHAR_NAMES, ensure_ledger_persons_named, is_placeholder_character_name
from app.modules.story.repository import StoryRunStore
from app.modules.voice.speech_parser import build_speech_segments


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
    assert any(
        seg.beat_type == "inner"
        and seg.text == "【皱眉】 你心里一紧"
        and seg.speaker_name is None
        and seg.character_id is None
        for seg in segs
    )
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

    # 环境卡单独且不包含人物或台词；心理卡左上角不标注归属人且不包含对白
    env_segs = [seg for seg in segs if seg.beat_type == "environment"]
    assert all("「" not in seg.text and "这记录" not in seg.text for seg in env_segs)
    inner_seg = next(seg for seg in segs if seg.beat_type == "inner")
    assert inner_seg.speaker_type == "narrator"
    assert inner_seg.speaker_name is None
    assert inner_seg.character_id is None
    assert "这记录怎么合在一起了" not in inner_seg.text

    # 动作/神态与心理跨组并列（【动作/神态】 心理）且结尾无句号，心理卡仍不标明左上角所属人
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
    assert inner_segs[0].speaker_name is None
    assert inner_segs[0].character_id is None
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
        and s.speaker_name is None
        and s.character_id is None
        and s.text == "【攥紧了衣角】 林晚心里一沉"
        for s in segs
    )
    assert any(s.beat_type == "expression" and s.speaker_name == "苏晴" for s in segs)
    assert any(s.beat_type == "expression" and s.speaker_name == "你" and "挑了挑眉" in s.text for s in segs)
    assert any(s.beat_type == "action" and s.speaker_name == "你" and "把门拉住" in s.text for s in segs)

    # 原则底线：语言/动作/神态必须标出对应人物；心理描写左上角一律不标人名或「你」
    char_beats = [s for s in segs if s.beat_type in ("dialogue", "action", "expression")]
    assert char_beats
    for seg in char_beats:
        assert seg.speaker_type == "character", f"missing character speaker_type on {seg}"
        assert seg.character_id, f"missing character_id on {seg}"
        assert seg.speaker_name, f"missing speaker_name on {seg}"
    for seg in segs:
        if seg.beat_type == "inner":
            assert seg.speaker_type == "narrator"
            assert seg.character_id is None
            assert seg.speaker_name is None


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
    from app.modules.voice.speech_parser import attribute_speech_segments_with_llm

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
    assert by_text["你忽然想起来——她今天怎么知道你没吃午饭"].speaker_name is None
    assert by_text["你忽然想起来——她今天怎么知道你没吃午饭"].character_id is None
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
                    cards.append({"idx": card["idx"], "beat_type": card["hint_type"], "speaker": card.get("hint_speaker") or "你"})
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
        if s.beat_type in ("dialogue", "action", "expression")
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
        bt == "inner" and spk is None and "糟了" in txt and "你心里一沉" in txt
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
    # 「但你……让你怀疑……」归类为 inner，且左上角不标注人名或「你」
    doubt_seg = next(s for s in segs if "怀疑刚才的问题" in s.text)
    assert doubt_seg.beat_type == "inner"
    assert doubt_seg.speaker_name is None
    assert doubt_seg.character_id is None


def test_consecutive_narration_merges_and_splits_over_four_lines_by_logic(tmp_path) -> None:
    from app.modules.voice.speech_parser import NARRATION_MAX_CHARS, attribute_speech_segments_with_llm

    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="沈知", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_lw", name="林晚", role="supporting", gender="女", locked=True),
        ]
    )

    # 1. 连续多句旁白（不超过 4 行 / 168 字）直接合并成同一张旁白卡，不刻意分句，且不跨对白合并
    short_page = (
        "这事本来没写进通知单。那张旧课表一直夹在字典最末页，纸边已经卷起来了。\n\n"
        "林晚说：「先去楼下吧。」\n\n"
        "铃声早过了好几分钟。值班室门缝下压着一张借条。"
    )
    short_segs = build_speech_segments(
        node_id="node-nar-merge",
        pages=[short_page],
        narrative=short_page,
        ledger=ledger,
        path_id="root",
    )
    assert [(s.beat_type, s.speaker_name, s.text) for s in short_segs] == [
        ("narration", None, "这事本来没写进通知单。那张旧课表一直夹在字典最末页，纸边已经卷起来了"),
        ("dialogue", "林晚", "先去楼下吧"),
        ("narration", None, "铃声早过了好几分钟。值班室门缝下压着一张借条"),
    ]

    # 2. 连续旁白超过 4 行（> 168 字）时，按段落边界/叙事逻辑词均衡拆卡，绝不产生单句极短孤尾卡
    long_page = (
        "那本泛黄的借阅簿一直压在抽屉最底下一层，边角被茶水泡得微微发皱，里面夹着好几张早已作废的旧车票与借条。"
        "经手的记录换了一批又一批，只有最末一栏还留着十几年前蓝墨水写下的编号与日期，字迹已经淡得快看不清。\n\n"
        "再后来，原先那家旧部门正式并进了总部大楼，所有的纸质档案重新编过一遍，陈年卷宗也逐页扫进了后台系统。"
        "只是每到月底核对账目的时候，那本已经不再通用的旧册子仍会被放在桌面最显眼的位置上。"
    )
    long_segs = build_speech_segments(
        node_id="node-nar-long",
        pages=[long_page],
        narrative=long_page,
        ledger=ledger,
        path_id="root",
    )
    nar_segs = [s for s in long_segs if s.beat_type == "narration"]
    assert len(nar_segs) == 2
    assert nar_segs[0].text.startswith("那本泛黄的借阅簿")
    assert nar_segs[1].text.startswith("再后来，原先那家旧部门")
    assert all(len(s.text) <= NARRATION_MAX_CHARS for s in nar_segs)
    # 已按 4 行逻辑切分的长旁白，_needs_segment_upgrade 不误判重复升级
    assert MainAgent._needs_segment_upgrade(long_segs) is False

    # 3. LLM 重分类为 inner 时强制清空 speaker；重分类产生相邻短旁白时自动合并
    class _ReclassifyLLM:
        is_live = True

        async def chat_json(self, system: str, user: str, **kwargs):
            return {
                "cards": [
                    {"idx": 0, "beat_type": "inner", "speaker": "你"},
                    {"idx": 1, "beat_type": "narration", "speaker": "沈知"},
                    {"idx": 2, "beat_type": "narration", "speaker": ""},
                ]
            }

    sample = [
        SpeechSegment(
            segment_id="s0",
            page_index=0,
            order=1,
            speaker_type="character",
            character_id="p_pro",
            speaker_name="你",
            beat_type="inner",
            text="不能让她看出来",
        ),
        SpeechSegment(
            segment_id="s1",
            page_index=0,
            order=2,
            speaker_type="narrator",
            character_id=None,
            beat_type="narration",
            text="门关上了",
        ),
        SpeechSegment(
            segment_id="s2",
            page_index=0,
            order=3,
            speaker_type="narrator",
            character_id=None,
            beat_type="narration",
            text="走廊重新安静下来",
        ),
    ]
    assert MainAgent._needs_segment_upgrade(sample) is True
    changed = asyncio.run(
        attribute_speech_segments_with_llm(
            _ReclassifyLLM(),
            pages=[""],
            segments=sample,
            ledger=ledger,
            path_id="root",
        )
    )
    assert changed is True
    assert [(s.beat_type, s.speaker_name, s.character_id, s.text) for s in sample] == [
        ("inner", None, None, "不能让她看出来"),
        ("narration", None, None, "门关上了。走廊重新安静下来"),
    ]
    assert MainAgent._needs_segment_upgrade(sample) is False


def test_possessive_voice_attribution_and_deepseek_thinking_gender_backfill() -> None:
    """“她的声音很平”不应错归为主角「你」；深度思考校准应带原文上下文并回写说话人与账本性别。"""
    from app.modules.voice.speech_parser import attribute_speech_segments_with_llm

    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="傅怀升", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_sz", name="桑稚", role="配角", gender="", identity="艺人"),
        ]
    )
    page = (
        "“嗯。”你说。\n\n"
        "“我被送去医院的时候在想，”她的声音很平，“如果我这次真的出了什么事，你会不会终于说一句。”"
    )
    segs = build_speech_segments(
        node_id="node-voice-attr",
        pages=[page],
        narrative=page,
        ledger=ledger,
        path_id="root",
    )
    hospital_seg = next(s for s in segs if "我被送去医院的时候在想" in s.text)
    assert hospital_seg.speaker_name == "桑稚"
    assert hospital_seg.character_id == "p_sz"
    assert hospital_seg.speaker_gender == "female"

    # 深度思考校准：验证传入 pages 上下文、enable_thinking/prefer_providers 参数、cue 剥离、inner 保留性别且不标人名、账本回写性别
    calls_seen: list[dict] = []

    class _DeepThinkLLM:
        is_live = True

        async def chat_json(
            self,
            system: str,
            user: str,
            *,
            temperature: float = 0.1,
            max_tokens: int = 2000,
            enable_thinking: bool = False,
            prefer_providers=None,
            read_timeout=None,
        ):
            import json

            calls_seen.append(
                {
                    "payload": json.loads(user),
                    "max_tokens": max_tokens,
                    "enable_thinking": enable_thinking,
                    "prefer_providers": prefer_providers,
                    "read_timeout": read_timeout,
                }
            )
            return {
                "cards": [
                    {"idx": 0, "beat_type": "dialogue", "speaker": "桑稚", "gender": "female", "cue": ""},
                    {"idx": 1, "beat_type": "inner", "speaker": "你", "gender": "male"},
                ]
            }

    ledger2 = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="孟川", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_sz", name="桑稚", role="配角", gender="", identity="艺人"),
        ]
    )
    segs2 = [
        SpeechSegment(
            segment_id="s-wrong-pro",
            page_index=0,
            order=1,
            speaker_type="character",
            character_id="p_pro",
            speaker_name="你",
            beat_type="dialogue",
            text="【你笑了笑】 程野那孩子，从小就跟你黏一块儿",
        ),
        SpeechSegment(
            segment_id="s-inner-pro",
            page_index=0,
            order=2,
            speaker_type="narrator",
            character_id=None,
            speaker_name=None,
            beat_type="inner",
            text="当时怎么就没多问一句",
        ),
    ]
    changed = asyncio.run(
        attribute_speech_segments_with_llm(
            _DeepThinkLLM(),
            pages=["你笑了笑。桑稚开口：『程野那孩子，从小就跟你黏一块儿。』\n\n当时怎么就没多问一句。"],
            segments=segs2,
            ledger=ledger2,
            path_id="root",
        )
    )
    assert changed is True
    # 2 人简单场景走非思考极速直出，不浪费思考预算
    assert calls_seen[0]["enable_thinking"] is False
    assert calls_seen[0]["prefer_providers"] == ("deepseek",)
    assert "0" in calls_seen[0]["payload"]["pages"]
    assert segs2[0].speaker_name == "桑稚"
    assert segs2[0].character_id == "p_sz"
    assert segs2[0].speaker_gender == "female"
    assert segs2[0].text == "程野那孩子，从小就跟你黏一块儿"
    # inner 仅记录 speaker_gender，左上角依旧不显示人名或「你」
    assert segs2[1].beat_type == "inner"
    assert segs2[1].speaker_name is None
    assert segs2[1].character_id is None
    assert segs2[1].speaker_gender == "male"
    # 账本人物缺失的 gender 应被回填
    sz = next(p for p in ledger2.persons if p.person_id == "p_sz")
    assert sz.gender == "女"


def test_ledger_deep_thinking_character_extraction_filters_background_and_syncs_cards() -> None:
    """人物表与对话卡片保持单源因果一致：不把环境路人造进人物表、DeepSeek 深度思考确定全量属性并双向同步。"""
    from app.modules.voice.speech_parser import sync_segment_speakers_to_ledger

    narrative = (
        "你妈把最后一盘炒空心菜端上来，顺手把信封往你那边推了推。\n"
        "「程野那孩子，从小就跟你黏一块儿。你俩这回去了不同地方——」\n\n"
        "手机震了一下，程野发来消息：「出来吃冰？老地方。我请。」\n\n"
        "两个人靠着冰柜站着。小卖部老板娘在里屋看电视，声音开得很大。隔壁邻居家空调外机滴水。"
    )

    # 1. 确定性抽取不误造“小卖部老板娘/隔壁邻居”假人，且能抓住亲属互动“你妈”
    det_updater = LedgerUpdaterAgent()
    det_delta = det_updater._deterministic_extract(
        chosen_label="",
        narrative=narrative,
        prototype=ProtagonistPrototype(name="孟川", gender="男"),
        existing_persons=[PersonRecord(person_id="p_pro", name="孟川", role="protagonist", gender="男", locked=True)],
        step_index=0,
        prior_active_tags=None,
        branch_post=None,
    )
    det_identities = {c.get("identity") for c in det_delta.new_characters}
    assert "老板" not in det_identities
    assert "邻居" not in det_identities
    assert "主角母亲" in det_identities

    # 2. Live LLM 模式下走 DeepSeek 深度思考确定人物数量、性别、年龄、性格特征与精炼举动
    seen: list[dict] = []

    class _FakeRosterThinkLLM:
        is_live = True

        async def chat_json(
            self,
            system: str,
            user: str,
            *,
            temperature: float = 0.1,
            max_tokens: int = 2000,
            enable_thinking: bool = False,
            prefer_providers=None,
            read_timeout=None,
        ):
            seen.append(
                {
                    "user": user,
                    "enable_thinking": enable_thinking,
                    "prefer_providers": prefer_providers,
                    "max_tokens": max_tokens,
                }
            )
            return {
                "time_marker": "开局",
                "timeline_summary": "你收到大学录取通知书，母亲叮嘱并约程野见面。",
                "facts": ["程野约你吃冰"],
                "cause_effect": "升学在即促使告别情绪浮现",
                "protagonist_behavior": "沉默克制",
                "new_characters": [
                    {
                        "name": "林芳",
                        "aliases": ["你妈", "妈", "妈妈"],
                        "role": "配角",
                        "gender": "女",
                        "age": "46岁",
                        "identity": "主角母亲",
                        "relationship": "母子",
                        "traits": ["唠叨细心", "嘴硬心软"],
                        "behavior": "端菜叮嘱你收好录取通知书并打听程野去向",
                    },
                    {
                        "name": "程野",
                        "aliases": ["程野"],
                        "role": "配角",
                        "gender": "男",
                        "age": "18岁",
                        "identity": "发小/高中同学",
                        "relationship": "发小",
                        "traits": ["爽朗大方", "重情义"],
                        "behavior": "发消息约你到老地方小卖部吃冰告别",
                    },
                ],
            }

    llm_updater = LedgerUpdaterAgent(llm=_FakeRosterThinkLLM())
    llm_delta = asyncio.run(
        llm_updater.extract_delta(
            chosen_label="",
            narrative=narrative,
            prototype=ProtagonistPrototype(name="孟川", gender="男"),
            existing_persons=[PersonRecord(person_id="p_pro", name="孟川", role="protagonist", gender="男", locked=True)],
            step_index=0,
            prior_active_tags=set(),
            branch_post=None,
        )
    )
    assert seen[0]["enable_thinking"] is False
    assert seen[0]["prefer_providers"] == ("deepseek",)
    assert len(llm_delta.new_characters) == 2
    by_name = {c["name"]: c for c in llm_delta.new_characters}
    assert by_name["程野"]["gender"] == "男"
    assert by_name["程野"]["age"] == "18岁"
    assert by_name["程野"]["traits"] == ["爽朗大方", "重情义"]
    assert by_name["林芳"]["gender"] == "女"
    assert "你妈" in by_name["林芳"]["aliases"]

    # 3. 规则层不再把“你妈把汤碗挪开…『程野那孩子…』”里的“你”误认为主角，且具名对话人物自动同步进 ledger.persons
    ledger_mom = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="孟川", role="protagonist", gender="男", locked=True),
            PersonRecord(
                person_id="p_mom",
                name="林芳",
                aliases=["你妈", "妈", "妈妈"],
                role="配角",
                gender="女",
                age="46岁",
                identity="主角母亲",
            ),
        ]
    )
    page_mom = (
        "你妈把汤碗挪开，终于把信封抽出来看了一眼校徽，又放回去。\n\n"
        "「程野那孩子，从小就跟你黏一块儿。你俩这回去了不同地方——」\n\n"
        "程野笑着摆手：「我大方。」"
    )
    segs_mom = build_speech_segments(
        node_id="n-mom",
        pages=[page_mom],
        narrative=page_mom,
        ledger=ledger_mom,
        path_id="root",
    )
    sync_segment_speakers_to_ledger(ledger_mom, segs_mom, path_id="root", node_id="n-mom", narrative=page_mom)
    mom_line = next(s for s in segs_mom if "程野那孩子" in s.text)
    assert mom_line.speaker_name == "林芳"
    assert mom_line.speaker_gender == "female"
    assert any(p.name == "程野" and not p.person_id.startswith("speaker:") for p in ledger_mom.persons)
    cy_seg = next(s for s in segs_mom if "我大方" in s.text)
    assert not str(cy_seg.character_id).startswith("speaker:")


def test_natural_prose_not_shattered_into_awkward_bracket_fragments() -> None:
    """普通比喻、时间状语、不是/是解释句与意识到延续句不被切碎或乱套【】，且带逗号引语完整保留。"""
    from app.modules.voice.speech_parser import attribute_speech_segments_with_llm

    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p_pro", name="沈舟", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p_gy", name="顾屿", role="配角", gender="男", identity="同校学生"),
        ]
    )
    page = (
        "连廊里的人挤得像被塞进同一个罐头。\n\n"
        "你是在抬头的瞬间，视线自己撞上去的。\n\n"
        "他笑了。不是那种客气的、礼貌的笑，是眼睛先弯起来、嘴角才跟上的那种。\n\n"
        "“期中考完了。”他说，语气随意得像在聊天气，“你最后一科考得怎么样。”\n\n"
        "这问题太普通了，普通到不像他专门停下来问的。\n\n"
        "“我往那边。”他抬了抬下巴，“你呢。”——问得很平常，可他没走。\n\n"
        "你忽然意识到，他其实早就该走了。"
    )
    segs = build_speech_segments(
        node_id="n-natural-prose",
        pages=[page],
        narrative=page,
        ledger=ledger,
        path_id="root",
    )
    texts = [s.text for s in segs]

    # 1. 不出现碎裂缺主语【是在抬头的瞬间】、不把比喻与评价句套【】
    for bad in (
        "【连廊里的人挤得像被塞进同一个罐头】",
        "【是在抬头的瞬间】",
        "【是眼睛先弯起来、嘴角才跟上的那种】",
        "【这问题太普通了，普通到不像他专门停下来问的】",
    ):
        assert bad not in texts, f"unexpected awkward bracket card: {bad} in {texts}"

    # 2. 「语气随意得像在聊天气」不被误归成 environment
    tone_segs = [s for s in segs if "聊天气" in s.text]
    assert all(s.beat_type != "environment" for s in tone_segs)

    # 3. 「你忽然意识到，他其实早就该走了」完整留在同一张 inner 卡，不拦腰切断
    inner_aware = next(s for s in segs if "意识到" in s.text)
    assert inner_aware.beat_type == "inner"
    assert "他其实早就该走了" in inner_aware.text

    # 4. 前导逗号+句末标点的「“你呢。”」正常切出为 dialogue，而非被当句内引用吞进旁白
    assert any(s.beat_type == "dialogue" and "你呢" in s.text for s in segs)

    # 5. 若 LLM 误将「连廊里的人挤得像被塞进同一个罐头」标为 action，代码守卫应拦截并保留 narration 不套【】
    class _OverActionLLM:
        is_live = True

        async def chat_json(self, system: str, user: str, **_kwargs):
            import json

            payload = json.loads(user)
            return {
                "cards": [
                    {
                        "idx": c["idx"],
                        "beat_type": "action" if "塞进同一个罐头" in c["text"] else c["hint_type"],
                        "speaker": "你" if "塞进同一个罐头" in c["text"] else c.get("hint_speaker", ""),
                        "gender": "male",
                    }
                    for c in payload["cards"]
                ]
            }

    corridor_seg = next(s for s in segs if "塞进同一个罐头" in s.text)
    assert corridor_seg.beat_type == "narration"
    asyncio.run(
        attribute_speech_segments_with_llm(
            _OverActionLLM(),
            pages=[page],
            segments=segs,
            ledger=ledger,
            path_id="root",
        )
    )
    corridor_after = next(s for s in segs if "塞进同一个罐头" in s.text)
    assert corridor_after.beat_type == "narration"
    assert not corridor_after.text.startswith("【")


def test_existing_male_character_not_renamed_to_random_placeholder_across_nodes() -> None:
    """同路径有双份同名旧分身与第二男配角时，「他」稳定归属当前出场男配角顾屿，绝不捏造沈怀川等假名写进账本。"""
    from app.modules.voice.speech_parser import sync_segment_speakers_to_ledger

    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p-pro", name="沈舟", role="protagonist", gender="男", locked=True),
            PersonRecord(
                person_id="p-gy",
                name="顾屿",
                role="配角",
                gender="男",
                identity="同校学生",
                path_scope="root",
                path_scopes=["root"],
            ),
            PersonRecord(
                person_id="character-gy2",
                name="顾屿",
                role="supporting",
                gender="男",
                identity="同校学生，篮球队替补",
                path_scope="root/c1",
                path_scopes=["root/c1"],
            ),
            PersonRecord(
                person_id="p-lh",
                name="李昊",
                aliases=["学长"],
                role="配角",
                gender="男",
                identity="同校学长、球场队友",
                path_scope="root/c1",
                path_scopes=["root/c1"],
            ),
        ]
    )
    page = (
        "你追上去两步。\n\n"
        "“顾屿。”\n\n"
        "他停住，回头，眉梢抬了一下。\n\n"
        "你站定：“明天，我给你答复。”\n\n"
        "他看你两秒：“行。”他说，“我等你。”"
    )
    segs = build_speech_segments(
        node_id="n-gy-stable",
        pages=[page],
        narrative=page,
        ledger=ledger,
        path_id="root/c1/c2",
    )
    npc_names = {
        s.speaker_name
        for s in segs
        if s.speaker_name and s.speaker_name != "你"
    }
    assert npc_names == {"顾屿"}
    for forbidden in ("沈怀川", "顾清晏", "贺迟", "宋知礼", "陈景澄", "周予安"):
        assert forbidden not in npc_names

    sync_segment_speakers_to_ledger(
        ledger,
        segs,
        path_id="root/c1/c2",
        node_id="n-gy-stable",
        narrative=page,
    )
    assert all(p.name in ("沈舟", "顾屿", "李昊") for p in ledger.persons)


def test_dialogue_ab_swap_prevention_and_batch_splitting() -> None:
    """防止句后描写复用造成 A/B 镜像互换、补全跨段声线/抬头归属、拦截包带假人并验证 DeepSeek 小批切片。"""
    from app.modules.voice.speech_parser import attribute_speech_segments_with_llm

    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p-pro", name="陆则衍", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p-wzx", name="温知许", role="配角", gender="女", identity="同事"),
            PersonRecord(person_id="p-zya", name="周予安", role="配角", gender="男", identity="同事"),
        ]
    )

    # 1. 茶水间连续对话：句后动作描写不应被下一句复用导致 A/B 镜像互换，且中间旁白完整保留
    page_tea = (
        "---SCENE:单位茶水间·次周一·阴---\n\n"
        "「陆哥，你上周五是不是跟温知许一起走的？」\n\n"
        "周予安端着马克杯凑过来，脸上写着「我都看见了」四个大字。\n\n"
        "「顺路。」\n\n"
        "「她住西边，你住东边。」\n\n"
        "「……那天我改道。」"
    )
    tea_segs = build_speech_segments(
        node_id="n-tea-ab",
        pages=[page_tea],
        narrative=page_tea,
        ledger=ledger,
        path_id="root",
    )
    tea_dialogues = [s for s in tea_segs if s.beat_type == "dialogue"]
    assert [s.speaker_name for s in tea_dialogues] == ["周予安", "你", "周予安", "你"]
    assert any("周予安端着马克杯" in s.text for s in tea_segs)

    # 2. 跨段声线归属 + 后续对白不互换
    page_voice = (
        "那个日期，你记得。高三下学期，某次模拟考前。\n\n"
        "「别看了。」\n\n"
        "温知许的声音在身后响起来，比发烧时还哑。\n\n"
        "「画得挺好的。」"
    )
    voice_segs = build_speech_segments(
        node_id="n-cross-voice",
        pages=[page_voice],
        narrative=page_voice,
        ledger=ledger,
        path_id="root",
    )
    voice_dlgs = [s for s in voice_segs if s.beat_type == "dialogue"]
    assert [(s.text, s.speaker_name) for s in voice_dlgs] == [
        ("别看了", "温知许"),
        ("画得挺好的", "你"),
    ]

    # 3. 跨段抬头寻人：窗口被推开 -> 「陆则衍？」 -> 你抬头，她披着外套探出半个身子
    page_window = (
        "消息发出去不到十秒，四楼的窗户被推开。\n\n"
        "「陆则衍？」\n\n"
        "你抬头，她披着外套探出半个身子，声音有点哑。\n\n"
        "「你怎么不直接上来。」\n\n"
        "「太晚了。」"
    )
    window_segs = build_speech_segments(
        node_id="n-cross-look",
        pages=[page_window],
        narrative=page_window,
        ledger=ledger,
        path_id="root",
    )
    win_dlgs = [s for s in window_segs if s.beat_type == "dialogue"]
    assert len(win_dlgs) == 3
    assert win_dlgs[0].text.endswith("陆则衍？") and win_dlgs[0].speaker_name == "温知许"
    assert [(s.text, s.speaker_name) for s in win_dlgs[1:]] == [
        ("你怎么不直接上来", "温知许"),
        ("太晚了", "你"),
    ]

    # 4. 物品名词「包带」不被抽成说话角色
    page_strap = "温知许站在两排工位之间，包带挂在一边肩上。\n\n「不一定。」"
    strap_segs = build_speech_segments(
        node_id="n-no-strap",
        pages=[page_strap],
        narrative=page_strap,
        ledger=ledger,
        path_id="root",
    )
    assert all((s.speaker_name or "") != "包带" and not (s.character_id or "").endswith(":包带") for s in strap_segs)
    dlg_strap = next(s for s in strap_segs if s.beat_type == "dialogue")
    assert dlg_strap.speaker_name == "温知许"

    # 5. DeepSeek 深度思考按页小批切片参数校验（45 张跨 5 页卡片）
    batches_seen: list[dict] = []

    class _BatchCheckLLM:
        is_live = True

        async def chat_json(
            self,
            system: str,
            user: str,
            *,
            temperature: float = 0.1,
            max_tokens: int = 2000,
            enable_thinking: bool = False,
            prefer_providers=None,
            read_timeout=None,
        ):
            import json

            payload = json.loads(user)
            cards = payload["cards"]
            batches_seen.append(
                {
                    "count": len(cards),
                    "pages": {c["page"] for c in cards},
                    "max_tokens": max_tokens,
                    "enable_thinking": enable_thinking,
                    "prefer_providers": prefer_providers,
                }
            )
            return {
                "cards": [
                    {
                        "idx": c["idx"],
                        "beat_type": c["hint_type"],
                        "speaker": "温知许" if c["hint_type"] == "dialogue" else "",
                        "gender": "female" if c["hint_type"] == "dialogue" else "neutral",
                    }
                    for c in cards
                ]
            }

    many_pages = [f"第 {p} 页正文。\n\n「第 {p} 页对白。」" for p in range(5)]
    many_segs = [
        SpeechSegment(
            segment_id=f"seg-{i}",
            page_index=i // 9,
            order=i + 1,
            speaker_type="character",
            character_id="p-wzx",
            speaker_name="温知许",
            beat_type="dialogue",
            text=f"第 {i} 句台词",
        )
        for i in range(45)
    ]
    changed_batch = asyncio.run(
        attribute_speech_segments_with_llm(
            _BatchCheckLLM(),
            pages=many_pages,
            segments=many_segs,
            ledger=ledger,
            path_id="root",
        )
    )
    assert changed_batch is True
    assert len(batches_seen) >= 5
    assert all(b["count"] <= 10 for b in batches_seen)
    assert all(b["max_tokens"] >= 6144 for b in batches_seen)
    assert all(b["enable_thinking"] is True for b in batches_seen)
    assert all(b["prefer_providers"] == ("deepseek",) for b in batches_seen)


def test_full_chapter_context_no_hint_speaker_and_scene_presence_rules() -> None:
    """方案1验证：校准批次附带整幕全文且不传 hint_speaker 锚定；规则层防止回忆句/呼语与远景人物抢占代词。"""
    from app.modules.voice.speech_parser import attribute_speech_segments_with_llm

    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p-pro", name="陈屿", role="protagonist", gender="男", locked=True),
            PersonRecord(
                person_id="p-mom",
                name="李慧兰",
                aliases=["你妈", "妈", "阿姨"],
                role="配角",
                gender="女",
                identity="主角的母亲",
            ),
            PersonRecord(person_id="p-zya", name="周予安", role="配角", gender="男", identity="发小"),
            PersonRecord(person_id="p-xzy", name="许知意", role="配角", gender="女", identity="同学"),
        ]
    )

    # 1. 回忆句「你想起……许知意……她没回」后的对白「她填的哪儿。」应归属「你」，绝不能归属「许知意」
    page_mem = (
        "「许知意那边你联系了吗。」你问。\n\n"
        "「她把我删了。」周予安的语气跟报天气预报差不多，「上礼拜的事。」\n\n"
        "你想起昨天刷到的那条朋友圈，许知意晒了张录取系统截图，配文「尘埃落定」。你点了赞，她没回。\n\n"
        "「她填的哪儿。」\n\n"
        "「不知道。反正不是我们说好的那座城。」"
    )
    mem_segs = build_speech_segments(
        node_id="n-mem-guard",
        pages=[page_mem],
        narrative=page_mem,
        ledger=ledger,
        path_id="root",
    )
    mem_dlgs = [s for s in mem_segs if s.beat_type == "dialogue"]
    assert [(s.text, s.speaker_name) for s in mem_dlgs] == [
        ("许知意那边你联系了吗", "你"),
        ("她把我删了", "周予安"),
        ("上礼拜的事", "周予安"),
        ("她填的哪儿", "你"),
        ("不知道。反正不是我们说好的那座城", "周予安"),
    ]

    # 2. 呼语「阿姨好。陈屿在吗。」与「门口站着许知意」：绝不能标给「李慧兰」
    page_door = (
        "门铃响了。\n\n"
        "你妈去开的门。门口站着许知意，校服外套系在腰上，头发被风刮得乱七八糟。\n\n"
        "「阿姨好。陈屿在吗。」\n\n"
        "她盯着你。\n\n"
        "「你呢。」"
    )
    door_segs = build_speech_segments(
        node_id="n-door-guard",
        pages=[page_door],
        narrative=page_door,
        ledger=ledger,
        path_id="root",
    )
    door_dlgs = [s for s in door_segs if s.beat_type == "dialogue"]
    assert len(door_dlgs) >= 1
    assert all(s.speaker_name == "许知意" for s in door_dlgs)
    assert "阿姨好。陈屿在吗" in door_dlgs[0].text
    assert "你呢" in door_dlgs[-1].text

    # 3. P2 顺带提及「你妈没走远」，但活跃交互者为许知意，P3-P8 全程只写「她」均应持续归属许知意而非李慧兰
    pages_arc = [
        "你低了一下头。\n\n「我没交。从四点多坐到现在，一个没交。」\n\n许知意没接话。",
        "「真话。」你说。\n\n「我妈那边，我说的是本地学校。」",
        (
            "你停了一拍。「不知道。可能给我自己看。」\n\n"
            "客厅那边传来电视换台的声音，很轻，一下一下。你妈没走远。这个距离，说话大声点就能听见。\n\n"
            "许知意往客厅方向偏了下头，又收回来。「接着说。」"
        ),
        "「跟你说的『还没想好』，也是幌子。」\n\n「我知道。」她说得很平。",
        "「我不给你看。」她说，「你先回答我一个问题。」\n\n「你说。」\n\n她抬眼看你。",
        "「你敢不敢先告诉她。」她朝客厅那边抬了下巴，「把刚才那句再说一遍。」",
    ]
    arc_segs = build_speech_segments(
        node_id="n-arc-pronoun",
        pages=pages_arc,
        narrative="\n\n".join(pages_arc),
        ledger=ledger,
        path_id="root",
    )
    arc_dlgs = [s for s in arc_segs if s.beat_type == "dialogue"]
    assert not any(s.speaker_name == "李慧兰" for s in arc_dlgs)
    tell_mom = next(s for s in arc_dlgs if "你敢不敢先告诉她" in s.text)
    assert tell_mom.speaker_name == "许知意"

    # 4. LLM 校准分批 payload：每一批都携带全章完整 pages + target_pages，且卡片不含 hint_speaker
    payloads_seen: list[dict] = []

    class _NoBiasInspectLLM:
        is_live = True

        async def chat_json(self, system: str, user: str, **_kwargs):
            import json

            pl = json.loads(user)
            payloads_seen.append(pl)
            return {
                "cards": [
                    {
                        "idx": c["idx"],
                        "beat_type": c["hint_type"],
                        "speaker": "你" if "不清楚" in c["text"] else ("许知意" if c["hint_type"] == "dialogue" else ""),
                        "gender": "male" if "不清楚" in c["text"] else ("female" if c["hint_type"] == "dialogue" else "neutral"),
                    }
                    for c in pl["cards"]
                ]
            }

    many_arc_pages = [f"第{p}页旁白。\n\n「第{p}页不清楚。」" for p in range(4)]
    many_arc_segs = [
        SpeechSegment(
            segment_id=f"arc-{i}",
            page_index=i // 7,
            order=i + 1,
            speaker_type="character",
            character_id="p-mom",
            speaker_name="李慧兰",
            beat_type="dialogue",
            text=f"第{i}句不清楚",
        )
        for i in range(28)
    ]
    asyncio.run(
        attribute_speech_segments_with_llm(
            _NoBiasInspectLLM(),
            pages=many_arc_pages,
            segments=many_arc_segs,
            ledger=ledger,
            path_id="root",
        )
    )
    assert len(payloads_seen) >= 2
    for pl in payloads_seen:
        assert set(pl["pages"].keys()) == {"0", "1", "2", "3"}
        assert isinstance(pl["target_pages"], list) and pl["target_pages"]
        assert all("hint_speaker" not in c for c in pl["cards"])


def test_unquoted_bracket_inner_thoughts_never_become_dialogue_for_tts() -> None:
    """回归：无引号 `人物【动作】 心理`、夹带短引用的心理描写、以及显式心理引导词引号独白均不可误标为 dialogue（避免触发 TTS）。"""
    from app.modules.voice.speech_parser import attribute_speech_segments_with_llm

    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p-pro", name="陈屿", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p-lin", name="林栀", role="supporting", gender="女"),
        ]
    )
    pages = [
        (
            "你【没接话】 懂什么，懂他话里那半截没说出来的东西。\n"
            "你【端着水杯多站了两秒】 谁写的啊这是。\n"
            "你【手指在裤缝上蹭了一下】 现在不吭声，明天这谣言就焊死在她名字上了。\n"
            "你【张了张嘴】 话到嘴边突然不知道该从哪个字开始。\n"
            "你【站在原地】 完了，写了三张才挑出一张不那么丑的。\n"
            "你【把手机倒扣在卷子上】 说「只是」，跟陈嘉树有什么区别。\n"
            "你心里暗想：「今天千万别撞见他。」\n"
            "你【把笔搁下】「讲题。就讲题。」\n"
            "林栀【低头翻开卷子】「那你看第三道大题。」"
        )
    ]

    segs = build_speech_segments(
        node_id="node-inner",
        pages=pages,
        narrative="\n\n".join(pages),
        ledger=ledger,
        path_id="root",
    )
    dlgs = [s for s in segs if s.beat_type == "dialogue"]
    inners = [s for s in segs if s.beat_type == "inner"]

    # 仅两条真实带引号对白是 dialogue；8 条心理描写绝不能进入 dialogue
    assert len(dlgs) == 2
    assert dlgs[0].speaker_name == "你"
    assert "讲题。就讲题" in dlgs[0].text
    assert dlgs[1].speaker_name == "林栀"
    assert "第三道大题" in dlgs[1].text

    inner_joined = "\n".join(s.text for s in inners)
    for snippet in (
        "懂什么，懂他话里那半截没说出来的东西",
        "谁写的啊这是",
        "明天这谣言就焊死在她名字上了",
        "话到嘴边突然不知道该从哪个字开始",
        "完了，写了三张才挑出一张不那么丑的",
        "说「只是」，跟陈嘉树有什么区别",
        "今天千万别撞见他",
    ):
        assert snippet in inner_joined
        assert not any(snippet in d.text for d in dlgs)

    assert all(s.speaker_type == "narrator" and s.speaker_name is None and s.character_id is None for s in inners)

    # Mock LLM 故意把所有无引号 inner 错标回 dialogue，校验代码后置守卫能稳稳拦住
    class _MisclassifyInnerAsDialogueLLM:
        is_live = True

        async def chat_json(self, system: str, user: str, **_kwargs):
            import json

            pl = json.loads(user)
            return {
                "cards": [
                    {
                        "idx": c["idx"],
                        "beat_type": "dialogue",
                        "speaker": "林栀" if "第三道大题" in c["text"] else "你",
                        "gender": "female" if "第三道大题" in c["text"] else "male",
                    }
                    for c in pl["cards"]
                ]
            }

    asyncio.run(
        attribute_speech_segments_with_llm(
            _MisclassifyInnerAsDialogueLLM(),
            pages=pages,
            segments=segs,
            ledger=ledger,
            path_id="root",
        )
    )

    for s in segs:
        if "讲题" in s.text or "第三道大题" in s.text:
            assert s.beat_type == "dialogue"
        elif any(
            k in s.text
            for k in (
                "懂什么",
                "谁写的啊这是",
                "谣言",
                "话到嘴边",
                "完了",
                "说「只是」",
                "今天千万别撞见他",
            )
        ):
            assert s.beat_type == "inner"
            assert s.speaker_type == "narrator"
            assert s.speaker_name is None
            assert s.character_id is None


def test_unnamed_stranger_shows_triple_question_mark_not_previous_speaker() -> None:
    """尚未揭晓名字的陌生人/黑影统一标为 ??? (__unknown__)，绝不用前序角色名字覆盖也不写进账本。"""
    import asyncio
    from app.modules.story.service import MainAgent
    from app.modules.voice.speech_parser import (
        UNKNOWN_SPEAKER_ID,
        UNKNOWN_SPEAKER_NAME,
        attribute_speech_segments_with_llm,
        build_speech_segments,
        sync_segment_speakers_to_ledger,
    )

    ledger = Ledger(
        persons=[
            PersonRecord(person_id="p-protagonist", name="程野", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p-cen", name="岑千山", role="配角", gender="男"),
        ]
    )
    pages = [
        (
            "你没等岑千山答话，脚下一蹬，整个人朝那道黑影压过去。\n\n"
            "剑锋离那人喉咙还有半尺，黑影先叫了。\n\n"
            "「别别别——我是收药的！」\n\n"
            "是个五十来岁的矮个男人，背着一只竹篓。\n\n"
            "他瘫坐在地上，两只手举过头顶。\n\n"
            "「我走错路了，听见山上有动静才上来看一眼。」\n\n"
            "岑千山从你身后走过来，把断剑往下按了按。\n\n"
            "「老周。」他叫出对方名字，「这个点上山，收什么药？」\n\n"
            "老周咽了口唾沫。\n\n"
            "「岑师傅，您这徒弟……剑上怎么还带纹的？」"
        )
    ]

    segs = build_speech_segments(
        node_id="node-stranger",
        pages=pages,
        narrative=pages[0],
        ledger=ledger,
        path_id="root",
    )
    dlgs = [s for s in segs if s.beat_type == "dialogue"]
    assert len(dlgs) >= 4

    s_herb = next(s for s in dlgs if "我是收药的" in s.text)
    s_lost = next(s for s in dlgs if "我走错路了" in s.text)
    s_cen = next(s for s in dlgs if "老周" in s.text)
    s_zhou = next(s for s in dlgs if "岑师傅" in s.text)

    assert s_herb.character_id == UNKNOWN_SPEAKER_ID
    assert s_herb.speaker_name == UNKNOWN_SPEAKER_NAME
    assert s_lost.character_id == UNKNOWN_SPEAKER_ID
    assert s_lost.speaker_name == UNKNOWN_SPEAKER_NAME
    assert s_lost.speaker_gender == "male"
    assert s_cen.speaker_name == "岑千山"
    assert s_zhou.speaker_name != "岑千山"

    # 测试 LLM 精标输出 "???" / "陌生人" 时统一收敛到 __unknown__ / ???，且不写入账本人物表
    class _StrangerAttrLLM:
        is_live = True

        async def chat_json(self, system: str, user: str, **_kwargs):
            import json
            pl = json.loads(user)
            cards = []
            for c in pl["cards"]:
                if "收药" in c["text"]:
                    cards.append({"idx": c["idx"], "beat_type": "dialogue", "speaker": "???", "gender": "male"})
                elif "走错路" in c["text"]:
                    cards.append({"idx": c["idx"], "beat_type": "dialogue", "speaker": "陌生人", "gender": "male"})
                elif "老周" in c["text"]:
                    cards.append({"idx": c["idx"], "beat_type": "dialogue", "speaker": "岑千山", "gender": "male"})
                elif "岑师傅" in c["text"]:
                    cards.append({"idx": c["idx"], "beat_type": "dialogue", "speaker": "老周", "gender": "male"})
                else:
                    cards.append({"idx": c["idx"], "beat_type": c["hint_type"] or "narration", "speaker": "", "gender": "neutral"})
            return {"cards": cards}

    asyncio.run(
        attribute_speech_segments_with_llm(
            _StrangerAttrLLM(),
            pages=pages,
            segments=segs,
            ledger=ledger,
            path_id="root",
        )
    )
    sync_segment_speakers_to_ledger(ledger, segs, path_id="root", node_id="node-stranger", narrative=pages[0])

    assert s_herb.character_id == UNKNOWN_SPEAKER_ID
    assert s_herb.speaker_name == "???"
    assert s_lost.character_id == UNKNOWN_SPEAKER_ID
    assert s_lost.speaker_name == "???"
    assert s_lost.speaker_gender == "male"
    assert s_zhou.speaker_name == "老周"
    assert all(p.person_id != UNKNOWN_SPEAKER_ID and p.name != "???" for p in ledger.persons)
    assert not MainAgent._needs_segment_upgrade(segs)


def test_ensure_story_voice_bindings_enforces_one_to_one_to_one_and_repairs_conflicts(tmp_path) -> None:
    """角色、音色、说话卡片实现 1对1对1 精确绑定，并自动修复错配性别与纯动作误标对话。"""
    from app.modules.story.models import IdentityAnchor, SpeechSegment, StoryRun
    from app.modules.voice.speech_parser import (
        UNKNOWN_SPEAKER_ID,
        UNKNOWN_SPEAKER_NAME,
        ensure_story_voice_bindings,
    )
    from app.modules.voice.service import TTSService

    svc = TTSService(breeze_api_key="", zhipu_api_key="", cache_dir=tmp_path / "tts-bind")
    run = StoryRun(
        run_id="run-1on1",
        ledger=Ledger(
            anchor=IdentityAnchor(protagonist_name="程野", gender="女", world="realistic"),
            persons=[
                PersonRecord(person_id="p_pro", name="程野", role="protagonist", gender="不指定", locked=True),
                PersonRecord(
                    person_id="p_f1",
                    name="林晚",
                    role="配角",
                    gender="女",
                    voice_id="zh-CN-YunxiNeural",  # 刻意预埋男声冲突
                ),
                PersonRecord(person_id="p_m1", name="顾屿", role="配角", gender="男"),
                PersonRecord(person_id="p_m2", name="周延", role="配角", gender="男"),
            ],
        ),
    )
    segments = [
        SpeechSegment(
            segment_id="n1:p0:s0",
            page_index=0,
            order=0,
            speaker_type="character",
            character_id="__protagonist__",
            speaker_name="你",
            beat_type="dialogue",
            speaker_gender="male",  # 刻意误标男，应被权威女纠正
            text="魂印的事我自己查。",
        ),
        SpeechSegment(
            segment_id="n1:p0:s1",
            page_index=0,
            order=1,
            speaker_type="character",
            character_id="speaker:林晚",
            speaker_name="林晚",
            beat_type="dialogue",
            speaker_gender="male",  # 刻意错配性别，应被纠正为 female + 女声音色
            text="先看账本。",
        ),
        SpeechSegment(
            segment_id="n1:p0:s2",
            page_index=0,
            order=2,
            speaker_type="character",
            character_id="p_m1",
            speaker_name="顾屿",
            beat_type="dialogue",
            speaker_gender="male",
            text="我带了手电。",
        ),
        SpeechSegment(
            segment_id="n1:p0:s3",
            page_index=0,
            order=3,
            speaker_type="character",
            character_id="p_m2",
            speaker_name="周延",
            beat_type="dialogue",
            speaker_gender="male",
            text="门从里面反锁了。",
        ),
        SpeechSegment(
            segment_id="n1:p0:s4",
            page_index=0,
            order=4,
            speaker_type="character",
            character_id="p_m1",
            speaker_name="顾屿",
            beat_type="dialogue",  # 纯舞台提示无 Spoken 正文，必须降级为 action
            speaker_gender="male",
            text="【从傀儡腹中抽出那枚玉简，在掌心掂了掂，递给你】",
        ),
        SpeechSegment(
            segment_id="n1:p0:s5",
            page_index=0,
            order=5,
            speaker_type="character",
            character_id=UNKNOWN_SPEAKER_ID,
            speaker_name=UNKNOWN_SPEAKER_NAME,
            beat_type="dialogue",
            speaker_gender="male",
            text="别靠近门缝！",
        ),
    ]

    changed = ensure_story_voice_bindings(
        run,
        segments,
        path_id="root",
        node_id="n1",
        narrative="魂印在她识海震了一下。",
        tts_service=svc,
    )
    assert changed is True

    # 1. 四名具名角色必须拥有 4 个互不重复、且性别严格匹配的具体 voice_id
    named_ids = ["p_pro", "p_f1", "p_m1", "p_m2"]
    assigned_voices = [run.voice_assignments[pid] for pid in named_ids]
    assert len(set(assigned_voices)) == 4
    assert all(not v.startswith("auto") for v in assigned_voices)
    assert svc.get_voice_gender(run.voice_assignments["p_pro"]) == "female"
    assert svc.get_voice_gender(run.voice_assignments["p_f1"]) == "female"
    assert svc.get_voice_gender(run.voice_assignments["p_m1"]) == "male"
    assert svc.get_voice_gender(run.voice_assignments["p_m2"]) == "male"

    by_id = {p.person_id: p for p in run.ledger.persons}
    assert by_id["p_pro"].gender == "女"
    for pid in named_ids:
        assert by_id[pid].voice_id == run.voice_assignments[pid]

    # 2. 卡片严格对齐到规范 person_id + 权威性别 + 唯一音色
    assert segments[0].character_id == "p_pro"
    assert segments[0].speaker_gender == "female"
    assert segments[0].voice_id == run.voice_assignments["p_pro"]

    assert segments[1].character_id == "p_f1"
    assert segments[1].speaker_gender == "female"
    assert segments[1].voice_id == run.voice_assignments["p_f1"]

    assert segments[2].voice_id == run.voice_assignments["p_m1"]
    assert segments[3].voice_id == run.voice_assignments["p_m2"]

    # 3. 纯舞台提示降级为 action 且保留人物归属与音色
    assert segments[4].beat_type == "action"
    assert segments[4].character_id == "p_m1"

    # 4. 陌生人绝不写进 ledger/voice_assignments，且独立配音尽量避开已有角色
    assert UNKNOWN_SPEAKER_ID not in run.voice_assignments
    assert all(p.person_id != UNKNOWN_SPEAKER_ID for p in run.ledger.persons)
    assert segments[5].character_id == UNKNOWN_SPEAKER_ID
    assert segments[5].speaker_name == UNKNOWN_SPEAKER_NAME
    assert svc.get_voice_gender(segments[5].voice_id) == "male"
    assert segments[5].voice_id not in set(assigned_voices)

    # 5. 卡片带 speaker_age，且未满 60 岁人物若在旧存档错配了老者音，必须自动纠偏
    assert segments[0].speaker_age
    breeze = TTSService(breeze_api_key="brz_bind_age", cache_dir=tmp_path / "tts-bind-age")
    age_catalog = [
        {"voice_id": "v_old_f", "name": "老妇", "gender": "female", "age": "old", "description": "老年女声"},
        {"voice_id": "v_yng_f", "name": "少女", "gender": "female", "age": "young", "description": "青年女声"},
    ]
    age_run = StoryRun(
        run_id="run-age-repair",
        voice_assignments={"p_yng": "v_old_f"},
        ledger=Ledger(
            persons=[PersonRecord(person_id="p_yng", name="阿青", role="配角", gender="女", age="22岁", voice_id="v_old_f")],
        ),
    )
    age_seg = [
        SpeechSegment(
            segment_id="n2:p0:s0",
            page_index=0,
            order=0,
            speaker_type="character",
            character_id="p_yng",
            speaker_name="阿青",
            beat_type="dialogue",
            speaker_gender="female",
            voice_id="v_old_f",
            text="前面就是渡口了。",
        )
    ]
    repaired = ensure_story_voice_bindings(age_run, age_seg, path_id="root", tts_service=breeze, voices=age_catalog)
    assert repaired is True
    assert age_run.voice_assignments["p_yng"] == "v_yng_f"
    assert age_seg[0].voice_id == "v_yng_f"
    assert age_seg[0].speaker_age == "22岁"

    # 6. 旧存档中绑定到机械/偶像女声（如 voc_rn489h83rcvs）的青年女性自动迁移为自然女声，男声保持不变
    natural_catalog = [
        {"voice_id": "voc_rn489h83rcvs", "name": "大肥鱼（偶像版）", "gender": "female", "age": "young", "description": "亲近女声"},
        {"voice_id": "voc_p36dbdewwvae", "name": "邻家暖心", "gender": "female", "age": "young", "description": "亲切自然的生活气息女声"},
        {"voice_id": "voc_cc9mhfrqw4z2", "name": "专业翻译官（中文）", "gender": "male", "age": "young", "description": "成熟稳重男声"},
    ]
    legacy_run = StoryRun(
        run_id="run-legacy-robotic-f",
        voice_assignments={
            "p_yf": "voc_rn489h83rcvs",
            "p_ym": "voc_cc9mhfrqw4z2",
        },
        ledger=Ledger(
            persons=[
                PersonRecord(person_id="p_yf", name="林栀", role="配角", gender="女", age="24岁", voice_id="voc_rn489h83rcvs"),
                PersonRecord(person_id="p_ym", name="程野", role="主角", gender="男", age="26岁", voice_id="voc_cc9mhfrqw4z2"),
            ],
        ),
    )
    legacy_segs = [
        SpeechSegment(
            segment_id="n3:p0:s0",
            page_index=0,
            order=0,
            speaker_type="character",
            character_id="p_yf",
            speaker_name="林栀",
            beat_type="dialogue",
            speaker_gender="female",
            voice_id="voc_rn489h83rcvs",
            text="我们先走这边的侧门。",
        ),
        SpeechSegment(
            segment_id="n3:p0:s1",
            page_index=0,
            order=1,
            speaker_type="character",
            character_id="p_ym",
            speaker_name="程野",
            beat_type="dialogue",
            speaker_gender="male",
            voice_id="voc_cc9mhfrqw4z2",
            text="好，我断后。",
        ),
    ]
    migrated = ensure_story_voice_bindings(legacy_run, legacy_segs, path_id="root", tts_service=breeze, voices=natural_catalog)
    assert migrated is True
    assert legacy_run.voice_assignments["p_yf"] == "voc_p36dbdewwvae"
    assert legacy_segs[0].voice_id == "voc_p36dbdewwvae"
    assert legacy_run.voice_assignments["p_ym"] == "voc_cc9mhfrqw4z2"
    assert legacy_segs[1].voice_id == "voc_cc9mhfrqw4z2"

    # 7. 旧存档中绑定到方言（zh-CN-liaoning-XiaobeiNeural）或外语/奇幻腔老者女（voc_58h2py5d6hn6）自动迁移到无口音标准声线
    edge_legacy_run = StoryRun(
        run_id="run-legacy-dialect-f",
        voice_assignments={"p_of_edge": "zh-CN-liaoning-XiaobeiNeural"},
        ledger=Ledger(
            persons=[PersonRecord(person_id="p_of_edge", name="陈外婆", role="配角", gender="女", age="68岁", voice_id="zh-CN-liaoning-XiaobeiNeural")],
        ),
    )
    edge_legacy_seg = [
        SpeechSegment(
            segment_id="n4:p0:s0",
            page_index=0,
            order=0,
            speaker_type="character",
            character_id="p_of_edge",
            speaker_name="陈外婆",
            beat_type="dialogue",
            speaker_gender="female",
            voice_id="zh-CN-liaoning-XiaobeiNeural",
            text="天冷了，进屋暖和暖和。",
        )
    ]
    edge_only = TTSService(breeze_api_key="", zhipu_api_key="", cache_dir=tmp_path / "tts-edge-mig")
    assert ensure_story_voice_bindings(edge_legacy_run, edge_legacy_seg, path_id="root", tts_service=edge_only) is True
    assert edge_legacy_run.voice_assignments["p_of_edge"] in {
        "zh-TW-HsiaoYuNeural",
        "zh-CN-XiaoxiaoNeural",
        "zh-TW-HsiaoChenNeural",
    }
    assert edge_legacy_seg[0].voice_id == edge_legacy_run.voice_assignments["p_of_edge"]

    old_f_catalog = [
        {"voice_id": "voc_58h2py5d6hn6", "name": "暮光守望者", "gender": "female", "age": "old", "description": "老年女性"},
        {"voice_id": "voc_v3gem9vgcu27", "name": "岁月留声机", "gender": "female", "age": "middle_aged", "description": "普通话岁月女声"},
    ]
    breeze_legacy_run = StoryRun(
        run_id="run-legacy-old-f",
        voice_assignments={"p_of_breeze": "voc_58h2py5d6hn6"},
        ledger=Ledger(
            persons=[PersonRecord(person_id="p_of_breeze", name="周奶奶", role="配角", gender="女", age="70岁", voice_id="voc_58h2py5d6hn6")],
        ),
    )
    breeze_legacy_seg = [
        SpeechSegment(
            segment_id="n5:p0:s0",
            page_index=0,
            order=0,
            speaker_type="character",
            character_id="p_of_breeze",
            speaker_name="周奶奶",
            beat_type="dialogue",
            speaker_gender="female",
            voice_id="voc_58h2py5d6hn6",
            text="慢慢走，别着急。",
        )
    ]
    assert (
        ensure_story_voice_bindings(
            breeze_legacy_run,
            breeze_legacy_seg,
            path_id="root",
            tts_service=breeze,
            voices=old_f_catalog,
        )
        is True
    )
    assert breeze_legacy_run.voice_assignments["p_of_breeze"] == "voc_v3gem9vgcu27"
    assert breeze_legacy_seg[0].voice_id == "voc_v3gem9vgcu27"
    # 再次校对必须稳定保留（不因 middle_aged 年龄组标签反复切换）
    assert (
        ensure_story_voice_bindings(
            breeze_legacy_run,
            breeze_legacy_seg,
            path_id="root",
            tts_service=breeze,
            voices=old_f_catalog,
        )
        is False
    )


def test_second_person_cleanup_and_ledger_real_name_reconciliation(tmp_path) -> None:
    """引号外漏出「我/我的」须净化且归属「你」；账本误标苏晚而正文叫江叙时须自动纠偏并保持 1对1。"""
    from app.modules.story.service import MainAgent
    from app.modules.story.models import Choice, IdentityAnchor, SpeechSegment, StoryNode, StoryRun
    from app.modules.story.agents.ledger import LedgerUpdaterAgent
    from app.modules.story.agents.schemas import LedgerDelta, ProtagonistPrototype
    from app.modules.voice.speech_parser import (
        UNKNOWN_SPEAKER_NAME,
        _resolve_llm_speaker,
        build_speech_segments,
        reconcile_ledger_names_with_narrative,
    )

    # 1. 引号外「我」在旁白与对话舞台提示中净化为「你」，台词正文自称「我」保留，且「我说」归属主角「你」而非杜撰人物
    ledger = Ledger(
        anchor=IdentityAnchor(protagonist_name="程野", gender="男", world="realistic"),
        persons=[
            PersonRecord(person_id="p-protagonist", name="程野", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p-jx", name="江叙", role="配角", gender="男"),
        ],
    )
    page_leak = (
        "我摸了摸口袋里我的手机。\n\n"
        "我【攥紧我的钥匙】「我的钥匙放你那儿了。」\n\n"
        "江叙看着你：「我一会儿送过去。」"
    )
    segs = build_speech_segments(
        node_id="n-pov",
        pages=[page_leak],
        narrative=page_leak,
        ledger=ledger,
        path_id="root",
    )
    assert all(s.speaker_name in {None, "你", "江叙"} for s in segs)
    narration_texts = [s.text for s in segs if s.beat_type == "narration"]
    assert any("你摸了摸口袋里你的手机" in t for t in narration_texts)
    assert all("我" not in (s.text or "") for s in segs if s.beat_type in {"narration", "action"})
    protag_dlgs = [s for s in segs if s.beat_type == "dialogue" and s.speaker_name == "你"]
    assert protag_dlgs and protag_dlgs[0].text == "【攥紧你的钥匙】 我的钥匙放你那儿了"

    # _resolve_llm_speaker 遇到「我」归属主角「你」，遇到未命中账本的泛称返回 ??? 而不是杜撰假名
    assert _resolve_llm_speaker("我", people=ledger.persons, protag_id="p-protagonist", page_pronoun_map={}) == (
        "p-protagonist",
        "你",
    )
    unk_cid, unk_name = _resolve_llm_speaker(
        "前同事",
        people=ledger.persons,
        protag_id="p-protagonist",
        page_pronoun_map={},
    )
    assert unk_name == UNKNOWN_SPEAKER_NAME

    # 2. LedgerUpdaterAgent 拦截把「我」当配角，并把 name="苏晚", aliases=["江叙","她"] 纠偏为正文真实姓名「江叙」
    class _MisnamedLedgerLLM:
        is_live = True

        async def chat_json(self, _system, _user, **_kwargs):
            return {
                "time_marker": "傍晚",
                "timeline_summary": "你与江叙在楼道门口对话",
                "facts": ["江叙约你明天见面"],
                "cause_effect": "因为你问起钥匙，所以江叙决定送来",
                "protagonist_behavior": "克制试探",
                "new_characters": [
                    {"name": "我", "gender": "男", "aliases": ["你"], "behavior": "翻找口袋"},
                    {
                        "name": "苏晚",
                        "aliases": ["江叙", "他"],
                        "gender": "男",
                        "identity": "同事",
                        "traits": ["冷静"],
                        "behavior": "约定明天还钥匙",
                    },
                ],
            }

    updater = LedgerUpdaterAgent(_MisnamedLedgerLLM())
    delta = asyncio.run(
        updater.extract_delta(
            chosen_label="询问钥匙",
            narrative="你站在楼道口叫住他：「江叙。」他回头看你一眼。",
            prototype=ProtagonistPrototype(name="程野", gender="男"),
            existing_persons=[PersonRecord(person_id="p-protagonist", name="程野", role="protagonist", gender="男", locked=True)],
            step_index=1,
        )
    )
    assert [c["name"] for c in delta.new_characters] == ["江叙"]
    assert "他" not in (delta.new_characters[0].get("aliases") or [])

    # 3. 账本已有错位占位名「苏晚」且带着别名/未被正文提及，reconcile_ledger_names_with_narrative 与主 Agent 写入均晋升为「江叙」
    drift_ledger = Ledger(
        anchor=IdentityAnchor(protagonist_name="程野", gender="男", world="realistic"),
        persons=[
            PersonRecord(person_id="p-protagonist", name="程野", role="protagonist", gender="男", locked=True),
            PersonRecord(person_id="p-drift", name="苏晚", aliases=["江叙", "她"], role="配角", gender="女", identity="苏晚"),
        ],
    )
    drift_segs = [
        SpeechSegment(
            segment_id="n6:p0:s0",
            page_index=0,
            order=0,
            speaker_type="character",
            character_id="p-drift",
            speaker_name="苏晚",
            beat_type="dialogue",
            speaker_gender="female",
            text="钥匙我带在身上。",
        )
    ]
    reconciled = reconcile_ledger_names_with_narrative(
        drift_ledger,
        "你抬眼喊了一声：「江叙。」她把钥匙放上桌面。",
        path_id="root",
        segments=drift_segs,
    )
    assert reconciled is True
    assert drift_ledger.persons[1].name == "江叙"
    assert drift_segs[0].speaker_name == "江叙"

    # 4. MainAgent 合并增量时：之前已有一名未在正文中出现的占位配角「苏晚」（带别名「她」），本幕正文真实出现「江叙」，应直接晋升而非并存两条
    store = StoryRunStore(db_path=tmp_path / "name-reconcile.db")
    agent = MainAgent(enable_prefetch=False, on_run_mutated=store.save)
    run = agent.create_run(Intent(theme="都市", genre="realistic"), entry_mode="direct")
    run.ledger.persons = [
        PersonRecord(person_id="p-protagonist", name="程野", role="protagonist", gender="男", locked=True),
        PersonRecord(person_id="p-old", name="苏晚", aliases=["她"], role="配角", gender="女", identity="苏晚"),
    ]
    n_obj = StoryNode(
        node_id="n-jx",
        run_id=run.run_id,
        path_id="root",
        pages=["你叫住前方的人：\n\n「江叙，等一下。」\n\n她停住脚步回头看着你。"],
        narrative="你叫住前方的人：\n\n「江叙，等一下。」\n\n她停住脚步回头看着你。",
        choices=[Choice(choice_id="c1", label="继续")],
        ledger_delta=LedgerDelta(
            time_marker="下午",
            timeline_summary="你在走廊叫住江叙",
            facts=["江叙停步回头"],
            cause_effect="因为叫住她，所以她停下来",
            protagonist_behavior="主动追问",
            new_characters=[{"name": "江叙", "gender": "女", "aliases": ["她"], "identity": "同事"}],
        ).model_dump(mode="json"),
    )
    agent._commit_ledger_delta(run, n_obj)
    npc_names = [p.name for p in run.ledger.persons if PersonRecord.normalized_role(p.role) != "protagonist"]
    assert npc_names == ["江叙"]
    assert all(s.speaker_name != "苏晚" for s in n_obj.speech_segments)









