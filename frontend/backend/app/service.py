from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .skill_runtime import SkillCommandError, SkillRuntime
from .store import JsonRunStore


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def answers_to_skill_payload(answers: dict[str, Any]) -> dict[str, Any]:
    """Translate the existing React IntentAnswers shape into the Skill card payload."""
    if {"topic", "duration", "genre"}.issubset(answers):
        return answers

    topic_ids = ["random"] if answers.get("random") else list(answers.get("topicTags") or [])
    genre_ids = (
        ["unlimited"]
        if answers.get("unlimitedGenre")
        else [value for value in [answers.get("primaryGenre"), answers.get("secondaryGenre")] if value]
    )
    restrictions: dict[str, Any] = {}
    if not answers.get("q4Skipped", False):
        restrictions = {
            "gender": answers.get("genderPreference", "no_preference"),
            "include_character_tags": list(answers.get("requiredCharacterTags") or []),
            "exclude_character_tags": list(answers.get("excludedCharacterTags") or []),
            "include_event_tags": list(answers.get("requiredEventTags") or []),
            "exclude_event_tags": list(answers.get("excludedEventTags") or []),
        }
    return {
        "topic": {"selected_option_ids": topic_ids},
        "duration": {"selected_option_ids": [answers.get("durationTier", "standard")]},
        "genre": {"selected_option_ids": genre_ids},
        "restrictions": restrictions,
    }


