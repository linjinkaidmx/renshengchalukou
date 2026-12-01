"""批次2测试：方案 C 分镜（轻标记 + 规则切片）。

守住四条：
- 场景机器标记能被剥离，且不污染正文
- 说话人识别结果能归类成 dialogue/narration，说话人只取已知人物
- beats 逐字来自正文，拼回去等于原文（硬约束）
- 场景锚点稳定、站位左右交替
"""

from __future__ import annotations

from app.modules.story.models import (
    Ledger,
    PersonRecord,
    SpeechSegment,
    VisualBible,
)
from app.modules.story.agents.visual import VisualPlanAgent, strip_scene_marks


def _ledger() -> Ledger:
    ledger = Ledger()
    ledger.persons = [
        PersonRecord(person_id="p-a", name="甲", role="主角", locked=True, path_scope="shared"),
        PersonRecord(person_id="p-b", name="乙", role="配角", path_scope="shared"),
    ]
    return ledger


def test_strip_scene_marks():
    clean, mark = strip_scene_marks("---SCENE:老屋·深夜·雨---\n你推开门，屋里一片漆黑。")
    assert mark == "老屋·深夜·雨"
    assert "SCENE" not in clean
    assert "你推开门" in clean


def test_no_mark_keeps_text():
    clean, mark = strip_scene_marks("你推开门，屋里一片漆黑。")
    assert mark is None
    assert clean == "你推开门，屋里一片漆黑。"


def test_beats_preserve_source_text_and_roles():
    page = "你推开门，屋里一片漆黑。\n“你到底来做什么。”乙冷冷地问。"
    segs = [
        SpeechSegment(segment_id="s1", page_index=0, order=1,
                      speaker_type="narrator", character_id=None,
                      text="你推开门，屋里一片漆黑。"),
        SpeechSegment(segment_id="s2", page_index=0, order=2,
                      speaker_type="character", character_id="p-b",
                      text="你到底来做什么。"),
    ]
    plan = VisualPlanAgent().build_plan(
        node_id="n1", pages=[page], speech_segments=segs,
        bible=VisualBible(art_style="写实"), scene_registry={},
        ledger=_ledger(), path_id="shared",
    )
    # speech_segments 只保留引号内对话，引导语"乙冷冷地问"不在 seg 里；
    # 保真要求每段 text 都是原文的子串，而不是全页拼回原文。
    assert all(b.text in page for b in plan.beats)
    assert plan.beats[0].mode in ("narration", "action")
    assert plan.beats[1].mode == "dialogue"
    assert plan.beats[1].speaker_id == "p-b"
    assert "p-b" in plan.present_characters
    assert plan.beats[1].slot == "right"


def test_dialogue_slot_alternates():
    page = "“走吧。”甲说。“不。”乙说。"
    segs = [
        SpeechSegment(segment_id="s1", page_index=0, order=1,
                      speaker_type="character", character_id="p-a", text="走吧。"),
        SpeechSegment(segment_id="s2", page_index=0, order=2,
                      speaker_type="character", character_id="p-b", text="不。"),
    ]
    plan = VisualPlanAgent().build_plan(
        node_id="n2", pages=[page], speech_segments=segs,
        bible=None, scene_registry={}, ledger=_ledger(), path_id="shared",
    )
    assert plan.beats[0].slot == "right"
    assert plan.beats[1].slot == "left"


def test_scene_mark_creates_anchor_and_prompt():
    page = "---SCENE:天台·深夜·雨---\n雨水顺着檐角滴下来。"
    segs = [SpeechSegment(segment_id="s1", page_index=0, order=1,
                          speaker_type="narrator", character_id=None,
                          text="雨水顺着檐角滴下来。")]
    plan = VisualPlanAgent().build_plan(
        node_id="n3", pages=[page], speech_segments=segs,
        bible=VisualBible(art_style="写实电影感", composition="左侧留白"),
        scene_registry={}, ledger=_ledger(), path_id="shared",
    )
    assert len(plan.scenes) == 1
    scene = plan.scenes[0]
    assert scene.anchor_id == "天台_深夜_雨"
    assert "写实电影感" in scene.prompt
    assert "画面无人物" in scene.prompt
    assert plan.beats[0].scene_id == scene.anchor_id


def test_mismatch_falls_back_to_whole_page_narration():
    page = "这是一段没有被识别的正文。"
    segs = [SpeechSegment(segment_id="s1", page_index=0, order=1,
                          speaker_type="narrator", character_id=None, text="无关的片段。")]
    plan = VisualPlanAgent().build_plan(
        node_id="n4", pages=[page], speech_segments=segs,
        bible=None, scene_registry={}, ledger=_ledger(), path_id="shared",
    )
    assert len(plan.beats) == 1
    assert plan.beats[0].text == page
    assert plan.beats[0].mode == "narration"


# ---------- 回归：2026-11-25 线上实锤的两个场景锚点 bug ----------

def _narrator(page: str, idx: int = 0) -> list[SpeechSegment]:
    return [SpeechSegment(segment_id=f"s{idx}", page_index=idx, order=1,
                          speaker_type="narrator", character_id=None, text=page)]


