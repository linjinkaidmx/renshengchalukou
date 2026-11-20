# 《人生岔路口》接口分配与契约文档（定稿版 v4.2）

> 架构：独立前端 `frontend/`（Vite + React + TS） × 独立后端 `backend/`（FastAPI + PostgreSQL）
> 前缀：`/api/v1` ｜ 全时间字段统一带时区 ISO 8601（如 `2026-11-16T02:00:00Z`） ｜ 所有 ID 均为 `string`（UUID 或知乎原始 ID）
> 自由度约定：本文档规定接口契约与出参入参规范；引导轮数、故事总幕数与完结判定、开局重摇次数、分支表现形式以及检索/并发锁/超时等内部实现策略，均由各对应模块负责人自主决定（文中数值为缺省参考值）。
> **v4.2 变更（落地「编织手感」两处硬约束）**：
> 1. **跨幕叙事身份锚点**——`WorldState` 新增 `protagonist`（§4.2），开局生成时固化（§11），此后每幕改写强制注入（§13），`save_opening` / `record_choice` 负责落库（§18）；解决了「第一人称叙事下『我』每幕换人」的断裂。
> 2. **检索故事性过滤**——`SearchPlan` 新增 `story_filter`、`ZhihuPostRef` 新增 `story_signal`（§4.2 / §4.3），`StoryRetriever` 职责显式化（§17），`/debug/search-preview` 回传评分便于调优（§16）；解决了「观点文混入素材导致综述感」。

---

## 一、HTTP 接口（后端 C 负责实现）

### 1. `GET /api/v1/auth/me`
- **功能**：获取当前登录态与鉴权模式；`lks_sid` 无效或未登录时返回 `authenticated: false, user: null`。
- **Res `data`**：`{ "authenticated": true, "auth_mode": "mock|zhihu", "user": User | null }`
  - `User`：`{ "id": "uuid", "zhihu_uid": "string|null", "nickname": "...", "avatar_url": "string|null", "auth_source": "mock|zhihu" }`（mock 用户 `zhihu_uid` 为 `null`；知乎 uid 全链路按 `string` 传递）

### 2. `POST /api/v1/auth/mock-login`
- **功能**：开发/演示期模拟登录（仅 `AUTH_MODE=mock` 可用，否则 `404/40004`）；同昵称复用同一 mock 用户，签发 7 天 `lks_sid`，认领当前 `lks_anon` 游客局并轮换 `lks_anon`。已登录时调用则先销毁旧会话再签发。
- **Req**：`{ "nickname": "string|null" }`（`1..32` 字，缺省为 `"看山旅人"`）→ **Res `data`**：`{ "user": User, "claimed_runs_count": 1 }`

### 3. `GET /api/v1/auth/zhihu/login`
- **功能**：发起知乎 OAuth 授权跳转（仅 `AUTH_MODE=zhihu` 可用，否则 `404/40004`），写 `lks_oauth_nonce` 后 `302` 至 `https://openapi.zhihu.com/authorize?redirect_uri=...&app_id=...&response_type=code`。

### 4. `GET /api/v1/auth/zhihu/callback`
- **功能**：接收知乎授权回调 → 单次消费 `lks_oauth_nonce` → 换取 token → 拉取 `/user`（`uid` 转 `string`）→ upsert `users` → 建 7 天会话 → 认领游客局并轮换 `lks_anon` → `302` 至 `${FRONTEND_BASE_URL}/auth/success`。
- **Query**：兼容 `authorization_code` 或 `code`。
- **失败跳转**：`302` 至 `${FRONTEND_BASE_URL}/auth/error?reason=<reason>`，`reason` 枚举：
  `access_denied`（code 缺失/用户取消）｜`invalid_nonce`（nonce 缺失或过期）｜`token_exchange_failed` ｜`userinfo_failed`。

### 5. `POST /api/v1/auth/logout`
- **功能**：销毁当前 `lks_sid` 对应会话，清除 `lks_sid` 并轮换 `lks_anon`；未登录时调用同样返回成功（幂等）。
- **Res `data`**：`{ "logged_out": true }`

### 6. `GET /api/v1/stories`
- **功能**：分页查询当前 Actor 的历史故事列表，按 `updated_at DESC` 排序。
- **Query**：
  - `status?`：`"in_progress"`（= `onboarding|intent_ready|opening_ready|running|ending_ready`）｜`"completed"` ｜任一具体 `RunStatus`；其它值返回 `400/10001`；
  - `limit=20`（`1..50`）、`offset=0`（`≥0`）。
- **Res `data`**：`{ "total": 3, "items": [StoryListItem] }`
  - `StoryListItem`：`{ "run_id", "title", "entry_mode": "guided|prompt|random", "status": RunStatus, "current_stage": int, "total_stages": int, "opening_preview": "string|null"（opening_text 前 60 字）, "created_at", "updated_at" }`

