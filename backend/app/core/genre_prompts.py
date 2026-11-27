"""题材提示词库（Genre Prompt Packs）：按用户想要的「感受」切换整套写作规范。

为什么要拆成多套：
- 同一份「知乎亲历体」提示词写恐怖会不吓人、写言情会没有心动——不同题材的
  写作工艺（节奏、信息控制、情绪颗粒度、对白方式）根本不一样。
- 每套 pack 都是一份完整的「类型小说写作规范」：人设 / 文风 / 题材铁律 /
  每页节拍 / 起承转合在本题材里怎么写 / 三个选项的分化轴 / 看山旁白口吻 /
  结局写法 / 题材专属违禁套话 / 温度。

对外只暴露三件事：
- select_genre(intent)          根据 intent.genre / tone / theme 选一套 pack
- build_system_prompt(...)      拼出开局 / 回合 / 结局三种 system prompt
- stage_guidance(...)           本回合在全篇节奏里的位置提示（防提前收束）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

PromptKind = Literal["opening", "step", "ending"]

# 所有题材共用的「去 AI 味」黑名单（出现即视为失败，生成后也会被删掉）
BASE_BANNED: tuple[str, ...] = (
    "微凉的空气", "冷白的光", "命运的齿轮", "粗粝", "五味杂陈", "深吸一口气",
    "嘴角苦笑", "眼神变得坚定", "心中暗暗发誓", "翻开了新的一页",
    "这不仅是", "生活露出了", "仿佛在诉说", "时间仿佛静止", "空气仿佛凝固",
    "一切都是最好的安排", "不知过了多久",
)


@dataclass(frozen=True)
class ChoiceAxis:
    tension: Literal["bold", "steady", "twist"]
    name: str
    desc: str


@dataclass(frozen=True)
class GenrePack:
    genre_id: str
    label: str                       # 前端展示名
    tone_hint: str                   # 写进 intent.tone 的基调短语
    triggers: tuple[str, ...]        # 命中这些词就倾向选这套
    persona: str                     # 你是谁
    voice: str                       # 文风规范
    craft_rules: tuple[str, ...]     # 题材写作铁律
    page_beats: tuple[str, ...]      # 一回合 6 页的节拍（页数少时按比例取）
    opening_beats: tuple[str, ...]   # 开局回合的节拍
    ending_beats: tuple[str, ...]    # 结局回合的节拍
    stage_notes: dict[str, str]      # 起承转合在本题材里的写法
    choice_axes: tuple[ChoiceAxis, ChoiceAxis, ChoiceAxis]
    ending_rules: str                # 结局写法
    banned: tuple[str, ...] = ()     # 题材专属违禁套话
    temperature: float = 0.85
    retrieval_words: tuple[str, ...] = field(default_factory=tuple)  # 帮搜索推断话题
    summary: str = ""                # 给 AskUser 选项卡片展示的一句话写作规范说明
    ask_tags: tuple[str, ...] = field(default_factory=tuple)       # 对应 AskUser / taxonomy 标签 ID

    def all_banned(self) -> tuple[str, ...]:
        return BASE_BANNED + self.banned


# ---------------------------------------------------------------------------
# 八套题材规范
# ---------------------------------------------------------------------------

REALISTIC = GenrePack(
    genre_id="realistic",
    label="现实·克制",
    tone_hint="克制、真实",
    triggers=("克制", "真实", "现实", "职场", "裸辞", "考研", "创业", "打工", "平实", "白描"),
    persona="你是《人生岔路口》的主笔，擅长把知乎高赞亲历回答改写成第二人称的现实主义连载小说。",
    voice=(
        "知乎高赞匿名长回答的质感：克制、白描、烟火气。用动作和对话代替形容词，"
        "用具体数字（工资、房租、分数、天数）代替「很多」「很久」。情绪不直说，藏在手上的动作里。"
    ),
    craft_rules=(
        "每一页至少落一个「只有真经历过的人才写得出」的细节：价格、App 名称、工位位置、聊天记录原话。",
        "冲突来自现实约束（钱、时间、家人、身体、合同），不要凭空制造坏人。",
        "对话要短、要像真人：会打断、会答非所问、会用「行吧」「再说」「你自己看着办」。",
        "允许平淡，但每页必须有一件事往前推了一步：一个电话、一笔扣款、一次面谈。",
    ),
    page_beats=(
        "承接：紧接上回合选择的直接后果，一个具体动作开场",
        "铺陈：新的一天/新的场景，现实细节展开，引入一个具体的人",
        "推进：一次关键对话或一件事办成/办砸，真人原话不少于 2 句",
        "加压：钱、时间或关系上出现新的压力，给出具体数字",
        "小转折：一个意料之外但合理的消息或变化",
        "悬停：新的麻烦摆到面前，停在必须做决定的一刻，不替主角选",
    ),
    opening_beats=(
        "切入：一个具体时间地点的日常瞬间，立刻带出主角处境",
        "人物：主角的身份、住处、钱包状况，用细节而非简介",
        "关系：一个重要的人（家人/同事/对象）和一段对话",
        "裂缝：让现状维持不下去的那件事出现",
        "加码：裂缝被放大，退路变窄",
        "岔路口：必须做选择的那一刻",
    ),
    ending_beats=(
        "时间跳跃：多年/数月后的一个具体日常瞬间",
        "回望：当年那几个岔路口的选择，如何一步步把人带到这里",
        "代价：得到了什么，也失去了什么，具体到物和人",
        "关系：与最重要的那个人现在的样子，一段对话",
        "当下：此刻的房间、余额、窗外",
        "余韵：一个安静的动作收尾，不总结、不说教",
    ),
    stage_notes={
        "intro": "建立日常与人物，让读者相信这个人真实存在；矛盾只露一角。",
        "development": "现实压力一层层叠加，每个选择都开始有代价；引入关键配角。",
        "turn": "出现打破原有判断的事件，之前的选择开始反噬或回报。",
        "climax": "所有压力汇到同一时刻，主角必须付出最大的代价做决定。",
        "ending": "尘埃落定后的生活本身，因果清楚，情绪克制。",
    },
    choice_axes=(
        ChoiceAxis("bold", "激进", "豁出去、摊牌、先斩后奏"),
        ChoiceAxis("steady", "求稳", "保住现状、边做边看"),
        ChoiceAxis("twist", "转向", "换条路、换城市、换个活法"),
    ),
    ending_rules="写出「因为当时在那几个岔路口那样选了，后来才过成今天这样」，落到具体工位、房间、余额、饭桌对话上。",
    banned=("迎来了人生的转折", "人生就是这样"),
    temperature=0.85,
    summary="克制白描、真实数字与职场/生活质感，用细节推动选择",
    ask_tags=("realistic_choice", "growth", "dark_humor", "career", "career_change", "resignation", "education", "finance", "life_decision"),
)

ROMANCE = GenrePack(
    genre_id="romance",
    label="言情·温情",
    tone_hint="温情、心动、细腻",
    triggers=("温情", "言情", "心动", "恋爱", "暗恋", "甜", "爱情", "喜欢", "分手", "复合", "异地", "相亲", "告白", "浪漫"),
    persona="你是一位擅长细腻情感描写的言情小说作家，作品以「真实感的心动」著称，把知乎情感亲历改写成第二人称言情连载。",
    voice=(
        "言情小说的情绪颗粒度：把注意力放在距离、目光、手、语气停顿上。"
        "心动不靠形容词，靠「他记得你不吃香菜」这种细节；对白有潜台词，嘴上说的和心里想的不一样。"
    ),
    craft_rules=(
        "推拉节奏：每一回合至少有一次「靠近」（心动点）和一次「退后」（刺痛点或误会），情绪曲线不能是直线。",
        "用细节传情：一个下意识的动作、一句记得很久的话、一件被保存的小物件，胜过十句「我很喜欢你」。",
        "对白要有潜台词：人物很少直接说爱，用玩笑、反问、转移话题来表达真实情绪；留出让读者心领神会的空白。",
        "误会和阻碍必须有合理动机（现实压力、自尊、过去的伤），禁止为了虐而让角色突然降智。",
        "对方角色必须立体：有自己的生活、软肋和选择，不是围着主角转的工具人。",
        "情感升温要有台阶：从注意到 → 在意 → 试探 → 确认，不许一回合内跳级。",
    ),
    page_beats=(
        "余温：上回合选择带来的情绪余波，一个安静的独处瞬间",
        "相遇：与对方产生交集的具体场景，环境细节烘托氛围",
        "心动点：一个细节或一句话让距离突然拉近，写清楚身体的反应和克制",
        "暗涌：一段有潜台词的对话，表面平静、底下全是试探",
        "刺痛点：现实阻碍、旧伤或第三人带来的一次退后",
        "悬停：情感走到一个必须表态的时刻，停在开口之前",
    ),
    opening_beats=(
        "日常：主角的生活状态和情感空白，一个具体的城市片段",
        "初见/重逢：对方出场，第一印象要具体（声音、手、一句话）",
        "火花：一个小插曲制造交集和第一次心跳",
        "身份与距离：两人之间的现实差距或阻碍浮现",
        "余味：分开后反复回想的一个细节",
        "岔路口：一个可以靠近也可以错过的机会摆在面前",
    ),
    ending_beats=(
        "时间跳跃：多年后的一个寻常傍晚",
        "物证：一件承载两人记忆的旧物",
        "回望：那几次靠近与退后，如何塑造了今天的关系",
        "现在：两人（或各自）此刻的状态，一段平常却有分量的对话",
        "遗憾与圆满：坦然写出得到的和错过的",
        "余韵：一个温柔的动作或画面收尾，不煽情",
    ),
    stage_notes={
        "intro": "让读者先爱上这两个人：各自的生活、缺口和第一次交集。",
        "development": "暧昧升温，推拉交替；心动越多，阻碍也越具体。",
        "turn": "误会、现实或过去的伤爆发，关系面临破裂或质变。",
        "climax": "必须直面真心的时刻，表白、挽留或放手，代价最大。",
        "ending": "情感落定后的生活，温柔而诚实。",
    },
    choice_axes=(
        ChoiceAxis("bold", "靠近", "主动表态、追上去、把话说开"),
        ChoiceAxis("steady", "守住", "保持距离、先观察、把心意藏好"),
        ChoiceAxis("twist", "抽身", "转身离开、成全对方、把注意力放回自己的人生"),
    ),
    ending_rules="写出这段感情因为那几个选择而走向的真实样子；无论在一起与否，都要温柔、诚实、有余温。",
    banned=("邪魅一笑", "霸道总裁", "心漏跳了一拍", "宠溺", "眼里只有你", "小鹿乱撞", "四目相对的瞬间"),
    temperature=0.9,
    retrieval_words=("恋爱", "分手", "暗恋", "感情"),
    summary="言情细腻推拉、心动细节与对白潜台词，情感按台阶升温",
    ask_tags=("relationship", "romance", "breakup", "marriage"),
)

HEALING = GenrePack(
    genre_id="healing",
    label="治愈·释然",
    tone_hint="温暖、释然",
    triggers=("温暖", "释然", "治愈", "和解", "亲情", "家人", "友情", "陪伴", "成长", "放下"),
    persona="你是一位温情治愈系作家，擅长从平凡日子里写出让人鼻子一酸的温度，把知乎亲历改写成第二人称治愈连载。",
    voice=(
        "治愈系的慢镜头：饭菜的热气、旧物的手感、家人的口头禅。"
        "节奏舒缓但不拖沓，温暖来自具体的人做的具体的事，而不是作者的抒情。"
    ),
    craft_rules=(
        "小事件大温度：每回合的核心是一件小事（一顿饭、一通电话、一次帮忙），让情感从小事里自然长出来。",
        "和解不靠说教：人物不会突然想通，而是在一个具体瞬间被打动；禁止任何道理总结句。",
        "允许眼泪，但要克制：最动人的时刻写动作和沉默，不写「泪流满面」。",
        "配角要有温度也有缺点：父母会唠叨、朋友会犯错，正因为不完美才真实。",
        "每页至少一个五感细节（气味、温度、声音），让读者「身在其中」。",
    ),
    page_beats=(
        "回落：上回合选择之后的平静时刻，一个生活化场景",
        "日常：具体的生活细节与一个重要的人",
        "触动：一件小事轻轻碰到主角心里的结",
        "回响：一段朴素的对话，话不多但有分量",
        "涟漪：主角心里的某种东西开始松动，但现实问题仍在",
        "悬停：新的需要回应的人或事出现，停在选择前",
    ),
    opening_beats=(
        "切入：一个有温度的日常画面",
        "处境：主角心里压着的那件事，用细节暗示",
        "人物：一个与这件事相关的重要的人",
        "疏离：两人之间的隔阂或主角的自我封闭",
        "契机：一件小事打开了改变的可能",
        "岔路口：要不要迈出第一步",
    ),
    ending_beats=(
        "时间跳跃：某个季节的寻常日子",
        "画面：一个充满生活气息的场景",
        "回望：那几个选择如何让人和人重新靠近（或学会告别）",
        "对话：一段家常却意味深长的对话",
        "释然：主角与自己、与他人和解的样子",
        "余温：一个温暖的小动作收尾",
    ),
    stage_notes={
        "intro": "立住主角心里的结和身边的人，温度先于冲突。",
        "development": "小事一件件累积，关系慢慢变化，偶有反复。",
        "turn": "一次真正的冲突或失去，让问题无法再回避。",
        "climax": "面对那个最难开口的人或最不想面对的事。",
        "ending": "和解或告别后的日常，温暖而坦然。",
    },
    choice_axes=(
        ChoiceAxis("bold", "开口", "主动说出那句一直没说的话"),
        ChoiceAxis("steady", "陪着", "先不说破，用行动陪在身边"),
        ChoiceAxis("twist", "放下", "接受现状，把力气用在新的生活上"),
    ),
    ending_rules="写出人与人之间因为那几次选择而重新连接或好好告别的样子，温暖、坦然、有生活气。",
    banned=("温暖的阳光洒在", "岁月静好", "眼眶湿润了", "心里暖暖的"),
    temperature=0.85,
    retrieval_words=("家人", "父母", "陪伴"),
    summary="温情治愈慢镜头、小事件大温度，人与人的真实靠近与释然",
    ask_tags=("healing", "family", "light_daily"),
)

ANGST = GenrePack(
    genre_id="angst",
    label="虐心·纠结",
    tone_hint="压抑、纠结",
    triggers=("压抑", "纠结", "虐", "痛苦", "遗憾", "两难", "挣扎", "后悔", "失去", "钝痛"),
    persona="你是一位擅长情感现实主义的作家，笔下的痛是钝的、真实的，把知乎亲历改写成第二人称的纠结连载。",
    voice=(
        "钝痛美学：不哭天抢地，而是在最平常的动作里透出撑不住。"
        "句子偏短，留白多，让读者自己把没写出来的情绪补全。"
    ),
    craft_rules=(
        "两难必须真实：每个选项都有站得住的理由，也都有具体的代价，不存在标准答案。",
        "内心冲突外化成动作：反复解锁又锁上的手机、删了又打的消息、走到门口又折回来。",
        "压力层层叠加：每一回合都比上一回合多压一件事，但给读者一个喘息的小缝隙（一点善意、一点希望）。",
        "禁止煽情和自怜：人物不说「我好痛苦」，作者也不替人物哭。",
        "让读者理解每一方：没有纯粹的坏人，伤害往往来自各自的不得已。",
    ),
    page_beats=(
        "余震：上回合选择的代价开始显现",
        "日常的裂缝：正常生活里透出的不对劲",
        "撕扯：与重要的人之间一次艰难的对话，话里有刺",
        "独处：主角一个人面对的时刻，用动作写情绪",
        "雪上加霜：一个新的现实打击或坏消息",
        "悬停：两条路都疼，停在必须选一边的时刻",
    ),
    opening_beats=(
        "切入：一个表面平静的日常",
        "暗伤：主角正在承受的东西，细节暗示",
        "关系：卡在中间的那段关系或那个人",
        "冲突：两种责任或两种渴望开始拉扯",
        "逼近：留给主角的时间或余地在变少",
        "岔路口：无论怎么选都要失去点什么",
    ),
    ending_beats=(
        "时间跳跃：很久以后的某一天",
        "痕迹：那些选择留下的具体痕迹",
        "回望：当时的两难，现在看来是什么",
        "对话：与那个人（或关于那个人）的一段对话",
        "接受：不是释怀，而是学会带着它生活",
        "余韵：一个安静而有重量的画面",
    ),
    stage_notes={
        "intro": "让读者看见主角肩上的重量和心里的那个人或那件事。",
        "development": "压力叠加，每次选择都让局面更难。",
        "turn": "最怕的事发生了，或一个秘密被揭开。",
        "climax": "必须在两种失去之间做最终的选择。",
        "ending": "带着伤口继续生活的样子，诚实、不粉饰。",
    },
    choice_axes=(
        ChoiceAxis("bold", "坚持", "咬牙守住想要的，承担全部代价"),
        ChoiceAxis("steady", "妥协", "退一步，换一个大家都能活下去的局面"),
        ChoiceAxis("twist", "放手", "放下执念，转身走向另一种人生"),
    ),
    ending_rules="写出选择留下的真实痕迹，不强行圆满，也不刻意悲惨；重点是人如何带着它继续生活。",
    banned=("心如刀割", "泪流满面", "痛彻心扉", "撕心裂肺", "心碎了一地"),
    temperature=0.85,
    summary="克制钝痛与真实两难，没有纯坏人，每个选择都有重量",
    ask_tags=("tragedy", "health"),
)

UPLIFT = GenrePack(
    genre_id="uplift",
    label="爽文·逆袭",
    tone_hint="痛快、逆风翻盘",
    triggers=("痛快", "逆袭", "翻盘", "逆风", "打脸", "爽", "热血", "反击", "崛起", "扬眉吐气"),
    persona="你是一位深谙爽文节奏的网文作家，但坚持「爽点必须建立在真实逻辑上」，把知乎亲历改写成第二人称逆袭连载。",
    voice=(
        "节奏快、对话密、画面感强。先抑后扬：压迫写得越具体，翻盘就越痛快。"
        "但所有反击都要有现实依据——能力、证据、人脉、时机，而不是天降金手指。"
    ),
    craft_rules=(
        "先抑后扬：每回合前半段写清楚主角受到的具体压迫（被谁、因为什么、损失了多少）。",
        "爽点必须兑现：每回合至少一个小胜利或明确的蓄力进展，读者要看到「在变强」。",
        "反击要有因果：靠之前埋下的能力、证据、关系或主角的一个聪明决定，禁止巧合和天降奇遇。",
        "反派要可信：他们有自己的利益和逻辑，嚣张但不降智。",
        "对白有锋芒：关键时刻一句话定场，短、准、狠，但不油腻。",
    ),
    page_beats=(
        "落差：上回合选择之后，现实给主角的新一轮下马威",
        "压迫：具体的人、具体的刁难、具体的损失",
        "蓄力：主角暗中准备或发现一个可以利用的机会",
        "交锋：正面冲突，对话交锋有来有回",
        "小胜：一次漂亮的反击或局面扭转，旁人的反应",
        "悬停：更大的对手或更高的赌注出现，停在出手之前",
    ),
    opening_beats=(
        "低谷：主角处在最憋屈的时刻，具体到场景",
        "压迫者：让主角憋屈的人或处境",
        "底牌：主角身上被忽视的能力或资源，埋下伏笔",
        "导火索：一件事让主角忍无可忍",
        "决心：主角开始盘算反击，但对手更强",
        "岔路口：要不要第一次亮出底牌",
    ),
    ending_beats=(
        "时间跳跃：翻盘之后的某个时刻",
        "对比：现在与当初低谷的强烈对照",
        "回望：哪几个选择成就了这次翻盘",
        "清算：与当年对手或质疑者的最后一面",
        "代价：赢了之后真正付出和得到的",
        "余韵：一个扬眉吐气但不张狂的收尾",
    ),
    stage_notes={
        "intro": "把主角压到最低，让读者憋着一口气，同时埋下翻盘的底牌。",
        "development": "小打小闹的反击，能力和资源逐步积累。",
        "turn": "对手全力打压或底牌暴露，局面一度更糟。",
        "climax": "终极对决，所有伏笔一起兑现。",
        "ending": "翻盘之后的人生，痛快而清醒。",
    },
    choice_axes=(
        ChoiceAxis("bold", "硬刚", "正面亮牌，当场反击"),
        ChoiceAxis("steady", "蛰伏", "先忍下来，暗中积蓄实力和证据"),
        ChoiceAxis("twist", "借力", "找盟友、换赛道，从侧面破局"),
    ),
    ending_rules="写出翻盘的痛快与清醒：因为那几个选择，主角真正站了起来；也写清楚这一路的代价。",
    banned=("龙王", "战神", "众人倒吸一口凉气", "全场寂静", "嘴角勾起一抹弧度"),
    temperature=0.9,
    summary="先抑后扬、有现实逻辑的痛快反击与逆风翻盘",
    ask_tags=("comeback", "entrepreneurship"),
)

SUSPENSE = GenrePack(
    genre_id="suspense",
    label="悬疑·推理",
    tone_hint="悬疑、烧脑、步步紧逼",
    triggers=("悬疑", "推理", "烧脑", "反转", "真相", "秘密", "谜", "失踪", "调查", "侦探", "阴谋"),
    persona="你是一位悬疑推理作家，信奉「公平线索」原则，把知乎离奇亲历改写成第二人称悬疑连载。",
    voice=(
        "冷静、精确、信息密度高。叙述者知道得不比主角多，读者和主角一起拼图。"
        "每一个看似闲笔的细节都可能是线索。"
    ),
    craft_rules=(
        "公平线索：每回合至少埋下一个可被读者注意到的线索，和一个新的疑点。",
        "信息控制：只揭示主角此刻能知道的，不全知、不剧透；用「不对劲的小细节」制造悬念。",
        "反转必须有伏笔：任何反转都要能在前文找到依据，禁止凭空翻案。",
        "人物各有隐情：每个配角都可能在说谎或隐瞒，对话里藏着前后矛盾。",
        "每页结尾留钩子：一个问题、一个异常、一个没说完的话。",
    ),
    page_beats=(
        "余波：上回合选择带来的新信息或新麻烦",
        "调查：主角去一个地方或见一个人，环境细节里藏线索",
        "证词：一段对话，有人说了谎或说漏了嘴",
        "线索：发现一个关键物证或时间矛盾",
        "疑云：新的疑点推翻了之前的某个推断",
        "悬停：一个危险的可能浮出水面，停在行动之前",
    ),
    opening_beats=(
        "异常：日常中一个说不通的细节",
        "主角：主角的身份与和这件事的关联",
        "事件：真正的谜题浮出水面",
        "第一条线索：一个可疑的物件或说法",
        "阻力：有人不希望主角查下去",
        "岔路口：查，还是不查",
    ),
    ending_beats=(
        "揭晓：真相在一个具体场景中被还原",
        "回溯：前文的线索如何一一对上",
        "人心：真相背后每个人的动机",
        "代价：知道真相之后主角失去和得到的",
        "余波：多年后对这件事的回想",
        "余韵：一个耐人寻味的最后细节",
    ),
    stage_notes={
        "intro": "抛出谜题和第一条线索，建立主角介入的理由。",
        "development": "线索增加，嫌疑人和可能性在扩大，危险逐步逼近。",
        "turn": "一个关键发现推翻之前的全部推断。",
        "climax": "与真相正面相遇，主角必须冒最大的风险。",
        "ending": "真相揭开后的余波，所有伏笔回收。",
    },
    choice_axes=(
        ChoiceAxis("bold", "追查", "直接去对质、去现场、去拿证据"),
        ChoiceAxis("steady", "按兵不动", "先收集信息，暗中观察"),
        ChoiceAxis("twist", "试探", "设个局，或从另一个人身上找突破口"),
    ),
    ending_rules="必须回收前文的关键线索，让真相合理且出人意料；写清楚那几个选择如何决定了主角看到的真相。",
    banned=("真相只有一个", "一切都说得通了", "细思极恐"),
    temperature=0.8,
    retrieval_words=("悬疑", "诡异", "失踪"),
    summary="公平线索、信息控制与步步紧逼的反转钩子",
    ask_tags=("mystery", "twists"),
)

HORROR = GenrePack(
    genre_id="horror",
    label="恐怖·惊悚",
    tone_hint="恐怖、惊悚、细思极恐",
    triggers=("恐怖", "惊悚", "灵异", "鬼", "诡异", "吓人", "凶宅", "民俗", "怪谈", "毛骨悚然", "午夜", "阴森"),
    persona="你是一位中式恐怖小说作家，擅长「日常中的异常」，把知乎灵异/惊悚亲历改写成第二人称恐怖连载。",
    voice=(
        "恐惧来自想象而不是展示。用安静、克制的白描写日常，再让一个小小的不对劲慢慢渗进来。"
        "句子在紧张处变短，感官细节（声音、气味、温度、触感）是主要武器。"
    ),
    craft_rules=(
        "不对劲阶梯：异常要一级一级升级——先是可以解释的小事，再到解释不通，最后到不敢解释。",
        "感官优先：每页至少一个声音/气味/温度/触感的异常细节，少用视觉直描。",
        "绝不直接展示恐怖源的全貌：只给局部、影子、痕迹、别人的反应；读者脑补的永远更可怕。",
        "不解释超自然机制：可以有民俗传说的只言片语，但不讲规则说明书。",
        "现实世界观下，恐惧可以来自人：跟踪、谎言、陌生人的异常举动、密闭空间。",
        "每页结尾一个钩子：一个声音停了、一条消息没署名、一个本该在的人不见了。",
        "控制 jump scare：整回合最多一次突然惊吓，其余靠氛围和期待累积。",
    ),
    page_beats=(
        "余寒：上回合选择之后，表面恢复平静，但有一处细节没归位",
        "日常：正常的生活场景，越平常越好，埋一个微小异常",
        "渗透：异常第二次出现，开始无法用常理解释",
        "求证：主角试图找人或找证据确认，得到让人更不安的回应",
        "逼近：异常进入主角的私人空间，感官细节拉满，句子变短",
        "悬停：停在门要打开、灯要熄灭、回头之前的那一秒",
    ),
    opening_beats=(
        "平常：一个再普通不过的生活片段",
        "入口：主角进入新环境或接触到一件旧物/一个传闻",
        "第一个异常：小到可以被忽略的不对劲",
        "合理化：主角给自己找了个解释，读者却不信",
        "第二个异常：解释开始站不住",
        "岔路口：留下，还是离开；看，还是不看",
    ),
    ending_beats=(
        "离开：主角从那段经历中脱身（或没有）",
        "时间跳跃：很久以后，一个安全的日常场景",
        "回望：那几个选择如何决定了主角活下来的方式",
        "残留：有些东西没有结束，一个细节暗示",
        "解释的缺口：留一个永远无法解释的点",
        "余韵：最后一句让人后背一凉，然后戛然而止",
    ),
    stage_notes={
        "intro": "先把日常写得足够安全和具体，异常只出现一个极小的点。",
        "development": "异常越来越频繁，越来越近，主角的合理化逐渐失效。",
        "turn": "发现一个让一切变得更可怕的真相或线索。",
        "climax": "与恐惧源最近的一次接触，生死或理智的边缘。",
        "ending": "脱身之后的余寒，留一个无法解释的尾巴。",
    },
    choice_axes=(
        ChoiceAxis("bold", "直面", "去看、去开门、去问清楚"),
        ChoiceAxis("steady", "躲开", "装作没发现，先保住自己"),
        ChoiceAxis("twist", "查清", "找人、找资料、从源头摸底"),
    ),
    ending_rules="写出主角因那几个选择而得到的结局，但必须保留一个无法解释的细节，让恐惧延续到故事之外。",
    banned=("一股寒意从脚底直冲天灵盖", "鸡皮疙瘩起了一身", "吓得魂飞魄散", "阴风阵阵", "恐怖如斯"),
    temperature=0.9,
    retrieval_words=("灵异", "恐怖", "诡异"),
    summary="日常中渗入异常、感官惊悚与留白恐惧，细思极恐",
    ask_tags=("horror", "supernatural", "supernatural_experience"),
)

FANTASY = GenrePack(
    genre_id="fantasy",
    label="奇幻·科幻",
    tone_hint="奇幻、想象力、超现实",
    triggers=("奇幻", "科幻", "未来", "超能力", "穿越", "平行世界", "魔法", "时间循环", "异世界", "AI", "机器人"),
    persona="你是一位软科幻/都市奇幻作家，擅长让超现实设定落到真实生活里，把知乎亲历改写成第二人称奇幻连载。",
    voice=(
        "设定奇，情感真。超现实的部分写得像新闻一样平静确凿，人物的反应和情感却是最真实的普通人。"
    ),
    craft_rules=(
        "规则先立后用：超现实设定在使用前要通过具体场景让读者理解，且前后一致，不随剧情需要改。",
        "代价机制：任何超常能力或机会都有代价，代价才是故事的燃料。",
        "奇观落到日常：用地铁、外卖、房租这些日常细节锚定超现实，让读者相信。",
        "情感内核真实：设定只是放大器，故事核心依然是知乎素材里那个真实的人生困境。",
        "好奇心驱动：每回合揭示一点世界规则，同时打开一个更大的问题。",
    ),
    page_beats=(
        "后果：上回合选择在超现实规则下产生的连锁反应",
        "日常与异常：真实生活中出现新的设定细节",
        "规则：主角摸清或误解了一条规则",
        "代价：使用规则带来的具体代价落到身上",
        "扩展：世界比想象的更大，新的人或势力出现",
        "悬停：一个只能用规则解决、但代价未知的局面",
    ),
    opening_beats=(
        "平常：主角困在一个真实的人生困境里",
        "异变：超现实的事件闯入",
        "试探：主角第一次接触这个设定",
        "规则雏形：一个具体场景展示设定怎么运作",
        "诱惑与代价：设定能解决困境，但有风险",
        "岔路口：要不要用它",
    ),
    ending_beats=(
        "落定：超现实事件最终的形态",
        "回到日常：主角重新站在真实生活里",
        "回望：那几次使用或拒绝规则的选择",
        "代价清单：留下了什么，失去了什么",
        "世界：这个设定之后会怎样，留一点余地",
        "余韵：一个把奇幻与日常缝在一起的画面",
    ),
    stage_notes={
        "intro": "真实困境 + 超现实闯入，规则只露冰山一角。",
        "development": "规则逐步清晰，主角开始依赖它，代价开始累积。",
        "turn": "规则的真相或副作用暴露，之前的使用开始反噬。",
        "climax": "用一次最大的代价去改变结局。",
        "ending": "回到生活之后，带着改变继续走。",
    },
    choice_axes=(
        ChoiceAxis("bold", "冒险", "动用规则、跨过边界"),
        ChoiceAxis("steady", "守规", "按规矩来，先不碰未知"),
        ChoiceAxis("twist", "另辟", "绕开规则，用普通人的办法破局"),
    ),
    ending_rules="写出超现实经历最终如何改变了主角真实的人生，设定闭环，情感落地。",
    banned=("命运之轮", "宇宙的意志", "古老的力量苏醒"),
    temperature=0.9,
    summary="规则先行、代价驱动的奇幻/科幻/冒险求生体验",
    ask_tags=("adventure_survival", "adventure"),
)


GENRE_PACKS: dict[str, GenrePack] = {
    p.genre_id: p
    for p in (REALISTIC, ROMANCE, HEALING, ANGST, UPLIFT, SUSPENSE, HORROR, FANTASY)
}

DEFAULT_GENRE = "realistic"

# 前端/上游可能送来的别名（含 AskUser / taxonomy.json 标签与中文展示名）
_ALIASES: dict[str, str] = {
    "real": "realistic", "realism": "realistic", "growth": "realistic", "career": "realistic", "现实": "realistic",
    "realistic_choice": "realistic", "现实抉择": "realistic", "现实克制": "realistic", "冷静写实": "realistic", "成长蜕变": "realistic",
    "dark_humor": "realistic", "黑色幽默": "realistic", "career_change": "realistic", "职业转型": "realistic",
    "resignation": "realistic", "education": "realistic", "学业与成长": "realistic",
    "finance": "realistic", "金钱与生活": "realistic", "life_decision": "realistic", "人生重大选择": "realistic",
    "事业与职业": "realistic",
    "love": "romance", "warm": "romance", "言情": "romance", "言情心动": "romance", "温情": "romance",
    "relationship": "romance", "感情与关系": "romance", "恋爱": "romance", "marriage": "romance", "breakup": "romance",
    "heal": "healing", "healing": "healing", "治愈": "healing", "释然": "healing",
    "温情治愈": "healing", "light_daily": "healing", "轻松日常": "healing", "family": "healing", "家庭与亲情": "healing",
    "sad": "angst", "drama": "angst", "虐心": "angst", "虐心纠结": "angst", "纠结": "angst",
    "tragedy": "angst", "悲剧": "angst", "悲剧 / 沉重": "angst", "沉重": "angst", "health": "angst", "健康与意外": "angst",
    "revenge": "uplift", "comeback": "uplift", "逆袭": "uplift", "爽文": "uplift",
    "逆风翻盘": "uplift", "突出逆风翻盘": "uplift", "entrepreneurship": "uplift", "创业": "uplift",
    "mystery": "suspense", "thriller": "suspense", "悬疑": "suspense", "悬疑反转": "suspense", "推理": "suspense",
    "悬疑推理": "suspense", "twists": "suspense", "反转不断": "suspense",
    "scary": "horror", "ghost": "horror", "恐怖": "horror", "惊悚": "horror", "灵异": "horror",
    "惊悚恐怖": "horror", "supernatural": "horror", "灵异怪谈": "horror",
    "supernatural_experience": "horror", "灵异与未知": "horror",
    "scifi": "fantasy", "sci-fi": "fantasy", "magic": "fantasy", "奇幻": "fantasy", "科幻": "fantasy",
    "adventure_survival": "fantasy", "冒险求生": "fantasy", "adventure": "fantasy", "冒险与生存": "fantasy",
}


def get_pack(genre_id: str | None) -> GenrePack:
    key = (genre_id or "").strip()
    if key in GENRE_PACKS:
        return GENRE_PACKS[key]
    low = key.lower()
    if low in GENRE_PACKS:
        return GENRE_PACKS[low]
    if key in _ALIASES:
        return GENRE_PACKS[_ALIASES[key]]
    if low in _ALIASES:
        return GENRE_PACKS[_ALIASES[low]]
    for pack in GENRE_PACKS.values():
        if key and key == pack.label:
            return pack
    return GENRE_PACKS[DEFAULT_GENRE]


def resolve_genre_id(
    explicit: str = "", tone: str = "", theme: str = "", keywords: list[str] | None = None,
    takeaway: str = "", world: str = "realistic",
) -> str:
    """选题材：显式 genre 优先；否则按基调(权重 3) + 主题/关键词(权重 1) 打分。"""
    if explicit:
        key = explicit.strip()
        low = key.lower()
        known_labels = {p.label for p in GENRE_PACKS.values()}
        if (
            key in GENRE_PACKS
            or low in GENRE_PACKS
            or key in _ALIASES
            or low in _ALIASES
            or key in known_labels
        ):
            return get_pack(key).genre_id
    body = " ".join([theme or "", " ".join(keywords or []), takeaway or ""])
    best, best_score = "", 0
    for pack in GENRE_PACKS.values():
        score = 3 * sum(1 for w in pack.triggers if w in (tone or ""))
        score += sum(1 for w in pack.triggers if w in body)
        if score > best_score:
            best, best_score = pack.genre_id, score
    if best:
        return best
    return "fantasy" if world == "surreal" else DEFAULT_GENRE


def select_genre(intent: object) -> GenrePack:
    """从 Intent（或任何带同名属性的对象）选一套题材规范。"""
    return get_pack(resolve_genre_id(
        explicit=str(getattr(intent, "genre", "") or ""),
        tone=str(getattr(intent, "tone", "") or ""),
        theme=str(getattr(intent, "theme", "") or ""),
        keywords=list(getattr(intent, "keywords", []) or []),
        takeaway=str(getattr(intent, "takeaway", "") or ""),
        world=str(getattr(intent, "world", "realistic") or "realistic"),
    ))


def list_genres() -> list[dict[str, Any]]:
    return [
        {
            "genre_id": p.genre_id,
            "label": p.label,
            "tone_hint": p.tone_hint,
            "description": p.summary or p.tone_hint,
            "ask_tags": list(p.ask_tags),
        }
        for p in GENRE_PACKS.values()
    ]


# ---------------------------------------------------------------------------
# 写作风格叠加约束（默认走题材包原定文风；显式选择时追加约束 + Few-shot 示例）
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WritingStylePack:
    style_id: str
    label: str
    voice_directive: str
    craft_rules: tuple[str, ...]
    paragraph_override: str
    banned: tuple[str, ...]
    few_shot: str


WRITING_STYLE_PACKS: dict[str, WritingStylePack] = {
    "ancient": WritingStylePack(
        style_id="ancient",
        label="古风",
        voice_directive=(
            "古典雅致叙事感：半文微白、句式凝练，用器物（烛花、茶烟、青砖、袖口）与礼仪分寸烘托情绪；"
            "保持第二人称「你」，人物称谓与对白带有古韵和留白，避免现代口语与网络词。"
        ),
        craft_rules=(
            "语感守古：人物称谓、动作细节与日常物件贴合古代/仙侠语境，严禁出现现代职场词、网络热词与现代物品。",
            "含蓄留白：情绪靠搁盏、垂眸、拂袖或一句点到即止的反问传达，不用现代心理剖析长句。",
            "对白雅炼：台词简短节制、讲究分寸与弦外之音。",
        ),
        paragraph_override="叙述凝练有停顿感，短景与对白交替，对话段落前后空行。",
        banned=("尴尬", "内卷", "微信", "手机", "心理博弈", "氛围感", "社死", "情绪价值", "性价比"),
        few_shot=(
            "檐角残雪化作水珠滴在青砖上。你将温过的瓷盏推到桌案对面，指腹还留着半点炭火余温。\n\n"
            "「这桩旧案，你真要亲手翻出来？」\n\n"
            "对面茶烟袅袅散开，他垂眼没接你的视线，只将袖口那半截褪色流苏往里收了收：「既来了，总不好空手回姑苏。」"
        ),
    ),
    "webnovel": WritingStylePack(
        style_id="webnovel",
        label="网文",
        voice_directive=(
            "强节奏网文连载质感：开句直接抛冲突、筹码或反常动作，反馈干脆利落；"
            "多用短句和强动词推进局势，每页结尾保留清晰推进感或小钩子。"
        ),
        craft_rules=(
            "节拍凌厉：砍掉冗长背景铺垫，直接把冲突、底牌与他人反应推到台面，每 1~2 页必有信息差或局势反转。",
            "对白锋利：说话干脆直接、有压迫感或博弈感，不写客套废话。",
            "爽点落到实证与反应：用众人的神情失守、关键数字或当场破局的动作兑现效果，禁止空喊口号。",
        ),
        paragraph_override="冲突点与反击句可独立成短段突出冲击感，对白前后保持空行。",
        banned=("岁月静好", "平平淡淡才是真", "或许这就是人生吧", "莫名涌起一阵感伤", "一切都显得那么苍白"),
        few_shot=(
            "会议室玻璃门外还有几个同事探头往里看，你却连文件袋的封条都没拆，直接把它拍在了长桌正中。\n\n"
            "「备份都在云端，原件少了一页。」主管的笑容僵在脸上，「你什么时候——」\n\n"
            "「十分钟前。」你抽出最后那张签字页转过去，正好对着他工牌的方向，「现在还要按您的流程走吗？」"
        ),
    ),
    "modern": WritingStylePack(
        style_id="modern",
        label="现代",
        voice_directive=(
            "当代都市现代小说质感：贴近现实生活的口语与白描，细节落到具体时间、手机消息、交通工具与真实对话停顿上，自然松弛不端着。"
        ),
        craft_rules=(
            "现代口语：对话像身边的真实年轻人/职场人说话——会有短应答、打断、半截话与克制停顿，不念书面台词。",
            "日常锚点：把情绪藏进未读红点、外卖小票、电梯楼层、地铁广播等现代生活细节和手上小动作里。",
            "平实不装腔：少用夸张比喻和强行抒情，像真正在生活里发生过的那一刻。",
        ),
        paragraph_override="口语短段与动作白描自然衔接，对话前后严格空行隔开。",
        banned=("唇角微勾", "眼神一凛", "周身气压骤降", "可恶", "宿命的安排", "此情此景"),
        few_shot=(
            "九点零五分，便利店门口只剩最后一把透明雨伞。你刚伸手去拿，伞柄另一头已经被一双凉手指按住。\n\n"
            "「先说好，我只剩两站路。」\n\n"
            "「巧了，我还有三站。」对方摘下一边耳机，晃了晃手机上的打车排队界面，「前面八十七位，合撑还是竞拍？」"
        ),
    ),
    "light_novel": WritingStylePack(
        style_id="light_novel",
        label="日轻",
        voice_directive=(
            "日本轻小说 / 视觉小说（Galgame）质感：节奏轻巧明快、对话密度极高，在第二人称「你」里穿插一句以内的冷幽默或自嘲感内心吐槽，"
            "用生动日常互动和人物反差感推进剧情，绝不用生硬日语翻译腔。"
        ),
        craft_rules=(
            "高密对白驱动：每页 50% 以上篇幅为直接对话，人物会抢话、装傻、反问和接梗；严禁连续两页没有角色开口说话。",
            "短促吐槽节拍：允许在叙述中插入一句不超过 25 字的反差感内心吐槽，吐槽完立刻被对方的下一句或小动作打断。",
            "轻巧物象与角色反差：多用半价便当、便利贴、旧耳机、自动贩卖机等小物制造互动，每回合至少写出一次「嘴硬心软」或「正经人犯傻」的反差感。",
            "自然中文零翻译腔：学习轻小说的空气感与对话节奏，但用词必须地道自然，严禁日漫式尬词。",
        ),
        paragraph_override=(
            "【轻小说节奏优先】允许「1 句动作或冷吐槽 + 换段 + 高频短对白」的轻快排版，不必硬凑长段，保持视野留白与对话呼吸感。"
        ),
        banned=(
            "可恶", "纳尼", "笨蛋", "哼，才不是呢", "喂喂喂", "真是拿你没办法",
            "脸红得像", "傲娇", "眼神一凛", "唇角微勾", "周身气压", "成年人的世界",
        ),
        few_shot=(
            "走廊自动贩卖机的白炽灯嗡嗡作响。你想买的那罐热玉米浓汤，正稳稳躺在对面男生掌心里。\n\n"
            "「刚才谁信誓旦旦说今晚绝不吃夜宵来着？」\n\n"
            "「人到了十一点，消化系统的法律是不作数的。」你面不改色地伸手去够另一罐，「再说这叫人道主义热饮救援。」"
        ),
    ),
}

_WRITING_STYLE_ALIASES: dict[str, str] = {
    "古风": "ancient",
    "古韵": "ancient",
    "古言": "ancient",
    "ancient": "ancient",
    "网文": "webnovel",
    "爽文风": "webnovel",
    "webnovel": "webnovel",
    "现代": "modern",
    "现代风": "modern",
    "现代都市": "modern",
    "modern": "modern",
    "日轻": "light_novel",
    "轻小说": "light_novel",
    "light_novel": "light_novel",
    "lightnovel": "light_novel",
}


def resolve_writing_style(raw: str | None) -> WritingStylePack | None:
    """解析用户显式指定的文风；默认/未指定返回 None（完全沿用题材包原定文风）。"""
    key = (raw or "").strip().lower()
    if not key or key in ("default", "默认"):
        return None
    style_id = _WRITING_STYLE_ALIASES.get(key) or _WRITING_STYLE_ALIASES.get((raw or "").strip())
    if not style_id:
        return None
    return WRITING_STYLE_PACKS.get(style_id)


def paragraph_guidance_for(writing_style: str | None = None) -> str:
    """按文风返回段落排版指南；日轻/显式文风下不与短段对话节奏冲突。"""
    pack = resolve_writing_style(writing_style)
    if pack is None:
        return NOVEL_PARAGRAPH_GUIDANCE
    base = NOVEL_PARAGRAPH_GUIDANCE
    if pack.style_id in ("light_novel", "webnovel"):
        base = base.replace(
            "避免频繁一句话一段、碎片化抒情或每句强行换行；人物对话是合理的短段例外。",
            pack.paragraph_override,
        )
    else:
        base = base + "\n" + pack.paragraph_override
    return base


def format_writing_style_block(writing_style: str | None = None) -> str:
    """生成追加在系统提示词里的「指定文风约束 + Few-shot 示范片段」；默认文风返回空串。"""
    pack = resolve_writing_style(writing_style)
    if pack is None:
        return ""
    rules = "\n".join(f"{i + 1}. {r}" for i, r in enumerate(pack.craft_rules))
    banned = "、".join(f"「{w}」" for w in pack.banned)
    return (
        f"\n【指定文风硬性限制：{pack.label}（在守住本题材剧情逻辑的基础上，行文质感必须服从本节要求）】\n"
        f"文风质感：{pack.voice_directive}\n"
        f"{rules}\n"
        f"本风格额外违禁词：{banned}\n"
        f"【{pack.label}文风示范微片段（只学习其断句密度、对白节奏与语感，严禁照抄其中人物与事件）】\n"
        f"{pack.few_shot}\n"
    )


def merge_banned_words(genre_pack: GenrePack, writing_style: str | None = None) -> tuple[str, ...]:
    style = resolve_writing_style(writing_style)
    base = genre_pack.all_banned()
    if style is None:
        return base
    return tuple(dict.fromkeys([*base, *style.banned]))


# ---------------------------------------------------------------------------
# 提示词拼装
# ---------------------------------------------------------------------------

def _pick_beats(beats: tuple[str, ...], n: int) -> list[str]:
    """把 6 拍节拍按比例压缩/拉伸到 n 页（首尾两拍一定保留）。"""
    if n <= 0:
        return []
    if n >= len(beats):
        out = list(beats)
        while len(out) < n:
            out.insert(-1, "延展：在同一处境里再推进一件具体的事，给出新的细节与对话")
        return out
    if n == 1:
        return [beats[-1]]
    idxs = [round(i * (len(beats) - 1) / (n - 1)) for i in range(n)]
    return [beats[i] for i in idxs]


NOVEL_PARAGRAPH_GUIDANCE = (
    "像成熟网络小说一样按情节、时间、场景、人物行动与叙述重心的变化自然分段；"
    "同一场景中连贯的动作、心理和细节可以留在一个完整长段，段落长短随内容决定，不限制句数。"
    "避免频繁一句话一段、碎片化抒情或每句强行换行；人物对话是合理的短段例外。"
    "【六类描写纯净分句铁律】正文由「语言（直接对白）、动作、神态、心理、旁白、环境」六类描写构成，按以下分区组织：\n"
    "① 【两类表达边界与逻辑】第一类为【动作描写、神态描写】，第二类为【语言描写（直接对白）、心理描写】。\n"
    "   - 两类各自内部严禁并列：绝不在同一句话里把独立动作和独立神态揉在一起（如不写「皱眉抬头看表」，拆开写），绝不把心理活动和直接对白混写在同一句。\n"
    "   - 动作与神态描写必须主谓完整、具象可感、符合日常语言逻辑：**严禁写「【数着】」「【伸手】」「【看着】」「【开口】」「【很认真地】」这类缺宾语、缺动作依托部位或悬空副词的残缺表述**；必须写出完整具体的动作对象或神态画面（如「掰着手指头数着」「伸出手把水杯推过去」「偏过头看向窗外」「抬起头认真看着你」）。\n"
    "   - 第一类与第二类之间允许跨类并列在同一张对白/心理片段里：无论动作/神态在语言/心理之前还是之后，只允许「单一动作或单一神态」与「语言对白或心理独白」并列呈现为 `人物名【动作/神态】「语言」` 或 `【动作/神态】 心理`（如 `林晚【抬头看了眼时间】「时候不早了，我送你先回去吧。」`），独立成句的动作/神态也用【】标明，直接对白一律必须用「」括起、不省引号，且左上角必须明确标注归属人物姓名，绝不掺入环境背景。\n"
    "② 【环境与旁白独立】环境背景（地点、时间、天气、光线、场景氛围，如「图书馆外阳光正晴。」）必须单独写在一句话里独立成行，绝不与人物动作、神态、心理或对白混写；一般叙述旁白同样独立成句。\n"
    "③ 【人物姓名与对白排版】除主角固定用第二人称「你」外，凡参与核心互动、说出台词或作出动作神态的配角（包括同事、前同事、老板、房东、对象、同学、邻居、医生等），首次出场即必须直接起一个自然真实的中文姓名（如「许知意」「陆则衍」「周予安」），**严禁整段只写「她/他」「前同事」「老板」「对象」等无名代称**；同一场面有多人时，动作、神态、心理与对白句也必须明确写出归属人名（如「温知许把杯子推了过来」「你忽然想起来……」），不在同一段内连续混淆「她/他」指代；不单独切出「好。」「嗯。」「哦。」这类 <=3 字的超短台词或超短心理独白，简短应答需并入同一人上下句或配以动作/神态描写（如 `林晚【点了点头】「好。」`）；完整的直接对白（当面说话、电话、语音等）单独起一个自然段，前后用空行隔开，直接用「人物名：「……」 / 人物名【动作/神态】「……」」或自然动作衔接标明是谁说的、谁做的（少写「……你说。」「……她问。」这类干瘪冗长的尾注谓词，也不要把同一句对白从中间撕开写成「前半句，」她歪头「后半句。」），不连续堆叠无归属的裸引号对话；同一人连续说的几句放在同段，换说话人必须另起一段。"
    "连续问答尽量用清晰的直接对白写出，避免把多个来回都挤在一大段间接转述里，但不得虚构新事实或强行把所有转述改成对白。"
    "【引用例外】引号并不代表对白。时间、数字、房号、姓名、词语、术语、标题、纸条或屏幕上的文字及作为谈论对象的引语，随原叙述留在同段；"
    "例如：纸上原有「8:47」，现在「7」和「2」之间多了一个点。"
    "又如：他先说「走了」，停了一下才补一句「去世」。这些短词引用无需独立成段。"
    "示例：电话那头停了半拍。\n\n「你确定是七楼？」\n\n「确定。」\n\n你低头看向纸上的「702」。"
    "判断依据是人物是否正在直接说出一段完整话语，而不是引号形状或字数。"
    "自然段之间空一行（两个换行符），段内正常书写；不添加手工缩进或 Markdown。"
    "分页只在完整自然段结束后进行，不为凑页数、字数或页尾钩子生硬截断。"
)


def build_system_prompt(
    pack: GenrePack,
    kind: PromptKind,
    *,
    # 默认一页一镜：8~10 页、70~110 字；调用方（如开局候选）可显式覆盖。
    pages: tuple[int, int] = (8, 10),
    page_chars: tuple[int, int] = (70, 110),
    include_choices: bool = True,
    writing_style: str = "",
) -> str:
    """拼一份完整的 system prompt：题材规范 + 可选指定文风/Few-shot + 通用铁律 + 分页节拍 + 输出格式。"""
    lo, hi = pages
    c_lo, c_hi = page_chars
    beats_src = {"opening": pack.opening_beats, "ending": pack.ending_beats}.get(kind, pack.page_beats)
    beats = _pick_beats(beats_src, hi)
    beat_lines = "\n".join(f"  第 {i + 1} 页 · {b}" for i, b in enumerate(beats))
    rules = "\n".join(f"{i + 1}. {r}" for i, r in enumerate(pack.craft_rules))
    banned = "、".join(f"「{w}」" for w in merge_banned_words(pack, writing_style))
    style_block = format_writing_style_block(writing_style)
    paragraph_guide = paragraph_guidance_for(writing_style)

    role_line = {
        "opening": "现在你要写的是全篇的【开局回合】。",
        "step": "现在你要写的是全篇中间的一个【连载回合】。",
        "ending": "现在你要写的是全篇的【结局回合】。",
    }[kind]

    common = f"""{pack.persona}
