# szu-heikesong · 知乎黑客松 S3 项目仓库

> 深大团队 · 知乎黑客松 S3 湾区共创季
> 提交截止：2026-12-07 10:00（之后锁仓，不能再改）

## 仓库结构

```
szu-heikesong/
├── frontend/        # React + Vite + TypeScript 前端与 FastAPI Backend E
├── skills/
│   └── story-weaver/ # 完整 Story Weaver Python Skill
├── backend/         # 检索 D 的现有 Python 工具
├── rensheng-demo/   # 《人生岔路口》可运行 Demo（自包含，见下方专节）
├── docs/            # 申报材料 / 选题报告 / 分工文档 / 协作约定 / 会议记录
├── design/          # 设计稿 / logo / 演示截图素材
└── README.md        # 本文件
```

## rensheng-demo · 《人生岔路口》可运行 Demo

一个自包含的最小可运行工程：Node ESM + Fastify 后端状态机 + 沉浸式阅读前端。

**启动**

```bash
cd rensheng-demo
npm install
npm start          # http://localhost:8787
```

Windows 下也可直接双击 `start.cmd`。

**架构（重点：运行时零生成）**

- 构建期：`pipeline/fetch-sources.js` 检索知乎真实亲历 → `pipeline/weave.js` 固定 17 节点骨架 + DeepSeek 离线编织 → `src/data/events/*.json`
- 游玩期：只读事件库 + 状态机匹配（`src/engine/matcher.js`），**0 次 LLM 调用、0 次搜索调用**
- 数据：107 篇真实知乎帖子 / 75 位答主 / 51 个事件，3 主题 × 17 节点，单局 5 次抉择
- 每段挂真实答主与原帖链接，结算页给出完整证据链

**配置**：正常游玩**不需要 `.env`**（内容已离线入库）。只有重新抓取知乎素材 / 重新编织故事时才需要密钥：复制 `rensheng-demo/.env.example` 为 `.env` 后填入（找队长要）。`.env` 已在 `.gitignore` 中，**绝不入库**。

**自检**

```bash
cd rensheng-demo
npm test            # 静态数据体检 + 36 局端到端走查（CI 同款入口）
```

> 前端目前是可玩原型，视觉与交互后续继续打磨。

## 新人五分钟跑起来

目前有两个可运行入口：`rensheng-demo/` 是原始离线 Demo；`frontend/` 是新增 React + Vite 前端与 FastAPI Backend E 接入工程：

```bash
git clone https://cnb.cool/buchiyali/renshengchalukou.git
cd renshengchalukou/rensheng-demo
npm install
npm start          # http://localhost:8787
```

**不需要 `.env`，不需要任何 API key** —— 51 个故事事件已离线入库，运行时零生成。启动日志里 `LLM: Mock 模式（未配置 key）` 是正常的。详见《人生岔路口_组员运行指南.md》。

## Git 协作四条铁律

1. **每天开工先 `git pull origin main`，收工前 commit + push 到自己的分支**（没做完也推，丢电脑不丢代码）
2. **永远不直接改 main**——在自己分支上改，发 PR 合并
3. **PR 的 CI 必须绿**：自动跑 rensheng-demo、Story Weaver Skill unittest、FastAPI pytest、frontend 单测/构建/lint；红了先修再合。本地 Playwright 浏览器 E2E 按 frontend/README.md 执行。
4. **`.env`、密码、大文件（视频/PSD）不进 git**——素材走网盘，仓库只放代码

## Issue 派活

队长把任务拆成 issue 派下来，组员在 issue 下认领、由队长指派处理人。提 issue 的标题/正文模板、标签约定、分支命名见 **[docs/CNB协作与派活约定.md](docs/CNB协作与派活约定.md)**。

PR 正文里写 `关联 #<issue号>` 可自动关联任务卡。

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

## 常见问题

| 症状 | 处理 |
|---|---|
| push 报 403 / 无权限 | 没被加进仓库，找队长拉人（发你的 CNB 用户名）；或令牌没勾仓库读写权限 |
| commit 写错想撤销 | `git reset --soft HEAD~1`（退回但保留代码） |
| 改崩了想恢复 | `git restore 文件名`（丢弃未提交的改动，不可恢复，慎用） |
| 和 main 冲突了 | 别慌，群里喊队长，一起解 |
| 首页 404 | 确认是在 `rensheng-demo/` 目录下启动的，不要从仓库根目录跑 |
| 端口 8787 被占用 | PowerShell 里 `$env:PORT=8799; npm start`，然后开 `http://localhost:8799` |

## 相关链接

- 协作约定：docs/CNB协作与派活约定.md（issue 模板、标签、分支、CI 门禁）
- 知一 2.0（存量作品）仓库：https://cnb.cool/buchiyali/heikesong
- 黑客松官网：知乎搜索「知乎黑客松 S3」


## 新版前端与 Story Weaver Skill

新版 React + Vite + TypeScript 工程位于 frontend/，详细架构、接口映射、素材门禁和启动方式见 frontend/README.md。

演示模式启动：
cd frontend
设置环境变量 VITE_STORY_MODE=demo
npm ci
npm run dev

真实 Skill 模式需先启动 FastAPI。完整 Skill 已随仓库放在 skills/story-weaver，SkillRuntime 默认自动定位，不再依赖开发者电脑的绝对路径。知乎实时检索需要另行安装并登录 zhihu-cli；空 approved_catalog.json 时真实开局会被正确阻止。

PR CI 现在同时检查 rensheng-demo 和 frontend；本地完整验证还包括 Playwright 浏览器 E2E、FastAPI 与 Skill 测试。


## Story Weaver Skill（仓库内完整依赖）

本仓库包含完整 SKILL.md、manifest、Python scripts、全部 references、templates、tests 和合成测试夹具。正式 approved_catalog.json 初始为空。

原始 Skill 工作区文件没有被修改；提交的是仓库内独立副本。待授权的 20 篇故事和 26 个事件片段没有复制进仓库，也没有被批准。