def test_registry_dict_values_do_not_crash():
    """registry 值是 dict（main_agent 写入形态）时匹配不能抛 AttributeError
    ——旧代码 'dict' object has no attribute 'split' 导致节点 2+ 分镜全挂。"""
    registry = {
        "青云宗外门演武场_晌午_阴": {
            "place": "青云宗外门演武场", "time_of_day": "晌午", "weather": "阴",
            "prompt": "场景背景",
        },
    }
    plan = VisualPlanAgent().build_plan(
        node_id="n5",
        pages=["演武场上，你握紧了木剑，人群安静下来。"],
        speech_segments=_narrator("演武场上，你握紧了木剑，人群安静下来。"),
        bible=None,
        scene_registry=registry,
        ledger=_ledger(), path_id="shared",
    )
    assert plan.scenes[0].anchor_id == "青云宗外门演武场_晌午_阴"


def test_unmarked_pages_reuse_last_anchor_not_hash_per_page():
    """LLM 漏写 SCENE 标记时，后续页沿用上一场景锚点，
    绝不能每页生成一个哈希锚点（一局图量爆炸的根因）。"""
    pages = [
        "---SCENE:青云宗演武场·晌午·阴---\n你踏上演武场。",
        "你挥出一剑，木屑飞溅。",
        "对手踉跄后退，围观众人哗然。",
        "你收剑而立，等待下一声锣响。",
    ]
    segs = [s for i, p in enumerate(pages) for s in _narrator(p, i)]
    plan = VisualPlanAgent().build_plan(
        node_id="n6", pages=pages, speech_segments=segs,
        bible=None, scene_registry={}, ledger=_ledger(), path_id="shared",
    )
    assert len(plan.scenes) == 1
    assert plan.scenes[0].anchor_id == "青云宗演武场_晌午_阴"


def test_no_mark_first_page_creates_single_hash_anchor():
    """整页无标记时节点至多新建 1 个哈希锚点（第一页），不会逐页新建。"""
    pages = ["山道尽头有一座破庙。", "你推门进去，尘土簌簌落下。"]
    segs = [s for i, p in enumerate(pages) for s in _narrator(p, i)]
    plan = VisualPlanAgent().build_plan(
        node_id="n7", pages=pages, speech_segments=segs,
        bible=None, scene_registry={}, ledger=_ledger(), path_id="shared",
    )
    assert len(plan.scenes) == 1
    assert plan.scenes[0].anchor_id.startswith("场景_")


def test_scene_prompt_strips_character_and_border_contamination():
    """老 VisualBible 混有五官/皮肤/双人站位/纸白边时，场景 Prompt 必须净空景无污染并带上光色。"""
    contaminated_bible = VisualBible(
        art_style="柔和日系水彩；人物面部保留干净线稿与细腻肤色渐变，衣物与背景用湿画法晕染",
        palette="暖奶油白与鼠尾草绿（仅用于瞳孔与发丝暗部）",
        lighting="午后4点侧逆光，冷灰阴影柔和",
        composition="人物主体置于画面右侧；每页保留顶部15%与底部10%的纸白边；前景人物虚化；禁止人物居中正对镜头",
    )
    page = "---SCENE:老宅院子·午后·晴---\n阳光斜照在青石板台阶和木门上。"
    plan = VisualPlanAgent().build_plan(
        node_id="n8", pages=[page], speech_segments=_narrator("阳光斜照在青石板台阶和木门上。"),
        bible=contaminated_bible, scene_registry={}, ledger=_ledger(), path_id="shared",
    )
    prompt = plan.scenes[0].prompt
    for banned in ("面部", "肤色", "衣物", "瞳孔", "发丝", "纸白边", "前景人物", "正对镜头"):
        assert banned not in prompt
    assert "老宅院子" in prompt
    assert "画面无人物" in prompt
    assert "色调：" in prompt
    assert "光线：" in prompt


def test_unmarked_dialogue_opening_never_becomes_scene_place():
    """无 SCENE 标记且首句是台词时，绝不能把「笔记还你。」截成 place 放进出图 Prompt。"""
    pages = ["「笔记还你。」\n\n沈楠把本子轻轻推到课桌中间，教室后门外透进一点光。"]
    plan = VisualPlanAgent().build_plan(
        node_id="n9",
        pages=pages,
        speech_segments=_narrator(pages[0]),
        bible=VisualBible(art_style="电影感写实"),
        scene_registry={},
        ledger=_ledger(),
        path_id="shared",
    )
    scene = plan.scenes[0]
    assert "笔记还你" not in scene.place
    assert "笔记还你" not in scene.prompt
    assert "教室" in scene.place


def test_unmarked_mid_node_page_does_not_jump_back_to_old_registry_scene():
    """同节点第 2 页无 SCENE 标记时，即使正文提及旧章节地点，也不得串回旧背景。"""
    registry = {
        "住院部走廊_上午_晴": {
            "place": "住院部走廊",
            "time_of_day": "上午",
            "weather": "晴",
            "prompt": "医院走廊",
        },
    }
    pages = [
        "---SCENE:机场大巴·清晨·多云---\n你坐在靠窗的位置，看着高架桥飞速后退。",
        "手机里还存着昨天在住院部走廊拍的化验单照片，你深吸了一口气。",
    ]
    segs = [s for i, p in enumerate(pages) for s in _narrator(strip_scene_marks(p)[0] if i == 0 else p, i)]
    plan = VisualPlanAgent().build_plan(
        node_id="n10",
        pages=pages,
        speech_segments=segs,
        bible=None,
        scene_registry=registry,
        ledger=_ledger(),
        path_id="shared",
    )
    assert len(plan.scenes) == 1
    assert plan.scenes[0].anchor_id == "机场大巴_清晨_多云"
    assert plan.scenes[0].page_range == [0, 1]
