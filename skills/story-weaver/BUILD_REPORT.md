# Story Weaver 交付记录

- Skill 版本：0.1.0
- 工作区：D:\competition\知乎黑客松S3\skills\story-weaver
- 运行时：Python 3.11+，仅使用标准库
- 正式素材库：data/approved_catalog.json（初始为空）

## 已交付

1. Agent Skill 主入口：SKILL.md
2. Intent、Story Bible、Consistency Ledger、Branch Tree 结构与模板
3. 四张固定预设卡片；前三题 required=true，第四题 required=false、allow_skip=true；四题均 allow_custom_input=false。
4. 知乎 CLI 检索适配、故事性信号初筛、来源门禁
5. 原帖作者 / 游戏主角身份隔离规则
6. 全局一致性检查与五态判定
7. 2—3 个预设分支、每个选择必须有合格后续、保留未选分支、多周目复用
8. API v4.1 增量兼容建议
9. 48 项自动化测试与合成路线演示

## 测试路线

仅使用合成测试数据，不是真实知乎故事：

F001 收到外地工作邀约
→ 选择「接受外地工作」
→ F002 正式入职、生活成本上升
→ 选择「压缩开支」
→ F005 记录支出、资金变化有时间和事件证据
→ 选择「继续积累经验」
→ F011 工作逐渐稳定（测试结局）

演示输出：tests/fixtures/demo-route-output.json

该测试同时验证：
- 未选分支保留；
- 新周目从根节点开始；
- 不同素材作者不会被合并为游戏主角；
- 每个可见选择都有实际子节点；
- F005 的一致性比较包含 F001、F002 的整条历史。

## 测试覆盖

- 四题固定输入、第四题整题跳过、未知选项/未知字段拒绝、自由文本拒绝；
- 故事 vs 观点信号、摘要不能代替全文；
- 来源完整原文、授权凭据、审核记录和发布门禁；
- 人物关系、时间线、性别（含未指定性别的依赖事件）、教育、职业、资源、健康、性格；
- HARD_CONFLICT、VALID_TRANSITION、CONTEXTUAL_DIFFERENCE、NEEDS_REVIEW、UNKNOWN；
- 动态素材卡片门槛、开场确认/换一个/预设标签微调、存档恢复、结算来源、多分支后续、身份隔离、未选分支和多周目。

## 当前生产状态

首批 20 篇故事、26 个事件片段仍待授权、待审核；没有导入正式素材库。正式卡片不会展示没有合格开场的主题，正式分支也不会使用这些待处理材料。

知乎 CLI 0.6.3 搜索返回的 ContentText 是摘要。Skill 不把摘要当全文；完整原文需要通过可用浏览器页面读取能力获取。没有完整正文、证据锚点、授权凭据和审核记录时，素材不能进入正式游戏。

本轮只验证检索命令 dry-run，没有对知乎执行真实搜索，也没有修改现有 api-spec.md、business-flow.md 或数据库。

## API 差异

见 references/api-compatibility.md。主要增量包括：
- V3 Intent 替换旧的 situation/tone/takeaway/persona_hint 入口字段；
- AskCard multiple sections 与 section_answers；
- Story Bible / Consistency Ledger；
- SourceRecord / EventFragment 原文证据与授权审核状态；
- BranchTree node_id、parent_node_id、分支状态快照与 playthrough；
- 线性 stage API 到分支节点协议的兼容扩展。

## V3 原文核对

已从工作区直接读取原件：

D:\competition\知乎黑客松S3\人生岔路口_引导问答与故事链Skill设计规范_V3.md

- 文件大小：20,485 bytes
- 行数：354
- SHA-256：8936e695a444afc78eaa61bc7e2972bb7d7641202607060b0938a4f2c487ac5c
- 已按原文 L1-L354 逐项对照，矩阵见 references/v3-compliance-matrix.md。

之前写成「V3 原始文件未包含在可读取附件集合中」是错误说明：文件本来就在指定工作区，读取失败来自当时的终端中文输出编码问题，不代表文件缺失。现已读取原件并按 V3 修正第四题跳过规则、AskCard 类型、默认时长、软偏好优先级、开场确认、存档恢复、结算来源和 API 兼容说明。

## 规范来源

已读取并使用：
- 人生岔路口_引导问答与故事链Skill设计规范_V3.md
- B6_人生岔路口_产品设计与开发规范.md
- 人生岔路口_分阶段架构方案_20261116.md
- api-spec(1).md
- business-flow(1).md
- 人生岔路口_叙事连贯性与检索质量_改进报告.md
