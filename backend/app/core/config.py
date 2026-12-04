"""全局配置管理：支持 DeepSeek / 火山方舟 (ARK) 环境变量，未配置密钥时自动启用高保真启发式模式。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from pydantic import BaseModel
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent

RESOURCES_DIR = BACKEND_DIR / "resources"
CORPUS_DIR = RESOURCES_DIR / "corpus"
PORTRAITS_DIR = RESOURCES_DIR / "portraits"
MUSIC_DIR = RESOURCES_DIR / "music"
SCENES_DIR = RESOURCES_DIR / "scenes"

STORAGE_DIR = BACKEND_DIR / "storage"
DB_DIR = STORAGE_DIR / "db"
ASSETS_CACHE_DIR = STORAGE_DIR / "cache"
LOGS_DIR = STORAGE_DIR / "logs"

# 尝试加载仓库根目录或 backend 目录下的 .env
for _env_path in (BACKEND_DIR / ".env", REPO_ROOT / ".env"):
    if _env_path.exists():
        load_dotenv(_env_path, override=False)


def _split_env_values(value: str | None) -> tuple[str, ...]:
    """Parse a secret/provider list separated by commas, semicolons or newlines."""
    parts = re.split(r"[;,\r\n]+", value or "")
    return tuple(dict.fromkeys(part.strip() for part in parts if part.strip()))


@dataclass(frozen=True)
class LLMEndpoint:
    provider: str
    base_url: str
    model: str
    api_key: str
    protocol: str = "openai"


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
    zhihu_access_secrets: str = ""
    zhihu_search_url: str = "https://developer.zhihu.com/api/v1/content/zhihu_search"

    # 知乎黑客松 OAuth 登录配置
    zhihu_oauth_app_id: str = ""
    zhihu_oauth_app_key: str = ""
    zhihu_oauth_redirect_uri: str = ""
    zhihu_oauth_authorize_url: str = "https://openapi.zhihu.com/authorize"
    zhihu_oauth_token_url: str = "https://openapi.zhihu.com/access_token"
    zhihu_oauth_user_url: str = "https://openapi.zhihu.com/user"
    zhihu_oauth_timeout_seconds: float = 15.0

    # LLM 配置（默认仅启用 DeepSeek，不再注册 zhida-fast-1p5）
    llm_provider_order: str = "deepseek"
    deepseek_api_key: str = ""
    deepseek_api_keys: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-chat"
    deepseek_thinking_model: str = ""

    ark_api_key: str = ""
    ark_api_keys: str = ""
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
    material_db_path: Path = DB_DIR / "materials.db"
    story_runs_db_path: Path = DB_DIR / "story_runs.db"
    material_jsonl_path: Path = CORPUS_DIR / "corpus_pool.jsonl"
    persist_search_materials: bool = True

    @property
    def zhihu_api_keys(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(
            ([self.zhihu_access_secret.strip()] if self.zhihu_access_secret.strip() else [])
            + list(_split_env_values(self.zhihu_access_secrets))
        ))

    @property
    def llm_endpoints(self) -> tuple[LLMEndpoint, ...]:
        """Return ordered provider/key candidates; one failed candidate never changes another service's credentials."""
        order = tuple(item.lower() for item in _split_env_values(self.llm_provider_order)) or (
            "deepseek",
        )
        endpoints: list[LLMEndpoint] = []
        for provider in order:
            if provider == "ark":
                keys = tuple(dict.fromkeys(
                    ([self.ark_api_key.strip()] if self.ark_api_key.strip() else [])
                    + list(_split_env_values(self.ark_api_keys))
                ))
                if self.ark_model.strip():
                    for key in keys:
                        endpoints.append(LLMEndpoint(
                            provider="ark", base_url=self.ark_base_url.rstrip("/"),
                            model=self.ark_model.strip(), api_key=key, protocol="openai",
                        ))
            elif provider == "deepseek":
                keys = tuple(dict.fromkeys(
                    ([self.deepseek_api_key.strip()] if self.deepseek_api_key.strip() else [])
                    + list(_split_env_values(self.deepseek_api_keys))
                ))
                for key in keys:
                    endpoints.append(LLMEndpoint(
                        provider="deepseek", base_url=self.deepseek_base_url.rstrip("/"),
                        model=self.deepseek_model.strip() or "deepseek-chat",
                        api_key=key, protocol="openai",
                    ))
        return tuple(endpoints)

    @property
    def active_llm_api_key(self) -> str:
        endpoints = self.llm_endpoints
        return endpoints[0].api_key if endpoints else ""

    @property
    def active_llm_base_url(self) -> str:
        endpoints = self.llm_endpoints
        return endpoints[0].base_url if endpoints else self.deepseek_base_url.rstrip("/")

    @property
    def active_llm_model(self) -> str:
        endpoints = self.llm_endpoints
        return endpoints[0].model if endpoints else self.deepseek_model.strip()

    @property
    def has_zhihu_api(self) -> bool:
        return bool(self.zhihu_api_keys)

    @property
    def zhihu_oauth_configured(self) -> bool:
        return bool(
            self.zhihu_oauth_app_id.strip()
            and self.zhihu_oauth_app_key.strip()
            and self.zhihu_oauth_redirect_uri.strip()
        )

    @property
    def use_mock_llm(self) -> bool:
        return not bool(self.llm_endpoints)

    def cors_allow_origins_list(self) -> list[str]:
        origins = [self.frontend_base_url.strip()] if self.frontend_base_url.strip() else []
        for item in self.cors_allow_origins.split(","):
            origin = item.strip()
            if origin and origin not in origins:
                origins.append(origin)
        return origins


