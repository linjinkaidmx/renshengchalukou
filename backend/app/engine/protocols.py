"""
与 docs/api-spec.md (v4.2) 完全对齐的共享契约 Schema 与后端 C / D / E 协作 Protocol。
后端 Pydantic 模型作为唯一事实来源。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Protocol, runtime_checkable
from pydantic import BaseModel, Field

RunStatus = Literal[
    "onboarding",
    "intent_ready",
    "opening_ready",
    "running",
    "ending_ready",
    "completed",
]
EntryMode = Literal["guided", "prompt", "random"]
ContentType = Literal["answer", "article", "other"]
StageStatus = Literal["generating", "ready", "chosen"]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ============================================================
# 四、共享 Schema (§4.1 ~ §4.4)
# ============================================================


class CardOption(BaseModel):
    id: str
    label: str
    hint: str | None = None


class AskCardSchema(BaseModel):
    card_id: str
    round: int
    total_rounds: int = 3
    type: Literal["single", "multiple", "text"]
    title: str
    description: str | None = None
    required: bool = True
    allow_skip: bool = False
    allow_custom_input: bool = True
    custom_input_placeholder: str | None = None
    options: list[CardOption] = Field(default_factory=list)
    max_select: int = 1
    max_length: int = 200


class CardAnswerPayload(BaseModel):
    card_id: str
    action: Literal["submit", "skip"]
    selected_option_ids: list[str] = Field(default_factory=list)
    custom_text: str | None = None


class AskUserOption(BaseModel):
    label: str
    description: str


class AskUserQuestionItem(BaseModel):
    question: str
    header: str
    options: list[AskUserOption] = Field(default_factory=list)
    multiSelect: bool = False


class AskUserRequestSchema(BaseModel):
    requestId: str
    questions: list[AskUserQuestionItem] = Field(default_factory=list)


class AskUserResponsePayload(BaseModel):
    requestId: str
    answers: dict[str, str | list[str]] = Field(default_factory=dict)
    response: str | None = None
    dismissed: bool = False


class StoryIntent(BaseModel):
    entry_mode: EntryMode
    situation: str
    tone: str
    takeaway: str
    extra_keywords: list[str] = Field(default_factory=list)
    persona_hint: str | None = None


class OnboardingAnswerRecord(BaseModel):
    card_id: str
    round: int
    action: Literal["submit", "skip"]
    selected_option_ids: list[str] = Field(default_factory=list)
    custom_text: str | None = None
    result_next_card: AskCardSchema | None = None
    result_intent: StoryIntent | None = None
    answered_at: datetime = Field(default_factory=utc_now)


class ProtagonistProfile(BaseModel):
    name: str
    gender: str
    age: str
    background: str


class ChoiceOption(BaseModel):
    id: str
    label: str
    hint: str | None = None


class WorldState(BaseModel):
    protagonist: ProtagonistProfile | None = None
    established_facts: list[str] = Field(default_factory=list)
    relationships: list[str] = Field(default_factory=list)
    inventory_or_clues: list[str] = Field(default_factory=list)
    summary_so_far: str = ""


class StoryFilter(BaseModel):
    require_first_person: bool = True
    require_timeline: bool = True
    min_content_length: int = 200


class SearchPlan(BaseModel):
    stage_goal: str
    queries: list[str]
    prefer_types: list[str] = Field(default_factory=lambda: ["answer", "article"])
    story_filter: StoryFilter = Field(default_factory=StoryFilter)


class StorySignal(BaseModel):
    is_story: bool
    has_timeline: bool
    has_ending: bool
    story_score: float = Field(..., ge=0.0, le=1.0)


class ZhihuPostRef(BaseModel):
    content_id: str
    content_type: ContentType
    title: str
    author_name: str
    author_avatar: str | None = None
    url: str
    content_text: str
    top_comments: list[str] = Field(default_factory=list)
    vote_up_count: int = 0
    comment_count: int = 0
    authority_level: str | None = None
    rank_score: float = 0.0
    story_signal: StorySignal
    retrieval_source: Literal["live_cli", "live_api", "local_corpus", "fallback"] = "local_corpus"


class ZhihuPostCard(BaseModel):
    content_id: str
    content_type: ContentType
    title: str
    author_name: str
    author_avatar: str | None = None
    url: str
    excerpt: str
    top_comments: list[str] = Field(default_factory=list)
    vote_up_count: int = 0
    comment_count: int = 0
    authority_level: str | None = None


class StageSourceGroup(BaseModel):
    stage_index: int
    chosen_label: str | None = None
    posts: list[ZhihuPostCard] = Field(default_factory=list)


class RetrievalContext(BaseModel):
    run_id: str
    stage_index: int
    total_stages: int
    intent: StoryIntent
    opening_text: str = ""
    world_state: WorldState = Field(default_factory=WorldState)
    last_choice_label: str | None = None
    exclude_content_ids: list[str] = Field(default_factory=list)
    custom_queries: list[str] = Field(default_factory=list)
    retrieval_reason: str | None = None
    mode: Literal["real", "horror"] | None = None


class RetrievalResult(BaseModel):
    plan: SearchPlan
    posts: list[ZhihuPostRef] = Field(default_factory=list)
    degraded: bool = False
    live_cli_count: int = 0
    live_api_count: int = 0
    local_corpus_count: int = 0
    fallback_synthetic_count: int = 0

    @property
    def live_count(self) -> int:
        return self.live_cli_count + self.live_api_count

    def breakdown_summary(self) -> str:
        return (
            f"共 {len(self.posts)} 条："
            f"实时搜索 {self.live_count} 条"
            f"（CLI {self.live_cli_count} / API {self.live_api_count}），"
            f"从本地库寻找 {self.local_corpus_count} 条"
            + (f"，兜底占位 {self.fallback_synthetic_count} 条" if self.fallback_synthetic_count else "")
        )


class StoryRunCreate(BaseModel):
    user_id: str | None = None
    anon_token: str | None = None
    entry_mode: EntryMode
    title: str
    status: RunStatus
    total_stages: int = 5
    next_card: AskCardSchema | None = None
    intent: StoryIntent | None = None


class StoryRunEntity(BaseModel):
    run_id: str
    user_id: str | None = None
    anon_token: str | None = None
    entry_mode: EntryMode
    title: str
    status: RunStatus
    current_stage: int = 0
    total_stages: int = 5
    next_card: AskCardSchema | None = None
    onboarding_answers: list[OnboardingAnswerRecord] = Field(default_factory=list)
    intent: StoryIntent | None = None
    opening_text: str | None = None
    kan_shan_greeting: str | None = None
    regenerate_count: int = 0
    world_state: WorldState = Field(default_factory=WorldState)
    ending_text: str | None = None
    kan_shan_closing: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class StageSaveInput(BaseModel):
    run_id: str
    stage_index: int
    search_plan: SearchPlan
    narrative_text: str
    kan_shan_comment: str
    allow_custom_input: bool = True
    choices: list[ChoiceOption] = Field(default_factory=list)


class StoryStageEntity(BaseModel):
    run_id: str
    stage_index: int
    stage_status: StageStatus
    search_plan: SearchPlan | None = None
    narrative_text: str = ""
    kan_shan_comment: str | None = None
    allow_custom_input: bool = True
    choices: list[ChoiceOption] = Field(default_factory=list)
    chosen_choice_id: str | None = None
    chosen_label: str | None = None
    custom_text: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


# ============================================================
# 后端 D / C Protocol (§17 & §18)
# ============================================================


def post_ref_to_card(ref: ZhihuPostRef) -> ZhihuPostCard:
    """将内部完整版 ZhihuPostRef 脱敏截断为对前端公开的 ZhihuPostCard。"""
    clean_text = " ".join(ref.content_text.split())
    excerpt = clean_text[:197] + "..." if len(clean_text) > 200 else clean_text
    top_comments = [c[:97] + "..." if len(c) > 100 else c for c in ref.top_comments[:2]]
    return ZhihuPostCard(
        content_id=ref.content_id,
        content_type=ref.content_type,
        title=ref.title,
        author_name=ref.author_name,
        author_avatar=ref.author_avatar,
        url=ref.url,
        excerpt=excerpt,
        top_comments=top_comments,
        vote_up_count=ref.vote_up_count,
        comment_count=ref.comment_count,
        authority_level=ref.authority_level,
    )


@runtime_checkable
class StoryRetriever(Protocol):
    """后端 D 实现 -> 后端 E 调用：负责从知乎检索并过滤出亲历故事原帖。"""

    async def retrieve(self, ctx: RetrievalContext) -> RetrievalResult: ...


@runtime_checkable
class StoryRepository(Protocol):
    """后端 C 实现 -> 后端 E 调用：负责持久化主表、引导、开局、阶段锁、幕次与溯源。"""

    async def create_run(self, data: StoryRunCreate) -> StoryRunEntity: ...

    async def get_run(self, run_id: str) -> StoryRunEntity | None: ...

    async def list_user_runs(
        self,
        user_id: str | None,
        anon_token: str | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[int, list[StoryRunEntity]]: ...

    async def claim_anon_runs(self, anon_token: str, user_id: str) -> int: ...

    async def get_onboarding_answer(
        self, run_id: str, card_id: str
    ) -> OnboardingAnswerRecord | None: ...

    async def save_onboarding_answer(
        self,
        run_id: str,
        record: OnboardingAnswerRecord,
        next_card: AskCardSchema | None,
        intent: StoryIntent | None,
    ) -> StoryRunEntity | None: ...

    async def save_opening(
        self,
        run_id: str,
        lock_token: str,
        title: str,
        opening_text: str,
        kan_shan_greeting: str,
        is_regenerate: bool,
        protagonist: ProtagonistProfile | None = None,
    ) -> bool: ...

    async def confirm_opening(self, run_id: str) -> StoryRunEntity | None: ...

    async def acquire_stage_lock(
        self, run_id: str, stage_index: int, ttl_seconds: int = 180
    ) -> str | None: ...

    async def release_stage_lock(
        self, run_id: str, stage_index: int, lock_token: str
    ) -> None: ...

    async def list_stages(self, run_id: str) -> list[StoryStageEntity]: ...

    async def get_stage_detail(
        self, run_id: str, stage_index: int
    ) -> StoryStageEntity | None: ...

    async def save_stage_result(
        self,
        stage: StageSaveInput,
        lock_token: str,
        sources: list[ZhihuPostRef],
    ) -> bool: ...

    async def record_choice(
        self,
        run_id: str,
        stage_index: int,
        choice_id: str,
        label: str,
        custom_text: str | None,
        next_world_state: WorldState,
        next_status: str,
        next_current_stage: int,
    ) -> bool: ...

    async def save_ending(
        self,
        run_id: str,
        lock_token: str,
        ending_text: str,
        kan_shan_closing: str,
    ) -> bool: ...

    async def list_used_content_ids(self, run_id: str) -> list[str]: ...

    async def get_run_sources(self, run_id: str) -> list[StageSourceGroup]: ...


class SSEEvent(BaseModel):
    event: str
    data: dict[str, Any]
