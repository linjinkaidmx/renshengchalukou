"""故事时间线与上下文逻辑校验子 Agent（StoryValidatorAgent）：

专门检查【即将呈现给读者的选项】与【已经发生的故事（历史每步事件/选择、已消耗不可逆状态、当前正文、主角原型红线）】
之间的时间线一致性与上下文逻辑关系：
1. 不可逆已发生事件与物件消耗检查（例如：已辞职则不能再辞职或留在原工位；已把日记烧掉则不能再翻开日记）
2. 防误杀守卫（区分“犹豫/打算/准备做某事”与“已经真实发生某事”）
3. 重复决策与原地打转检查
4. 时间线早熟/倒退与 OOC 红线检查
5. 同层选项高度雷同检查
6. 确定性规则引擎 + Live LLM 深度语义审查 + 冲突证据回传自动修复闭环
"""

from __future__ import annotations

import inspect
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.modules.story.agents.base import DynamicLLMAgent
from app.modules.story.agents.schemas import (
    CandidateChoiceSpec,
    ContinuityContext,
    TimelineEventRecord,
    ValidationIssue,
    ValidationReport,
)
from app.infrastructure.llm import LLMGateway

logger = logging.getLogger("app.core.pipeline.validator")

# 未遂 / 犹豫 / 假设 / 否定前置窗口标记（命中则说明事尚未发生，严禁误杀）
_UNCOMMITTED_PREFIX_RE = re.compile(
    r"(?:想过?|打算|准备|犹豫|考虑|要不要|该不该|是否|还没|尚未|并未|没有|没敢|"
    r"不想|不愿|拒绝|还没决定|不会|"
    r"差点|险些|忍住没|忍住不|不敢|如果|假如|万一|怕|担心|念头|计划|拟好|写好却|"
    r"存回草稿|删掉一半|纠结|盘算着|琢磨着|试探着问|差点就)"
)
_UNCOMMITTED_SUFFIX_RE = re.compile(
    r"(?:^(?:吗|呢|还是|却没|但没|没交|没发|没送|未交|未发|作罢|取消|咽了回去|存回草稿|放回抽屉))"
)

_PREMATURE_LABEL_RE = re.compile(r"大结局|终于上岸|尘埃落定|彻底结束|几年后")

# 非悬疑/恐怖题材防偏航拦截规则（阻止言情/治愈/现实等题材滑入密室惊悚、跟踪、盗号套路）
_NON_THRILLER_GENRES = frozenset({"romance", "healing", "realistic", "angst", "uplift"})
_CHOICE_THRILLER_DRIFT_RE = re.compile(
    r"(?:匿名(?:便签|纸条|短信|字条|来信)|威胁(?:便签|纸条|信)|"
    r"门缝.{0,8}(?:纸片|纸条|便签|光|影)|盗号|冒充.{0,4}发(?:消息|短信)|"
    r"门把手.{0,6}(?:头发|丝线)|黑影|潜伏|尾随|跟踪.{0,6}(?:查|确认|拍)|"
    r"偷窥|调取?监控|监控死角|反锁.{0,6}听(?:脚步|动静|余音)|"
    r"登记簿.{0,6}缺页|消防通道.{0,6}(?:追|堵|查)|从消防梯绕|凶手|作案|鬼影)"
)
_NARRATIVE_THRILLER_MARKERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("门缝塞入匿名纸片/便签", re.compile(r"门缝底下(?:推|塞|卡着).{0,16}(?:纸|便签|东西)|匿名(?:便签|纸条)")),
    ("门把放头发防闯入", re.compile(r"门把手上.{0,10}头发|夹过一根头发")),
    ("盗号/冒充发送消息", re.compile(r"有人用你的号|冒充.{0,4}发.{0,6}(?:消息|短信)|信号掉.{0,4}格")),
    ("走廊黑影/门外无人敲门潜伏", re.compile(r"(?:走廊|门外)没人.{0,12}(?:敲了|停住)|站在门外.{0,8}又没敲门|袖口.{0,10}徽章.{0,12}身影")),
    ("笔迹压痕/撕口刑侦比对", re.compile(r"撕口方向.{0,10}相反|压痕.{0,10}对得上|登记簿.{0,10}缺了一页")),
    ("关灯反锁监听门外动静", re.compile(r"把台灯拧灭.{0,20}门缝底下|锁舌孔.{0,10}光|贴近门板听.{0,6}(?:脚步|呼吸)")),
)

# 通用不可逆物件处置匹配：把/将 <物件> 烧了/扔了/删了/退了/卖了/送走/毁掉
_DISPOSED_OBJECT_RE = re.compile(
    r"(?:已经?|彻底|亲手|当场|连夜|直接|顺手)?(?:把|将)"
    r"([^\s，。！？；：、\"“”「」『』]{1,12}?)"
    r"(?:彻底|直接|当场|顺手|连夜|全部|全都|干脆|狠心|都)?"
    r"(烧了|烧掉|烧毁|扔了|扔掉|丢了|丢掉|删了|删掉|删除|撕了|撕毁|退了|退掉|卖了|卖掉|送走|送人|还了|还给|砸坏|弄丢|毁掉)"
)
_DEMONSTRATIVE_HEAD_RE = re.compile(
    r"^(?:.*的)?(?:那本|这本|那张|这张|那份|这份|那个|这个|那把|这把|那封|这封|条|张|本|份|把)?"
)
_TRAILING_ADVERB_RE = re.compile(r"(?:彻底|直接|当场|顺手|连夜|全部|全都|干脆|狠心|都)+$")
_GENERIC_DUMMY_OBJECTS = {"它", "它们", "自己", "东西", "这件事", "那件事", "一切", "话", "字"}
_USE_DISPOSED_VERBS_RE = re.compile(
    r"(?:翻开|打开|查看|核对|拿出|取出|使用|用|带走|递出|交给|读|看|翻看|烧|烧掉|烧毁|扔|扔掉|丢|撕|撕毁|销毁|卖掉|退掉|送走|还给)"
)


@dataclass(frozen=True)
class IrreversibleRule:
    state_id: str
    label: str
    confirmed_tags: tuple[str, ...]
    confirmed_re: re.Pattern[str]
    reverted_re: re.Pattern[str]
    forbidden_choice_re: re.Pattern[str]
    reason: str


