# Story Weaver V4.2｜三份规范符合性与测试记录

更新日期：2026-11-19
实际运行入口：CodeWorkspace/story-weaver-frontend/cnb-repo/skills/story-weaver

对照文件：
1. B6_人生岔路口_产品设计与开发规范_V2.1_动态问答版.md
2. 人生岔路口_三张表_用户信息采集_人物基准事实_状态演化设计.md
3. 人生岔路口_引导问答与故事链Skill设计规范_V4.2_三表约束选帖版.md

## 本轮修正

- 恢复动态问答：每轮最多一个高价值问题，不设固定问题顺序或固定问题数量；记录 question_count、question_log、new_fields_per_turn、用户投入和信息充分度。
- 表一补齐 story_wish、main_conflicts、desired_directions、story_type_preferences、tone_preferences、setting_preferences 和 field_meta。
- 增加 B6 Intent 输出：topic、scenario、decision_point、conflict、desired_story_type、must_have、avoid、time_budget、question_count、confidence。
- SearchPlan 补齐 story_direction、query_strategy、filters、hard_constraints、soft_preferences、target_material_count、max_expanded_queries。
- 初始查询按信息价值排序，优先保留处境、冲突、期望事件/方向；补入反事实/反思 Query lane。
- 恢复官方知乎 CLI 搜索链：1—3 条初始 Query → question recommend 母问题发现 → 最多 8 条去重 Query → search zhihu → 候选去重。
- 母问题发现异常/超时保留真实错误状态；只要后续搜索可用，就降级使用初始 Query 并标记 degraded=true。
- Agent 工具链重新启用 build_search_plan、search_zhihu_by_plan；前端恢复多轮对话并保留三表、候选和检索反馈。
- summary_only 执行标题/摘要预筛；partial 只保留部分正文及可定位的临时证据；unavailable 单独入队；只有 full 可进入正文级抽取。
- 质量指标写入 material_library.quality_metrics，分别记录全文覆盖、部分正文覆盖、不可用来源率、标题/摘要预筛率、故事候选率和第一人称候选率。

## 自动化测试

| 范围 | 结果 |
|---|---:|
| Story Weaver Skill | 82 passed |
| 后端 Agent / API / Skill | 36 passed |
| 前端单元测试 | 14 passed |
| 前端生产构建 | 通过 |
| Python 编译检查 | 本轮关键文件 4 个通过 |
| manifest JSON | 有效，版本 4.2.0 |
| 真实知乎线上检索 | 未执行；自动化检索使用 Mock subprocess |

后端测试使用独立临时 Python 3.12 虚拟环境，安装项目 requirements.txt 中的 FastAPI、Uvicorn、HTTPX 和 pytest。测试输出有一条 Starlette 对 HTTPX TestClient 的弃用提醒，不影响通过结果。

## 当前明确的外部能力限制

已检查本机官方知乎 CLI 0.6.3 的 help 和 capabilities：
- 支持 question recommend、search zhihu、question answers。
- question answers 明确返回服务端 Summary；search zhihu 的 ContentText 也是摘要。
- me content 是当前 Access Secret 所属账号的内容详情能力，不是任意作者回答全文读取。
- 当前 CLI 没有通用的任意作者回答全文读取命令。

因此 Skill 已严格区分 summary_only、partial、full、unavailable，但尚未接入一个能够稳定读取任意知乎回答全文的上游提供方。后端已支持外部通过 candidate_posts 提交 full_text_status=full 和 full_text。在全文来源接入前，候选会停留在待补全文或不可用队列，不会被摘要伪装成完整素材。

## 尚待完成

1. 接入可稳定读取完整知乎回答正文的上游全文提供方。
2. 在具备有效知乎 CLI 认证的部署环境进行一次真实 question recommend + search zhihu 联调；本轮只验证了命令能力与 Mock 检索流程，没有消耗真实搜索额度。
