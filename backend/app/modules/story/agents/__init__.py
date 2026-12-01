"""故事叙事 Multi-Agent 流水线导出包（支持懒加载以避免循环导入）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.modules.story.agents.schemas import (
    BranchPoint,
    BranchRetrievalDecision,
    CandidateChoiceSpec,
    CompletenessVerdict,
    ConflictType,
    ContinuityContext,
    LedgerDelta,
    OpeningCandidate,
    ProtagonistPrototype,
    RawPostItem,
    StoryBlueprint,
    TensionType,
    TimelineEventRecord,
    TurningPointEstimate,
    ValidationIssue,
    ValidationReport,
)

if TYPE_CHECKING:
    from app.modules.guide.service import GuideChatAgent
    from app.modules.retrieval.branch_retrieval import BranchRetrievalAgent
    from app.modules.story.agents.compose import StoryComposeAgent
    from app.modules.story.agents.continuation import ContinuationWriterAgent
    from app.modules.story.agents.gap import BranchGapAgent, GapAgent, TopicInferAgent
    from app.modules.story.agents.ledger import LedgerUpdaterAgent
    from app.modules.story.agents.validator import StoryValidatorAgent
    from app.modules.story.agents.visual import VisualBibleAgent, VisualPlanAgent
    from app.modules.story.legacy_opening import (
        OpeningSelectorAgent,
        PolishAgent,
        ProtagonistExtractorAgent,
        RewriteAgent,
        SequelQueryAgent,
        StoryCompletenessTool,
        TurningPointCatcherAgent,
        generate_three_openings,
    )

_LAZY_MAP: dict[str, tuple[str, str]] = {
    "GapAgent": ("app.modules.story.agents.gap", "GapAgent"),
    "BranchGapAgent": ("app.modules.story.agents.gap", "BranchGapAgent"),
    "TopicInferAgent": ("app.modules.story.agents.gap", "TopicInferAgent"),
    "StoryComposeAgent": ("app.modules.story.agents.compose", "StoryComposeAgent"),
    "ContinuationWriterAgent": ("app.modules.story.agents.continuation", "ContinuationWriterAgent"),
    "StoryValidatorAgent": ("app.modules.story.agents.validator", "StoryValidatorAgent"),
    "LedgerUpdaterAgent": ("app.modules.story.agents.ledger", "LedgerUpdaterAgent"),
    "VisualBibleAgent": ("app.modules.story.agents.visual", "VisualBibleAgent"),
    "VisualPlanAgent": ("app.modules.story.agents.visual", "VisualPlanAgent"),
    "BranchRetrievalAgent": ("app.modules.retrieval.branch_retrieval", "BranchRetrievalAgent"),
    "GuideChatAgent": ("app.modules.guide.service", "GuideChatAgent"),
    "OpeningSelectorAgent": ("app.modules.story.legacy_opening.opening_candidates", "OpeningSelectorAgent"),
    "generate_three_openings": ("app.modules.story.legacy_opening.opening_candidates", "generate_three_openings"),
    "TurningPointCatcherAgent": ("app.modules.story.legacy_opening.turning_point_agent", "TurningPointCatcherAgent"),
    "StoryCompletenessTool": ("app.modules.story.legacy_opening.completeness_tool", "StoryCompletenessTool"),
    "SequelQueryAgent": ("app.modules.story.legacy_opening.sequel_query_agent", "SequelQueryAgent"),
    "ProtagonistExtractorAgent": ("app.modules.story.legacy_opening.protagonist_agent", "ProtagonistExtractorAgent"),
    "RewriteAgent": ("app.modules.story.legacy_opening.rewrite_agent", "RewriteAgent"),
    "PolishAgent": ("app.modules.story.legacy_opening.polish_agent", "PolishAgent"),
}


def __getattr__(name: str) -> Any:
    if name in _LAZY_MAP:
        mod_name, attr = _LAZY_MAP[name]
        import importlib

        mod = importlib.import_module(mod_name)
        val = getattr(mod, attr)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "RawPostItem",
    "OpeningCandidate",
    "TurningPointEstimate",
    "CompletenessVerdict",
    "ProtagonistPrototype",
    "BranchPoint",
    "TimelineEventRecord",
    "CandidateChoiceSpec",
    "ValidationIssue",
    "ValidationReport",
    "ContinuityContext",
    "StoryBlueprint",
    "BranchRetrievalDecision",
    "LedgerDelta",
    "ConflictType",
    "TensionType",
    "GapAgent",
    "BranchGapAgent",
    "TopicInferAgent",
    "OpeningSelectorAgent",
    "generate_three_openings",
    "TurningPointCatcherAgent",
    "StoryCompletenessTool",
    "SequelQueryAgent",
    "ProtagonistExtractorAgent",
    "RewriteAgent",
    "PolishAgent",
    "StoryValidatorAgent",
    "ContinuationWriterAgent",
    "StoryComposeAgent",
    "BranchRetrievalAgent",
    "LedgerUpdaterAgent",
    "GuideChatAgent",
    "VisualBibleAgent",
    "VisualPlanAgent",
]