### 7. `GET /api/v1/stories/{run_id}`
- **功能**：拉取单局完整存档（`get_owned_run()` 校验归属），供全阶段断线/刷新恢复与历史回看。
- **Res `data`**（`StoryDetail`）：
  ```json
  {
    "run_id": "uuid", "title": "雨夜辞职信", "entry_mode": "guided",
    "status": "running", "current_stage": 2, "total_stages": 5,
    "next_card": null, "intent": { "entry_mode": "guided", "situation": "...", "tone": "...", "takeaway": "...", "extra_keywords": [], "persona_hint": null },
    "opening_text": "...", "kan_shan_greeting": "...",
    "ending_text": null, "kan_shan_closing": null,
    "regenerate_remaining": 4,
    "stages": [
      {
        "stage_index": 1, "stage_status": "chosen",
        "narrative_text": "...", "kan_shan_comment": "...",
        "allow_custom_input": true,
        "choices": [{ "id": "c1", "label": "...", "hint": null }, { "id": "c2", "label": "...", "hint": "..." }],
        "chosen_choice_id": "custom", "chosen_label": "我决定先去找老板谈谈", "custom_text": "我决定先去找老板谈谈"
      },
      {
        "stage_index": 2, "stage_status": "ready",
        "narrative_text": "...", "kan_shan_comment": "...",
        "allow_custom_input": true,
        "choices": [{ "id": "c1", "label": "...", "hint": null }],
        "chosen_choice_id": null, "chosen_label": null, "custom_text": null
      }
    ],
    "sources": []
  }
  ```
  > 示例为第 2 幕已生成、待选择的推演中状态。字段规则：
  > - 未生成字段一律 `null`（不用 `{}` / `""`）；`next_card` 仅 `status == "onboarding"` 时非空；`intent` 自 `intent_ready` 起非空。
  > - `stages` 仅含 `1..total_stages` 行，按 `stage_index` 升序；「`generating` 且锁已过期」的行不返回；`generating` 行的 `narrative_text` 为 `""`、`choices` 为 `[]`。
  > - `sources` 为 `StageSourceGroup[]`，仅 `status == "completed"` 时返回，其余为 `[]`（防剧透）。

---

## 二、HTTP & SSE 接口（后端 E 负责实现，注入 `get_or_create_actor()` / `get_owned_run()`）

### 状态机总览

```mermaid
stateDiagram-v2
    [*] --> onboarding: POST /stories (guided)
    [*] --> intent_ready: POST /stories (prompt / random)
    onboarding --> onboarding: answer (继续收集意图)
    onboarding --> intent_ready: answer (意图收敛)
    intent_ready --> opening_ready: opening/stream done
    opening_ready --> opening_ready: opening/stream regenerate=true
    opening_ready --> running: confirm
    running --> running: choose (非终幕, current_stage+1)
    running --> ending_ready: choose (终幕, 由后端 E 判定收束)
    ending_ready --> completed: ending/stream done
    completed --> [*]
```

`RunStatus = "onboarding" | "intent_ready" | "opening_ready" | "running" | "ending_ready" | "completed"`
`current_stage` 语义：`onboarding` 至 `opening_ready` 为 `0`；`running` 时为当前待推演/待选择的幕；`ending_ready`/`completed` 保持为终幕索引（缺省等于 `total_stages`）。
> 自由度说明：引导何时收敛（`onboarding -> intent_ready`）以及多少轮抉择后触发终幕（`running -> ending_ready`），均由后端 E 根据剧情与交互节奏自主判定。

### 8. `GET /api/v1/demo/cards` & `POST /api/v1/demo/cards/validate`
- **功能**：提供脱离 LLM 的演示卡片与答案校验（缺省参考 3 轮），供前端 A 独立验收卡片组件（无需 Actor，不落库）。
- **GET Res `data`**：`{ "cards": AskCardSchema[] }` ｜ **POST Req**：`CardAnswerPayload` → **Res `data`**：`{ "valid": true, "normalized_text": "..." }`（校验失败返回 `400/10001`，`message` 说明原因）

### 9. `POST /api/v1/stories`
- **功能**：创建故事局并写占位标题（`prompt` 取 `user_prompt` 前 18 字，`guided/random` 为 `"未命名岔路口"`）。`prompt/random` 同步调用快速 LLM 生成 `StoryIntent`（参考超时 15s，失败返回 `502/50002` 且不落库）。新游客首次调用自动下发 `lks_anon`。
- **Req**：`{ "entry_mode": "guided|prompt|random", "user_prompt": "string|null", "total_stages": 5 }`
  > 校验：`total_stages` 为参考幕数上限（缺省 `5`，具体区间与动态收束策略由后端 E 自主决定）；`prompt` 模式 `user_prompt` 必填 `1..300` 字；其它模式 `user_prompt` 忽略。
- **Res `data`**：
  - `guided`：`{ "run_id": "...", "title": "未命名岔路口", "status": "onboarding", "next_card": AskCardSchema, "intent": null }`
  - `prompt|random`：`{ "run_id": "...", "title": "...", "status": "intent_ready", "next_card": null, "intent": StoryIntent }`

### 10. `POST /api/v1/stories/{run_id}/onboarding/answer`
- **功能**：提交引导卡片答案；未收敛返回下一张卡片，意图收敛后输出 `StoryIntent`（具体轮数与收敛判定由后端 E 自主实现，缺省参考 3 轮）。
- **Req**：`CardAnswerPayload`，如 `{ "card_id": "card_01", "action": "submit", "selected_option_ids": ["opt_1"], "custom_text": null }`
  > 卡片校验（失败 `400/10001`）：`skip` 仅当卡片 `allow_skip`；`submit` 时 `selected_option_ids` 须为该卡选项 ID 子集且数量 ≤ `max_select`；仅填自由输入时 `selected_option_ids: []`（**不传 `"custom"`**），`custom_text` 长度 ≤ `max_length` 且仅当 `allow_custom_input`；`required` 卡片 `submit` 时选项与 `custom_text` 至少其一。
- **判定顺序**：
  1. `card_id` 已有作答记录：答案相同（`action`、`selected_option_ids` 集合、`custom_text` 均一致）→ 幂等返回该轮当时结果 `200`；答案不同 → `409/40009`；
  2. `status != "onboarding"` 或 `card_id != next_card.card_id` → `409/40009`；
  3. 对照当前 `next_card` 执行上述卡片校验，失败 `400/10001`；
  4. 调 LLM 生成下一卡/意图（参考超时 15s，失败 `502/50002`）后，`save_onboarding_answer` 以 `status='onboarding' AND next_card_json->>'card_id' = :card_id` 条件更新；返回 `None`（被并发请求抢先）时回到步骤 1 重新判定（至多 1 次）。
