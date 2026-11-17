# Story Weaver Backend E（FastAPI）

该服务是当前项目的 FastAPI 编排入口，直接执行现有 Skill：
D:\competition\知乎黑客松S3\skills\story-weaver\scripts\story_weaver.py

不会复制或改写 Skill，也不会把 API v4.1 的线性 stages 当作分支树。

## 启动

在 D:\competition\知乎黑客松S3\CodeWorkspace\story-weaver-frontend 下执行：

    .\backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000

也可以先进入 backend 目录，再执行：

    .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

首次安装：

    py -3.12 -m venv backend\.venv
    backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt

健康检查：http://127.0.0.1:8000/health

## 实际路由

| HTTP | 路由 | 实际处理 |
|---|---|---|
| GET | /health | Skill 启动 cards 调用、正式目录计数 |
| GET | /api/v1/story-weaver/catalog | Skill cards，返回已批准素材标签和门禁 |
| GET | /api/v1/story-weaver/intent-cards | Skill cards，返回固定四题 |
| POST | /api/v1/story-weaver/intent/validate | Skill intent --answers |
| POST | /api/v1/story-weaver/materials/search | Skill intent + search；结果只进入候选队列 |
| POST | /api/v1/story-weaver/openings/search | Skill cards 门禁 + intent + build-tree |
| POST | /api/v1/stories | Skill intent 后创建未开局 run |
| GET | /api/v1/stories | 读取本地 run 存档 |
| GET | /api/v1/stories/{run_id} | 读取 run |
| PATCH | /api/v1/stories/{run_id}/intent | Skill intent 后更新 run |
| PUT | /api/v1/stories/{run_id}/openings | 服务端重新查询 Skill 合格开场，不信任浏览器候选 |
| PATCH | /api/v1/stories/{run_id}/openings/preview | Skill opening-action replace |
| POST | /api/v1/stories/{run_id}/openings/{opening_id}/confirm | Skill cards 门禁 + opening-action confirm + build-tree |
| GET | /api/v1/stories/{run_id}/nodes/{node_id} | 返回 Skill BranchTree 节点 |
| POST | /api/v1/stories/{run_id}/nodes/{node_id}/choose | Skill choose |
| GET | /api/v1/stories/{run_id}/branch-tree | 返回 Skill nodes/edges/playthroughs/Story Bible/Consistency Ledger |
| POST | /api/v1/stories/{run_id}/playthroughs | Skill replay |
| POST | /api/v1/stories/{run_id}/resume | Skill resume |
| GET | /api/v1/stories/{run_id}/playthroughs/{playthrough_id}/report | Skill playthrough-report |
| POST | /api/v1/story-weaver/demo-route | 仅运行 Skill demo-route，返回 synthetic_test，不写正式 run |

本服务当前提供 JSON HTTP API，没有 SSE 路由。前端只调用上述实际存在的 HTTP 路由。

## 生产素材门禁

服务每次读取 Skill 正式文件：
D:\competition\知乎黑客松S3\skills\story-weaver\data\approved_catalog.json

生产可玩必须通过 Skill 对来源、完整原文、作者授权、人工审核、隐私审核、发布、撤回和事件片段的全部检查。检索摘要只进入候选队列，不能变成可玩素材。

当前目录 sources=0、fragments=0、playable_opening_available=false。真实开局确认返回 HTTP 409，错误码 NO_PLAYABLE_OPENING。不会自动切换 DemoAdapter。

## 数据持久化边界

当前项目树中没有找到独立的 Repository C 实现或其 HTTP/SDK 契约。app/store.py 是本项目的本地 JSON run/tree 存档适配器，保存于 backend/data/runs/{run_id}.json；它不是 Repository C，也不宣称已经接入 C。后续定位到 C 的真实实现和契约后再接入；当前不重复造数据库服务。

检索 D 也没有独立服务目录；检索入口是 Skill 自带的 search 命令，由 Skill 调用已安装的知乎官方 CLI。CLI 只提供摘要候选，不提供完整正文读取器。完整原文读取、授权与审核流程仍是独立的素材入库工作。

## 调用证据

HTTP 响应包含 X-Story-Weaver-Engine，以及成功调用时的 skill_execution（command、call_id、script_path、exit_code）。服务端追加不含请求正文和密钥的 Skill 执行记录至 backend/logs/story-weaver-api.jsonl。

## 测试

    backend\.venv\Scripts\python.exe -m pytest backend\tests -q
    npm test
    npm run build
    npm run lint
    npm run test:e2e
