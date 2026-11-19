"""主 Agent 中枢：唯一持有全局状态，调度新一代 Multi-Agent 故事生成与校验流水线。

核心流程：
1. MainAgent 记录用户期望主题、题材基调、时长 -> 折算目标分支数 (BudgetPlan)
2. 首次检索仅拉取 5 篇原帖（不直接切片）-> 筛选 Top 3 -> 各生成 1 个开头 -> 展示给读者挑选【定基文】
3. 故事收集循环：每入选 1 篇原帖就调用 Catch 转折点子 Agent (estimate) + 完整性判断 Tool；
   若转折点数（数字）或叙事完整性（Agent）未达标 -> 续集搜索词生成 Agent 补搜不重复 Top 1 续集（带熔断）
4. 主人公原型抽取子 Agent（定基文）-> 改写子 Agent（严守原型防 OOC）-> 语言润色子 Agent（对齐题材基调）
   -> Catch 转折点子 Agent（extract 精抽有序分支点三要素）
5. 互动游玩循环：每到分支点生成 3 个选项 -> 故事时间线与上下文逻辑校验子 Agent 把关修复 -> 读者抉择
   -> 续写子 Agent 承接选择续写至下一分支点 -> 直到全部分支经历完毕收束因果大结局
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, AsyncIterator

from .compose_agent import _de_ai, _split_pages
from .genre_prompts import select_genre
from .models import (
    BudgetPlan,
    Choice,
    EventRecord,
    Intent,
    PersonRecord,
    StageKind,
    StoryNode,
    StoryRun,
    StoryTree,
    TimelineRecord,
    utc_now,
)
from .pipeline import (
    BranchPoint,
    ContinuityContext,
    OpeningCandidate,
    OpeningSelectorAgent,
    PolishAgent,
    ProtagonistExtractorAgent,
    ProtagonistPrototype,
    RawPostItem,
    RewriteAgent,
    SequelQueryAgent,
    StoryBlueprint,
    StoryCompletenessTool,
    StoryValidatorAgent,
    TimelineEventRecord,
    TurningPointCatcherAgent,
    ContinuationWriterAgent,
)
from .search_agent import search_initial_top3_posts, search_sequel_top1_post
from app.engine.agents.base_agent import LLMGateway, normalize_narrative_paragraphs

logger = logging.getLogger("app.core.main")

_TREE_WINDOW = 1
DEFAULT_MAX_SEQUEL_ROUNDS = 4


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


class MainAgent:
    """主 Agent：无 Web 框架依赖，持有全局状态并串联各无状态子 Agent。"""

    def __init__(
        self,
        *,
        llm: LLMGateway | None = None,
        max_sequel_rounds: int = DEFAULT_MAX_SEQUEL_ROUNDS,
    ) -> None:
        self.llm = llm
        self.max_sequel_rounds = max(1, max_sequel_rounds)
        self.opening_selector = OpeningSelectorAgent(llm)
        self.turning_point_agent = TurningPointCatcherAgent(llm)
        self.completeness_tool = StoryCompletenessTool(llm)
        self.sequel_query_agent = SequelQueryAgent(llm)
        self.protagonist_agent = ProtagonistExtractorAgent(llm)
        self.rewrite_agent = RewriteAgent(llm)
        self.polish_agent = PolishAgent(llm)
        self.validator_agent = StoryValidatorAgent(llm)
        self.continuation_agent = ContinuationWriterAgent(llm, validator=self.validator_agent)
        # run_id -> {content_id: RawPostItem}，用于在定基文确定前保留首次 Top 3 原帖全文
        self._candidate_posts: dict[str, dict[str, RawPostItem]] = {}

    # ---------------- 建局 / Intent ----------------

    def create_run(
        self,
        intent: Intent,
        *,
        entry_mode: str = "guided",
        user_id: str | None = None,
        anon_token: str | None = None,
    ) -> StoryRun:
        run_id = _new_id("run")
        resolved_genre = select_genre(intent).genre_id
        normalized_intent = intent.model_copy(update={"genre": resolved_genre})
        budget = BudgetPlan.from_duration(normalized_intent.duration_estimate)
        run = StoryRun(
            run_id=run_id,
            entry_mode=entry_mode,
            user_id=user_id,
            anon_token=anon_token,
            title=normalized_intent.theme[:24] or "一段人生岔路口",
            intent=normalized_intent,
            budget=budget,
            status="opening",
        )
        run.tree = StoryTree(run_id=run_id, depth_limit=_TREE_WINDOW)
        return run

    def set_intent(self, run: StoryRun, intent: Intent) -> None:
        resolved_genre = select_genre(intent).genre_id
        normalized_intent = intent.model_copy(update={"genre": resolved_genre})
        run.intent = normalized_intent
        run.budget = BudgetPlan.from_duration(normalized_intent.duration_estimate)
        run.updated_at = utc_now()

    # ---------------- 开局锚定：浇死身份承重墙 ----------------

    def _anchor_opening(self, run: StoryRun) -> None:
        """开局初始化身份锚，保持第二人称与主角表结构。"""
        assert run.intent is not None
        intent = run.intent
        hint = intent.protagonist_hint or {}
        anchor = run.ledger.anchor
        anchor.protagonist_name = hint.get("name") or anchor.protagonist_name or "林舟"
        anchor.gender = hint.get("gender") or anchor.gender or self._infer_gender(intent.theme)
        anchor.age = hint.get("age") or anchor.age or "26岁"
        anchor.background = hint.get("background") or anchor.background or ""
        anchor.identity = hint.get("identity") or anchor.identity or ""
        anchor.world = intent.world
        anchor.person = "second"
        anchor.factual_source_only = True
        if not run.ledger.persons:
            run.ledger.persons.append(PersonRecord(
                person_id="p-protagonist",
                name=anchor.protagonist_name,
                role="主角",
                gender=anchor.gender,
                age=anchor.age,
                background=anchor.background,
                identity=anchor.identity,
                locked=True,
                path_scope="shared",
            ))

    def _apply_prototype_to_ledger(self, run: StoryRun, proto: ProtagonistPrototype) -> None:
        assert run.intent is not None
        anchor = run.ledger.anchor
        anchor.protagonist_name = proto.name
        anchor.gender = proto.gender
        anchor.age = proto.age
        anchor.background = proto.background
        anchor.identity = proto.identity
        anchor.world = run.intent.world
        anchor.person = "second"
        anchor.factual_source_only = True

        run.ledger.persons = [
            PersonRecord(
                person_id="p-protagonist",
                name=proto.name,
                role="主角",
                gender=proto.gender,
                age=proto.age,
                background=proto.background,
                identity=proto.identity,
                traits=list(proto.personality_traits),
                observed_behaviors=[proto.decision_style] if proto.decision_style else [],
                locked=True,
                path_scope="shared",
            )
        ]

    @staticmethod
    def _infer_gender(theme: str) -> str:
        text = theme or ""
        if any(w in text for w in ("她", "女生", "女性")):
            return "女"
        if any(w in text for w in ("他", "男生", "男性")):
            return "男"
        return "不指定"

    # ---------------- 阶段 2：首次搜 5 篇 -> Top 3 -> 3 个开头 ----------------

    async def prepare_openings(self, run: StoryRun) -> list[OpeningCandidate]:
        """首次只搜 5 篇原帖（不直接切片），筛选 Top 3 并各生成 1 个开头供读者挑选定基文。"""
        assert run.intent is not None
        self._anchor_opening(run)

        fetched_posts, top3_posts, _meta = await search_initial_top3_posts(
            run.intent, fetch_count=5, top_k=3
        )
        self._candidate_posts[run.run_id] = {
            p.content_id: p for p in [*fetched_posts, *top3_posts] if p.content_id
        }
        candidates = await self.opening_selector.generate_three_openings(top3_posts, run.intent)

        run.blueprint = StoryBlueprint(opening_candidates=candidates)
        run.status = "selecting_opening"
        run.updated_at = utc_now()
        return candidates

    # ---------------- 阶段 3~4：选定定基文 -> 收集循环 -> 改写润色 -> 抓分支点 ----------------

    async def confirm_opening_stream(
        self,
        run: StoryRun,
        opening_id: str,
    ) -> AsyncIterator[dict[str, Any]]:
        """选定开头锁定【定基文】，按 SSE 事件流实时推进完整性补全、防 OOC 改写、润色与分支点抓取。"""
        assert run.intent is not None
        if run.blueprint is None or not run.blueprint.opening_candidates:
            yield {
                "event": "progress",
                "data": {"stage": "prepare_openings", "progress": 5, "message": "正在首次检索 5 篇原帖并筛选 Top 3 开头…"},
            }
            await self.prepare_openings(run)

        assert run.blueprint is not None
        cand = next(
            (c for c in run.blueprint.opening_candidates if c.opening_id == opening_id),
            None,
        )
        if cand is None:
            raise KeyError(f"开场候选不存在: {opening_id}")

        post_map = self._candidate_posts.get(run.run_id, {})
        base_post = post_map.get(cand.source_post_id) or RawPostItem(
            content_id=cand.source_post_id or f"base-{uuid.uuid4().hex[:6]}",
            title=cand.title,
            author_name=str(cand.source_ref.get("author_name") or ""),
            url=str(cand.source_ref.get("url") or ""),
            content_text=cand.opening_text,
            story_signal=cand.hook_tension,
            retrieval_source=str(cand.source_ref.get("retrieval_source") or "local_corpus"),
        )

        run.opening_id = opening_id
        run.title = cand.title or run.title
        run.blueprint.selected_opening_id = opening_id
        run.blueprint.base_post = base_post
        collected_posts: list[RawPostItem] = [base_post]
        run.blueprint.collected_posts = collected_posts
        run.blueprint.completeness_history = []
        run.blueprint.sequel_queries_history = []
        run.blueprint.needs_llm_bridge = False

        yield {
            "event": "progress",
            "data": {
                "stage": "base_post_locked",
                "progress": 12,
                "message": f"已锁定定基文《{base_post.title[:22] or cand.title}》，开始故事完整性检测…",
                "detail": {"base_post_id": base_post.content_id},
            },
        }

        target_branch_count = run.budget.target_nodes
        for round_idx in range(self.max_sequel_rounds + 1):
            estimate = await self.turning_point_agent.estimate_turning_points(
                collected_posts, run.intent
            )
            verdict = await self.completeness_tool.evaluate(
                collected_posts, estimate, target_branch_count, run.intent
            )
            run.blueprint.completeness_history.append(verdict)
            yield {
                "event": "progress",
                "data": {
                    "stage": "completeness_check",
                    "progress": min(48, 18 + round_idx * 8),
                    "message": (
                        f"完整性检验（第 {round_idx + 1} 次）：转折点 {verdict.detected_turning_points}/{verdict.target_branch_count}，"
                        f"有效字数 {verdict.effective_chars} -> {'达标' if verdict.is_complete else '需继续补全'}"
                    ),
                    "detail": verdict.model_dump(mode="json"),
                },
            }

            if verdict.is_complete:
                break

            if round_idx >= self.max_sequel_rounds:
                run.blueprint.needs_llm_bridge = True
                yield {
                    "event": "progress",
                    "data": {
                        "stage": "sequel_cap_reached",
                        "progress": 50,
                        "message": f"已达最大续集检索轮次（{self.max_sequel_rounds} 轮），将结合主人公原型平滑桥接后续",
                    },
                }
                break

            prev_queries = [
                q
                for item in run.blueprint.sequel_queries_history
                for q in item.get("queries", [])
            ]
            queries = await self.sequel_query_agent.generate_sequel_queries(
                collected_posts,
                verdict,
                run.intent,
                previous_queries=prev_queries,
                round_index=round_idx + 1,
            )
            exclude_ids = {p.content_id for p in collected_posts if p.content_id}
            sequel_post, _ = await search_sequel_top1_post(
                run.intent, queries, exclude_content_ids=exclude_ids, fetch_count=5
            )
            run.blueprint.sequel_queries_history.append(
                {
                    "round": round_idx + 1,
                    "queries": queries,
                    "found_post_id": sequel_post.content_id if sequel_post else None,
                    "found_title": sequel_post.title if sequel_post else None,
                }
            )
            if sequel_post is None:
                run.blueprint.needs_llm_bridge = True
                yield {
                    "event": "progress",
                    "data": {
                        "stage": "sequel_exhausted",
                        "progress": 50,
                        "message": "暂无更多不重复续集原帖，启用连贯桥接补全故事",
                    },
                }
                break

            collected_posts.append(sequel_post)
            run.blueprint.collected_posts = collected_posts
            yield {
                "event": "progress",
                "data": {
                    "stage": "sequel_collected",
                    "progress": min(52, 22 + (round_idx + 1) * 7),
                    "message": f"已补入续集 Top 1《{sequel_post.title[:22]}》（当前共 {len(collected_posts)} 篇素材）",
                    "detail": {"sequel_post_id": sequel_post.content_id, "queries": queries},
                },
            }

        # 步骤 4.1：从定基文抽取主人公原型（防 OOC 先决条件）
        yield {
            "event": "progress",
            "data": {"stage": "extract_protagonist", "progress": 58, "message": "正在从定基文抽取主人公原型与防 OOC 红线…"},
        }
        prototype = await self.protagonist_agent.extract_from_base_post(base_post, run.intent)
        run.blueprint.protagonist_prototype = prototype
        self._apply_prototype_to_ledger(run, prototype)

        # 步骤 4.2：防 OOC 多帖融合改写
        yield {
            "event": "progress",
            "data": {"stage": "rewrite_story", "progress": 70, "message": f"正在以「{prototype.name}」为唯一原型融合改写多篇原帖…"},
        }
        rewritten = await self.rewrite_agent.rewrite_story(
            collected_posts,
            prototype,
            run.intent,
            target_branch_count=target_branch_count,
            needs_llm_bridge=run.blueprint.needs_llm_bridge,
        )
        run.blueprint.rewritten_story = rewritten

        # 步骤 4.3：语言润色 Agent 判断基调并按题材规范润色
        yield {
            "event": "progress",
            "data": {"stage": "polish_story", "progress": 80, "message": "正在对照题材写作规范检查基调并润色文字…"},
        }
        polished, score, polish_notes = await self.polish_agent.polish_story(
            rewritten, run.intent, prototype
        )
        run.blueprint.polished_story = polished
        run.blueprint.tone_alignment_score = score
        run.blueprint.polish_notes = polish_notes

        # 步骤 4.4：Catch 转折点子 Agent 精抽有序分支点（之前发生了什么 / 背景 / 触发条件）
        yield {
            "event": "progress",
            "data": {"stage": "extract_branches", "progress": 89, "message": "Catch 转折点子 Agent 正在标记分支点背景与触发条件…"},
        }
        branch_points = await self.turning_point_agent.extract_branch_points(
            polished, target_branch_count, run.intent, prototype
        )
        run.blueprint.branch_points = branch_points

        # 步骤 5：生成首幕 5~6 页正文 + 第 1 个分支点的 3 个选项 + 故事校验 Agent 把关
        yield {
            "event": "progress",
            "data": {"stage": "validate_first_choices", "progress": 96, "message": "故事时间线与逻辑校验 Agent 正在审查首批分支选项…"},
        }
        pack = select_genre(run.intent)
        first_bp = branch_points[0]
        raw_first = f"{cand.opening_text.strip()}\n\n{first_bp.segment_text.strip()}".strip()
        pages = self._ensure_paginated_pages(
            raw_first,
            pack=pack,
            pages_range=run.budget.pages_per_node,
            page_chars=run.budget.page_chars,
            theme=run.intent.theme,
            step_index=0,
        )
        narrative = "\n\n".join(pages)
        kan_shan = _de_ai(
            f"这是围绕「{run.intent.theme[:20]}」的第一道岔路口，先看清手里现有的筹码再选。",
            pack,
        )

        init_context = ContinuityContext(
            protagonist_summary=f"{prototype.name}，{prototype.gender}，{prototype.age}，{prototype.identity}。{prototype.background}",
            ooc_redlines=list(prototype.ooc_redlines),
            world=run.intent.world,
            genre=pack.genre_id,
            step_index=0,
            total_stages=run.budget.target_nodes,
            phase_score=run.budget.phase_for_depth(0),
            active_tags=set(),
            past_events=[],
            past_choices=[],
            current_narrative=narrative,
            established_facts=[],
        )
        choices, val_report = await self.continuation_agent.generate_validated_choices(
            branch_point=first_bp,
            prototype=prototype,
            intent=run.intent,
            context=init_context,
            step_index=0,
        )
        run.blueprint.validation_logs.append(
            {
                "step_index": 0,
                "branch_id": first_bp.branch_id,
                **val_report.model_dump(mode="json"),
            }
        )

        root_id = _new_id("node")
        root = StoryNode(
            node_id=root_id,
            run_id=run.run_id,
            parent_id=None,
            depth=0,
            path_id="root",
            narrative=narrative,
            pages=pages,
            genre=pack.genre_id,
            kan_shan=kan_shan,
            choices=choices,
            source_ids=[p.content_id for p in collected_posts if p.content_id],
            stage_kind="intro",
            phase_score=run.budget.phase_for_depth(0),
            is_ending=False,
            branch_point=first_bp.model_dump(mode="json"),
            validation_report=val_report.model_dump(mode="json"),
        )
        run.tree.root_id = root_id
        run.tree.current_node_id = root_id
        run.tree.add(root)
        self._write_back_ledger(run, root)
        run.status = "running"
        run.updated_at = utc_now()

        yield {
            "event": "done",
            "data": {
                "progress": 100,
                "run": run.model_dump(mode="json"),
                "root": self.node_view(run, root_id),
                "blueprint": run.blueprint.model_dump(mode="json"),
            },
        }

    async def confirm_opening(self, run: StoryRun, opening_id: str) -> StoryNode:
        """同步确认开局：消费 confirm_opening_stream 并返回根节点。"""
        async for ev in self.confirm_opening_stream(run, opening_id):
            if ev.get("event") == "done":
                root_id = run.tree.current_node_id
                root = run.tree.nodes.get(root_id)
                assert root is not None
                return root
        raise RuntimeError("confirm_opening_stream 未能正常产出根节点")

    async def open_story(self, run: StoryRun) -> StoryNode:
        """兼容入口：自动完成首次 Top 5->Top 3 筛选并选定第 1 个开场作为定基文开局。"""
        candidates = await self.prepare_openings(run)
        if not candidates:
            raise RuntimeError("未能生成开局候选")
        return await self.confirm_opening(run, candidates[0].opening_id)

    # ---------------- 阶段 5：用户选择 -> 续写至下一分支点 -> 故事逻辑校验 ----------------

    async def choose(
        self, run: StoryRun, node_id: str, choice_id: str
    ) -> StoryNode:
        assert run.intent is not None
        node = run.tree.nodes.get(node_id)
        if node is None:
            raise KeyError(f"节点不存在: {node_id}")
        choice = next((c for c in node.choices if c.choice_id == choice_id), None)
        if choice is None:
            raise KeyError(f"选项不存在: {choice_id}")

        next_depth = node.depth + 1
        expected_ending = next_depth >= run.budget.target_nodes
        pack = select_genre(run.intent)
        prototype = self._resolve_prototype(run)
        ctx = self._build_continuity_context(run, node, prototype, pack.genre_id)
        child_id = _new_id("node")
        child_path = f"{node.path_id}/{choice_id}"

        if expected_ending:
            pages, narrative, kan_shan = await self.continuation_agent.write_final_ending(
                chosen_label=choice.label,
                prototype=prototype,
                intent=run.intent,
                context_before=ctx,
                pages_per_node=run.budget.pages_per_node,
                page_chars=run.budget.page_chars,
            )
            pages = self._ensure_paginated_pages(
                "\n\n".join(pages),
                pack=pack,
                pages_range=run.budget.pages_per_node,
                page_chars=run.budget.page_chars,
                theme=run.intent.theme,
                step_index=next_depth,
                is_ending=True,
                protagonist_name=prototype.name,
            )
            narrative = "\n\n".join(pages)
            child = StoryNode(
                node_id=child_id,
                run_id=run.run_id,
                parent_id=node_id,
                depth=next_depth,
                path_id=child_path,
                narrative=narrative,
                pages=pages,
                genre=pack.genre_id,
                kan_shan=kan_shan,
                choices=[],
                source_ids=self._collected_source_ids(run),
                stage_kind="ending",
                phase_score=0.95,
                is_ending=True,
                chosen_from_label=choice.label,
            )
            run.tree.add(child)
            run.tree.current_node_id = child_id
            self._write_back_ledger(run, child)
            run.tree.freeze_siblings_of(child_id)
            self._finalize_ending(run, child)
            return child

        bp_list = run.blueprint.branch_points if run.blueprint else []
        current_bp = BranchPoint.model_validate(node.branch_point) if node.branch_point else None
        next_planned_bp = bp_list[next_depth] if next_depth < len(bp_list) else None

        pages, narrative, kan_shan, next_bp, next_choices, val_report = (
            await self.continuation_agent.continue_to_next_branch(
                chosen_label=choice.label,
                current_branch_point=current_bp,
                next_planned_bp=next_planned_bp,
                prototype=prototype,
                intent=run.intent,
                context_before=ctx,
                step_index=next_depth,
                total_rounds=run.budget.target_nodes,
                pages_per_node=run.budget.pages_per_node,
                page_chars=run.budget.page_chars,
            )
        )
        pages = self._ensure_paginated_pages(
            "\n\n".join(pages),
            pack=pack,
            pages_range=run.budget.pages_per_node,
            page_chars=run.budget.page_chars,
            theme=run.intent.theme,
            step_index=next_depth,
        )
        narrative = "\n\n".join(pages)

        if run.blueprint is not None:
            run.blueprint.validation_logs.append(
                {
                    "step_index": next_depth,
                    "branch_id": next_bp.branch_id,
                    "chosen_from_label": choice.label,
                    **val_report.model_dump(mode="json"),
                }
            )

        child = StoryNode(
            node_id=child_id,
            run_id=run.run_id,
            parent_id=node_id,
            depth=next_depth,
            path_id=child_path,
            narrative=narrative,
            pages=pages,
            genre=pack.genre_id,
            kan_shan=kan_shan,
            choices=next_choices,
            source_ids=self._collected_source_ids(run),
            stage_kind=run.budget.stage_for_depth(next_depth),
            phase_score=run.budget.phase_for_depth(next_depth),
            is_ending=False,
            chosen_from_label=choice.label,
            branch_point=next_bp.model_dump(mode="json"),
            validation_report=val_report.model_dump(mode="json"),
        )
        run.tree.add(child)
        run.tree.current_node_id = child_id
        self._write_back_ledger(run, child)
        run.tree.freeze_siblings_of(child_id)
        run.updated_at = utc_now()
        return child

    # ---------------- 辅助与上下文拼装 ----------------

    @staticmethod
    def _ensure_paginated_pages(
        text: str,
        *,
        pack: Any,
        pages_range: tuple[int, int],
        page_chars: tuple[int, int],
        theme: str,
        step_index: int,
        is_ending: bool = False,
        protagonist_name: str = "你",
    ) -> list[str]:
        from .compose_agent import _GENRE_HEURISTIC_SCENES

        lo, hi = max(1, pages_range[0]), max(pages_range[0], pages_range[1])
        cleaned = normalize_narrative_paragraphs(_de_ai(text, pack))
        pages = _split_pages(cleaned, pages_range, page_chars)
        pages = [p for p in pages if p.strip()]

        if len(pages) < lo:
            cfg = _GENRE_HEURISTIC_SCENES.get(pack.genre_id, _GENRE_HEURISTIC_SCENES["realistic"])
            fillers = (
                [p.format(name=protagonist_name) for p in cfg["ending_pages"]]
                if is_ending
                else [
                    cfg["openers"][(step_index + 1) % len(cfg["openers"])],
                    cfg["middle"],
                    cfg["hooks"][step_index % len(cfg["hooks"])],
                    f"围绕「{theme[:20]}」这件牵动全局的事，眼前的每一分成本和关系变化都容不得含糊。",
                    "天色沉下来后，你把桌上的账本和消息再翻了一遍，停在必须表态的这一刻。",
                ]
            )
            idx = 0
            while len(pages) < lo and idx < len(fillers):
                cand = _de_ai(fillers[idx], pack).strip()
                if cand and cand not in pages:
                    pages.append(cand)
                idx += 1
        return pages[:hi]

    def _resolve_prototype(self, run: StoryRun) -> ProtagonistPrototype:
        if run.blueprint and run.blueprint.protagonist_prototype:
            return run.blueprint.protagonist_prototype
        anchor = run.ledger.anchor
        return ProtagonistPrototype(
            name=anchor.protagonist_name or "林舟",
            gender=anchor.gender or "不指定",
            age=anchor.age or "26岁",
            identity=anchor.identity or "",
            background=anchor.background or "",
        )

    def _build_continuity_context(
        self,
        run: StoryRun,
        current_node: StoryNode,
        prototype: ProtagonistPrototype,
        genre_id: str,
    ) -> ContinuityContext:
        assert run.intent is not None
        path_ids = run.tree.path_to(current_node.node_id)
        past_events: list[TimelineEventRecord] = []
        past_choices: list[str] = []
        for seq_idx, nid in enumerate(path_ids, start=1):
            n = run.tree.nodes.get(nid)
            if n is None:
                continue
            if n.chosen_from_label:
                past_choices.append(n.chosen_from_label)
            past_events.append(
                TimelineEventRecord(
                    seq=seq_idx,
                    step_index=n.depth,
                    chosen_action=n.chosen_from_label or ("开局" if n.depth == 0 else ""),
                    narrative_excerpt=n.narrative[-320:],
                    facts=[],
                )
            )
        return ContinuityContext(
            protagonist_summary=f"{prototype.name}，{prototype.gender}，{prototype.age}，{prototype.identity}。{prototype.background}",
            ooc_redlines=list(prototype.ooc_redlines),
            world=run.intent.world,
            genre=genre_id,
            step_index=current_node.depth,
            total_stages=run.budget.target_nodes,
            phase_score=current_node.phase_score,
            active_tags=set(),
            past_events=past_events,
            past_choices=past_choices,
            current_narrative=current_node.narrative,
            established_facts=run.ledger.fact_snapshot(current_node.path_id, limit=12),
        )

    @staticmethod
    def _collected_source_ids(run: StoryRun) -> list[str]:
        if run.blueprint and run.blueprint.collected_posts:
            return [p.content_id for p in run.blueprint.collected_posts if p.content_id]
        return []

    def _walked_count(self, run: StoryRun) -> int:
        return len(run.tree.path_to(run.tree.current_node_id))

    def _current_depth(self, run: StoryRun) -> int:
        cur = run.tree.nodes.get(run.tree.current_node_id)
        return cur.depth if cur is not None else 0

    def _current_stage_kind(self, run: StoryRun) -> StageKind:
        return run.budget.stage_for_depth(self._current_depth(run))

    # ---------------- 账本写回 ----------------

    def _write_back_ledger(self, run: StoryRun, node: StoryNode) -> None:
        if any(t.node_id == node.node_id for t in run.ledger.timeline):
            return
        path = node.path_id
        seq = len([
            t for t in run.ledger.timeline
            if run.ledger.scope_matches(t.path_scope, path)
        ]) + 1
        choice_prefix = f"选择「{node.chosen_from_label}」后：" if node.chosen_from_label else ""
        if node.narrative:
            run.ledger.timeline.append(TimelineRecord(
                event_id=_new_id("t"),
                seq=seq,
                node_id=node.node_id,
                description=f"{choice_prefix}{node.narrative[-60:]}",
                path_scope=path,
            ))
            run.ledger.events.append(EventRecord(
                fact_id=_new_id("f"),
                fact=f"走到第{seq}段时：{choice_prefix}{node.narrative[-60:]}",
                node_id=node.node_id,
                source_ids=node.source_ids,
                path_scope=path,
            ))
        for sid in node.source_ids:
            if sid and sid not in run.ledger.causality:
                run.ledger.causality.append(f"采用真实素材 {sid} 作为本段的经历依据")

    # ---------------- 结局判定 & 收束 ----------------

    def should_end(self, run: StoryRun) -> bool:
        walked = self._walked_count(run)
        quantity_ok = walked >= run.budget.ending_node_min
        current = run.tree.nodes.get(run.tree.current_node_id)
        quality_ok = bool(current and current.is_ending)
        stage_ok = self._current_stage_kind(run) == "ending"
        return (quantity_ok and stage_ok) or quality_ok

    def _finalize_ending(self, run: StoryRun, ending_node: StoryNode) -> None:
        run.tree.current_node_id = ending_node.node_id
        run.ending_text = ending_node.narrative
        run.sources = self.collect_sources(run)
        run.status = "completed"
        run.updated_at = utc_now()

    async def finish(self, run: StoryRun) -> str:
        assert run.intent is not None
        cur_id = run.tree.current_node_id
        cur_node = run.tree.nodes.get(cur_id)
        if cur_node is not None and cur_node.is_ending:
            self._finalize_ending(run, cur_node)
            return cur_node.narrative

        prototype = self._resolve_prototype(run)
        pack = select_genre(run.intent)
        ctx = (
            self._build_continuity_context(run, cur_node, prototype, pack.genre_id)
            if cur_node is not None
            else ContinuityContext(genre=pack.genre_id)
        )
        pages, narrative, kan_shan = await self.continuation_agent.write_final_ending(
            chosen_label="顺着当前的局面迈向收束",
            prototype=prototype,
            intent=run.intent,
            context_before=ctx,
            pages_per_node=run.budget.pages_per_node,
            page_chars=run.budget.page_chars,
        )
        depth = (cur_node.depth + 1) if cur_node is not None else 0
        parent_path = cur_node.path_id if cur_node is not None else "root"
        ending = StoryNode(
            node_id=_new_id("node"),
            run_id=run.run_id,
            parent_id=cur_id or None,
            depth=depth,
            path_id=f"{parent_path}/ending",
            narrative=narrative,
            pages=pages,
            genre=pack.genre_id,
            kan_shan=kan_shan,
            choices=[],
            source_ids=self._collected_source_ids(run),
            stage_kind="ending",
            phase_score=0.95,
            is_ending=True,
        )
        run.tree.add(ending)
        self._write_back_ledger(run, ending)
        self._finalize_ending(run, ending)
        return ending.narrative

    def collect_sources(self, run: StoryRun) -> list[dict[str, Any]]:
        """汇总本局真实原帖溯源清单（含定基文与所有入选续集原帖）。"""
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        if run.blueprint and run.blueprint.collected_posts:
            base_id = run.blueprint.base_post.content_id if run.blueprint.base_post else ""
            for idx, post in enumerate(run.blueprint.collected_posts):
                sid = post.content_id
                if not sid or sid in seen:
                    continue
                seen.add(sid)
                out.append(
                    {
                        "source_id": sid,
                        "node_id": run.tree.root_id or "blueprint",
                        "title": post.title,
                        "author_name": post.author_name,
                        "url": post.url,
                        "role": "定基文" if sid == base_id or idx == 0 else f"续集 {idx}",
                    }
                )
        for node in run.tree.nodes.values():
            for sid in node.source_ids:
                if not sid or sid in seen:
                    continue
                seen.add(sid)
                out.append({"source_id": sid, "node_id": node.node_id})
        return out

    # ---------------- 存档视图 ----------------

    def tree_view(self, run: StoryRun) -> dict[str, Any]:
        return {
            "run_id": run.run_id,
            "root_id": run.tree.root_id,
            "current_node_id": run.tree.current_node_id,
            "nodes": {
                nid: {
                    "node_id": n.node_id,
                    "parent_id": n.parent_id,
                    "depth": n.depth,
                    "path_id": n.path_id,
                    "choices": [c.model_dump() for c in n.choices],
                    "is_ending": n.is_ending,
                    "frozen_state": run.tree.frozen.get(nid, "active"),
                }
                for nid, n in run.tree.nodes.items()
            },
        }

    def node_view(self, run: StoryRun, node_id: str) -> dict[str, Any]:
        node = run.tree.nodes.get(node_id)
        if not node:
            return {}
        return {
            **node.model_dump(mode="json"),
            "choices": [c.model_dump() for c in node.choices],
        }
