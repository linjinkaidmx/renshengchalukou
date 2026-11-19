# 人生岔路口 Skill｜三份规范符合性矩阵

核对日期：2026-11-19
实际运行入口：CodeWorkspace/story-weaver-frontend/cnb-repo/skills/story-weaver
当前 Git 分支：feature/ai-agent-runtime

## 对照文件与版本说明

1. B6_人生岔路口_产品设计与开发规范_V2.1_动态问答版.md
2. 人生岔路口_三张表_用户信息采集_人物基准事实_状态演化设计.md
3. 人生岔路口_引导问答与故事链Skill设计规范_V4.2_三表约束选帖版.md

第 1 份文件名标注 V2.1，但正文标题写的是 V2.0。本次按文件实际正文核对，没有修改原始规范。

## 一、B6 产品设计规范

| 要求 | 当前实现 | 状态 |
|---|---|---|
| 用户自然语言描述故事愿望 | /guide 聊天式输入 | PASS |
| AI 动态判断是否追问 | 使用三表、信息充分度和最高价值问题候选判断 | PASS |
| 每轮最多一个问题 | Agent 校验问题文本只含一个问号 | PASS |
| 不设固定题数和固定问卷顺序 | 无固定问题数组或追问次数上限 | PASS |
| 避免重复提问 | question_log + target_information 过滤已问目标 | PASS |
| 每轮记录信息增益 | new_fields_per_turn、turn_count、user_effort_chars | PASS |
| 记录问题数和硬约束捕获率 | question_count、hard_constraint_capture_rate | PASS |
| Intent 输出 | build_intent 输出 story_wish、topic、scenario、decision_point、conflict、desired_story_type、must_have、avoid、time_budget、question_count、confidence | PASS |
| SearchPlan 输出 | 包含 stage_goal、story_direction、query_strategy、filters、hard_constraints、soft_preferences、target_material_count | PASS |
| 搜索反馈后可以继续追问 | 检索反馈交给模型，可返回一个 ask_user；前端保留对话状态 | PASS |
| 素材进入故事分支引擎 | 输出素材库；正式故事继续使用 approved catalog 和既有分支树流程 | PASS，沿用既有应用链路 |

## 二、三张表设计规范

| 要求 | 当前实现 | 状态 |
|---|---|---|
| 表一记录体验偏好，不建立现实身份档案 | 不要求真实姓名、现实身份或医疗档案 | PASS |
| 表一包含主题、故事类型、处境、决策、冲突、事件、方向、必选/禁忌、语气、场景、人物限制、时间预算 | 已扩展 canonical Table 1 字段 | PASS |
| field_meta 记录来源、强弱、原文、置信度、搜索影响和确认状态 | validate_three_tables 保留并规范化 | PASS |
| 表二按作者隔离稳定人物事实 | author_id / subject_id 归属检查 | PASS |
| 支持 source_subject_id | 与 subject_id 兼容 | PASS |
| source_explicit 硬事实具有 source_post_id 和 evidence | 原文证据门禁 | PASS |
| 表三记录 before/after、event_id、time、cause、source_post_id、evidence | 状态转移结构与校验 | PASS |
| causality_ledger 记录事件因果和前后依赖 | 保留 | PASS |
| 不同作者经历不能拼成同一人物经历 | 作者隔离与跨作者连续性规则 | PASS |
| 帖子拆成事件片段后逐片段三表筛选 | 按 event_fragments 逐条判断 | PASS |
| 只在合格池加权不放回抽样 | 保留原有抽样函数 | PASS |

## 三、V4.2 Skill 设计规范

| 要求 | 当前实现 | 状态 |
|---|---|---|
| validate_three_tables | Agent 工具链已启用 | PASS |
| build_search_plan | Agent 工具链已启用，初始 Query 1—3 条 | PASS |
| search_zhihu_by_plan | 官方知乎 CLI 母问题发现、扩展和搜索 | PASS（代码链路，未做真实线上搜索） |
| check_candidate_consistency | Agent 工具链已启用 | PASS |
| 母问题发现 | question recommend，保留真实 question_id/title/url | PASS（Mock 测试） |
| 多 Query 扩展与去重 | 初始 1—3 条，扩展后最多 8 条 | PASS（Mock 测试） |
| 母问题发现失败降级 | 保留真实错误，使用初始 Query 并标记 degraded | PASS（含超时测试） |
| 标题/摘要初筛 | summary_only 执行 title/summary screen | PASS |
| 摘要不能作为完整正文 | summary_only 不抽取硬事实、状态或事件片段 | PASS |
| 部分正文 | partial 只保留临时正文与可定位证据，不进合格池 | PASS |
| 正文不可用 | unavailable 独立记录，不进合格池 | PASS |
| 完整正文后再抽取 | full_text_status=full 才执行正文级抽取 | PASS |
| 质量指标 | material_library.quality_metrics | PASS |
| AI Provider / API Key 接入 | 支持火山方舟及其他 OpenAI 兼容 Provider，知乎直答保留为可选 Provider；密钥由后端环境变量读取 | PASS |

## 四、尚未满足的外部条件

### 1. 任意知乎回答的完整正文读取

本机官方知乎 CLI 0.6.3：
- 支持 question recommend、search zhihu、question answers。
- question answers 明确返回 Summary；搜索 ContentText 也是摘要。
- me content 只读取当前 Access Secret 所属账号的内容详情。
- 没有通用的任意作者回答全文读取命令。

Skill 已处理四种正文状态：summary_only、partial、full、unavailable。但尚未接入稳定的任意回答全文提供方。后端已支持外部通过 candidate_posts 提交完整正文；在此之前，候选会停留在待补全文或不可用队列。

### 2. 真实线上检索联调

自动化测试用 Mock subprocess 验证 CLI 参数、母问题解析、扩展、去重、超时降级和全文门禁。本轮没有执行真实知乎搜索，部署环境仍需确认 CLI 登录和额度。

## 五、自动化验证

- Story Weaver Skill：82 passed
- 后端 Agent / API / Skill：36 passed
- 前端：14 passed
- 前端生产构建：通过
- 本轮关键 Python 文件编译检查：4 个文件通过
- manifest JSON：有效，版本 4.2.0

## 结论

此前的一次性问答和不执行 Skill 搜索的实现不符合三份规范。本轮已恢复动态问答、Intent/SearchPlan、官方 CLI 母问题检索、多 Query 搜索、多轮前端交互、三表事件片段筛选，以及四种正文状态门禁。

目前仍无法由 Skill 自身补齐的关键外部条件是任意知乎回答全文读取。官方 CLI 只提供摘要，需接入可稳定读取完整回答正文的提供方；在此之前，Skill 会严格停在待补全文或不可用状态。
