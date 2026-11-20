# 《人生岔路口》高自由度架构与核心业务流程图

> 本文档在 [api-spec.md](file:///c:/Users/zzk11/Desktop/刘看山_人生岔路口/docs/api-spec.md) 的模块分工基础上重构颗粒度：**聚焦接口功能契约与 5 人职责边界，剥离内部实现约束**，将分支机制、剧情轮数节奏、检索排序与并发存储策略完全交还给各模块负责人自主设计。

---

## 一、设计理念与自由度边界说明

1. **关于「重摇」与「多分支选择」**
   - **概念澄清**：原契约中的「重摇（`regenerate`）」仅隶属于开局生成接口（`POST /stories/{run_id}/opening/stream`），功能只是对初始开局文案进行“换一换”，并不是剧情的多分支选择机制。
   - **高自由度约定**：开局是否允许重生成、支持几种开局调整方式不再设硬性限制；而**真正的剧情多分支选择与探索**，由「每幕推演（`/stages/{n}/stream`）」与「玩家抉择（`/stages/{n}/choose`）」承担——无论是预设选项分支、自由文本行动，还是未来扩展重选/分叉/回溯，均由**后端 E（叙事引擎）与前端 A（交互舞台）**自主决定实现方式。

2. **关于「多少轮结束故事」**
   - **引导轮数不写死**：`POST /stories/{run_id}/onboarding/answer` 不再规定固定问答轮数，由**后端 E** 根据已收集到的用户意图丰富度自主判断何时收敛（通过返回未完结卡片或已收敛的意图状态通知前端）。
   - **正片幕数不写死**：故事需要推演多少幕才进入结局，不强制固定轮数上限，由**后端 E** 在处理 `POST /stages/{n}/choose` 时结合剧情张力、主线收束度或玩家偏好动态决策——通过返回 `next_action`（继续下一幕 `next_stage` 或进入结局 `ending`）驱动前端流转。

3. **关于「底层实现自主权」**
   - **后端 C（底座与仓储）**：自主决定账号会话存储、游客局认领机制、并发防重/锁策略、限流方案及数据库表结构与查询优化。
   - **后端 D（检索管道）**：自主决定具体拆词算法、并发检索条数、相关性排序公式与降级兜底素材来源，但**必须满足故事导向 query 改写与故事性过滤契约**。
   - **后端 E（叙事引擎）**：自主决定 Prompt 编排、LLM 选型与超时策略、引导收敛算法、每幕分支结构、世界状态维护方式以及剧情何时收束进入结局，但**必须满足跨幕主角身份锚点硬约束**。
   - **前端 A / B**：自主决定交互形态、流式渲染动效、断点续传/刷新恢复体验与溯源展示方式。

4. **编织手感双核心约束（跨幕主角锚点 + 检索故事性过滤）**
   - **跨幕主角身份一致性（解决「第一人称我每一幕都在换人」）**：开局阶段根据 `StoryIntent.persona_hint` 固化主角档案 `WorldState.protagonist`（`name` / `gender` / `age` / `background`）；此后每一幕改写必须强制注入该主角设定——无论检索到哪位知乎答主的素材，**只借用其情节走向，不借用答主身份**。
   - **检索故事性过滤（解决「素材混入观点文导致综述感」）**：`SearchPlan` 增加 `story_filter`，`ZhihuPostRef` 增加 `story_signal`；`StoryRetriever` 显式执行「故事导向 query 改写（加经历/后来/怎么样/后悔等后缀）」与「故事性过滤（识别第一人称、时间线、转折词与结局感，剔除观点说教文）」。

---

## 二、系统整体分层与 5 人职责边界架构图

```mermaid
flowchart TB
    subgraph FE["前端交互层 (前端 A / 前端 B)"]
        FE_A["前端 A：交互舞台\n负责引导问答、开局展示与确认\n多幕流式剧情展示、多分支选择与自由输入\n以及局内进度恢复"]
        FE_B["前端 B：账号与溯源\n负责登录/登出与授权回调页\n历史故事列表、完整故事回看\n以及结局知乎原帖溯源展示"]
    end

    subgraph GATE["接入与同源代理层"]
        PROXY["同源反代 / 网关\n统一转发请求并透传会话凭证与游客凭证"]
    end

    subgraph BE_CORE["后端协作层 (后端 C / 后端 D / 后端 E · 通过 Protocol 解耦)"]
        BE_C["后端 C：底座、鉴权与仓储\n对外：/auth/*、GET /stories、GET /stories/{run_id}\n对内：统一异常处理、身份识别、归属校验、并发安全\n提供 StoryRepository 数据读写能力"]
        BE_E["后端 E：叙事引擎\n对外：/demo/cards*、建局、引导、开局、确认、幕推演、抉择、结局\n自主掌控：LLM 编排、分支设计、状态记忆与完结时机判定\n硬约束：每幕注入 protagonist 锚点，跨幕主角身份不变"]
        BE_D["后端 D：检索管道\n对外：/debug/search-preview (仅开发环境调试)\n对内：提供 StoryRetriever 检索能力\n自主掌控：故事导向拆词、故事性过滤、检索重排、脱敏转换与失败兜底"]
    end

    subgraph EXT["数据存储与外部能力"]
        DB[("持久化存储\n用户 · 会话 · 故事状态\n分幕内容 · 溯源记录")]
        ZH["知乎开放平台\nOAuth 身份授权与内容检索"]
        LLM["大语言模型服务\n引导 · 叙事 · 分支 · 摘要 · 结局"]
    end

    FE_A --> PROXY
    FE_B --> PROXY
    PROXY --> BE_C
    PROXY --> BE_E
    BE_E -- "调用 StoryRepository (读写状态与存档)" --> BE_C
    BE_E -- "调用 StoryRetriever (获取每幕参考原帖)" --> BE_D
    BE_C --> DB
    BE_C -- "身份授权" --> ZH
    BE_D -- "内容检索" --> ZH
    BE_E -- "文本生成与决策" --> LLM
```

---

## 三、端到端核心业务主流程图

```mermaid
flowchart TD
    START(["玩家进入应用"]) --> ACTOR["后端 C 识别当前身份\n已登录用户 或 自动签发游客标识"]
    ACTOR -.->|"随时触发登录\n(Mock 或知乎 OAuth)"| CLAIM["认领当前游客名下的历史故事局\n并切换为正式账号态"]
    CLAIM --> CREATE

    ACTOR --> CREATE["POST /stories：创建故事局\n传入入口方式与可选初始提示"]

    CREATE -- "需要引导收集意图" --> GUIDE["进入引导态\n返回首张引导交互内容"]
    GUIDE --> ANS["POST /stories/{id}/onboarding/answer\n提交本轮回答 -> 后端 E 评估意图是否已充分"]
    ANS -- "需继续补充信息" --> GUIDE
    ANS -- "意图已收敛" --> INTENT_OK

    CREATE -- "直接输入或随机开局" --> INTENT_OK["意图就绪\n确定故事基调与核心主题"]

    INTENT_OK --> OPEN["POST /stories/{id}/opening/stream (SSE)\n流式生成开局背景、标题与导语\n固化 WorldState.protagonist 主角锚点"]
    OPEN --> OPEN_CHOICE{"玩家对开局的操作\n(具体交互由 A/E 自由扩展)"}
    OPEN_CHOICE -- "不满意 / 调整开局" --> OPEN
    OPEN_CHOICE -- "确认开局 POST /confirm" --> STAGE_GEN

    subgraph LOOP["多幕剧情推演与多分支抉择循环 (轮数由后端 E 动态决定)"]
        STAGE_GEN["POST /stages/{n}/stream (SSE)\n后端 D 执行故事导向检索 + 故事性过滤\n后端 E 注入 protagonist 只借情节改写，生成多分支"]
        STAGE_GEN --> CHOOSE["POST /stages/{n}/choose\n提交玩家选择的分支或自由输入\n后端 E 更新剧情记忆并决定下一步流向"]
        CHOOSE --> END_CHK{"后端 E 判定\n故事是否应当收束?"}
        END_CHK -- "next_action = next_stage" --> STAGE_GEN
    end

    END_CHK -- "next_action = ending" --> ENDING["POST /ending/stream (SSE)\n流式生成结局收束与看山结语\n一次性揭晓全剧引用的知乎原帖溯源"]
    ENDING --> DONE(["故事完结：随时通过 GET /stories/{id} 回看与溯源"])
```

---

## 四、后端三角色（C / D / E）专属模块架构图

### 4.1 后端 C（底座、账号鉴权与数据仓储）架构图

```mermaid
flowchart TB
    subgraph C_IN["请求入口与横切底座 (Middlewares & Depends)"]
        C_MW["全局异常转换与统一信封\nRequestValidationError 转 400/10001 · X-Request-ID"]
        C_RL["请求频率限流\n限流策略与阈值由后端 C 自主实现"]
        C_ACTOR["get_or_create_actor()\n解析 lks_sid 登录态 或 自动签发/复用 lks_anon"]
        C_OWN["get_owned_run()\n校验局存在 (404/40004) 与归属权限 (403/20003)"]
        C_MW --> C_RL --> C_ACTOR --> C_OWN
    end

    subgraph C_API["对外 HTTP 接口层 (后端 C 暴露)"]
        C_AUTH["账号鉴权域 /auth/*\nme · mock-login · zhihu/login · zhihu/callback · logout\n登录认领游客局并轮换凭证"]
        C_QUERY["存档查询域\nGET /stories (分页筛选)\nGET /stories/{run_id} (恢复与回看视图)"]
    end

    subgraph C_REPO["对内契约层：StoryRepository Protocol (向后端 E 暴露)"]
        C_PROTO["条件更新与读写接口\ncreate_run / get_run / claim_anon_runs\nsave_onboarding_answer / save_opening / confirm_opening\nsave_stage_result / record_choice / save_ending"]
        C_LOCK["并发防重与阶段锁\nacquire_stage_lock / release_stage_lock\n(锁实现细节与索引策略由后端 C 自主掌控)"]
    end

    subgraph C_INFRA["底层存储与外部鉴权"]
        C_PG[("PostgreSQL 5张表\nusers · auth_sessions · story_runs\nstory_stages · stage_sources")]
        C_ZH["知乎开放平台 OAuth\n授权跳转 · code 换 token · 拉取 /user"]
    end

    BE_E_CALL["后端 E 叙事引擎"] -- "调用 StoryRepository Protocol" --> C_PROTO
    C_ACTOR --> C_AUTH
    C_OWN --> C_QUERY
    C_AUTH --> C_PROTO
    C_AUTH <--> C_ZH
    C_QUERY --> C_PG
    C_PROTO --> C_LOCK --> C_PG
```

### 4.2 后端 D（知乎检索管道）架构图

```mermaid
flowchart LR
    subgraph D_IN["输入契约"]
        D_CTX["后端 E 调用 StoryRetriever.retrieve(RetrievalContext)\n含意图 · 开局 · WorldState · 上步选择 · 已用帖子ID"]
        D_DBG["开发环境调试接口\nPOST /debug/search-preview (仅 dev 挂载)"]
    end

    subgraph D_PIPE["内部检索流水线 (策略由后端 D 自主实现)"]
        D_PLAN["检索规划 (Search Planner)\n拆解本幕剧情目标与搜索词 SearchPlan\n产出故事导向 query + story_filter 过滤条件"]
        D_FETCH["多路并发检索与去重 (Fetcher & Filter)\n调知乎检索 · 过滤 exclude_content_ids · 类型归一化"]
        D_STORY["故事性过滤 (Story Filter)\n逐条计算 story_signal (第一人称/时间线/转折词/结局感)\n剔除观点文与说教文，仅保留亲历故事"]
        D_RANK["重排与异常兜底 (Reranker & Fallback)\n相关性打分筛选参考原帖\n异常或无命中切换本地兜底素材 (degraded=true)"]
    end

    subgraph D_OUT["输出与脱敏转换"]
        D_RES["内部完整结果 RetrievalResult\n返回给后端 E 与 debug 接口 (含 ZhihuPostRef 与 rank_score)"]
        D_CARD["公开脱敏转换 ZhihuPostRef 转 ZhihuPostCard\n截断摘要与评论 · 隐去 rank_score (供结局与详情展示)"]
    end

    D_ZH["知乎开放平台 zhihu_search"]
    D_LOCAL["本地兜底素材库"]

    D_CTX --> D_PLAN
    D_DBG --> D_PLAN
    D_PLAN --> D_FETCH
    D_PLAN -.->|"story_filter 过滤条件"| D_STORY
    D_FETCH <--> D_ZH
    D_FETCH --> D_STORY
    D_STORY --> D_RANK
    D_STORY -.->|"过滤后无有效故事帖"| D_LOCAL
    D_LOCAL -.->|"失败兜底"| D_RANK
    D_RANK --> D_RES
    D_RES --> D_CARD
```

> **故事性过滤为强制环节（不可跳过）**：`D_PLAN` 产出的 query 必须是故事导向 query（带「经历/后来/怎么样/后悔」等后缀），并随计划下传 `story_filter`；`D_STORY` 对每条命中结果逐条计算 `story_signal` 并剔除观点文/说教文。**过滤后为空与检索全败等价**——一律切本地兜底并置 `degraded=true`，不得把观点文直接透传给后端 E。阈值、评分算法与兜底素材库由后端 D 自主决定。

### 4.3 后端 E（叙事引擎）架构图

```mermaid
flowchart TB
    subgraph E_API["对外 HTTP & SSE 接口层 (注入 C 的 Actor/Owned 校验)"]
        E_DEMO["/demo/cards*\n脱离 LLM 的联调卡片与校验"]
        E_INIT["POST /stories\nPOST /stories/{id}/onboarding/answer"]
        E_OPEN["POST /stories/{id}/opening/stream\nPOST /stories/{id}/confirm"]
        E_STAGE["POST /stories/{id}/stages/{n}/stream\nPOST /stories/{id}/stages/{n}/choose"]
        E_END["POST /stories/{id}/ending/stream"]
    end

    subgraph E_ENG["核心叙事编排引擎 (实现与节奏由后端 E 自主掌控)"]
        E_INTENT["意图收敛器\n处理直入/随机意图 · 引导模式下自主判定何时收敛出 StoryIntent"]
        E_OPENER["开局生成器\n流式生成开局、标题与导语 · 自主控制开局调整与重生成策略"]
        E_NARR["分幕叙事与多分支生成器\n融合知乎素材与记忆 · 流式推演第一人称剧情与多分支选项\n【跨幕主角身份一致性维护】每幕强制注入 WorldState.protagonist\n只借素材情节、不借答主身份"]
        E_RHYTHM["抉择与故事节奏控制器\n处理预设分支或自由输入 · 更新 WorldState\n自主判定故事何时收束 (返回 next_stage 或 ending)"]
        E_ENDER["结局与溯源合成器\n流式生成结局与看山结语 · 汇总全剧知乎原帖溯源"]
    end

    subgraph E_DEP["下游契约调用"]
        E_LLM["LLM 服务\n文本流式生成 · 意图收敛 · 状态摘要与收束判断"]
        E_D["后端 D · StoryRetriever\n获取每幕知乎参考原帖"]
        E_C["后端 C · StoryRepository\n读写故事状态 · 分幕存档与并发保护"]
    end

    E_INIT --> E_INTENT
    E_OPEN --> E_OPENER
    E_STAGE --> E_NARR
    E_STAGE --> E_RHYTHM
    E_END --> E_ENDER

    E_INTENT --> E_LLM
    E_OPENER --> E_LLM
    E_NARR --> E_LLM
    E_RHYTHM --> E_LLM
    E_ENDER --> E_LLM

    E_NARR --> E_D

    E_INTENT --> E_C
    E_OPENER --> E_C
    E_NARR --> E_C
    E_RHYTHM --> E_C
    E_ENDER --> E_C
```

---

## 五、模块间核心交互时序图（以单幕推演与抉择为例）

本图展示在玩家推进一幕剧情时，**前端 A**、**后端 E（叙事引擎）**、**后端 D（检索管道）** 与 **后端 C（数据仓储）** 如何仅通过功能契约完成协作，而不耦合内部实现细节。

```mermaid
sequenceDiagram
    actor Player as 玩家
    participant FE_A as 前端 A (交互舞台)
    participant BE_E as 后端 E (叙事引擎)
    participant BE_D as 后端 D (检索管道)
    participant BE_C as 后端 C (底座与仓储)

    Note over Player,BE_C: 1. 推演本幕剧情与生成多分支选项
    Player->>FE_A: 进入当前幕
    FE_A->>BE_E: POST /api/v1/stories/{id}/stages/{n}/stream
    BE_E->>BE_C: 读取故事状态、WorldState.protagonist 与已引用原帖列表
    BE_E->>BE_D: 调用 StoryRetriever.retrieve(剧情上下文)
    BE_D->>BE_D: 故事导向 query 改写 + story_signal 故事性过滤
    BE_D-->>BE_E: 返回精选亲历故事原帖 (过滤后为空则内部兜底 degraded=true)
    BE_E->>BE_E: 以 protagonist 为硬约束做第一人称改写 (只借情节，不借答主身份)
    BE_E-->>FE_A: SSE 推送状态与流式叙事正文
    BE_E->>BE_C: 持久化本幕剧情、分支选项与原帖引用记录
    BE_E-->>FE_A: SSE 推送可用分支选项与完成信号

    Note over Player,BE_C: 2. 玩家抉择与动态完结判定
    Player->>FE_A: 选择预设分支或输入自定义行动
    FE_A->>BE_E: POST /api/v1/stories/{id}/stages/{n}/choose
    BE_E->>BE_E: 结合选择更新剧情状态并判断是否触发结局
    BE_E->>BE_C: 原子保存本幕选择与流转结果
    BE_E-->>FE_A: 返回 next_action (继续下一幕 或 进入结局)
```

---

## 六、各接口功能清单与实现自由度对照表

| 所属阶段 | 接口 / 能力 | 负责人 | 核心功能契约（做什么） | 实现自由度（怎么实现由谁决定） |
|---|---|---|---|---|
| **账号与会话** | `GET /auth/me`、`POST /auth/mock-login`、`GET /auth/zhihu/login`、`GET /auth/zhihu/callback`、`POST /auth/logout` | 前端 B 调用 / 后端 C 实现 | 获取当前登录状态；提供 Mock 或知乎 OAuth 登录能力；登出清理会话；登录后自动认领当前游客产生的历史局 | 会话存储介质、Token 生成与校验方式、游客局认领与防串号策略由**后端 C** 自主实现 |
| **列表与存档** | `GET /stories`、`GET /stories/{run_id}` | 前端 A/B 调用 / 后端 C 实现 | 分页查询当前用户的故事列表；拉取单局完整存档用于刷新恢复或完结后回看 | 分页过滤细节、脱敏时机（如未完结前是否隐藏溯源）与查询优化由**后端 C** 自主实现 |
| **组件联调** | `GET /demo/cards`、`POST /demo/cards/validate` | 前端 A 调用 / 后端 E 实现 | 提供脱离真实 LLM 的演示卡片与校验响应，方便前端独立联调卡片交互 | 演示卡片内容与校验提示语由**后端 E** 自主定制 |
| **建局与引导** | `POST /stories`、`POST /stories/{run_id}/onboarding/answer` | 前端 A 调用 / 后端 E 实现 | 创建故事局；根据入口模式直接生成意图，或通过问答交互逐步采集玩家偏好直到意图收敛 | 引导卡片样式、问答共几轮结束、如何判定意图已充分由**后端 E** 自主决定 |
| **开局与确认** | `POST /stories/{run_id}/opening/stream`、`POST /stories/{run_id}/confirm` | 前端 A 调用 / 后端 E 实现 | 流式生成故事开局、标题与看山导语，并**固化主角锚点 `protagonist`**（此后重摇与各幕一律沿用不变）；确认锁定开局并推进至正式推演 | 开局生成策略、是否支持换一换/重生成及次数限制、开局与确认的并发互斥方案由**后端 E 与 C** 自主协商 |
| **幕推演与分支** | `POST /stories/{run_id}/stages/{stage_index}/stream`、`POST /stories/{run_id}/stages/{stage_index}/choose` | 前端 A 调用 / 后端 E 实现（调 D 检索） | 流式生成当前幕剧情与多分支选择（**改写必须注入 `WorldState.protagonist`，只借素材情节、不借答主身份**）；接收玩家选择（预设分支或自由输入）并更新世界状态，返回下一步是继续推演还是收束结局 | 每幕分支数量与形态、是否允许分支回溯/重选、世界状态摘要算法、**多少轮后进入结局**由**后端 E** 自主决策 |
| **检索与调试** | `StoryRetriever`、`POST /debug/search-preview` | 后端 D 实现 | 以故事导向 query（带「经历/后来/怎么样/后悔」等后缀）检索知乎原帖，**经故事性过滤（`story_filter` / `story_signal`）剔除观点文与说教文**后再去重、脱敏；提供开发环境检索调优接口 | 拆词策略、`story_signal` 评分算法与过滤阈值、并发检索条数、相关性排序公式与本地兜底素材库由**后端 D** 自主实现（**但故事导向 query 改写与故事性过滤不可省略**） |
| **结局与溯源** | `POST /stories/{run_id}/ending/stream` | 前端 B 调用 / 后端 E 实现 | 流式生成故事最终结局，并一次性返回全剧各幕融合的知乎原帖溯源清单 | 结局生成风格、溯源卡片的摘要截断与排版展示由**后端 E、D 与前端 B** 自主协作 |
