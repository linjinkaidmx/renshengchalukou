"""《人生岔路口》新内核数据契约（严格对应产品架构蓝图 §1~§3、§7~§8、§11）。

设计原则：
- 主 Agent 独握全局状态：Intent / 因果账本三表 / 体量规划 / 故事树。
- 搜索、拼接 Agent 无状态：每次调用由主 Agent 喂一份上下文，回统一格式。
- 因果账本三张表：人物 / 时间线 / 事件；事实带 path_scope，避免跨分支串味。
- 叙事人称固定第二人称"你"；知乎原帖里的"我"只是素材真实度信号。
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from .pipeline.schemas import NarrativeGap, RawPostItem, StoryBlueprint


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# 基础类型
# ---------------------------------------------------------------------------

WorldView = Literal["realistic", "surreal"]  # 本格(现实) / 变革(超现实)
RunStatus = Literal[
    "intent", "opening", "selecting_opening", "running", "completed", "archived"
]
TensionType = Literal["bold", "steady", "twist"]  # 激进 / 求稳 / 转向
StageKind = Literal["intro", "development", "turn", "climax", "ending"]  # 起承转合


# ---------------------------------------------------------------------------
# Intent（入口对话 Agent 的产物；前半段组员负责，本内核只消费）
# ---------------------------------------------------------------------------

class Intent(BaseModel):
    """故事意图：本局一旦确定就不轻易改，是所有 Agent 的共同输入。

    前半段 AI 对话（组员实现）负责产出它；本内核提供 from_legacy_intent 做兼容对接，
    使组员代码接进来时无需改动后半段。
    """

    world: WorldView = "realistic"
    theme: str = ""                       # 主题：想经历什么故事
    tone: str = ""                        # 情感基调
    takeaway: str = ""                    # 想带走什么
    duration_estimate: str = "medium"    # 预计体验时长（short/medium/long、"10"/"10分钟" 等）
    # 题材（决定整套写作提示词）：realistic/romance/healing/angst/uplift/suspense/horror/fantasy；
    # 留空则由 genre_prompts.select_genre 按 tone/theme 自动推断
    genre: str = ""
    # 指定文风（留空或 default 时按题材 pack 默认文风；可选 ancient/webnovel/modern/light_novel）
    writing_style: str = ""
    keywords: list[str] = Field(default_factory=list)

    # 前半段可选直接给出的主角提示；不给则由主 Agent 开局定死
    protagonist_hint: dict[str, str] = Field(default_factory=dict)

    @classmethod
    def from_blueprint_tables(cls, tables: dict[str, Any]) -> "Intent":
        """蓝图 §6.4 三表契约 → Intent（下游唯一入口，不读原始对话）。

        主题取表一 story_wish；基调取 tone；体量取 time_budget.minutes；
        题材与检索词取表二推导结果；主角提示留空由主 Agent 开局定死（性别不向用户收集）。
        """
        user = dict(tables.get("user_facts") or {})
        derived = dict(tables.get("derived") or {})
        locks = dict(tables.get("locks") or {})
        budget = user.get("time_budget") or {}
        minutes = budget.get("minutes") if isinstance(budget, dict) else None
        minutes_text = f"{int(minutes)}分钟" if isinstance(minutes, int) and minutes > 0 else "medium"

        anchored = dict(locks.get("anchored") or {})
        # 表三定死的是锚定项：优先用它判世界观，不再让开局自己猜
        world_raw = str(anchored.get("genre") or derived.get("genre") or "realistic")
        world: WorldView = (
            "surreal" if any(k in world_raw for k in ("奇幻", "科幻", "fantasy", "surreal", "怪谈", "修仙", "悬疑"))
            else "realistic"
        )
        keywords = [
            str(x) for x in (derived.get("retrieval_queries") or [])
            if isinstance(x, str) and x.strip()
        ][:5]
        # 表三锚定项 → protagonist_hint，开局据此定主角，不用默认"林舟/26岁"
        snapshot = dict(anchored.get("protagonist_snapshot") or {})
        hint: dict[str, str] = {}
        for key in ("name", "age", "identity", "background", "description"):
            value = snapshot.get(key) or anchored.get(key)
            if isinstance(value, (str, int)) and str(value).strip():
                hint[key] = str(value).strip()
        # 若用户在表一选定了男主/女主，锁定 hint["gender"] 为 "男"/"女"；选「都行」或 unspecified 则留空交给开局推断
        user_gender = user.get("protagonist_gender")
        raw_gender = (
            user_gender
            if isinstance(user_gender, str) and user_gender.strip()
            else (snapshot.get("gender") or anchored.get("gender"))
        )
        if isinstance(raw_gender, str):
            norm_gender = raw_gender.strip().lower()
            if norm_gender in {"male", "男", "男主", "男性"}:
                hint["gender"] = "男"
            elif norm_gender in {"female", "女", "女主", "女性"}:
                hint["gender"] = "女"
        user_style = str(user.get("writing_style") or "").strip().lower()
        writing_style = "" if user_style in ("", "default", "默认") else user_style
        return cls(
            world=world,
            theme=str(user.get("story_wish") or ""),
            tone=str(user.get("tone") or ""),
            takeaway=str(user.get("vibe") or ""),
            duration_estimate=minutes_text,
            genre=str(derived.get("genre") or world_raw),
            writing_style=writing_style,
            keywords=keywords,
            protagonist_hint=hint,
        )

    @classmethod
    def from_legacy_intent(cls, legacy: dict[str, Any]) -> "Intent":
        """兼容现有 onboarding / Story Weaver AskUser 的 StoryIntent 与 situation,tone,takeaway 字段。"""
        topic_tags = [str(x) for x in (legacy.get("topic_tags") or []) if x]
        genre_tags = [
            str(x) for x in (legacy.get("genre_tags") or [])
            if x and str(x) != "unlimited"
        ]
        genre = str(
            legacy.get("genre")
            or legacy.get("style")
            or legacy.get("primary_genre")
            or (genre_tags[0] if genre_tags else "")
        )

        explicit_world = str(legacy.get("world") or "").lower()
        mode_raw = str(legacy.get("mode") or "").lower()
        world_raw = explicit_world or mode_raw or "realistic"
        if explicit_world == "realistic":
            world: WorldView = "realistic"
        elif world_raw in {"surreal", "horror", "fantasy", "supernatural"}:
            world = "surreal"
        elif genre.lower() in {"supernatural", "fantasy"} or any(
            g.lower() in {"supernatural", "fantasy"} for g in genre_tags
        ):
            world = "surreal"
        else:
            world = "realistic"

        raw_keywords = [
            str(x) for x in (legacy.get("keywords") or legacy.get("extra_keywords") or []) if x
        ]
        keywords = list(dict.fromkeys([*raw_keywords, *topic_tags]))

        theme = str(legacy.get("theme") or legacy.get("situation") or "")
        if not theme and topic_tags:
            theme = "、".join(topic_tags)

        target_minutes_raw = legacy.get("target_minutes")
        if isinstance(target_minutes_raw, (list, tuple)):
            target_minutes_val = str(target_minutes_raw[0]) if target_minutes_raw else ""
        elif target_minutes_raw is not None:
            target_minutes_val = str(target_minutes_raw)
        else:
            target_minutes_val = ""

        protagonist_hint = {
            k: str(v)
            for k, v in (legacy.get("protagonist_hint") or {}).items()
            if v
        }
        # V2-A 的入口采集只向既有 Intent 增加 description，不改变其他字段。
        if str(legacy.get("protagonist_description") or "").strip() and "description" not in protagonist_hint:
            protagonist_hint["description"] = str(legacy.get("protagonist_description") or "")

        legacy_style = str(legacy.get("writing_style") or "").strip().lower()
        writing_style = "" if legacy_style in ("", "default", "默认") else legacy_style

        return cls(
            world=world,
            theme=theme,
            tone=str(legacy.get("tone") or ""),
            takeaway=str(legacy.get("takeaway") or ""),
            duration_estimate=str(
                legacy.get("duration_estimate")
                or target_minutes_val
                or legacy.get("duration_tier")
                or "medium"
            ),
            genre=genre,
            writing_style=writing_style,
            keywords=keywords[:8],
            protagonist_hint=protagonist_hint,
        )


# ---------------------------------------------------------------------------
# 因果账本三张表（主 Agent 持有，渐进写入）
# ---------------------------------------------------------------------------

class AppearanceProfile(BaseModel):
    """可视化外貌字段。未提供的信息保持 None，模糊描述进入 unresolved_descriptors。"""

    age_range: str | None = None
    gender: str | None = None
    hairstyle: str | None = None
    clothing: str | None = None
    body_type: str | None = None
    temperament: list[str] = Field(default_factory=list)
    distinctive_features: list[str] = Field(default_factory=list)
    unresolved_descriptors: list[str] = Field(default_factory=list)
    inferred_fields: list[str] = Field(default_factory=list)
    inference_notes: dict[str, str] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# 视觉层（分镜 + 文生图）：全局风格锁死、角色身份锁死、只有每章场景与镜头变化。
# ---------------------------------------------------------------------------

class VisualBible(BaseModel):
    """整局共享的美术风格设定，开局生成一次后锁定。

    为什么要锁：不锁的话第一章写实、第二章动漫，看着像两个游戏拼起来。
    style_version 变化即代表风格被换掉，缓存键带它，旧图自动失效。
    """

    art_style: str = ""                    # 整局基础画风，如"电影感写实、低饱和、轻胶片颗粒"
    scene_style: str = ""                  # 纯空景/环境绘画风格与材质，严禁人物/五官/皮肤/服饰描写
    palette: str = ""                      # 主/辅/强调色
    lighting: str = ""                     # 统一光线
    composition: str = ""                  # 构图留白规则（给立绘留位）
    scene_composition: str = ""            # 纯空景 16:9 满幅构图规则，严禁白边/边框/人物站位描写
    negative_prompt: str = ""              # 全局负面词：文字/水印/多余人物/畸形手
    style_version: int = 1
    locked: bool = True

    def style_fingerprint(self) -> str:
        """返回整局视觉风格指纹，用于跨对局隔离背景图缓存。"""
        parts = [
            (self.scene_style or self.art_style).strip(),
            self.palette.strip(),
            self.lighting.strip(),
            (self.scene_composition or self.composition).strip(),
            str(self.style_version),
        ]
        # 若核心画风字段全空，不生成伪指纹，保持无指纹兼容行为
        if not any(parts[:-1]):
            return ""
        raw = "|".join(parts)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]


class CharacterVisual(BaseModel):
    """角色的视觉定妆：定稿提示词 + 固定种子 + 基准图，一经确定不再改写。

    为什么要定稿：角色一致性不靠每次堆描述，靠"一张基准脸 + 固定种子 +
    表情差分从基准图改出来"。portrait_prompt 定稿后不许 LLM 再改写。
    """

    portrait_prompt: str = ""              # 定稿提示词（人物外貌 + 画风）
    face_seed: int | None = None           # 固定种子，同角色的图才可复现
    reference_url: str | None = None       # 基准图地址，表情差分走图生图的参考
    preferred_expressions: list[str] = Field(default_factory=list)
    status: str = "pending"                # pending / ready / failed
    style_version: int = 1


class SceneSpec(BaseModel):
    """一个场景：锚点决定背景图复用，其余字段决定出图提示词。"""

    scene_id: str
    anchor_id: str                         # 场景锚点，同一地点跨章复用同一张背景
    place: str = ""
    time_of_day: str = ""
    weather: str = ""
    light: str = ""
    mood: str = ""
    props: list[str] = Field(default_factory=list)
    page_range: list[int] = Field(default_factory=list)
    prompt: str = ""                       # 完整出图提示词（拼接全局画风后落定）


class Beat(BaseModel):
    """一个镜头：正文原句的切片 + 归类标签，不改一个字。"""

    scene_id: str
    page_index: int = 0
    mode: str = "narration"                # narration / dialogue / action
    text: str = ""                         # 必须是正文中连续出现的原句
    speaker_id: str | None = None          # 只能取自已知人物，不许造人
    expression: str = "idle"               # idle / speaking / happy / sad ...
    slot: str = ""                         # left / right / ""（旁白无站位）


class VisualPlan(BaseModel):
    """每章的视觉方案：要画什么、谁在场、文字怎么归类。"""

    scenes: list[SceneSpec] = Field(default_factory=list)
    beats: list[Beat] = Field(default_factory=list)
    present_characters: list[str] = Field(default_factory=list)
    source: str = "rule"                   # rule / llm，便于观测降级频率


class VisualAsset(BaseModel):
    """每章实际生成的图片资产，随节点落库与接口返回。"""

    background: dict[str, Any] = Field(default_factory=dict)  # {url, fit, focus, status}，主背景（第一场景）
    extra_backgrounds: list[dict[str, Any]] = Field(default_factory=list)  # 本节点其余场景的背景（最多再 1 张）
    portraits: list[dict[str, Any]] = Field(default_factory=list)  # [{character_id,url,slot,state,status}]
    status: str = "pending"                # pending / ready / partial / failed
    retry_count: int = 0


class BgmSelection(BaseModel):
    """一幕选中的 BGM，随剧情一起下发给前端全局播放器。

    由 music_assets 曲库按"基调×时机×节奏"打分选出；曲库为空/没匹配到时为 None，
    前端保持上一首或静默——音乐链路任何故障都不影响故事生成。
    """

    track_id: str
    title: str
    artist: str = ""
    url: str                    # /music/<filename>
    mood: str                   # 基调（平凡日常/奋斗拼搏/…/结局余韵，允许自填）
    timing: str = ""            # 使用时机（开场铺垫/剧情推进/…，允许自写）
    rhythm: str = "中"          # 快 / 中 / 慢
    fade_seconds: float = 1.5   # 渐入渐出时长
    volume: int = 60            # 建议音量 0~100
    is_default: bool = False    # True = 走了该基调默认曲兜底


class PersonRecord(BaseModel):
    """人物表一行：某人/某角色的身份、性格、关系与已表现行为。"""

    person_id: str
    name: str
    role: str = ""                        # 主角 / 配角 / 关系人
    gender: str = ""
    age: str = ""
    background: str = ""                  # 身世（开局锚定，演化需因果）
    identity: str = ""                    # 身份职业（可演化，需因果）
    traits: list[str] = Field(default_factory=list)
    relationships: dict[str, str] = Field(default_factory=dict)  # 他人 -> 关系
    observed_behaviors: list[str] = Field(default_factory=list)
    # V2-A 人物档案；person_id 是 Ledger 内稳定 ID，下游契约映射为 characterId。
    identity_hint: str = ""
    aliases: list[str] = Field(default_factory=list)
    user_description: str | None = None       # 用户原话，严禁被结构化结果覆盖
    appearance: AppearanceProfile = Field(default_factory=AppearanceProfile)
    appearance_source_text: str | None = None # 配角从最终叙事提取的证据片段
    # 视觉定妆：主角开局定，配角首次出场时定；按 person_id 锁定，不按名字。
    visual: CharacterVisual | None = None
    first_seen_node: str | None = None
    voice_id: str | None = None                # V3-A 预留，V2-A 不生成音色
    style_version: int = 1                     # 角色视觉设定版本
    path_scopes: list[str] = Field(default_factory=list)  # 支持同一人物出现在多条分支
    source_post_ids: list[str] = Field(default_factory=list)  # 人物证据来源，不等同于作者
    description_history: list[str] = Field(default_factory=list)
    merge_conflicts: dict[str, list[str]] = Field(default_factory=dict)
    path_scope: str = "shared"            # shared 或某条 path_id
    locked: bool = False                  # 身份锚：开局定死不得改

    @property
    def character_id(self) -> str:
        """与下游 V2/V3 契约对齐的只读别名。"""
        return self.person_id

    @staticmethod
    def normalized_role(role: str) -> str:
        return "protagonist" if role in {"protagonist", "主角"} else "supporting"

    def to_character_profile(self) -> dict[str, Any]:
        """V2-B/V2-C/V3-A 共用的稳定人物档案出参。"""
        scopes = self.path_scopes or [self.path_scope]
        return {
            "characterId": self.person_id,
            "name": self.name,
            "role": self.normalized_role(self.role),
            "userDescription": self.user_description,
            "appearance": self.appearance.model_dump(mode="json"),
            "unresolvedDescriptors": list(self.appearance.unresolved_descriptors),
            "inferredFields": list(self.appearance.inferred_fields),
            "inferenceNotes": dict(self.appearance.inference_notes),
            "traits": list(self.traits),
            "relationships": dict(self.relationships),
            "identityHint": self.identity_hint or self.identity,
            "firstSeenNode": self.first_seen_node,
            "pathScope": "shared" if "shared" in scopes else (scopes[0] if scopes else self.path_scope),
            "pathScopes": scopes,
            "voiceId": self.voice_id,
            "styleVersion": self.style_version,
        }


class CharacterCard(BaseModel):
    """从最终故事正文提取的配角草案；只有用户真正走过节点时才写入 Ledger。"""

    character_id: str | None = None
    name: str
    role: Literal["supporting"] = "supporting"
    gender: str = ""
    identity_hint: str = ""
    age_hint: str | None = None
    appearance_hints: list[str] = Field(default_factory=list)
    behavior_hints: list[str] = Field(default_factory=list)
    relationship_to_protagonist: str = ""
    source_node_id: str = ""
    path_id: str = ""
    source_text: str = ""
    narrative_evidence: str = ""  # 人物首次出现的叙事证据，供下游追溯
    source_post_id: str | None = None
    source_slice_id: str | None = None


class TimelineRecord(BaseModel):
    """时间线表一行：故事内一件按先后发生的事。"""

    event_id: str
    seq: int                              # 故事内先后顺序
    node_id: str = ""                     # 由哪个故事节点坐实
    description: str
    when: str = ""                        # 故事内时间标记（如"三个月后"）
    path_scope: str = "shared"


class EventRecord(BaseModel):
    """事件表一行：已确证发生的事实 + 用过的真实素材。"""

    fact_id: str
    fact: str                             # 已坐实的事实（供写完复核）
    node_id: str = ""
    source_ids: list[str] = Field(default_factory=list)  # 用过的帖子 content_id
    cause: str = ""                       # 因果账本：因 A 故 X 变成 Y
    path_scope: str = "shared"
    added_tags: list[str] = Field(default_factory=list)
    removed_tags: list[str] = Field(default_factory=list)


class ForeshadowRecord(BaseModel):
    """伏笔登记：拼接 Agent 写章回传，主 Agent 落账。前期埋、后期必须收。"""

    foreshadow_id: str
    hook: str                              # 埋下的悬念/未解之物（一句话）
    planted_at: str = ""                   # 埋下的节点 id
    resolved_at: str = ""                  # 回收的节点 id；空＝尚未回收
    payoff: str = ""                       # 回收时的交代（一句话）
    path_scope: str = "shared"

    @property
    def is_open(self) -> bool:
        return not bool(self.resolved_at)


class IdentityAnchor(BaseModel):
    """身份锚（开局浇死的承重墙）：写进提示词，不参与选片、不设门禁。"""

    protagonist_name: str = ""
    gender: str = ""
    age: str = ""
    background: str = ""
    identity: str = ""
    world: WorldView = "realistic"
    person: Literal["second"] = "second"  # 固定第二人称"你"
    factual_source_only: bool = True      # 只用真实素材
    user_avoid: list[str] = Field(default_factory=list)  # 用户雷区，提及即硬锁


class Ledger(BaseModel):
    """因果账本 = 身份锚 + 三张表 + 因果登记。主 Agent 唯一持有。"""

    anchor: IdentityAnchor = Field(default_factory=IdentityAnchor)
    persons: list[PersonRecord] = Field(default_factory=list)
    timeline: list[TimelineRecord] = Field(default_factory=list)
    events: list[EventRecord] = Field(default_factory=list)
    causality: list[str] = Field(default_factory=list)  # "因A故X变Y" 明文账
    foreshadows: list[ForeshadowRecord] = Field(default_factory=list)  # 伏笔：前期埋后期收

    @staticmethod
    def scope_matches(scope: str, path_id: str) -> bool:
        """路径作用域匹配：shared 全局可见；其余按「祖先链」前缀匹配。

        走岔路后当前路径是祖先路径的延伸（如 a/c1 -> a/c1/c2），
        祖先上已坐实的事实必须能被继承，否则每走一步都会「失忆」。
        """
        if scope == "shared":
            return True
        if not path_id or path_id == "shared":
            return True
        return path_id == scope or path_id.startswith(scope + "/")

    def person_snapshot(self, path_id: str = "shared", limit: int = 12) -> list[dict[str, Any]]:
        """取喂料切片：主角 + 当前路径相关人物（含 shared）。"""
        rows = [
            {
                **p.model_dump(mode="json"),
                "characterId": p.person_id,
                "role": p.normalized_role(p.role),
                "path_scopes": p.path_scopes or [p.path_scope],
            }
            for p in self.persons
            if self.person_scope_matches(p, path_id)
        ]
        return rows[:limit]

    @staticmethod
    def person_scope_matches(person: PersonRecord, path_id: str) -> bool:
        """人物可见性：shared 全局可见，其余只沿祖先路径继承，不跨兄弟分支。"""
        scopes = person.path_scopes or [person.path_scope]
        if "shared" in scopes:
            return True
        if not path_id or path_id == "shared":
            return False
        return any(path_id == scope or path_id.startswith(scope + "/") for scope in scopes if scope)

    def person_identity_index(self, path_id: str | None = None) -> list[dict[str, Any]]:
        """仅供人物识别 Agent 做身份消歧；不注入叙事正文，避免兄弟分支串线。"""
        return [
            {
                "characterId": p.person_id,
                "name": p.name,
                "aliases": list(p.aliases),
                "role": p.normalized_role(p.role),
                "identityHint": p.identity_hint or p.identity,
                "visibleOnPath": path_id is None or self.person_scope_matches(p, path_id),
                "relationshipToProtagonist": p.relationships.get("protagonist", "") if path_id is None or self.person_scope_matches(p, path_id) else "",
                "appearanceHints": list(p.appearance.distinctive_features) if path_id is None or self.person_scope_matches(p, path_id) else [],
                "pathScopes": p.path_scopes or [p.path_scope],
            }
            for p in self.persons
        ]

    def character_profiles(self, path_id: str = "shared") -> list[dict[str, Any]]:
        """下游消费的 camelCase 人物档案；沿用现有 Ledger 存储。"""
        return [
            p.to_character_profile()
            for p in self.persons
            if self.person_scope_matches(p, path_id)
        ]

    def fact_snapshot(self, path_id: str = "shared", limit: int = 12) -> list[str]:
        """取喂料切片：已确证事实（含 shared）。"""
        facts = [
            e.fact for e in self.events
            if self.scope_matches(e.path_scope, path_id)
        ]
        return facts[-limit:]

    def timeline_snapshot(self, path_id: str = "shared", limit: int = 10) -> list[str]:
        rows = sorted(
            (t for t in self.timeline if self.scope_matches(t.path_scope, path_id)),
            key=lambda t: t.seq,
        )
        return [f"{t.seq}. {t.description}" for t in rows[-limit:]]

    def foreshadow_snapshot(self, path_id: str = "shared", limit: int = 8) -> dict[str, list[str]]:
        """喂给拼接 Agent 的伏笔切片：未回收的必须收，已回收的别重复埋。"""
        visible = [f for f in self.foreshadows if self.scope_matches(f.path_scope, path_id)]
        return {
            "open": [f.hook for f in visible if f.is_open][-limit:],
            "closed": [f.hook for f in visible if not f.is_open][-limit:],
        }

    def apply_foreshadow_delta(
        self, delta: dict[str, Any] | None, node_id: str, path_id: str = "shared"
    ) -> None:
        """把拼接 Agent 回传的伏笔增量落账：新埋 + 回收。"""
        if not isinstance(delta, dict):
            return
        planted = delta.get("planted") or []
        resolved = delta.get("resolved") or []
        for i, hook in enumerate(planted):
            if not isinstance(hook, str) or not hook.strip():
                continue
            text = " ".join(hook.split())[:120]
            if any(f.hook == text and f.is_open for f in self.foreshadows):
                continue
            self.foreshadows.append(ForeshadowRecord(
                foreshadow_id=f"fs-{len(self.foreshadows) + 1}",
                hook=text, planted_at=node_id, path_scope=path_id,
            ))
        for i, item in enumerate(resolved):
            if isinstance(item, str):
                hook, payoff = item, ""
            elif isinstance(item, dict):
                hook, payoff = item.get("hook") or "", item.get("payoff") or ""
            else:
                continue
            if not isinstance(hook, str) or not hook.strip():
                continue
            text = " ".join(hook.split())[:120]
            for f in self.foreshadows:
                if f.hook == text or (text and text in f.hook) or (f.hook and f.hook in text):
                    if f.is_open:
                        f.resolved_at = node_id
                        f.payoff = " ".join(str(payoff).split())[:120]
                    break

    def modal_slice(self, path_id: str = "shared") -> dict[str, Any]:
        """一次喂给拼接 Agent 的账本切片（提醒，不是门禁）。"""
        return {
            "anchor": self.anchor.model_dump(),
            "persons": self.person_snapshot(path_id),
            "timeline": self.timeline_snapshot(path_id),
            "facts": self.fact_snapshot(path_id),
            "causality": self.causality[-6:],
            "foreshadows": self.foreshadow_snapshot(path_id),
        }

    def used_source_ids(self, path_id: str = "shared") -> set[str]:
        out: set[str] = set()
        for e in self.events:
            if self.scope_matches(e.path_scope, path_id):
                out.update(e.source_ids)
        return out


# ---------------------------------------------------------------------------
# 体量规划（时长 → 体量 → 起承转合 → 结局判定）
# ---------------------------------------------------------------------------

MIN_ROUNDS, MAX_ROUNDS = 3, 12
TIER_MINUTES = {"short": 5, "medium": 10, "long": 20}


def rounds_for_minutes(minutes: int) -> int:
    """体验时长 → 抉择回合数（不含结局章）。产品口径：短=4 回合（共 5 幕）、
    中=7 回合（共 8 幕）、长=11 回合（共 12 幕）；自定义分钟数分段落档。"""
    if minutes <= 6:
        return 4
    if minutes <= 12:
        return 7
    if minutes <= 16:
        return 9
    return 11


def _split_stage_quota(rounds: int) -> dict[str, int]:
    """把 rounds 个抉择回合按起承转合切成配额（结局回合另算 1）。"""
    intro = max(1, round(rounds * 0.2))
    turn = max(1, round(rounds * 0.2))
    climax = max(1, round(rounds * 0.15))
    development = max(0, rounds - intro - turn - climax)
    # 回合太少时从「起」里匀出名额，保证总和 == rounds
    overflow = intro + development + turn + climax - rounds
    while overflow > 0 and intro > 1:
        intro -= 1
        overflow -= 1
    while overflow > 0 and turn > 1:
        turn -= 1
        overflow -= 1
    return {"intro": intro, "development": development, "turn": turn, "climax": climax, "ending": 1}


def parse_minutes(duration: str) -> int:
    """'10' / '10分钟' / '10min' -> 10；short/medium/long（及中文）走档位。"""
    d = (duration or "").strip().lower()
    m = re.search(r"(\d+)", d)
    if m:
        return int(m.group(1))
    if any(x in d for x in ("short", "短", "quick", "快")):
        return TIER_MINUTES["short"]
    if any(x in d for x in ("long", "长", "deep", "深")):
        return TIER_MINUTES["long"]
    return TIER_MINUTES["medium"]


class BudgetPlan(BaseModel):
    """体量规划：体验时长 -> 抉择回合数 -> 起承转合配额 -> 每回合页数。

    口径：
    - target_nodes = 用户要做的抉择次数（= 带选项的回合数）。根回合 depth=0，
      第 k 次选择后到达 depth=k；depth == target_nodes 的那一回合就是结局回合。
    - 每回合是一章 8~10 页的连载（每页约 70~110 字，一页一镜），两次抉择之间隔着这一整章。
    - target_nodes 指「用户实际走过的」回合，不是整棵预生成树的节点数。
    """

    target_minutes: int = 10
    target_nodes: int = 10                 # 抉择回合数
    branch_per_node: int = 3               # 每回合选项数
    stage_quota: dict[StageKind, int] = Field(
        default_factory=lambda: _split_stage_quota(10)  # type: ignore[arg-type]
    )
    ending_node_min: int = 11              # 路径长度（含根）达到它才允许收束
    # 一页一镜：页数变多、每页变短，配合分镜化；钩子/反转等写法要求不变。
    pages_per_node: tuple[int, int] = (8, 10)
    page_chars: tuple[int, int] = (70, 110)
    paragraph_words: tuple[int, int] = (800, 1300)  # 一回合总字数（粗粒度，供展示）

    @classmethod
    def from_duration(cls, duration: str) -> "BudgetPlan":
        minutes = max(1, parse_minutes(duration))
        rounds = max(MIN_ROUNDS, min(MAX_ROUNDS, rounds_for_minutes(minutes)))
        # 一页一镜：8~10 页、每页 70~110 字，与字段默认值保持一致。
        pages = (8, 10)
        page_chars = (70, 110)
        return cls(
            target_minutes=minutes,
            target_nodes=rounds,
            branch_per_node=3,
            stage_quota=_split_stage_quota(rounds),  # type: ignore[arg-type]
            ending_node_min=rounds + 1,
            pages_per_node=pages,
            page_chars=page_chars,
            paragraph_words=(pages[0] * page_chars[0], pages[1] * page_chars[1]),
        )

    def stage_for_depth(self, depth: int) -> StageKind:
        """第 depth 回合（根=0）处在起承转合哪一段；depth >= target_nodes 即结局。"""
        if depth >= self.target_nodes:
            return "ending"
        cursor = 0
        for kind in ("intro", "development", "turn", "climax"):
            cursor += self.stage_quota.get(kind, 0)  # type: ignore[call-overload]
            if depth < cursor:
                return kind  # type: ignore[return-value]
        return "climax"

    def structure_role_for_depth(self, depth: int) -> str:
        """全局反转调度（确定性规则，反转硬性 ≤2 次）：
        - 首幕（depth 0）：hook 强钩子
        - 中段约 60% 处：twist 全局唯一一次反转
        - 结局章：长局（≥9 回合）double_twist 二次反转，否则 settle 收束
        - 其余章节：build 蓄力埋线
        """
        if depth <= 0:
            return "hook"
        if depth >= self.target_nodes:
            return "double_twist" if self.target_nodes >= 9 else "settle"
        if depth > 1 and depth == round(self.target_nodes * 0.6):
            return "twist"
        return "build"

    def phase_for_depth(self, depth: int) -> float:
        target = max(1, self.target_nodes)
        return round(min(0.95, 0.10 + 0.8 * depth / target), 3)


# ---------------------------------------------------------------------------
# 搜索 Agent：调用上下文与回传素材（蓝图 §7）
# ---------------------------------------------------------------------------

class RetrievalDirective(BaseModel):
    """主 Agent 每步喂给搜索 Agent 的上下文（一次调用 = 一次搜索）。"""

    run_id: str
    node_id: str = ""
    step_index: int = 0
    intent: Intent
    ledger_slice: dict[str, Any] = Field(default_factory=dict)  # 喂相关性，不卡一致性
    budget_slice: dict[str, Any] = Field(default_factory=dict)  # 体量当前阶段
    custom_queries: list[str] = Field(default_factory=list)     # 预判关键词，优先用
    last_choice_label: str | None = None
    exclude_content_ids: list[str] = Field(default_factory=list)
    count: int = 20                       # 宁可多搜，开局 20~30、后续 8~10


class HeadSlice(BaseModel):
    """开头胶囊：用来写故事开头。"""

    slice_id: str
    source_post_id: str
    title: str = ""
    author_name: str = ""
    url: str = ""
    opening_scene: str = ""
    raw_excerpt: str = ""                 # 原帖开头原文，保真实感
    hook_tension: float = 0.5
    initial_tags: list[str] = Field(default_factory=list)


class BodySlice(BaseModel):
    """中段胶囊：cause_action 直接当玩家选项，保留原文细节。"""

    slice_id: str
    source_post_id: str
    title: str = ""
    author_name: str = ""
    url: str = ""
    phase_score: float = 0.3              # 进程水位（早期/中期/危机/高潮）
    stage_type: StageKind = "development"
    preconditions: list[str] = Field(default_factory=list)
    incompatible_tags: list[str] = Field(default_factory=list)
    added_tags: list[str] = Field(default_factory=list)
    removed_tags: list[str] = Field(default_factory=list)
    cause_action: str = ""                # 触发动作 -> 玩家选项文案
    turning_point: str = ""               # 转折结果
    vivid_details: str = ""               # 原文 350~700 字关键细节，禁止洗稿浓缩
    emotional_polarity: float = 0.0
    source_kind: Literal["zhihu", "agent_knowledge"] = "zhihu"
    search_hint: str = ""                 # 走这条路下一段搜什么


class MaterialPack(BaseModel):
    """搜索 Agent 输出：原文全文 + 切片胶囊 + 来源标记（蓝图 §7.6）。"""

    content_id: str
    title: str = ""
    author_name: str = ""
    url: str = ""
    content_text: str = ""                # 原文全文，留底备查
    vote_up_count: int = 0
    comment_count: int = 0
    rank_score: float = 0.0
    story_signal: float = 0.0
    retrieval_source: str = "local_corpus"  # live_cli/live_api/local_corpus/fallback
    head: HeadSlice | None = None
    bodies: list[BodySlice] = Field(default_factory=list)
    path_scope: str = "shared"


class SearchResult(BaseModel):
    """一次搜索的回传：统一格式，供主 Agent 转交拼接 Agent。"""

    materials: list[MaterialPack] = Field(default_factory=list)
    queries: list[str] = Field(default_factory=list)
    degraded: bool = False
    breakdown: dict[str, int] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)

    @property
    def all_bodies(self) -> list[BodySlice]:
        out: list[BodySlice] = []
        for m in self.materials:
            out.extend(m.bodies)
        return out

    @property
    def all_heads(self) -> list[HeadSlice]:
        return [m.head for m in self.materials if m.head is not None]


class QuoteAnchor(BaseModel):
    """拆分时标出的原文锚点：只取少量，用来保住原帖质感，不替代全文。"""

    paragraph_index: int = 0
    quote: str = ""
    why: str = ""


class SourceDigest(BaseModel):
    """搜索 Agent 对 Top1 原文的叙述式拆分稿。

    字段块固定，内容是叙述文本；不是严格逐字段抽取，也不是故事正文。
    """

    summary: str = ""
    outline: str = ""
    characters: str = ""
    timeline: str = ""
    rewrite_points: str = ""
    quote_anchors: list[QuoteAnchor] = Field(default_factory=list)
    mode: Literal["llm", "rule_based"] = "rule_based"


class OpeningSearchPackage(BaseModel):
    """开局检索新回传：Top1 原文 + 拆分稿 + 备用 4 篇 + 诊断。"""

    top1: RawPostItem | None = None
    digest: SourceDigest | None = None
    backup: list[RawPostItem] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# 拼接 Agent：调用上下文与故事节点（蓝图 §8）
# ---------------------------------------------------------------------------

class CompositionDirective(BaseModel):
    """主 Agent 喂给拼接 Agent 的上下文。"""

    run_id: str
    node_id: str
    intent: Intent
    ledger_slice: dict[str, Any]          # 账本喂料（提醒，不是门禁）
    budget_slice: dict[str, Any]
    materials: list[MaterialPack]
    step_index: int = 0
    stage_kind: StageKind = "development"
    phase_score: float = 0.3
    is_opening: bool = False
    is_ending: bool = False
    # 上一段正文的结尾（衔接用）：只给"停在哪"，不放开头的场景，
    # 否则模型会把已写过的场面（天气/道具/动作）当新素材再抄一遍。
    previous_tail: str = ""
    previous_choice: str = ""             # 用户在上一段做的选择
    # 节奏与题材（主 Agent 按体量规划 + Intent 填写）
    genre: str = ""                       # 题材 pack id，决定整套写作提示词
    total_rounds: int = 10                # 全篇抉择回合数
    pages_per_node: tuple[int, int] = (8, 10)
    page_chars: tuple[int, int] = (70, 110)


class MiniGameConfig(BaseModel):
    """附着在故事选项上的小游戏配置；没有配置时沿用原选择流程。"""

    type: str
    title: str = "过场挑战"
    config: dict[str, Any] = Field(default_factory=dict)
    failure_choice_id: str


class SpeechSegment(BaseModel):
    """一段可播放文本；人物声音只通过稳定 character_id 关联 Ledger。"""

    segment_id: str
    page_index: int = 0
    order: int = 0
    speaker_type: Literal["narrator", "character"] = "narrator"
    character_id: str | None = None
    speaker_name: str | None = None
    beat_type: Literal["dialogue", "action", "expression", "inner", "environment", "narration"] | None = None
    speaker_gender: Literal["female", "male", "neutral"] | None = None
    speaker_age: str | None = None
    voice_id: str | None = None
    text: str


class MiniGameSession(BaseModel):
    """小游戏服务端会话。expected_answer 与提交指纹只保存在 StoryRun 内部。"""

    session_id: str
    run_id: str
    node_id: str
    choice_id: str
    game_type: str
    title: str
    status: Literal["pending", "passed", "failed", "committed", "expired", "invalidated"] = "pending"
    challenge_payload: dict[str, Any] = Field(default_factory=dict)
    expected_answer: dict[str, Any] = Field(default_factory=dict)
    failure_choice_id: str
    result: Literal["passed", "failed"] | None = None
    resolved_choice_id: str | None = None
    next_node_id: str | None = None
    client_request_id: str
    submitted_answer_hash: str | None = None
    display_deadline: datetime | None = None
    expires_at: datetime
    created_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None

    def public_dump(self) -> dict[str, Any]:
        """仅返回前端恢复挑战所需的数据，不暴露答案和幂等指纹。"""
        data = self.model_dump(
            mode="json",
            exclude={"expected_answer", "submitted_answer_hash", "client_request_id"},
        )
        if self.status == "pending" and self.display_deadline is not None:
            deadline = (
                self.display_deadline
                if self.display_deadline.tzinfo is not None
                else self.display_deadline.replace(tzinfo=timezone.utc)
            )
            if utc_now() >= deadline and isinstance(data.get("challenge_payload"), dict):
                payload = dict(data["challenge_payload"])
                if "sequence" in payload:
                    payload.pop("sequence", None)
                    payload["reveal_expired"] = True
                data["challenge_payload"] = payload
        return data


class Choice(BaseModel):
    """故事节点的一个选项；search_hint 是下一段预判关键词。"""

    choice_id: str
    label: str
    hint: str = ""
    tension: TensionType = "steady"
    search_hint: str = ""                 # 下次搜索据此限定范围
    source_id: str = ""                   # 该选项锚定的真实帖子（知识分叉可空）
    minigame: MiniGameConfig | None = None  # V3：可选过场小游戏，不影响普通选项


class StoryNode(BaseModel):
    """故事树节点：一段第二人称叙事 + 若干选项。"""

    node_id: str
    run_id: str
    parent_id: str | None = None
    depth: int = 0
    path_id: str = "shared"
    narrative: str = ""                   # 第二人称"你"正文（= pages 用空行拼接，兼容旧前端）
    pages: list[str] = Field(default_factory=list)  # 本回合分页正文（8~10 页，每页约一镜）
    speech_segments: list[SpeechSegment] = Field(default_factory=list)  # V3：逐段说话人结构
    # 分镜与图片资产：正文照常展示，有则升级为场景/旁白/对话/动作，没有就退回纯文字。
    visual_plan: VisualPlan | None = None
    visual: VisualAsset | None = None
    bgm: BgmSelection | None = None       # 本幕配乐（曲库选曲，空=静默）
    genre: str = ""                       # 本回合使用的题材 pack
    choices: list[Choice] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    # Per-scene source cards; legacy source_ids remain for world-state/retrieval exclusion.
    source_refs: list[dict[str, Any]] = Field(default_factory=list)
    narrative_source_post_id: str | None = None
    narrative_source_slice_id: str | None = None
    stage_kind: StageKind = "development"
    phase_score: float = 0.3
    is_ending: bool = False
    # 账本增量：写完复核后写回三表
    new_persons: list[PersonRecord] = Field(default_factory=list)
    character_cards: list[CharacterCard] = Field(default_factory=list)
    new_events: list[EventRecord] = Field(default_factory=list)
    new_timeline: list[TimelineRecord] = Field(default_factory=list)
    chosen_from_label: str = ""
    choice_id_from: str = ""
    is_custom_choice: bool = False
    branch_point: dict[str, Any] | None = None
    validation_report: dict[str, Any] | None = None
    branch_retrieval: dict[str, Any] | None = None
    prefetched: bool = False
    narrative_gap: NarrativeGap | None = None
    ledger_delta: dict[str, Any] | None = None
    foreshadow_delta: dict[str, Any] | None = None  # 本章新埋/已收伏笔，由主 Agent 落账
    created_at: datetime = Field(default_factory=utc_now)


# ---------------------------------------------------------------------------
# 故事树（滑动窗口 + 批量补层 + 兄弟冻结）
# ---------------------------------------------------------------------------

FrozenState = Literal["active", "frozen", "current"]


class StoryTree(BaseModel):
    """故事树：开局铺 N 层，每走一步把当前子树最深层所有节点各补一层。"""

    run_id: str
    root_id: str = ""
    nodes: dict[str, StoryNode] = Field(default_factory=dict)
    children: dict[str, list[str]] = Field(default_factory=dict)
    current_node_id: str = ""
    frozen: dict[str, FrozenState] = Field(default_factory=dict)  # node_id -> 状态
    depth_limit: int = 3                  # 滑动窗口 N

    def add(self, node: StoryNode) -> None:
        self.nodes[node.node_id] = node
        if node.parent_id:
            self.children.setdefault(node.parent_id, []).append(node.node_id)
        self.frozen.setdefault(node.node_id, "active")

    def subtree_ids(self, root_id: str) -> set[str]:
        out: set[str] = set()
        stack = [root_id]
        while stack:
            cur = stack.pop()
            if cur in out:
                continue
            out.add(cur)
            stack.extend(self.children.get(cur, []))
        return out

    def deepest_leaves(self, root_id: str) -> list[str]:
        """当前子树最深层的所有节点（批量补层的扩展点）。"""
        ids = self.subtree_ids(root_id)
        if not ids:
            return []
        depth_of = {nid: self.nodes[nid].depth for nid in ids if nid in self.nodes}
        if not depth_of:
            return []
        max_depth = max(depth_of.values())
        return [nid for nid, d in depth_of.items() if d == max_depth]

    def freeze_siblings_of(self, path_id: str) -> None:
        """兄弟子树冻结：把不在当前路径子树内的节点标 frozen。"""
        keep = self.subtree_ids(self.current_node_id)
        for nid in self.nodes:
            if nid not in keep:
                self.frozen[nid] = "frozen"
        if self.current_node_id:
            self.frozen[self.current_node_id] = "current"

    def path_to(self, node_id: str) -> list[str]:
        path: list[str] = []
        cur: str | None = node_id
        seen: set[str] = set()
        while cur and cur in self.nodes and cur not in seen:
            seen.add(cur)
            path.append(cur)
            cur = self.nodes[cur].parent_id
        return list(reversed(path))


# ---------------------------------------------------------------------------
# 存档
# ---------------------------------------------------------------------------

class StoryRun(BaseModel):
    """一局故事：主 Agent 持有的全部全局状态都挂在这里。"""

    run_id: str
    status: RunStatus = "intent"
    entry_mode: Literal["guided", "random", "direct"] = "guided"
    title: str = ""
    user_id: str | None = None
    anon_token: str | None = None
    intent: Intent | None = None
    narrative_gap: NarrativeGap | None = None
    # 开局只判一次的主题（修仙/恐怖/考研…），后续每章检索共用。
    # 为什么要落库：不落库就只能每章重判，既慢又容易前后不一致；
    # 中途刷新页面/续玩存档时，也要靠它保持"同一局同一把主题门禁"。
    resolved_topic: str | None = None
    # 整局美术风格 + 场景锚点登记表：开局定一次并锁定，跨章复用同一地点背景。
    # 为什么要落库：不落库则每章重判画风会漂移，刷新/续玩也会丢风格版本。
    visual_bible: VisualBible | None = None
    # 立绘占用表：character_id -> 库图文件名。定妆时分配并锁定，跨章复用同一张脸，
    # 且保证同故事不同角色不撞同一张立绘。缺省 {} 兼容历史存档。
    portrait_assignments: dict[str, str] = Field(default_factory=dict)
    scene_assignments: dict[str, str] = Field(default_factory=dict)
    # 音色占用表：character_id -> 具体 voice_id。同一局故事内每位人物独占一种声线，
    # 且严格与人物权威性别一致；缺省 {} 兼容历史存档。
    voice_assignments: dict[str, str] = Field(default_factory=dict)
    scene_registry: dict[str, dict[str, Any]] = Field(default_factory=dict)  # anchor_id -> 场景摘要
    blueprint_tables: dict[str, Any] | None = None
    opening_search: OpeningSearchPackage | None = None
    opening_draft: dict[str, Any] = Field(default_factory=dict)
    # 开局序章（纸嫁衣式沉浸开场）：等图期间以逐页大字流式呈现给玩家。
    # 与首幕同一张蓝图生成，最后一页停在翻转瞬间，首幕正文从这一刻无缝承接。
    # 落库是为了断线重连/刷新后仍能复现同一版序章，不重新生成。
    prologue: list[str] = Field(default_factory=list)
    ledger: Ledger = Field(default_factory=Ledger)
    budget: BudgetPlan = Field(default_factory=BudgetPlan)
    tree: StoryTree = Field(default_factory=lambda: StoryTree(run_id=""))
    opening_id: str | None = None
    blueprint: StoryBlueprint | None = None
    enable_minigames: bool = False
    minigame_sessions: dict[str, MiniGameSession] = Field(default_factory=dict)
    ending_text: str = ""
    share_title: str = ""
    share_verdict: str = ""
    sources: list[dict[str, Any]] = Field(default_factory=list)
    entered_node_ids: list[str] = Field(default_factory=list)
    version: int = 0
    navigation_epoch: int = 0
    pending_choice: dict[str, Any] | None = None
    choice_receipts: dict[str, dict[str, Any]] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    last_played_at: datetime | None = None

    def public_dump(self) -> dict[str, Any]:
        """对外 API 序列化：裁剪蓝图内部暂存原帖全文，保留全部业务与可观测字段。"""
        data = self.model_dump(mode="json")
        bp = data.get("blueprint")
        if isinstance(bp, dict):
            bp.pop("candidate_posts", None)
            bp.pop("pending_branch_posts", None)
        # 小游戏答案、会话状态和幂等信息只允许通过专用 session 接口读取。
        data.pop("minigame_sessions", None)
        data.pop("choice_receipts", None)
        if data.get("pending_choice"):
            data["pending_choice"].pop("draft", None)
        # 搜索包含备用原文全文，属于内部运行态，不进对外响应。
        data.pop("opening_search", None)
        data.pop("opening_draft", None)
        data.pop("blueprint_tables", None)
        from .archive_metadata import archive_fields
        data.update(archive_fields(self))
        return data