_IRREVERSIBLE_RULES: tuple[IrreversibleRule, ...] = (
    IrreversibleRule(
        state_id="resigned",
        label="已辞职离开原公司",
        confirmed_tags=("已离职", "已裸辞"),
        confirmed_re=re.compile(
            r"(?:提交了?辞职|递交了?辞呈|把辞职信交给|交了?辞职信|办完?了?离职|办妥离职|"
            r"交还了?工牌|把工牌交回|彻底离职|正式离职|已经裸辞|直接裸辞|辞掉了?工作|辞去了?职务|辞职离开|离开了?原?公司)"
        ),
        reverted_re=re.compile(r"(?:正式入职|入职了?新|签了?新劳动合同|去新公司报到|新岗位报到|重新入职)"),
        forbidden_choice_re=re.compile(
            r"(?:辞了再说|提交辞职|递交辞呈|直接裸辞|明天提辞职|交辞呈|提离职|把工牌交还|"
            r"先保住手里的收入|留在原?公司(?:工位)?|留在工位|回原公司|回工位|留下来边干边看|"
            r"先找好下家再谈离开|骑驴找马|边上班边|继续在原岗位|接着写.{0,6}周报)"
        ),
        reason="主角此前已经提交辞职离开原公司，不能再重复提交辞职，也不能选择依赖「仍在原公司就职」的选项",
    ),
    IrreversibleRule(
        state_id="broke_up",
        label="已分手/拉黑断联",
        confirmed_tags=("已分手",),
        confirmed_re=re.compile(
            r"(?:已经|正式|当场|彻底)?(?:分了?手|提出了?分手|说了分手|拉黑了?(?:对方|微信|电话)|"
            r"删了?微信|互删|搬出合租|搬离了?(?:他|她)的住处|彻底断联|结束这段关系|办了?离婚)"
        ),
        reverted_re=re.compile(r"(?:重新在一起|答应复合|正式复合|和好如初|解除拉黑并见面)"),
        forbidden_choice_re=re.compile(
            r"(?:提出分手|当面提分手|干脆分手|现在就删掉对方|拉黑对方|"
            r"不急着说破|装作没挑破|留在原地陪着|先按捺住心意继续试探|若无其事地维持现状)"
        ),
        reason="双方此前已经分手或拉黑断联，不能再重复提出分手或退回「尚未说破/维持原关系」的状态",
    ),
    IrreversibleRule(
        state_id="left_building",
        label="已退租搬离原住处",
        confirmed_tags=("已搬离老屋", "已退租"),
        confirmed_re=re.compile(
            r"(?:退租搬走|搬离了?(?:这栋楼|老屋|老楼|那间屋|出租屋)|离开了?(?:这栋楼|那栋楼|老屋|老楼|这间屋)|"
            r"拖着箱子离开|拎着行李搬出|办完退租|退掉了?房子)"
        ),
        reverted_re=re.compile(r"(?:又搬回老屋|重新住回那栋楼|回到了那间老屋)"),
        forbidden_choice_re=re.compile(
            r"(?:离开这栋楼|立刻搬离|搬离老屋|退租搬走|"
            r"退回屋里反锁|反锁房门等天亮|把屋里的灯全部打开|守在门口不动|拉紧这间屋子的窗帘)"
        ),
        reason="主角此前已经退租搬离原住处，不能再重复搬离，也不能执行「留在原屋内反锁门窗」的动作",
    ),
    IrreversibleRule(
        state_id="gave_up_exam",
        label="已放弃考研/已签约就业",
        confirmed_tags=("转向求职", "已放弃考研签约"),
        confirmed_re=re.compile(r"(?:彻底放弃(?:考研|二战)|决定不考了|撕掉准考证|签了?三方|放弃二战)"),
        reverted_re=re.compile(r"(?:重新决定报名考研|毁约三方继续备考)"),
        forbidden_choice_re=re.compile(r"(?:放弃二战|干脆不考了|继续刷真题迎考|准备明天初试|死磕明年考研复试)"),
        reason="主角已放弃考研或签约就业，不能再重复放弃或按仍在备考初试的前提推进",
    ),
    IrreversibleRule(
        state_id="exam_finished",
        label="考试已结束/已出分",
        confirmed_tags=("已考完", "已出分"),
        confirmed_re=re.compile(r"(?:交卷走出考场|初试结束了|考完了最后一科|查到了?考研成绩|考研成绩出来了|出分那天)"),
        reverted_re=re.compile(r"(?:决定明年再来二战|重新报名明年考试)"),
        forbidden_choice_re=re.compile(r"(?:继续熬夜复习迎考|明天进考场|临阵退缩放弃明天初试)"),
        reason="考试已经结束或成绩已公布，不能再选择考前备考或赴考动作",
    ),
    IrreversibleRule(
        state_id="closed_shop",
        label="已关店退租清算",
        confirmed_tags=("已关店",),
        confirmed_re=re.compile(r"(?:关掉了?店|退租盘出|贴出转让|清算结束|关门停业|盘出去了?门店)"),
        reverted_re=re.compile(r"(?:重新盘下新店|重新开张营业)"),
        forbidden_choice_re=re.compile(r"(?:关店止损|贴出转让告示|照常开门迎客|硬撑着继续开门营业)"),
        reason="门店此前已经关停/盘出清算，不能再重复关店或照常继续营业",
    ),
    IrreversibleRule(
        state_id="confronted_truth",
        label="已当面摊牌挑明",
        confirmed_tags=("已摊牌",),
        confirmed_re=re.compile(r"(?:当面摊牌|把话说开|当面拆穿了?(?:谎言|真相)|彻底挑明)"),
        reverted_re=re.compile(r"(?!x)x"),
        forbidden_choice_re=re.compile(r"(?:把一直没说的话首次摊开|装作什么都没发生继续瞒着|假装不知道这件事|先别说破继续忍着)"),
        reason="双方已经当面摊牌挑明，不能退回尚未说破或假装不知情的选项",
    ),
    IrreversibleRule(
        state_id="opened_door",
        label="已拧开门锁查看门外",
        confirmed_tags=("已开门查看",),
        confirmed_re=re.compile(r"(?:拧开了?门锁|推开了?那扇门|拉开了?防盗门)"),
        reverted_re=re.compile(r"(?:重新关紧防盗门并反锁|退回屋里反锁)"),
        forbidden_choice_re=re.compile(r"(?:伸手拧开门锁|鼓起勇气第一次推开这扇门|隔着门缝猜外面有什么)"),
        reason="门锁此前已经拧开确认过门外情况，不能再重复「首次开门查看」",
    ),
    IrreversibleRule(
        state_id="reported_police",
        label="已报警/已做笔录",
        confirmed_tags=("已报警",),
        confirmed_re=re.compile(r"(?:已经?报了?警|拨通了?110|做完了?警方笔录|去派出所报了?案)"),
        reverted_re=re.compile(r"(?!x)x"),
        forbidden_choice_re=re.compile(r"(?:犹豫要不要报警|第一次去派出所报案|先不报警自己悄悄瞒下来)"),
        reason="已经报警处理，不能再退回首次犹豫是否报警",
    ),
)