def get_settings() -> EngineSettings:
    legacy_provider = os.getenv("AI_PROVIDER", "").strip().lower()
    legacy_api_key = os.getenv("AI_API_KEY", "").strip()
    legacy_is_ark = legacy_provider in {"ark", "volcengine", "volcengine_ark"}
    legacy_is_deepseek = legacy_provider == "deepseek"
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
        zhihu_access_secrets=os.getenv("ZHIHU_ACCESS_SECRETS", ""),
        zhihu_search_url=os.getenv(
            "ZHIHU_SEARCH_URL", "https://developer.zhihu.com/api/v1/content/zhihu_search"
        ),
        zhihu_oauth_app_id=os.getenv("ZHIHU_OAUTH_APP_ID", "").strip(),
        zhihu_oauth_app_key=os.getenv("ZHIHU_OAUTH_APP_KEY", "").strip(),
        zhihu_oauth_redirect_uri=os.getenv("ZHIHU_OAUTH_REDIRECT_URI", "").strip(),
        zhihu_oauth_authorize_url=os.getenv(
            "ZHIHU_OAUTH_AUTHORIZE_URL", "https://openapi.zhihu.com/authorize"
        ).strip() or "https://openapi.zhihu.com/authorize",
        zhihu_oauth_token_url=os.getenv(
            "ZHIHU_OAUTH_TOKEN_URL", "https://openapi.zhihu.com/access_token"
        ).strip() or "https://openapi.zhihu.com/access_token",
        zhihu_oauth_user_url=os.getenv(
            "ZHIHU_OAUTH_USER_URL", "https://openapi.zhihu.com/user"
        ).strip() or "https://openapi.zhihu.com/user",
        zhihu_oauth_timeout_seconds=float(os.getenv("ZHIHU_OAUTH_TIMEOUT_SECONDS", "15.0")),
        llm_provider_order=os.getenv("LLM_PROVIDER_ORDER", "deepseek"),
        deepseek_api_key=os.getenv("DEEPSEEK_API_KEY", "") or (legacy_api_key if legacy_is_deepseek else ""),
        deepseek_api_keys=os.getenv("DEEPSEEK_API_KEYS", ""),
        deepseek_base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
        deepseek_model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        deepseek_thinking_model=os.getenv("DEEPSEEK_THINKING_MODEL", ""),
        ark_api_key=os.getenv("ARK_API_KEY", "") or (legacy_api_key if legacy_is_ark else ""),
        ark_api_keys=os.getenv("ARK_API_KEYS", ""),
        ark_base_url=os.getenv("ARK_BASE_URL", "") or (
            os.getenv("AI_BASE_URL", "") if legacy_is_ark else ""
        ) or "https://ark.cn-beijing.volces.com/api/v3",
        ark_model=os.getenv("ARK_MODEL", "") or (os.getenv("AI_MODEL", "") if legacy_is_ark else ""),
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
            os.getenv("MATERIAL_DB_PATH", "").strip() or (DB_DIR / "materials.db")
        ),
        story_runs_db_path=Path(
            os.getenv("STORY_RUNS_DB_PATH", "").strip() or (DB_DIR / "story_runs.db")
        ),
        material_jsonl_path=Path(
            os.getenv("MATERIAL_JSONL_PATH", "").strip()
            or (CORPUS_DIR / "corpus_pool.jsonl")
        ),
        persist_search_materials=os.getenv("PERSIST_SEARCH_MATERIALS", "true").strip().lower()
        not in ("0", "false", "no"),
    )
