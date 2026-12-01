import pytest

from app.common import deps as api
from app.modules.auth.service import Actor
from app.modules.story.router import get_ledger, get_story
from app.modules.story.service import MainAgent
from app.modules.story.models import AppearanceProfile, Intent, PersonRecord


def _run():
    intent = Intent.from_legacy_intent({"situation": "毕业后选择工作还是继续读研"})
    run = MainAgent().create_run(intent)
    run.anon_token = 'test-guest-owner'
    return run


@pytest.mark.asyncio
async def test_ledger_endpoint_returns_only_people_visible_on_requested_path(monkeypatch):
    run = _run()
    protagonist = PersonRecord(
        person_id="p-protagonist",
        name="林舟",
        role="protagonist",
        path_scope="shared",
        path_scopes=["shared"],
        locked=True,
    )
    branch_a = PersonRecord(
        person_id="character-a",
        name="周宁",
        role="supporting",
        path_scope="root/a",
        path_scopes=["root/a"],
        identity_hint="主角的姐姐周宁",
        appearance=AppearanceProfile(
            hairstyle="短发",
            unresolved_descriptors=["清冷"],
            inferred_fields=["clothing"],
            inference_notes={"clothing": "等待用户确认"},
        ),
    )
    branch_b = PersonRecord(
        person_id="character-b",
        name="陈默",
        role="supporting",
        path_scope="root/b",
        path_scopes=["root/b"],
    )
    run.ledger.persons.extend([protagonist, branch_a, branch_b])
    monkeypatch.setitem(api._RUNS, run.run_id, run)

    response = await get_ledger(run.run_id, path_id="root/a/choice-1", actor=Actor(anon_token=run.anon_token))
    assert response["path_id"] == "root/a/choice-1"
    profiles = response["ledger"]["characterProfiles"]
    assert {item["characterId"] for item in profiles} == {"p-protagonist", "character-a"}

    sister = next(item for item in profiles if item["characterId"] == "character-a")
    assert sister["appearance"]["hairstyle"] == "短发"
    assert sister["unresolvedDescriptors"] == ["清冷"]
    assert sister["inferredFields"] == ["clothing"]
    assert sister["inferenceNotes"]["clothing"] == "等待用户确认"
    assert sister["styleVersion"] == 1


@pytest.mark.asyncio
async def test_story_endpoint_exposes_shared_character_profiles_for_current_root(monkeypatch):
    run = _run()
    run.ledger.persons.append(
        PersonRecord(
            person_id="p-protagonist",
            name="林舟",
            role="protagonist",
            path_scope="shared",
            path_scopes=["shared"],
            locked=True,
        )
    )
    monkeypatch.setitem(api._RUNS, run.run_id, run)

    response = await get_story(run.run_id, actor=Actor(anon_token=run.anon_token))
    profiles = response["run"]["ledger"]["characterProfiles"]
    assert len(profiles) == 1
    assert profiles[0]["characterId"] == "p-protagonist"