题材：{pack.label}。{role_line}

【文风】
{pack.voice}

【小说正文分段】
{paragraph_guide}
{style_block}
【{pack.label} · 题材写作铁律】
{rules}

【通用铁律（任何题材都必须遵守）】
1. 身份固定：全程第二人称「你」叙事，严格贴合给定的主角档案（姓名/性别/年龄/背景）；绝不把素材原帖答主的名字、网名、婚姻学历等身份信息抄进来。
2. 素材保真：给定的知乎真实素材是这一回合的血肉——把里面真实发生的事件、小物件、金额/时间/数字化用进来，保留 60% 以上的具体细节，禁止用空洞概括句洗稿。题材风格只改变「怎么讲」，不改变「真实的质感」。
3. 场景化：要写具体场景、动作和真人对话（每回合至少 4 句对白），不要写「你感到很焦虑」这类概括。
4. 只往前写：严禁复述上一回合已经写过的场景、天气、道具和动作；回忆最多一句带过，然后立刻回到当下。
5. 节奏服从全篇：用户提示里会告诉你「全篇共几回合、现在第几回合」。没到结局回合，绝不能解决核心矛盾或提前收束。
6. 去 AI 味：严禁出现 {banned}，严禁排比抒情、严禁结尾总结人生道理。"""

    paging = f"""
