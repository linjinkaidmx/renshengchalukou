# Issue #26｜V2-A 角色视觉设定与人物档案开发交接说明

> 用途：跨对话接力、开发执行和最终交付的统一说明。新对话先读本文件，再查看 CNB Issue #26 和当前 Git 状态，不要重新设计一套系统。
>
> 仓库：buchiyali/renshengchalukou
> Issue：#26
> 开发分支：feature/13th-month-v2a-character-profile
> 工作区：D:/competition/知乎黑客松S3/CodeWorkspace/story-weaver-frontend/cnb-repo

---

## 1. 任务依据与边界

**以 CNB Issue #26 当前正文为最高依据。** 当前标题：

> V2-A 角色视觉设定与人物档案：用户说人话 → Agent 转外貌标签 → 全树共用一份档案

Issue 正文注明：本任务是 2026-11-19 重写后的 V2/V3 第 2 版，取代旧的 V2-x / V3-x 编号；以“节点 / node / 触发补层”为当前术语。与旧 Issue 冲突时以本 Issue 为准；架构有疑问先找队长确认，不自行假设。

### 最终效果

1. 用户聊故事时，可以自然描述故事里的“自己”长什么样；原话完整保留。
2. Agent 将自然语言整理成结构化外貌标签，供下游人物立绘使用。
3. 故事中的母亲、同事等配角首次出现时，自动产生人物档案草案。
4. 同一人物在不同剧情分支中共用稳定的 characterId，但只在实际出现过的路径上可见。
5. 系统能查询某条路径上主角认识哪些人物，避免把 A 分支人物关系串到 B 分支。

### 本任务负责

- 主角外貌采集流程（复用已有 AskUser）。
- 口语到结构化外貌标签的提取 Agent。
- 人物档案数据结构。
- 人物注册、更新、查询、合并服务。
- 配角 characterCard 草案及主 Agent 写回。
- pathScope 路径可见性。
- 下游接口契约和说明文档。

### 明确不负责

- **不重新开发 AskUser。** AskUser 是其他组员完成的公共依赖（#20 等），只复用现有接口，不修改其核心实现。
- **不生成图片、不调用真实生图 API、不编写最终生图 Prompt。**
- 不接管 V2-B 出图、V2-C 最终提示词、V3-A 声音合成。
- 不新增独立人物数据库，不重做现有 Ledger。
- 用户上传参考照片属于 Issue 留给组员自由发挥的选项，首版不做，除非队长明确要求。

V2-A 负责产出可靠、可追溯的结构化人物档案。档案交给 V2-C 转成最终提示词，再由 V2-B 出图。主角立绘最终必须能依据用户描述生成，不能退回图库预设头像；实际生图由下游负责。

---

## 2. 当前仓库基线（已检查）

当前基线为 main @ 579c084，当时工作区干净；本任务已创建并切换到功能分支 feature/13th-month-v2a-character-profile。

### 已有代码

| 文件 | 当前已有能力 | 本任务处理方式 |
|---|---|---|
| backend/app/core/models.py | PersonRecord、Ledger.persons、IdentityAnchor、StoryNode.new_persons | 在现有模型上扩展，不另建人物表 |
| backend/app/core/main_agent.py | _anchor_opening() 创建主角；open_story() 开局；_write_back_ledger() 写回已走过节点 | 接入主角外貌提取、配角档案注册 |
| backend/app/core/compose_agent.py | 生成节点正文、旁白和选项 | 增加/接入人物卡草案抽取 |
| backend/app/core/api.py | /api/v2；StoryRun 暂存内存；已有 Ledger 查询接口 | 优先复用现有接口 |
| frontend/src/v2/pages/LandingPage.tsx | V2 当前为静态故事表单 | 在开始故事前复用 AskUser 采集主角描述 |
| frontend/src/v2/api.ts | V2 请求封装 | 透传可选主角原始描述 |
| frontend/src/v2/types.ts | 前端 V2 PersonRecord 类型 | 与后端新字段同步 |
| frontend/src/app/AppProviders.tsx、App.tsx | AskUserProvider 和全局 AskUserHost 已挂载 | 直接使用 useAskUser() |

### 已发现的缺口

- 现有 PersonRecord 只有 person_id、name、role、gender、age、background、identity、traits、relationships、observed_behaviors、path_scope、locked。
- 现有 MainAgent._anchor_opening() 能创建主角，但没有保存用户外貌原话和结构化外貌。
- StoryNode.new_persons 已预留，但尚未找到完整的配角抽取、校验和人物账本写回链路。
- 当前 _write_back_ledger() 主要写时间线和事件；新增人物写回应按 node 幂等处理，不能被现有“时间线已写过就提前 return”逻辑跳过。
- 现有 Ledger.scope_matches() 还用于时间线、事件和素材来源。人物路径查询应先实现独立的可见性判断，不要贸然改变全局方法语义。
- backend/image_assets/entry.py 已有简单的 CharacterProfile / StoryAssetGenerator，属于下游资产模块；本任务提供稳定档案到它的转换契约，不接管生图。

