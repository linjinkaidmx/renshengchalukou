"""主 Agent 视觉与配乐协调混入类（从 main_agent.py 拆分）：负责节点 BGM 选曲、立绘与场景库匹配、异步生图与断点修复。"""

from __future__ import annotations

import asyncio
from collections.abc import Collection
import hashlib
import inspect
import logging
import os
import re
from typing import Any

from app.common.text_utils import ensure_ledger_persons_named, pick_protagonist_name
from app.core.config import get_settings
from app.modules.media.image.entry import CharacterProfile
from app.modules.media.image.utils import family_for
from app.modules.story.agents.visual import (
    compose_scene_prompt,
    sanitize_scene_clause,
    strip_scene_marks,
)
from app.modules.story.models import (
    AppearanceProfile,
    BgmSelection,
    CharacterVisual,
    PersonRecord,
    StoryNode,
    StoryRun,
    VisualAsset,
    utc_now,
)
from app.modules.voice.service import TTSService
from app.modules.voice.speech_parser import (
    attribute_speech_segments_with_llm,
    backfill_ledger_person_genders,
    build_speech_segments,
    ensure_story_voice_bindings,
    infer_person_gender,
    sync_segment_speakers_to_ledger,
)

logger = logging.getLogger("app.core.main")


class VisualCoordinatorMixin:
    """提供节点配乐（BGM）、人物立绘、场景背景生成及重开存档视觉修复能力。"""

    def _apply_bgm(self, run: StoryRun, node: StoryNode) -> None:
        """为节点选一首 BGM 记在幕数据里，随剧情下发前端（零额外大模型调用）。

        音乐需求由节点元数据确定性推导（stage_kind / 选项张力 / 正文关键词），
        同槽位多首曲目按局与跨幕避重轮换；匹配不到放该基调默认曲，再没有就保持 None 静默——
        任何故障只记 warning。
        """
        if self._music is None or node.bgm is not None:
            return
        try:
            tension = next(
                (c.tension for c in node.choices if c.tension != "steady"),
                "steady",
            )
            recent_track_ids = [
                prev.bgm.track_id
                for nid in run.tree.path_to(node.node_id)
                if nid != node.node_id
                and (prev := run.tree.nodes.get(nid)) is not None
                and prev.bgm is not None
                and prev.bgm.track_id
            ]
            selection = self._music.select_for_node(
                stage_kind=node.stage_kind,
                tension=tension,
                is_ending=node.is_ending,
                narrative_excerpt=(node.narrative or "")[:600],
                run_id=run.run_id,
                recent_track_ids=recent_track_ids,
            )
            if selection is not None:
                from app.modules.story.models import BgmSelection

                node.bgm = BgmSelection(
                    track_id=selection.track_id,
                    title=selection.title,
                    artist=selection.artist,
                    url=selection.url,
                    mood=selection.mood,
                    timing=selection.timing,
                    rhythm=selection.rhythm,
                    fade_seconds=selection.fade_seconds,
                    volume=selection.volume,
                    is_default=selection.is_default,
                )
        except Exception as exc:  # noqa: BLE001 - 音乐故障绝不影响故事生成
            logger.warning("[music] 节点选曲失败 node=%s: %s: %s",
                           node.node_id, type(exc).__name__, exc)

    # ---------------- 生图：节点分层资产（可选，注入 image_gen 才启用） ----------------

    def _schedule_image(self, run: StoryRun, node: StoryNode) -> None:
        """异步生成节点背景 + 出场角色立绘，不阻塞叙事返回。

        两个刻意的行为：
        - 结局节点也出图（收尾插画），不再跳过；
        - 只在玩家做选择、节点真正落定时调用；预生成但没走的分支不触发，避免成本翻倍。
        """
        if self._image_gen is None:
            return
        task_key = (run.run_id, node.node_id)
        existing = self._image_tasks.get(task_key)
        if existing is not None and not existing.done():
            return
        profiles = self._collect_portrait_profiles(run, node)
        task = asyncio.create_task(self._gen_node_assets(node.node_id, profiles, node, run))
        self._image_tasks[task_key] = task

        def _cleanup(done_task: asyncio.Task[None], key: tuple[str, str] = task_key) -> None:
            if self._image_tasks.get(key) is done_task:
                self._image_tasks.pop(key, None)

        task.add_done_callback(_cleanup)

    @staticmethod
    def _has_noisy_legacy_roster(run: StoryRun, target: StoryNode) -> bool:
        supporting = [
            p
            for p in run.ledger.persons
            if PersonRecord.normalized_role(p.role) != "protagonist"
            and run.ledger.scope_matches(p.path_scope, target.path_id or "root")
        ]
        for p in supporting:
            if not p.locked and not p.traits and p.observed_behaviors:
                beh = p.observed_behaviors[-1].strip()
                if beh.startswith(("。", "，", "！", "？", "」", "”")) or beh.endswith(("「", "“")):
                    return True
        return False

    async def ensure_node_visual(self, run: StoryRun, node: StoryNode | None = None) -> None:
        """重开存档或轮询节点时，自动修复未落地的分镜计划并续跑中断的配图任务。"""
        target = node or (run.tree.nodes.get(run.tree.current_node_id) if run.tree.current_node_id else None)
        if target is None:
            return
        mutated = False
        target_narr = target.narrative or "\n".join(target.pages or [])
        path = target.path_id or "root"
        llm = getattr(self, "llm", None)
        # 读档路径上的旧存档修复只尝试一次（每进程每节点）并限时：
        # 否则修复未收敛（如大模型暂时不可用）时，每次读取存档都会重复触发大模型调用而超时。
        repair_done = self.__dict__.setdefault("_legacy_repair_attempted", set())
        repair_timeout = 12.0
        if (
            llm is not None
            and getattr(llm, "is_live", False)
            and target_narr.strip()
            and hasattr(self, "ledger_updater")
            and (target.node_id, "roster") not in repair_done
            and self._has_noisy_legacy_roster(run, target)
        ):
            repair_done.add((target.node_id, "roster"))
            try:
                prototype = self._resolve_prototype(run)
                # 剔除带明显半截原文碎片的旧脏假人，保留锁定人物与主角
                clean_existing = [
                    p
                    for p in run.ledger.persons
                    if PersonRecord.normalized_role(p.role) == "protagonist"
                    or p.locked
                    or p.traits
                    or not (
                        p.observed_behaviors
                        and (
                            p.observed_behaviors[-1].strip().startswith(("。", "，", "！", "？", "」", "”"))
                            or p.observed_behaviors[-1].strip().endswith(("「", "“"))
                        )
                    )
                ]
                rebuilt_delta = await asyncio.wait_for(
                    self.ledger_updater.extract_delta(
                        chosen_label=target.chosen_from_label or "",
                        narrative=target_narr,
                        prototype=prototype,
                        existing_persons=list(clean_existing),
                        step_index=target.depth,
                        prior_active_tags=set(),
                        branch_post=None,
                    ),
                    timeout=repair_timeout,
                )
                run.ledger.persons = clean_existing
                target.ledger_delta = rebuilt_delta.model_dump(mode="json")
                self._commit_ledger_delta(run, target)
                mutated = True
            except Exception as exc:  # noqa: BLE001
                logger.warning("旧存档人物表深度修复失败 node=%s: %s", target.node_id, exc)
        if ensure_ledger_persons_named(run.ledger, seed_prefix=run.run_id, narrative=target_narr):
            mutated = True
        if backfill_ledger_person_genders(
            run.ledger,
            target_narr,
            path_id=path,
        ):
            mutated = True
        # 旧对白缺编号时交给本分支姓名匹配，避免重切正文或模型推断覆盖原署名。
        legacy_speakers = any(
            not seg.character_id and (seg.beat_type == "dialogue" or (seg.beat_type is None and seg.speaker_type == "character"))
            for seg in target.speech_segments
        )
        needs_segment_refresh = bool(
            (target.pages or target.narrative)
            and not legacy_speakers
            and (target.node_id, "seg") not in repair_done
            and self._needs_segment_upgrade(target.speech_segments)
        )
        if needs_segment_refresh:
            repair_done.add((target.node_id, "seg"))
            prev_voices = {
                seg.character_id: seg.voice_id
                for seg in target.speech_segments
                if seg.character_id and seg.voice_id
            }
            rebuilt = build_speech_segments(
                node_id=target.node_id,
                pages=target.pages,
                narrative=target.narrative,
                ledger=run.ledger,
                path_id=path,
            )
            for seg in rebuilt:
                if seg.character_id and seg.character_id in prev_voices and not seg.voice_id:
                    seg.voice_id = prev_voices[seg.character_id]
            target.speech_segments = rebuilt
            mutated = bool(target.speech_segments)
            if llm is not None and getattr(llm, "is_live", False) and target.speech_segments:
                try:
                    await asyncio.wait_for(
                        attribute_speech_segments_with_llm(
                            llm,
                            pages=target.pages,
                            segments=target.speech_segments,
                            ledger=run.ledger,
                            path_id=path,
                        ),
                        timeout=repair_timeout,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("存档升级卡片人物归属失败 node=%s: %s", target.node_id, exc)
        elif target.speech_segments:
            char_segs = [
                seg
                for seg in target.speech_segments
                if seg.beat_type in ("dialogue", "action", "expression")
            ]
            if char_segs and not legacy_speakers and all(seg.speaker_gender is None for seg in char_segs):
                if (
                    llm is not None
                    and getattr(llm, "is_live", False)
                    and (target.pages or target.narrative)
                    and (target.node_id, "gender") not in repair_done
                ):
                    repair_done.add((target.node_id, "gender"))
                    try:
                        if await asyncio.wait_for(
                            attribute_speech_segments_with_llm(
                                llm,
                                pages=target.pages or [target.narrative],
                                segments=target.speech_segments,
                                ledger=run.ledger,
                                path_id=path,
                            ),
                            timeout=repair_timeout,
                        ):
                            mutated = True
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("旧存档卡片性别深度标注失败 node=%s: %s", target.node_id, exc)
                else:
                    people_by_id = {p.person_id: p for p in run.ledger.persons}
                    narr_text = target.narrative or "\n".join(target.pages or [])
                    for seg in char_segs:
                        inferred = infer_person_gender(
                            people_by_id.get(seg.character_id) if seg.character_id else None,
                            speaker_name=seg.speaker_name,
                            character_id=seg.character_id,
                            narrative=narr_text,
                        )
                        if inferred is not None and seg.speaker_gender != inferred:
                            seg.speaker_gender = inferred
                            mutated = True
        if target.speech_segments and sync_segment_speakers_to_ledger(
            run.ledger,
            target.speech_segments,
            path_id=path,
            node_id=target.node_id,
            narrative=target_narr,
        ):
            mutated = True
        try:
            tts = TTSService()
            voices = await tts.fetch_voices_safe()
            if ensure_story_voice_bindings(
                run,
                target.speech_segments,
                path_id=path,
                node_id=target.node_id,
                narrative=target_narr,
                tts_service=tts,
                voices=voices,
            ):
                mutated = True
        except Exception as exc:  # noqa: BLE001 - 音色绑定异常不阻断正文展示
            logger.warning("旧存档音色 1对1 绑定失败 node=%s: %s", target.node_id, exc)
        if target.pages and target.visual_plan is None:
            try:
                plan = self.visual_plan_agent.build_plan(
                    node_id=target.node_id,
                    pages=target.pages,
                    speech_segments=target.speech_segments,
                    bible=run.visual_bible,
                    scene_registry=run.scene_registry,
                    ledger=run.ledger,
                    path_id=target.path_id or "root",
                )
                target.visual_plan = plan
                for scene in plan.scenes:
                    if scene.anchor_id not in run.scene_registry:
                        run.scene_registry[scene.anchor_id] = {
                            "place": scene.place,
                            "time_of_day": scene.time_of_day,
                            "weather": scene.weather,
                            "prompt": scene.prompt,
                        }
                mutated = True
            except Exception as exc:  # noqa: BLE001 - 分镜修复失败不影响正文阅读
                logger.warning("恢复节点分镜失败 node=%s: %s", target.node_id, exc)

        need_schedule = False
        if self._image_gen is not None and target.pages:
            vis = target.visual
            bg_url = str((vis.background or {}).get("url") or "") if vis is not None else ""
            bg_missing = not bg_url or bg_url.startswith("placeholder://")
            if vis is None:
                from app.modules.story.models import VisualAsset
                target.visual = VisualAsset(status="pending")
                mutated = True
                need_schedule = True
            elif vis.status in ("pending", "partial") or (
                vis.status == "failed" and bg_missing and (vis.retry_count or 0) < 1
            ):
                if vis.status == "failed":
                    vis.status = "pending"
                    mutated = True
                need_schedule = True

        if mutated:
            async with self.run_lock(run.run_id):
                await self._persist_run(run)
        if need_schedule:
            self._schedule_image(run, target)

    def _collect_portrait_profiles(self, run: StoryRun, node: StoryNode) -> list:
        """收集出场角色：主角（账本 protagonist 的 AppearanceProfile）+ 配角（CharacterCard 的 appearance_hints）。"""
        from app.modules.media.image.entry import CharacterProfile
        from app.modules.media.image.portrait_library import parse_age_hint
        import hashlib

        def _stable_seed(cid: str) -> int:
            """所有角色（含 character_cards 配角）都要确定性 seed，避免库耗尽走定制图时撞脸。"""
            return int.from_bytes(hashlib.sha256(cid.encode("utf-8")).digest()[:4], "big") % 1000000

        # 题材与文风：优先用节点自身题材，退回 intent；古风判定看 writing_style / genre。
        genre = getattr(node, "genre", "") or getattr(run.intent, "genre", "") or ""
        writing_style = getattr(run.intent, "writing_style", "") or ""
        visual_style = "ancient" if (
            writing_style == "ancient" or genre in {"fantasy", "ancient"}
        ) else "modern"
        # 画风族：与背景库共用，决定立绘匹配约束与定制生图锚点。
        art_family = family_for(genre, writing_style)

        profiles = []
        seen_ids: set[str] = set()
        for p in run.ledger.persons:
            if p.role and PersonRecord.normalized_role(p.role) == "protagonist":
                # 人设性格 = 账本 traits（性格词）+ identity（身份职业），用于从立绘库挑气质匹配的角色
                personality = "，".join(
                    [*(p.traits or []), p.identity or "", p.background or ""]
                )
                age = (
                    parse_age_hint(getattr(p.appearance, "age_range", None))
                    or parse_age_hint(getattr(p, "age", None))
                )
                profiles.append(CharacterProfile(
                    character_id=p.person_id,
                    name=p.name or "主角",
                    gender=p.gender or "不指定",
                    appearance=self._appearance_to_text(p.appearance),
                    age=age,
                    genre=genre, style=visual_style, personality=personality,
                    art_family=art_family, seed=_stable_seed(p.person_id),
                ))
                seen_ids.add(p.person_id)
                break
        for card in (node.character_cards or []):
            cid = card.character_id or f"char-{card.name}"
            appearance = "，".join(
                part for part in (
                    card.age_hint or "",
                    *(card.appearance_hints or []),
                ) if str(part).strip()
            ) or "普通外貌"
            personality = "，".join([*(getattr(card, "behavior_hints", None) or []),
                                     getattr(card, "identity_hint", "") or ""])
            profiles.append(CharacterProfile(
                character_id=cid,
                name=card.name,
                gender=getattr(card, "gender", "") or "不指定",
                appearance=appearance,
                age=parse_age_hint(card.age_hint),
                genre=genre, style=visual_style, personality=personality,
                art_family=art_family, seed=_stable_seed(cid),
            ))
            seen_ids.add(cid)

        # 兜底：台词里出场、但没写进 character_cards 的配角，用账本外貌定妆。
        # 2026-11-26 线上实锤：规则怪谈局房东说话 5 次、present_characters 也在场，
        # 却因 character_cards 为空而从没进入生图队列——只有主角一张立绘。
        plan = node.visual_plan
        present = set(getattr(plan, "present_characters", None) or [])
        persons_by_id = {p.person_id: p for p in run.ledger.persons}
        for cid in present:
            if cid in seen_ids:
                continue
            person = persons_by_id.get(cid)
            if person is None:
                continue
            age = (
                parse_age_hint(getattr(person.appearance, "age_range", None))
                or parse_age_hint(getattr(person, "age", None))
            )
            profiles.append(CharacterProfile(
                character_id=cid,
                name=person.name or "配角",
                gender=person.gender or "不指定",
                appearance=self._appearance_to_text(person.appearance),
                age=age,
                genre=genre, style=visual_style,
                personality="，".join([*(person.traits or []), person.identity or ""]),
                art_family=art_family, seed=_stable_seed(cid),
            ))
            seen_ids.add(cid)
        return profiles

    @staticmethod
    def _appearance_to_text(profile) -> str:
        """把 AppearanceProfile 拼成一段用于生图 prompt 的外貌描述。"""
        parts = []
        for f in ("gender", "age_range", "hairstyle", "clothing", "body_type"):
            v = getattr(profile, f, None)
            if v:
                parts.append(str(v))
        df = getattr(profile, "distinctive_features", None)
        if df:
            parts.extend(str(x) for x in df)
        return "，".join(parts) or "普通外貌"

    def _ensure_character_visual(self, run: StoryRun, profile) -> None:
        """增量定妆：角色没有定妆时就地补一个（定稿提示词 + 固定种子），按 person_id 锁定。"""
        from app.modules.story.models import CharacterVisual

        for p in run.ledger.persons:
            if p.person_id != profile.character_id:
                continue
            if p.visual is not None and p.visual.portrait_prompt:
                # 已有定妆：把定稿提示词/种子同步给生图 profile，保证跨章同一张脸。
                profile.appearance = p.visual.portrait_prompt
                profile.seed = p.visual.face_seed
                if p.visual.face_seed is not None:
                    profile.style_version = p.visual.style_version
                return
            appearance = self._appearance_to_text(p.appearance)
            bible_style = run.visual_bible.art_style if run.visual_bible else ""
            prompt = f"{bible_style}，{appearance}".strip("，")
            # 用 sha256 而非内置 hash：后者进程间随机化，重启后同一种子会变。
            import hashlib
            seed = int.from_bytes(hashlib.sha256(p.person_id.encode("utf-8")).digest()[:4], "big") % 1000000
            p.visual = CharacterVisual(
                portrait_prompt=prompt, face_seed=seed, status="ready",
                style_version=run.visual_bible.style_version if run.visual_bible else 1,
            )
            profile.appearance = prompt
            profile.seed = seed
            return

    def _assign_library_portrait(self, run: StoryRun, profile) -> None:
        """故事内立绘去重：定妆时给每个角色分配并锁定一张库图，跨章复用同一张脸。

        占用表挂在 run.portrait_assignments（已落库），因此：
          - 同一角色跨章命中已分配记录，直接复用，不换脸；
          - 其他角色按 exclude 排除已占用文件，不撞脸；
          - 库里没有合适图（或画风族不匹配）则留空，走定制生图（seed 已确定性）。

        同步方法且调用点无 await，单线程 asyncio 下字典读写是原子的；各 node
        任务共享同一 run 对象，persist 时带上完整占用表。
        """
        cid = profile.character_id
        assigned = run.portrait_assignments.get(cid)
        lib = getattr(self._image_gen, "portrait_library", None) if self._image_gen is not None else None
        if assigned and lib is not None:
            from app.modules.media.image.portrait_library import resolve_allowed_portrait_by_filename

            if resolve_allowed_portrait_by_filename(
                lib,
                assigned,
                profile.genre,
                enforce_age=True,
                age=profile.age,
                appearance=profile.appearance,
                personality=profile.personality,
            ) is None:
                run.portrait_assignments.pop(cid, None)
                assigned = None
        if assigned:
            profile.library_file = assigned
        elif self._image_gen is not None and getattr(self._image_gen, "portrait_library", None):
            used = set(run.portrait_assignments.values())
            entry = self._image_gen.portrait_library.match(
                profile.gender, profile.age, profile.appearance,
                genre=profile.genre, style=profile.style,
                personality=profile.personality,
                art_family=getattr(profile, "art_family", ""),
                exclude=used,
            )
            if entry is not None:
                run.portrait_assignments[cid] = entry.filename
                profile.library_file = entry.filename
        # 无论是否命中库图，都把已占用集合注入 profile，供兜底定制图路径感知。
        profile.exclude_files = set(run.portrait_assignments.values())

    def _assign_library_scene(self, run: StoryRun, scene: Any, *, genre: str, art_family: str) -> str:
        """故事内背景库去重与锁定：同 anchor_id 跨章复用同一背景，不同地点优先不撞图。"""
        anchor_id = str(getattr(scene, "anchor_id", "") or "").strip()
        if not anchor_id:
            return ""
        assigned = run.scene_assignments.get(anchor_id)
        if assigned:
            return assigned
        scene_lib = getattr(self._image_gen, "scene_library", None) if self._image_gen is not None else None
        if scene_lib is None:
            return ""
        allow_fallback = bool(getattr(self._image_gen, "is_library_only", False))
        try:
            entry = scene_lib.match(
                place=str(getattr(scene, "place", "") or ""),
                time_of_day=str(getattr(scene, "time_of_day", "") or ""),
                weather=str(getattr(scene, "weather", "") or ""),
                prompt=str(getattr(scene, "prompt", "") or ""),
                genre=genre,
                art_family=art_family,
                exclude=set(run.scene_assignments.values()),
                allow_fallback=allow_fallback,
            )
        except TypeError:
            entry = scene_lib.match(
                str(getattr(scene, "prompt", "") or anchor_id),
                genre=genre,
                art_family=art_family,
                exclude=set(run.scene_assignments.values()),
            )
        if entry is not None:
            scene_key = str(getattr(entry, "scene_key", "") or getattr(entry, "url", "") or "")
            if scene_key:
                run.scene_assignments[anchor_id] = scene_key
            return scene_key
        return ""

    @staticmethod
    def _supports_kwarg(fn: Any, kw: str) -> bool:
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):
            return False
        for param in sig.parameters.values():
            if param.kind == inspect.Parameter.VAR_KEYWORD or param.name == kw:
                return True
        return False

    async def _call_ensure_scene(
        self,
        anchor_id: str,
        prompt: str,
        *,
        art_family: str = "",
        style_key: str = "",
        negative_prompt: str = "",
        library_key: str = "",
        place: str = "",
        time_of_day: str = "",
        weather: str = "",
        genre: str = "",
        exclude_scenes: set[str] | None = None,
    ) -> dict[str, Any]:
        fn = self._image_gen.ensure_scene
        kwargs: dict[str, Any] = {}
        optional = {
            "art_family": art_family,
            "style_key": style_key,
            "negative_prompt": negative_prompt,
            "library_key": library_key,
            "place": place,
            "time_of_day": time_of_day,
            "weather": weather,
            "genre": genre,
            "exclude_scenes": exclude_scenes,
        }
        for k, v in optional.items():
            if v and self._supports_kwarg(fn, k):
                kwargs[k] = v
        return await fn(anchor_id, prompt, **kwargs)

    async def _call_ensure_scenes(
        self,
        scenes: list[tuple[str, str]],
        *,
        art_family: str = "",
        style_key: str = "",
        negative_prompt: str = "",
        genre: str = "",
        scene_metas: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        fn = self._image_gen.ensure_scenes
        kwargs: dict[str, Any] = {}
        if art_family and self._supports_kwarg(fn, "art_family"):
            kwargs["art_family"] = art_family
        if style_key and self._supports_kwarg(fn, "style_key"):
            kwargs["style_key"] = style_key
        if negative_prompt and self._supports_kwarg(fn, "negative_prompt"):
            kwargs["negative_prompt"] = negative_prompt
        if genre and self._supports_kwarg(fn, "genre"):
            kwargs["genre"] = genre
        if scene_metas and self._supports_kwarg(fn, "scene_metas"):
            kwargs["scene_metas"] = scene_metas
        return await fn(scenes, **kwargs)

    def _should_prefetch_branch_bg(self) -> bool:
        """是否对 lookahead 预生成分支提前画首张背景图。

        - PREFETCH_BRANCH_BG=true/false 显式控制；
        - auto（默认）：仅当场景走免费模型 cogview-3-flash 时开启，零额外费用。
        """
        if self._image_gen is None or not hasattr(self._image_gen, "ensure_scene"):
            return False
        flag = os.getenv("PREFETCH_BRANCH_BG", "auto").strip().lower()
        if flag in ("0", "false", "no"):
            return False
        if flag in ("1", "true", "yes"):
            return True
        service = getattr(self._image_gen, "service", None)
        provider = getattr(service, "provider", None)
        scene_provider = getattr(provider, "scene_provider", None)
        return getattr(scene_provider, "model", "") == "cogview-3-flash"

    def _schedule_branch_bg_prefetch(
        self, run: StoryRun, parent_node_id: str, choice_id: str, child: StoryNode,
    ) -> None:
        if not self._should_prefetch_branch_bg() or not child.pages:
            return
        plan = child.visual_plan
        if plan is None:
            try:
                plan = self.visual_plan_agent.build_plan(
                    node_id=child.node_id,
                    pages=child.pages,
                    speech_segments=child.speech_segments,
                    bible=run.visual_bible,
                    scene_registry=dict(run.scene_registry),
                    ledger=run.ledger,
                    path_id=child.path_id or "root",
                )
                child.visual_plan = plan
            except Exception:
                return
        if not plan.scenes:
            return
        task_key = (run.run_id, parent_node_id, choice_id)
        existing = self._branch_bg_tasks.get(task_key)
        if existing is not None and not existing.done():
            return
        first_scene = plan.scenes[0]
        bg_genre = getattr(child, "genre", "") or getattr(run.intent, "genre", "") or ""
        bg_family = family_for(bg_genre, getattr(run.intent, "writing_style", "") or "")
        style_key = run.visual_bible.style_fingerprint() if run.visual_bible else ""
        neg = run.visual_bible.negative_prompt if run.visual_bible else ""

        async def _run_prefetch() -> None:
            try:
                first_bg = await self._call_ensure_scene(
                    first_scene.anchor_id,
                    first_scene.prompt,
                    art_family=bg_family,
                    style_key=style_key,
                    negative_prompt=neg,
                    library_key=run.scene_assignments.get(first_scene.anchor_id, ""),
                    place=first_scene.place,
                    time_of_day=first_scene.time_of_day,
                    weather=first_scene.weather,
                    genre=bg_genre,
                    exclude_scenes=set(run.scene_assignments.values()),
                )
                url = str((first_bg or {}).get("url") or "")
                if not url or url.startswith("placeholder://"):
                    return
                async with self.run_lock(run.run_id):
                    live_child = run.tree.nodes.get(child.node_id)
                    if (
                        live_child is None
                        or run.tree.frozen.get(child.node_id) == "frozen"
                        or run.tree.current_node_id == child.node_id
                    ):
                        return
                    from app.modules.story.models import VisualAsset
                    if live_child.visual is None:
                        live_child.visual = VisualAsset(background=first_bg, status="pending")
                    else:
                        existing_url = str((live_child.visual.background or {}).get("url") or "").strip()
                        if not existing_url or existing_url.startswith("placeholder://"):
                            live_child.visual.background = first_bg
                    run.updated_at = utc_now()
                    await self._persist_run(run)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 分支预画图失败静默回退按需出图
                logger.debug("分支首背景预画跳过 node=%s: %s", child.node_id, exc)

        task = asyncio.create_task(_run_prefetch())
        self._branch_bg_tasks[task_key] = task

        def _cleanup(t: asyncio.Task[None], k: tuple[str, str, str] = task_key) -> None:
            if self._branch_bg_tasks.get(k) is t:
                self._branch_bg_tasks.pop(k, None)

        task.add_done_callback(_cleanup)

    async def _refine_node_scene_prompts(
        self,
        run: StoryRun,
        node: StoryNode,
        *,
        skip_anchors: set[str] | None = None,
    ) -> None:
        """在后台出图前用一次轻量 LLM 批量精炼本节点场景的纯环境视觉细节（限时 8 秒，失败静默降级）。"""
        plan = node.visual_plan
        if plan is None or not plan.scenes:
            return
        skip_set = skip_anchors or set()
        pages = node.pages or []
        to_refine = []
        for scene in plan.scenes:
            if scene.anchor_id in skip_set:
                continue
            reg = run.scene_registry.get(scene.anchor_id)
            if isinstance(reg, dict) and reg.get("refined"):
                if not scene.place and reg.get("place"):
                    scene.place = str(reg["place"])
                if not scene.light and reg.get("light"):
                    scene.light = str(reg["light"])
                if not scene.mood and reg.get("mood"):
                    scene.mood = str(reg["mood"])
                if not scene.props and isinstance(reg.get("props"), list):
                    scene.props = [str(x) for x in reg["props"][:3]]
                scene.prompt = compose_scene_prompt(scene, run.visual_bible)
            else:
                to_refine.append(scene)

        if not to_refine or self.llm is None or not getattr(self.llm, "is_live", False):
            return

        scene_items = []
        for scene in to_refine:
            rng = scene.page_range or [0, max(0, len(pages) - 1)]
            start = max(0, int(rng[0]))
            end = min(len(pages) - 1, int(rng[-1])) if pages else -1
            excerpt = ""
            if pages and start <= end:
                joined = "\n".join(strip_scene_marks(pages[i])[0] for i in range(start, end + 1))
                excerpt = joined[:240]
            scene_items.append(
                f'- anchor_id="{scene.anchor_id}" | 已知地点="{scene.place}" | 时段="{scene.time_of_day}" '
                f'| 天气="{scene.weather}" | 片段："{excerpt}"'
            )

        genre_hint = node.genre or (run.intent.genre if run.intent else "realistic")
        world_hint = run.intent.world if run.intent else "realistic"
        system_prompt = (
            "你是互动叙事游戏场景美术导演。根据片段提炼用于 16:9 纯空景文生图的环境视觉要素。"
            "只描写空间结构、陈设器物、材质质感、自然光线与天气氛围；"
            "严禁出现任何人物、人称代词、角色动作、对话内容、排版留白词或文字标牌。"
            "只输出合法 JSON 对象，不要 Markdown。"
        )
        user_prompt = (
            f"题材：{genre_hint}，世界观：{world_hint}\n"
            "请为以下场景分别提炼纯空景视觉要素：\n"
            + "\n".join(scene_items)
            + "\n\n输出 JSON 格式：\n"
            '{"scenes":[{"anchor_id":"...","place":"具体空间名(<=12字)","time_of_day":"时段(<=6字)",'
            '"weather":"天气或空气质感(<=8字)","light":"光线描述(<=16字)",'
            '"mood":"氛围词(<=8字)","visual_details":"2到3个纯静态环境陈设或建筑细节，逗号分隔(<=40字)"}]}'
        )
        try:
            data = await asyncio.wait_for(
                self.llm.chat_json(
                    system_prompt, user_prompt, temperature=0.2, max_tokens=420,
                    required_keys=("scenes",),
                ),
                timeout=8.0,
            )
        except Exception as exc:  # noqa: BLE001 - 精炼失败或超时直接沿用规则 Prompt，不挡出图
            logger.debug("场景视觉精炼跳过 node=%s: %s", node.node_id, exc)
            return

        items = data.get("scenes") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return
        by_anchor = {
            str(item.get("anchor_id") or "").strip(): item
            for item in items
            if isinstance(item, dict) and str(item.get("anchor_id") or "").strip()
        }
        for scene in to_refine:
            item = by_anchor.get(scene.anchor_id)
            if not item:
                continue
            p_clean = sanitize_scene_clause(str(item.get("place") or ""), max_len=16)
            if p_clean:
                scene.place = p_clean
            t_clean = sanitize_scene_clause(str(item.get("time_of_day") or ""), max_len=10)
            if t_clean and not scene.time_of_day:
                scene.time_of_day = t_clean
            w_clean = sanitize_scene_clause(str(item.get("weather") or ""), max_len=12)
            if w_clean and not scene.weather:
                scene.weather = w_clean
            l_clean = sanitize_scene_clause(str(item.get("light") or ""), max_len=24)
            if l_clean:
                scene.light = l_clean
            m_clean = sanitize_scene_clause(str(item.get("mood") or ""), max_len=12)
            if m_clean:
                scene.mood = m_clean
            vd_clean = sanitize_scene_clause(str(item.get("visual_details") or ""), max_len=48)
            if vd_clean:
                props = [s.strip() for s in re.split(r"[，,、]+", vd_clean) if s.strip()][:3]
                if props:
                    scene.props = props
            scene.prompt = compose_scene_prompt(scene, run.visual_bible)
            run.scene_registry[scene.anchor_id] = {
                "place": scene.place,
                "time_of_day": scene.time_of_day,
                "weather": scene.weather,
                "light": scene.light,
                "mood": scene.mood,
                "props": list(scene.props),
                "prompt": scene.prompt,
                "refined": True,
            }

    @staticmethod
    def _has_valid_bg(bgs: list[dict[str, Any]]) -> bool:
        for bg in bgs:
            url = str((bg or {}).get("url") or "")
            if url and not url.startswith("placeholder://"):
                return True
        return False

    @staticmethod
    def _has_ready_portrait(portraits: list[dict[str, Any]]) -> bool:
        return any(str((pt or {}).get("status") or "") == "ready" for pt in portraits)

    async def _gen_node_assets(self, node_id: str, profiles, node: StoryNode, run: StoryRun) -> None:
        """按分镜清单出图：多场景节点先并发产出首背景+全立绘并 partial 落库（配合自动进游戏），再补齐其余场景。"""
        from app.modules.story.models import VisualAsset

        try:
            node.visual = node.visual or VisualAsset(status="pending")
            plan = node.visual_plan
            is_library_only = bool(getattr(self._image_gen, "is_library_only", False))

            # 画风族与立绘侧同源：背景 prompt 前置同一族锚点，保证人物与背景像同一画师所画。
            bg_genre = getattr(node, "genre", "") or getattr(run.intent, "genre", "") or ""
            bg_family = family_for(bg_genre, getattr(run.intent, "writing_style", "") or "")
            style_key = run.visual_bible.style_fingerprint() if run.visual_bible else ""
            neg = run.visual_bible.negative_prompt if run.visual_bible else ""

            scenes = plan.scenes if plan and plan.scenes else []
            # 先尝试匹配静态场景库并锁定；命中库图（或纯本地库模式）无需调 LLM 精炼背景 prompt。
            assigned_map: dict[str, str] = {}
            for s in scenes:
                assigned_map[s.anchor_id] = self._assign_library_scene(
                    run, s, genre=bg_genre, art_family=bg_family,
                )
            skip_refine = {aid for aid, lib_key in assigned_map.items() if lib_key}
            if scenes and not is_library_only and len(skip_refine) < len(scenes):
                await self._refine_node_scene_prompts(run, node, skip_anchors=skip_refine)

            # 立绘：只对分镜里实际出场的人物出图；增量定妆保证跨章同一张脸。
            present_ids = set(plan.present_characters) if plan else set()
            protagonist_ids = {
                p.person_id for p in run.ledger.persons
                if p.role and PersonRecord.normalized_role(p.role) == "protagonist"
            }
            to_draw = [
                p for p in profiles
                if not (present_ids and p.character_id not in present_ids and p.character_id not in protagonist_ids)
            ]
            for p in to_draw:
                self._ensure_character_visual(run, p)
                # 定妆 prompt 落定后再分配库图：主角先挑、配角按序，exclude 保证不撞脸，
                # 结果写进 run.portrait_assignments 跨章锁定。
                self._assign_library_portrait(run, p)

            async def _one_portrait(p, state):
                portrait = await self._image_gen.ensure_portrait(p, state)
                # 瞬时超时/限流会降级成占位图，这里即时重试一次（retry_count 记数）；纯本地库模式不重试。
                if portrait.url.startswith("placeholder://") and not is_library_only:
                    node.visual.retry_count += 1
                    portrait = await self._image_gen.ensure_portrait(p, state)
                return {
                    "character_id": portrait.character_id,
                    "url": portrait.url,
                    "slot": portrait.slot,
                    "state": portrait.state,
                    "status": "ready" if not portrait.url.startswith("placeholder://") else "failed",
                }

            async def _draw_portraits() -> list[dict[str, Any]]:
                out: list[dict[str, Any]] = []
                if to_draw:
                    idles = await asyncio.gather(*[_one_portrait(p, "idle") for p in to_draw])
                    speakings = await asyncio.gather(*[_one_portrait(p, "speaking") for p in to_draw])
                    for idle, speaking in zip(idles, speakings):
                        out.append(idle)
                        out.append(speaking)
                return out

            def _scene_meta(s) -> dict[str, Any]:
                return {
                    "library_key": assigned_map.get(s.anchor_id, ""),
                    "place": s.place,
                    "time_of_day": s.time_of_day,
                    "weather": s.weather,
                    "genre": bg_genre,
                    "exclude_scenes": set(run.scene_assignments.values()),
                }

            if len(scenes) > 1 and hasattr(self._image_gen, "ensure_scene"):
                # 多场景：首背景 + 立绘并发完成后立刻 partial 落库，前端即可自动淡入游戏舞台；
                # 其余场景随后异步补齐再置 ready。
                first_scene = scenes[0]
                first_meta = _scene_meta(first_scene)
                first_bg, portraits = await asyncio.gather(
                    self._call_ensure_scene(
                        first_scene.anchor_id,
                        first_scene.prompt,
                        art_family=bg_family,
                        style_key=style_key,
                        negative_prompt=neg,
                        **first_meta,
                    ),
                    _draw_portraits(),
                )
                pending_extras = [{"url": "", "status": "pending"} for _ in scenes[1:]]
                async with self.run_lock(run.run_id):
                    node.visual.background = first_bg
                    node.visual.extra_backgrounds = pending_extras
                    node.visual.portraits = portraits
                    node.visual.status = "partial"
                    run.updated_at = utc_now()
                    await self._persist_run(run)

                rest_bgs = await self._call_ensure_scenes(
                    [(s.anchor_id, s.prompt) for s in scenes[1:]],
                    art_family=bg_family,
                    style_key=style_key,
                    negative_prompt=neg,
                    genre=bg_genre,
                    scene_metas=[_scene_meta(s) for s in scenes[1:]],
                )
                backgrounds = [first_bg, *rest_bgs]
                async with self.run_lock(run.run_id):
                    node.visual.background = first_bg
                    node.visual.extra_backgrounds = rest_bgs
                    is_ready = self._has_valid_bg(backgrounds) or (
                        is_library_only and self._has_ready_portrait(portraits)
                    )
                    node.visual.status = "ready" if is_ready else "failed"
                    run.updated_at = utc_now()
                    await self._persist_run(run)
            else:
                if scenes:
                    bg_coro = self._call_ensure_scenes(
                        [(s.anchor_id, s.prompt) for s in scenes],
                        art_family=bg_family,
                        style_key=style_key,
                        negative_prompt=neg,
                        genre=bg_genre,
                        scene_metas=[_scene_meta(s) for s in scenes],
                    )
                else:
                    async def _single_fallback_bg() -> list[dict[str, Any]]:
                        scene_desc = await self._extract_scene(node.narrative, run)
                        exclude_used = set(run.scene_assignments.values())
                        if hasattr(self._image_gen, "ensure_scene"):
                            return [await self._call_ensure_scene(
                                node_id,
                                scene_desc,
                                art_family=bg_family,
                                style_key=style_key,
                                negative_prompt=neg,
                                genre=bg_genre,
                                exclude_scenes=exclude_used,
                            )]
                        return await self._call_ensure_scenes(
                            [(node_id, scene_desc)],
                            art_family=bg_family,
                            style_key=style_key,
                            negative_prompt=neg,
                            genre=bg_genre,
                            scene_metas=[{"genre": bg_genre, "exclude_scenes": exclude_used}],
                        )
                    bg_coro = _single_fallback_bg()

                backgrounds, portraits = await asyncio.gather(bg_coro, _draw_portraits())
                async with self.run_lock(run.run_id):
                    node.visual.background = backgrounds[0] if backgrounds else {}
                    node.visual.extra_backgrounds = backgrounds[1:]
                    node.visual.portraits = portraits
                    is_ready = self._has_valid_bg(backgrounds) or (
                        is_library_only and self._has_ready_portrait(portraits)
                    )
                    node.visual.status = "ready" if is_ready else "failed"
                    run.updated_at = utc_now()
                    # 图片生成在异步任务里完成，走 run_lock + _persist_run 由 StoryRunStore 统一递增版本，
                    # 避免手动 run.version += 1 在并发写库时触发版本冲突并覆写刚生成的配图。
                    await self._persist_run(run)
        except Exception as exc:  # noqa: BLE001 - 出图失败只影响配图，不挡阅读
            logger.warning("[image] 节点生图失败 node=%s: %s", node_id, exc)
            async with self.run_lock(run.run_id):
                if node.visual is not None:
                    node.visual.status = "failed"
                    run.updated_at = utc_now()
                    await self._persist_run(run)

    async def _extract_scene(self, narrative: str, run: StoryRun) -> str:
        """用 LLM 从正文精准提取场景（复用 llm 网关）；降级用正文开头。"""
        try:
            if self.llm and self.llm.is_live:
                scene = await self.llm.chat_text(
                    "你是场景提取器。从这段故事里提取一个用于生成背景图的场景描述（地点+时间+氛围，15字内，只输出描述本身）：",
                    narrative[:200], temperature=0.3, max_tokens=50,
                )
                if scene and scene.strip():
                    return scene.strip()[:30]
        except Exception:
            pass
        return narrative[:80].strip() or (run.intent.theme if run.intent else "生活场景")

    def get_node_assets(self, node_id: str) -> dict | None:
        """取节点的分层资产（背景 + 立绘）；生图尚未完成时返回 None。"""
        return self._node_assets.get(node_id)

