from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .service import ServiceError, StoryWeaverService


@dataclass
class ToolCallRecord:
    call_id: str
    namespace: str | None
    tool: str
    arguments: dict[str, Any]
    started_at: float
    finished_at: float | None = None
    status: str = "in_progress"
    result: Any = None
    error: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "namespace": self.namespace,
            "tool": self.tool,
            "arguments": self.arguments,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": (
                round((self.finished_at - self.started_at) * 1000, 2)
                if self.finished_at is not None
                else None
            ),
            "status": self.status,
            "result": self.result,
            "error": self.error,
        }


@dataclass(frozen=True)
class RegisteredTool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], Any]


class StoryWeaverToolRouter:
    namespace = "story_weaver"

    def __init__(self, service: StoryWeaverService, log_dir: Path):
        self.service = service
        self.log_dir = log_dir
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.records: list[ToolCallRecord] = []
        self._tools = self._build_tools()

    def _build_tools(self) -> dict[str, RegisteredTool]:
        intent_property = {
            "type": "object",
            "description": "Story Weaver V4.2 结构化故事意图，由一次自然语言输入提取并通过三表校验。",
        }
        return {
            "validate_three_tables": RegisteredTool(
                "validate_three_tables",
                "执行 Story Weaver 动态 Skill 的三张表结构校验，拒绝玩家现实身份档案，校验来源事实和状态因果字段。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["three_tables"],
                    "properties": {"three_tables": {"type": "object"}},
                },
                lambda a: self.service.runtime.validate_three_tables(a["three_tables"])[0],
            ),
            "build_search_plan": RegisteredTool(
                "build_search_plan",
                "根据表一生成 1—3 条初始 SearchPlan 查询词，供 V4.2 知乎母问题发现与多查询检索流程使用。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["three_tables"],
                    "properties": {"three_tables": {"type": "object"}},
                },
                lambda a: self.service.runtime.build_search_plan(a["three_tables"])[0],
            ),
            "check_candidate_consistency": RegisteredTool(
                "check_candidate_consistency",
                "接收上游 candidate_posts，按帖子和事件片段逐项执行三表筛选、连续性判断、排序及合格池内抽样。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["three_tables", "candidate"],
                    "properties": {
                        "three_tables": {"type": "object"},
                        "candidate": {"type": "object"},
                    },
                },
                lambda a: self.service.runtime.check_candidate_consistency(
                    a["three_tables"], a["candidate"]
                )[0],
            ),
            "search_zhihu_by_plan": RegisteredTool(
                "search_zhihu_by_plan",
                "执行 Story Weaver V4.2 正式知乎检索：初始查询、母问题推荐、最多 8 条查询扩展、搜索去重和降级状态记录。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["search_plan"],
                    "properties": {
                        "search_plan": {"type": "object"},
                        "count": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                },
                lambda a: self.service.search_search_plan(
                    a["search_plan"], int(a.get("count", 8))
                ),
            ),
            "get_intent_cards": RegisteredTool(
                "get_intent_cards",
                "旧版固定问答卡接口，仅供兼容；V4.2 引导入口不调用。",
                {"type": "object", "additionalProperties": False, "properties": {}},
                lambda _: self.service.intent_cards_response(),
            ),
            "validate_intent": RegisteredTool(
                "validate_intent",
                "旧版固定问卷 Intent 校验，仅供兼容；V4.2 引导入口不调用。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["intent"],
                    "properties": {"intent": intent_property},
                },
                lambda a: self._validate_intent(a["intent"]),
            ),
            "search_story_materials": RegisteredTool(
                "search_story_materials",
                "旧版本地候选检索入口，仅供兼容；V4.2 候选处理由上游提供候选列表。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["intent"],
                    "properties": {
                        "intent": intent_property,
                        "count": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 10,
                            "default": 5,
                        },
                    },
                },
                lambda a: self.service.search_materials(
                    a["intent"], int(a.get("count", 5))
                ),
            ),
            "build_story_openings": RegisteredTool(
                "build_story_openings",
                "基于 approved catalog 执行真实开场构建、人物/事件一致性检查和分支树规划。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["intent"],
                    "properties": {
                        "intent": intent_property,
                        "run_id": {"type": ["string", "null"]},
                    },
                },
                lambda a: self.service.search_openings(
                    a["intent"], a.get("run_id")
                ),
            ),
            "start_story": RegisteredTool(
                "start_story",
                "使用 Story Weaver 实际返回且通过正式素材门禁的 opening_id 创建故事局，确认开场并生成完整 BranchTree、Story Bible 与一致性账本。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["intent", "opening_id"],
                    "properties": {
                        "intent": intent_property,
                        "opening_id": {"type": "string"},
                    },
                },
                lambda a: self._start_story(a["intent"], a["opening_id"]),
            ),
            "get_story_state": RegisteredTool(
                "get_story_state",
                "读取整局 Story Bible、当前节点、已选路径和未选分支。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["run_id"],
                    "properties": {"run_id": {"type": "string"}},
                },
                lambda a: {"run": self.service.get_run(a["run_id"])},
            ),
            "advance_story": RegisteredTool(
                "advance_story",
                "执行真实 Story Weaver 分支推进；只能提交当前节点已有预设 choice_id。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["run_id", "node_id", "choice_id"],
                    "properties": {
                        "run_id": {"type": "string"},
                        "node_id": {"type": "string"},
                        "choice_id": {"type": "string"},
                    },
                },
                lambda a: self._advance_story(
                    a["run_id"], a["node_id"], a["choice_id"]
                ),
            ),
            "get_branch_tree": RegisteredTool(
                "get_branch_tree",
                "读取完整 BranchTree，包括已走路径和未选择节点。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["run_id"],
                    "properties": {"run_id": {"type": "string"}},
                },
                lambda a: {"branch_tree": self.service.get_branch_tree(a["run_id"])},
            ),
            "resume_story": RegisteredTool(
                "resume_story",
                "按保存的 Story Bible 和未选择分支恢复一局。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["run_id"],
                    "properties": {"run_id": {"type": "string"}},
                },
                lambda a: self._resume_story(a["run_id"]),
            ),
            "get_playthrough_report": RegisteredTool(
                "get_playthrough_report",
                "读取指定周目的真实 Story Weaver 报告。",
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["run_id", "playthrough_id"],
                    "properties": {
                        "run_id": {"type": "string"},
                        "playthrough_id": {"type": "string"},
                    },
                },
                lambda a: self.service.report(
                    a["run_id"], a["playthrough_id"]
                )[0],
            ),
        }

    def _start_story(self, intent: dict[str, Any], opening_id: str) -> dict[str, Any]:
        run, create_executions = self.service.create_run(intent)
        run_id = run["run_id"]
        run, candidates_execution = self.service.set_opening_candidates(
            run_id, [{"opening_id": opening_id}]
        )
        run, confirm_executions = self.service.confirm_opening(run_id, opening_id)
        return {
            "run": run,
            "skill_executions": [
                *create_executions,
                candidates_execution,
                *confirm_executions,
            ],
        }

    def _validate_intent(self, intent: dict[str, Any]) -> dict[str, Any]:
        normalized, executions = self.service.validate_intent(intent)
        return {"intent": normalized, "skill_executions": executions}

    def _advance_story(
        self, run_id: str, node_id: str, choice_id: str
    ) -> dict[str, Any]:
        node, execution = self.service.choose(run_id, node_id, choice_id)
        return {"node": node, "skill_execution": execution}

    def _resume_story(self, run_id: str) -> dict[str, Any]:
        run, resume_result = self.service.resume(run_id)
        return {"run": run, **resume_result}

    def definitions(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "namespace",
                "name": self.namespace,
                "description": "人生岔路口的 Story Weaver 真实 Python 工具；结果来自后端 Skill 执行。",
                "tools": [
                    {
                        "type": "function",
                        "name": tool.name,
                        "description": tool.description,
                        "inputSchema": tool.input_schema,
                    }
                    for tool in self._tools.values()
                ],
            }
        ]

    def invoke(
        self,
        call_id: str,
        tool: str,
        arguments: dict[str, Any] | None,
        namespace: str | None = None,
    ) -> tuple[dict[str, Any], ToolCallRecord]:
        record = ToolCallRecord(
            call_id=call_id,
            namespace=namespace,
            tool=tool,
            arguments=arguments or {},
            started_at=time.time(),
        )
        self.records.append(record)
        try:
            if namespace not in (None, self.namespace):
                raise ValueError(f"unknown tool namespace: {namespace}")
            registered = self._tools.get(tool)
            if registered is None:
                raise ValueError(f"unknown Story Weaver tool: {tool}")
            result = registered.handler(record.arguments)
            record.result = result
            record.status = "completed"
            payload = {"ok": True, "tool": tool, "result": result}
        except ServiceError as exc:
            record.status = "failed"
            record.error = {
                "error_code": exc.error_code,
                "message": str(exc),
                "status_code": exc.status_code,
                "skill_execution": exc.skill_execution,
                **exc.extra,
            }
            payload = {"ok": False, "tool": tool, "error": record.error}
        except Exception as exc:
            record.status = "failed"
            record.error = {"error_type": type(exc).__name__, "message": str(exc)}
            payload = {"ok": False, "tool": tool, "error": record.error}
        finally:
            record.finished_at = time.time()
            self._write_record(record)
        return payload, record

    def _write_record(self, record: ToolCallRecord) -> None:
        path = self.log_dir / f"{time.strftime('%Y%m%d')}.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record.as_dict(), ensure_ascii=False) + "\n")
