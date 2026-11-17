---
name: story-weaver
description: Build and run first-person interactive life-story branches from verified, fully read, authorized and reviewed Zhihu experiences. Use when starting, continuing, branching, replaying, or maintaining a Story Weaver session or its source-material library. Always enforce the four fixed preset questions, global Story Bible consistency, source provenance, and no-free-text choices.
---

# Story Weaver

Story Weaver 是《人生岔路口》的叙事编织 Skill。它把已核验、已授权、已审核的知乎亲历事件片段编成一条连续的第一人称互动故事。LLM 负责理解、事实提取和叙事编排；本 Skill 的 Python 脚本负责 Intent 校验、素材门禁、故事性信号、一致性比较、分支树和多周目状态。

## 必须先读

每次首次进入本 Skill，先读：
1. references/v3-execution-rules.md
2. references/retrieval-pipeline.md
3. references/source-provenance-and-authorization.md
4. references/consistency-rules.md
5. references/data-models.md
6. references/prompts.md
7. references/api-compatibility.md

V3 是当前产品执行规范。更早的设计、旧 API 字段或改进建议与 V3 不一致时，以 V3 为准。

## 不可突破的规则

1. **入口固定四题**：主题、时长、故事类型、人物 / 事件限定。全部是预设按钮或标签。
2. **禁止自由输入**：所有卡片 allow_custom_input=false；不询问用户当前处境、故事基调、体验后想带走什么；不开放自定义剧情行动。
3. **素材决定可玩选项**：主题、类型和限定标签只从已授权、已审核、已发布的素材动态生成。没有合格开场时不开始游戏。
4. **完整原文优先**：搜索摘要不是原文。没有读取完整帖子正文，不提取事实、不生成真实剧情。
5. **来源门禁**：正式可玩必须同时通过来源核验、完整原文、作者授权、人工审核、隐私审核、发布状态和未撤回检查。
6. **一个主角**：全局唯一第一人称主角。知乎作者只是素材来源，不是游戏主角。不能把作者 A 的身份接到作者 B 的故事上。
7. **全局一致性**：每个新片段与完整 Story Bible 比较，不只比较上一帖。HARD_CONFLICT 和 NEEDS_REVIEW 阻止进入分支。
8. **每个选项有真实后续**：节点提供 2—3 个预设行动，每个选项都必须映射到至少一个合格后续片段。素材不足就减少选项或停止生成，不得编造。
9. **保留未选分支**：不删除其他分支；新周目复用已生成节点。
10. **不伪造来源**：每段真实剧情必须有知乎 URL、证据位置、原帖事实 ID 和改编记录。V1 不把 AI 虚构情节混入真实经历素材链。

## 运行环境

- Python 标准库即可；项目工作区 Python 3.12。
- 知乎 CLI：团队成员需单独安装 zhihu-cli（最低要求 0.6.1），优先通过 PATH 查找，也可用 ZHIHU_CLI_PATH 指定。原开发机的安装路径为 D:\Tools\ZhihuCLI\current\zhihu-cli.exe（0.6.3），不作为团队成员的固定路径。
- 可用 ZHIHU_CLI_PATH 环境变量覆盖 CLI 路径。
- CLI 搜索命令返回原始响应，其中 ContentText 是摘要；CLI 不提供完整回答正文。必须另用可用浏览器读取器打开原帖。
- 不将 Access Secret 写入 Skill、项目源码、测试夹具或日志。

## 工作流程

### A. 先确认正式素材池

读取 data/approved_catalog.json，运行：

    python scripts/story_weaver.py cards --catalog data/approved_catalog.json

只有返回 playable_opening_available=true，才展示可选主题并进入四题。若为 false，停止开局，说明当前没有满足条件的可玩素材。不要把待授权素材或合成测试素材当作替代品。

截至 2026-11-16，首批 20 篇素材和 26 个事件片段仍待授权、待审核；它们未被导入正式可玩池。data/approved_catalog.json 初始为空。

### B. 收集四题 Intent

按顺序展示四张卡：
1. 想经历什么样的故事？（主题）
2. 想玩多长时间？（3—4、10—15、20—30 分钟）
3. 想体验哪种故事类型？（逆风翻盘、悬疑、灵异、治愈等，以已发布素材为准）
4. 故事限定人物？事件？（性别偏好、希望出现 / 排除的人物关系和事件）

第四题默认全部不限，可以整题跳过；跳过后性别偏好为 no_preference，人物/事件 include/exclude 数组为空。性别是素材筛选偏好，不代表玩家身份。卡片类型只用 single / multiple；10—15 分钟为默认推荐。

只收集卡片 option ID，写入 answers JSON 后执行：

    python scripts/story_weaver.py intent --input path/to/answers.json --answers --catalog data/approved_catalog.json

校验失败就重新展示对应预设卡，不允许用自由文本补救。成功后保存 Intent JSON。

### C. 检索与读取知乎原帖

先运行：

    python scripts/story_weaver.py queries --intent path/to/intent.json
    python scripts/story_weaver.py search --intent path/to/intent.json --dry-run

