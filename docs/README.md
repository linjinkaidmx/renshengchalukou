# 《人生岔路口》文档索引

本项目文档按现行模块与历史归档集中整理于仓库内，便于克隆或部署 `renshengchalukou-main/` 时自包含查阅。

## 一、现行协作与模块文档（`docs/`）

- [团队分工与交付要求.md](团队分工与交付要求.md)：赛事方向、团队角色分工与交付规范
- [CNB协作与派活约定.md](CNB协作与派活约定.md)：CNB Issue 模板、分支命名与 PR 门禁约定
- [Ask_User_工具_实现架构.md](Ask_User_工具_实现架构.md)：前端 `AskUserQuestion` 交互组件与调用架构（[diagrams/](diagrams/) 含架构图）
- [检索管道_运行流程与接口.md](检索管道_运行流程与接口.md)：知乎检索管道流程与数据结构契约
- [检索管道_功能方案报告.md](检索管道_功能方案报告.md)：检索管道设计取舍与过滤打分说明
- [检索管道_接口报告.md](检索管道_接口报告.md)：`retrieve.py` 导出接口清单

## 二、历史 v1 / v4.2 契约归档（`docs/archive/v1-spec/`）

> 注：以下文档记录了 v1 引擎与定稿版 v4.2 契约，现由主线 v2（`/api/v2/*`）并行替代，保留供兼容性与演进参考。

- [api-spec.md](archive/v1-spec/api-spec.md)：v1 `/api/v1` 接口契约定稿版（v4.2）
- [business-flow.md](archive/v1-spec/business-flow.md)：高自由度核心业务流程图与模块边界
- [engine-architecture.md](archive/v1-spec/engine-architecture.md)：v1 Multi-Agent 切片叙事与前瞻选择树引擎架构设计

## 三、Story Weaver Skill 自包含参考文档（`skills/story-weaver/references/`）

> 为保证 `skills/story-weaver/` 可独立打包运行，以下参考文件保留在 Skill 目录内：

- [SKILL.md](../skills/story-weaver/SKILL.md)：Story Weaver Skill 入口规范
- [retrieval-pipeline.md](../skills/story-weaver/references/retrieval-pipeline.md)：Skill 检索流水线说明
- [data-models.md](../skills/story-weaver/references/data-models.md)：三表与故事树数据契约
- [consistency-rules.md](../skills/story-weaver/references/consistency-rules.md)：一致性校验规则
- [source-provenance-and-authorization.md](../skills/story-weaver/references/source-provenance-and-authorization.md)：来源溯源与授权原则
- [prompts.md](../skills/story-weaver/references/prompts.md)：Skill 提示词模板
- [api-compatibility.md](../skills/story-weaver/references/api-compatibility.md)：接口兼容性说明
- [v3-execution-rules.md](../skills/story-weaver/references/v3-execution-rules.md) & [v3-compliance-matrix.md](../skills/story-weaver/references/v3-compliance-matrix.md)：v3 执行细则与合规矩阵