- **Res `data`**：`{ "completed": bool, "status": "onboarding|intent_ready", "next_card": AskCardSchema|null, "intent": StoryIntent|null }`

### 11. `POST /api/v1/stories/{run_id}/opening/stream`（SSE）
- **功能**：流式生成开局正文，正文结束后补全 10~18 字 `title` 与 `kan_shan_greeting`，并结合 `StoryIntent.persona_hint` 固化主角锚点 `protagonist`（`name`、`gender`、`age`、`background`）写入 `WorldState`，经 `save_opening` 原子落库（后续幕次始终保持该主角设定不变）。`regenerate=true` 时**只重写文案、沿用首次固化的 `protagonist`**，不得重新抽取主角（避免重摇后主角身份漂移）；重摇时 `title` 与 `kan_shan_greeting` 一并重写。`regenerate` 仅表示对开局背景文案“换一换”（是否限制次数与具体重生成策略由后端 E 与前端 A 自主决定，缺省上限参考 5 次）。
- **Req**：`{ "regenerate": false }`
- **判定顺序**（进入 SSE 前）：
  1. `status` 为 `running` 及之后，或为 `onboarding` → `409/40009`；
  2. `status == "opening_ready"` 且 `regenerate=false` → 直接回放；
  3. `status == "opening_ready"` 且 `regenerate=true` 且超出重摇上限（缺省 `regenerate_count >= 5`）→ `409/40011`；
  4. 其余（`intent_ready` 任意 `regenerate`，或 `opening_ready` + `regenerate=true`）→ 抢锁 `0`，失败 `409/40010`。
- **落库规则**：`save_opening` 在同一事务内校验 `lock_token` 有效且 `status IN ('intent_ready','opening_ready')`，成功后写入正文/标题/开场白、`status='opening_ready'`，若为重摇则 `regenerate_count += 1`（**仅成功重摇计数**）。失败或断连保留旧开局。
- **SSE Events**：
  - `status`：`{ "message": "..." }`
  - `delta`：`{ "text": "..." }`（仅 `opening_text` 片段）
  - `done`：`{ "title": "...", "opening_text": "...", "kan_shan_greeting": "...", "status": "opening_ready", "regenerate_remaining": 4 }`
  - `error`：`{ "code", "message", "request_id" }`

### 12. `POST /api/v1/stories/{run_id}/confirm`
- **功能**：锁定开局并将状态推进至第 1 幕。
- **Req**：`{}` → **Res `data`**：`{ "run_id": "...", "status": "running", "current_stage": 1 }`
- **实现**：调用 `confirm_opening()`，单条 SQL 条件更新：`status='opening_ready'` **且** 不存在未过期的 `stage_index=0` 锁 → 置 `status='running', current_stage=1`。返回 `None` 时重读判定：
  - 锁 `0` 仍有效（正在重摇）→ `409/40010`；
  - 已为 `running` 且 `current_stage == 1` 且第 1 幕未 `chosen` → 幂等 `200`；
  - 其余 → `409/40009`。
  > 与重摇的竞态由双向条件兜底：confirm 检查锁 `0`，`save_opening` 检查 `status`，二者不会同时成功（具体并发互斥实现由后端 C 与 E 自主协调）。

### 13. `POST /api/v1/stories/{run_id}/stages/{stage_index}/stream`（SSE）
- **功能**：执行第 `n` 幕「检索知乎原帖 → 第一人称改写叙事 → 生成多分支抉择与看山点评」，或回放已生成幕。分支形态与数量由后端 E 自主设计（缺省 2~3 个预设分支 + 可选自由输入）。
- **跨幕身份硬约束**：后端 E 在每幕叙事改写 Prompt 中必须强制注入 `WorldState.protagonist`（`name`、`gender`、`age`、`background`）——无论检索到哪位知乎答主的素材，**只借用其情节走向，不借用答主身份**（答主姓名、账号、经历时间线一律不继承），确保第一人称「我」跨幕身份始终一致。
  > 缺省兜底：若历史局 `world_state.protagonist` 为空（v4.1 及更早生成的存档），后端 E 须先由 `intent.persona_hint` 或已生成的开局正文推定一份档案，随该幕 `record_choice` 的 `next_world_state` 回写 `world_state`，此后各幕一律沿用，不再重推。
- **Req**：`{}`
- **判定顺序**（进入 SSE 前）：
  1. `n < 1` 或 `n > total_stages` → `400/10001`；
  2. 该幕已落库（`ready|chosen`）→ 直接回放（`running`/`ending_ready`/`completed` 状态均可）；
  3. `status != "running"` 或 `n != current_stage` → `409/40009`；
  4. 抢锁 `n`，失败 → `409/40010`；成功则流式生成，`save_stage_result` 落库后发 `done`。
- **SSE Events**：
  - `status`：`{ "stage": 1, "phase": "searching|writing", "message": "..." }`
  - `delta`：`{ "stage": 1, "text": "..." }`（仅 `narrative_text` 片段）
  - `choices`：`{ "stage": 1, "kan_shan_comment": "...", "allow_custom_input": true, "choices": ChoiceOption[] }`
  - `done`：`{ "stage": 1, "stage_status": "ready|chosen", "narrative_text": "...", "chosen_choice_id": "string|null", "chosen_label": "string|null" }`（回放已选幕时 `stage_status = "chosen"` 并带回已选项，其余情况两字段为 `null`）
  - `error`：`{ "code", "message", "request_id" }`

