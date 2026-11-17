from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


class JsonRunStore:
    """Durable run/tree snapshots for the missing orchestration layer.

    This is a small local session store, not a replacement for a separate repository C.
    """

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve() / "runs"
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, run_id: str) -> Path:
        if not run_id or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in run_id):
            raise ValueError("run_id 格式无效")
        return self.root / f"{run_id}.json"

    def get(self, run_id: str) -> dict[str, Any] | None:
        path = self._path(run_id)
        if not path.is_file():
            return None
        with path.open("r", encoding="utf-8") as stream:
            return json.load(stream)

    def save(self, run: dict[str, Any]) -> dict[str, Any]:
        run_id = str(run.get("run_id") or "")
        path = self._path(run_id)
        fd, temp_name = tempfile.mkstemp(prefix=run_id + "-", suffix=".tmp", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(run, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            os.replace(temp_name, path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        return run

    def list(self) -> list[dict[str, Any]]:
        result = []
        for path in self.root.glob("*.json"):
            try:
                with path.open("r", encoding="utf-8") as stream:
                    result.append(json.load(stream))
            except (OSError, json.JSONDecodeError):
                continue
        return sorted(result, key=lambda item: item.get("updated_at", ""), reverse=True)
