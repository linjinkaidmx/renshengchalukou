# 搜索 Agent · 现行架构（v2 主线 / PR #51 之后）

> 权威来源：`backend/app/core/search_agent.py`、`backend/app/core/main_agent.py`、
> `backend/app/core/pipeline/{branch_retrieval_agent,sequel_query_agent,guide_skill}.py`。
> 本文描述当前 main 分支的真实实现。旧的 `retrieve.py` 母问题/走向归纳体系已不在主线使用，
> 相关旧文档已删除。

---

## 一、模块定位

搜索 Agent 的产物是**Top1 整篇真实原帖 + 叙述式拆分稿 + 备用 4 篇原文**（`OpeningSearchPackage`），生产不做正文切片。
它自己**不写故事、不生成结局**；生成首幕/续写的大模型调用属于下游 Agent，不在本模块内。

按调用方式分两层：

- **开局检索**：造词、过滤、打分、分桶仍是纯规则；**Top1 选出后**在搜索 Agent 内调用一次大模型做叙述式拆分（`build_source_digest`）。
- **续集/分支检索**：造词与适配评估走大模型（`chat_json`），但**搜索执行层仍是纯规则**、与开局共用同一套过滤打分。

---

## 二、三个调用时机

| 时机 | 触发位置 | 入口函数 | 造词方式 | 产出 |
|---|---|---|---|---|
| 开局（现行快速通道） | `quick_open_stream` | `search_opening_package` | 检索规则 + Top1 拆分一次 LLM | Top1 原文 + 拆分稿 + 备用 4 篇 |
| 开局（旧三开头链路） | `prepare_openings` | `search_initial_top3_posts` (`:889`) | 规则 | 搜 5 篇 → Top 3 |
| 续集/补层 | 拼接循环 `:607` `SequelQueryAgent.generate_sequel_queries` → `:615` | `search_sequel_top1_post` (`:1085`) | LLM（读停驻点、已收集素材、上一轮词，防重复） | 去重后 Top 1 原帖 |
| 用户选择后 | `main_agent.py:955` `BranchRetrievalAgent.retrieve_suitable_post` | 内部造词 (`:288`) → 派生分支缺口 (`:291`) → 检索 (`:311`) → 适配评估 | LLM（造词 + `chat_json` 判适配） | 帖 + 适配分/理由 + 新缺口 |

> 另有一个通用入口 `search_materials(directive)` (`:564`)，吃 `RetrievalDirective`、返回 `SearchResult`，
> 目前无生产调用，属预留接口。

---

## 三、共用检索流水线

开局与续集都走 `_score_raw_candidates` (`:789`)，顺序固定：

### 1. 造词

- 开局：主题句前 16 字 + 最多 5 个关键词各造一条，最多 6 条查询（`:889-921`）；用户提到多少写多少、不硬凑。
- 有缺口时优先用缺口的 `retrieval_hints`（本身已是检索短语，不再拼后缀）。
- 后缀按题材：`surreal`/`horror` 用「真实经历」，其余用「后来怎么样了」（`:151-163`）。

### 2. 四层降级采集

`live_cli`（知乎 CLI，多条 query 线程池并发）→ `live_api`（开放平台，并发）→ `live_web`（站外长文兜底）→ `local_corpus`（本地素材库兜底）。
上一层不够才进下一层。每层命中数写入 `meta.breakdown`；三层实时源全空则 `degraded=true`。
CLI 并发改造后最坏耗时从 N×60 秒压到单条 60 秒。

### 3. 五道过滤闸门

1. 按 `content_id` 去重（排除已用过的帖子）
2. 标题含观点词（为什么/如何/是不是…）→ 丢
3. 正文不足字数、不像故事 → 丢（`body_is_story` 按题材判定是否要第一人称 + 时间线）
4. 话题相关性不丢、只分桶
5. **`hard_gate_reject`**：命中 `must_not`（用户雷区 / 题材禁忌 / 已发生事实）→ 直接淘汰

### 4. 缺口驱动打分（PR #51 核心）

```
总分 = w_gap × S_gap + w_craft × S_craft + w_anchor × S_anchor
```

- `S_gap`（0~10 主分）：`must_have` 具象词每个命中 +2.0（封顶 6）+ 检索短语命中 +0.5（封顶 2）+ 命中缺口类型特征词 +1.0（`:126-138`）。
- `S_craft`：原故事性分 × 3.0（第一人称、时间线、结局词、字数、赞同数、说教词扣减）。
- `S_anchor`：原话题加成（同话题 +2.5 / 沾边 +0.8 / 跑题 −2.0 / 无命中 −1.5）+ 关键词命中数 × 0.45。

