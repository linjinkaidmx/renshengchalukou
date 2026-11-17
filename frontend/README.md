# 人生岔路口 · Story Weaver 前端与真实 Skill 联调

现有 React + Vite + TypeScript 前端已接入仓库内 FastAPI Backend E 和完整 Story Weaver Python Skill。真实模式由服务端执行 skills/story-weaver/scripts/story_weaver.py；DemoAdapter 是独立合成演示模式。API 故障时不会自动切换到 DemoAdapter。

## 仓库内依赖与默认运行方式

- FastAPI 默认地址：http://127.0.0.1:8000。
- Vite 默认地址：http://127.0.0.1:5173。
- 完整 Skill 位于仓库根目录 skills/story-weaver，SkillRuntime 自动定位。
- 正式 approved_catalog.json 初始 sources=0、fragments=0，因此真实开局被门禁阻止。

## 手动启动

### 真实 API 模式

终端 1（FastAPI Backend E）：

```powershell
cd frontend\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

终端 2（React 前端）：

```powershell
cd frontend
$env:VITE_STORY_MODE = "api"
$env:VITE_STORY_WEAVER_API_BASE_URL = ""
npm run dev -- --host 127.0.0.1 --port 5173
```

浏览器打开 `http://127.0.0.1:5173`。默认留空 API Base URL，前端通过 `vite.config.ts` 的 `/api` 代理访问 `127.0.0.1:8000`，本地开发不需要跨域配置。独立部署前后端时才填写完整 Origin，并在 FastAPI 配置 CORS。

### 合成演示模式

停止并重启 Vite，在第二个终端执行：

```powershell
cd frontend
$env:VITE_STORY_MODE = "demo"
npm run dev -- --host 127.0.0.1 --port 5173
```

演示模式使用 `src/mocks` 内的 `synthetic_test` 素材，页面标注“非知乎真实帖子”，不会调用 FastAPI。切换模式必须重启 Vite，使 Vite 重新读取环境变量。

## 真实调用链

`React StoryProvider → StoryWeaverAdapter → ApiAdapter → Vite /api proxy → FastAPI Backend E → SkillRuntime → 仓库内 skills/story-weaver/scripts/story_weaver.py → 正式 approved_catalog.json`

FastAPI 使用当前服务进程的 Python 解释器，通过 subprocess 执行仓库内 Skill 命令。成功响应包含 `X-Story-Weaver-Engine: story-weaver-python-skill` 和 `skill_execution`（command、call_id、script_path、exit_code、duration_ms）。服务端调用审计写入 `backend/logs/story-weaver-api.jsonl`，只记录命令元数据，不记录 Intent 正文或密钥。

## StoryWeaverAdapter 已实现路由

| 前端方法 | HTTP 路由 | 状态 |
|---|---|---|
| `getCatalog` | GET `/api/v1/story-weaver/catalog` | 已实现 |
| `getIntentCards` | GET `/api/v1/story-weaver/intent-cards` | 已实现 |
| `validateIntent` | POST `/api/v1/story-weaver/intent/validate` | 已实现 |
| `searchMaterials` | POST `/api/v1/story-weaver/materials/search` | 已实现；只返回候选摘要 |
| `searchOpenings` | POST `/api/v1/story-weaver/openings/search` | 已实现；受正式素材门禁约束 |
| `createRun` / `listRuns` / `getRun` | POST/GET `/api/v1/stories`、GET `/api/v1/stories/{run_id}` | 已实现 |
| `updateIntent` | PATCH `/api/v1/stories/{run_id}/intent` | 已实现 |
| `setOpeningCandidates` | PUT `/api/v1/stories/{run_id}/openings` | 已实现；服务端重新筛选，不信任浏览器候选 |
| `setPreviewOpening` | PATCH `/api/v1/stories/{run_id}/openings/preview` | 已实现；调用 Skill opening-action |
| `confirmOpening` | POST `/api/v1/stories/{run_id}/openings/{opening_id}/confirm` | 已实现；cards 门禁 + opening-action + build-tree |
| `getNode` / `choose` | GET/POST `/api/v1/stories/{run_id}/nodes/{node_id}`、`.../choose` | 已实现；选择由 Skill choose 执行 |
| `getBranchTree` | GET `/api/v1/stories/{run_id}/branch-tree` | 已实现；Skill nodes/edges/playthroughs、Story Bible、Consistency Ledger |
| `startReplay` / `resumeRun` | POST `/api/v1/stories/{run_id}/playthroughs`、`.../resume` | 已实现；调用 Skill replay/resume |
| `getPlaythroughReport` | GET `/api/v1/stories/{run_id}/playthroughs/{playthrough_id}/report` | 已实现；调用 Skill playthrough-report |

