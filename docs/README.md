# 《人生岔路口》文档索引

本目录只保留与当前 v2 主线一致的现行文档。描述旧 V1 / V4.2 契约、已删除前端组件或一次性开发交接的文档已清理，避免与现行架构冲突。

## 现行文档（`docs/`）

- [搜索Agent架构_现行版.md](搜索Agent架构_现行版.md)：当前主线搜索 Agent 架构——三个调用时机、四层降级、运行态叙事缺口与缺口驱动打分（PR #51 之后）。**查架构以此为准。**
- [V1_主流程修复验收_20261123.md](V1_主流程修复验收_20261123.md)：当前 main 存档归属权限与知乎溯源主链的修复验收记录。
- [团队分工与交付要求.md](团队分工与交付要求.md)：赛事分工与交付背景。

## 其他说明入口

- 运行方式、目录结构、CI 门禁与常见问题见仓库根 [README.md](../README.md)。
- 前端 v2 主线见 [frontend/README.md](../frontend/README.md)。
- 独立离线 Demo 见 [rensheng-demo/README.md](../rensheng-demo/README.md)。
- 知乎候选素材清单见 [data/zhihu_stories_catalog.md](../data/zhihu_stories_catalog.md)。

> `skills/story-weaver/` 目录保留 `scripts/`、`templates/`、`tests/` 与数据文件——这些是 CI 与后端站外兜底真实加载的可执行代码，与文档无关；旧 Skill 规范文档已移除，不再维护。