---

## 3. 目标数据结构

### 3.1 AppearanceProfile：结构化外貌

建议在 backend/app/core/models.py 定义 Pydantic 模型：

    class AppearanceProfile(BaseModel):
        age_range: str | None = None
        gender: str | None = None
        hairstyle: str | None = None
        clothing: str | None = None
        body_type: str | None = None
        temperament: list[str] = Field(default_factory=list)
        distinctive_features: list[str] = Field(default_factory=list)
        unresolved_descriptors: list[str] = Field(default_factory=list)
        inferred_fields: list[str] = Field(default_factory=list)

字段说明：

- 前七项对应 Issue 要求的年龄段、性别、发型、服装、体态、气质、标志性细节。
- unresolved_descriptors 保存无法直接画面化的原话，例如“别太甜”，不擅自转成最终画风。
- inferred_fields 标明哪些字段是 AI 根据故事背景推断的，不能伪装成用户明确说过的事实。
- 未知字段用 null 或空列表，不得编造年龄、性别等身份事实。

### 3.2 PersonRecord：扩展现有人物表

保留现有字段和兼容性，至少补充：

| 字段 | 含义 |
|---|---|
| user_description | 用户描述主角外貌的原话，逐字保留；没有则 null |
| appearance | AppearanceProfile 结构化外貌 |
| appearance_source_text | 配角外貌所依据的原始叙事片段，便于追溯 |
| first_seen_node | 首次出场节点 |
| voice_id | 预留 V3-A |
| style_version | 立绘风格版本，默认 1 |
| path_scopes | 该人物已出现的所有路径范围 |

兼容规则：

- 后端现有主键叫 person_id，先保留它作为唯一稳定 ID；下游协议中映射为 characterId，不要同时维护两套 ID。
- 保留旧 path_scope 字段兼容现有代码；它代表原始/主路径。新增 path_scopes 记录该人物出现过的全部路径。
- 现有 role 是字符串且旧代码可能写“主角”。新接口统一输出 protagonist / supporting，读取旧记录时兼容“主角”→protagonist、“配角/关系人”→supporting。
- 保留 traits、relationships、observed_behaviors、locked 等已有字段，不删改既有含义。

主角示例：

    {
      "person_id": "p-protagonist",
      "name": "主角",
      "role": "protagonist",
      "user_description": "看着有点累，但眼睛很亮，短发，常穿灰色卫衣，别太甜",
      "appearance": {
        "age_range": null,
        "gender": "女性",
        "hairstyle": "短发",
        "clothing": "灰色卫衣",
        "body_type": null,
        "temperament": ["略显疲惫", "眼神明亮"],
        "distinctive_features": ["明亮的眼睛"],
        "unresolved_descriptors": ["别太甜"],
        "inferred_fields": []
      },
      "traits": [],
      "relationships": {},
      "first_seen_node": "root",
      "path_scope": "shared",
      "path_scopes": ["shared"],
      "voice_id": null,
      "style_version": 1
    }

---

## 4. 口语 → 外貌标签 Agent

建议新建 backend/app/core/appearance_agent.py，复用项目现有 LLM 配置和调用方式，不另接一套模型供应商。

### 输入

- 用户原话（必须原样传入）。
- 已知故事背景和明确的人物事实。
- 已有主角资料（更新时使用）。

### 输出

- 合法的 AppearanceProfile。
- 原话写入 PersonRecord.user_description。
- 每个推断字段记录在 inferred_fields。
- 不能画面化的表达放入 unresolved_descriptors。

### 三组必须覆盖的示例

**示例 A：信息充分**

输入：“看起来很累但眼睛很亮的女生，短发，常穿灰色卫衣，别太甜。”

输出：gender=女性、hairstyle=短发、clothing=灰色卫衣、temperament=[略显疲惫, 眼神明亮]、distinctive_features=[明亮的眼睛]、unresolved_descriptors=[别太甜]。年龄和体态未知，不得补造。

**示例 B：信息很少**

输入：“短发，灰色卫衣。”

输出：只确定发型和服装；其他身份字段留空。若故事背景足以支持少量视觉补充，可最多补 1—2 个低风险细节，并标记 inferred_fields；不能凭空决定性别、年龄或身材。

**示例 C：用户说“随便”**

输入：“随便，你来定。”

输出：结合故事背景生成一份有辨识度但不改变人物身份的基础设定；至少提供发型、服装和一个轻量视觉锚点，并全部标记为 AI 推断。性别、年龄只有在故事明确提供时才填写。用户以后可以修改。

### 兜底规则

