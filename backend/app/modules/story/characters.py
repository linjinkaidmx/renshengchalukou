"""Ledger-backed character registry for V2-A.

The registry deliberately reuses Ledger.persons. It does not own persistence and
never treats a Zhihu post author as a story character.
"""
from __future__ import annotations

from typing import Any
from uuid import uuid4

import logging
import re

from app.infrastructure.llm import LLMGateway
from app.modules.story.models import AppearanceProfile, CharacterCard, Ledger, PersonRecord


_GENERIC_NAMES = {
    "母亲", "父亲", "妈妈", "爸爸", "家人", "同事", "老板", "领导", "前任",
    "伴侣", "朋友", "老师", "同学", "妻子", "丈夫", "男友", "女友", "室友",
}


def _norm(value: str | None) -> str:
    return "".join(str(value or "").strip().lower().split())


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        item = str(value or "").strip()
        key = _norm(item)
        if item and key not in seen:
            seen.add(key)
            result.append(item)
    return result


class CharacterRegistry:
    """人物管理服务：注册、更新、按 ID/名称查询、合并、按路径查询。"""

    def __init__(self, ledger: Ledger) -> None:
        self.ledger = ledger

    def query_by_id(self, character_id: str) -> PersonRecord | None:
        return next((p for p in self.ledger.persons if p.person_id == character_id), None)

    def query_by_name(self, name: str, path_id: str | None = None) -> list[PersonRecord]:
        target = _norm(name)
        if not target:
            return []
        rows = [
            person
            for person in self.ledger.persons
            if target in {_norm(person.name), *(_norm(alias) for alias in person.aliases)}
        ]
        if path_id is not None:
            rows = [p for p in rows if Ledger.person_scope_matches(p, path_id)]
        return rows

    def list_known_on_path(self, path_id: str) -> list[PersonRecord]:
        return [p for p in self.ledger.persons if Ledger.person_scope_matches(p, path_id)]

    def register(
        self,
        value: PersonRecord | CharacterCard,
        *,
        path_id: str | None = None,
    ) -> PersonRecord:
        """注册人物。显式 character_id 优先；自动合并必须通过身份与特征消歧。"""
        is_card = isinstance(value, CharacterCard)
        incoming = self._from_card(value, path_id) if is_card else value.model_copy(deep=True)
        effective_path = path_id or (value.path_id if is_card else None) or incoming.path_scope

        # 主角不应因叙事提及「你」而被重复登记为配角。
        if is_card and _norm(value.name) == _norm(self.ledger.anchor.protagonist_name):
            protagonist = next(
                (p for p in self.ledger.persons if PersonRecord.normalized_role(p.role) == "protagonist"),
                None,
            )
            if protagonist is not None:
                value.character_id = protagonist.person_id
                self._add_path_scope(protagonist, effective_path)
                return protagonist

        if is_card:
            # 同一节点重复写回时按“姓名 + 同一段原始证据”幂等；不以同节点/同称呼吞并不同人物。
            evidence = incoming.appearance_source_text or ""
            same_node = [
                p for p in self.ledger.persons
                if p.first_seen_node == incoming.first_seen_node
                and p.first_seen_node
                and self._name_matches(p, incoming)
                and (p.appearance_source_text or "") == evidence
            ]
            if len(same_node) == 1:
                person = self.update(same_node[0].person_id, incoming, path_id=effective_path)
                value.character_id = person.person_id
                return person

        explicit_id = value.character_id if is_card else incoming.person_id
        candidate = self.query_by_id(explicit_id) if explicit_id else None
        if not is_card and candidate is not None:
            return self.update(candidate.person_id, incoming, path_id=effective_path)
        if candidate is not None and self._explicit_identity_match(candidate, incoming):
            registered = self.update(candidate.person_id, incoming, path_id=effective_path)
            if is_card:
                value.character_id = registered.person_id
            return registered

        matches = [
            person for person in self.ledger.persons
            if self._strong_identity_match(person, incoming)
        ]
        if len(matches) == 1:
            registered = self.update(matches[0].person_id, incoming, path_id=effective_path)
            if is_card:
                value.character_id = registered.person_id
            return registered

        # 同一剧情路径上，非泛称的真实中文姓名配角（如「顾屿」）再次出场时复用同一 ID，
        # 避免因各章 identity_hint 细化不同而产生双份同名分身，导致代词「他/她」消歧失效。
        norm_in_name = _norm(incoming.name)
        is_generic = norm_in_name in {_norm(x) for x in _GENERIC_NAMES}
        if effective_path and norm_in_name and not is_generic:
            same_path_named = [
                person for person in self.ledger.persons
                if PersonRecord.normalized_role(person.role) == PersonRecord.normalized_role(incoming.role)
                and self._name_matches(person, incoming)
                and Ledger.person_scope_matches(person, effective_path)
            ]
            if len(same_path_named) == 1:
                registered = self.update(same_path_named[0].person_id, incoming, path_id=effective_path)
                if is_card:
                    value.character_id = registered.person_id
                return registered

        if not incoming.person_id or self.query_by_id(incoming.person_id) is not None:
            incoming.person_id = f"character_{uuid4().hex[:12]}"
        if not incoming.path_scopes and incoming.path_scope == "shared" and effective_path != "shared":
            incoming.path_scope = effective_path
        self._add_path_scope(incoming, effective_path)
        self.ledger.persons.append(incoming)
        if is_card:
            value.character_id = incoming.person_id
        return incoming

    def update(
        self,
        character_id: str,
        patch: dict[str, Any] | PersonRecord,
        *,
        path_id: str | None = None,
    ) -> PersonRecord:
        person = self.query_by_id(character_id)
        if person is None:
            raise KeyError(f"character not found: {character_id}")

        if isinstance(patch, PersonRecord):
            values = patch.model_dump(exclude={"person_id", "path_scope", "path_scopes"})
        else:
            values = dict(patch)

        protected = {"name", "gender", "age", "background", "identity", "identity_hint", "role"}
        appearance_before = person.appearance.model_dump(mode="json")
        list_fields = {
            "traits", "observed_behaviors", "aliases", "source_post_ids",
            "description_history",
        }
        for key, value in values.items():
            if key in {"person_id", "path_scope", "path_scopes", "locked"} or not hasattr(person, key):
                continue
            if value is None:
                continue
            if key == "role" and PersonRecord.normalized_role(str(value)) != PersonRecord.normalized_role(person.role):
                self._record_conflict(person, key, person.role, value)
                continue
            if person.locked and key in protected and value != getattr(person, key):
                self._record_conflict(person, key, getattr(person, key), value)
                continue
            if key == "name" and value != person.name:
                person.aliases = _unique([*person.aliases, person.name])
                person.name = str(value)
            elif key == "appearance":
                profile = value if isinstance(value, AppearanceProfile) else AppearanceProfile.model_validate(value)
                self._merge_appearance(person, profile)
            elif key in list_fields:
                setattr(person, key, _unique([*getattr(person, key), *list(value or [])]))
            elif key == "relationships":
                merged = dict(person.relationships)
                for relation, description in dict(value or {}).items():
                    if relation in merged and merged[relation] != description:
                        self._record_conflict(person, f"relationships.{relation}", merged[relation], description)
                    else:
                        merged[relation] = description
                person.relationships = merged
            elif key == "merge_conflicts":
                for conflict_key, conflict_values in dict(value or {}).items():
                    for conflict_value in conflict_values:
                        self._record_conflict(person, conflict_key, "", conflict_value)
            elif key == "first_seen_node":
                if not person.first_seen_node:
                    person.first_seen_node = str(value)
                elif person.first_seen_node != value:
                    self._record_conflict(person, key, person.first_seen_node, value)
            elif key == "appearance_source_text":
                if not person.appearance_source_text:
                    person.appearance_source_text = str(value)
                elif person.appearance_source_text != value:
                    self._record_conflict(person, key, person.appearance_source_text, value)
            elif key == "style_version":
                continue  # 由外貌字段变化自动递增，不接受上游覆盖
            elif key == "user_description":
                if value and value != person.user_description:
                    if person.user_description:
                        person.description_history = _unique([*person.description_history, person.user_description])
                    person.user_description = str(value)  # 保留用户原话，不做改写
            elif isinstance(value, str) and not value.strip():
                continue
            elif value != getattr(person, key):
                setattr(person, key, value)

        if person.appearance.model_dump(mode="json") != appearance_before:
            person.style_version += 1
        if path_id:
            self._add_path_scope(person, path_id)
        return person

    def merge(self, target_character_id: str, source_character_id: str) -> PersonRecord:
        """将 source 合并进 target；冲突保留并记录，不静默覆盖。"""
        target = self.query_by_id(target_character_id)
        source = self.query_by_id(source_character_id)
        if target is None or source is None:
            raise KeyError("merge target/source character not found")
        if target.person_id == source.person_id:
            return target
        if PersonRecord.normalized_role(target.role) != PersonRecord.normalized_role(source.role):
            raise ValueError("cannot merge protagonist and supporting character")

        merge_payload = source.model_dump()
        for key in ("name", "gender", "age", "background", "identity", "identity_hint"):
            target_value = getattr(target, key)
            source_value = getattr(source, key)
            if target_value and source_value and target_value != source_value:
                self._record_conflict(target, key, target_value, source_value)
                merge_payload.pop(key, None)
        if target.user_description and source.user_description and target.user_description != source.user_description:
            target.description_history = _unique([*target.description_history, source.user_description])
            merge_payload.pop("user_description", None)
        if target.first_seen_node:
            merge_payload.pop("first_seen_node", None)
        self.update(target.person_id, merge_payload)
        target.aliases = _unique([*target.aliases, source.name, *source.aliases])
        target.source_post_ids = _unique([*target.source_post_ids, *source.source_post_ids])
        target.path_scopes = _unique([*(target.path_scopes or [target.path_scope]), *(source.path_scopes or [source.path_scope])])
        target.path_scope = "shared" if "shared" in target.path_scopes else target.path_scopes[0]
        target.description_history = _unique([
            *target.description_history,
            source.user_description or "",
            *source.description_history,
        ])
        if source.locked:
            target.locked = True
        self.ledger.persons = [p for p in self.ledger.persons if p.person_id != source.person_id]
        return target

    @staticmethod
    def _from_card(card: CharacterCard, path_id: str | None) -> PersonRecord:
        scope = path_id or card.path_id or "shared"
        evidence = card.narrative_evidence or card.source_text
        raw_gender = (card.gender or "").strip()
        return PersonRecord(
            person_id=card.character_id or "",
            name=card.name.strip(),
            role="supporting",
            gender=raw_gender,
            age=card.age_hint or "",
            identity=card.identity_hint,
            identity_hint=card.identity_hint,
            relationships={"protagonist": card.relationship_to_protagonist} if card.relationship_to_protagonist else {},
            observed_behaviors=list(card.behavior_hints),
            appearance=AppearanceProfile(
                gender=("女性" if raw_gender == "女" else ("男性" if raw_gender == "男" else None)),
                age_range=card.age_hint,
                distinctive_features=list(card.appearance_hints),
            ),
            appearance_source_text=evidence or None,
            first_seen_node=card.source_node_id or None,
            path_scope=scope,
            path_scopes=[scope],
            source_post_ids=[card.source_post_id] if card.source_post_id else [],
        )

    @staticmethod
    def _add_path_scope(person: PersonRecord, path_id: str | None) -> None:
        if not path_id:
            return
        current = person.path_scopes or [person.path_scope]
        if path_id == "shared" or "shared" in current:
            person.path_scopes = ["shared"]
            person.path_scope = "shared"
            return
        person.path_scopes = _unique([*current, path_id])
        person.path_scope = person.path_scopes[0] if person.path_scopes else path_id

    @staticmethod
    def _name_matches(left: PersonRecord, right: PersonRecord) -> bool:
        left_names = {_norm(left.name), *(_norm(alias) for alias in left.aliases)}
        right_names = {_norm(right.name), *(_norm(alias) for alias in right.aliases)}
        return bool(left_names & right_names)

    @staticmethod
    def _feature_overlap(left: PersonRecord, right: PersonRecord) -> bool:
        left_features = {_norm(x) for x in left.appearance.distinctive_features}
        right_features = {_norm(x) for x in right.appearance.distinctive_features}
        return bool(left_features & right_features)

    @classmethod
    def _explicit_identity_match(cls, existing: PersonRecord, incoming: PersonRecord) -> bool:
        if PersonRecord.normalized_role(existing.role) != PersonRecord.normalized_role(incoming.role):
            return False
        if not cls._name_matches(existing, incoming):
            return False
        left_sources = set(existing.source_post_ids)
        right_sources = set(incoming.source_post_ids)
        generic_name = _norm(existing.name) in {_norm(x) for x in _GENERIC_NAMES}
        if generic_name and not (left_sources & right_sources):
            return False
        identity_match = bool(
            _norm(existing.identity_hint or existing.identity)
            and _norm(existing.identity_hint or existing.identity) == _norm(incoming.identity_hint or incoming.identity)
        )
        relation_match = bool(
            _norm(existing.relationships.get("protagonist"))
            and _norm(existing.relationships.get("protagonist")) == _norm(incoming.relationships.get("protagonist"))
        )
        feature_match = cls._feature_overlap(existing, incoming)
        # 跨帖子复用 ID 必须同时具备稳定身份和关系/特征证据；不能只凭「母亲/同事」等角色词。
        return identity_match and (relation_match or feature_match)

    @classmethod
    def _strong_identity_match(cls, existing: PersonRecord, incoming: PersonRecord) -> bool:
        if PersonRecord.normalized_role(existing.role) != PersonRecord.normalized_role(incoming.role):
            return False
        if not cls._name_matches(existing, incoming):
            return False
        left_sources = set(existing.source_post_ids)
        right_sources = set(incoming.source_post_ids)
        identity_match = bool(
            _norm(existing.identity_hint or existing.identity)
            and _norm(existing.identity_hint or existing.identity) == _norm(incoming.identity_hint or incoming.identity)
        )
        relation_match = bool(
            _norm(existing.relationships.get("protagonist"))
            and _norm(existing.relationships.get("protagonist")) == _norm(incoming.relationships.get("protagonist"))
        )
        feature_match = cls._feature_overlap(existing, incoming)
        generic_name = _norm(existing.name) in {_norm(x) for x in _GENERIC_NAMES}
        return identity_match and relation_match and feature_match and (not generic_name or bool(left_sources & right_sources))

    @staticmethod
    def _record_conflict(person: PersonRecord, key: str, current: Any, incoming: Any) -> None:
        values = person.merge_conflicts.setdefault(key, [])
        for value in (current, incoming):
            text = str(value or "").strip()
            if text and text not in values:
                values.append(text)

    @classmethod
    def _merge_appearance(cls, person: PersonRecord, incoming: AppearanceProfile) -> None:
        scalar_fields = ("age_range", "gender", "hairstyle", "clothing", "body_type")
        for field in scalar_fields:
            old = getattr(person.appearance, field)
            new_value = getattr(incoming, field)
            if not new_value:
                continue
            if not old:
                setattr(person.appearance, field, new_value)
            elif old != new_value:
                cls._record_conflict(person, f"appearance.{field}", old, new_value)
        for field in ("temperament", "distinctive_features", "unresolved_descriptors", "inferred_fields"):
            setattr(
                person.appearance,
                field,
                _unique([*getattr(person.appearance, field), *getattr(incoming, field)]),
            )
        person.appearance.inference_notes.update(incoming.inference_notes)