### 14. `POST /api/v1/stories/{run_id}/stages/{stage_index}/choose`
- **功能**：原子记录本幕预设选择或自由输入行动，增量更新 `WorldState` 并由后端 E 自主决定是进入下一幕（`next_action="next_stage"`）还是收束进入结局（`next_action="ending"`）。
- **Req**：`{ "choice_id": "c1", "custom_text": null }`
- **选择校验规则**（失败 `400/10001`）：
  - `"custom"` 为系统保留 ID，预设选项禁止使用；
  - `choice_id == "custom"`：要求该幕 `allow_custom_input == true`，`custom_text` 必填 `1..200` 字（去首尾空白后），`chosen_label` 存 `custom_text` 原文；
  - 选预设项：`choice_id` 须存在于该幕 `choices`，`custom_text` 必须为 `null`；`chosen_label` 存该项 `label`。
- **判定顺序与并发**：
  1. `n < 1` 或 `n > total_stages` → `400/10001`；
  2. 该幕已 `chosen`：选择相同（`choice_id` 与 `custom_text` 均一致）→ 幂等 `200`（返回当时结果）；否则 `409/40009`；
  3. `status != "running"` 或 `n != current_stage` 或该幕不存在/非 `ready` → `409/40009`；
  4. 执行上述选择校验，失败 `400/10001`；
  5. 调摘要 LLM 生成 `next_world_state` 并判定是否完结（参考超时 8s，超时/失败可降级为规则拼接：将本幕选择追加到 `summary_so_far`，不阻塞玩家）；
  6. `record_choice` 在同一事务内条件更新（`stage_status='ready' AND run.status='running' AND run.current_stage=:n`），返回 `False`（被并发请求抢先）时回到步骤 2 重新判定（至多 1 次）。
- **Res `data`**：`{ "run_id": "...", "accepted_stage": 1, "next_action": "next_stage|ending", "next_stage": 2, "status": "running|ending_ready" }`
  > `next_stage` 类型 `int | null`：继续推演时为 `n+1`（DB `current_stage` 同步置为 `n+1`）；判定进入结局时为 `null`（DB `current_stage` 保持终幕索引，`status='ending_ready'`）。具体何时进入结局由后端 E 自主决定。

### 15. `POST /api/v1/stories/{run_id}/ending/stream`（SSE）
- **功能**：流式生成结局收束，并一次性揭晓全剧各幕所融汇的知乎原帖溯源清单。
- **Req**：`{}`
- **判定顺序**：`completed` → 直接回放；`ending_ready` → 抢锁 `99`（失败 `409/40010`）后生成，`save_ending` 校验 token 与 `status='ending_ready'` 后落库并置 `completed`；其他状态 → `409/40009`。
- **SSE Events**：
  - `status`：`{ "message": "..." }`
  - `delta`：`{ "text": "..." }`（仅 `ending_text` 片段）
  - `source_summary`：`{ "kan_shan_closing": "...", "stages": StageSourceGroup[] }`
  - `done`：`{ "ending_text": "...", "status": "completed" }`
  - `error`：`{ "code", "message", "request_id" }`

---

## 三、后端内部契约与调试接口（后端 C / D / E 对齐）

### 16. `POST /api/v1/debug/search-preview`（仅 `APP_ENV=dev` 时挂载路由，生产 `404/40004`）
- **功能**：脱离主故事流调试检索拆词、故事导向 query 与命中原帖评分，用于检索策略调优与回归评测；响应须完整回传 `plan`（含 `story_filter`）与每条帖子的 `story_signal`，以便校准故事性阈值。
- **Req**：`RetrievalContext` → **Res `data`**：`RetrievalResult`（内部完整版，含 `content_text` 全文与 `rank_score`）

### 17. `StoryRetriever` Protocol（后端 D 实现 → E 调用）
- **功能**：根据开局、剧情状态快照与已用帖子列表，执行故事导向检索与过滤，返回本幕参考的亲历故事原帖（全败时返回本地兜底素材并置 `degraded=true`，不抛异常）。
```python
class StoryRetriever(Protocol):
    async def retrieve(self, ctx: RetrievalContext) -> RetrievalResult:
        """
        职责：
        1. 故事导向 query 改写（裸关键词 → 带「经历/后来/怎么样/后悔」等后缀）
        2. 并发检索 + 去重（过滤 exclude_content_ids）
        3. 【故事性过滤】：按 SearchPlan.story_filter 与 story_signal 识别并过滤观点文/说教文，仅返回亲历故事
        4. 相关性重排
        5. 失败兜底（全败、或过滤后无有效故事帖，均返回本地素材并置 degraded=true，兜底素材同样带 story_signal）
        """
```