1. **明确描述优先**：用户说过的字段不得被 AI 改写；原话永久保留。
2. **短描述只补少量细节**：保留已知字段，最多补 1—2 个有上下文依据的视觉细节，标记推断来源。
3. **随便/跳过不阻塞**：用户选择交给 AI 或关闭问题卡时，继续开局；根据故事背景生成基础外貌。没有依据的身份字段保持未知，推断字段可后续更新。

结构化输出必须经过 Pydantic 校验。模型输出失败时进行有限重试；仍失败则保留原话、返回部分合法档案，不得卡住开局，也不得伪造完整结果。

**注意：本 Agent 只生成结构化标签，不生成最终图片提示词。**

---

## 5. AskUser 接入方式（复用，不重做）

现有 AskUser 已在全局挂载：

- AppProviders.tsx：AskUserProvider。
- App.tsx：AskUserHostRoot。
- useAskUser()：业务组件调用入口。

本任务只在 frontend/src/v2/pages/LandingPage.tsx 中复用 useAskUser()：

1. 用户先填写现有故事信息。
2. 点击“开始这段人生”时，弹出一个可选问题：“故事里的你长什么样？可以随便描述，也可以交给 AI 根据故事背景设定。”
3. 保留自由输入；提供“交给 AI 设定”选项。
4. 用户输入内容时，将原文保存到 protagonist_description；选择 AI 设定或跳过时留空并走兜底。
5. 不增加固定外貌问卷，不连续追问，不改变其他组员已有 AskUser 流程。

数据传递链路：

V2LandingPage → GuideDraft.protagonist_description → v2Api.createRun() → Intent.from_legacy_intent() → Intent.protagonist_hint["description"] → MainAgent 主角档案

建议在 frontend/src/v2/types.ts 的 GuideDraft 增加可选字段，并同步后端解析。主角外貌提取在 MainAgent.open_story() 的开局初始化阶段完成，必须早于根节点正文生成。

---

## 6. 配角 characterCard 与人物管理服务

### 6.1 characterCard 草案

首次出现人物时，从该节点叙事中抽取草案。建议字段：

    {
      "name": "母亲",
      "role": "supporting",
      "identity_hint": "主角的母亲",
      "age_hint": "五十多岁",
      "appearance_hints": ["身材瘦削", "手腕佩戴旧玉镯"],
      "behavior_hints": ["经常出现在厨房"],
      "relationship_to_protagonist": "母亲",
      "source_node_id": "node_12",
      "path_id": "root/a",
      "source_text": "母亲站在厨房里……"
    }

appearance_hints 只放可画面化外貌；“总在厨房”属于行为/场景信息，放入 behavior_hints。草案不是最终人物档案，需由主 Agent 校验后注册。

### 6.2 注册与重复人物识别

建议新建 backend/app/core/character_registry.py，服务直接读写 Ledger.persons，不另建数据库。

必须提供：

| 方法 | 作用 |
|---|---|
| register(person/card, path_id) | 创建人物；若识别为已有人物则复用 ID |
| update(character_id, patch) | 更新明确的新信息 |
| query_by_id(character_id) | 按稳定 ID 查询 |
| query_by_name(name) | 返回同名候选列表，不假设名字唯一 |
| list_known_on_path(path_id) | 查询该路径及其祖先路径上出现的人物 |
| merge(target_id, source_id) | 合并重复档案，保留目标 ID |

重复识别按以下顺序：

1. **ID 完全一致**：直接更新同一人物。
2. **名字 + 人物关系/身份 + 已知特征一致，且只有一个候选**：复用该人物 ID。
3. **语义相似但存在多个候选**：不自动合并，保留待确认/新建候选，避免把两个同名同事或不同“母亲”误合并。

禁止仅凭名字相同就自动合并。AI 可以提供候选匹配，但主 Agent 负责最终判断。

合并规则：保留目标 ID；原始描述不丢失；列表字段去重合并；关系信息合并；已有明确外貌字段不被空值覆盖；冲突字段不静默覆盖；path_scopes 取并集。

### 6.3 存储

沿用 StoryRun.ledger.persons 作为唯一人物存储。当前 /api/v2 的 StoryRun 是内存仓储，Pydantic 模型可序列化为 JSON；首版不引入新数据库，保留未来持久化接口即可。

---

## 7. pathScope：人物身份共享，出现路径隔离

### 本方案选择

使用**路径前缀 + path_scopes 列表**，不使用位图或另建复杂路径索引：

- person_id / 下游 characterId：同一个人物跨分支保持不变。
- path_scope：兼容旧字段，记录原始/主路径。
- path_scopes：记录该人物出现过的路径；主角为 [shared]。
- 当前路径能看到 shared 人物，以及其 path_scopes 中存在当前路径祖先前缀的人物。

人物可见性判断：

    def visible_on_path(person, current_path):
        scopes = person.path_scopes or [person.path_scope]
        return any(
            scope == "shared"
            or (
                current_path not in ("", "shared")
                and (current_path == scope or current_path.startswith(scope + "/"))
            )
            for scope in scopes
        )

