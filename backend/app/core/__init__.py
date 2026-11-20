"""《人生岔路口》新内核（严格按产品架构蓝图）。

- models  ：数据契约（Intent / 账本三表 / 体量规划 / 素材包 / 故事树节点）
- search_agent：搜索 Agent（无状态，三级降级，四道过滤，三维打分）
- compose_agent：拼接 Agent（四角色接力，账本当地基，第二人称，三道兜底）
- main_agent：主 Agent 中枢（唯一持有全局状态，调度 + 账本 + 树 + 结局）
- api      ：/api/v2 路由
"""

from .genre_prompts import list_genres, select_genre
from .models import (
    AppearanceProfile, BodySlice, BudgetPlan, CharacterCard, Choice, CompositionDirective,
    EventRecord, HeadSlice, Intent, Ledger, MaterialPack, PersonRecord, RetrievalDirective,
    SearchResult, StoryNode, StoryRun, StoryTree, TimelineRecord,
)
from .appearance_agent import AppearanceAgent
from .character_registry import CharacterRegistry
from .main_agent import MainAgent
from .pipeline import (
    BranchPoint,
    BranchRetrievalDecision,
    CandidateChoiceSpec,
    CompletenessVerdict,
    ContinuityContext,
    LedgerDelta,
    OpeningCandidate,
    ProtagonistPrototype,
    RawPostItem,
    StoryBlueprint,
    StoryValidatorAgent,
    TimelineEventRecord,
    TurningPointEstimate,
    ValidationIssue,
    ValidationReport,
)

__all__ = [
    "Intent", "Ledger", "PersonRecord", "AppearanceProfile", "CharacterCard",
    "TimelineRecord", "EventRecord", "MaterialPack", "HeadSlice", "BodySlice",
    "RetrievalDirective", "CompositionDirective", "SearchResult", "StoryNode",
    "StoryRun", "StoryTree", "Choice", "BudgetPlan", "CharacterRegistry",
    "AppearanceAgent", "MainAgent", "list_genres", "select_genre",
    "RawPostItem", "OpeningCandidate", "TurningPointEstimate", "CompletenessVerdict",
    "ProtagonistPrototype", "BranchPoint", "TimelineEventRecord", "CandidateChoiceSpec",
    "ValidationIssue", "ValidationReport", "ContinuityContext", "StoryBlueprint",
    "BranchRetrievalDecision", "LedgerDelta", "StoryValidatorAgent",
]
