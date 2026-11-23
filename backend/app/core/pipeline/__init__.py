"""新一代知乎帖子处理与互动故事 Multi-Agent 流水线子包。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .schemas import (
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
    from .branch_gap_agent import BranchGapAgent
    from .branch_retrieval_agent import BranchRetrievalAgent
    from .gap_agent import GapAgent
    from .completeness_tool import StoryCompletenessTool
    from .continuation_agent import ContinuationWriterAgent
    from .guide_chat_agent import GuideChatAgent
    from .ledger_updater import LedgerUpdaterAgent
    from .opening_candidates import OpeningSelectorAgent, generate_three_openings
    from .polish_agent import PolishAgent
    from .protagonist_agent import ProtagonistExtractorAgent
    from .rewrite_agent import RewriteAgent
    from .sequel_query_agent import SequelQueryAgent
    from .story_compose_agent import StoryComposeAgent
    from .story_validator_agent import StoryValidatorAgent
    from .turning_point_agent import TurningPointCatcherAgent

_LAZY_MAP: dict[str, tuple[str, str]] = {
    "GapAgent": (".gap_agent", "GapAgent"),
    "BranchGapAgent": (".branch_gap_agent", "BranchGapAgent"),
    "OpeningSelectorAgent": (".opening_candidates", "OpeningSelectorAgent"),
    "generate_three_openings": (".opening_candidates", "generate_three_openings"),
    "TurningPointCatcherAgent": (".turning_point_agent", "TurningPointCatcherAgent"),
    "StoryCompletenessTool": (".completeness_tool", "StoryCompletenessTool"),
    "SequelQueryAgent": (".sequel_query_agent", "SequelQueryAgent"),
    "ProtagonistExtractorAgent": (".protagonist_agent", "ProtagonistExtractorAgent"),
    "RewriteAgent": (".rewrite_agent", "RewriteAgent"),
    "PolishAgent": (".polish_agent", "PolishAgent"),
    "StoryValidatorAgent": (".story_validator_agent", "StoryValidatorAgent"),
    "ContinuationWriterAgent": (".continuation_agent", "ContinuationWriterAgent"),
    "StoryComposeAgent": (".story_compose_agent", "StoryComposeAgent"),
    "BranchRetrievalAgent": (".branch_retrieval_agent", "BranchRetrievalAgent"),
    "LedgerUpdaterAgent": (".ledger_updater", "LedgerUpdaterAgent"),
    "GuideChatAgent": (".guide_chat_agent", "GuideChatAgent"),
}


def __getattr__(name: str) -> Any:
    if name in _LAZY_MAP:
        mod_name, attr = _LAZY_MAP[name]
        import importlib

        mod = importlib.import_module(mod_name, __name__)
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
]