人物查询使用独立方法，不直接改变 Ledger 当前用于事件/时间线的 scope_matches() 语义。

### Mock 数据 1：A 分支遇到母亲，B 分支还没遇到

| 人物 | person_id | path_scopes |
|---|---|---|
| 主角 | p-protagonist | [shared] |
| 母亲 | p-mother | [root/a] |

- 查询 root/a/next：主角、母亲。
- 查询 root/b：只有主角。

如果 B 分支后来也出现同一个母亲，仍使用 p-mother，将 path_scopes 更新为 [root/a, root/b]。

### Mock 数据 2：人物只在 A 的一个子分支出现

| 人物 | person_id | path_scopes |
|---|---|---|
| 主角 | p-protagonist | [shared] |
| 同事 | p-coworker | [root/a/choice1] |

- 查询 root/a/choice1/next：主角、同事。
- 查询 root/a/choice2：只有主角。
- 查询 root/b：只有主角。

人物被写入某个分支，不代表它自动出现在其他兄弟分支。

---

## 8. Agent 写回与运行时接入

1. 主角：open_story() 调用 _anchor_opening() 创建身份锚和主角档案；随后提取 appearance，再生成根节点。
2. 配角：Compose Agent/专用抽取步骤为新节点产出 characterCard 草案，附带 source_node_id、path_id 和 source_text。
3. 主 Agent：校验草案、判断是否已有同一人物，调用 CharacterRegistry 注册或更新。
4. **只把实际进入/走过的节点人物写入已确认账本**；如果需要保留预生成节点草案，应留在节点自身，不提前变成全局 shared 人物。
5. 写回必须按 node_id / character_id 幂等。不能因为时间线已写入就跳过人物档案写回。
6. 任何配角都不能覆盖主角身份锚；外貌更新不能改变 person_id。

---

## 9. 下游消费契约

| 下游 | 读取字段 | 负责内容 | V2-A 不做什么 |
|---|---|---|---|
| V2-B 出图 | characterId、appearance、styleVersion | 按结构化外貌生成并缓存立绘 | 不调用生图 API、不生成图片 |
| V2-C 提示词 | appearance、unresolvedDescriptors、inferredFields | 把标签转成最终生图 Prompt，处理画风倾向 | 不替 V2-C 写最终 Prompt |
| V3-A 声线 | characterId、role、traits、voiceId | 建立人物与声音的绑定 | 不合成声音 |

下游只认同一稳定人物 ID。立绘缓存键应基于 characterId + styleVersion，避免同一人物在不同节点重复生成不同身份。

---

## 10. 建议开发文件清单

| 操作 | 文件 |
|---|---|
| 修改 | backend/app/core/models.py |
| 新增 | backend/app/core/character_registry.py |
| 新增 | backend/app/core/appearance_agent.py |
| 修改 | backend/app/core/main_agent.py |
| 修改 | backend/app/core/compose_agent.py |
| 修改 | frontend/src/v2/types.ts |
| 修改 | frontend/src/v2/api.ts |
| 修改 | frontend/src/v2/pages/LandingPage.tsx |
| 新增 | backend/tests/test_character_registry.py |
| 新增 | backend/tests/test_appearance_agent.py |
| 修改/补充 | backend/tests/test_core_blueprint.py |
| 新增 | docs/Issue_26_V2-A_人物档案系统_开发交接说明.md（本文件） |

是否新增专用 HTTP 人物接口，先看下游是否跨进程调用；首版优先提供后端内部服务方法，并复用现有 Ledger 查询接口，避免为了“有 API”而重复暴露一套接口。

---

## 11. 验收清单

### 功能验收

- [x] 自然语言描述能生成合法 AppearanceProfile。
- [x] 用户原话完整保留，可回溯。
- [x] 年龄、性别等未知信息不被擅自编造。
- [x] “随便”、短描述、跳过均不阻塞开局。
- [x] 推断字段有明确标记。
- [x] 主角外貌档案在根节点正文生成前准备好。
- [x] 配角首次出现能生成 characterCard。
- [x] 同一人物重复出现不重复建档。
- [x] query_by_name 能返回同名候选，不误合并。
- [x] merge 保留目标 ID 和原始描述。
- [x] list_known_on_path 能正确区分当前路径、祖先路径和兄弟路径。
- [x] 预生成但未进入的节点人物不会污染其他分支或 shared 人物。
- [x] V2-B/V2-C/V3-A 能按契约读取人物档案。

### 回归与交付

- [x] 后端 pytest 通过。
- [x] 前端 TypeScript 构建、Vitest 通过。
- [x] 仓库规定的 V1 npm test 不退化。
- [x] 不修改 AskUser 核心文件，不覆盖其他组员工作。
- [x] 在功能分支提交并推送；CNB PR #39 关联 #26；未直接修改 main。

---

