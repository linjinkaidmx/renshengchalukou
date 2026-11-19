"""
NarrativeOrchestrator（总控编排器）：
对外屏蔽「帖子切片、黑板三态池、六维 Multi-Agent 博弈与 2 层前瞻选择树剪枝回收」的内部复杂性，
向 FastAPI 路由层提供严格对齐 docs/api-spec.md (v4.2) 契约的干净异步接口。
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any, AsyncIterator
from uuid import uuid4

from app.config import EngineSettings, get_settings
from app.core.pipeline.story_validator_agent import StoryValidatorAgent
from app.engine.adapters import (
    InMemoryStoryRepository,
    LocalZhihuSourceRetriever,
    RetrievePipelineRetriever,
    ZhihuOpenApiRetriever,
)
from app.engine.agents.base_agent import LLMCallError, LLMGateway
from app.engine.agents.critic_agent import CriticAgent
from app.engine.agents.director_agent import DirectorAgent
from app.engine.agents.narrator_agent import NarratorAgent
from app.engine.agents.opening_agent import OpeningAgent
from app.engine.blackboard.slice_pool import SlicePoolManager
from app.engine.blackboard.story_blackboard import StoryBlackboard
from app.engine.cognition.perception import PerceptionModule
from app.engine.protocols import (
    AskCardSchema,
    AskUserOption,
    AskUserQuestionItem,
    AskUserRequestSchema,
    AskUserResponsePayload,
    CardAnswerPayload,
    CardOption,
    ChoiceOption,
    EntryMode,
    OnboardingAnswerRecord,
    RetrievalContext,
    SearchPlan,
    SSEEvent,
    StageSaveInput,
    StoryIntent,
    StoryRepository,
    StoryRetriever,
    StoryRunCreate,
    StoryRunEntity,
    WorldState,
    ZhihuPostRef,
)
from app.engine.schemas.blackboard_state import StorySnapshot
from app.engine.schemas.tree_node import LookaheadNode, NodeRolloutStatus
from app.engine.slicer.slicer_agent import SlicerAgent
from app.engine.tree.lookahead_tree import LookaheadTreeManager
from app.engine.tree.pruner_gc import BranchPrunerGC
from app.engine.tree.speculative_runner import SpeculativeRunner

# 演示卡片（脱离 LLM，供 /demo/cards 与 guided 引导使用）
ONBOARDING_CARDS: list[AskCardSchema] = [
    AskCardSchema(
        card_id="card_01",
        round=1,
        total_rounds=3,
        type="single",
        title="此刻让你夜里翻来覆去睡不着的，最接近哪一种处境？",
        description="选一个最贴近你心境的方向，或者直接写下你正在纠结的那件事。",
        required=True,
        allow_skip=False,
        allow_custom_input=True,
        custom_input_placeholder="比如：27岁想裸辞去云南喘口气，又怕半年后找不到工作",
        options=[
            CardOption(id="opt_quit", label="上班像在磨损自己，想裸辞又怕空窗期太难", hint="职场消耗与退路权衡"),
            CardOption(id="opt_startup", label="手里攒了一笔小钱，想趁年轻出来折腾创业", hint="孤注一掷 vs 轻资产试错"),
            CardOption(id="opt_kaoyan", label="站在毕业十字路口，在二战考研与直接工作间摇摆", hint="学历赌注与现实落脚"),
        ],
        max_select=1,
    ),
    AskCardSchema(
        card_id="card_02",
        round=2,
        total_rounds=3,
        type="single",
        title="如果这场推演有底色，你希望它更像哪种真实人生切片？",
        description="这将影响看山为你编织事件转折时的戏剧张力与情感温度。",
        required=True,
        allow_skip=True,
        allow_custom_input=True,
        custom_input_placeholder="例如：偏写实一点，不要廉价鸡汤",
        options=[
            CardOption(id="opt_real", label="冷静写实 · 直面柴米油盐和现实代价", hint="不美化、不鸡汤"),
            CardOption(id="opt_hope", label="先抑后扬 · 在低谷里抠出一丝微光", hint="熬过至暗时刻的转机"),
            CardOption(id="opt_hard", label="高能博弈 · 每一脚都踩在两难摊牌的边缘", hint="紧凑、强冲突、高反转"),
        ],
        max_select=1,
    ),
    AskCardSchema(
        card_id="card_03",
        round=3,
        total_rounds=3,
        type="text",
        title="最后，给自己留一句背景标签或最担心的顾虑（可选）",
        description="例如年龄、存款底线、家庭期待，没有也可以直接跳过开局。",
        required=False,
        allow_skip=True,
        allow_custom_input=True,
        custom_input_placeholder="比如：26岁，存款5万，家里催着稳一点",
        options=[],
        max_select=1,
    ),
]

RANDOM_PROMPTS: list[StoryIntent] = [
    StoryIntent(
        entry_mode="random",
        situation="28岁大厂运营连续加班三个月后决定周五提交裸辞申请",
        tone="冷静写实",
        takeaway="看清裸辞后的空窗期代价与自我重建",
        extra_keywords=["裸辞", "空窗期", "找工作", "面试"],
        persona_hint="28岁，一线城市互联网运营，工作三年，存款刚刚够撑半年",
    ),
    StoryIntent(
        entry_mode="random",
        situation="20岁攒下8万块准备在高校周边做校园外卖创业",
        tone="高能博弈",
        takeaway="经历小成本创业的现金流、合伙与补贴战真实摩擦",
        extra_keywords=["校园外卖", "创业", "合伙", "现金流"],
        persona_hint="20岁，行动力很强的年轻创业者，手里有攒了三年的8万本金",
    ),
    StoryIntent(
        entry_mode="random",
        situation="22岁绩点中游的毕业生在秋招落空与二战考研之间做最后决定",
        tone="先抑后扬",
        takeaway="体验二战孤独备考与现实保底之间的拉扯",
        extra_keywords=["考研", "二战", "秋招", "上岸"],
        persona_hint="22岁，本科通信工程中游，不甘心又害怕再输一年",
    ),
]


class EngineError(Exception):
    def __init__(self, http_status: int, code: int, message: str) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message


@dataclass
class RunRuntimeSession:
    """驻留内存的单局多智能体运行时上下文（黑板 + 前瞻树）。"""

    blackboard: StoryBlackboard
    tree_manager: LookaheadTreeManager
    search_plan: SearchPlan
    last_recycle_info: list[str]


class NarrativeOrchestrator:
    """《人生岔路口》总控叙事引擎。"""

    def __init__(
        self,
        *,
        repo: StoryRepository | None = None,
        retriever: StoryRetriever | None = None,
        settings: EngineSettings | None = None,
        llm: LLMGateway | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.repo: StoryRepository = repo or InMemoryStoryRepository()
        if retriever is not None:
            self.retriever: StoryRetriever = retriever
        else:
            local_fallback = LocalZhihuSourceRetriever(
                sources_dir=self.settings.sources_dir,
                batch_size=self.settings.initial_retrieve_count,
                extra_sources_file=self.settings.extra_sources_file,
            )
            api_fallback = ZhihuOpenApiRetriever(
                settings=self.settings,
                fallback=local_fallback,
                batch_size=self.settings.initial_retrieve_count,
            )
            self.retriever = RetrievePipelineRetriever(
                settings=self.settings,
                api_fallback=api_fallback,
                local_fallback=local_fallback,
                batch_size=self.settings.initial_retrieve_count,
            )
        self.llm = llm or LLMGateway(self.settings)

        # 初始化认知组件与 5 角色 Multi-Agent
        self.slicer_agent = SlicerAgent(self.llm, max_concurrency=self.settings.llm_max_concurrency)
        self.opening_agent = OpeningAgent(self.llm)
        self.perception = PerceptionModule()
        self.director_agent = DirectorAgent(self.llm)
        self.critic_agent = CriticAgent(self.llm)
        self.narrator_agent = NarratorAgent(self.llm)
        self.story_validator = StoryValidatorAgent(self.llm)

        self.speculative_runner = SpeculativeRunner(
            perception=self.perception,
            director=self.director_agent,
            critic=self.critic_agent,
            narrator=self.narrator_agent,
            refetch_callback=self._dynamic_refetch_for_blackboard,
            max_dynamic_refetches=self.settings.max_dynamic_refetches,
            story_validator=self.story_validator,
        )
        self.pruner_gc = BranchPrunerGC(
            perception=self.perception,
            narrator=self.narrator_agent,
        )

        # run_id -> RunRuntimeSession
        self._sessions: dict[str, RunRuntimeSession] = {}

    def get_runtime_session(self, run_id: str) -> RunRuntimeSession | None:
        return self._sessions.get(run_id)

    async def await_background_expansion(self, run_id: str) -> None:
        """等待指定局正在后台运行的 Depth+2 前瞻推演完成（测试或调试观测专用）。"""
        sess = self._sessions.get(run_id)
        if sess:
            await sess.tree_manager.wait_for_subtree_tasks()

    # ============================================================
    # 1. 建局 & 引导问答 (§8 ~ §10)
    # ============================================================

    @staticmethod
    def get_demo_cards() -> list[AskCardSchema]:
        return ONBOARDING_CARDS

    @staticmethod
    def validate_card_answer(card: AskCardSchema, payload: CardAnswerPayload) -> str:
        if payload.action == "skip":
            if not card.allow_skip:
                raise EngineError(400, 10001, f"卡片 {card.card_id} 不允许跳过")
            if payload.selected_option_ids or payload.custom_text is not None:
                raise EngineError(400, 10001, "skip 动作不得携带选项或自定义文本")
            return "已跳过本轮"

        valid_ids = {opt.id for opt in card.options}
        if "custom" in payload.selected_option_ids:
            raise EngineError(400, 10001, "selected_option_ids 不得传保留字 custom")
        if any(oid not in valid_ids for oid in payload.selected_option_ids):
            raise EngineError(400, 10001, "包含不属于当前卡片的非法选项 ID")
        if len(payload.selected_option_ids) > card.max_select:
            raise EngineError(400, 10001, f"最多只能选择 {card.max_select} 项")

        custom = (payload.custom_text or "").strip() if payload.custom_text is not None else ""
        if custom and not card.allow_custom_input:
            raise EngineError(400, 10001, "当前卡片不允许自由输入")
        if len(custom) > card.max_length:
            raise EngineError(400, 10001, f"自由输入不能超过 {card.max_length} 字")
        if card.required and not payload.selected_option_ids and not custom:
            raise EngineError(400, 10001, "必填卡片请至少选择一个选项或填写输入")

        chosen_labels = [opt.label for opt in card.options if opt.id in payload.selected_option_ids]
        if custom:
            chosen_labels.append(custom)
        return "；".join(chosen_labels)

    async def create_story(
        self,
        *,
        user_id: str | None,
        anon_token: str | None,
        entry_mode: EntryMode,
        user_prompt: str | None = None,
        total_stages: int = 5,
    ) -> StoryRunEntity:
        if entry_mode == "prompt":
            clean_prompt = (user_prompt or "").strip()
            if not (1 <= len(clean_prompt) <= 300):
                raise EngineError(400, 10001, "prompt 模式下 user_prompt 必填 1~300 字")
            title = clean_prompt[:18]
            intent = await self._parse_prompt_to_intent(clean_prompt, entry_mode="prompt")
            return await self.repo.create_run(
                StoryRunCreate(
                    user_id=user_id,
                    anon_token=anon_token,
                    entry_mode="prompt",
                    title=title,
                    status="intent_ready",
                    total_stages=total_stages,
                    intent=intent,
                )
            )

        if entry_mode == "random":
            intent = random.choice(RANDOM_PROMPTS)
            return await self.repo.create_run(
                StoryRunCreate(
                    user_id=user_id,
                    anon_token=anon_token,
                    entry_mode="random",
                    title="未命名岔路口",
                    status="intent_ready",
                    total_stages=total_stages,
                    intent=intent,
                )
            )

        # guided 引导模式
        return await self.repo.create_run(
            StoryRunCreate(
                user_id=user_id,
                anon_token=anon_token,
                entry_mode="guided",
                title="未命名岔路口",
                status="onboarding",
                total_stages=total_stages,
                next_card=ONBOARDING_CARDS[0],
            )
        )

    async def answer_onboarding(
        self, run: StoryRunEntity, payload: CardAnswerPayload
    ) -> tuple[bool, str, AskCardSchema | None, StoryIntent | None]:
        # 1. 幂等性校验
        prev = await self.repo.get_onboarding_answer(run.run_id, payload.card_id)
        if prev is not None:
            same = (
                prev.action == payload.action
                and set(prev.selected_option_ids) == set(payload.selected_option_ids)
                and (prev.custom_text or None) == (payload.custom_text or None)
            )
            if same:
                completed = prev.result_intent is not None
                status = "intent_ready" if completed else "onboarding"
                return completed, status, prev.result_next_card, prev.result_intent
            raise EngineError(409, 40009, "该引导卡已提交过不同答案")

        if run.status != "onboarding" or not run.next_card or run.next_card.card_id != payload.card_id:
            raise EngineError(409, 40009, "当前状态不允许提交此引导卡")

        # 2. 校验格式
        self.validate_card_answer(run.next_card, payload)

        # 3. 判定下一张卡或收敛 Intent
        curr_idx = next(
            (i for i, c in enumerate(ONBOARDING_CARDS) if c.card_id == payload.card_id),
            0,
        )
        next_card: AskCardSchema | None = None
        intent: StoryIntent | None = None

        # 如果第 1 轮直接写了详细自定义输入 (> 18 字)，可直接提前收敛，也可走完 3 轮
        if curr_idx + 1 < len(ONBOARDING_CARDS):
            next_card = ONBOARDING_CARDS[curr_idx + 1]
        else:
            intent = await self._synthesize_guided_intent(run, payload)

        record = OnboardingAnswerRecord(
            card_id=payload.card_id,
            round=run.next_card.round,
            action=payload.action,
            selected_option_ids=payload.selected_option_ids,
            custom_text=payload.custom_text,
            result_next_card=next_card,
            result_intent=intent,
        )
        updated = await self.repo.save_onboarding_answer(run.run_id, record, next_card, intent)
        if updated is None:
            raise EngineError(409, 40009, "并发冲突：请刷新最新引导状态")

        completed = intent is not None
        return completed, ("intent_ready" if completed else "onboarding"), next_card, intent

    async def _parse_prompt_to_intent(
        self, prompt_text: str, *, entry_mode: EntryMode
    ) -> StoryIntent:
        if self.llm.strict_required:
            self.llm.ensure_live()
            data = await self.llm.chat_json(
                "把用户输入一句话拆解为 StoryIntent JSON："
                '{"situation":"...","tone":"冷静写实|先抑后扬|高能博弈","takeaway":"...","extra_keywords":["..."],"persona_hint":"..."}',
                prompt_text,
                max_tokens=500,
            )
            if not isinstance(data, dict) or not data.get("situation"):
                raise LLMCallError("StoryIntent 拆解未能从 LLM 获取合法结果")
            return StoryIntent(
                entry_mode=entry_mode,
                situation=str(data["situation"]),
                tone=str(data.get("tone") or "冷静写实"),
                takeaway=str(data.get("takeaway") or "体验真实选择带来的命运分岔"),
                extra_keywords=[str(x) for x in (data.get("extra_keywords") or [])][:5],
                persona_hint=str(data.get("persona_hint") or prompt_text[:40]),
            )

        kws = [w for w in ("裸辞", "辞职", "空窗期", "找工作", "创业", "校园外卖", "考研", "二战", "上岸") if w in prompt_text]
        return StoryIntent(
            entry_mode=entry_mode,
            situation=prompt_text,
            tone="冷静写实",
            takeaway="透过真实经历体验每一次岔路口抉择的连锁代价",
            extra_keywords=kws or [prompt_text[:10]],
            persona_hint=prompt_text[:60],
        )

    async def _synthesize_guided_intent(
        self, run: StoryRunEntity, last_payload: CardAnswerPayload
    ) -> StoryIntent:
        parts: list[str] = []
        for ans in run.onboarding_answers:
            if ans.custom_text:
                parts.append(ans.custom_text)
            for oid in ans.selected_option_ids:
                for card in ONBOARDING_CARDS:
                    for opt in card.options:
                        if opt.id == oid:
                            parts.append(opt.label)
        if last_payload.custom_text:
            parts.append(last_payload.custom_text)
        joined = "；".join(parts) or "站在职业与生活的交叉路口"
        return await self._parse_prompt_to_intent(joined, entry_mode="guided")

    # ============================================================
    # 2. 开局生成、帖子切片入库与预建 2 层前瞻选择树 (§11 ~ §12)
    # ============================================================

    async def stream_opening(
        self,
        run: StoryRunEntity,
        *,
        regenerate: bool = False,
        request_id: str = "req_local",
    ) -> AsyncIterator[SSEEvent]:
        if run.status in ("running", "ending_ready", "completed", "onboarding"):
            raise EngineError(409, 40009, f"当前状态 {run.status} 不允许生成开局")

        if run.status == "opening_ready" and not regenerate:
            # 幂等回放已生成的开局
            yield SSEEvent(event="status", data={"message": "正在载入已生成的开局…"})
            async for chunk in OpeningAgent.iter_text_chunks(run.opening_text or ""):
                yield SSEEvent(event="delta", data={"text": chunk})
            yield SSEEvent(
                event="done",
                data={
                    "title": run.title,
                    "opening_text": run.opening_text or "",
                    "kan_shan_greeting": run.kan_shan_greeting or "",
                    "status": "opening_ready",
                    "regenerate_remaining": max(0, self.settings.max_regenerate_count - run.regenerate_count),
                },
            )
            return

        if run.status == "opening_ready" and regenerate and run.regenerate_count >= self.settings.max_regenerate_count:
            raise EngineError(409, 40011, "开局重摇次数已用尽")

        lock_token = await self.repo.acquire_stage_lock(run.run_id, 0)
        if lock_token is None:
            raise EngineError(409, 40010, "开局正在生成中，请稍候")

        try:
            assert run.intent is not None
            sess = self._sessions.get(run.run_id)

            if sess is None:
                # 首次开局：1) 调队友 D 抓 X 篇帖子 -> 2) SlicerAgent 并发切片入池
                yield SSEEvent(event="status", data={"message": "正在向知乎检索相似真实经历…"})
                retrieval = await self.retriever.retrieve(
                    RetrievalContext(
                        run_id=run.run_id,
                        stage_index=0,
                        total_stages=run.total_stages,
                        intent=run.intent,
                    )
                )

                yield SSEEvent(
                    event="status",
                    data={
                        "message": f"已获取 {len(retrieval.posts)} 篇亲历原帖（{retrieval.breakdown_summary()}），SlicerAgent 正在按转折切片…",
                        "retrieval": {
                            "total": len(retrieval.posts),
                            "live_count": retrieval.live_count,
                            "live_cli_count": retrieval.live_cli_count,
                            "live_api_count": retrieval.live_api_count,
                            "local_corpus_count": retrieval.local_corpus_count,
                            "fallback_synthetic_count": retrieval.fallback_synthetic_count,
                        },
                    },
                )
                heads, bodies = await self.slicer_agent.slice_posts_batch(retrieval.posts)
                pool = SlicePoolManager(head_slices=heads, body_slices=bodies)
                blackboard = StoryBlackboard(
                    run_id=run.run_id,
                    intent=run.intent,
                    slice_pool=pool,
                )
                blackboard.register_posts(retrieval.posts)
                self._record_retrieval_log(blackboard, 0, "opening", retrieval)
                search_plan = retrieval.plan
            else:
                blackboard = sess.blackboard
                search_plan = sess.search_plan

            # 3) OpeningAgent 挑选最抓人的 HEAD 并固化主角锚点（重摇时严禁更改已有 protagonist）
            yield SSEEvent(event="status", data={"message": "OpeningAgent 正在构思开局悬念并锁定主角档案…"})
            protagonist, snapshot, title, opening_text, greeting = await self.opening_agent.generate_opening(
                intent=run.intent,
                slice_pool=blackboard.slice_pool,
                existing_protagonist=run.world_state.protagonist,
                regenerate_index=run.regenerate_count + (1 if regenerate else 0),
            )

            blackboard.protagonist = protagonist
            blackboard.title = title
            blackboard.opening_text = opening_text
            blackboard.kan_shan_greeting = greeting
            snapshot.total_stages = run.total_stages
            blackboard.current_snapshot = snapshot

            # 若这是首次开局（或重摇重置树根），重置任何旧预演占坑并初始化 2 层前瞻选择树
            if sess is not None:
                all_ids = sess.tree_manager.current_root.collect_descendant_ids(include_self=True)
                await sess.tree_manager.cancel_tasks_for_nodes(all_ids)
                blackboard.slice_pool.recycle_by_nodes(all_ids)

            root_node = LookaheadNode(
                node_id=f"root_{uuid4().hex[:8]}",
                parent_id=None,
                depth_from_root=0,
                choice_id="root",
                choice_label="开局起点",
                snapshot=snapshot,
                status=NodeRolloutStatus.READY,
            )
            tree_manager = LookaheadTreeManager(root=root_node)

            # 流式推送开局正文
            async for chunk in OpeningAgent.iter_text_chunks(opening_text):
                yield SSEEvent(event="delta", data={"text": chunk})

            # 开头多花一点时间提前展开后两层选择树 (Depth 1 = 3分支正文预写, Depth 2 = 最多9节点骨架)
            yield SSEEvent(event="status", data={"message": "多智能体剧组正在预演后两层命运分岔树…"})
            await self.speculative_runner.expand_to_depth(
                root_node,
                blackboard,
                tree_manager,
                max_depth=self.settings.lookahead_depth,
                max_steps=run.total_stages,
                background_depth2=False,
            )

            self._sessions[run.run_id] = RunRuntimeSession(
                blackboard=blackboard,
                tree_manager=tree_manager,
                search_plan=search_plan,
                last_recycle_info=[],
            )

            saved = await self.repo.save_opening(
                run_id=run.run_id,
                lock_token=lock_token,
                title=title,
                opening_text=opening_text,
                kan_shan_greeting=greeting,
                is_regenerate=regenerate,
                protagonist=protagonist if run.world_state.protagonist is None else None,
            )
            if not saved:
                yield SSEEvent(
                    event="error",
                    data={"code": 40009, "message": "局状态已变更，开局落库失败", "request_id": request_id},
                )
                return

            updated_run = await self.repo.get_run(run.run_id)
            regen_cnt = updated_run.regenerate_count if updated_run else 0
            yield SSEEvent(
                event="done",
                data={
                    "title": title,
                    "opening_text": opening_text,
                    "kan_shan_greeting": greeting,
                    "status": "opening_ready",
                    "regenerate_remaining": max(0, self.settings.max_regenerate_count - regen_cnt),
                },
            )
        finally:
            await self.repo.release_stage_lock(run.run_id, 0, lock_token)

    async def confirm_opening(self, run: StoryRunEntity) -> StoryRunEntity:
        if run.status == "running" and run.current_stage == 1:
            st1 = await self.repo.get_stage_detail(run.run_id, 1)
            if st1 is None or st1.stage_status != "chosen":
                return run
        confirmed = await self.repo.confirm_opening(run.run_id)
        if confirmed is None:
            raise EngineError(409, 40009, "当前状态不允许确认开局（或正在重摇中）")
        return confirmed

    # ============================================================
    # 3. 剧情推演（0 延迟读取前瞻树）与抉择剪枝回收 (§13 ~ §14)
    # ============================================================

    async def stream_stage(
        self,
        run: StoryRunEntity,
        stage_index: int,
        *,
        request_id: str = "req_local",
    ) -> AsyncIterator[SSEEvent]:
        if stage_index < 1 or stage_index > run.total_stages:
            raise EngineError(400, 10001, f"stage_index 越界: {stage_index}")

        # 1. 若该幕已落库（ready / chosen），直接按契约回放
        existing = await self.repo.get_stage_detail(run.run_id, stage_index)
        if existing is not None:
            yield SSEEvent(
                event="status",
                data={"stage": stage_index, "phase": "writing", "message": "正在载入本段剧情…"},
            )
            async for chunk in NarratorAgent.iter_text_chunks(existing.narrative_text):
                yield SSEEvent(event="delta", data={"stage": stage_index, "text": chunk})
            yield SSEEvent(
                event="choices",
                data={
                    "stage": stage_index,
                    "kan_shan_comment": existing.kan_shan_comment or "",
                    "allow_custom_input": existing.allow_custom_input,
                    "choices": [c.model_dump() for c in existing.choices],
                },
            )
            yield SSEEvent(
                event="done",
                data={
                    "stage": stage_index,
                    "stage_status": existing.stage_status,
                    "narrative_text": existing.narrative_text,
                    "chosen_choice_id": existing.chosen_choice_id,
                    "chosen_label": existing.chosen_label,
                },
            )
            return

        if run.status != "running" or stage_index != run.current_stage:
            raise EngineError(409, 40009, f"状态冲突：当前为 {run.status} / stage={run.current_stage}")

        lock_token = await self.repo.acquire_stage_lock(run.run_id, stage_index)
        if lock_token is None:
            raise EngineError(409, 40010, "该步剧情正在推演中")

        try:
            sess = await self._ensure_runtime_session(run)
            root = sess.tree_manager.current_root

            yield SSEEvent(
                event="status",
                data={"stage": stage_index, "phase": "searching", "message": "正在对齐前瞻选择树与切片状态…"},
            )

            # 若素材池可用切片极少且未到结尾，主动调队友 D / 知乎开放平台补抓新帖并切片入池
            perc = self.perception.perceive(
                root.snapshot,
                sess.blackboard.slice_pool,
                max_steps=run.total_stages,
            )
            if (
                perc.need_bridge_or_refetch
                and sess.blackboard.slice_pool.stats()["available"] < 3
                and sess.blackboard.dynamic_refetch_count < self.settings.max_dynamic_refetches
            ):
                queries = self.director_agent.build_story_aware_queries(
                    root.snapshot, perc, sess.blackboard.intent, "局中素材余量不足"
                )
                await self._dynamic_refetch_for_blackboard(
                    sess.blackboard, root.snapshot, queries, "low_inventory"
                )
                if sess.blackboard.retrieval_logs:
                    last_log = sess.blackboard.retrieval_logs[-1]
                    yield SSEEvent(
                        event="status",
                        data={
                            "stage": stage_index,
                            "phase": "searching",
                            "message": f"局中补充检索完成（{last_log['summary']}）",
                            "retrieval": last_log,
                        },
                    )

            # 确保 current_root 下有 Depth=1 选项（并将下层正文预生成与 Depth=2 放到后台）
            if not root.children:
                await self.speculative_runner.expand_to_depth(
                    root,
                    sess.blackboard,
                    sess.tree_manager,
                    max_depth=self.settings.lookahead_depth,
                    max_steps=run.total_stages,
                    background_depth2=True,
                    background_narratives=True,
                )

            # 读取已预生成好的剧情正文（第 1 步直接调用 NarratorAgent 生成实景冲突衔接，第 2+ 步直接 0 延迟读取晋升节点正文！）
            if stage_index == 1 and not root.pregenerated_narrative:
                assert sess.blackboard.protagonist is not None
                narrative_text, kan_shan_comment = await self.narrator_agent.compose_opening_stage_bridge(
                    protagonist=sess.blackboard.protagonist,
                    intent=sess.blackboard.intent,
                    opening_text=sess.blackboard.opening_text,
                    slice_pool=sess.blackboard.slice_pool,
                )
            else:
                narrative_text = root.pregenerated_narrative or (
                    f"顺着你的决定往前迈出这一步，周围的人和眼前的账本很快给出了最直接的回响。"
                )
                kan_shan_comment = root.kan_shan_comment or "这一步走出去，后面的分岔已经悄悄长出来了。"

            await self.speculative_runner.verify_and_repair_lookahead_children(
                root, sess.blackboard, narrative_text
            )
            choices = [
                ChoiceOption(id=child.choice_id, label=child.choice_label, hint=child.choice_hint)
                for child in root.children
            ]
            # 兜底防空选项：万一极端情况下无子节点，提供一个平稳过渡项确保流程不断裂
            if not choices:
                choices = [
                    ChoiceOption(
                        id="c1",
                        label="顺着当前的节奏把这一段路走扎实，迎接最终结果",
                        hint="收束推进",
                    )
                ]

            yield SSEEvent(
                event="status",
                data={"stage": stage_index, "phase": "writing", "message": "刘看山正在为你展开这一程…"},
            )
            async for chunk in NarratorAgent.iter_text_chunks(narrative_text):
                yield SSEEvent(event="delta", data={"stage": stage_index, "text": chunk})

            yield SSEEvent(
                event="choices",
                data={
                    "stage": stage_index,
                    "kan_shan_comment": kan_shan_comment,
                    "allow_custom_input": True,
                    "choices": [c.model_dump() for c in choices],
                },
            )

            # 提取本步实际引用的知乎原帖记录（第 2 步起对应当前晋升根节点的 bound_slice；第 1 步对应开局最佳 hook）
            used_sources: list[ZhihuPostRef] = []
            if root.bound_slice_id:
                cap = sess.blackboard.slice_pool.get_slice(root.bound_slice_id)
                if cap and cap.source_post_id in sess.blackboard.raw_posts_map:
                    used_sources.append(sess.blackboard.raw_posts_map[cap.source_post_id])

            saved = await self.repo.save_stage_result(
                StageSaveInput(
                    run_id=run.run_id,
                    stage_index=stage_index,
                    search_plan=sess.search_plan,
                    narrative_text=narrative_text,
                    kan_shan_comment=kan_shan_comment,
                    allow_custom_input=True,
                    choices=choices,
                ),
                lock_token=lock_token,
                sources=used_sources,
            )
            if not saved:
                yield SSEEvent(
                    event="error",
                    data={"code": 40010, "message": "落库锁已过期或被抢占", "request_id": request_id},
                )
                return

            yield SSEEvent(
                event="done",
                data={
                    "stage": stage_index,
                    "stage_status": "ready",
                    "narrative_text": narrative_text,
                    "chosen_choice_id": None,
                    "chosen_label": None,
                },
            )
        finally:
            await self.repo.release_stage_lock(run.run_id, stage_index, lock_token)

    async def choose_stage(
        self,
        run: StoryRunEntity,
        stage_index: int,
        *,
        choice_id: str,
        custom_text: str | None,
        ask_response: dict[str, Any] | None = None,
    ) -> dict:
        if stage_index < 1 or stage_index > run.total_stages:
            raise EngineError(400, 10001, f"stage_index 越界: {stage_index}")

        stage = await self.repo.get_stage_detail(run.run_id, stage_index)
        if stage is not None and stage.stage_status == "chosen":
            if stage.chosen_choice_id == choice_id and (stage.custom_text or None) == (custom_text or None):
                return {
                    "run_id": run.run_id,
                    "accepted_stage": stage_index,
                    "next_action": "ending" if run.status == "ending_ready" else "next_stage",
                    "next_stage": None if run.status == "ending_ready" else run.current_stage,
                    "status": run.status,
                }
            raise EngineError(409, 40009, "本步已做出过不同选择")

        if run.status != "running" or stage_index != run.current_stage or stage is None or stage.stage_status != "ready":
            raise EngineError(409, 40009, "当前状态不允许做选择")

        # 校验 choice_id 与 custom_text
        if choice_id == "custom":
            if not stage.allow_custom_input:
                raise EngineError(400, 10001, "当前不支持自定义输入")
            cleaned_custom = (custom_text or "").strip()
            if not (1 <= len(cleaned_custom) <= 200):
                raise EngineError(400, 10001, "custom_text 必填 1~200 字")
            chosen_label = cleaned_custom
        else:
            if custom_text is not None:
                raise EngineError(400, 10001, "选择预设项时 custom_text 必须为 null")
            matched = next((c for c in stage.choices if c.id == choice_id), None)
            if matched is None:
                raise EngineError(400, 10001, f"选项 {choice_id} 不存在")
            chosen_label = matched.label
            cleaned_custom = None

        sess = await self._ensure_runtime_session(run)

        # 【核心】：执行剪枝未选子树 + 取消协程 + 切片 GC 回收回池 + 提交选中切片
        # 若只有兜底选项且树中无对应子节点，按自定义分支容错推进
        effective_choice_id = (
            choice_id
            if (choice_id == "custom" or sess.tree_manager.find_child_by_choice_id(choice_id) is not None)
            else "custom"
        )
        prune_res = await self.pruner_gc.select_branch_and_prune(
            tree_manager=sess.tree_manager,
            blackboard=sess.blackboard,
            choice_id=effective_choice_id,
            custom_text=chosen_label if effective_choice_id == "custom" else cleaned_custom,
            step_index=stage_index,
            max_steps=run.total_stages,
        )
        sess.last_recycle_info = prune_res.recycled_slice_ids

        if ask_response is not None:
            parsed_ask = AskUserResponsePayload.model_validate(ask_response)
            self.record_ask_user_answer(run, phase="pre_choice", ask_payload=parsed_ask)

        # 触发终局或继续向后滑窗生长 2 层前瞻树
        is_ending = prune_res.should_end or stage_index >= run.total_stages
        if not is_ending:
            await self.speculative_runner.expand_to_depth(
                sess.tree_manager.current_root,
                sess.blackboard,
                sess.tree_manager,
                max_depth=self.settings.lookahead_depth,
                max_steps=run.total_stages,
                background_depth2=True,
                background_narratives=True,
            )

        next_status = "ending_ready" if is_ending else "running"
        next_stage_val = None if is_ending else stage_index + 1
        db_next_stage = stage_index if is_ending else stage_index + 1

        ok = await self.repo.record_choice(
            run_id=run.run_id,
            stage_index=stage_index,
            choice_id=choice_id,
            label=chosen_label,
            custom_text=cleaned_custom,
            next_world_state=sess.blackboard.to_world_state(),
            next_status=next_status,
            next_current_stage=db_next_stage,
        )
        if not ok:
            raise EngineError(409, 40009, "并发选择冲突，请刷新状态")

        return {
            "run_id": run.run_id,
            "accepted_stage": stage_index,
            "next_action": "ending" if is_ending else "next_stage",
            "next_stage": next_stage_val,
            "status": next_status,
        }

    # ============================================================
    # 4. 结局收束与全剧知乎原帖溯源揭晓 (§15)
    # ============================================================

    async def stream_ending(
        self,
        run: StoryRunEntity,
        *,
        request_id: str = "req_local",
    ) -> AsyncIterator[SSEEvent]:
        if run.status == "completed":
            yield SSEEvent(event="status", data={"message": "正在载入结局与知乎原帖溯源…"})
            async for chunk in NarratorAgent.iter_text_chunks(run.ending_text or ""):
                yield SSEEvent(event="delta", data={"text": chunk})
            sources = await self.repo.get_run_sources(run.run_id)
            yield SSEEvent(
                event="source_summary",
                data={
                    "kan_shan_closing": run.kan_shan_closing or "",
                    "stages": [g.model_dump() for g in sources],
                },
            )
            yield SSEEvent(
                event="done",
                data={"ending_text": run.ending_text or "", "status": "completed"},
            )
            return

        if run.status != "ending_ready":
            raise EngineError(409, 40009, f"当前状态 {run.status} 尚未到达结局阶段")

        lock_token = await self.repo.acquire_stage_lock(run.run_id, 99)
        if lock_token is None:
            raise EngineError(409, 40010, "结局正在收束生成中")

        try:
            sess = await self._ensure_runtime_session(run)
            yield SSEEvent(event="status", data={"message": "NarratorAgent 正在汇总全剧因果与知乎真实原帖…"})

            assert sess.blackboard.protagonist is not None
            ending_text, kan_shan_closing = await self.narrator_agent.generate_ending(
                protagonist=sess.blackboard.protagonist,
                intent=sess.blackboard.intent,
                episodic_log=sess.blackboard.episodic_log,
                termination_reason=sess.tree_manager.current_root.ending_reason,
            )
            sess.blackboard.ending_text = ending_text
            sess.blackboard.kan_shan_closing = kan_shan_closing

            # 补齐整局溯源（融合 repo 与黑板中所有已 COMMITTED 切片的知乎原帖）
            repo_sources = await self.repo.get_run_sources(run.run_id)
            bb_sources = sess.blackboard.to_stage_source_groups()
            merged_by_stage = {g.stage_index: g for g in repo_sources}
            for bg in bb_sources:
                if bg.stage_index not in merged_by_stage:
                    merged_by_stage[bg.stage_index] = bg
                else:
                    existing_cids = {p.content_id for p in merged_by_stage[bg.stage_index].posts}
                    for post_card in bg.posts:
                        if post_card.content_id not in existing_cids:
                            merged_by_stage[bg.stage_index].posts.append(post_card)
                            existing_cids.add(post_card.content_id)
                    if bg.chosen_label and not merged_by_stage[bg.stage_index].chosen_label:
                        merged_by_stage[bg.stage_index].chosen_label = bg.chosen_label
            sources = [merged_by_stage[idx] for idx in sorted(merged_by_stage.keys())]

            async for chunk in NarratorAgent.iter_text_chunks(ending_text):
                yield SSEEvent(event="delta", data={"text": chunk})

            saved = await self.repo.save_ending(
                run_id=run.run_id,
                lock_token=lock_token,
                ending_text=ending_text,
                kan_shan_closing=kan_shan_closing,
            )
            if not saved:
                yield SSEEvent(
                    event="error",
                    data={"code": 40009, "message": "结局落库状态冲突", "request_id": request_id},
                )
                return

            yield SSEEvent(
                event="source_summary",
                data={
                    "kan_shan_closing": kan_shan_closing,
                    "stages": [g.model_dump() for g in sources],
                },
            )
            yield SSEEvent(
                event="done",
                data={"ending_text": ending_text, "status": "completed"},
            )
        finally:
            await self.repo.release_stage_lock(run.run_id, 99, lock_token)

    @staticmethod
    def _record_retrieval_log(
        blackboard: StoryBlackboard,
        stage_index: int,
        reason: str,
        retrieval: Any,
    ) -> dict[str, Any]:
        entry = {
            "stage_index": stage_index,
            "reason": reason,
            "queries": list(retrieval.plan.queries),
            "total": len(retrieval.posts),
            "live_count": retrieval.live_count,
            "live_cli_count": retrieval.live_cli_count,
            "live_api_count": retrieval.live_api_count,
            "local_corpus_count": retrieval.local_corpus_count,
            "fallback_synthetic_count": retrieval.fallback_synthetic_count,
            "summary": retrieval.breakdown_summary(),
        }
        blackboard.retrieval_logs.append(entry)
        return entry

    async def _dynamic_refetch_for_blackboard(
        self,
        blackboard: StoryBlackboard,
        snapshot: StorySnapshot,
        queries: list[str],
        reason: str,
    ) -> int:
        """
        高优先级动态补抓：结合已生成故事与动态拟定 Query 临时去知乎搜新帖并切片入池。
        注意：调用前不持有 pool_lock，仅在最终注入 SlicePoolManager 时短暂加锁。
        """
        blackboard.dynamic_refetch_count += 1
        used_ids = list(blackboard.raw_posts_map.keys())
        world_state = WorldState(
            protagonist=blackboard.protagonist,
            established_facts=[f"第{e.step_index}步：{e.chosen_label}" for e in blackboard.episodic_log],
            inventory_or_clues=sorted(snapshot.active_tags),
            summary_so_far=snapshot.summary_so_far,
        )
        retrieval = await self.retriever.retrieve(
            RetrievalContext(
                run_id=blackboard.run_id,
                stage_index=snapshot.step_count + 1,
                total_stages=self.settings.default_total_stages,
                intent=blackboard.intent,
                opening_text=blackboard.opening_text,
                world_state=world_state,
                last_choice_label=(
                    blackboard.episodic_log[-1].chosen_label
                    if blackboard.episodic_log
                    else None
                ),
                exclude_content_ids=used_ids,
                custom_queries=queries,
                retrieval_reason=reason,
            )
        )
        self._record_retrieval_log(blackboard, snapshot.step_count + 1, reason, retrieval)
        new_posts = blackboard.register_posts(retrieval.posts)
        if not new_posts:
            return 0
        heads, bodies = await self.slicer_agent.slice_posts_batch(new_posts)
        sess = self._sessions.get(blackboard.run_id)
        if sess is not None:
            async with sess.tree_manager.pool_lock:
                blackboard.slice_pool.add_slices(heads, bodies)
        else:
            blackboard.slice_pool.add_slices(heads, bodies)
        return len(bodies)

    async def _refetch_more_slices(self, run: StoryRunEntity, sess: RunRuntimeSession) -> None:
        """兼容旧调用入口：委派给动态补抓方法。"""
        queries = self.director_agent.build_story_aware_queries(
            sess.tree_manager.current_root.snapshot,
            self.perception.perceive(
                sess.tree_manager.current_root.snapshot,
                sess.blackboard.slice_pool,
                max_steps=run.total_stages,
            ),
            sess.blackboard.intent,
            "局中补抓",
        )
        await self._dynamic_refetch_for_blackboard(
            sess.blackboard,
            sess.tree_manager.current_root.snapshot,
            queries,
            "low_inventory",
        )

    async def _ensure_runtime_session(self, run: StoryRunEntity) -> RunRuntimeSession:
        """若进程重启或仅从 Repository 恢复存档，重建运行时黑板与前瞻树。"""
        if run.run_id in self._sessions:
            return self._sessions[run.run_id]

        assert run.intent is not None
        retrieval = await self.retriever.retrieve(
            RetrievalContext(
                run_id=run.run_id,
                stage_index=run.current_stage,
                total_stages=run.total_stages,
                intent=run.intent,
                opening_text=run.opening_text or "",
                world_state=run.world_state,
            )
        )
        heads, bodies = await self.slicer_agent.slice_posts_batch(retrieval.posts)
        pool = SlicePoolManager(head_slices=heads, body_slices=bodies)
        blackboard = StoryBlackboard(
            run_id=run.run_id,
            intent=run.intent,
            title=run.title,
            opening_text=run.opening_text or "",
            kan_shan_greeting=run.kan_shan_greeting or "",
            protagonist=run.world_state.protagonist,
            slice_pool=pool,
        )
        blackboard.register_posts(retrieval.posts)

        root = LookaheadNode(
            node_id=f"recovered_{uuid4().hex[:8]}",
            parent_id=None,
            depth_from_root=0,
            choice_id="root",
            choice_label="恢复节点",
            snapshot=blackboard.current_snapshot,
            status=NodeRolloutStatus.READY,
        )
        tree = LookaheadTreeManager(root)
        sess = RunRuntimeSession(
            blackboard=blackboard,
            tree_manager=tree,
            search_plan=retrieval.plan,
            last_recycle_info=[],
        )
        self._sessions[run.run_id] = sess
        return sess

    async def build_ask_user_questions(
        self,
        run: StoryRunEntity,
        *,
        phase: str,
        choice_id: str | None = None,
    ) -> dict[str, Any]:
        """为原版 SSE 引擎生成与 AskUserQuestion 协议对齐的反问卡片。"""
        if phase == "pre_opening":
            sit = run.intent.situation[:36] if run.intent else "这段未知经历"
            if self.llm.strict_required:
                self.llm.ensure_live()
                data = await self.llm.chat_json(
                    "你是《人生岔路口》向导助手，返回开场前确认卡片 JSON："
                    '{"question":"...","options":[{"label":"贴合原事件","description":"..."},{"label":"强化成长线","description":"..."},{"label":"突出逆风翻盘","description":"..."}]}',
                    f"主题处境：{sit}\n请生成 1 条简洁口语问句和 3 个基调描述。",
                    temperature=0.4,
                    max_tokens=400,
                )
                if not isinstance(data, dict) or not data.get("question") or not isinstance(data.get("options"), list):
                    raise LLMCallError("AskUser pre_opening 未能从 LLM 获取合法 JSON")
                opts = [
                    AskUserOption(
                        label=str(o.get("label") or "")[:16],
                        description=str(o.get("description") or "")[:40],
                    )
                    for o in data["options"]
                    if isinstance(o, dict) and o.get("label")
                ][:3]
                if len(opts) < 2:
                    raise LLMCallError("AskUser pre_opening LLM 选项不足 2 个")
                req = AskUserRequestSchema(
                    requestId=f"pregen-{run.run_id}",
                    questions=[
                        AskUserQuestionItem(
                            question=str(data["question"])[:60],
                            header="故事基调",
                            options=opts,
                        )
                    ],
                )
                return {"request": req.model_dump(), "phase": phase, "source": "backend_llm"}

            req = AskUserRequestSchema(
                requestId=f"pregen-{run.run_id}",
                questions=[
                    AskUserQuestionItem(
                        question=f"准备围绕「{sit}」展开开局，这次你想先定什么叙事基调？",
                        header="故事基调",
                        options=[
                            AskUserOption(label="贴合原事件", description="保持写实克制，直面真实代价"),
                            AskUserOption(label="强化成长线", description="突出尝试、调整与个人蜕变"),
                            AskUserOption(label="突出逆风翻盘", description="强化困境之后的转机与破局"),
                        ],
                    )
                ],
            )
            return {"request": req.model_dump(), "phase": phase, "source": "backend_contextual"}

        if phase == "pre_choice":
            sess = self._sessions.get(run.run_id)
            child = (
                sess.tree_manager.find_child_by_choice_id(choice_id)
                if sess is not None and choice_id
                else None
            )
            if self.llm.strict_required:
                self.llm.ensure_live()
                if child is not None and child.pregenerated_ask_request is not None:
                    return {"request": child.pregenerated_ask_request, "phase": phase, "source": "backend_llm_cached"}
                label = child.choice_label if child else "这一步"
                snap_summary = sess.tree_manager.current_root.snapshot.summary_so_far[-280:] if sess else ""
                data = await self.llm.chat_json(
                    "你是《人生岔路口》向导，生成抉择前反问卡片 JSON："
                    '{"question":"...","options":[{"label":"4~12字姿态","description":"10~24字倾向"},{"label":"4~12字姿态","description":"10~24字倾向"}]}',
                    f"前情：{snap_summary}\n待确认选项：{label}",
                    temperature=0.45,
                    max_tokens=400,
                )
                if not isinstance(data, dict) or not data.get("question") or not isinstance(data.get("options"), list):
                    raise LLMCallError("AskUser pre_choice 未能从 LLM 获取合法 JSON")
                opts = [
                    AskUserOption(
                        label=str(o.get("label") or "")[:16],
                        description=str(o.get("description") or "")[:40],
                    )
                    for o in data["options"]
                    if isinstance(o, dict) and o.get("label")
                ][:2]
                if len(opts) < 2:
                    raise LLMCallError("AskUser pre_choice LLM 选项不足 2 个")
                opts.append(AskUserOption(label="再想想", description="回到当前选项，重新考虑"))
                req = AskUserRequestSchema(
                    requestId=f"choice-{run.run_id}-{run.current_stage}-{choice_id or 'c1'}",
                    questions=[
                        AskUserQuestionItem(
                            question=str(data["question"])[:70],
                            header="抉择姿态",
                            options=opts,
                        )
                    ],
                )
                req_dict = req.model_dump()
                if child is not None:
                    child.pregenerated_ask_request = req_dict
                return {"request": req_dict, "phase": phase, "source": "backend_llm"}

            label = child.choice_label if child else "这一步"
            hint = (child.choice_hint if child and child.choice_hint else "按所选方向推进剧情")
            req = AskUserRequestSchema(
                requestId=f"choice-{run.run_id}-{run.current_stage}-{choice_id or 'c1'}",
                questions=[
                    AskUserQuestionItem(
                        question=f"你选择了「{label}」，准备以怎样的心态推进这一步？",
                        header="抉择姿态",
                        options=[
                            AskUserOption(label="果断落实", description=hint),
                            AskUserOption(label="留有余地、边走边看", description="先试探真实反馈，再决定后续是否加码"),
                            AskUserOption(label="再想想", description="回到当前选项，重新考虑"),
                        ],
                    )
                ],
            )
            return {"request": req.model_dump(), "phase": phase, "source": "backend_contextual"}

        raise EngineError(400, 10001, f"不支持的 AskUser 阶段: {phase}")

    def record_ask_user_answer(
        self,
        run: StoryRunEntity,
        *,
        phase: str,
        ask_payload: AskUserResponsePayload,
    ) -> dict[str, Any]:
        """将用户在 AskUser 卡片上的态度或补充背景落入黑板记忆与 Intent。"""
        if ask_payload.dismissed:
            return {"accepted": True, "notes_added": 0}
        notes: list[str] = []
        for val in ask_payload.answers.values():
            items = val if isinstance(val, list) else [val]
            for item in items:
                txt = str(item).strip()
                if txt and txt not in ("再想想", "确认走这条路", "贴合原事件"):
                    notes.append(txt)
        if ask_payload.response and ask_payload.response.strip():
            notes.append(ask_payload.response.strip())
        if not notes:
            return {"accepted": True, "notes_added": 0}

        joined = "；".join(notes)[:120]
        if phase == "pre_opening" and run.intent is not None:
            run.intent.tone = f"{run.intent.tone}（{joined[:24]}）"
        sess = self._sessions.get(run.run_id)
        if sess is not None:
            sess.blackboard.user_ask_notes.append(joined)
            sess.blackboard.current_snapshot.summary_so_far = (
                sess.blackboard.current_snapshot.summary_so_far + f"\n玩家心态/补充：{joined}"
            ).strip()[-1200:]
            sess.tree_manager.current_root.snapshot.summary_so_far = (
                sess.tree_manager.current_root.snapshot.summary_so_far + f"\n玩家心态/补充：{joined}"
            ).strip()[-1200:]
        return {"accepted": True, "notes_added": len(notes)}