### 18. `StoryRepository` Protocol（后端 C 实现 → E 调用）
- **功能**：隔离数据库与引擎逻辑。所有返回 `bool` / `None` 的写方法均为**条件更新**，`False` / `None` 表示条件不满足、未写入任何数据。底层并发与锁实现细节由后端 C 自主维护。
```python
class StoryRepository(Protocol):
    # —— 故事主表 ——
    async def create_run(self, data: StoryRunCreate) -> StoryRunEntity: ...
    async def get_run(self, run_id: str) -> StoryRunEntity | None: ...
    async def list_user_runs(self, user_id: str | None, anon_token: str | None, status: str | None, limit: int, offset: int) -> tuple[int, list[StoryRunEntity]]: ...
    async def claim_anon_runs(self, anon_token: str, user_id: str) -> int: ...  # UPDATE ... SET user_id=:uid, anon_token=NULL WHERE anon_token=:a AND user_id IS NULL

    # —— 引导 ——
    async def get_onboarding_answer(self, run_id: str, card_id: str) -> OnboardingAnswerRecord | None: ...
    async def save_onboarding_answer(self, run_id: str, record: OnboardingAnswerRecord, next_card: AskCardSchema | None, intent: StoryIntent | None) -> StoryRunEntity | None: ...
        # 条件：status='onboarding' AND next_card_json->>'card_id'=record.card_id；intent 非空时置 status='intent_ready'

    # —— 开局 ——
    async def save_opening(self, run_id: str, lock_token: str, title: str, opening_text: str, kan_shan_greeting: str, is_regenerate: bool, protagonist: ProtagonistProfile | None = None) -> bool: ...
        # 条件：锁 0 token 有效 AND status IN ('intent_ready','opening_ready')；同步将固化的 protagonist 写入 world_state_json（后续幕次保持不变）
        # protagonist 传 None 时一律保留 world_state 中原值、不得清空或覆盖：重摇（is_regenerate=true）与缺省调用都必须沿用首次固化档案
    async def confirm_opening(self, run_id: str) -> StoryRunEntity | None: ...
        # 条件：status='opening_ready' AND NOT EXISTS(锁 0 未过期)

    # —— 锁（参考语义见 §5.3）——
    async def acquire_stage_lock(self, run_id: str, stage_index: int, ttl_seconds: int = 180) -> str | None: ...
    async def release_stage_lock(self, run_id: str, stage_index: int, lock_token: str) -> None: ...

    # —— 幕次 ——
    async def list_stages(self, run_id: str) -> list[StoryStageEntity]: ...  # 仅 1..total_stages，过滤过期 generating 行
    async def get_stage_detail(self, run_id: str, stage_index: int) -> StoryStageEntity | None: ...  # 同上过滤
    async def save_stage_result(self, stage: StageSaveInput, lock_token: str, sources: list[ZhihuPostRef]) -> bool: ...
        # 条件：锁 n token 有效；置 stage_status='ready' 并写入 stage_sources（INSERT ... ON CONFLICT (run_id, content_id) DO NOTHING，重复帖子静默跳过）
    async def record_choice(self, run_id: str, stage_index: int, choice_id: str, label: str, custom_text: str | None,
                            next_world_state: WorldState, next_status: str, next_current_stage: int) -> bool: ...
        # 条件：stage_status='ready' AND run.status='running' AND run.current_stage=:stage_index
        # 终幕：next_status='ending_ready', next_current_stage=当前终幕索引

    # —— 结局与溯源 ——
    async def save_ending(self, run_id: str, lock_token: str, ending_text: str, kan_shan_closing: str) -> bool: ...
        # 条件：锁 99 token 有效 AND status='ending_ready'；成功置 status='completed'
    async def list_used_content_ids(self, run_id: str) -> list[str]: ...
    async def get_run_sources(self, run_id: str) -> list[StageSourceGroup]: ...  # 已转换为 ZhihuPostCard
```

---

## 四、共享 Schema 速查

> 前后端共享：后端 Pydantic 模型为唯一事实来源，前端 TS 类型据此生成/手写对齐。`?` 表示可为 `null`。

### 4.1 卡片与意图
- **`AskCardSchema`**：`{ card_id: str, round: int, total_rounds: 3, type: "single"|"multiple"|"text", title: str, description: str?, required: bool, allow_skip: bool, allow_custom_input: bool, custom_input_placeholder: str?, options: CardOption[], max_select: int, max_length: int }`（`total_rounds` 为参考值，实际总轮数由后端 E 动态决定）
  - `CardOption`：`{ id: str, label: str, hint: str? }`
  - `type == "single"` 时 `max_select = 1`；`type == "text"` 时 `options = []`、`allow_custom_input = true`；`max_length` 缺省 `200`。
- **`CardAnswerPayload`**：`{ card_id: str, action: "submit"|"skip", selected_option_ids: str[], custom_text: str? }`（`skip` 时 `selected_option_ids: []`、`custom_text: null`）
- **`OnboardingAnswerRecord`**：`{ card_id: str, round: int, action: "submit"|"skip", selected_option_ids: str[], custom_text: str?, result_next_card: AskCardSchema?, result_intent: StoryIntent?, answered_at: datetime }`（存当轮结果以支持幂等回放）
- **`StoryIntent`**：`{ entry_mode: "guided"|"prompt"|"random", situation: str, tone: str, takeaway: str, extra_keywords: str[], persona_hint: str? }`

### 4.2 剧情
- **`ProtagonistProfile`**：`{ name: str, gender: str, age: str, background: str }`（主角固定锚点设定，开局时由 `StoryIntent.persona_hint` 固化生成；一旦写入 `WorldState` 即不可变——重摇开局与后续每一幕均不得改写）
- **`ChoiceOption`**：`{ id: str, label: str, hint: str? }`（`id` 禁止为 `"custom"`）
- **`WorldState`**：`{ protagonist: ProtagonistProfile?, established_facts: str[], relationships: str[], inventory_or_clues: str[], summary_so_far: str }`（`onboarding` 阶段 `protagonist` 为 `null`；开局生成时写入，其余四项初始为空）
- **`StoryFilter`**：`{ require_first_person: bool, require_timeline: bool, min_content_length: int }`（缺省 `true, true, 200`；命中即保留的硬性前置条件，具体判定算法由后端 D 自主实现）
- **`SearchPlan`**：`{ stage_goal: str, queries: str[], prefer_types: str[], story_filter: StoryFilter }`（`queries` 须为故事导向 query，含「经历/后来/怎么样/后悔」等后缀，而非裸关键词；`story_filter` 必填，随计划一并下传检索管道）

