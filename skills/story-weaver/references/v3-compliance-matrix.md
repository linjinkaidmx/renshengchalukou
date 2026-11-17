# V3 原文逐项对照矩阵

- 规范原件：D:\competition\知乎黑客松S3\人生岔路口_引导问答与故事链Skill设计规范_V3.md
- 原件大小：20,485 bytes
- 行数：354
- SHA-256：8936e695a444afc78eaa61bc7e2972bb7d7641202607060b0938a4f2c487ac5c
- 执行口径：V3 是当前引导问答和 Story Weaver Skill 的唯一执行口径。

## 逐项映射

| V3 原文 | 要求 | Story Weaver 实现位置 | 验证方式 |
|---|---|---|---|
| L1-L8 | V3 唯一执行口径；不建立玩家现实档案；关闭自由输入 | SKILL.md、references/v3-execution-rules.md | Intent 拒绝自由文本测试 |
| L12-L36 | Q1 主题动态标签、1-2选、完全随机、不展示帖子列表、素材不足不展示主题 | scripts/story_weaver.py:build_cards、templates/taxonomy.json | 空素材池不展示主题；仅有足够可玩开场才展示 |
| L38-L54 | 三档时长、决策次数、10-15分钟默认推荐、深度存档恢复 | DURATION、build_cards、BranchTree.target_decisions、resume | Intent 时长映射测试；resume 测试 |
| L56-L82 | Q3 类型标签动态生成、主次类型、不限；灵异作者自述标注，不作客观事实；V1 不混入AI虚构 | taxonomy.json、build_cards、prompts.md、source-provenance-and-authorization.md | 软偏好测试；无虚构桥接规则 |
| L84-L118 | Q4 性别、人物和事件包含/排除标签；默认不限、整题可跳过；禁止自由输入 | build_cards、build_intent_from_answers、intent-cards.json | 第四题跳过测试；卡片类型与输入开关测试 |
| L123-L134 | 删除现实处境、故事基调、体验后收获、个人档案等问题 | SKILL.md、prompts.md | 固定四题卡片断言；未知字段/自由文本拒绝 |
| L138-L164 | Intent 结构、硬条件与软偏好优先级、素材不足时先放宽软偏好 | validate_intent、fragment_matches_intent、fragment_preference_score | 次主题/类型软偏好测试；排除条件检查 |
| L168-L184 | ask_intent、search_opening、confirm_opening、search_posts、事实提取、片段拆分、Story Bible、分支树、保存、结局来源 | SKILL.md、story_weaver.py、templates/、prompts.md | opening-action、demo-route、resume、playthrough-report |
| L188-L218 | 作者与主角分离；Story Bible 全局事实；来源类型区分 user_selected/source_explicit/model_inference/unknown | check_candidate_consistency、update_bible、Story Bible 模板 | 身份隔离、模型推断阻断、UNKNOWN 测试 |
| L221-L260 | 性别、家庭、时间、教育、职业、资源、健康、性格的五态冲突判定 | compare_facts、check_candidate_consistency、consistency-rules.md | 家庭、性别、教育、职业、资源、健康、性格测试 |
| L265-L280 | 节点字段、2-3选项、不同后续、单选可多素材、未选分支保留、选择后更新状态、无素材不编结局 | build_branch_tree、choose_branch、state_before/state_delta/state_after | 真实子节点、完整路线、未选分支、多周目测试 |
| L286-L308 | API 关闭自由输入；Intent/Choice 改造；分支树字段；V3 时长与旧 B6 差异 | references/api-compatibility.md | 仅形成增量建议；未改原 API 文件和数据库 |
| L330-L354 | V3 验收清单与最终统一口径 | 本 Skill 全部模块 | 48 项 unittest + 合成路线演示 |

## 逐项核对结论

1. 四题卡片：四张卡始终展示；前三题必答；第四题默认不限且可整题跳过。卡片类型只使用 single / multiple，全部 allow_custom_input=false。
2. 默认时长：10—15 分钟作为默认推荐；映射 4—5 次关键决策。深度档映射 6—8 次，并可保存、恢复。
3. 主题和类型：第一主题是硬筛选；第二主题和故事类型作为软偏好排序。用户的排除标签是硬条件；必选人物/事件必须在最终路线中得到覆盖。
4. 开场素材门槛：正式素材必须通过完整原文、知乎来源核验、作者授权凭据、内容审核记录、隐私审核记录、发布状态、未撤回和证据锚点。开场还必须至少有两个不同的合格后续行动。
5. 作者与主角：原帖作者事实与主角事实分开保存；主角事实必须关联原帖事实 ID。原帖作者性别不自动写入主角。
6. 事实来源：user_selected、source_explicit、model_inference、unknown 分开处理。模型推断阻断；未知不推断。
7. 一致性：每个候选与完整 Story Bible 比较，保留 HARD_CONFLICT、VALID_TRANSITION、CONTEXTUAL_DIFFERENCE、NEEDS_REVIEW、UNKNOWN 五态。
8. 分支树：每个可见选择都有不同且合格的后续素材；每个节点 2—3 个按钮；未选分支保留；存档可恢复；结算报告只汇总当前周目实际走过的来源。
9. V1 真实素材链：不把 AI 虚构情节混入知乎真实经历素材链。灵异内容作为作者自述处理，不写成已被客观证实的超自然事实。
10. API：现有 v4.1 契约差异只写入兼容报告，没有直接修改 api-spec、business-flow 或数据库。V3 指定 AskCard 仅 single/multiple；第四题用 multiple 卡片分区，不新增 composite 类型。

## 仍需真实素材阶段完成的工作

- 首批 20 篇 / 26 个片段仍待授权、待审核，不能正式开局。
- 知乎 CLI 0.6.3 的搜索结果是摘要；完整原文读取需要浏览器页面读取能力。搜索摘要不会被当成原文。
- 只有在真实素材完成授权、审核、隐私审查和发布后，正式素材库才会出现可玩主题。
