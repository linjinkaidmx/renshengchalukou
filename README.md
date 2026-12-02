# szu-heikesong · 人生岔路口（知乎黑客松 S3）

> 深大团队 · 知乎黑客松 S3 湾区共创季  
> 提交截止：2026-12-07 10:00（之后锁仓，不能再改）

《人生岔路口》是一个基于知乎真实经历语料与 Multi-Agent 叙事引擎的交互式人生抉择故事应用：点「开始」后由 AI 引导对话收集信息并产出三表契约（`user_facts` / `derived` / `locks`），确认后建局，一次搜索 + 一次流式生成直接进首幕；此后每回合在分支选择中结合动态检索、缺口驱动打分、AI 续写与因果账本校验，最终形成可回溯、有出处溯源的人生分支树。

现行搜索 Agent 架构（三个调用时机、四层降级、运行态叙事缺口与动态权重打分）见 [docs/搜索Agent架构_现行版.md](docs/搜索Agent架构_现行版.md)。

---

## 仓库结构

```text
renshengchalukou-main/
├── backend/         # FastAPI v2 叙事引擎（app/ 源码、resources/ 静态素材库、storage/ 运行态数据与缓存、scripts/ 脚本）
├── frontend/        # React + Vite + TypeScript 前端（src/modules/ 按业务分包、src/shared/、默认 / 跳转 /v2）
├── docs/            # 现行文档：主链路架构、搜索 Agent 架构、团队分工（索引见 docs/README.md）
├── .cnb.yml         # CNB CI 门禁流水线配置
└── README.md        # 本文件
```

---

## 快速启动主线前后端（两个终端）

### 环境要求

- **Python 3.11+**（推荐 3.12 或 3.13）
- **Node.js 22+**（与 CI `node:22` 一致）

### 步骤 1：准备后端环境变量

复制 `backend/.env.example` 为 `backend/.env`：

```powershell
# Windows PowerShell（仓库根目录执行）
Copy-Item backend\.env.example backend\.env
```

```bash
# macOS / Linux（仓库根目录执行）
cp backend/.env.example backend/.env
```

按实际运行方式编辑 `backend/.env`：

- **在线模式（推荐，连接知乎直答与真实检索）**：
  - 填写 `ZHIHU_ACCESS_SECRET`：默认先调用知乎直答模型 `zhida-fast-1p5`；知乎直答额度耗尽、限流或服务不可用时，自动切换到已配置的 DeepSeek。
  - 可选配置 `DEEPSEEK_API_KEY` 作为备用线路。默认顺序为 `LLM_PROVIDER_ORDER=zhida,deepseek`；火山方舟文本生成不再默认启用。若团队自行提供 Ark 凭证，需明确把 `ark` 加入供应商顺序并填写 `ARK_API_KEY` + `ARK_MODEL`。
  - 同一个知乎 Access Secret 也用于知乎帖子搜索，但 `zhida_openai`（直答）与 `zhihu_search`（搜索）是两项独立额度。需要多把知乎 Key 时，用分号配置 `ZHIHU_ACCESS_SECRETS`；Ark / DeepSeek 也分别支持 `ARK_API_KEYS`、`DEEPSEEK_API_KEYS`。
  - 如需知乎实时检索，可安装并登录 `zhihu-cli`；没有检索结果时仍会回退到本地 `data/` 语料。
  - 如需对接文生图服务，可在 `backend/.env` 中配置 `ARK_IMAGE_MODEL`（默认 `doubao-seedream-5-5-261028`）。
- **本地无 Key 试跑（离线启发式模式）**：
  - 在 `backend/.env` 中追加或修改：`STRICT_LLM=false`（默认 `STRICT_LLM=true`，未配置 Key 时 `/health` 会返回 `"status": "misconfigured"` 并拒绝调用 LLM）。

### 步骤 2：终端 1 — 启动 FastAPI 后端（端口 `8000`）

**Windows PowerShell：**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

**macOS / Linux：**

```bash
cd backend
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

> **Windows 中文路径排错提示**：部分 Windows 环境在含中文目录（如桌面中文文件夹）下运行 `.venv\Scripts\python.exe` 可能遇到 `_ssl` DLL 加载失败。此时可直接使用系统全局 `python`，通过 `PYTHONPATH` 挂载虚拟环境依赖包启动或运行测试：
> ```powershell
> cd backend
> $env:PYTHONPATH = "$PWD\.venv\Lib\site-packages;$PWD"
> python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
> ```

后端启动后可打开以下地址核验：
- 健康检查：`http://127.0.0.1:8000/health`（与 `http://127.0.0.1:8000/api/v2/health`）
- Swagger 接口文档（`APP_ENV=dev` 时开启）：`http://127.0.0.1:8000/docs`

### 步骤 3：终端 2 — 启动 React 前端（端口 `5173`）

