# 人生岔路口后端｜Story Weaver V4.2

当前 /guide 主流程按三份规范运行：**动态问答 → Intent → SearchPlan → 知乎母问题发现 → 多查询检索 → 候选筛选 → 三表事件片段素材库**。

## 1. Agent 与模型供应商

游戏 Agent 使用 `ZhidaGuidedAgentRuntime` 执行统一的 OpenAI Chat Completions 请求；供应商通过后端环境变量切换，不需要修改游戏、SSE 或 Story Weaver 工具路由。

| 配置 | 作用 |
|---|---|
| `AI_PROVIDER` | `ark`、`openai_compatible` 或 `zhida` |
| `AI_BASE_URL` | OpenAI 兼容 API 的 Base URL，不要附加 `/chat/completions` |
| `AI_API_KEY` | 对应供应商的 API Key，仅由后端读取 |
| `AI_MODEL` | 供应商控制台显示的 Model ID 或 Endpoint ID |
| `AI_PROTOCOL` | 当前为 `openai` |

### 火山方舟（推荐）

- Provider：`ark`
- Base URL：`https://ark.cn-beijing.volces.com/api/v3`
- API Key 环境变量：`AI_API_KEY`（也兼容 `ARK_API_KEY`）
- Model：在火山方舟「开通管理 → 语言模型」启用模型后，填写该模型的 Model ID；生产环境也可使用 Endpoint ID。
- 只使用语言模型进行游戏对话。视觉、图像、视频和 3D 模型不属于 Chat Completions 对话模型。

PowerShell（在启动 FastAPI 的同一窗口执行）：

    $env:AI_PROVIDER = "ark"
    $env:AI_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
    $env:AI_API_KEY = "<火山方舟 API Key>"
    $env:AI_MODEL = "<语言模型 Model ID>"

也可以在仓库根目录运行 `frontend/backend/scripts/configure-ark-provider.ps1`。脚本会隐藏输入 API Key，先发送一次真实 Chat Completions 请求；验证成功后才保存到当前 Windows 用户环境变量。默认测试模型为已实测可用的 `deepseek-v4-1-flash-economy-261017`，也可以输入其他已开通的 Model ID。

### 其他 OpenAI 兼容供应商

把 `AI_PROVIDER` 设为 `openai_compatible`，再填写供应商自己的 Base URL、API Key 和 Model ID。可用于 DeepSeek、SiliconFlow、ModelScope、阿里云百炼等提供 OpenAI Chat Completions 兼容接口的服务。

    $env:AI_PROVIDER = "openai_compatible"
    $env:AI_BASE_URL = "https://your-provider.example.com/v1"
    $env:AI_API_KEY = "<provider API Key>"
    $env:AI_MODEL = "<provider Model ID>"

### 知乎直答（保留为可选 Provider）

    $env:AI_PROVIDER = "zhida"
    $env:ZHIHU_ACCESS_SECRET = "<知乎开放平台 Access Secret>"
    $env:ZHIHU_ZHIDA_MODEL = "zhida-fast-1p5"

知乎直答使用自己的 Bearer 鉴权和 `X-Request-Timestamp`；其他 OpenAI 兼容供应商只发送标准 Bearer API Key，不会附加知乎时间戳。知乎搜索仍由 Story Weaver 现有 zhihu-cli 凭证执行。

API Key 不得写入前端、Git、README、日志或错误详情。不要把 API Key 放入 Vite 环境变量。

## 2. 动态问答流程

1. 用户用自然语言描述想体验的故事。
2. Agent 更新 user_collection，并保留完整对话历史。
3. Skill 校验三张表、评估信息充分度和问题价值。
4. 如果缺失信息会显著改变检索方向，Agent 每轮最多提出一个问题；问题数量没有固定上限，也不按固定问卷顺序提问。
5. 每轮记录 question_count、new_fields_per_turn、information_sufficiency、hard_constraint_capture_rate。
6. 信息足够时生成 Intent 和 SearchPlan；初始 Query 为 1—3 条。

## 3. 知乎检索流程

- 官方 CLI：zhihu-cli question recommend 发现母问题。
- 从 1—3 条初始 Query 出发，结合母问题扩展、去重，最多形成 8 条 Query。
- 使用 zhihu-cli search zhihu 检索并按内容 ID / URL 去重。
- 保留 initial_queries、最终 queries、mother_questions、query_lanes、retrieval_pipeline 和 degraded。
- 母问题发现失败但初始搜索可用时，保留降级结果并标记 degraded=true；检索本身失败时明确返回失败，不伪造候选。