阶段动态权重（`:108-112`）：

| 阶段 | `w_gap` | `w_craft` | `w_anchor` |
|---|---|---|---|
| `opening` 开局 | 0.50 | 0.15 | 0.35 |
| `branch` 用户选择后 | 0.75 | 0.15 | 0.10 |
| `ending` 结局前 | 0.85 | 0.10 | 0.05 |

静态关键词从主分降为「开局骨架、后期护栏」。

### 5. Top1 拆分与备用池

`search_opening_package` 在打分后只保留 Top1，其余最多 4 篇进 `OpeningSearchPackage.backup`。
`build_source_digest` 在搜索 Agent 内对 Top1 做一次叙述式拆分，回传五块内容：
一句话梗概、段落大纲、人物表、时间线+转折因果、可改写素材点；另带最多 4 条带段落号的原文锚点。
拆分稿字段固定但内容是叙述文本，不是故事正文；原文全文只留底和溯源，不直接喂给写手。
大模型不可用或调用失败时，回退到确定性规则拆分，并在 `digest.mode` 标 `rule_based`。

`StoryRun.blueprint_tables` 保存入口三表投影，`StoryRun.opening_search` 保存本轮搜索包；两者都不进对外响应。

### 6. 按缺口命中分桶

`S_gap ≥ 3.5` 进强命中桶，`≥ 1.5` 进弱命中桶，其余进未命中桶。**未命中桶分再高也不顶到前面**，比调权重更能保证效果。
旧公式分数保留在检索 `meta.scoring_shadow` 做影子诊断；
`gap=None` 时完全退回旧行为（旧路径与原四层降级保持不变）。

---

## 四、运行态叙事缺口 `NarrativeGap`

定义于 `pipeline/schemas.py:207`，挂在 `StoryRun.narrative_gap` 上持久化（旧存档缺字段自动补 `None`）。

| 字段 | 作用 |
|---|---|
| `phase` / `current_state` / `what_happened` | 当前阶段、主角现状、刚发生什么——给写手看，也做一致性校验 |
| `missing` / `gap_type` | **缺什么**（语义核心）+ 类型（动机/转折/代价/关系/信息/落点） |
| `retrieval_hints` / `must_have` / `must_not` | 从 `missing` 派生的检索层可执行形态：检索短语 / 命中加分实词 / 命中淘汰实词 |
| `source` | 派生来源标记 |

三个时机的缺口从哪来：

1. **开局**：三表先交主 Agent，`GapAgent.derive_gap(tables)`（主链路第一步）用**一次 LLM 判断**
   「当前缺什么」，产出 `NarrativeGap`（`source=main_agent_llm`）；LLM 不可用或返回不完整时
   回退 `guide_skill.derive_initial_gap(tables)` 规则派生（`source=entry_skill`）。
   `/stories` 建 run 时若前端没传 gap，就走这条：先 LLM、后规则兜底。
   雷区（表一 `avoid` + `immutable.user_avoid` + 表二 `element_blacklist`）合并去重进 `must_not`。
2. **用户选择后**：`BranchRetrievalAgent.derive_branch_gap()` (`:54`) 吃现成的 `ContinuityContext`
   （当前叙事、已确立事实、过去选择、阶段分），`phase_score ≥ 0.75` 自动切 `ending` 型缺口，写回 run。
3. **结局前**：由 `ending` 型缺口驱动，去找能回应代价的真实素材。

---

## 五、不变的四条底线

1. 检索的造词、过滤、打分、分桶仍零大模型；LLM 只用在两处：建 run 前 GapAgent 判断缺口、Top1 确定后的叙述式拆分。
2. 四层降级顺序固定；实时源全空时靠本地语料兜底。
3. 主链路只向拼接 Agent 交拆分稿与原文锚点；原文全文留底，备用 4 篇留作后续分支素材。
4. 拆分不写故事、不出选项；写首幕在 `StoryComposeAgent`，写续章/结局在 `ContinuationWriterAgent`。

---

## 六、验证

- 后端测试：`tests/test_narrative_gap.py`（6 个缺口回归测试：三表派生、硬闸门、
  高赞同但不对口不能压过缺口命中、无缺口旧行为、ending 切换、权重单调）、
  `tests/test_core_blueprint.py`（造词/后缀、CLI 并发屏障测试）、
  `tests/test_search_opening_package.py`（Top1、拆分、备用池与快速开局接入）。
- 相关 PR：#49 清理旧草稿入口、#50 CLI 并发与造词扩展、#51 缺口驱动打分重构、
  本次 PR（开局 Top1 拆分与备用池）。