`ApiAdapter` 本身只提供通用 GET/POST/PATCH/PUT HTTP transport，不含伪造业务实现。当前接口是 JSON HTTP，没有 SSE 路由；前端没有把线性 API v4.1 stages 冒充分支树。

## 后端 E、检索 D、仓储 C 的现状

- **E：已存在并已接通。** `backend/app/main.py`、`service.py`、`skill_runtime.py` 组成 FastAPI 编排层；复用现有工程。
- **D：未发现独立检索服务。** Skill 的 `search` 命令通过已安装的知乎官方 `zhihu-cli` 取得候选摘要。它不是完整原文读取器；候选只写入 `backend/data/material_searches`，不进入 approved catalog。
- **C：未发现独立 Repository C 实现或契约。** `backend/app/store.py` 的 `JsonRunStore` 仅负责本地 run/tree JSON 存档，路径为 `backend/data/runs/{run_id}.json`，不宣称已接入 C。
- **素材入库：当前没有自动导入流程。** `人生岔路口_真实故事素材库` 中的 20 篇原始故事、26 个片段文件仍是待授权/待人工审核候选；正式 `approved_catalog.json` 仍为空。当前没有发现把这些候选提升为 approved 的 importer 或审核工作流，因此没有擅自导入或修改状态。

## 正式素材门禁

生产素材必须由原始 Skill 的 `cards` / `intent` / `build-tree` 逻辑校验，并满足完整原文、来源核验、作者授权、人工审核、隐私审核、发布状态、撤回状态、证据锚点和片段一致性要求。

当前空素材池时：
- 真实四题卡片和 Intent schema/taxonomy 校验仍可调用 Skill。
- 主题、类型、人物和事件标签为空，不从待处理素材或搜索摘要补造。
- `openings/search` 返回空候选及 `playable_opening_available=false`。
- 首页禁用“开始一段故事”。
- 真实开局确认后端再次检查 cards，返回 HTTP 409 `NO_PLAYABLE_OPENING`。
- `demo-route` 仅运行 Skill 的 `synthetic_test` 夹具，不写真实 run，不改变正式素材池。

## 测试

从仓库根目录执行：

- python -m unittest discover -s skills\story-weaver\tests -v
- cd frontend
- backend\.venv\Scripts\python.exe -m pytest backend\tests -q
- npm test
- npm run build
- npm run lint
- npm run test:e2e

Playwright 的 API E2E 会单独启动 FastAPI，并通过 Vite 代理访问仓库内 Skill；不会复用 DemoAdapter 或开发者机器上的外部 Skill 目录。

## 最近一次验收

| 检查 | 结果 |
|---|---:|
| Story Weaver Skill unittest | 48 passed |
| Packaged Skill path test | 1 passed |
| FastAPI pytest | 10 passed（1 条第三方弃用提示） |
| Vitest | 10 passed |
| Demo E2E | 5 passed |
| Real API E2E | 4 passed |
| Full Demo + API E2E | 9 passed |
| TypeScript + Vite build | passed |
| oxlint | 0 warnings / 0 errors |

新成员克隆后按启动命令安装并运行；Skill 路径自动从仓库根目录解析。


## 从 CNB 克隆后运行

仓库根目录执行：
- py -3.12 -m venv frontend\backend\.venv
- frontend\backend\.venv\Scripts\python.exe -m pip install -r frontend\backend\requirements.txt

终端一：cd frontend\backend，然后运行 .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000。
终端二：cd frontend，设置 VITE_STORY_MODE=api，运行 npm ci 和 npm run dev。

SkillRuntime 默认定位仓库根目录的 skills/story-weaver。知乎实时检索另需安装并登录 zhihu-cli。正式 approved_catalog 初始为空，真实开局被门禁阻止是预期状态。