class ServiceError(RuntimeError):
    def __init__(
        self,
        status_code: int,
        error_code: str,
        message: str,
        skill_execution: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.skill_execution = skill_execution
        self.extra = extra or {}


class StoryWeaverService:
    def __init__(self, runtime: SkillRuntime, store: JsonRunStore):
        self.runtime = runtime
        self.store = store

    def _cards(self) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            return self.runtime.cards()
        except SkillCommandError as exc:
            raise ServiceError(500, "SKILL_CARDS_FAILED", str(exc), exc.execution) from exc

    def _strict_catalog_available(self, cards: dict[str, Any]) -> bool:
        return bool(cards.get("playable_opening_available"))

    def catalog_response(self) -> dict[str, Any]:
        cards, execution = self._cards()
        card_map = {card.get("card_id"): card for card in cards.get("cards", [])}
        def options(card_id: str) -> list[dict[str, Any]]:
            return copy.deepcopy(card_map.get(card_id, {}).get("options", []))
        restrictions = card_map.get("restrictions", {}).get("sections", [])
        section_map = {item.get("id"): item for item in restrictions}
        def section_options(section_id: str) -> list[dict[str, Any]]:
            return copy.deepcopy(section_map.get(section_id, {}).get("options", []))
        return {
            "schema_version": "story-weaver.catalog.v1",
            "mode": "api",
            "synthetic_test": False,
            "playable_opening_available": bool(cards.get("playable_opening_available")),
            "notice": cards.get("notice") or "当前暂无已授权审核的可玩素材。",
            "topics": options("topic"),
            "genres": options("genre"),
            "characters": section_options("include_character_tags"),
            "events": section_options("include_event_tags"),
            "skill_execution": execution,
        }

    def search_materials(self, intent: dict[str, Any], count: int = 10) -> dict[str, Any]:
        if not 1 <= count <= 10:
            raise ServiceError(422, "INVALID_SEARCH_COUNT", "知乎候选检索数量必须为 1—10。")
        normalized, validation_executions = self.validate_intent(intent)
        try:
            result, execution = self.runtime.search_materials(normalized, count)
        except SkillCommandError as exc:
            raise ServiceError(
                503,
                "ZHIHU_SEARCH_UNAVAILABLE",
                f"知乎候选检索暂不可用：{exc}",
                exc.execution,
                {"candidate_gate": "search results remain pending and cannot be played"},
            ) from exc

        search_id = "search-" + uuid.uuid4().hex
        candidate_record = {
            "search_id": search_id,
            "created_at": now(),
            "intent": normalized,
            "queries": result.get("queries", []),
            "candidates": result.get("candidates", []),
            "notice": result.get("notice"),
        }
        candidate_dir = self.runtime.data_dir / "material_searches"
        candidate_dir.mkdir(parents=True, exist_ok=True)
        (candidate_dir / f"{search_id}.json").write_text(
            json.dumps(candidate_record, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return {
            "search_id": search_id,
            "queries": result.get("queries", []),
            "count_per_query": result.get("count_per_query", count),
            "candidate_count": result.get("candidate_count", len(result.get("candidates", []))),
            "candidates": result.get("candidates", []),
            "notice": "这些是知乎检索候选，仍需读取完整原文、核验来源、取得作者授权并完成内容与隐私审核；不会进入正式可玩素材库。",
            "candidate_queue_path": str(candidate_dir / f"{search_id}.json"),
            "skill_executions": [*validation_executions, execution],
            "skill_execution": execution,
        }

    def search_search_plan(self, search_plan: dict[str, Any], count: int = 8) -> dict[str, Any]:
        if not isinstance(search_plan, dict) or search_plan.get("schema_version") != "life-crossroads.search-plan.v1":
            raise ServiceError(422, "INVALID_SEARCH_PLAN", "SearchPlan 结构无效。")
        queries = search_plan.get("queries")
        if not isinstance(queries, list) or not 1 <= len(queries) <= 3:
            raise ServiceError(422, "INVALID_SEARCH_PLAN", "SearchPlan 必须包含 1—3 条检索词。")
        try:
            result, execution = self.runtime.search_queries(queries, count)
        except SkillCommandError as exc:
            raise ServiceError(
                503,
                "ZHIHU_SEARCH_UNAVAILABLE",
                f"知乎候选检索暂不可用：{exc}",
                exc.execution,
                {"candidate_gate": "search results remain candidates and cannot be played"},
            ) from exc

        search_id = "search-" + uuid.uuid4().hex
        candidate_record = {
            "search_id": search_id,
            "created_at": now(),
            "search_plan": search_plan,
            "queries": result.get("queries", queries),
            "initial_queries": result.get("initial_queries", queries),
            "mother_question_discovery": result.get("mother_question_discovery"),
            "mother_questions": result.get("mother_questions", []),
            "query_lanes": result.get("query_lanes", []),
            "degraded": bool(result.get("degraded", False)),
            "retrieval_pipeline": result.get("retrieval_pipeline", []),
            "candidates": result.get("candidates", []),
            "notice": result.get("notice"),
        }
        candidate_dir = self.runtime.data_dir / "material_searches"
        candidate_dir.mkdir(parents=True, exist_ok=True)
        candidate_path = candidate_dir / f"{search_id}.json"
        candidate_path.write_text(
            json.dumps(candidate_record, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return {
            "search_id": search_id,
            "queries": result.get("queries", queries),
            "initial_queries": result.get("initial_queries", queries),
            "mother_question_discovery": result.get("mother_question_discovery"),
            "mother_questions": result.get("mother_questions", []),
            "query_lanes": result.get("query_lanes", []),
            "degraded": bool(result.get("degraded", False)),
            "retrieval_pipeline": result.get("retrieval_pipeline", []),
            "candidate_count": result.get("candidate_count", len(result.get("candidates", []))),
            "candidates": result.get("candidates", []),
            "candidate_queue_path": str(candidate_path),
            "notice": "这些是知乎检索候选，不是正式可玩素材。必须读取完整原文、核验来源、取得作者授权并完成内容与隐私审核。",
            "skill_execution": execution,
        }

    def intent_cards_response(self) -> dict[str, Any]:
        cards, execution = self._cards()
        return {**cards, "mode": "api", "skill_execution": execution}

    def validate_answers(self, answers: dict[str, Any]) -> dict[str, Any]:
        cards, cards_execution = self._cards()
        skill_answers = answers_to_skill_payload(answers)
        strict = self._strict_catalog_available(cards)
        try:
            result, execution = self.runtime.validate_answers(skill_answers, strict_catalog=strict)
        except SkillCommandError as exc:
            raise ServiceError(422, "INTENT_INVALID", str(exc), exc.execution, {"playable_opening_available": strict}) from exc
        return {
            **result,
            "playable_opening_available": strict,
            "validation_scope": "approved_catalog" if strict else "schema_and_taxonomy_only",
            "notice": None if strict else "Intent 结构已由 Story Weaver 校验；当前没有可用授权素材，不能开始真实故事。",
            "skill_executions": [cards_execution, execution],
            "skill_execution": execution,
        }

    def validate_intent(self, intent: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        cards, cards_execution = self._cards()
        strict = self._strict_catalog_available(cards)
        try:
            result, execution = self.runtime.validate_intent(intent, strict_catalog=strict)
        except SkillCommandError as exc:
            raise ServiceError(422, "INTENT_INVALID", str(exc), exc.execution) from exc
        return result["intent"], [cards_execution, execution]

    def search_openings(self, intent: dict[str, Any], run_id: str | None = None) -> dict[str, Any]:
        cards, cards_execution = self._cards()
        if not self._strict_catalog_available(cards):
            return {
                "candidates": [],
                "playable_opening_available": False,
                "notice": "当前暂无已授权审核的可玩素材；正式 approved_catalog.json 中没有满足门禁的可玩开场。",
                "skill_executions": [cards_execution],
                "skill_execution": cards_execution,
            }

        normalized, executions = self.validate_intent(intent)
        catalog = self.runtime.read_catalog()
        run_id = run_id or ("candidate-" + uuid.uuid4().hex[:12])
        max_depth = int(normalized.get("target_decisions", [3, 5])[1])
        source_map = {item.get("source_id"): item for item in catalog.get("sources", [])}
        candidates: list[dict[str, Any]] = []
        build_executions: list[dict[str, Any]] = []

        for fragment in catalog.get("fragments", []):
            if fragment.get("opening_allowed") is not True:
                continue
            fragment_id = fragment.get("fragment_id")
            if not fragment_id:
                continue
            try:
                tree, build_execution = self.runtime.build_tree(normalized, fragment_id, run_id, max_depth)
            except SkillCommandError:
                continue
            build_executions.append(build_execution)
            root_node = tree.get("nodes", {}).get(tree.get("root_node_id"), {})
            if len(root_node.get("choices", [])) < 2:
                continue
            source = source_map.get(fragment.get("source_id"), {})
            source_ref = self._source_ref(source, fragment)
            candidates.append({
                "opening_id": fragment_id,
                "title": fragment.get("title") or fragment.get("event_summary") or "故事开场",
                "subtitle": fragment.get("subtitle") or fragment.get("event_summary") or "",
                "root_node_id": tree["root_node_id"],
                "opening_text": fragment.get("narrative_text", ""),
                "topic_tags": list(fragment.get("topic_tags", [])),
                "genre_tags": list(fragment.get("genre_tags", [])),
                "source_ref": source_ref,
            })
            if len(candidates) >= 8:
                break

        all_executions = [cards_execution, *executions, *build_executions]
        return {
            "candidates": candidates,
            "playable_opening_available": bool(candidates),
            "notice": None if candidates else "当前限定下没有能够通过 Story Weaver 来源门禁、一致性检查并形成真实分支的开场。",
            "skill_executions": all_executions,
            "skill_execution": all_executions[-1],
        }

    def _source_ref(self, source: dict[str, Any], fragment: dict[str, Any]) -> dict[str, Any]:
        return {
            "source_id": source.get("source_id") or fragment.get("source_id") or "",
            "source_type": source.get("source_type") or "zhihu",
            "content_id": source.get("content_id"),
            "title": source.get("title") or fragment.get("title"),
            "author_name": source.get("author_name"),
            "url": source.get("url"),
            "excerpt": fragment.get("narrative_text", "")[:220],
            "evidence_anchor": copy.deepcopy(fragment.get("evidence_anchor")),
            "source_fact_ids": list(fragment.get("source_fact_ids", [])),
            "test_only": False,
            "full_text_status": source.get("full_text_status"),
            "source_verified": source.get("source_verified"),
            "author_permission_status": source.get("author_permission_status"),
            "authorization_evidence_ref": source.get("authorization_evidence_ref"),
            "human_review_status": source.get("human_review_status"),
            "human_review_record_id": source.get("human_review_record_id"),
            "privacy_review_status": source.get("privacy_review_status"),
            "privacy_review_record_id": source.get("privacy_review_record_id"),
            "publish_status": source.get("publish_status"),
            "withdrawn": source.get("withdrawn", False),
        }

    def _normalize_node(self, node: dict[str, Any], catalog: dict[str, Any], mode: str) -> dict[str, Any]:
        result = copy.deepcopy(node)
        fragments = {item.get("fragment_id"): item for item in catalog.get("fragments", [])}
        sources = {item.get("source_id"): item for item in catalog.get("sources", [])}
        fragment = fragments.get(node.get("fragment_id"), {})
        source = sources.get(node.get("source_id"), {})
        source_ref = node.get("source_ref", {})
        result["parent_node_ids"] = [node["parent_node_id"]] if node.get("parent_node_id") else []
        result["source_ref"] = self._source_ref(source, fragment) if source else {
            **copy.deepcopy(source_ref),
            "source_type": "synthetic_test" if mode == "test" else "zhihu",
            "test_only": mode == "test",
        }
        result["source_facts"] = copy.deepcopy(source_ref.get("source_facts", fragment.get("source_facts", [])))
        result["protagonist_facts"] = copy.deepcopy(node.get("state_delta", {}).get("new_facts", []))
        result["source_fact_ids"] = list(source_ref.get("source_fact_ids", fragment.get("source_fact_ids", [])))
        result["evidence_anchor"] = copy.deepcopy(source_ref.get("evidence_anchor", fragment.get("evidence_anchor")))
        result["adaptation"] = copy.deepcopy(source_ref.get("adaptation", fragment.get("adaptation", {})))
        result["requires"] = list(source_ref.get("requires", fragment.get("requires", [])))
        result["forbids"] = list(source_ref.get("forbids", fragment.get("forbids", [])))
        result["topic_tags"] = list(fragment.get("topic_tags", []))
        result["genre_tags"] = list(fragment.get("genre_tags", []))
        result["character_tags"] = list(fragment.get("character_tags", []))
        result["event_tags"] = list(fragment.get("event_tags", []))
        result["gender_dependency"] = bool(fragment.get("gender_dependency", False))
        result["required_gender"] = fragment.get("required_gender")
        result["test_only"] = mode == "test" or bool(fragment.get("test_only", False))
        return result

    def serialize_tree(self, tree: dict[str, Any]) -> dict[str, Any]:
        catalog = self.runtime.read_catalog()
        mode = tree.get("mode", "production")
        nodes = {node_id: self._normalize_node(node, catalog, mode) for node_id, node in tree.get("nodes", {}).items()}
        tier = tree.get("duration_tier", "standard")
        for node in nodes.values():
            for choice in node.get("choices", []):
                targets = list(choice.get("next_node_ids", []))
                choice["next_node_ids_by_tier"] = {
                    "quick": targets[0] if tier == "quick" and targets else "",
                    "standard": targets[0] if tier == "standard" and targets else "",
                    "deep": targets[0] if tier == "deep" and targets else "",
                }
        edges: list[dict[str, Any]] = []
        for node_id, node in nodes.items():
            for choice in node.get("choices", []):
                for target_id in choice.get("next_node_ids", []):
                    edges.append({
                        "from_node_id": node_id,
                        "choice_id": choice.get("id"),
                        "to_node_id": target_id,
                        "duration_tier": tier,
                    })
        result = copy.deepcopy(tree)
        result["nodes"] = nodes
        result["edges"] = edges
        result["active_playthrough_id"] = tree.get("active_playthrough_id")
        return result

    def serialize_run(self, run: dict[str, Any]) -> dict[str, Any]:
        result = copy.deepcopy(run)
        if isinstance(result.get("branch_tree"), dict):
            result["branch_tree"] = self.serialize_tree(result["branch_tree"])
        return result

    def create_run(self, intent: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        normalized, executions = self.validate_intent(intent)
        stamp = now()
        run_id = "run-" + uuid.uuid4().hex
        run = {
            "run_id": run_id,
            "title": "未命名岔路口",
            "created_at": stamp,
            "updated_at": stamp,
            "saved_at": stamp,
            "status": "intent",
            "mode": "api",
            "intent": normalized,
            "opening_candidates": [],
            "preview_opening_id": None,
            "selected_opening_id": None,
            "branch_tree": None,
            "current_node_id": None,
            "active_playthrough_id": None,
        }
        self.store.save(run)
        return self.serialize_run(run), executions

    def update_intent(self, run_id: str, intent: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        run = self._must_run(run_id)
        normalized, executions = self.validate_intent(intent)
        run.update({
            "intent": normalized,
            "status": "intent",
            "opening_candidates": [],
            "preview_opening_id": None,
            "selected_opening_id": None,
            "branch_tree": None,
            "current_node_id": None,
            "active_playthrough_id": None,
        })
        self._touch(run)
        self.store.save(run)
        return self.serialize_run(run), executions

    def set_opening_candidates(self, run_id: str, candidates: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
        run = self._must_run(run_id)
        search = self.search_openings(run["intent"], run_id)
        allowed = {item["opening_id"]: item for item in search["candidates"]}
        requested_ids = [item.get("opening_id") for item in candidates]
        if not requested_ids or any(item not in allowed for item in requested_ids):
            raise ServiceError(409, "OPENING_CANDIDATE_NOT_APPROVED", search.get("notice") or "开场候选已变化或不具备正式可玩资格。", search.get("skill_execution"))
        run["opening_candidates"] = [allowed[item] for item in requested_ids]
        run["preview_opening_id"] = requested_ids[0]
        run["status"] = "opening"
        self._touch(run)
        self.store.save(run)
        return self.serialize_run(run), search["skill_execution"]

    def set_preview_opening(self, run_id: str, opening_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        run = self._must_run(run_id)
        candidate_ids = [item["opening_id"] for item in run.get("opening_candidates", [])]
        previous_id = run.get("preview_opening_id")
        if not previous_id or opening_id not in candidate_ids:
            raise ServiceError(422, "OPENING_NOT_IN_CANDIDATES", "当前开场不属于服务端已筛选的候选列表。")
        try:
            result, execution = self.runtime.opening_action("replace", candidate_ids, previous_id)
        except SkillCommandError as exc:
            raise ServiceError(422, "OPENING_REPLACE_REJECTED", str(exc), exc.execution) from exc
        if opening_id not in result.get("alternative_opening_ids", []):
            raise ServiceError(422, "OPENING_REPLACE_REJECTED", "Skill 没有将该开场列为可替换候选。", execution)
        run["preview_opening_id"] = opening_id
        self._touch(run)
        self.store.save(run)
        return self.serialize_run(run), execution

    def confirm_opening(self, run_id: str, opening_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        run = self._must_run(run_id)
        cards, cards_execution = self._cards()
        if not self._strict_catalog_available(cards):
            raise ServiceError(409, "NO_PLAYABLE_OPENING", "当前暂无已授权审核的可玩素材，真实开局已阻止。", cards_execution, {"playable_opening_available": False, "notice": cards.get("notice")})
        candidate_ids = [item["opening_id"] for item in run.get("opening_candidates", [])]
        if opening_id not in candidate_ids:
            raise ServiceError(409, "OPENING_NOT_IN_CANDIDATES", "该开场不属于本次服务端筛选结果。", cards_execution)
        try:
            _, action_execution = self.runtime.opening_action("confirm", candidate_ids, opening_id)
            tree, tree_execution = self.runtime.build_tree(run["intent"], opening_id, run_id, int(run["intent"]["target_decisions"][1]))
        except SkillCommandError as exc:
            raise ServiceError(409, "OPENING_BUILD_REJECTED", str(exc), exc.execution) from exc
        run["branch_tree"] = tree
        run["selected_opening_id"] = opening_id
        run["preview_opening_id"] = opening_id
        run["current_node_id"] = tree["current_node_id"]
        run["active_playthrough_id"] = tree["active_playthrough_id"]
        candidate = next(item for item in run["opening_candidates"] if item["opening_id"] == opening_id)
        run["title"] = candidate["title"]
        run["status"] = "running"
        self._touch(run)
        self.store.save(run)
        return self.serialize_run(run), [cards_execution, action_execution, tree_execution]

    def _must_run(self, run_id: str) -> dict[str, Any]:
        run = self.store.get(run_id)
        if not run:
            raise ServiceError(404, "RUN_NOT_FOUND", "故事存档不存在。")
        return run

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self.serialize_run(self._must_run(run_id))

    def list_runs(self) -> list[dict[str, Any]]:
        return [self.serialize_run(run) for run in self.store.list()]

    def get_node(self, run_id: str, node_id: str) -> dict[str, Any]:
        run = self._must_run(run_id)
        tree = run.get("branch_tree")
        if not tree or node_id not in tree.get("nodes", {}):
            raise ServiceError(404, "NODE_NOT_FOUND", "当前故事中不存在该节点。")
        return self.serialize_tree(tree)["nodes"][node_id]

    def get_branch_tree(self, run_id: str) -> dict[str, Any]:
        run = self._must_run(run_id)
        tree = run.get("branch_tree")
        if not tree:
            raise ServiceError(409, "BRANCH_TREE_NOT_READY", "故事尚未确认开场，当前没有分支树。")
        return self.serialize_tree(tree)

    def choose(self, run_id: str, node_id: str, choice_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        run = self._must_run(run_id)
        tree = run.get("branch_tree")
        if not tree:
            raise ServiceError(409, "BRANCH_TREE_NOT_READY", "故事尚未确认开场。")
        if tree.get("current_node_id") != node_id:
            raise ServiceError(409, "STALE_CURRENT_NODE", "该节点已不是当前周目的活动节点，请恢复最新存档。")
        try:
            updated, execution = self.runtime.mutate_tree("choose", tree, ["--choice", choice_id, "--candidate-index", "0"])
        except SkillCommandError as exc:
            raise ServiceError(422, "CHOICE_REJECTED_BY_SKILL", str(exc), exc.execution) from exc
        run["branch_tree"] = updated
        run["current_node_id"] = updated["current_node_id"]
        run["active_playthrough_id"] = updated["active_playthrough_id"]
        active = next((item for item in updated["playthroughs"] if item["playthrough_id"] == updated["active_playthrough_id"]), {})
        run["status"] = "completed" if active.get("status") == "completed" else "running"
        self._touch(run)
        self.store.save(run)
        return self.get_node(run_id, run["current_node_id"]), execution

    def replay(self, run_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        run = self._must_run(run_id)
        tree = run.get("branch_tree")
        if not tree:
            raise ServiceError(409, "BRANCH_TREE_NOT_READY", "当前没有可重玩的分支树。")
        try:
            updated, execution = self.runtime.mutate_tree("replay", tree, [])
        except SkillCommandError as exc:
            raise ServiceError(422, "REPLAY_REJECTED_BY_SKILL", str(exc), exc.execution) from exc
        run["branch_tree"] = updated
        run["current_node_id"] = updated["current_node_id"]
        run["active_playthrough_id"] = updated["active_playthrough_id"]
        run["status"] = "running"
        self._touch(run)
        self.store.save(run)
        playthrough = next(item for item in updated["playthroughs"] if item["playthrough_id"] == updated["active_playthrough_id"])
        return playthrough, execution

    def resume(self, run_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        run = self._must_run(run_id)
        tree = run.get("branch_tree")
        if not tree:
            raise ServiceError(409, "BRANCH_TREE_NOT_READY", "当前没有可恢复的分支树。")
        try:
            resume_state, execution = self.runtime.resume(tree)
        except SkillCommandError as exc:
            raise ServiceError(409, "RESUME_REJECTED_BY_SKILL", str(exc), exc.execution) from exc
        return self.serialize_run(run), {"resume_state": resume_state, "skill_execution": execution}

    def report(self, run_id: str, playthrough_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        run = self._must_run(run_id)
        tree = run.get("branch_tree")
        if not tree:
            raise ServiceError(409, "BRANCH_TREE_NOT_READY", "当前没有结局或来源报告。")
        try:
            raw_report, execution = self.runtime.playthrough_report(tree, playthrough_id)
        except SkillCommandError as exc:
            raise ServiceError(422, "REPORT_REJECTED_BY_SKILL", str(exc), exc.execution) from exc

        serialized = self.serialize_tree(tree)
        path = list(raw_report.get("path", []))
        path_nodes = [serialized["nodes"][node_id] for node_id in path if node_id in serialized["nodes"]]
        playthrough = next(item for item in tree.get("playthroughs", []) if item["playthrough_id"] == playthrough_id)
        decisions = []
        for node in path_nodes[:-1]:
            choice_id = playthrough.get("choices", {}).get(node["node_id"])
            choice = next((item for item in node.get("choices", []) if item.get("id") == choice_id), None)
            if choice:
                decisions.append({"node_id": node["node_id"], "event_summary": node.get("event_summary", ""), "choice_id": choice_id, "choice_label": choice.get("label", "")})
        ending_node = next((node for node in reversed(path_nodes) if node.get("status") == "ending"), None)
        allowed_source_ids = {item.get("source_id") for item in raw_report.get("sources", [])}
        sources = []
        seen = set()
        for node in path_nodes:
            ref = node.get("source_ref", {})
            source_id = ref.get("source_id")
            if source_id and source_id in allowed_source_ids and source_id not in seen:
                seen.add(source_id)
                sources.append(ref)
        result = {
            "playthrough_id": playthrough_id,
            "path": path,
            "decisions": decisions,
            "ending_node": ending_node,
            "sources": sources,
            "summary": f"本周目经过 {len(path)} 个节点，完成 {len(decisions)} 次关键选择。",
            "skill_report": raw_report,
            "skill_execution": execution,
        }
        return result, execution

    def demo_route(self) -> tuple[dict[str, Any], dict[str, Any]]:
        result, execution = self.runtime.demo_route()
        if result.get("test_only") is not True:
            raise ServiceError(500, "DEMO_ROUTE_NOT_TEST_ONLY", "Skill demo-route 未标记 test_only，已拒绝返回。", execution)
        return {
            "mode": "synthetic_test",
            "test_only": True,
            "synthetic_test": True,
            "notice": result.get("notice"),
            "demo": result,
            "skill_execution": execution,
        }, execution

    def _touch(self, run: dict[str, Any]) -> None:
        stamp = now()
        run["updated_at"] = stamp
        run["saved_at"] = stamp
