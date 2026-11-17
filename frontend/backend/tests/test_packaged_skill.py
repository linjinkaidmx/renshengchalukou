from pathlib import Path

from app.skill_runtime import SkillRuntime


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
    repository_root = Path(__file__).resolve().parents[3]
    expected_skill = repository_root / "skills" / "story-weaver"

    assert runtime.skill_root == expected_skill.resolve()
    assert runtime.script_path.is_file()
    assert runtime.catalog_path == (expected_skill / "data" / "approved_catalog.json").resolve()

    catalog = runtime.read_catalog()
    assert catalog["sources"] == []
    assert catalog["fragments"] == []