# 状态感知 + 题材感知的安全替补池（按题材与张力提供向前推进的无冲突动作）
_STATE_RECOVERY_CHOICES: dict[str, dict[str, tuple[str, str]]] = {
    "resigned": {
        "bold": ("直接约见行业内老熟人，拿着过往作品集当面争取新机会", "跳过海投盲区，用真实履历破局"),
        "steady": ("盘清手头存款底线，今晚按目标岗位重改简历并投递首批岗位", "直面离职后现实，稳步重启求职"),
        "twist": ("联系之前共事过的前同事，先接一笔短期外包或顾问单撑住房租", "不吊死在全职面试上，先补现金流"),
    },
    "broke_up": {
        "bold": ("把属于对方的物件整理装箱快递寄回，彻底清空这段纠葛", "不再拖泥带水，干脆翻篇"),
        "steady": ("关掉社交动态提醒，先按新的作息把这周工作与生活理顺", "把重心收回到自己身上"),
        "twist": ("约一位圈外老友吃顿晚饭，换个视角重新规划接下来的去向", "跳出感情内耗，寻找新支撑"),
    },
    "left_building": {
        "bold": ("趁白天立刻联系新住处物业与旧线索知情者，当面核对疑点", "安全落脚后再主动查清原因"),
        "steady": ("先在新住处安顿下来核实门窗，将所有异常记录整理成时间表", "在新环境稳住阵脚再做打算"),
        "twist": ("带着随身留下的零碎线索去派出所或档案处查明老楼旧记录", "脱离危险环境后从外部破局"),
    },
    "closed_shop": {
        "bold": ("拿着清算单据去找上游供货商和合伙人结清最后一笔尾款", "彻底了断旧账不留隐患"),
        "steady": ("复盘账本亏空明细，先找一份固定薪资工作止血攒回本钱", "先稳住个人现金流再图东山再起"),
        "twist": ("利用开店攒下的客源与供应链关系，转为零库存线上代发试水", "轻资产转向，复用已有经验"),
    },
}