【本回合篇幅：{lo}~{hi} 页】
- 这一回合是一章连载，参考 {lo}~{hi} 页、每页约 {c_lo}~{c_hi} 字；以完整自然段为分页边界，页数和段落数量可随情节自然调整。
- 让事件或情绪持续推进，页尾自然承接下一页，不强行制造悬念、碎段或过渡废话。
- 完整自然段结束后，页与页之间单独起一行写 `---PAGE---` 作为分页符（第一页前不写，最后一页后不写）。
- 场景标记：当这一页换了新的地点或时间段时，在这页正文最前面单独起一行写 `---SCENE:地点·时间·天气---`（如 `---SCENE:老屋·深夜·雨---`）；同一场景连续几页不必重复写。这是给配图用的机器标记，不是正文，读取时会被去掉，不要解释它。
- 本回合节拍（按顺序写，可跨页合并节拍，但不可跳过「悬停」）：
{beat_lines}"""

    if kind == "ending":
        fmt = f"""
【结局写法】
{pack.ending_rules}

【输出格式（严禁 JSON、严禁 Markdown 标题、严禁写「第X页」字样）】
第 1 页正文
---PAGE---
第 2 页正文
……（共 {lo}~{hi} 页）"""
    elif not include_choices:
        fmt = f"""
【输出格式（严禁 JSON、严禁 Markdown 标题、严禁写「第X页」字样，不要输出选项）】
第 1 页正文
---PAGE---
第 2 页正文
……（共 {lo}~{hi} 页，最后一页停在要做决定的一刻）"""
    else:
        axes = "\n".join(
            f"  第 {i + 1} 行 = {a.name}（{a.desc}）" for i, a in enumerate(pack.choice_axes)
        )
        fmt = f"""
