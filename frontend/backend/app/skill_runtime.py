from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


class SkillCommandError(RuntimeError):
    def __init__(self, message: str, execution: dict[str, Any], error_payload: dict[str, Any] | None = None):
        super().__init__(message)
        self.execution = execution
        self.error_payload = error_payload or {}


class SkillRuntime:
    """Server-side runner for the installed Story Weaver Python Skill."""

    def __init__(
        self,
        skill_root: str | Path | None = None,
        catalog_path: str | Path | None = None,
        data_dir: str | Path | None = None,
        python_executable: str | None = None,
    ):
        project_root = Path(__file__).resolve().parents[4]
        self.skill_root = Path(
            skill_root or os.environ.get("STORY_WEAVER_SKILL_ROOT") or project_root / "skills" / "story-weaver"
        ).resolve()
        self.script_path = self.skill_root / "scripts" / "story_weaver.py"
        self.catalog_path = Path(
            catalog_path or os.environ.get("STORY_WEAVER_APPROVED_CATALOG") or self.skill_root / "data" / "approved_catalog.json"
        ).resolve()
        self.data_dir = Path(
            data_dir or os.environ.get("STORY_WEAVER_DATA_DIR") or Path(__file__).resolve().parents[1] / "data"
        ).resolve()
        self.temp_dir = self.data_dir / "tmp"
        self.audit_path = Path(os.environ.get("STORY_WEAVER_AUDIT_LOG") or Path(__file__).resolve().parents[1] / "logs" / "story-weaver-api.jsonl").resolve()
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self._audit_lock = threading.Lock()
        self.python_executable = python_executable or os.environ.get("STORY_WEAVER_PYTHON") or sys.executable
        self.startup_cards: dict[str, Any] | None = None
        self.startup_execution: dict[str, Any] | None = None

        if not self.script_path.is_file():
            raise FileNotFoundError(f"找不到 Story Weaver Skill 脚本：{self.script_path}")
        if not self.catalog_path.is_file():
            raise FileNotFoundError(f"找不到正式 approved_catalog.json：{self.catalog_path}")

    def read_catalog(self) -> dict[str, Any]:
        with self.catalog_path.open("r", encoding="utf-8-sig") as stream:
            data = json.load(stream)
        if not isinstance(data, dict):
            raise ValueError("approved_catalog.json 根节点必须是 JSON 对象")
        data.setdefault("sources", [])
        data.setdefault("fragments", [])
        return data

    @contextmanager
    def temp_json(self, payload: Any) -> Iterator[Path]:
        fd, filename = tempfile.mkstemp(prefix="sw-", suffix=".json", dir=self.temp_dir)
        path = Path(filename)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            yield path
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _audit(self, event: str, execution: dict[str, Any]) -> None:
        record = {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "event": event,
            "engine": execution.get("engine", "story-weaver-python-skill"),
            "call_id": execution.get("call_id"),
            "command": execution.get("command"),
            "script_path": execution.get("script_path"),
            "exit_code": execution.get("exit_code"),
            "duration_ms": execution.get("duration_ms"),
            "timed_out": execution.get("timed_out", False),
        }
        with self._audit_lock:
            with self.audit_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + chr(10))

    def invoke(self, command: str, args: list[str] | None = None, timeout_seconds: int = 45) -> tuple[Any, dict[str, Any]]:
        argv = [self.python_executable, "-X", "utf8", str(self.script_path), command, *(args or [])]
        started = time.perf_counter()
        call_id = "sw-" + uuid.uuid4().hex
        try:
            proc = subprocess.run(
                argv,
                cwd=str(self.skill_root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            execution = {
                "engine": "story-weaver-python-skill",
                "call_id": call_id,
                "command": command,
                "script_path": str(self.script_path),
                "exit_code": None,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                "timed_out": True,
            }
            self._audit("skill_call_timeout", execution)
            raise SkillCommandError("Story Weaver Skill 执行超时。", execution) from exc

        execution = {
            "engine": "story-weaver-python-skill",
            "call_id": call_id,
            "command": command,
            "script_path": str(self.script_path),
            "exit_code": proc.returncode,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "timed_out": False,
        }
        self._audit("skill_call_completed" if proc.returncode == 0 else "skill_call_failed", execution)
        if proc.returncode != 0:
            try:
                error_payload = json.loads(proc.stderr.strip().splitlines()[-1])
            except (json.JSONDecodeError, IndexError):
                error_payload = {"error": proc.stderr.strip() or proc.stdout.strip()}
            message = str(error_payload.get("error") or error_payload.get("message") or "Story Weaver Skill 执行失败。")
            raise SkillCommandError(message, execution, error_payload)

        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise SkillCommandError(
                "Story Weaver Skill 返回了非 JSON 内容，已拒绝将其当作有效结果。",
                execution,
                {"stdout": proc.stdout[-2000:], "stderr": proc.stderr[-2000:]},
            ) from exc
        return payload, execution

    def startup(self) -> tuple[dict[str, Any], dict[str, Any]]:
        # Required startup gate: load the official catalog and run the Skill's cards command.
        self.read_catalog()
        cards, execution = self.invoke("cards", ["--catalog", str(self.catalog_path)])
        self.startup_cards = cards
        self.startup_execution = execution
        return cards, execution

    def cards(self) -> tuple[dict[str, Any], dict[str, Any]]:
        return self.invoke("cards", ["--catalog", str(self.catalog_path)])

    def validate_answers(self, answers: dict[str, Any], strict_catalog: bool) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.temp_json(answers) as input_path:
            args = ["--input", str(input_path), "--answers"]
            if strict_catalog:
                args.extend(["--catalog", str(self.catalog_path)])
            return self.invoke("intent", args)

    def validate_intent(self, intent: dict[str, Any], strict_catalog: bool) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.temp_json(intent) as input_path:
            args = ["--input", str(input_path)]
            if strict_catalog:
                args.extend(["--catalog", str(self.catalog_path)])
            return self.invoke("intent", args)

    def build_tree(
        self,
        intent: dict[str, Any],
        start_fragment_id: str,
        run_id: str,
        max_depth: int,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        catalog = self.read_catalog()
        # Give each run its own ID without changing the official approved catalog.
        catalog["run_id"] = run_id
        with self.temp_json(catalog) as catalog_path, self.temp_json(intent) as intent_path:
            payload, execution = self.invoke(
                "build-tree",
                [
                    "--catalog", str(catalog_path),
                    "--intent", str(intent_path),
                    "--start", start_fragment_id,
                    "--mode", "production",
                    "--max-depth", str(max_depth),
                    "--inline",
                ],
                timeout_seconds=60,
            )
        tree = payload.get("tree")
        if not isinstance(tree, dict):
            raise SkillCommandError("Story Weaver Skill 未返回 branch-tree。", execution)
        return tree, execution

    def mutate_tree(self, command: str, tree: dict[str, Any], extra_args: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.temp_json(tree) as tree_path:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".json", prefix="sw-result-", dir=self.temp_dir, delete=False
            ) as output_stream:
                output_path = Path(output_stream.name)
            try:
                _, execution = self.invoke(
                    command,
                    ["--tree", str(tree_path), *extra_args, "--output", str(output_path)],
                    timeout_seconds=45,
                )
                with output_path.open("r", encoding="utf-8") as stream:
                    updated = json.load(stream)
                return updated, execution
            finally:
                output_path.unlink(missing_ok=True)

    def opening_action(self, action: str, candidate_ids: list[str], selected_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.temp_json(candidate_ids) as candidates_path:
            return self.invoke("opening-action", ["--action", action, "--candidates", str(candidates_path), "--selected", selected_id])

    def resume(self, tree: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.temp_json(tree) as tree_path:
            return self.invoke("resume", ["--tree", str(tree_path)])

    def playthrough_report(self, tree: dict[str, Any], playthrough_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.temp_json(tree) as tree_path:
            return self.invoke("playthrough-report", ["--tree", str(tree_path), "--playthrough-id", playthrough_id])

    def search_materials(self, intent: dict[str, Any], count: int = 10) -> tuple[dict[str, Any], dict[str, Any]]:
        if not 1 <= count <= 10:
            raise ValueError("知乎候选检索数量必须为 1—10。")
        with self.temp_json(intent) as intent_path:
            fd, filename = tempfile.mkstemp(prefix="sw-search-", suffix=".json", dir=self.temp_dir)
            os.close(fd)
            output_path = Path(filename)
            try:
                _, execution = self.invoke(
                    "search",
                    ["--intent", str(intent_path), "--count", str(count), "--output", str(output_path)],
                    timeout_seconds=120,
                )
                with output_path.open("r", encoding="utf-8") as stream:
                    result = json.load(stream)
                if not isinstance(result, dict) or not isinstance(result.get("candidates"), list):
                    raise SkillCommandError("知乎检索 Skill 未返回有效候选列表。", execution)
                return result, execution
            finally:
                output_path.unlink(missing_ok=True)

    def demo_route(self) -> tuple[dict[str, Any], dict[str, Any]]:
        return self.invoke("demo-route", [], timeout_seconds=60)