_GENRE_SAFE_POOL: dict[str, dict[str, list[tuple[str, str]]]] = {
    "realistic": {
        "bold": [
            ("约关键人明天当面把条件和账目摊开敲定，不再来回拖延", "主动推进一步，把不确定变成明确结果"),
            ("拿出手头攒下的完整明细直接亮明底线，争取新的主动权", "代价是关系绷紧，但能避免继续白耗"),
        ],
        "steady": [
            ("先算清未来三个月的固定开销，列一份可执行时间表按步推进", "步子放稳，把试错成本压到最低"),
            ("分别跟两位靠谱的过来人电话核实细节，等摸清风声再拍板", "用信息差换安全边际，节奏会慢半拍"),
        ],
        "twist": [
            ("绕开正面消耗，联系一条此前没动用的旁线人脉试试新路子", "可能撞出意外转机，也可能面对陌生规则"),
            ("先从手边一件立刻能变现的小事试水，重新调整接下来的重心", "小步验证新方向，不跟死结硬耗"),
        ],
    },
    "romance": {
        "bold": [
            ("直接给对方发消息约个具体时间地点，认真问清彼此的真实想法", "不再兜圈子，直面最真实的答案"),
            ("主动朝对方迈近半步，把心里一直顾虑的那件事坦诚讲出来", "可能拉近距离，也可能面对坦白后的风险"),
        ],
        "steady": [
            ("先把自己的生活和节奏稳住，给彼此留一点透气的空间慢慢观察", "不急于逼出答案，用时间看清真心"),
            ("记住对方刚才随口提到的顾虑，用一件具体小事悄悄回应", "克制表达在意，不给彼此添压"),
        ],
        "twist": [
            ("约一位共同朋友侧面聊聊近期动向，再决定自己接下来的分寸", "借旁观视角看清盲区"),
            ("把注意力暂时移回手头的正事上，等心里真正平静后再做回应", "跳出情绪拉扯，重新掌握主动"),
        ],
    },
    "healing": {
        "bold": [
            ("鼓起勇气坐下来，把憋在心里多年的那句心结温和地说出口", "开口那一刻很难，却能真正松动隔阂"),
            ("主动打一通长电话过去，认真听完对方一直想解释的那段往事", "给彼此一次把误会拆开的机会"),
        ],
        "steady": [
            ("先不急着追问结果，把手边这顿饭做好陪在对方身边说说话", "用日常陪伴代替硬碰硬的解释"),
            ("放慢脚步给自己留一个完整的周末，把凌乱的旧物和思绪理顺", "先照顾好自己，才有余力靠近他人"),
        ],
        "twist": [
            ("换一种对方能听进去的温柔方式表达关心，不再沿用旧脾气", "打破固定相处模式，往往有意想不到的回响"),
            ("带上一件承载共同回忆的小物件出门走走，试着和过去和解", "在新的日常里重新安放旧记忆"),
        ],
    },
    "angst": {
        "bold": [
            ("咬牙挑出最不能退让的那条底线，当面给出明确的最终答复", "保住原则，但注定要背起对应的亏欠"),
            ("主动承担起眼前最沉重的那份责任，不再让身边人跟着悬心", "独自扛下代价，换来局面暂时的落定"),
        ],
        "steady": [
            ("先给两边都留一点缓冲时间，今晚把各方的底牌和难处写清", "暂缓正面撕裂，换取几小时冷静权衡"),
            ("收起多余的情绪，先把眼前最紧迫的现实账单和手续处理掉", "先把能兜住的事做好，再谈心里的拉扯"),
        ],
        "twist": [
            ("去找一位毫无利害关系的局外老友谈谈，把死结重新拆开来看", "旁人的冷静或许能点出第三条路"),
            ("松开手里攥得太紧的那份执念，试着朝另一侧挪出半步空间", "认清有些东西无法两全，才能走下去"),
        ],
    },
    "uplift": {
        "bold": [
            ("带着留存好的底单与记录直接找拍板人亮牌反击，要求当场兑现", "先声夺人拆穿对手算盘，风险是彻底撕破脸"),
            ("抢在对方改口之前锁定关键合作方，用硬数据签下补充确认函", "把优势落成白纸黑字，不给对方反悔空子"),
        ],
        "steady": [
            ("继续把对手露出的破绽逐条归档留证，等对方犯更大的错再收网", "表面配合实则蓄力，一击必中"),
            ("优先把眼前这一笔实实在在的业绩或回款拿到手，稳住筹码", "先攒厚实底气，后面谈判更有分量"),
        ],
        "twist": [
            ("绕开旧规则设下的陷阱，直接联系更高层或另一条赛道的盟友破局", "不跟对方在泥潭里内耗，从侧面掀桌"),
            ("把对方最依赖却忽视的边缘资源接过来，反向扭转主动权", "出奇制胜，让局面自己倒向你这边"),
        ],
    },
    "suspense": {
        "bold": [
            ("带着已核实的时间矛盾直接找关键知情人当面对质，戳破借口", "可能打草惊蛇，但能立刻逼出破绽"),
            ("趁对方还没来得及转移物证，立刻前往下一个线索地点核查", "抢在时间差前面锁定关键拼图"),
        ],
        "steady": [
            ("把新旧两条时间线并排写进备忘录仔细比对，找出被忽略的缺口", "冷静梳理证据链，防止掉进假线索陷阱"),
            ("先把刚掌握的关键记录异地备份保存，再暗中观察周围人的反应", "保住手里的硬证据，防人毁灭线索"),
        ],
        "twist": [
            ("绕开焦点人物，转头去盘问那个看似不起眼的旁观证人", "边缘证词往往藏着最核心的时间漏洞"),
            ("故意抛出一句真假参半的试探，观察谁会最先急着掩饰", "借对方自乱阵脚暴露真实动机"),
        ],
    },
    "horror": {
        "bold": [
            ("打亮手电沿着异常传来的方向近距离查看细节，只看半步就收", "直面异常源头，危险最高但能摸清规律"),
            ("主动拨回那个未知记录里留下的号码或联络人，听清对面回应", "可能引来直接接触，但也可能拿到保命信息"),
        ],
        "steady": [
            ("立刻检查随身照明与退路，站在光线充足的位置先观察三分钟", "守住安全底线，不盲目落单冒进"),
            ("把刚才注意到的异常时间点与规律记在手机备忘录里对照", "摸清限制条件，才能避免误触禁忌"),
        ],
        "twist": [
            ("绕开眼前显眼的动静，先去找熟悉这处旧址的老保安或老街坊打听", "借助前人经历避开最致命的坑"),
            ("顺着那件小物件上的日期或编号反向追查来源，寻找破解办法", "从异常的来历入手寻找退路"),
        ],
    },
    "fantasy": {
        "bold": [
            ("严格按自己验证过的条件主动触发一次规则，换取当前急需的转机", "明确承担一次代价，换取关键破局时间"),
            ("跨过刚才探明的边界去查看规则背后的运作账单，摸清上限", "风险极高，但能看清真正是谁在制定代价"),
        ],
        "steady": [
            ("暂不动用超常规则，先按普通人的现实规则稳妥处理眼下危机", "把有限的规则额度留到最致命时刻"),
            ("用日常小事做一次低风险对照测试，先摸清这项代价的精确边界", "先摸透规则脾气，绝不盲目透支"),
        ],
        "twist": [
            ("去联系另一位同样察觉到规则存在的人，悄悄交换彼此手里的情报", "信息互补，可能发现绕开代价的漏洞"),
            ("利用规则条款本身的限制条件，把部分代价转移到既定对象身上", "以规则制衡规则，另辟蹊径"),
        ],
    },
}


def _is_committed_fact(text: str, start: int, end: int) -> bool:
    """判断正则命中处是否为「已真实发生」，避免把犹豫/打算/未遂/草稿误判为已发生。"""
    prefix = text[max(0, start - 20) : start]
    suffix = text[end : min(len(text), end + 16)]
    if _UNCOMMITTED_PREFIX_RE.search(prefix):
        return False
    if _UNCOMMITTED_SUFFIX_RE.search(suffix):
        return False
    return True


def _normalize_for_sim(text: str) -> str:
    cleaned = re.sub(r"[\W_]+", "", text or "")
    cleaned = re.sub(r"^(?:决定|选择|干脆|直接|先|去|把|不再)", "", cleaned)
    return cleaned


def _char_bigrams(text: str) -> set[str]:
    norm = _normalize_for_sim(text)
    if len(norm) <= 1:
        return {norm} if norm else set()
    return {norm[i : i + 2] for i in range(len(norm) - 1)}


