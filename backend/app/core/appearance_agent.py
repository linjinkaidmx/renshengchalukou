"""Appearance and story-character extraction for V2-A.

Only the final composed narrative is used to discover supporting characters.
Zhihu author metadata is intentionally not accepted by this agent.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from app.core.models import AppearanceProfile, CharacterCard
from app.core.llm_gateway import LLMGateway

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