## 12. 开发顺序与跨对话接力规则

严格按以下顺序推进：

1. **数据模型**：AppearanceProfile、PersonRecord 扩展、旧字段兼容。
2. **人物管理服务**：register/update/query/merge/path 查询和单测。
3. **外貌提取 Agent**：三组输入输出、Pydantic 校验、失败兜底。
4. **主角入口接入**：V2 LandingPage 复用 AskUser，原话传到后端。
5. **配角识别与写回**：characterCard、主 Agent 校验、节点级幂等写回。
6. **路径隔离**：两组 mock 数据及兄弟分支测试。
7. **下游契约与文档**：V2-B/V2-C/V3-A 消费说明。
8. **回归、提交和 PR**：关联 #26。

### 新对话必须遵守

- 开始前先读本文件、CNB Issue #26 当前正文、Git status 和已有代码；从真实状态接力，不重做已完成工作。
- 本文件是实施计划，CNB Issue #26 当前正文是任务范围的最终依据；如有冲突先按 Issue，并向队长确认。
- 不扩大到图片生成、声音合成、重做 AskUser、重建数据库或改造整套故事引擎。
- 不直接修改 main；只在 feature/13th-month-v2a-character-profile 工作。
- 不覆盖其他组员提交；遇到接口冲突先读现有实现并做兼容。
- 每完成一个阶段，更新本文件末尾的进度记录，写清已完成文件、测试结果、未完成项和下一步。
- 不做无意义重复测试；按验收清单跑必要测试，失败时定位并修复。

### 进度记录

| 日期 | 阶段 | 状态 | 说明 |
|---|---|---|---|
| 2026-11-19 | 任务核对与开发计划 | 完成 | 已重新读取 CNB #26 当前正文；已检查 main 基线并创建功能分支；本文件为首份开发交接说明 |
| — | 数据模型 | 待开始 | — |
| — | 人物管理服务 | 待开始 | — |
| — | 外貌提取 Agent | 待开始 | — |
| — | 主角入口接入 | 待开始 | — |
| — | 配角 characterCard | 待开始 | — |
| — | pathScope | 待开始 | — |
| — | 测试、文档、PR | 待开始 | — |


---

## 补充：人物来源、知乎原帖与 V2-A 的责任边界（2026-11-19 澄清）

这一节用于避免把“原帖作者”“原帖里提到的人”和“本局故事人物”混成一类。

### 1. 人物有三种不同来源

**A. 主角（玩家扮演的“你”）**

- 来源：用户在故事入口表达的主角设定；用户可以描述外貌，也可以交给 AI 补充。
- 它是本局故事中的玩家角色，不是知乎原帖作者。
- 当前 MainAgent._anchor_opening() 会在没有用户提示时使用默认姓名“林舟”、默认年龄“26岁”，并从主题简单推断性别。#26 要把用户外貌原话和结构化外貌接入这份主角档案。
- 入口采集、档案保存和外貌标签整理属于 V2-A。

**B. 知乎原帖作者（素材来源人）**

- 来源：搜索结果中的 AuthorName / author_name。
- 当前 Search Agent 把它保存为 MaterialPack.author_name、HeadSlice.author_name、BodySlice.author_name；同时保存帖子 content_id、title、url、content_text。
- 这是素材的作者/溯源信息，不等于本局故事中的人物，不能把作者姓名或账号直接当成主角或配角档案。
- 当前执笔提示词明确要求第二人称“你”，并禁止把参考素材原帖答主的名字、网名或冲突婚姻/学历抄进故事。
- 原帖作者身份和素材检索归属不由 V2-A 管理；搜索、筛选和素材溯源属于检索管道。

**C. 故事里的配角（母亲、同事、伴侣、老板等）**

- 来源：最终生成出来的 StoryNode.narrative。叙事使用知乎帖子中的真实经历、细节和事件作为素材，经第二人称改编后，可能出现主角的母亲、同事、伴侣等角色。
- V2-A 只处理最终叙事中真正成为故事角色的人物：首次出现时形成 characterCard 草案，记录身份关系、外貌锚点、首次出现节点和路径。
- 不需要把每篇原帖中出现过的所有人全部导入人物表；只记录被本局故事采用、并承担明确人物/关系/剧情作用的人物。
- 一次性路人、没有身份连续性的泛指人群，默认不建立长期人物档案；是否记录应看其是否成为后续剧情需要引用的角色。这是首版实现规则，必要时与队长确认。

### 2. 实际数据流是什么

    知乎搜索
      ↓
    原帖素材（content_id / author_name / title / url / content_text）
      ↓
    Search Agent 切成 HeadSlice / BodySlice
      ↓
    Compose Agent 选择素材，按第二人称“你”编织 StoryNode.narrative
      ↓
    从最终叙事中识别首次出现的配角，产出 characterCard 草案
      ↓
    主 Agent 校验人物身份与路径，调用人物档案服务
      ↓
    写入 Ledger.persons，供后续节点和 V2-B / V2-C / V3-A 使用

