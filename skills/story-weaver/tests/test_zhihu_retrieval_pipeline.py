from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "story_weaver.py"
SPEC = importlib.util.spec_from_file_location("story_weaver_retrieval_test", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


def test_question_items_normalizes_and_deduplicates_titles():
    result = MODULE._question_items({
        "Data": {
            "Items": [
                {"QuestionID": 1, "Title": "为什么有人选择裸辞？", "Url": "https://www.zhihu.com/question/1"},
                {"question_id": 2, "title": " 为什么有人选择裸辞？ ", "url": "https://www.zhihu.com/question/2"},
                {"title": "裸辞之后的生活是什么样？", "url": "https://www.zhihu.com/question/3"},
            ]
        }
    })
    assert len(result) == 2
    assert result[0]["question_id"] == "1"
    assert result[0]["title"] == "为什么有人选择裸辞？"


def test_question_discovery_uses_official_cli_and_returns_real_question_refs(monkeypatch):
    seen = {}

    def fake_run(args, **kwargs):
        seen["args"] = args
        seen["kwargs"] = kwargs
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({
                "Data": {"Items": [{
                    "QuestionID": 123,
                    "Title": "为什么有人裸辞后又重新就业？",
                    "Url": "https://www.zhihu.com/question/123",
                }]}
            }, ensure_ascii=False),
            stderr="",
        )

    monkeypatch.setattr(MODULE, "search_cli_path", lambda: "zhihu-cli.exe")
    monkeypatch.setattr(MODULE.subprocess, "run", fake_run)
    result = MODULE.run_zhihu_question_discovery("裸辞 真实经历", count=5)

    assert seen["args"][:3] == [
        "zhihu-cli.exe", "question", "recommend"
    ]
    assert "--query" in seen["args"]
    assert "裸辞 真实经历" in seen["args"]
    assert result["status"] == "ok"
    assert result["questions"][0]["question_id"] == "123"
    assert result["questions"][0]["url"].endswith("/123")


def test_query_expansion_uses_mother_question_title_as_search_anchor():
    queries, lanes = MODULE.expand_queries_with_mother_questions(
        ["职业转型 亲身经历"],
        [{
            "title": "工作多年后转行是什么体验？",
            "url": "https://www.zhihu.com/question/9",
        }],
        max_queries=8,
    )
    assert queries[0] == "职业转型 亲身经历"
    assert any("工作多年后转行是什么体验？" in item for item in queries)
    assert any(lane["lane_type"] == "mother_question_anchor" for lane in lanes)
    assert all(len(item) > 8 for item in queries)


def test_search_pipeline_expands_mother_question_then_calls_real_search(monkeypatch):
    seen = {}

    def fake_discovery(query, count=5):
        seen["discovery_query"] = query
        seen["discovery_count"] = count
        return {
            "status": "ok",
            "error_code": None,
            "error": None,
            "questions": [{
                "question_id": "9",
                "title": "工作多年后转行是什么体验？",
                "url": "https://www.zhihu.com/question/9",
            }],
        }

    def fake_search(queries, count):
        seen["queries"] = list(queries)
        seen["count"] = count
        return {
            "schema_version": "story-weaver.retrieval-candidates.v1",
            "queries": list(queries),
            "count_per_query": count,
            "candidate_count": 1,
            "candidates": [{"content_id": "answer-1"}],
            "notice": "candidate only",
        }

    monkeypatch.setattr(MODULE, "run_zhihu_question_discovery", fake_discovery)
    monkeypatch.setattr(MODULE, "run_zhihu_search", fake_search)
    result = MODULE.run_zhihu_search_pipeline(
        ["职业转型 亲身经历", "工作五年后辞职", "第一次转行"],
        count=4,
    )

    assert seen["discovery_count"] == 5
    assert "工作多年后转行是什么体验？ 真实经历 亲身经历 后来怎么样" in seen["queries"]
    assert result["degraded"] is False
    assert result["mother_questions"][0]["question_id"] == "9"
    assert result["retrieval_pipeline"] == [
        "table1_preference_queries",
        "official_question_recommend",
        "mother_question_title_anchors",
        "multi_query_zhihu_search",
        "candidate_deduplication",
    ]


def test_search_pipeline_falls_back_to_table1_queries_if_discovery_unavailable(monkeypatch):
    seen = {}

    monkeypatch.setattr(
        MODULE,
        "run_zhihu_question_discovery",
        lambda query, count=5: {
            "status": "unavailable",
            "error_code": "AUTH_REQUIRED",
            "error": "Access Secret not configured",
            "questions": [],
        },
    )

    def fake_search(queries, count):
        seen["queries"] = list(queries)
        return {
            "queries": list(queries),
            "count_per_query": count,
            "candidate_count": 0,
            "candidates": [],
        }

    monkeypatch.setattr(MODULE, "run_zhihu_search", fake_search)
    result = MODULE.run_zhihu_search_pipeline(["爱情 真实经历"], count=3)

    assert seen["queries"] == ["爱情 真实经历"]
    assert result["degraded"] is True
    assert result["mother_question_discovery"]["error_code"] == "AUTH_REQUIRED"


def test_search_pipeline_falls_back_to_initial_queries_when_recommend_times_out(monkeypatch):
    seen = {}

    def timeout_discovery(query, count=5):
        raise MODULE.subprocess.TimeoutExpired(cmd=["zhihu-cli", "question", "recommend"], timeout=60)

    def fake_search(queries, count):
        seen["queries"] = list(queries)
        return {
            "queries": list(queries),
            "count_per_query": count,
            "candidate_count": 0,
            "candidates": [],
        }

    monkeypatch.setattr(MODULE, "run_zhihu_question_discovery", timeout_discovery)
    monkeypatch.setattr(MODULE, "run_zhihu_search", fake_search)
    result = MODULE.run_zhihu_search_pipeline(["爱情 真实经历"], count=3)

    assert seen["queries"] == ["爱情 真实经历"]
    assert result["degraded"] is True
    assert result["mother_question_discovery"]["error_code"] == "QUESTION_DISCOVERY_TIMEOUT"
    assert result["mother_questions"] == []

def test_cli_path_prefers_explicit_env(monkeypatch, tmp_path):
    exe = tmp_path / "zhihu-cli.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setenv("ZHIHU_CLI", str(exe))
    monkeypatch.setenv("ZHIHU_CLI_PATH", "")
    assert MODULE.search_cli_path() == str(exe)


def test_cli_path_falls_back_to_kanshan_workbench(monkeypatch, tmp_path):
    monkeypatch.delenv("ZHIHU_CLI", raising=False)
    monkeypatch.delenv("ZHIHU_CLI_PATH", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(MODULE.shutil, "which", lambda *args, **kwargs: None)
    monkeypatch.setattr(MODULE.Path, "home", classmethod(lambda cls: tmp_path))

    exe = tmp_path / ".box-agent-kanshan" / "cli" / "zhihu" / "current" / "zhihu-cli.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")

    assert MODULE.search_cli_path() == str(exe)