### 4.3 检索
- **`RetrievalContext`**：`{ run_id: str, stage_index: int, total_stages: int, intent: StoryIntent, opening_text: str, world_state: WorldState, last_choice_label: str?, exclude_content_ids: str[] }`
- **`RetrievalResult`**：`{ plan: SearchPlan, posts: ZhihuPostRef[], degraded: bool }`
  > `degraded=true` 覆盖两种情形：① 检索全败；② 检索有命中但经 `story_filter` + `story_signal` 过滤后无有效亲历故事帖。两种情形一律改返回本地兜底素材（兜底素材同样须带 `story_signal`，可按素材自身特征标注，不得留空）。
- **`StorySignal`**：`{ is_story: bool, has_timeline: bool, has_ending: bool, story_score: float }`（`story_score ∈ [0,1]`，低于阈值的帖子由后端 D 过滤；阈值缺省参考 `0.5`，具体取值由后端 D 结合评测自主确定并在局内保持一致）
- **`ZhihuPostRef`**（**后端内部完整版**，仅 D↔E 与 debug 接口使用）：`{ content_id: str, content_type: ContentType, title: str, author_name: str, author_avatar: str?, url: str, content_text: str, top_comments: str[], vote_up_count: int, comment_count: int, authority_level: str?, rank_score: float, story_signal: StorySignal }`
  - `ContentType = "answer" | "article" | "other"`（后端 D 将知乎原始值统一转小写归一，未知类型归为 `"other"`）
  - `author_avatar` / `authority_level`：知乎 `zhihu_search` 文档会返回 `AuthorAvatar` / `AuthorityLevel`，此处设为可空以兼容本地兜底素材。
  - `story_signal`：后端 D 检索后对每条结果做「故事性评分」（识别第一人称、时间线、转折词「后来/结果/没想到」、结局感等信号），低于阈值的观点文/说教文直接过滤。该字段仅用于内部过滤与评测，**不落库、不出现在 `ZhihuPostCard`**，`stage_sources` 表亦不新增该列。
- **`ZhihuPostCard`**（**对前端公开版**，用于 `GET /stories/{id}.sources` 与 `source_summary`）：`{ content_id: str, content_type: ContentType, title: str, author_name: str, author_avatar: str?, url: str, excerpt: str, top_comments: str[], vote_up_count: int, comment_count: int, authority_level: str? }`
  > 合规与体积控制：`excerpt` 为 `content_text` 服务端截断 ≤ 200 字；`top_comments` ≤ 2 条、每条 ≤ 100 字；不含 `rank_score`。完整内容通过 `url` 跳回知乎原帖查看。
- **`StageSourceGroup`**：`{ stage_index: int, chosen_label: str?, posts: ZhihuPostCard[] }`

### 4.4 Repository 输入/实体
- **`StoryRunCreate`**：`{ user_id: str?, anon_token: str?, entry_mode: "guided"|"prompt"|"random", title: str, status: RunStatus, total_stages: int, next_card: AskCardSchema?, intent: StoryIntent? }`（`user_id` 与 `anon_token` 恰好其一非空）
- **`StoryRunEntity`**：`story_runs` 表一行的 Pydantic 映射（JSONB 列反序列化为对应 Schema：`next_card`、`onboarding_answers: OnboardingAnswerRecord[]`、`intent`、`world_state`）。
- **`StageSaveInput`**：`{ run_id: str, stage_index: int, search_plan: SearchPlan, narrative_text: str, kan_shan_comment: str, allow_custom_input: bool, choices: ChoiceOption[] }`
- **`StoryStageEntity`**：`story_stages` 表一行的映射（`choices: ChoiceOption[]`，不含锁字段）。

---

## 五、全局约定与安全规范

### 5.1 部署形态与 Cookie（前端所有请求必带 `credentials: "include"`）
- **首选：同源反代**（Cookie 一律 `HttpOnly; SameSite=Lax; Path=/`）
  - 本地：Vite `server.proxy` 将 `/api` → `http://127.0.0.1:8000`；
  - 生产：前端托管平台反代（如 Vercel `rewrites: [{ source: "/api/:path*", destination: "https://<backend>/api/:path*" }]`）或 Nginx 同域。浏览器视角前后端同源，无需 CORS。
- **兜底：跨站直连**（仅在无法反代时使用）：`COOKIE_SAMESITE=none`（强制 `Secure=true`）+ `CORSMiddleware(allow_origins=[FRONTEND_BASE_URL], allow_credentials=true)`。
  > ⚠️ 已知限制：Safari ITP 及 Chrome 第三方 Cookie 限制会拦截跨站 Cookie，导致游客身份与登录态丢失；演示环境禁止使用该形态。
- **3 个 Cookie**：
  - `lks_sid`：应用登录会话（DB 存 SHA-256，**有效期 7 天**），与知乎 `oauth_expires_at`（3600s）生命周期分离。
  - `lks_anon`：匿名游客标识（30 天）。`get_or_create_actor()` 注入所有 `/stories*` 路由：
    - 有效 `lks_sid` → Actor = 登录用户；
    - `lks_sid` 缺失、损坏或服务端会话已失效/注销 → 降级按游客处理：复用有效 `lks_anon`，否则签发新 `lks_anon`（`Set-Cookie`）；
    - 登录（认领游客局后）与登出时均**轮换** `lks_anon`，防止共用设备串号。
  - `lks_oauth_nonce`：发起 OAuth 时写入（5 分钟有效）。受限于知乎实测回调不返 `state`，仅校验 Cookie 存在、未过期并单次消费删除（**已知登录 CSRF 边界风险，黑客松阶段已接受**）。
- **归属校验**：`get_owned_run()` 依赖统一完成「run 存在（否则 `404/40004`）→ 属于当前 Actor（`run.user_id == user.id` 或 `run.anon_token == lks_anon`，否则 `403/20003`）」。