V2-A 负责最后三步中的人物识别、档案契约、校验和写回；不负责前面的知乎搜索、帖子筛选、原帖作者管理或故事素材改编。

### 3. 不同帖子里的“母亲”不能因为称呼相同就合并

例如：
- 帖子 A 讲的是作者与自己母亲的关系；
- 帖子 B 也讲了另一位作者与其母亲的关系。

两篇帖子中的“母亲”不是同一个现实人物，也不应仅因为都叫“母亲”就变成本局同一个角色。

同理，不同素材里的“老板”“同事”“前任”也不能按角色称呼自动合并。

只有当本局叙事明确表明它们是同一个故事角色（例如同一个主角的母亲在不同剧情分支再次出现），才复用同一个 characterId。判断依据应综合：
- 当前故事中的人物关系；
- 已有角色档案与连续剧情；
- 首次出现节点和当前路径；
- 可用的素材/叙事证据。

名字或关系称呼只能用来找候选，不能单独作为自动合并依据。存在多个候选或来源冲突时，不强行合并。

### 4. 外貌从哪里提取

- 首先从最终生成的叙事里提取明确写出的外貌细节。
- 原帖没有写外貌、生成叙事也没有写时，不得假装原帖提供了外貌事实。
- 如果产品需要 AI 补一个可用的视觉设定，必须标记为 inferred / AI 推断；不能写成“原帖事实”或“用户说过”。
- “总在厨房”属于场景/行为，不是外貌；“手腕戴旧玉镯”才是可画面化的外貌锚点。
- 用户主角的外貌原话与 AI 推断字段必须分开保存。

### 5. 当前代码中的素材溯源限制

当前 Compose Agent 用一个主切片生成正文，同时用选中的多个切片构造选项；StoryNode.source_ids 当前记录的是本节点选中的多个帖子 ID。MainAgent._grow_one_node() 目前还丢弃了 compose_step() 返回的第二项切片列表。

因此，**不能简单把 node.source_ids 里的每一篇帖子都说成某个配角的确切来源**。如果 V2-A 要精确追溯配角来源，应在 characterCard 中至少保存：
- source_node_id；
- narrative_evidence（人物首次出现的原文片段）；
- source_post_id / source_slice_id（只有上游能准确提供时才填写）。

必要时与 Compose Agent 做一个最小接口衔接，让正文实际使用的主切片来源 ID 一起返回；不要重写检索管道，也不要把不确定来源伪装成确定来源。

### 6. V2-A 的责任边界总结

| 事项 | 是否属于 V2-A |
|---|---|
| 采集用户对主角的外貌描述 | 是 |
| 保存用户原话并整理外貌标签 | 是 |
| 从最终故事叙事识别配角并建立档案 | 是 |
| 记录人物关系、首次出现节点、剧情路径 | 是 |
| 判断同一故事人物是否重复出现 | 是 |
| 记录可追溯的叙事证据和可确认的素材来源 | 是，需与 Compose Agent 对接 |
| 搜索知乎帖子、获取原帖作者信息 | 否，属于检索管道 |
| 管理原帖作者本人及其现实身份 | 否 |
| 把原帖中的每一个亲友、同事都建档 | 否 |
| 改写知乎帖子、决定故事剧情走向 | 否，属于叙事/拼接模块 |
| 生成最终生图 Prompt 或调用图片模型 | 否，属于 V2-C / V2-B |


---

## 13. V2-A 实际实施记录与下游接口契约（2026-11-20）

本节记录本次在 `feature/13th-month-v2a-character-profile` 的实现结果。人物数据继续存放在既有 `Ledger.persons`，没有新增数据库或第二套人物存储。

### 13.1 已落地的模块

| 模块 | 实际实现 |
|---|---|
| PersonRecord / AppearanceProfile | PersonRecord 增加原始描述、结构化外貌、别名、首次出现节点、来源帖子、分支范围、冲突记录、styleVersion 和 voiceId 预留字段 |
| CharacterRegistry | `register`、`update`、`query_by_id`、`query_by_name`、`merge`、`list_known_on_path`；同名查询只返回候选，不自动合并 |
| AppearanceAgent | 自然语言结构化；模型调用有限重试；失败后走确定性兜底；模糊描述进入 unresolved_descriptors；AI 补充字段写入 inferred_fields / inference_notes |
| 主角采集 | V2 LandingPage 通过现有 `useAskUser` 提问；没有修改 AskUser Provider、Context 或 Dialog 核心文件 |
| 配角采集 | 从最终节点 narrative 提取 supporting characterCard；记录 source_node_id、path_id、source_post_id、source_slice_id、source_text 和 narrative_evidence |
| Ledger 写回 | 只在根节点、用户实际选择进入的节点及实际结局节点写回；预生成节点的卡片只保留在节点上，不提前污染 Ledger |
| pathScope | shared 人物全局可见；分支人物沿当前分支及祖先路径可见，兄弟分支不可见；path_scopes 支持同一角色跨分支复用同一个 person_id |
| 下游接口 | 现有 GET Ledger 与 GET Story 响应增加 characterProfiles；Ledger 查询支持 path_id 参数 |

