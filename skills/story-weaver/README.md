# Story Weaver Skill V4.2

## 当前能力

- 自然语言动态问答：每轮最多一个高价值问题，不设固定题数或固定问卷顺序。
- 表一偏好采集、Intent 规范化、问题价值评估与提问历史记录。
- SearchPlan 生成：保留用户原始 story_wish，初始 Query 1—3 条。
- 官方知乎 CLI 母问题发现、多 Query 扩展（最多 8 条）、搜索去重和降级记录。
- 表二作者隔离的人物基准事实、表三状态演化与 causality_ledger。
- 帖子拆分事件片段，逐片段执行三表联合筛选、冲突检查、连续性判断和加权不放回抽样。
- 质量指标：问题数、新增字段/轮、硬约束采集率、Query 相关度、故事候选率、第一人称候选率、事实提取完整度、状态转移完整度、连续性通过率、三表合格率、方向覆盖、全文/部分正文覆盖和用户投入。

## 运行入口

- SKILL.md：完整 V4.2 执行规范。
- manifest.json：运行契约和硬约束。
- scripts/dynamic_story_weaver.py：三表、Intent、问题价值、SearchPlan、事件片段和素材库。
- scripts/story_weaver.py：官方知乎 CLI 母问题发现与检索流水线。
- tests/：三表、动态问答、检索流水线和素材门禁测试。

## 正文状态

- summary_only：只做标题/摘要预筛，保留待补全文记录，不抽取人物事实、状态或事件片段。
- partial：只保留部分正文和能在部分正文中定位的临时证据，仍待完整正文。
- full：完整正文通过来源校验后才允许正文级抽取。
- unavailable：独立记录，不进入合格素材池。
- 所有证据锚点都必须能在对应原文中定位。

当前官方 CLI 0.6.3 的 question answers 明确返回 Summary；search zhihu 返回 ContentText 摘要；me content 仅适用于当前 Access Secret 所属账号。当前 CLI 没有通用的任意作者回答全文读取命令。因此搜索候选通常会先处于 summary_only，需要外部全文提供方通过 candidate_posts 提交 full_text_status=full 和 full_text。在完整正文到达前，不得提取硬事实或状态变化。

## 正式发布门槛

搜索候选不等于正式素材。来源核验、作者授权、人工审核、隐私审核和发布状态全部通过后，才可写入正式可玩目录。
