# 《人生岔路口》Multi-Agent 切片叙事与前瞻选择树引擎架构设计

> **模块定位**：后端 E（叙事引擎）核心技术架构定稿  
> **对齐契约**：[api-spec.md](file:///C:/Users/zzk11/Desktop/刘看山_人生岔路口/docs/api-spec.md)（定稿版 v4.2）  
> **核心理念**：去幕次化连贯故事流 × 帖子转折切片与三态临时素材库 × Agentic 六大核心能力 × 5 角色剧组式 Multi-Agent × 2 层滑动前瞻选择树与剪枝垃圾回收（Slice GC）

---

## 一、核心设计理念

传统互动叙事常见的两大痛点是：**「第 X 幕八股文式的割裂感」** 与 **「把整篇知乎长帖塞给大模型导致跨步跳戏或综述感」**。本引擎通过三项机制从根本上重构体验：

1. **去“幕次化”的连贯故事流**
   - 故事是一条从起点自然生长到终局的时间线，内部不按生硬的“第一幕 / 第二幕”舞台剧模板切分；对外仍兼容 [api-spec.md](file:///C:/Users/zzk11/Desktop/刘看山_人生岔路口/docs/api-spec.md) 的 `/stages/{stage_index}/stream` 与 `/choose` 契约，但内部每一步均沿同一位主角的连续因果链推进。
2. **帖子转折切片（Story Beat Slicing）与三态临时素材库**
   - 队友模块（后端 D）在开局根据玩家意图抓取 $X$ 篇（建议 $10 \sim 15$ 篇）高相关性知乎亲历贴后，引擎立即并发切分每篇帖子：**剥离开头进开局池、剔除结尾与纯说教噪音，仅将中间的转折与过程片段封装为带「进度水位」与「前置条件」的切片胶囊（`BodySliceCapsule`）存入本局临时素材库**。
3. **选项预绑定切片（Slice-Backed Choices）与 2 层前瞻树**
   - 每个中间切片天生分为两半：**前半截触发动作（`cause_action`）**与**后半截核心转折及原帖高光细节（`turning_point` + `vivid_details`）**。
   - 引擎为玩家生成的 3 个分支选项均**预绑定了各自对应的知乎切片**；并且后台始终提前推演好**当前层 + 后两层（2-Ply Lookahead）**的选择树。玩家一旦点击某个选项：
     - **0 延迟瞬时命中**已预生成好的剧情正文与下一步选项；
     - **立即剪枝（Prune）**：取消未选分支的所有后台异步任务；
     - **切片垃圾回收（Slice GC）**：将未选分支占用的切片从 `RESERVED` 状态瞬间释放回 `AVAILABLE`，供后续楼层重新抽取复用！

---

## 二、知乎帖子四分类剥离与六维切片胶囊

### 2.1 四分类剥离流水线

```mermaid
flowchart LR
    RAW["队友 D 抓取的 X 篇知乎原帖"] --> CLEAN["规则预清洗 (PreCleaner)\n剔除纯干货目录/序号清单"]
    CLEAN --> SLICER["SlicerAgent 并发切片\n识别[时间跃迁词 + 戏剧转折词]"]
    SLICER --> HEAD["1. HEAD (开局导火索)\n计算悬念张力 hook_tension"]
    SLICER --> BODY["2. BODY (中间过程切片 × N)\n封装为 BodySliceCapsule"]
    SLICER -.-> TAIL["3. TAIL (原帖大结局)\n直接剥离，防止开头抽到结尾"]
    SLICER -.-> NOISE["4. NOISE (观点说教/方法论)\n直接丢弃，消除综述感"]

    HEAD --> OPEN_POOL[("开头参考池")]
    BODY --> TEMP_POOL[("三态临时素材库\n(AVAILABLE / RESERVED / COMMITTED)")]
```

### 2.2 切片状态机与六维胶囊 Schema

临时素材库中的每个 `BodySliceCapsule` 携带以下关键字段以支撑后续的多层工具过滤：

| 字段 | 类型 | 作用说明 |
|---|---|---|
| `phase_score` | `float (0.10 ~ 0.95)` | 该片段在原帖叙事弧光中所处的进程水位（硬锁防跳步依据） |
| `stage_type` | `initial_attempt \| friction \| crisis \| climax` | 片段所属戏剧功能定位 |
| `preconditions` / `incompatible_tags` | `list[str]` | 触发所需的前置客观状态标签 / 绝对互斥的状态标签 |
| `cause_action` | `str` | 前半截：引发该转折的前因动作（用于生成给玩家的选项文案） |
| `turning_point` & `vivid_details` | `str` | 后半截：核心冲突转折与原帖高光感官细节（用于玩家选中后改写正文） |
| `emotional_polarity` | `float (-1.0 ~ 1.0)` | 情绪极性（用于感知器诊断是否陷入连续压抑） |
| `state` | `AVAILABLE \| RESERVED \| COMMITTED` | **三态生命周期**：空闲可抽 / 已被前瞻树节点暂占 / 已真实发生永久消费 |

---

## 三、Agentic 六大核心能力全景映射

本引擎严格围绕 Agentic 系统的**六大核心能力**设计闭环认知架构：

```mermaid
flowchart TB
    CORE["《人生岔路口》六维叙事引擎"]

    CORE --> P["1. 感知 Perception\nPerceptionModule"]
    CORE --> M["2. 记忆 Memory\nStoryBlackboard"]
    CORE --> PL["3. 规划 Planning\nDirectorAgent"]
    CORE --> R["4. 推理 Reasoning\nDirector + Critic"]
    CORE --> T["5. 工具使用 Tool Use\nAgentToolbox"]
    CORE --> S["6. 自我改进 Self-Improvement\nCritic + Rollout Reflection"]

    P --- P_DESC["• 解析玩家选项/自由文本带来的状态增量\n• 感知情绪曲线(防连续压抑)\n• 探测素材池前方弹药余量\n• 感知终局收束临界点"]
    M --- M_DESC["• 不可变核心记忆：ProtagonistProfile 主角锚点\n• 动态工作记忆：active_tags 状态标签集\n• 情景记忆：已发生切片与因果链轨迹"]
    PL --- PL_DESC["• 动态调节水位步长 (拖沓加速/细节放缓)\n• 规划工具调度序列与搭桥补抓策略\n• 规划何时推向终局节点"]
    R --- R_DESC["• 多步因果推导：跨答主切片嫁接合理性\n• 前瞻探针推导：判断选定切片后两步是否死胡同"]
    T --- T_DESC["• Tool P1: query_phase_window (水位窗口硬锁)\n• Tool P2: filter_preconditions (前置与互斥锁)\n• Tool P3: check_forward_viability (前瞻余量探针)\n• Tool P4: diversify_top3 (三向张力分化)"]
    S --- S_DESC["• CriticAgent 三尺审查：防早熟跳步/防吃书/防同质化\n• 跨层回溯反思：发现死胡同节点时自动替换并回收切片"]
```

---

## 四、5 角色「剧组式 Multi-Agent」与前瞻选择树

### 4.1 角色分工与 Actor-Critic 博弈

1. **`SlicerAgent`（素材解构师）**：并发读取队友 D 抓取的 $X$ 篇原帖，正则去噪后提取 `HeadSlice` 与 `BodySliceCapsule`，计算 `phase_score` 与标签。
2. **`OpeningAgent`（开局悬念师）**：从开头池匹配最具悬念的 `HEAD` 片段融合用户 Prompt 写出开局，固化不可变主角档案 `ProtagonistProfile`（跨步不变），并初始化水位 `current_phase = 0.10`。
3. **`DirectorAgent`（总导演）**：结合 `PerceptionFrame` 规划推进步长，依次调用 `AgentToolbox` 的水位窗口过滤、前置条件过滤与前瞻探针，为下一层提名走向分化（`bold` 激进 / `steady` 求稳 / `twist` 转向）的 Top 3 切片。
4. **`CriticAgent`（逻辑与时序督导）**：专门对 `DirectorAgent` 的提名进行三尺审查（是否超前早熟、是否与 `active_tags` 冲突或重复、是否选项同质化），不合格即驳回并附修改意见触发重选。
5. **`NarratorAgent`（沉浸式执笔作家）**：强制注入主角固定锚点（只借用知乎答主经历，绝不借用答主身份），将锁定切片的 `vivid_details` 编织为连贯小说正文与刘看山点评；在终局节点生成因果收束结局并揭晓知乎原帖溯源。

### 4.2 2 层滑动前瞻选择树与剪枝回收（Slice GC）

```mermaid
sequenceDiagram
    actor Player as 玩家
    participant Tree as LookaheadTree & GC
    participant Agents as Director + Critic + Narrator
    participant Pool as SlicePoolManager (三态池)

    Note over Tree,Pool: 开局预热期：构建 Root -> Depth 1 (3节点) -> Depth 2 (9节点)
    Tree->>Agents: 为 Depth 1 (A, B, C) 选片审查并预生成正文
    Agents->>Pool: reserve(S1->A, S2->B, S3->C)
    Tree->>Agents: 后台异步推演 Depth 2 (A1..3, B1..3, C1..3) 骨架
    Agents->>Pool: reserve(S4..S12)
    Note over Tree,Agents: 若在 Depth 2 发现某枝无合规后续(死胡同)，触发跨层反思替换对应的 Depth 1 切片

    Note over Player,Pool: 玩家点击选择[A]的瞬间（零等待 + 剪枝回收）
    Player->>Tree: choose("c1" / 节点 A)
    Tree-->>Player: 秒级读取 A.pregenerated_narrative 与子节点 A1/A2/A3
    Tree->>Tree: cancel B/C 子树下所有未完成异步任务
    Tree->>Pool: recycle_by_nodes(B, C 及其全部后代节点) -> S2, S3, S7~S12 全部退回 AVAILABLE！
    Tree->>Pool: commit(S1) -> 永久消费并记录入溯源表
    Tree->>Agents: 将 A 设为新根，后台异步为 A1/A2/A3 预写正文并向下生长新一层 Depth 2
```

---

## 五、模块目录结构（`backend/app/engine/`）

```text
backend/app/engine/
├── __init__.py
├── protocols.py                 # 共享契约类型 + StoryRetriever(D) / StoryRepository(C) 协议
├── adapters.py                  # 本地真实知乎素材检索器 & 内存仓储默认实现（零外部依赖可跑）
├── orchestrator.py              # 总控编排器（对外暴露 create / onboarding / opening / stage / choose / ending）
│
├── schemas/                     # 核心领域模型
│   ├── slice_capsule.py         # SliceState, HeadSlice, BodySliceCapsule
│   ├── blackboard_state.py      # StorySnapshot, PerceptionFrame, CriticVerdict, EpisodicStep
│   └── tree_node.py             # LookaheadNode, NodeRolloutStatus
│
├── blackboard/                  # 记忆中枢与三态临时素材库
│   ├── slice_pool.py            # SlicePoolManager（水位/前置检索、reserve、commit、recycle GC）
│   └── story_blackboard.py      # StoryBlackboard（主角锚点、路径轨迹、WorldState 导出）
│
├── slicer/                      # 知乎帖子解构与转折切片器
│   ├── pre_cleaner.py           # 正则剔除清单目录与纯说教噪音段
│   └── slicer_agent.py          # SlicerAgent（并发切出 HEAD + 带水位与前置条件的 BODY）
│
├── cognition/                   # 感知层与确定性工具箱
│   ├── perception.py            # PerceptionModule（意图/情绪/余量/终局四维感知）
│   └── tools.py                 # AgentToolbox（Tool P1~P4 水位锁、前置锁、探针、分化选择）
│
├── agents/                      # 5 角色剧组式 Multi-Agent
│   ├── base_agent.py            # BaseAgent（异步 OpenAI 兼容调用 + 启发式安全降级）
│   ├── opening_agent.py         # OpeningAgent（挑悬念 HEAD、写开局、锁死主角档案）
│   ├── director_agent.py        # DirectorAgent（结合感知调用工具链提名 Top 3）
│   ├── critic_agent.py          # CriticAgent（三尺审查防早熟/防吃书/防雷同）
│   └── narrator_agent.py        # NarratorAgent（注入主角锚点写连贯正文、看山旁白与因果结局）
│
└── tree/                        # 2 层滑动前瞻选择树与剪枝垃圾回收
    ├── lookahead_tree.py        # LookaheadTreeManager（维护当前根、节点索引与后台任务池）
    ├── speculative_runner.py    # SpeculativeRunner（后台展开 2 层 + 预写正文 + 死胡同回溯）
    └── pruner_gc.py             # BranchPrunerGC（剪枝废弃分支、取消协程、回收切片回池）
```
