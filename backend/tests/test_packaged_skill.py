from pathlib import Path

from app.story_weaver_agent.skill_runtime import SkillRuntime


def test_default_runtime_resolves_skill_bundled_in_repository(monkeypatch):
    for key in (
        "STORY_WEAVER_SKILL_ROOT",
        "STORY_WEAVER_APPROVED_CATALOG",
        "STORY_WEAVER_DATA_DIR",
        "STORY_WEAVER_AUDIT_LOG",
        "STORY_WEAVER_PYTHON",
    ):
        monkeypatch.delenv(key, raising=False)

    runtime = SkillRuntime()
    repository_root = Path(__file__).resolve().parents[2]
    expected_skill = repository_root / "skills" / "story-weaver"

    assert runtime.skill_root == expected_skill.resolve()
    assert runtime.script_path.is_file()
    assert runtime.catalog_path == (expected_skill / "data" / "approved_catalog.json").resolve()

    catalog = runtime.read_catalog()
    assert catalog["sources"] == []
    assert catalog["fragments"] == []


def test_active_skill_instructions_and_manifest_are_loaded_for_ai():
    runtime = SkillRuntime()
    instructions, metadata = runtime.load_skill_instructions()

    assert metadata["name"] == "story-weaver"
    assert metadata["version"] == "4.2.0"
    assert metadata["entrypoint"] == "SKILL.md"
    assert Path(metadata["instruction_path"]).is_file()
    assert Path(metadata["dynamic_script_path"]).is_file()
    assert "三表约束选帖" in instructions
    assert "动态问答" in instructions
    assert "问题数量不设固定上限" in instructions
    assert "母问题发现" in instructions
    assert "多路 Query" in instructions
    assert "summary_only" in instructions


def test_active_dynamic_skill_module_exposes_ai_tool_functions():
    runtime = SkillRuntime()
    module = runtime._load_dynamic_skill()

    assert callable(module.validate_three_tables)
    assert callable(module.build_search_plan)
    assert callable(module.build_intent)
    assert callable(module.recommend_user_question)
    assert callable(module.record_user_question)
    assert callable(module.record_collection_turn)
    assert callable(module.check_candidate_consistency)
    tables, _ = runtime.dynamic_call("empty_three_tables")
    validation, _ = runtime.validate_three_tables(tables)
    assert validation["valid"] is True