### 5.2 统一信封、错误码与限流
- **非流式统一信封**：`{ "code": 0, "message": "ok", "data": {}, "request_id": "req_..." }`；错误时 `data: null`。响应头同时回写 `X-Request-ID`。
- **全局异常接管**（后端 C）：`RequestValidationError`（FastAPI 默认 `422`）统一转为 **`HTTP 400 + code: 10001`**；未捕获异常转为 `500/50000`。
- **错误码表**：

| HTTP | code | 含义 |
|---|---|---|
| 400 | 10001 | 参数、卡片或选择校验失败（含非法 `status` 筛选值、`stage_index` 越界） |
| 401 | 20001 | 预留：需强登录态的接口（当前版本无） |
| 403 | 20003 | 非本人局 |
| 404 | 40004 | 资源不存在 / `AUTH_MODE` 不匹配 / 生产访问 `/debug/*` |
| 409 | 40009 | 状态机冲突（含重复提交不同答案/选择） |
| 409 | 40010 | 锁被占用（同阶段生成中）或生成中途锁被抢占 |
| 409 | 40011 | 单局开局重摇次数已用尽（缺省参考上限 5 次，永久性，不应重试） |
| 429 | 30001 | 频率限流（附 `Retry-After` 秒数头） |
| 500 | 50000 | 服务内部错误 |
| 502 | 50002 | 上游 LLM / 知乎接口异常或超时 |

- **频率限流（`429/30001` + `Retry-After`）**：覆盖 `POST /stories`、`/onboarding/answer`、`/opening/stream`、`/stages/{n}/stream`、`/ending/stream`，缺省参考每 Actor 每分钟 20 次（同时按 IP 每分钟 60 次兜底）；回放请求同样计数。限流在进入 SSE 前判定（具体限流阈值与实现方式由后端 C 自主调整）。

### 5.3 阶段锁（后端 C 参考实现）
- **锁存储**：复用 `story_stages` 表的 `lock_token` / `lock_expires_at` 列。`stage_index`：`0`=开局、`1..total_stages`=各幕、`99`=结局；`0/99` 行仅作锁占位。
- **`acquire_stage_lock(run_id, stage_index, ttl_seconds=180) -> str | None`**：单条原子语句
  `INSERT ... (stage_status='generating', lock_token=:new, lock_expires_at=now()+ttl) ON CONFLICT (run_id, stage_index) DO UPDATE SET lock_token=:new, lock_expires_at=now()+ttl WHERE story_stages.stage_status='generating' AND story_stages.lock_expires_at < now() RETURNING lock_token`；
  返回 `None` 即被占（或该幕已落库，调用方应先做状态判断）。
- **落库校验归属**：`save_opening` / `save_stage_result` / `save_ending` 均在同一事务内校验 `lock_token = :token AND lock_expires_at > now()`，失败返回 `False`（不写任何数据）。
- **`release_stage_lock(run_id, stage_index, lock_token)`**：仅当 token 匹配时生效——
  - `0/99` 占位行：直接删除；
  - `1..N` 行：若仍为 `generating`（未落库）则**删除该行**；若已落库（`ready`）则仅清空 `lock_token/lock_expires_at`。
- **崩溃兜底**：进程崩溃导致 `finally` 未执行时，残留 `generating` 行在 `lock_expires_at` 过期后可被重新抢锁覆盖；读接口将「`generating` 且锁已过期」的行视为**不存在**。

### 5.4 SSE 通用协议与断连恢复
- **请求方式**：所有 SSE 均为 `POST` + `Accept: text/event-stream`，前端使用 `fetch` + `ReadableStream`（`consumeSSE()`），不用原生 `EventSource`。服务端每 15 秒发送 `: ping` 注释保活。
- **前置校验**：限流（`429`）、归属（`403/404`）、参数（`400`）、状态机（`409/40009`）、重摇上限（`409/40011`）、抢锁（`409/40010`）均在**进入 `EventSourceResponse` 之前**完成，失败返回普通 HTTP JSON 信封。
- **流内事件**：统一 `status` / `delta` / `done` / `error`（按接口附加 `choices` 或 `source_summary`）。`done` 与 `error` 二者必居其一且为最后一个事件。
  - `error` 载荷：`{ "code": 50002 | 40010 | 40009 | 50000, "message": "...", "request_id": "..." }`
    - `50002`：上游 LLM/知乎异常；`40010`：生成期间锁超时被他人抢占（落库校验 token 失败）；`40009`：生成期间局状态已被并发请求改变（如重摇途中开局已被 confirm，落库校验 status 失败）；`50000`：其它内部错误。
- **回放**：已落库内容按与生成时**相同的事件顺序**推送（`delta` 可为一次性整段文本），前端无需区分生成/回放。
- **断连策略（统一选型）**：客户端断开即取消生成 → `finally` 按 `lock_token` 释放锁 → 不落库半成品。
- **前端恢复规则**：
  1. 刷新后先 `GET /stories/{id}`，依 `status` / `current_stage` / `stages[]` 决定进入哪个阶段；本阶段未落库则直接调用对应 `/stream`；
  2. `/stream` 返回 `409/40010`，或 `GET` 中看到 `stage_status == "generating"` 时：提示“看山正在推演中…”，**退避 3 秒后重试对应 `/stream`**（不是重试 `GET`），最多 8 次（约 24 秒，处于限流额度内）后提示“稍后手动重试”；
  3. 收到流内 `error` 后：清空本阶段已渲染的 `delta`，展示“重试”按钮，点击后重新调用同一 `/stream`；若 `error.code == 40009`，改为重新 `GET /stories/{id}` 同步最新状态。
  > 典型场景：用户在生成中刷新 → 旧连接断开、锁随即释放 → 新页面第一次调用 `/stream` 即可抢锁重新生成；仅进程崩溃残留的锁需等待 TTL（参考 180s）过期。

