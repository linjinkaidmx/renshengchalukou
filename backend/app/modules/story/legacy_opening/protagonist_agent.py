"""主人公原型抽取子 Agent（ProtagonistExtractorAgent）：

在改写与续写之前，先从【定基文】中抽取出不可漂移的主人公原型圣经（ProtagonistPrototype）：
- 姓名、性别、年龄、身份、现实处境与资源约束
- 性格特征、核心价值观/动机、决策风格、说话口吻
- 防 OOC 行为红线（ooc_redlines）与定基文锚点细节
"""

from __future__ import annotations

import re

from app.modules.story.models import Intent
from app.common.text_utils import pick_protagonist_name
from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import ProtagonistPrototype, RawPostItem
from app.infrastructure.llm import LLMCallError


class ProtagonistExtractorAgent(DynamicLLMAgent):
    """从定基文中抽取主人公原型与防 OOC 红线。"""

    role_name = "ProtagonistExtractorAgent"

    async def extract_from_base_post(
        self,
        base_post: RawPostItem,
        intent: Intent,
    ) -> ProtagonistPrototype:
        if self.llm.strict_required:
            self.llm.ensure_live()
            hint = intent.protagonist_hint or {}
            user_prompt = (
                f"用户意图：{intent.theme}（基调：{intent.tone or '写实'}）\n"
                f"已知主角提示：{hint or '无显式指定'}\n"
                f"定基文标题：《{base_post.title}》\n"
                f"定基文全文（截取前2600字）：\n{base_post.content_text[:2600]}\n\n"
                "请从这篇【定基文】中抽取出唯一的主人公原型圣经，作为后续多帖融合改写与互动续写的先决条件（严禁后续发生 OOC）。\n"
                "注意：不要照抄原帖作者真实姓名/网名；若未定名，自行取一个自然的普通中文名，"
                "不要固定使用某个示例名，每局应各不相同。\n"
                "严格输出 JSON：\n"
                "{\n"
                '  "name": "主角姓名",\n'
                '  "gender": "男|女|不指定",\n'
                '  "age": "如 26岁",\n'
                '  "identity": "当前身份/职业/阶段",\n'
                '  "background": "50字内身世与当前生活背景",\n'
                '  "personality_traits": ["性格特征1", "性格特征2", "性格特征3"],\n'
                '  "values_and_motivations": ["核心动机1", "核心顾虑2"],\n'
                '  "decision_style": "如：反复算账后才敢迈步 / 平时忍耐但触及底线会当场掀桌",\n'
                '  "speech_style": "如：克制口语、不爱说漂亮话、习惯摆数字",\n'
                '  "resource_constraints": ["存款/时间/家庭压力等现实约束"],\n'
                '  "key_relationships": ["关键关系人1", "关键关系人2"],\n'
                '  "ooc_redlines": ["绝不会无底线妥协...", "绝不会脱离现有财力突然豪掷千金...", "至少3条防OOC硬红线"],\n'
                '  "anchor_details": ["定基文里的关键物证/金额/习惯细节"]\n'
                "}"
            )
            data = await self.llm.chat_json(
                "你是《人生岔路口》的设定锚定架构师 ProtagonistExtractorAgent，负责把定基文主角立住并划定 OOC 红线。",
                user_prompt,
                temperature=0.2,
                max_tokens=1200,
            )
            if not isinstance(data, dict) or not data.get("name"):
                raise LLMCallError("ProtagonistExtractorAgent 未能从 LLM 获取合法 JSON")
            locked_gender = hint.get("gender") if hint.get("gender") in ("男", "女") else None
            return ProtagonistPrototype(
                # 玩家自定义优先，否则用模型现场取的名字；再兜底才按本局种子取，杜绝固定姓名。
                name=str(
                    data.get("name")
                    or hint.get("name")
                    or pick_protagonist_name(seed=f"{base_post.content_id}|{intent.theme}")
                ).strip()[:16],
                gender=locked_gender or str(data.get("gender") or "不指定").strip(),
                age=str(data.get("age") or "26岁").strip(),
                identity=str(data.get("identity") or "").strip(),
                background=str(data.get("background") or "").strip(),
                personality_traits=[str(x).strip() for x in (data.get("personality_traits") or []) if str(x).strip()][:5],
                values_and_motivations=[str(x).strip() for x in (data.get("values_and_motivations") or []) if str(x).strip()][:4],
                decision_style=str(data.get("decision_style") or "").strip(),
                speech_style=str(data.get("speech_style") or "").strip(),
                resource_constraints=[str(x).strip() for x in (data.get("resource_constraints") or []) if str(x).strip()][:5],
                key_relationships=[str(x).strip() for x in (data.get("key_relationships") or []) if str(x).strip()][:5],
                ooc_redlines=[str(x).strip() for x in (data.get("ooc_redlines") or []) if str(x).strip()][:6],
                anchor_details=[str(x).strip() for x in (data.get("anchor_details") or []) if str(x).strip()][:6],
                source_post_id=base_post.content_id,
            )

        return self._extract_deterministic(base_post, intent)

    @staticmethod
    def _extract_deterministic(base_post: RawPostItem, intent: Intent) -> ProtagonistPrototype:
        hint = intent.protagonist_hint or {}
        combined = f"{intent.theme} {base_post.title} {base_post.content_text[:1000]}"

        gender = hint.get("gender") or ""
        if not gender:
            if any(w in combined for w in ("她", "女生", "姑娘", "女性", "男朋友")):
                gender = "女"
            elif any(w in combined for w in ("他", "男生", "男性", "女朋友")):
                gender = "男"
            else:
                gender = "不指定"

        # 现场取名：同一定基文/主题得到稳定名字，不同局不同，不再按性别写死两人名。
        name = hint.get("name") or pick_protagonist_name(
            seed=f"{base_post.content_id}|{intent.theme}"
        )
        m_age = re.search(r"(\d{2})\s*岁", combined)
        age = hint.get("age") or (f"{m_age.group(1)}岁" if m_age else ("18岁" if "高考" in combined else "26岁"))

        identity = hint.get("identity") or ""
        if not identity:
            if any(w in combined for w in ("高考", "高中", "班主任", "模拟考")):
                identity = "高三应届毕业生"
            elif any(w in combined for w in ("考研", "二战", "自习室")):
                identity = "备考研究生"
            elif any(w in combined for w in ("创业", "开店", "门店", "合伙")):
                identity = "小成本创业者"
            elif any(w in combined for w in ("大厂", "运营", "研发", "工位", "加班", "裸辞")):
                identity = "一线城市互联网从业者"
            else:
                identity = "面对人生关键抉择的普通亲历者"

        traits: list[str] = []
        if re.search(r"算账|存款|房租|成本|预算|记账", combined):
            traits.append("务实精算、重视现实底线")
        if re.search(r"忍|克制|没说|沉默|压着", combined):
            traits.append("前期习惯隐忍观察")
        if re.search(r"不甘心|咬牙|摊牌|赌|拼", combined):
            traits.append("被逼到底线时敢于果断出手")
        if not traits:
            traits = ["重现实细节", "遇事会反复权衡代价", "不轻信空洞承诺"]

        constraints = re.findall(r"(?:存款[^，。；\n]{1,14}|房租[^，。；\n]{1,14}|只剩[^，。；\n]{1,14}|预算[^，。；\n]{1,14})", combined)[:3]
        if not constraints:
            constraints = [f"围绕「{intent.theme[:18]}」的现实时间与金钱约束"]

        ooc_redlines = [
            f"绝不会脱离「{identity}」的身份设定做出违和举动",
            "绝不会在缺乏因果铺垫时突然获得天降横财或无条件贵人相助",
            "绝不会无视前文已经明确承受的经济/关系约束而盲目挥霍或降智",
        ]
        anchors = [
            s.strip()[:60]
            for s in re.split(r"[。！？\n]", base_post.content_text)
            if len(s.strip()) >= 14
        ][:3]

        return ProtagonistPrototype(
            name=name,
            gender=gender,
            age=age,
            identity=identity,
            background=hint.get("background") or f"{age}{identity}，正处在这段人生经历的起点",
            personality_traits=traits,
            values_and_motivations=["在有限条件里寻找更不后悔的出路"],
            decision_style="先核对现实成本与退路，触及底线或遇明确契机时再迈步",
            speech_style="平实克制、接地气口语，少废话",
            resource_constraints=constraints,
            key_relationships=[],
            ooc_redlines=ooc_redlines,
            anchor_details=anchors,
            source_post_id=base_post.content_id,
        )