确认 query 只来自 Intent 和当前剧情内部路由标签后，去掉 --dry-run 执行真实搜索：

    python scripts/story_weaver.py search --intent path/to/intent.json --count 10 --output path/to/retrieval-candidates.json

搜索结果一律是候选，不是可玩素材。逐条打开知乎 URL，读取完整正文，记录原文版本和 evidence_anchor。优先使用已连接浏览器；若可用 web 页面读取工具，则对每个 URL 执行 open 并检查完整正文。若当前环境没有浏览器读取能力，标记为 summary_only / unavailable 并停止提取。

### D. 故事性筛选、事实提取与事件拆分

1. 在完整原文上运行 score-story。
2. 按 prompts.md 对全文做 LLM 二次分类：STORY / MIXED / OPINION / UNCLEAR。
3. 只从亲历叙事中提取事实、人物关系、时间线、矛盾、选择、转折、行动和结果。
4. 按独立事件拆分 EventFragment。
5. 为每条事实保留 source_fact_id 和 evidence_anchor。
6. 分离 source_facts 与 protagonist_facts；主角适配事实必须引用 origin_source_fact_id。
7. 先进入候选队列，完成作者授权、人工内容审核和隐私审核后，才可加入 approved_catalog.json。

### E. 生成开场与分支

- 开场只用通过正式门禁的片段。
- 每幕按 Intent、当前选择和 Story Bible 检索。
- 每个新候选片段必须对照完整 Story Bible。
- 对候选执行五态一致性判断，写入 Consistency Ledger。
- 只有无阻断项的候选可以进入 BranchTree。
- 每个可见选项都要有至少一个合格后续片段；不能把同一个后续伪装成多个分支。
- 叙事使用同一个第一人称主角，只借用素材事件，不借用答主身份。
- 选项固定为 2—3 个按钮；choice_id 必须是预设 ID，禁止 custom。

正式树构建命令：

    python scripts/story_weaver.py build-tree --catalog data/approved_catalog.json --intent path/to/intent.json --start FRAG_ID --mode production --max-depth 3 --output path/to/branch-tree.json

默认预生成后续 3 层；需要完整测试路线时可以提高 max-depth。主题第一标签是硬条件，第二标签和故事类型是软偏好；素材不足时先放宽软偏好，不得违反用户硬条件。

### F. 选择与多周目

选择当前节点的预设 choice_id：

    python scripts/story_weaver.py choose --tree path/to/branch-tree.json --choice CHOICE_ID --output path/to/branch-tree.next.json

开启新周目：

    python scripts/story_weaver.py replay --tree path/to/branch-tree.next.json --output path/to/branch-tree.replay.json

恢复当前存档：

    python scripts/story_weaver.py resume --tree path/to/branch-tree.next.json

输出当前周目的结局和全部来源：

    python scripts/story_weaver.py playthrough-report --tree path/to/branch-tree.next.json

开场确认 / 换一个 / 微调：

    python scripts/story_weaver.py opening-action --action confirm --candidates path/to/opening-ids.json --selected FRAG_ID
    python scripts/story_weaver.py opening-action --action replace --candidates path/to/opening-ids.json --selected FRAG_ID
    python scripts/story_weaver.py opening-action --action retune --candidates path/to/opening-ids.json --selected FRAG_ID

选择只更新当前 playthrough 的路径；其他节点和未选分支保留。每条分支有自己的 Story Bible 状态快照，不能跨分支污染。

### G. 结局与溯源

结局只依据当前 playthrough 已走过的节点、玩家选择和可追溯事实生成。来源清单只展示当前路线实际使用的知乎原帖；未选分支来源保留在树内，不混入当前结局。

## Python 工具命令

- cards：输出四题卡片。
- intent：校验固定四题的答案或 Intent。
- queries：生成故事导向检索词。
- search：调用知乎官方 CLI；新命中默认待授权、待审核、不可玩。
- score-story：计算故事性信号。
- source-gate：检查来源是否具备正式可玩资格。
- consistency：将候选事件与整本 Story Bible 比较。
- build-tree：构建有真实后续素材的分支树。
- choose：推进预设分支。
- replay：保留原树并开启新周目。
- opening-action：确认开场、换一个或通过预设标签微调。
- resume：恢复当前周目的存档节点。
- playthrough-report：汇总当前周目的路径、结局和全部来源。
- demo-route：跑合成测试路线；不得将其作为真实知乎素材。

## 测试

在 Skill 根目录执行：

    python -m unittest discover -s tests -v
    python scripts/story_weaver.py demo-route --output tests/fixtures/demo-route-output.json

合成路线只用于验证数据结构、分支生成和多周目，不代表已经有真实授权素材可玩。

## API 兼容

现有 API v4.1 的字段差异和建议增量改动见 references/api-compatibility.md。本 Skill 不直接修改 api-spec.md、business-flow.md 或数据库；新增字段以可选 / 版本化方式提出。