# ---------------------------------------------------------------------------
# 外貌与形象抽取 Agent（原 appearance_agent.py）
# ---------------------------------------------------------------------------

logger = logging.getLogger("app.appearance")


class AppearanceAgent:
    def __init__(self, llm: LLMGateway | None = None) -> None:
        self.llm = llm or LLMGateway()

    async def extract_appearance_profile(
        self,
        user_description: str | None,
        *,
        story_context: str = "",
        allow_ai_default: bool = True,
    ) -> AppearanceProfile:
        """把自然语言拆成外貌字段；原话由调用方单独保存在 PersonRecord.user_description。"""
        raw = user_description or ""
        if self.llm.is_live:
            for attempt in range(2):
                try:
                    result = await self.llm.chat_json(
                        system=(
                            "你是人物外貌信息结构化 Agent。只输出 JSON 对象，字段为 age_range、gender、"
                            "hairstyle、clothing、body_type、temperament、distinctive_features、"
                            "unresolved_descriptors、inferred_fields、inference_notes。"
                            "只把用户明确说出的内容写入具体外貌字段；不要凭空补充年龄、性别、身材。"
                            "抽象审美词、氛围词或无法直接画出来的要求必须原样放入 unresolved_descriptors，"
                            "不要擅自翻译成具体五官、服装或发型。用户明确要求 AI 自行设定或没有提供描述时，"
                            "可以结合故事背景给出中性基础设定，但每个补出的字段都必须写入 inferred_fields，"
                            "并在 inference_notes 标明是根据故事背景推断、等待用户确认。"
                            "用户原话不在本输出中改写或丢弃。"
                        ),
                        user=(
                            f"故事背景：{story_context or '未提供'}\n"
                            f"用户原始描述：{raw or '用户跳过外貌描述，请按故事背景给出中性基础设定'}\n"
                            "请返回严格 JSON。未知字段用 null，列表字段用数组。"
                        ),
                        temperature=0.15,
                        max_tokens=900,
                    )
                    if isinstance(result, dict):
                        payload = result.get("appearance") if isinstance(result.get("appearance"), dict) else result
                        return self._normalize_profile(payload)
                    logger.warning("appearance extraction returned non-object on attempt %s", attempt + 1)
                except Exception:
                    if attempt == 0:
                        logger.warning("appearance extraction failed on first attempt; retrying", exc_info=True)
                    else:
                        logger.exception("appearance extraction failed after retry; using deterministic fallback")
        return self._fallback_profile(raw, story_context=story_context, allow_ai_default=allow_ai_default)

    async def extract_character_cards(
        self,
        narrative: str,
        *,
        known_people: list[dict[str, Any]] | None = None,
        source_node_id: str,
        path_id: str,
        source_post_id: str | None = None,
        source_slice_id: str | None = None,
    ) -> list[CharacterCard]:
        """只从最终叙事识别配角；不读取 author_name，也不从作者元数据造人物。"""
        text = (narrative or "").strip()
        if not text or not self.llm.is_live:
            return []

        identity_index = [
            {
                "characterId": item.get("characterId"),
                "name": item.get("name"),
                "aliases": item.get("aliases", []),
                "identityHint": item.get("identityHint", ""),
                "relationshipToProtagonist": item.get("relationshipToProtagonist", ""),
                "appearanceHints": item.get("appearanceHints", []),
                "pathScopes": item.get("pathScopes", []),
            }
            for item in (known_people or [])
            if item.get("role") == "supporting"
        ]
        try:
            result = await self.llm.chat_json(
                system=(
                    "你是故事人物识别 Agent。输入只有最终故事正文和既有人物索引。"
                    "只提取正文中真实出现、对剧情有作用的配角，排除主角/叙述者「你」。"
                    "绝对不要把知乎原帖作者、答主、评论者或素材来源当成故事人物；"
                    "也不要根据帖子作者姓名推断角色。只使用正文中明确出现的人物。"
                    "每个人物返回 name、gender（只能填 \"女\"、\"男\" 或 \"\"，可由正文称谓或她/他代词明确判断时填女或男，无法确定填 \"\"）、"
                    "identity_hint、age_hint、appearance_hints（最多 3 项，"
                    "只能来自正文明确写出的可见特征）、behavior_hints、relationship_to_protagonist、"
                    "source_text（正文中的原句/短片段）、character_id。"
                    "人物索引可能包含其他剧情分支的人物：visibleOnPath=false 仅用于确认是否为同一角色并复用 characterId，"
                    "不代表当前分支已经认识此人；不得把该人物的关系、外貌或行为带入当前叙事，除非本段正文明确写出。"
                    "若与既有人物索引中的同一故事人物完全一致，才填写其 characterId；不确定时 character_id 置 null。"
                    "不能只因同为「母亲」「同事」「老板」就复用 ID。"
                    "不同来源故事中的同类人物必须视为不同人物。不要虚构正文没有出现的配角。"
                    "只输出 JSON：{\"characters\": [...]}。"
                ),
                user=(
                    f"节点 ID：{source_node_id}\n路径 ID：{path_id}\n"
                    f"当前叙事的唯一主素材 ID：{source_post_id or '未知'}\n"
                    f"既有人物索引：{identity_index}\n"
                    f"最终故事正文：\n{text}"
                ),
                temperature=0.1,
                max_tokens=1200,
            )
        except Exception:
            logger.exception("character-card extraction failed; keep narrative generation successful")
            return []

        raw_cards = result.get("characters", []) if isinstance(result, dict) else []
        cards: list[CharacterCard] = []
        for raw_card in raw_cards if isinstance(raw_cards, list) else []:
            if not isinstance(raw_card, dict):
                continue
            try:
                payload = dict(raw_card)
                payload["role"] = "supporting"
                raw_gender = str(payload.get("gender") or "").strip()
                if raw_gender.lower() in {"女", "女性", "female", "f", "woman", "girl"}:
                    payload["gender"] = "女"
                elif raw_gender.lower() in {"男", "男性", "male", "m", "man", "boy"}:
                    payload["gender"] = "男"
                else:
                    payload["gender"] = ""
                payload["source_node_id"] = source_node_id
                payload["path_id"] = path_id
                payload["source_post_id"] = source_post_id
                payload["source_slice_id"] = source_slice_id
                name = str(payload.get("name") or "").strip()
                if not name or name not in text or name in {"你", "我", "主角"}:
                    continue
                evidence = str(payload.get("narrative_evidence") or payload.get("source_text") or "").strip()
                if not evidence or evidence not in text:
                    evidence = self._evidence_for_name(text, name)
                payload["source_text"] = evidence
                payload["narrative_evidence"] = evidence
                payload["appearance_hints"] = [
                    str(x).strip()
                    for x in payload.get("appearance_hints", [])
                    if str(x).strip()
                ][:3]
                payload["behavior_hints"] = [
                    str(x).strip()
                    for x in payload.get("behavior_hints", [])
                    if str(x).strip()
                ][:6]
                cards.append(CharacterCard.model_validate(payload))
            except Exception:
                logger.warning("skip malformed character card: %r", raw_card, exc_info=True)
        return cards

    @staticmethod
    def _normalize_profile(payload: dict[str, Any]) -> AppearanceProfile:
        data = dict(payload)
        for key in ("temperament", "distinctive_features", "unresolved_descriptors", "inferred_fields"):
            value = data.get(key)
            if value is None:
                data[key] = []
            elif isinstance(value, str):
                data[key] = [value] if value.strip() else []
            elif not isinstance(value, list):
                data[key] = []
        if not isinstance(data.get("inference_notes"), dict):
            data["inference_notes"] = {}
        allowed = set(AppearanceProfile.model_fields)
        return AppearanceProfile.model_validate({key: value for key, value in data.items() if key in allowed})

    @staticmethod
    def _evidence_for_name(narrative: str, name: str) -> str:
        for sentence in re.split(r"(?<=[。！？.!?])", narrative):
            if name in sentence:
                return sentence.strip()[:180]
        return name

    @classmethod
    def _fallback_profile(
        cls,
        raw: str,
        *,
        story_context: str,
        allow_ai_default: bool,
    ) -> AppearanceProfile:
        text = raw.strip()
        profile = AppearanceProfile()
        asks_ai_to_decide = (
            not text
            or any(token in text for token in ("随便", "你来定", "交给你", "你决定", "AI设定", "交给 AI"))
        )
        if asks_ai_to_decide:
            if allow_ai_default:
                context = story_context.lower()
                if any(word in context for word in ("校园", "大学", "学生", "考研")):
                    profile.hairstyle = "自然的深色发型"
                    profile.clothing = "简洁的日常上衣"
                    profile.distinctive_features = ["略显疲惫但专注的神情"]
                elif any(word in context for word in ("创业", "职场", "工作", "公司", "裸辞")):
                    profile.hairstyle = "利落的深色发型"
                    profile.clothing = "简洁的日常外套"
                    profile.distinctive_features = ["克制而利落的整体轮廓"]
                else:
                    profile.hairstyle = "自然的深色发型"
                    profile.clothing = "简洁的日常服装"
                    profile.distinctive_features = ["轮廓干净、辨识度克制"]
                profile.inferred_fields = ["hairstyle", "clothing", "distinctive_features"]
                profile.inference_notes = {
                    key: "根据故事背景生成的中性基础设定，属于 AI 推断，等待用户确认。"
                    for key in profile.inferred_fields
                }
            profile.unresolved_descriptors = [
                term for term in ("别太甜", "高级感", "氛围感", "少年感", "清冷", "有故事感", "松弛感")
                if term in text
            ]
            return profile

        age = re.search(r"(二十|三十|四十|五十|六十)多岁|(\d{1,2})\s*岁", text)
        if age:
            profile.age_range = age.group(0)
        if re.search(r"女生|女孩|女性|女主", text):
            profile.gender = "女性"
        elif re.search(r"男生|男孩|男性|男主", text):
            profile.gender = "男性"

        for keyword, value in (
            ("短发", "短发"), ("长发", "长发"), ("马尾", "马尾"),
            ("卷发", "卷发"), ("寸头", "寸头"), ("光头", "光头"),
        ):
            if keyword in text:
                profile.hairstyle = value
                break

        clothing_match = re.search(
            r"((?:黑色|白色|灰色|深蓝色|蓝色|米色|红色|棕色|绿色)?(?:的)?(?:连帽)?"
            r"(?:卫衣|衬衫|西装|T恤|外套|裙子|毛衣|校服|牛仔裤|风衣))",
            text,
            flags=re.IGNORECASE,
        )
        if clothing_match:
            profile.clothing = clothing_match.group(1)

        for keyword, value in (
            ("高挑", "高挑"), ("高个", "高个"), ("纤细", "纤细"),
            ("偏瘦", "偏瘦"), ("微胖", "微胖"), ("健壮", "健壮"),
        ):
            if keyword in text:
                profile.body_type = value
                break

        for keyword, value in (
            ("看起来很累", "略显疲惫"), ("疲惫", "略显疲惫"),
            ("眼神明亮", "眼神明亮"), ("温和", "温和"), ("沉稳", "沉稳"),
            ("目光锐利", "目光锐利"),
        ):
            if keyword in text:
                profile.temperament.append(value)

        for keyword, value in (
            ("眼镜", "佩戴眼镜"), ("雀斑", "雀斑"), ("酒窝", "酒窝"),
            ("眼神明亮", "明亮的眼睛"), ("眼睛很亮", "明亮的眼睛"), ("眼睛明亮", "明亮的眼睛"), ("黑眼圈", "淡淡的黑眼圈"),
            ("脸上有痣", "面部有痣"),
        ):
            if keyword in text:
                profile.distinctive_features.append(value)

        ambiguous = (
            "别太甜", "高级感", "氛围感", "少年感", "少女感", "有故事感",
            "松弛感", "治愈感", "破碎感", "清冷", "文艺", "复古", "酷一点",
            "有气场", "电影感", "网感",
        )
        profile.unresolved_descriptors = [term for term in ambiguous if term in text]
        if not any((
            profile.age_range, profile.gender, profile.hairstyle, profile.clothing,
            profile.body_type, profile.temperament, profile.distinctive_features,
        )) and not profile.unresolved_descriptors:
            profile.unresolved_descriptors = [text]
        return profile