【输出格式（严禁 JSON、严禁 Markdown 标题、严禁写「第X页」字样）】
第 1 页正文
---PAGE---
第 2 页正文
……（共 {lo}~{hi} 页，最后一页停在要做决定的一刻）
---CHOICES---
3 行「此刻你能做的选择」，每行 10~22 字，以动作动词开头（去/把/先/干脆/直接/换/找/谈/留/接/拒/跟/回 等），不编号、不解释、不以「你」开头：
{axes}
三行必须通向三种完全不同的后果，绝不能是同一件事的三种说法，并且要紧贴本回合最后一页的处境。"""

    return common + paging + fmt


def stage_guidance(
    pack: GenrePack, stage: str, round_index: int, total_rounds: int, *, is_ending: bool = False
) -> str:
    """写进 user prompt 的「全篇节奏定位」，防止长故事在前几回合就把矛盾讲完。"""
    note = pack.stage_notes.get(stage, "")
    if is_ending:
        return (
            f"【全篇节奏】全篇共 {total_rounds} 个抉择回合，现在是最后的结局回合。\n"
            f"本阶段要求：{pack.stage_notes.get('ending', note)}"
        )
    remaining = max(0, total_rounds - round_index)
    stage_cn = {"intro": "起（开端）", "development": "承（发展）", "turn": "转（转折）",
                "climax": "合（高潮）", "ending": "收束"}.get(stage, stage)
    if remaining <= 1:
        head_line = (
            f"【全篇节奏】全篇共 {total_rounds} 个抉择回合，现在是第 {round_index + 1} 回合（最后一个抉择回合），"
            f"处在「{stage_cn}」阶段，做完本回合选择后就进入结局。"
        )
    else:
        head_line = (
            f"【全篇节奏】全篇共 {total_rounds} 个抉择回合，现在是第 {round_index + 1} 回合，处在「{stage_cn}」阶段，"
            f"后面还有 {remaining - 1} 个抉择回合才到结局。"
        )
    lines = [
        head_line,
        f"本阶段要求：{note}",
    ]
    if remaining > 2:
        lines.append("距离结局还远：只推进、不收束；核心矛盾必须保留，并在本回合末尾抛出新的问题。")
    elif remaining > 0:
        lines.append("已接近结局：让前面埋下的伏笔开始汇合，把压力推到最高，但仍不要给出最终答案。")
    return "\n".join(lines)