def _text_similarity(a: str, b: str) -> float:
    na, nb = _normalize_for_sim(a), _normalize_for_sim(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if min(len(na), len(nb)) >= 6 and (na in nb or nb in na):
        return max(0.85, min(len(na), len(nb)) / max(len(na), len(nb)))
    ga, gb = _char_bigrams(na), _char_bigrams(nb)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def extract_delta_tags(
    narrative: str,
    chosen_label: str = "",
    prior_active_tags: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """从单步选择与叙事片段中抽取新增与失效的状态标签，供因果账本增量写回复用。"""
    added: list[str] = []
    removed: list[str] = []
    prior = set(prior_active_tags or set())

    aborted = bool(
        narrative
        and re.search(r"最终还是没|临时反悔|撤回了|放回抽屉|没有发出去", narrative)
    )
    segments: list[tuple[str, bool]] = []
    if chosen_label.strip() and not aborted:
        segments.append((chosen_label.strip(), True))
    if narrative.strip():
        segments.append((narrative.strip(), False))

    for seg_text, is_chosen in segments:
        for rule in _IRREVERSIBLE_RULES:
            for m in rule.confirmed_re.finditer(seg_text):
                if is_chosen or _is_committed_fact(seg_text, m.start(), m.end()):
                    for tag in rule.confirmed_tags:
                        if tag not in added:
                            added.append(tag)
                    break
            if rule.reverted_re.pattern != r"(?!x)x":
                for rm in rule.reverted_re.finditer(seg_text):
                    if is_chosen or _is_committed_fact(seg_text, rm.start(), rm.end()):
                        for tag in rule.confirmed_tags:
                            if tag in prior or tag in added:
                                if tag not in removed:
                                    removed.append(tag)
                                if tag in added:
                                    added.remove(tag)
                        break

        for dm in _DISPOSED_OBJECT_RE.finditer(seg_text):
            if not is_chosen and not _is_committed_fact(seg_text, dm.start(), dm.end()):
                continue
            raw_obj = dm.group(1).strip()
            action_verb = dm.group(2).strip()
            core_obj = _TRAILING_ADVERB_RE.sub("", _DEMONSTRATIVE_HEAD_RE.sub("", raw_obj)).strip()
            if len(core_obj) < 2 or core_obj in _GENERIC_DUMMY_OBJECTS:
                continue
            tag = f"已{action_verb}「{core_obj}」"
            if tag not in added:
                added.append(tag)

        for tag in list(prior):
            m_obj = re.match(r"^已.+?「(.+?)」$", tag)
            if not m_obj:
                continue
            obj_name = m_obj.group(1)
            restore_re = re.compile(
                rf"(?:重新买回|重新补办|找回了?|重写了?|恢复了?|又买了一[份本张个]).{{0,8}}{re.escape(obj_name)}"
            )
            rm = restore_re.search(seg_text)
            if rm and (is_chosen or _is_committed_fact(seg_text, rm.start(), rm.end())):
                if tag not in removed:
                    removed.append(tag)

    return added, removed


class StoryValidatorAgent(DynamicLLMAgent):
    """故事时间线与上下文逻辑校验子 Agent（确定性状态机 + Live LLM 深度审查 + 自动修复闭环）。"""

    role_name = "StoryValidatorAgent"

    def check_narrative_genre_drift(
        self,
        narrative: str,
        *,
        genre_id: str,
        theme: str = "",
    ) -> tuple[bool, list[str]]:
        """检测非悬疑/恐怖题材的单章正文是否偏航成密室惊悚/侦探潜伏桥段。"""
        norm = (genre_id or "realistic").strip().lower()
        text = (narrative or "").strip()
        if norm not in _NON_THRILLER_GENRES or not text:
            return False, []
        hits: list[str] = []
        for label, pattern in _NARRATIVE_THRILLER_MARKERS:
            if pattern.search(text) and label not in (theme or ""):
                hits.append(label)
        return len(hits) >= 2, hits

    def _extract_state_snapshot(
        self, context: ContinuityContext
    ) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
        """按时间顺序遍历所有已发生故事片段与选择，返回：
        - active_rule_states: {state_id: evidence_str}
        - disposed_objects: {core_obj_name: (disposal_action_phrase, evidence_str)}
        """
        active_rules: dict[str, str] = {}
        disposed_objects: dict[str, tuple[str, str]] = {}

        # 1. 先检查标签层直接宣告的状态
        for rule in _IRREVERSIBLE_RULES:
            hit_tags = [t for t in rule.confirmed_tags if t in context.active_tags]
            if hit_tags:
                active_rules[rule.state_id] = f"当前客观状态包含标签「{'、'.join(hit_tags)}」"

        # 2. 按时间线顺序重演：past_events (按 seq 升序) -> established_facts -> current_narrative
        ordered_events: list[TimelineEventRecord] = sorted(
            context.past_events, key=lambda e: (e.seq, e.step_index)
        )
        segments: list[tuple[str, bool]] = []  # (text, is_explicit_chosen_action)
        for ev in ordered_events:
            if ev.chosen_action.strip():
                # 若紧邻的叙事明确写了取消/反悔，不把该 action 当不可逆完成
                aborted = bool(
                    ev.narrative_excerpt
                    and re.search(r"最终还是没|临时反悔|撤回了|放回抽屉|没有发出去", ev.narrative_excerpt)
                )
                if not aborted:
                    segments.append((ev.chosen_action.strip(), True))
            if ev.facts:
                segments.append(("；".join(ev.facts), False))
            if ev.narrative_excerpt.strip():
                segments.append((ev.narrative_excerpt.strip(), False))

        if context.established_facts:
            segments.append(("；".join(context.established_facts), False))
        if context.current_narrative.strip():
            segments.append((context.current_narrative.strip(), False))

        for seg_text, is_chosen in segments:
            # 2a. 内置不可逆状态规则扫描
            for rule in _IRREVERSIBLE_RULES:
                for m in rule.confirmed_re.finditer(seg_text):
                    if is_chosen or _is_committed_fact(seg_text, m.start(), m.end()):
                        snippet = seg_text[max(0, m.start() - 12) : min(len(seg_text), m.end() + 18)]
                        active_rules[rule.state_id] = f"前文已记录「{snippet.strip()}」"
                        break
                if rule.state_id in active_rules and rule.reverted_re.pattern != r"(?!x)x":
                    for rm in rule.reverted_re.finditer(seg_text):
                        if is_chosen or _is_committed_fact(seg_text, rm.start(), rm.end()):
                            active_rules.pop(rule.state_id, None)
                            break

            # 2b. 通用已销毁/已丢弃/已送走物件扫描
            for dm in _DISPOSED_OBJECT_RE.finditer(seg_text):
                if not is_chosen and not _is_committed_fact(seg_text, dm.start(), dm.end()):
                    continue
                raw_obj = dm.group(1).strip()
                action_verb = dm.group(2).strip()
                core_obj = _TRAILING_ADVERB_RE.sub("", _DEMONSTRATIVE_HEAD_RE.sub("", raw_obj)).strip()
                if len(core_obj) < 2 or core_obj in _GENERIC_DUMMY_OBJECTS:
                    continue
                disposed_objects[core_obj] = (
                    action_verb,
                    f"前文已发生「{dm.group(0)}」",
                )

            # 2c. 物件恢复扫描（如重新买回/补办/找回/重写）
            for obj_name in list(disposed_objects.keys()):
                restore_re = re.compile(
                    rf"(?:重新买回|重新补办|找回了?|重写了?|恢复了?|又买了一[份本张个]).{{0,8}}{re.escape(obj_name)}"
                )
                rm = restore_re.search(seg_text)
                if rm and (is_chosen or _is_committed_fact(seg_text, rm.start(), rm.end())):
                    disposed_objects.pop(obj_name, None)

        return active_rules, disposed_objects

    def _deterministic_audit(
        self,
        context: ContinuityContext,
        choices: list[CandidateChoiceSpec],
    ) -> tuple[list[str], list[ValidationIssue]]:
        active_rules, disposed_objects = self._extract_state_snapshot(context)
        rule_map = {r.state_id: r for r in _IRREVERSIBLE_RULES}
        state_labels = [rule_map[sid].label for sid in active_rules] + [
            f"已{act}「{obj}」" for obj, (act, _) in disposed_objects.items()
        ]

        issues: list[ValidationIssue] = []
        seen_choices: list[CandidateChoiceSpec] = []

        # 解析主角 OOC 红线中的显式禁止关键词（如“绝不会借高利贷周转”）
        ooc_forbidden_phrases: list[tuple[str, str]] = []
        for redline in context.ooc_redlines:
            m = re.search(r"(?:绝不会|绝不|不可能|禁止|不会轻易)([\u4e00-\u9fa5A-Za-z0-9]{2,14})", redline)
            if m:
                phrase = re.split(r"[，。；、]", m.group(1))[0].strip()
                core_phrase = re.sub(r"(?:周转|解决|填补|换取|保命|凑数|度日|应付)+$", "", phrase).strip()
                candidates_p = [p for p in dict.fromkeys((core_phrase, phrase)) if len(p) >= 2]
                if len(core_phrase) >= 5:
                    candidates_p.append(core_phrase[:4])
                for cand_p in candidates_p:
                    ooc_forbidden_phrases.append((cand_p, redline))

        for ch in choices:
            combined_text = f"{ch.label} {ch.turning_point}".strip()

            # 检查 1：显式标签前置/互斥冲突
            tag_conflicts = [t for t in ch.incompatible_tags if t in context.active_tags]
            if tag_conflicts:
                issues.append(
                    ValidationIssue(
                        choice_id=ch.choice_id,
                        choice_label=ch.label,
                        slice_id=ch.slice_id,
                        conflict_type="context_contradiction",
                        severity="critical",
                        evidence_from_story=f"当前激活状态标签：{sorted(tag_conflicts)}",
                        reason=f"选项依赖的前提与已激活状态 {tag_conflicts} 互斥",
                    )
                )
                seen_choices.append(ch)
                continue

            # 检查 2：已触发不可逆状态冲突
            hit_rule_issue = False
            for sid, evidence in active_rules.items():
                rule = rule_map[sid]
                if rule.forbidden_choice_re.search(combined_text):
                    issues.append(
                        ValidationIssue(
                            choice_id=ch.choice_id,
                            choice_label=ch.label,
                            slice_id=ch.slice_id,
                            conflict_type="irreversible_state_violation",
                            severity="critical",
                            evidence_from_story=evidence,
                            reason=f"{rule.reason}（冲突选项：「{ch.label}」）",
                        )
                    )
                    hit_rule_issue = True
                    break
            if hit_rule_issue:
                seen_choices.append(ch)
                continue

            # 检查 3：已销毁/送走物件被重新使用或再次销毁
            hit_obj_issue = False
            for obj_name, (act_verb, evidence) in disposed_objects.items():
                if obj_name in combined_text and _USE_DISPOSED_VERBS_RE.search(combined_text):
                    issues.append(
                        ValidationIssue(
                            choice_id=ch.choice_id,
                            choice_label=ch.label,
                            slice_id=ch.slice_id,
                            conflict_type="irreversible_state_violation",
                            severity="critical",
                            evidence_from_story=evidence,
                            reason=f"物件「{obj_name}」此前已{act_verb}，新选项「{ch.label}」不能再操作或再次处置该物件",
                        )
                    )
                    hit_obj_issue = True
                    break
            if hit_obj_issue:
                seen_choices.append(ch)
                continue

            # 检查 4：重复已做过的历史抉择
            dup_past = next(
                (
                    past
                    for past in context.past_choices
                    if _text_similarity(ch.label, past) >= 0.62
                ),
                None,
            )
            if dup_past is not None:
                issues.append(
                    ValidationIssue(
                        choice_id=ch.choice_id,
                        choice_label=ch.label,
                        slice_id=ch.slice_id,
                        conflict_type="duplicate_action",
                        severity="critical",
                        evidence_from_story=f"历史曾选择过：「{dup_past}」",
                        reason=f"选项「{ch.label}」与已经执行过的动作实质重复，会造成时间线原地打转",
                    )
                )
                seen_choices.append(ch)
                continue

            # 检查 5：时间线早熟/越级跳步
            if context.phase_score < 0.28 and _PREMATURE_LABEL_RE.search(ch.label):
                issues.append(
                    ValidationIssue(
                        choice_id=ch.choice_id,
                        choice_label=ch.label,
                        slice_id=ch.slice_id,
                        conflict_type="timeline_regression",
                        severity="critical",
                        evidence_from_story=f"当前剧情水位仅 {context.phase_score:.2f}（第 {context.step_index}/{context.total_stages} 步）",
                        reason=f"选项「{ch.label}」存在过早终局/时间线跳跃",
                    )
                )
                seen_choices.append(ch)
                continue

            # 检查 6：OOC 红线命中
            ooc_hit = next(
                ((phrase, redline) for phrase, redline in ooc_forbidden_phrases if phrase in combined_text),
                None,
            )
            if ooc_hit is not None:
                issues.append(
                    ValidationIssue(
                        choice_id=ch.choice_id,
                        choice_label=ch.label,
                        slice_id=ch.slice_id,
                        conflict_type="ooc_violation",
                        severity="critical",
                        evidence_from_story=f"定基文主角红线：{ooc_hit[1]}",
                        reason=f"选项「{ch.label}」触犯主角行为红线（{ooc_hit[0]}）",
                    )
                )
                seen_choices.append(ch)
                continue

            # 检查 6.5：非悬疑/恐怖题材防偏航（拦截跟踪、盗号、匿名威胁纸条等悬疑惊悚套路）
            genre_id = (context.genre or "realistic").strip().lower()
            if genre_id in _NON_THRILLER_GENRES and context.world != "surreal":
                drift_m = _CHOICE_THRILLER_DRIFT_RE.search(combined_text)
                if drift_m is not None:
                    issues.append(
                        ValidationIssue(
                            choice_id=ch.choice_id,
                            choice_label=ch.label,
                            slice_id=ch.slice_id,
                            conflict_type="genre_drift",
                            severity="critical",
                            evidence_from_story=f"当前题材为「{genre_id}」，命中偏航词「{drift_m.group(0)}」",
                            reason=f"当前故事并非悬疑/恐怖题材，选项「{ch.label}」滑向查案/跟踪/盗号等偏航套路，需拉回人际关系或现实核心冲突",
                        )
                    )
                    seen_choices.append(ch)
                    continue

            # 检查 7：同层选项高度雷同
            overlap_sib = next(
                (prev for prev in seen_choices if _text_similarity(ch.label, prev.label) >= 0.68),
                None,
            )
            if overlap_sib is not None:
                issues.append(
                    ValidationIssue(
                        choice_id=ch.choice_id,
                        choice_label=ch.label,
                        slice_id=ch.slice_id,
                        conflict_type="sibling_overlap",
                        severity="critical",
                        evidence_from_story=f"同层已有选项：「{overlap_sib.label}」",
                        reason=f"选项「{ch.label}」与同层其它选项过于雷同，缺少分化张力",
                    )
                )

            seen_choices.append(ch)

        return state_labels, issues

    async def _llm_audit(
        self,
        context: ContinuityContext,
        choices: list[CandidateChoiceSpec],
        pre_states: list[str],
    ) -> tuple[list[str], list[ValidationIssue]] | None:
        """在 Live LLM 且支持 chat_json 时执行深度上下文与时间线语义审计。"""
        if not getattr(self.llm, "is_live", False) or not callable(getattr(self.llm, "chat_json", None)):
            return None

        history_lines = [
            f"- 第{ev.step_index}步（顺序{ev.seq}）选择「{ev.chosen_action}」：{ev.narrative_excerpt[:140]}"
            for ev in sorted(context.past_events, key=lambda e: e.seq)[-8:]
        ]
        choices_lines = [
            f"- choice_id={c.choice_id} | tension={c.tension} | label={c.label} | hint={c.hint}"
            for c in choices
        ]
        user_prompt = (
            f"主角原型：{context.protagonist_summary or '未指定'}\n"
            f"OOC 行为红线：{context.ooc_redlines or ['无']}\n"
            f"题材/世界观：{context.genre} / {context.world} | 当前进度：第 {context.step_index}/{context.total_stages} 步（水位 {context.phase_score:.2f}）\n"
            f"已识别不可逆状态：{pre_states or ['无']}\n"
            f"历史选择清单：{context.past_choices[-8:]}\n"
            f"已发生时间线：\n" + ("\n".join(history_lines) or "（刚开局，暂无前置事件）") + "\n\n"
            f"刚结束的当前正文（末尾片段）：\n{context.current_narrative[-700:]}\n\n"
            f"即将呈现给读者的候选选项：\n" + "\n".join(choices_lines) + "\n\n"
            "请严格检查是否存在以下逻辑问题（注意不要误杀“前文只是在犹豫/打算做、尚未真正执行”的选项）：\n"
            "1. irreversible_state_violation: 前面已真实发生/完成的不可逆事件或已销毁物件，后面选项又重复选择或依赖已失效旧前提；\n"
            "2. timeline_regression: 时间线倒流或早期过早出现结局；\n"
            "3. duplicate_action: 与已选过的动作实质重复；\n"
            "4. context_contradiction: 与人物去向、地点、资金、关系现状矛盾；\n"
            "5. ooc_violation: 严重违背主角原型性格或 OOC 红线；\n"
            "6. sibling_overlap: 同层选项实质雷同；\n"
            "7. genre_drift: 当题材为言情(romance)/治愈(healing)/现实(realistic)/虐心(angst)/逆袭(uplift)等非悬疑恐怖类型时，选项严重偏离情感或生活主线、滑向跟踪偷窥/盗号伪造短信/匿名威胁纸条/刑侦查案等套路。\n"
            "严格返回 JSON："
            '{"passed": true/false, "irreversible_states": ["..."], "issues": ['
            '{"choice_id": "c1", "conflict_type": "irreversible_state_violation|timeline_regression|duplicate_action|context_contradiction|ooc_violation|sibling_overlap|genre_drift", '
            '"severity": "critical|warning", "evidence_from_story": "...", "reason": "...", "suggested_label": "14~32字合理替代选项", "suggested_hint": "8~16字后果暗示"}]}'
        )
        system = (
            "你是《人生岔路口》的故事时间线与上下文逻辑校验官 StoryValidatorAgent。"
            "只在前文已明确坐实发生而选项与之矛盾、或选项严重偏离所属题材本体时判不通过；若前文只是心理犹豫或计划未执行，应予放行。"
        )
        try:
            data = await self.llm.chat_json(system, user_prompt, temperature=0.1, max_tokens=900)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[StoryValidatorAgent] LLM 语义校验异常，回退确定性结果: %s", exc)
            return None

        if not isinstance(data, dict):
            return None

        extra_states = [str(s).strip() for s in (data.get("irreversible_states") or []) if str(s).strip()]
        valid_types = {
            "irreversible_state_violation",
            "timeline_regression",
            "duplicate_action",
            "context_contradiction",
            "ooc_violation",
            "sibling_overlap",
            "genre_drift",
        }
        choice_map = {c.choice_id: c for c in choices}
        llm_issues: list[ValidationIssue] = []
        for raw in data.get("issues") or []:
            if not isinstance(raw, dict):
                continue
            cid = str(raw.get("choice_id") or "").strip()
            if cid not in choice_map:
                continue
            ctype = str(raw.get("conflict_type") or "context_contradiction")
            if ctype not in valid_types:
                ctype = "context_contradiction"
            sev = "warning" if str(raw.get("severity")) == "warning" else "critical"
            llm_issues.append(
                ValidationIssue(
                    choice_id=cid,
                    choice_label=choice_map[cid].label,
                    slice_id=choice_map[cid].slice_id,
                    conflict_type=ctype,  # type: ignore[arg-type]
                    severity=sev,  # type: ignore[arg-type]
                    evidence_from_story=str(raw.get("evidence_from_story") or "前文上下文"),
                    reason=str(raw.get("reason") or "与已发生故事逻辑矛盾"),
                    suggested_label=str(raw.get("suggested_label") or "").strip()[:36],
                    suggested_hint=str(raw.get("suggested_hint") or "").strip()[:24],
                )
            )
        return extra_states, llm_issues

    async def audit_choices(
        self,
        context: ContinuityContext,
        choices: list[CandidateChoiceSpec],
    ) -> ValidationReport:
        """检查即将出现的选项与已发生故事之间的时间线和上下文逻辑关系。"""
        if not choices:
            return ValidationReport(passed=True, checked_by="deterministic")

        det_states, det_issues = self._deterministic_audit(context, choices)
        all_states = list(det_states)
        all_issues = list(det_issues)
        checked_by: str = "deterministic"

        llm_res = await self._llm_audit(context, choices, det_states)
        if llm_res is not None:
            checked_by = "hybrid_llm"
            extra_states, llm_issues = llm_res
            for s in extra_states:
                if s not in all_states:
                    all_states.append(s)
            existing_pairs = {(i.choice_id, i.conflict_type) for i in all_issues}
            for issue in llm_issues:
                if (issue.choice_id, issue.conflict_type) not in existing_pairs:
                    all_issues.append(issue)
                    existing_pairs.add((issue.choice_id, issue.conflict_type))

        has_critical = any(i.severity == "critical" for i in all_issues)
        return ValidationReport(
            passed=not has_critical,
            extracted_irreversible_states=all_states,
            issues=all_issues,
            checked_by=checked_by,  # type: ignore[arg-type]
        )

    def _pick_safe_replacement(
        self,
        context: ContinuityContext,
        broken: CandidateChoiceSpec,
        current_choices: list[CandidateChoiceSpec],
        active_rule_ids: list[str],
        llm_suggestion: tuple[str, str] | None = None,
    ) -> tuple[str, str]:
        """为冲突选项挑选 100% 通过确定性校验且紧贴题材与当前状态的替补动作。"""
        other_choices = [c for c in current_choices if c.choice_id != broken.choice_id]
        candidates: list[tuple[str, str]] = []
        if llm_suggestion and llm_suggestion[0].strip():
            candidates.append((llm_suggestion[0].strip(), llm_suggestion[1].strip() or broken.hint))

        for sid in active_rule_ids:
            state_map = _STATE_RECOVERY_CHOICES.get(sid)
            if state_map and broken.tension in state_map:
                candidates.append(state_map[broken.tension])

        genre_map = _GENRE_SAFE_POOL.get(context.genre or "realistic", _GENRE_SAFE_POOL["realistic"])
        candidates.extend(genre_map.get(broken.tension, genre_map["steady"]))
        for t in ("bold", "steady", "twist"):
            candidates.extend(genre_map.get(t, []))

        for cand_label, cand_hint in candidates:
            trial = CandidateChoiceSpec(
                choice_id=broken.choice_id,
                label=cand_label,
                hint=cand_hint,
                tension=broken.tension,
            )
            _, trial_issues = self._deterministic_audit(context, [*other_choices, trial])
            critical_on_trial = [
                i for i in trial_issues if i.choice_id == broken.choice_id and i.severity == "critical"
            ]
            if not critical_on_trial:
                return cand_label, cand_hint

        fallback_label = f"按当前处境往前走一步（第{context.step_index + 1}阶段）"
        return fallback_label, "顺着现有线索谨慎推进"

    async def audit_and_repair_choices(
        self,
        context: ContinuityContext,
        choices: list[CandidateChoiceSpec],
        *,
        rewrite_callback: Callable[
            [ValidationReport, list[CandidateChoiceSpec]],
            list[CandidateChoiceSpec] | Awaitable[list[CandidateChoiceSpec]],
        ]
        | None = None,
        max_rounds: int = 2,
    ) -> tuple[list[CandidateChoiceSpec], ValidationReport]:
        """闭环校验并自动修复冲突选项：
        1. 若首次全部通过，零改动直接放行；
        2. 若存在 critical 冲突，优先回调 rewrite_callback 或使用 LLM 建议 / 状态感知安全池替换；
        3. 每次替换后执行确定性复检，确保最终选项无时间线/上下文逻辑矛盾且保持分化。
        """
        current = [c.model_copy() for c in choices]
        first_report = await self.audit_choices(context, current)
        if first_report.passed:
            return current, first_report

        repaired_ids: list[str] = []
        active_rules, _ = self._extract_state_snapshot(context)
        active_rule_ids = list(active_rules.keys())
        report = first_report

        for round_idx in range(1, max(1, max_rounds) + 1):
            critical_map = {
                i.choice_id: i for i in report.issues if i.severity == "critical"
            }
            if not critical_map:
                break

            if rewrite_callback is not None:
                res = rewrite_callback(report, current)
                if inspect.isawaitable(res):
                    res = await res
                if isinstance(res, list) and len(res) == len(current):
                    for idx, updated_c in enumerate(res):
                        if updated_c.choice_id in critical_map and updated_c.choice_id not in repaired_ids:
                            repaired_ids.append(updated_c.choice_id)
                    current = [c.model_copy() for c in res]
                    det_states, det_issues = self._deterministic_audit(context, current)
                    if not any(i.severity == "critical" for i in det_issues):
                        final_rep = ValidationReport(
                            passed=True,
                            extracted_irreversible_states=det_states or report.extracted_irreversible_states,
                            issues=det_issues,
                            repaired_choice_ids=repaired_ids,
                            checked_by=report.checked_by,
                            retry_rounds=round_idx,
                        )
                        return current, final_rep
                    critical_map = {i.choice_id: i for i in det_issues if i.severity == "critical"}

            for idx, ch in enumerate(current):
                if ch.choice_id not in critical_map:
                    continue
                issue = critical_map[ch.choice_id]
                llm_sug = (
                    (issue.suggested_label, issue.suggested_hint)
                    if issue.suggested_label
                    else None
                )
                new_label, new_hint = self._pick_safe_replacement(
                    context, ch, current, active_rule_ids, llm_suggestion=llm_sug
                )
                current[idx] = CandidateChoiceSpec(
                    choice_id=ch.choice_id,
                    label=new_label,
                    hint=new_hint,
                    tension=ch.tension,
                )
                if ch.choice_id not in repaired_ids:
                    repaired_ids.append(ch.choice_id)

            det_states, det_issues = self._deterministic_audit(context, current)
            has_crit = any(i.severity == "critical" for i in det_issues)
            report = ValidationReport(
                passed=not has_crit,
                extracted_irreversible_states=det_states or report.extracted_irreversible_states,
                issues=det_issues,
                repaired_choice_ids=repaired_ids,
                checked_by=report.checked_by,
                retry_rounds=round_idx,
            )
            if report.passed:
                return current, report

        return current, report