### 13.2 身份合并与分支隔离规则

1. `person_id` 是 Ledger 内稳定人物 ID，下游 `characterId` 直接映射该 ID，不另造一套 ID。
2. 同一节点重复写回按姓名与完全相同的叙事证据幂等处理。
3. 跨分支人物只有在姓名/别名、身份描述、与主角关系及外貌特征形成强匹配时才复用 ID。
4. “母亲、同事、老板”等泛称必须同时有相同 source_post_id 才允许自动合并；不同帖子中的同类人物不会因为角色称呼相同而合并。
5. 不确定时保留为独立人物；`query_by_name` 返回同名候选，交给后续明确消歧。
6. merge 保留目标 characterId；名字、身份、关系、外貌或原始描述发生冲突时记录 merge_conflicts / description_history，不静默覆盖。
7. 只有用户实际走过的节点会将 characterCard 注册到 Ledger。未选择的预生成分支不会写入 shared 或其他分支。

### 13.3 API 与 V2-B / V2-C / V3-A 契约

**读取当前路径人物：**

`GET /api/v2/stories/{run_id}/ledger?path_id={path_id}`

响应新增：

- `ledger.characterProfiles`：仅包含当前路径可见人物。
- `path_id`：本次筛选使用的路径。

不传 `path_id` 时使用当前节点路径。Story 查询 `GET /api/v2/stories/{run_id}` 的 `run.ledger.characterProfiles` 同样按当前节点路径筛选。

**characterProfiles 单项字段：**

| 字段 | 类型 | 消费方 |
|---|---|---|
| characterId | string | V2-B / V2-C / V3-A 稳定人物主键 |
| name | string | 所有下游 |
| role | protagonist / supporting | V3-A |
| appearance | AppearanceProfile | V2-B / V2-C |
| unresolvedDescriptors | string[] | V2-C，保留暂时无法转成具体视觉元素的原始描述 |
| inferredFields | string[] | V2-C，标识 AI 推断字段 |
| inferenceNotes | Record<string,string> | V2-C，说明推断依据与待确认状态 |
| styleVersion | number | V2-B，立绘缓存版本 |
| traits | string[] | V3-A |
| voiceId | string | null | V3-A 预留；V2-A 不合成或绑定声音 |
| relationships | Record<string,string> | 后续人物关系消费 |
| firstSeenNode | string | null | 追溯人物首次出现节点 |
| pathScope / pathScopes | string / string[] | 分支可见性与跨分支复用 |

**下游使用约定：**

- V2-B：使用 `characterId + styleVersion` 作为立绘缓存身份与版本键，读取 `appearance`；V2-A 不调用生图 API。
- V2-C：读取 `appearance`、`unresolvedDescriptors`、`inferredFields`、`inferenceNotes`；由 V2-C 自行生成最终 Prompt，V2-A 不写最终 Prompt。
- V3-A：读取 `characterId`、`role`、`traits`、`voiceId`；V2-A 只预留 voiceId，不合成声音。

### 13.4 本轮验证记录

- 后端全量：`backend/.venv/Scripts/python.exe -m pytest -q`，65 passed。
- 前端 V1 测试：`npm test`，6 个测试文件、18 个测试通过。
- 前端 TypeScript / 生产构建：`npm run build`，`tsc -b` 与 `vite build` 通过。
- 新增测试覆盖：人物注册/查询/更新/合并、跨分支 ID 复用、同类人物跨帖子隔离、路径祖先/兄弟分支隔离、原话保留、模糊描述、未知字段、AI 默认推断标记、有限重试与模型失败兜底、叙事人物卡提取、Ledger API 路径筛选与下游字段契约。