CLI 路径按以下顺序解析：环境变量 ZHIHU_CLI（兼容旧名 ZHIHU_CLI_PATH）→ PATH 中的 zhihu-cli → D:\Tools\ZhihuCLI\current\zhihu-cli.exe → %LOCALAPPDATA%\ZhihuCLI\current\zhihu-cli.exe → 看山工作台自带的 ~/.box-agent-kanshan/cli/zhihu/current/zhihu-cli.exe（仅有 versions/ 时取最新版本）。

额度用尽时 CLI 返回 Code 30002 quota exceeded，此时应到知乎开放平台查看 zhihu_search 剩余额度。

## 4. 完整正文与素材资格

当前安装的官方 CLI 0.6.3 能执行 question recommend、search zhihu 和 question answers，但公开回答搜索结果返回的是摘要，没有可用的通用公开回答全文读取命令。me content 只针对当前账号自己的内容，不能用于读取任意作者回答。

因此，来源状态按以下方式处理：
- summary_only：只做标题/摘要预筛，进入 pending_fulltext；不能抽取人物硬事实、状态变化、时间线、因果或事件证据。
- partial：保留已取得的部分正文和能在该部分原文中定位的临时证据；仍进入 pending_fulltext，不能抽取已确认人物事实、状态变化或完整事件片段。
- full：只有确实取得完整正文，才允许正文级抽取；证据锚点必须能在完整正文中定位。
- unavailable：进入独立的 unavailable_sources，不进入合格素材池，也不计入待补全文数量。
- 标题/摘要预筛覆盖表一主题、处境、决策、冲突、期望事件和方向；未直接命中时保留待模型判断。
- 外部全文提供方可通过 candidate_posts 输入完整正文，字段至少包含 source_id、content_id、author_id、author_name、url、full_text_status=full、full_text。
- 只有全文与证据齐全的候选才进入人物事实、状态演化和事件片段筛选。

示例请求字段：

    {
      "messages": [{"role": "user", "content": "我想体验从打工转向创业。"}],
      "three_tables": {},
      "candidate_posts": [
        {
          "source_id": "zhihu:answer-1",
          "content_id": "answer-1",
          "author_id": "author-1",
          "author_name": "知乎作者",
          "url": "https://www.zhihu.com/question/1/answer/1",
          "full_text_status": "full",
          "full_text": "完整回答正文……"
        }
      ]
    }

## 5. 三表与素材库

- 表一：用户体验偏好，包含原始 story_wish、主题、处境、决策、冲突、事件、方向、必选/禁忌、类型、语气、场景、人物限制、时间预算和 field_meta。
- 表二：按 author_id / source_subject_id 隔离的稳定人物事实；source_explicit 硬事实必须有 source_post_id 和 evidence。
- 表三：人物状态变化，要求事件、时间、原因、before/after、来源和证据。
- causality_ledger 记录事件因果和前后依赖。
- 每篇帖子拆成独立事件片段，逐片段进行三表联合筛选；跨作者经历不得合并成同一个人。
- HARD_CONFLICT 淘汰，NEEDS_REVIEW 进入审核队列；摘要不能补全缺失事实。
- 只从合格事件池加权不放回抽样；未完成来源核验、作者授权、人工审核和隐私审核的素材不得进入正式可玩目录。

## 6. 接口

- POST /api/v1/agent/conversation/turn
- POST /api/v1/agent/conversation/turn/stream

请求支持 messages、three_tables、candidate_posts、search_feedback、refresh_search、select_count、count_per_query、current_state。

## 7. 安装与测试

在仓库根目录：

    py -3.12 -m venv frontend/backend/.venv
    ./frontend/backend/.venv/Scripts/python.exe -m pip install -r frontend/backend/requirements.txt

启动：

    cd frontend/backend
    ./.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

测试：

    ./frontend/backend/.venv/Scripts/python.exe -m pytest ./frontend/backend/tests -q
    ./frontend/backend/.venv/Scripts/python.exe -m pytest ./skills/story-weaver/tests -q

前端：

    cd frontend
    npm test -- --run
    npm run build
