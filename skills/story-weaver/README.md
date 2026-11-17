# Story Weaver

一个用于《人生岔路口》的可复用 Agent Skill：四题预设意图、知乎故事检索、原文证据提取、全局人物一致性、分支树和多周目。

## 目录

- SKILL.md：Agent 主入口和运行规则
- references/v3-compliance-matrix.md：V3 原文逐项对照
- references/：V3 规范、逐项核对矩阵、检索、来源门禁、Story Bible、一致性、提示词、API 兼容
- templates/：Intent、卡片、Story Bible、来源、事件片段、分支树模板
- scripts/story_weaver.py：Python 标准库运行时
- tests/：30+ 自动化测试与合成故事路线
- data/approved_catalog.json：正式可玩素材库（初始为空）
- data/candidate_queue.json：待授权 / 待审核素材队列（初始为空）

## 快速开始

在此目录打开终端：

    python scripts/story_weaver.py cards --catalog data/approved_catalog.json
    python -m unittest discover -s tests -v
    python scripts/story_weaver.py demo-route
    python scripts/story_weaver.py opening-action --action confirm --candidates path/to/opening-ids.json --selected FRAG_ID
    python scripts/story_weaver.py resume --tree path/to/branch-tree.json
    python scripts/story_weaver.py playthrough-report --tree path/to/branch-tree.json

## 生产门槛

正式素材必须有完整原文、知乎来源核验、作者授权、人工审核、隐私审核、发布状态和原文证据锚点。搜索结果摘要不算完整原文。首批 20 篇、26 个片段目前仍待授权、待审核，未导入正式可玩库。

## CLI

优先使用 D:\Tools\ZhihuCLI\current\zhihu-cli.exe（0.6.3），也可通过 ZHIHU_CLI_PATH 指定。