PR 已创建并验证：[#39 feat(issue-26): 人物档案系统 V2-A](https://cnb.cool/buchiyali/renshengchalukou/-/pulls/39)，目标 main，功能分支 feature/13th-month-v2a-character-profile，状态 Open，CNB mergeable_state=mergeable。


### 13.5 三组外貌输入 / 输出示例

**示例 A：完整口语描述**

输入原话：

`看起来很累但眼睛很亮的女生，短发，常穿灰色卫衣，别太甜。`

输出：

```json
{
  "age_range": null,
  "gender": "女性",
  "hairstyle": "短发",
  "clothing": "灰色卫衣",
  "body_type": null,
  "temperament": ["略显疲惫"],
  "distinctive_features": ["明亮的眼睛"],
  "unresolved_descriptors": ["别太甜"],
  "inferred_fields": [],
  "inference_notes": {}
}
```

`userDescription` 仍逐字保存原句；“别太甜”保留给 V2-C 判断，不擅自翻译成五官或服装。

**示例 B：短描述**

输入原话：

`短发，灰色卫衣。`

输出：

```json
{
  "age_range": null,
  "gender": null,
  "hairstyle": "短发",
  "clothing": "灰色卫衣",
  "body_type": null,
  "temperament": [],
  "distinctive_features": [],
  "unresolved_descriptors": [],
  "inferred_fields": [],
  "inference_notes": {}
}
```

只填写明确给出的字段；未知年龄、性别、体态保持 null，不补造信息。

**示例 C：模糊输入 / 用户跳过**

输入原话：

`随便，你来定。`

故事背景：

`大学校园里的毕业选择。`

输出示例：

```json
{
  "age_range": null,
  "gender": null,
  "hairstyle": "自然的深色发型",
  "clothing": "简洁的日常上衣",
  "body_type": null,
  "temperament": [],
  "distinctive_features": ["略显疲惫但专注的神情"],
  "unresolved_descriptors": [],
  "inferred_fields": ["hairstyle", "clothing", "distinctive_features"],
  "inference_notes": {
    "hairstyle": "根据故事背景生成的中性基础设定，属于 AI 推断，等待用户确认。",
    "clothing": "根据故事背景生成的中性基础设定，属于 AI 推断，等待用户确认。",
    "distinctive_features": "根据故事背景生成的中性基础设定，属于 AI 推断，等待用户确认。"
  }
}
```

用户跳过时 userDescription 为 null；“随便”属于用户原话，会保留。AI 默认值不猜年龄、性别，每个补充字段都带推断标记。

### 13.6 pathScope 两组 Mock 数据

**Mock 1：A 分支遇到母亲，B 分支尚未遇到**

```json
{
  "persons": [
    {
      "person_id": "p-protagonist",
      "name": "林舟",
      "role": "protagonist",
      "path_scopes": ["shared"]
    },
    {
      "person_id": "character-mother-a",
      "name": "母亲",
      "role": "supporting",
      "source_post_ids": ["post-a"],
      "path_scopes": ["root/choice-a"]
    }
  ],
  "query": {
    "path_id": "root/choice-b",
    "visible_character_ids": ["p-protagonist"]
  }
}
```

B 分支的档案查询只返回主角；人物身份索引可以提供母亲的 ID 作为跨分支消歧线索，但 visibleOnPath=false，关系和外貌字段为空，不能把 A 分支“已经认识母亲”的状态带入 B 分支。

**Mock 2：同一具名人物跨分支复用；不同帖子里的泛称人物分开**

```json
{
  "persons": [
    {
      "person_id": "character-zhou-ning",
      "name": "周宁",
      "identity_hint": "主角的姐姐周宁",
      "path_scopes": ["root/choice-a", "root/choice-b"]
    },
    {
      "person_id": "character-mother-post-a",
      "name": "母亲",
      "source_post_ids": ["post-a"],
      "path_scopes": ["root/choice-a"]
    },
    {
      "person_id": "character-mother-post-b",
      "name": "母亲",
      "source_post_ids": ["post-b"],
      "path_scopes": ["root/choice-b"]
    }
  ]
}
```

周宁有相同身份、关系与外貌证据，因此跨分支复用一个 characterId；两个不同帖子里的“母亲”没有共同来源证据，分别建档，不因称呼相同合并。

### 13.7 人物去重策略与取舍

1. **显式 characterId**：Agent 明确确认是索引中的同一故事人物时复用 ID；速度快，但必须校验身份、关系/特征，不能盲信模型输出。
2. **强身份匹配**：姓名/别名、身份描述、与主角关系、外貌特征组合匹配；适合跨分支自动复用。泛称人物还要求 source_post_id 相同，避免不同帖子里的“母亲/同事”串档。
3. **仅姓名命中**：`query_by_name` 返回多个候选，不自动合并；召回率高但不承担误合并风险，留给明确消歧或人工 merge。

当前实现采用前两种做自动复用，第三种只查询候选；merge 永远保留目标 ID 并记录冲突。


### 13.8 Git 与 PR 交付记录

- 功能分支：`feature/13th-month-v2a-character-profile`
- 初始实现提交：`1efbafd29f878e3c6cdecc2f44edcb03b4f9fe77`
- 推送：已推送至 `origin/feature/13th-month-v2a-character-profile`，远端 SHA 与本地一致。
- CNB PR：[#39 feat(issue-26): 人物档案系统 V2-A](https://cnb.cool/buchiyali/renshengchalukou/-/pulls/39)
- PR 目标：`main`；源分支：`feature/13th-month-v2a-character-profile`
- PR 正文包含 `Refs #26`；当前状态 Open，`mergeable_state=mergeable`。
- 未合并 PR，未直接修改 `main`。
