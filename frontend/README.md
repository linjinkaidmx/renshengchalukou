# 人生岔路口 · 前端（v2 主线）

React + Vite + TypeScript 前端，默认直接挂载 v2 主线页面（`src/v2/`），通过 Vite `/api` 代理对接仓库内 FastAPI `app/core/api.py`（`/api/v2/*`）。

## 启动方式

终端 1（后端 `backend/`）：

```powershell
cd backend
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

终端 2（前端 `frontend/`）：

```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```

浏览器访问 `http://127.0.0.1:5173`（自动跳转 `/v2`）。默认通过 [vite.config.ts](./vite.config.ts) 将 `/api` 代理至 `http://127.0.0.1:8000`；如需前后端分离端口调试，可设置 `VITE_STORY_WEAVER_API_TARGET` 或 `VITE_STORY_WEAVER_V2_API_TARGET`。

## 前端目录结构

- `src/app/`：应用根路由（[App.tsx](./src/app/App.tsx)）与全局 Provider（[AppProviders.tsx](./src/app/AppProviders.tsx)）
- `src/v2/`：主线页面与 API 客户端（`/v2`、`/v2/opening/:runId`、`/v2/story/:runId`、`/v2/tree/:runId`、`/v2/ledger/:runId`、`/v2/ending/:runId`）
- `src/shared/`：共享组件与纯函数工具（`ask/` 对话框与 `paginateNarrative.ts`）
- `src/utils/sse.ts`：统一 SSE 流读取器

## 对接的核心接口（`/api/v2`）

| 能力 | HTTP 路由 | 说明 |
|---|---|---|
| 健康检查 | `GET /api/v2/health`、`GET /health` | 服务与模型配置状态 |
| 题材列表 | `GET /api/v2/genres` | 返回后端规范题材配置 |
| 对话定调 | `POST /api/v2/guide/chat` | 多轮对话采集 `GuideDraft` |
| 意图提交与建局 | `POST /api/v2/intent`、`POST /api/v2/stories` | 标准化 `Intent` 并创建持久化的 `StoryRun` |
| 3 个候选开头 | `POST /api/v2/stories/{run_id}/openings` | 检索 Top 3 真实帖子并生成开头候选；上游全空时由 LLM 预测生成 |
| 确认开头（含 SSE） | `POST /api/v2/stories/{run_id}/openings/{opening_id}/confirm`、`.../confirm/stream` | 提取原型与转折点并铺开 N 层 |
| 剧情交互 | `GET /api/v2/stories/{run_id}/nodes/{node_id}`、`POST .../choose` | 节点推进、动态检索/续写与 N=1 后台预生成 |
| 回溯与完结 | `GET .../history`、`POST .../rewind`、`POST .../finish` | 历史节点回溯、账本回滚与结局结算 |
| 故事树 / 账本 / 蓝图 | `GET .../tree`、`GET .../ledger`、`GET .../blueprint` | 运行态可视化视图 |

## 测试与检查

从 `frontend/` 目录执行：

```powershell
npm test       # Vitest 单元测试
npm run build  # TypeScript 类型检查 + Vite 生产打包
npm run lint   # oxlint 静态检查
```
