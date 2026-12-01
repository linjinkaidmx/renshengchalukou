import pytest

from app.modules.story.characters import AppearanceAgent
from app.modules.story.models import Intent, Ledger
from app.modules.story.service import MainAgent


class FakeLLM:
    def __init__(self, response=None, *, is_live=True, error=None):
        self.response = response or {}
        self.is_live = is_live
        self.error = error
        self.calls = 0
        self.last_user = ""

    async def chat_json(self, **kwargs):
        self.calls += 1
        self.last_user = kwargs.get("user", "")
        if self.error:
            raise self.error
        return self.response


@pytest.mark.asyncio
async def test_natural_language_appearance_preserves_unknowns_and_ambiguity():
    agent = AppearanceAgent(llm=FakeLLM(is_live=False))
    profile = await agent.extract_appearance_profile(
        "看起来很累但眼睛很亮的女生，短发，常穿灰色卫衣，别太甜。"
    )

    assert profile.gender == "女性"
    assert profile.hairstyle == "短发"
    assert profile.clothing == "灰色卫衣"
    assert profile.age_range is None
    assert profile.body_type is None
    assert "略显疲惫" in profile.temperament
    assert "明亮的眼睛" in profile.distinctive_features
    assert profile.unresolved_descriptors == ["别太甜"]
    assert profile.inferred_fields == []


@pytest.mark.asyncio
async def test_short_description_only_extracts_explicit_fields():
    agent = AppearanceAgent(llm=FakeLLM(is_live=False))
    profile = await agent.extract_appearance_profile("短发，灰色卫衣。")

    assert profile.hairstyle == "短发"
    assert profile.clothing == "灰色卫衣"
    assert profile.gender is None
    assert profile.age_range is None
    assert profile.body_type is None
    assert profile.inferred_fields == []


@pytest.mark.asyncio
async def test_skip_or_flexible_answer_uses_marked_neutral_defaults():
    agent = AppearanceAgent(llm=FakeLLM(is_live=False))
    profile = await agent.extract_appearance_profile(
        "随便，你来定。",
        story_context="大学校园里的毕业选择",
    )

    assert profile.hairstyle
    assert profile.clothing
    assert profile.distinctive_features
    assert set(profile.inferred_fields) == {"hairstyle", "clothing", "distinctive_features"}
    assert all("AI 推断" in note for note in profile.inference_notes.values())
    assert profile.gender is None
    assert profile.age_range is None


@pytest.mark.asyncio
async def test_live_model_output_is_pydantic_normalized():
    llm = FakeLLM({
        "appearance": {
            "hairstyle": "短发",
            "clothing": "灰色卫衣",
            "unresolved_descriptors": "别太甜",
            "inferred_fields": [],
        }
    })
    profile = await AppearanceAgent(llm=llm).extract_appearance_profile("短发，灰色卫衣，别太甜。")

    assert llm.calls == 1
    assert profile.hairstyle == "短发"
    assert profile.unresolved_descriptors == ["别太甜"]
    assert profile.age_range is None


@pytest.mark.asyncio
async def test_model_failure_falls_back_without_blocking_and_keeps_raw_description():
    llm = FakeLLM(error=RuntimeError("model unavailable"))
    agent = AppearanceAgent(llm=llm)
    raw = "短发，灰色卫衣，别太甜。"
    profile = await agent.extract_appearance_profile(raw)

    assert profile.hairstyle == "短发"
    assert profile.unresolved_descriptors == ["别太甜"]
    intent = Intent.from_legacy_intent({
        "situation": "毕业后找工作",
        "protagonist_description": raw,
    })
    run = MainAgent().create_run(intent)
    MainAgent()._anchor_opening(run)
    protagonist = next(p for p in run.ledger.persons if p.person_id == "p-protagonist")
    assert protagonist.user_description == raw
    assert protagonist.appearance.hairstyle is None  # appearance is extracted by open_story before root


@pytest.mark.asyncio
async def test_supporting_character_cards_come_only_from_final_narrative():
    narrative = "周宁推开门，右眉有一颗小痣。你愣了一下，想起她是你的姐姐。"
    llm = FakeLLM({
        "characters": [
            {
                "name": "周宁",
                "identity_hint": "主角的姐姐周宁",
                "age_hint": "二十多岁",
                "appearance_hints": ["右眉有一颗小痣"],
                "behavior_hints": ["推开门"],
                "relationship_to_protagonist": "姐姐",
                "source_text": "周宁推开门，右眉有一颗小痣。",
            },
            {
                "name": "李雷",
                "identity_hint": "知乎原帖作者",
                "appearance_hints": [],
                "relationship_to_protagonist": "",
                "source_text": "李雷",
            },
            {
                "name": "你",
                "identity_hint": "主角",
                "appearance_hints": [],
                "relationship_to_protagonist": "",
                "source_text": "你愣了一下",
            },
        ]
    })
    agent = AppearanceAgent(llm=llm)
    cards = await agent.extract_character_cards(
        narrative,
        known_people=[],
        source_node_id="node-1",
        path_id="root/a",
        source_post_id="post-1",
        source_slice_id="slice-1",
    )

    assert [card.name for card in cards] == ["周宁"]
    assert cards[0].source_node_id == "node-1"
    assert cards[0].path_id == "root/a"
    assert cards[0].source_post_id == "post-1"
    assert cards[0].source_slice_id == "slice-1"
    assert cards[0].narrative_evidence == "周宁推开门，右眉有一颗小痣。"
    assert "知乎原帖作者" not in llm.last_user
    assert "author_name" not in llm.last_user


@pytest.mark.asyncio
async def test_appearance_agent_retries_once_before_fallback():
    class FlakyLLM:
        is_live = True

        def __init__(self):
            self.calls = 0

        async def chat_json(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary model timeout")
            return {"hairstyle": "短发", "clothing": "灰色卫衣"}

    llm = FlakyLLM()
    profile = await AppearanceAgent(llm=llm).extract_appearance_profile("短发，灰色卫衣。")

    assert llm.calls == 2
    assert profile.hairstyle == "短发"
    assert profile.clothing == "灰色卫衣"


def test_skipped_protagonist_description_stays_null():
    intent = Intent.from_legacy_intent({
        "situation": "毕业后找工作",
        "protagonist_description": "",
    })
    assert "description" not in intent.protagonist_hint

    run = MainAgent().create_run(intent)
    MainAgent()._anchor_opening(run)
    protagonist = next(p for p in run.ledger.persons if p.person_id == "p-protagonist")
    assert protagonist.user_description is None
