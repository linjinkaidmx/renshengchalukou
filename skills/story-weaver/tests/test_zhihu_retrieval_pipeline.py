from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "story_weaver.py"
SPEC = importlib.util.spec_from_file_location("story_weaver_retrieval_test", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(MODULE)


class ZhihuRetrievalPipelineTests(unittest.TestCase):
    def test_question_items_normalizes_and_deduplicates_titles(self):
        result = MODULE._question_items({
            "Data": {
                "Items": [
                    {"QuestionID": 1, "Title": "为什么有人选择裸辞？", "Url": "https://www.zhihu.com/question/1"},
                    {"question_id": 2, "title": " 为什么有人选择裸辞？ ", "url": "https://www.zhihu.com/question/2"},
                    {"title": "裸辞之后的生活是什么样？", "url": "https://www.zhihu.com/question/3"},
                ]
            }
        })
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["question_id"], "1")
        self.assertEqual(result[0]["title"], "为什么有人选择裸辞？")

    def test_question_discovery_uses_official_cli_and_returns_real_question_refs(self):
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

        with mock.patch.object(MODULE, "search_cli_path", lambda: "zhihu-cli.exe"), \
             mock.patch.object(MODULE.subprocess, "run", fake_run):
            result = MODULE.run_zhihu_question_discovery("裸辞 真实经历", count=5)

        self.assertEqual(seen["args"][:3], ["zhihu-cli.exe", "question", "recommend"])
        self.assertIn("--query", seen["args"])
        self.assertIn("裸辞 真实经历", seen["args"])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["questions"][0]["question_id"], "123")
        self.assertTrue(result["questions"][0]["url"].endswith("/123"))

    def test_query_expansion_uses_mother_question_title_as_search_anchor(self):
        queries, lanes = MODULE.expand_queries_with_mother_questions(
            ["职业转型 亲身经历"],
            [{
                "title": "工作多年后转行是什么体验？",
                "url": "https://www.zhihu.com/question/9",
            }],
            max_queries=8,
        )
        self.assertEqual(queries[0], "职业转型 亲身经历")
        self.assertTrue(any("工作多年后转行是什么体验？" in item for item in queries))
        self.assertTrue(any(lane["lane_type"] == "mother_question_anchor" for lane in lanes))
        self.assertTrue(all(len(item) > 8 for item in queries))

    def test_search_pipeline_expands_mother_question_then_calls_real_search(self):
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

        with mock.patch.object(MODULE, "run_zhihu_question_discovery", fake_discovery), \
             mock.patch.object(MODULE, "run_zhihu_search", fake_search):
            result = MODULE.run_zhihu_search_pipeline(
                ["职业转型 亲身经历", "工作五年后辞职", "第一次转行"],
                count=4,
            )

        self.assertEqual(seen["discovery_count"], 5)
        self.assertIn("工作多年后转行是什么体验？ 真实经历 亲身经历 后来怎么样", seen["queries"])
        self.assertFalse(result["degraded"])
        self.assertEqual(result["mother_questions"][0]["question_id"], "9")
        self.assertEqual(result["retrieval_pipeline"], [
            "table1_preference_queries",
            "official_question_recommend",
            "mother_question_title_anchors",
            "multi_query_zhihu_search",
            "candidate_deduplication",
        ])

    def test_search_pipeline_falls_back_to_table1_queries_if_discovery_unavailable(self):
        seen = {}

        def fake_search(queries, count):
            seen["queries"] = list(queries)
            return {
                "queries": list(queries),
                "count_per_query": count,
                "candidate_count": 0,
                "candidates": [],
            }

        with mock.patch.object(
            MODULE,
            "run_zhihu_question_discovery",
            lambda query, count=5: {
                "status": "unavailable",
                "error_code": "AUTH_REQUIRED",
                "error": "Access Secret not configured",
                "questions": [],
            },
        ), mock.patch.object(MODULE, "run_zhihu_search", fake_search):
            result = MODULE.run_zhihu_search_pipeline(["爱情 真实经历"], count=3)

        self.assertEqual(seen["queries"], ["爱情 真实经历"])
        self.assertTrue(result["degraded"])
        self.assertEqual(result["mother_question_discovery"]["error_code"], "AUTH_REQUIRED")

    def test_search_pipeline_falls_back_to_initial_queries_when_recommend_times_out(self):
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

        with mock.patch.object(MODULE, "run_zhihu_question_discovery", timeout_discovery), \
             mock.patch.object(MODULE, "run_zhihu_search", fake_search):
            result = MODULE.run_zhihu_search_pipeline(["爱情 真实经历"], count=3)

        self.assertEqual(seen["queries"], ["爱情 真实经历"])
        self.assertTrue(result["degraded"])
        self.assertEqual(result["mother_question_discovery"]["error_code"], "QUESTION_DISCOVERY_TIMEOUT")
        self.assertEqual(result["mother_questions"], [])

    def test_cli_path_prefers_explicit_env(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            exe = Path(tmp_dir) / "zhihu-cli.exe"
            exe.write_text("", encoding="utf-8")
            with mock.patch.dict(os.environ, {"ZHIHU_CLI": str(exe), "ZHIHU_CLI_PATH": ""}):
                self.assertEqual(MODULE.search_cli_path(), str(exe))

    def test_cli_path_falls_back_to_kanshan_workbench(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            exe = tmp_path / ".box-agent-kanshan" / "cli" / "zhihu" / "current" / "zhihu-cli.exe"
            exe.parent.mkdir(parents=True)
            exe.write_text("", encoding="utf-8")

            env_override = {k: v for k, v in os.environ.items() if k not in ("ZHIHU_CLI", "ZHIHU_CLI_PATH", "LOCALAPPDATA")}
            with mock.patch.dict(os.environ, env_override, clear=True), \
                 mock.patch.object(MODULE.shutil, "which", lambda *args, **kwargs: None), \
                 mock.patch.object(MODULE.Path, "home", classmethod(lambda cls: tmp_path)):
                self.assertEqual(MODULE.search_cli_path(), str(exe))


if __name__ == "__main__":
    unittest.main()
