"""多智能体互动故事生成与时间线逻辑校验流水线数据契约。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

TensionType = Literal["bold", "steady", "twist"]
ConflictType = Literal[
    "irreversible_state_violation",
    "timeline_regression",
    "duplicate_action",
    "context_contradiction",
    "ooc_violation",
    "sibling_overlap",
    "genre_drift",
]


class RawPostItem(BaseModel):
    """未经切片的知乎原帖记录（供首次 Top 5 -> Top 3 与续集 Top 1 收集使用）。"""

    content_id: str
    title: str = ""
    author_name: str = ""
    url: str = ""
    content_text: str = ""
    vote_up_count: int = 0
    comment_count: int = 0
    rank_score: float = 0.0
    story_signal: float = 0.0
    retrieval_source: str = "local_corpus"
    theme: str = ""


class OpeningCandidate(BaseModel):
    """基于 Top 3 原帖各自生成的开场候选（供读者选取定基文）。"""

    opening_id: str
    source_post_id: str
    title: str
    subtitle: str = ""
    opening_text: str
    hook_tension: float = 0.6
    source_ref: dict[str, Any] = Field(default_factory=dict)


class TurningPointEstimate(BaseModel):
    """Catch 转折点子 Agent（estimate 估算模式）输出。"""

    count: int = 0
    turning_point_summaries: list[str] = Field(default_factory=list)
    effective_chars: int = 0
    has_timeline_progression: bool = False
    checked_by: Literal["deterministic", "llm"] = "deterministic"


class CompletenessVerdict(BaseModel):
    """故事完整性判断 Tool/Skill 输出：数字硬指标 + Agent 语义软指标。"""

    is_complete: bool = False
    branch_count_ok: bool = False
    chars_ok: bool = False
    arc_complete: bool = False
    conflict_evolved: bool = False
    branchable_enough: bool = False
    detected_turning_points: int = 0
    target_branch_count: int = 5
    effective_chars: int = 0
    min_required_chars: int = 800
    current_stop_point: str = ""
    missing_stages: list[str] = Field(default_factory=list)
    sequel_direction: str = ""
    reason: str = ""
    checked_by: str = "deterministic"


class ProtagonistPrototype(BaseModel):
    """从【定基文】抽取的主人公原型圣经（作为改写、续写与 OOC 校验先决条件）。"""

    # 不设固定默认值：主角姓名由 protagonist_name 模块现场生成或玩家自定义，避免每局撞名。
    name: str = ""
    gender: str = "不指定"
    age: str = "26岁"
    identity: str = ""
    background: str = ""
    personality_traits: list[str] = Field(default_factory=list)
    values_and_motivations: list[str] = Field(default_factory=list)
    decision_style: str = ""
    speech_style: str = ""
    resource_constraints: list[str] = Field(default_factory=list)
    key_relationships: list[str] = Field(default_factory=list)
    ooc_redlines: list[str] = Field(default_factory=list)
    anchor_details: list[str] = Field(default_factory=list)
    source_post_id: str = ""


class BranchPoint(BaseModel):
    """Catch 转折点子 Agent（extract 精抽模式）产出的结构化分支点。"""

    branch_id: str
    order: int
    segment_text: str = ""
    anchor_excerpt: str = ""
    what_happened_before: str
    background: str
    decision_trigger: str
    canonical_direction: str = ""


class TimelineEventRecord(BaseModel):
    """已发生事件时间线节点（按故事内先后顺序严格递增）。"""

    seq: int
    step_index: int = 0
    chosen_action: str = ""
    narrative_excerpt: str = ""
    facts: list[str] = Field(default_factory=list)
    time_marker: str = ""


class CandidateChoiceSpec(BaseModel):
    """待检候选选项结构。"""

    choice_id: str
    label: str
    hint: str = ""
    tension: TensionType = "steady"
    turning_point: str = ""
    slice_id: str | None = None
    preconditions: list[str] = Field(default_factory=list)
    incompatible_tags: list[str] = Field(default_factory=list)


class ValidationIssue(BaseModel):
    """单条时间线或上下文逻辑冲突记录。"""

    choice_id: str
    choice_label: str
    slice_id: str | None = None
    conflict_type: ConflictType
    severity: Literal["critical", "warning"] = "critical"
    evidence_from_story: str
    reason: str
    suggested_label: str = ""
    suggested_hint: str = ""


class ValidationReport(BaseModel):
    """故事逻辑与时间线校验子 Agent 审査报告。"""

    passed: bool
    extracted_irreversible_states: list[str] = Field(default_factory=list)
    issues: list[ValidationIssue] = Field(default_factory=list)
    repaired_choice_ids: list[str] = Field(default_factory=list)
    checked_by: Literal["deterministic", "hybrid_llm"] = "deterministic"
    retry_rounds: int = 0


class ContinuityContext(BaseModel):
    """校验即将出现的选项与已经发生的故事之间的上下文输入。"""

    protagonist_summary: str = ""
    ooc_redlines: list[str] = Field(default_factory=list)
    world: str = "realistic"
    genre: str = "realistic"
    step_index: int = 0
    total_stages: int = 10
    phase_score: float = 0.1
    active_tags: set[str] = Field(default_factory=set)
    past_events: list[TimelineEventRecord] = Field(default_factory=list)
    past_choices: list[str] = Field(default_factory=list)
    current_narrative: str = ""
    established_facts: list[str] = Field(default_factory=list)


class StoryBlueprint(BaseModel):
    """单局故事全流程编排蓝图与可观测档案。"""

    opening_candidates: list[OpeningCandidate] = Field(default_factory=list)
    selected_opening_id: str | None = None
    base_post: RawPostItem | None = None
    collected_posts: list[RawPostItem] = Field(default_factory=list)
    sequel_queries_history: list[dict[str, Any]] = Field(default_factory=list)
    completeness_history: list[CompletenessVerdict] = Field(default_factory=list)
    needs_llm_bridge: bool = False
    protagonist_prototype: ProtagonistPrototype | None = None
    rewritten_story: str = ""
    polished_story: str = ""
    polish_notes: str = ""
    tone_alignment_score: float = 1.0
    branch_points: list[BranchPoint] = Field(default_factory=list)
    validation_logs: list[dict[str, Any]] = Field(default_factory=list)
    branch_retrieval_logs: list[dict[str, Any]] = Field(default_factory=list)
    branch_fetched_posts: list[RawPostItem] = Field(default_factory=list)
    candidate_posts: dict[str, RawPostItem] = Field(default_factory=dict)
    pending_branch_posts: dict[str, RawPostItem] = Field(default_factory=dict)
    retrieval_diagnostics: list[dict[str, Any]] = Field(default_factory=list)

    def public_dump(self) -> dict[str, Any]:
        """对外返回蓝图视图，裁剪内部暂存原帖字典避免响应膨胀。"""
        return self.model_dump(
            mode="json",
            exclude={"candidate_posts", "pending_branch_posts"},
        )


class NarrativeGap(BaseModel):
    """运行态叙事缺口：主角当前缺什么，驱动检索造词与打分。

    missing 是语义核心（给 writer 与诊断看）；retrieval_hints / must_have / must_not
    是它派生出的检索层可执行形态。开局由入口 Skill 派生，其后每步由主 Agent 重写。
    """

    phase: Literal["opening", "branch", "ending"] = "opening"
    current_state: str = ""
    what_happened: str = ""
    missing: str = ""
    gap_type: Literal["motivation", "turn", "cost", "relationship", "info", "ending"] = (
        "motivation"
    )
    retrieval_hints: list[str] = Field(default_factory=list)
    must_have: list[str] = Field(default_factory=list)
    must_not: list[str] = Field(default_factory=list)
    source: str = "deterministic"


class ComposeDecision(BaseModel):
    """拼接 Agent 写前决策：判断拆分稿契合度，决定用哪些、弃哪些、缺口怎么补。

    拆分稿是参考素材不是剧本：契合就润色拼接，不契合就抽部分事件自行创作补足。
    """

    strategy: Literal["blend", "extract", "original"] = "blend"
    fit_score: float = 0.0
    use_points: list[str] = Field(default_factory=list)
    drop_points: list[str] = Field(default_factory=list)
    fill_plan: str = ""
    foreshadow_seed: list[str] = Field(default_factory=list)
    reason: str = ""


class BranchRetrievalDecision(BaseModel):
    """游玩期分支动态知乎二次检索与适配评估结果。"""

    queries: list[str] = Field(default_factory=list)
    matched: bool = False
    source: Literal["live_cli", "live_api", "live_web", "local_corpus", "none"] = "none"
    post: RawPostItem | None = None
    # 为什么加 extra_posts：每章原来只补 1 篇，真实细节太稀；现在一次评估 2 篇，
    # 适配的第二篇放这里，由续写 Agent 一起参考（同样经过适配判定，不会硬塞）。
    extra_posts: list[RawPostItem] = Field(default_factory=list)
    suitability_score: float = 0.0
    reason: str = ""
    borrowed_detail: str = ""
    mode: Literal["zhihu_matched_blend", "llm_continuation_fallback"] = (
        "llm_continuation_fallback"
    )
    gap: NarrativeGap | None = None
    digest: Any | None = None  # SourceDigest：命中帖的拆分稿，供拼接 Agent 写整章


class LedgerDelta(BaseModel):
    """单步叙事后抽取的结构化因果账本增量。"""

    time_marker: str = ""
    timeline_summary: str = ""
    facts: list[str] = Field(default_factory=list)
    cause_effect: str = ""
    added_tags: list[str] = Field(default_factory=list)
    removed_tags: list[str] = Field(default_factory=list)
    protagonist_behavior: str = ""
    new_characters: list[dict[str, Any]] = Field(default_factory=list)
