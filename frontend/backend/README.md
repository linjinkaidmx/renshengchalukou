# Story Weaver Backend E（FastAPI）

该服务位于 frontend/backend/，直接执行仓库内 skills/story-weaver/scripts/story_weaver.py。SkillRuntime 默认从仓库根目录定位 Skill；不依赖开发者电脑上的绝对路径。

## 安装与启动

在仓库根目录执行：
- py -3.12 -m venv frontend\backend\.venv
- frontend\backend\.venv\Scripts\python.exe -m pip install -r frontend\backend\requirements.txt

启动：
- cd frontend\backend
- .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

默认定位：
- Skill：../../skills/story-weaver（由 SkillRuntime 根据源码位置自动定位）
- 正式目录：skills/story-weaver/data/approved_catalog.json
- 运行存档：frontend/backend/data/
- 审计日志：frontend/backend/logs/

如需覆盖路径，可参考 .env.example，在当前终端设置 STORY_WEAVER_SKILL_ROOT、STORY_WEAVER_APPROVED_CATALOG 等环境变量。FastAPI 不会自动读取 .env.example。

## 外部检索能力

Skill 的核心逻辑只使用 Python 标准库。实际知乎搜索需要单独安装并登录知乎官方 zhihu-cli（最低 0.6.1），可通过 ZHIHU_CLI_PATH 指定可执行文件。不要把 CLI 凭据或登录态提交到仓库。搜索结果只是候选摘要，不能直接成为正式素材。

## 正式素材门禁

skills/story-weaver/data/approved_catalog.json 是正式素材入口。仓库初始版本 sources/fragments 均为空；没有完整原文、来源核验、作者授权、人工审核、隐私审核、发布状态和未撤回检查时，不会开放真实开局。合成测试夹具只用于测试，不进入正式目录。

## 路由与测试

实际路由见仓库根目录 frontend/README.md。由仓库根目录执行：
- frontend\backend\.venv\Scripts\python.exe -m pytest frontend\backend\tests -q
