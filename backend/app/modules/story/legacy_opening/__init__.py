"""旧「三开头定基文」流水线归档包（仅在 FAST_OPEN=false 时用于回退）。"""

from app.modules.story.legacy_opening.completeness_tool import StoryCompletenessTool
from app.modules.story.legacy_opening.opening_candidates import (
    OpeningSelectorAgent,
    generate_three_openings,
)
from app.modules.story.legacy_opening.polish_agent import PolishAgent
from app.modules.story.legacy_opening.protagonist_agent import ProtagonistExtractorAgent
from app.modules.story.legacy_opening.rewrite_agent import RewriteAgent
from app.modules.story.legacy_opening.sequel_query_agent import SequelQueryAgent
from app.modules.story.legacy_opening.turning_point_agent import TurningPointCatcherAgent

__all__ = [
    "StoryCompletenessTool",
    "OpeningSelectorAgent",
    "generate_three_openings",
    "PolishAgent",
    "ProtagonistExtractorAgent",
    "RewriteAgent",
    "SequelQueryAgent",
    "TurningPointCatcherAgent",
]
