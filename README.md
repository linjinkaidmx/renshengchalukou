# szu-heikesong · 知乎黑客松 S3 项目仓库

> 深大团队 · 知乎黑客松 S3 湾区共创季
> 提交截止：2026-12-07 10:00（之后锁仓，不能再改）

## 仓库结构

```
szu-heikesong/
├── frontend/        # 前端代码
├── backend/         # 后端代码
├── rensheng-demo/   # 《人生岔路口》可运行 Demo（自包含，见下方专节）
├── docs/            # 申报材料 / 选题报告 / 分工文档 / 会议记录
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

**配置**：复制 `.env.example` 为 `.env` 后填入密钥（找队长要）。`.env` 已在 `.gitignore` 中，**绝不入库**。

**自检**

```bash
node pipeline/validate.js   # 事件结构与来源校验
node pipeline/e2e.js        # 三主题各 12 局，共 36 局随机端到端走查
```

> 前端目前是可玩原型，视觉与交互后续继续打磨。本目录由分支 `feature/rensheng-demo` 提交。

## 新人五分钟跑起来

```bash
# 1. 克隆仓库（第一次）
git clone https://cnb.cool/buchiyali/szu-heikesong.git
cd szu-heikesong

# 2. 复制环境变量模板并填入自己的密钥（找队长要值）
#    Windows: copy .env.example .env   /  Mac: cp .env.example .env

# 3. 装依赖（前后端各自装）
cd frontend && npm install
cd ../backend && pip install -r requirements.txt
```

跑不起来先看 README 末尾的"常见问题"，还不行群里喊。

## Git 协作三条铁律

1. **每天开工先 `git pull origin main`，收工前 commit + push 到自己的分支**（没做完也推，丢电脑不丢代码）
2. **永远不直接改 main**——在自己分支上改
3. **`.env`、密码、大文件（视频/PSD）不进 git**——素材走网盘，仓库只放代码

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

# 然后去 CNB 网页发合并请求（PR），队长或组员看一眼后合并
```

## 常见问题

| 症状 | 处理 |
|---|---|
| push 报 403 / 无权限 | 没被加进组织，找队长拉人；或令牌没勾仓库读写权限 |
| commit 写错想撤销 | `git reset --soft HEAD~1`（退回但保留代码） |
| 改崩了想恢复 | `git restore 文件名`（丢弃未提交的改动，不可恢复，慎用） |
| 和 main 冲突了 | 别慌，群里喊队长，一起解 |

## 相关链接

- 知一 2.0（存量作品）仓库：https://cnb.cool/buchiyali/heikesong
- 黑客松官网：知乎搜索「知乎黑客松 S3」
