"""全局配置管理：支持 DeepSeek / 火山方舟 (ARK) 环境变量，未配置密钥时自动启用高保真启发式模式。"""

from __future__ import annotations

import os
from pathlib import Path
from pydantic import BaseModel
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
REPO_SOURCES_DIR = REPO_ROOT / "data" / "sources"
DEMO_SOURCES_DIR = (
    REPO_SOURCES_DIR
    if REPO_SOURCES_DIR.exists()
    else (REPO_ROOT / "rensheng-demo" / "src" / "data" / "sources")
)


def _resolve_clean_stories_file() -> Path:
    return REPO_ROOT / "data" / "zhihu_stories_clean.json"


EXTRA_CLEAN_STORIES_FILE = _resolve_clean_stories_file()

# 尝试加载仓库根目录或 backend 目录下的 .env
for _env_path in (BACKEND_DIR / ".env", REPO_ROOT / ".env"):
    if _env_path.exists():
        load_dotenv(_env_path, override=False)


class EngineSettings(BaseModel):
    app_env: str = "dev"
    auth_mode: str = "mock"
    frontend_base_url: str = "http://127.0.0.1:5173"
    cors_allow_origins: str = (
        "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:5174,http://127.0.0.1:5175"
    )

    # 知乎数据开放平台配置（优先走 retrieve.py -> zhihu-cli，其次开放平台 HTTP API，最终兜底本地知乎亲历库）
    enable_zhihu_cli: bool = True
    # 知乎不可用时是否允许站外搜索兜底（单测应关闭，避免依赖外网）
    enable_web_fallback: bool = True
    zhihu_access_secret: str = ""
    zhihu_search_url: str = "https://developer.zhihu.com/api/v1/content/zhihu_search"

    # LLM 配置
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-chat"

    ark_api_key: str = ""
    ark_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    ark_model: str = ""

    llm_model: str = ""
    llm_timeout_seconds: float = 180.0
    llm_max_concurrency: int = 8
    llm_disable_thinking: bool = True
    llm_min_tokens_when_thinking: int = 2048
    strict_llm: bool = True
    # 快速进故事：交互确认后只搜一次 + 一次生成首幕，跳过完整性循环与各装饰性 Agent。
    # 设 false 可切回旧的完整流水线（选开头 -> 完整性循环 -> 改写润色 -> 校验）。
    fast_open: bool = True

    # 引擎默认策略参数
    initial_retrieve_count: int = 12
    dynamic_refetch_count: int = 6
    max_dynamic_refetches: int = 4
    lookahead_depth: int = 2
    default_total_stages: int = 8
    max_regenerate_count: int = 5
    sources_dir: Path = DEMO_SOURCES_DIR
    extra_sources_file: Path = EXTRA_CLEAN_STORIES_FILE
    material_db_path: Path = BACKEND_DIR / "data" / "materials.db"
    story_runs_db_path: Path = BACKEND_DIR / "data" / "story_runs.db"
    material_jsonl_path: Path = BACKEND_DIR / "material" / "corpus_pool.jsonl"
    persist_search_materials: bool = True

    @property
    def active_llm_api_key(self) -> str:
        return (self.deepseek_api_key or self.ark_api_key).strip()

    @property
    def active_llm_base_url(self) -> str:
        if self.deepseek_api_key.strip():
            return self.deepseek_base_url.rstrip("/")
        if self.ark_api_key.strip():
            return self.ark_base_url.rstrip("/")
        return self.deepseek_base_url.rstrip("/")

    @property
    def active_llm_model(self) -> str:
        if self.llm_model.strip():
            return self.llm_model.strip()
        if self.deepseek_api_key.strip():
            return self.deepseek_model.strip()
        if self.ark_api_key.strip() and self.ark_model.strip():
            return self.ark_model.strip()
        return self.deepseek_model.strip()

    @property
    def has_zhihu_api(self) -> bool:
        return bool(self.zhihu_access_secret.strip())

    @property
    def use_mock_llm(self) -> bool:
        return not bool(self.active_llm_api_key)

    def cors_allow_origins_list(self) -> list[str]:
        origins = [self.frontend_base_url.strip()] if self.frontend_base_url.strip() else []
        for item in self.cors_allow_origins.split(","):
            origin = item.strip()
            if origin and origin not in origins:
                origins.append(origin)
        return origins


def get_settings() -> EngineSettings:
    return EngineSettings(
        app_env=os.getenv("APP_ENV", "dev"),
        auth_mode=os.getenv("AUTH_MODE", "mock"),
        frontend_base_url=os.getenv("FRONTEND_BASE_URL", "http://127.0.0.1:5173"),
        cors_allow_origins=os.getenv(
            "CORS_ALLOW_ORIGINS",
            "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:5174,http://127.0.0.1:5175",
        ),
        enable_zhihu_cli=os.getenv("ENABLE_ZHIHU_CLI", "true").strip().lower() not in ("0", "false", "no"),
        enable_web_fallback=os.getenv("ENABLE_WEB_FALLBACK", "true").strip().lower() not in ("0", "false", "no"),
        zhihu_access_secret=os.getenv("ZHIHU_ACCESS_SECRET", ""),
        zhihu_search_url=os.getenv(
            "ZHIHU_SEARCH_URL", "https://developer.zhihu.com/api/v1/content/zhihu_search"
        ),
        deepseek_api_key=os.getenv("DEEPSEEK_API_KEY", ""),
        deepseek_base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
        deepseek_model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        ark_api_key=os.getenv("ARK_API_KEY", ""),
        ark_base_url=os.getenv("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"),
        ark_model=os.getenv("ARK_MODEL", ""),
        llm_model=os.getenv("LLM_MODEL", ""),
        llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "180.0")),
        llm_disable_thinking=os.getenv("LLM_DISABLE_THINKING", "true").strip().lower()
        not in ("0", "false", "no"),
        llm_min_tokens_when_thinking=int(os.getenv("LLM_MIN_TOKENS_WHEN_THINKING", "2048")),
        strict_llm=os.getenv("STRICT_LLM", "true").strip().lower() not in ("0", "false", "no"),
        fast_open=os.getenv("FAST_OPEN", "true").strip().lower() not in ("0", "false", "no"),
        initial_retrieve_count=int(os.getenv("INITIAL_RETRIEVE_COUNT", "12")),
        dynamic_refetch_count=int(os.getenv("DYNAMIC_REFETCH_COUNT", "6")),
        max_dynamic_refetches=int(os.getenv("MAX_DYNAMIC_REFETCHES", "4")),
        lookahead_depth=int(os.getenv("LOOKAHEAD_DEPTH", "2")),
        default_total_stages=int(os.getenv("DEFAULT_TOTAL_STAGES", "8")),
        max_regenerate_count=int(os.getenv("MAX_REGENERATE_COUNT", "5")),
        material_db_path=Path(
            os.getenv("MATERIAL_DB_PATH", "").strip() or (BACKEND_DIR / "data" / "materials.db")
        ),
        story_runs_db_path=Path(
            os.getenv("STORY_RUNS_DB_PATH", "").strip() or (BACKEND_DIR / "data" / "story_runs.db")
        ),
        material_jsonl_path=Path(
            os.getenv("MATERIAL_JSONL_PATH", "").strip()
            or (BACKEND_DIR / "material" / "corpus_pool.jsonl")
        ),
        persist_search_materials=os.getenv("PERSIST_SEARCH_MATERIALS", "true").strip().lower()
        not in ("0", "false", "no"),
    )