---

## 六、PostgreSQL 5 张表（后端 C 维护）

1. **`users`**：`id UUID PK`, `zhihu_uid VARCHAR(64) UNIQUE NULL`（mock 用户为 NULL）, `zhihu_hash_id VARCHAR(128) NULL`, `nickname VARCHAR(128)`, `avatar_url TEXT NULL`, `auth_source VARCHAR(16)`（`mock|zhihu`）, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`
2. **`auth_sessions`**：`id UUID PK`, `token_hash CHAR(64) UNIQUE`, `user_id UUID FK`, `oauth_access_token_enc TEXT NULL`, `oauth_expires_at TIMESTAMPTZ NULL`, `expires_at TIMESTAMPTZ`, `revoked_at TIMESTAMPTZ NULL`, `created_at TIMESTAMPTZ`
   > `oauth_access_token_enc`：当前版本无需代用户调用知乎 API，**默认不落库（NULL）**；如后续需要，须以 `TOKEN_ENC_KEY`（AES-GCM）加密后存储，禁止明文。
3. **`story_runs`**：`id UUID PK`, `user_id UUID FK NULL`, `anon_token VARCHAR(64) NULL INDEX`, `entry_mode VARCHAR(16)`, `title VARCHAR(128)`, `status VARCHAR(24)`, `current_stage SMALLINT DEFAULT 0`, `total_stages SMALLINT DEFAULT 5`, `next_card_json JSONB NULL`, `onboarding_answers JSONB DEFAULT '[]'`, `intent_json JSONB NULL`, `opening_text TEXT NULL`, `kan_shan_greeting TEXT NULL`, `regenerate_count SMALLINT DEFAULT 0`, `world_state_json JSONB NOT NULL`（初始为空 `WorldState`）, `ending_text TEXT NULL`, `kan_shan_closing TEXT NULL`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`（每次写操作同步刷新）；索引 `INDEX(user_id, updated_at DESC)`、`INDEX(anon_token, updated_at DESC)`
4. **`story_stages`**：`id UUID PK`, `run_id UUID FK ON DELETE CASCADE`, `stage_index SMALLINT`, `stage_status VARCHAR(16)`（`generating|ready|chosen`）, `lock_token VARCHAR(64) NULL`, `lock_expires_at TIMESTAMPTZ NULL`, `search_plan_json JSONB NULL`, `narrative_text TEXT DEFAULT ''`, `kan_shan_comment TEXT NULL`, `allow_custom_input BOOLEAN DEFAULT TRUE`, `choices_json JSONB DEFAULT '[]'`, `chosen_choice_id VARCHAR(64) NULL`, `chosen_label TEXT NULL`, `custom_text TEXT NULL`, `created_at TIMESTAMPTZ`, `updated_at TIMESTAMPTZ`
   - **唯一约束** `UNIQUE(run_id, stage_index)`；`stage_index = 0 / 99` 为锁占位行（释放即删除），业务查询一律过滤为 `1..total_stages`。
5. **`stage_sources`**：`id UUID PK`, `stage_id UUID FK ON DELETE CASCADE`, `run_id UUID FK`, `content_id VARCHAR(64)`, `content_type VARCHAR(16)`, `title TEXT`, `author_name VARCHAR(128)`, `author_avatar TEXT NULL`, `authority_level VARCHAR(32) NULL`, `url TEXT`, `excerpt TEXT`（≤ 200 字）, `top_comments_json JSONB DEFAULT '[]'`（≤ 2 条）, `vote_up_count INT DEFAULT 0`, `comment_count INT DEFAULT 0`, `rank_score DOUBLE PRECISION NULL`（仅内部评测用，不对外）
   - **唯一约束** `UNIQUE(run_id, content_id)`（同局帖子不重复，`list_used_content_ids` 依赖此表）。

---

## 七、5 人接口分配矩阵

| 成员 | 负责实现 / 调用 | 认领接口、页面与契约 |
|---|---|---|
| **前端 A**（交互舞台） | 调用 / 路由 | `/demo/cards*`、`POST /stories`、`/onboarding/answer`、`/opening/stream`、`/confirm`、`/stages/{n}/stream`、`/choose`、`GET /stories/{id}`（刷新恢复）；通用 `consumeSSE()` |
| **前端 B**（账号/溯源） | 调用 / 路由 | `/auth/me`、`/auth/mock-login`、`/auth/zhihu/login`、`/auth/logout`、`GET /stories`、`GET /stories/{id}`（回看）、`/ending/stream`；前端 `/auth/success` 与 `/auth/error` 页面 |
| **后端 C**（底座/Auth） | 实现 | 全量 `/auth/*`、`GET /stories`、`GET /stories/{id}`；公共依赖 `get_or_create_actor()`、`get_owned_run()`；`StoryRepository`（PG 5 表）；异常/CORS/限流、`container.py` |
| **后端 D**（检索管道） | 实现 | `StoryRetriever` Protocol（含故事导向 query 改写 + 故事性过滤 `story_filter` / `story_signal`）、`POST /debug/search-preview`（仅 Dev 挂载）、`ZhihuPostRef → ZhihuPostCard` 转换函数 |
| **后端 E**（叙事引擎） | 实现 | `/demo/cards*`、`POST /stories`、`/onboarding/answer`、`/opening/stream`（固化 `protagonist`）、`/confirm`、`/stages/{n}/stream`（每幕注入 `protagonist` 硬约束）、`/choose`、`/ending/stream` |