```bash
cd frontend
npm ci                  # 首次安装依赖（也可用 npm install）
npm run dev
```

浏览器访问 **`http://127.0.0.1:5173`**（访问 `/` 会自动跳转到 `/v2`）。  
前端通过 [frontend/vite.config.ts](frontend/vite.config.ts) 自动将 `/api` 请求代理至 `http://127.0.0.1:8000`，本地开发无需额外配置跨域；若后端运行在其他地址或端口，可在前端启动前设置 `VITE_STORY_WEAVER_API_TARGET`（或单独针对 v2 设置 `VITE_STORY_WEAVER_V2_API_TARGET`），参考 [frontend/.env.example](frontend/.env.example) 与 [frontend/README.md](frontend/README.md)。

---

## 其他可运行模块

### `backend/scripts/sync_materials.py` · 语料库导入导出脚本

```powershell
cd backend
.\.venv\Scripts\python.exe scripts/sync_materials.py stats
```

---

## 全套测试与 CI 门禁命令

以下检查与 [`.cnb.yml`](.cnb.yml) PR 门禁保持一致，提交 PR 前建议本地全部跑通：

```bash
# 1. 后端 pytest
cd backend && pytest tests/ -v && cd ..

# 2. 前端单元测试 + TypeScript 类型检查 + Vite 打包 + oxlint
cd frontend && npm test && npm run build && npm run lint && cd ..
```

---

## Git 协作四条铁律

1. **每天开工先 `git pull origin main`，收工前 commit + push 到自己的分支**（没做完也推，丢电脑不丢代码）
2. **永远不直接改 main**——在自己分支上改，发 PR 合并
3. **PR 的 CI 必须绿**：`.cnb.yml` 会自动跑 `rensheng-demo`、Story Weaver Skill `unittest`、FastAPI `pytest` 与 `frontend` 单测/构建/lint；红了先修再合
4. **`.env`、密码、大文件（视频/PSD）不进 git**——素材走网盘，仓库只放代码

## Issue 派活

队长把任务拆成 issue 派下来，组员在 issue 下认领、由队长指派处理人。PR 正文里写 `关联 #<issue号>` 可自动关联任务卡；分支从 `main` 切出，发 PR 后等 `.cnb.yml` 门禁全绿再合并。

## 日常工作流

```bash
# 开工：拉最新代码
git pull origin main

# 建自己的分支（第一次干某个功能时）
git switch -c feature/你的名字-功能名

# 改完代码后
git add .
git commit -m "说清楚这次干了什么"
git push -u origin feature/你的名字-功能名

# 然后去 CNB 网页发合并请求（PR），等 CI 绿灯后由队长或组员合并
```

---

## 常见问题

| 症状 | 处理 |
|---|---|
| `GET /health` 返回 `status: "misconfigured"` | 默认 `STRICT_LLM=true`，说明 `backend/.env` 未填 `DEEPSEEK_API_KEY` 或 `ARK_API_KEY`；测试无 Key 试跑请设 `STRICT_LLM=false` |
| 前端报网络错误 / API `404` 或 `502` | 确认终端 1 的后端已监听 `127.0.0.1:8000`；默认端口被改时设置 `VITE_STORY_WEAVER_API_TARGET` 并重启 `npm run dev` |
| Windows 中文路径下 `.venv` 报 `_ssl` DLL 加载失败 | 使用系统全局 `python` 并设置 `$env:PYTHONPATH = "$PWD\.venv\Lib\site-packages;$PWD"` 后执行 `uvicorn` / `pytest` |
| 端口 `8000` / `5173` / `8787` 被占用 | 后端改 `--port 8001` 并配置前端 `VITE_STORY_WEAVER_API_TARGET=http://127.0.0.1:8001`；前端加 `-- --port 5174`；`rensheng-demo` 设 `$env:PORT=8799` |
| push 报 403 / 无权限 | 没被加进仓库，找队长拉人（发你的 CNB 用户名）；或令牌没勾仓库读写权限 |
| commit 写错想撤销 | `git reset --soft HEAD~1`（退回但保留代码） |
| 改崩了想恢复 | `git restore 文件名`（丢弃未提交的改动，不可恢复，慎用） |
| 和 main 冲突了 | 先与对应模块同学核对改动范围，解决冲突并重跑全套测试后再推送 |

---

## 相关链接

- 文档总览：[docs/README.md](docs/README.md)
- 搜索 Agent 现行架构：[docs/搜索Agent架构_现行版.md](docs/搜索Agent架构_现行版.md)
- 前端详情：[frontend/README.md](frontend/README.md)
- 知一 2.0（存量作品）仓库：https://cnb.cool/buchiyali/heikesong
- 黑客松官网：知乎搜索「知乎黑客松 S3」

## 开源许可

本项目采用 [MIT License](LICENSE)，可用于学习、二次开发与演示。
