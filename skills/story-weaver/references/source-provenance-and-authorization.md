# 来源、作者身份、事实证据与授权门禁

## 1. 作者与主角是两个实体

- source_author：知乎原帖作者，记录作者名、作者 ID（如有）、作者性别（如原文或公开资料明确）和原帖身份。
- protagonist：本局唯一游戏主角，使用第一人称。
- 不得把答主 A 的性别、年龄、家庭、学校、职业、收入、健康状态，自动写到答主 B 的经历上。
- 不得把任何答主直接认定为游戏主角。
- 不得把原帖作者的身份事实直接写入 StoryBible.protagonist_anchor。

## 2. 原帖事实与主角适配事实

每个事件保留两层：
1. source_facts：原帖作者在原文中明确陈述的事实，事实主体为 source_author。
2. protagonist_facts：为本局叙事适配后，允许成为游戏主角路线事实的内容。每条必须有 origin_source_fact_id，并解释为什么可以迁移到本局主角。

只迁移事件结构和可迁移行动，不迁移答主身份。身份敏感事件（如怀孕、性别歧视、特定家庭关系、特定健康条件）必须满足对应的主角约束，否则淘汰或等待人工处理。若作者性别与事件无关，可在不改变事件事实的前提下中性化叙述；若事件依赖性别，则必须与用户已选偏好匹配，未指定时不得替主角固定性别。灵异内容按作者自述保存，不表述为已被客观证实。

## 3. 证据位置

evidence_anchor 至少包含：
- 原文段落序号；
- 字符起止位置或稳定段落 ID；
- 对应原文事实 ID；
- 原文版本哈希或摘录哈希；
- 原帖 URL。

每条事实要能反查到原文。没有证据锚点的事实不得进入 Story Bible。事实来源类型区分 user_selected、source_explicit、model_inference、unknown；model_inference 不作为确定事实，unknown 不推断。

## 4. 可玩素材的四道门

正式可玩必须同时满足：
- source_verified=true；
- full_text_status=full；
- author_permission_status=granted；
- human_review_status=approved；
- privacy_review_status=approved；
- publish_status=published；
- withdrawn=false；
- 事件片段本身 human_review_status=approved 且 publish_status=published。

任一缺失都不是正式可玩素材。授权必须有 authorization_evidence_ref；人工审核与隐私审核必须分别有 review record ID。不能把「搜索到」「能打开」「作者名可见」当作授权。

测试模式只接受 source_type=synthetic_test 且 test_only=true 的合成数据；测试数据不得导入生产素材库。

## 5. 改编记录

每个片段的 adaptation 必须记录：
- what_was_preserved：保留的真实事件与因果；
- what_changed：去标识化、叙述视角转换等改编；
- author_identity_transferred=false；
- invented_facts=[]；
- 若某段是纯虚构过渡，必须单独标为 fictional_bridge，不能伪装成知乎真实经历。

## 6. 当前素材状态

首批 20 篇故事、26 个事件片段待授权、待人工审核。全部先留在待处理区，不能被 source-gate --mode production 判定为可玩。
