# 《人生岔路口》Demo（知乎黑客松 S3）

刘看山当「命运说书人」：**用知乎真实亲历帖子做素材底**，玩家只做选择，走进不同人的命运。

架构采用「**真实素材离线入库 + 运行时零生成**」——玩家游玩时 0 次 LLM 调用、0 次搜索调用，
演示不会因外部 API 抖动翻车。故事已由 DeepSeek 基于 107 篇真实知乎帖子预先编织完成。

## 数据链路

```
① 检索   知乎数据开放平台 zhihu_search
         3 主题 × 3~5 个故事导向 query → 107 篇真实帖子（标题/作者/摘要/原帖链接/点赞）
              ↓
② 过滤   故事性评分（第一人称 / 时间线 / 转折词 / 去说教清单文）
              ↓
③ 编织   DeepSeek：把真实亲历改写成第二人称长篇叙事（每段 330~440 字，3~4 自然段）
         本地骨架固定分支结构，LLM 只写血肉 → 结构 100% 可控、可走通、可收敛
              ↓
④ 入库   src/data/events/*.json：3 主题 × 17 节点 = 51 个事件，每个挂真实答主 + 原帖链接
              ↓
⑤ 运行时 条件过滤 → 偏好排序 → 受控随机 → 结局收敛（纯数据库匹配，零外部调用）
```

## 目录

```
pipeline/fetch-sources.js   ① 真实知乎检索（串行 + 30001 限流退避 + 增量合并）→ sources/*.json
pipeline/weave.js           ②③④ 骨架 + DeepSeek 长篇编织 → events/*.json
pipeline/validate.js        事件库结构与来源校验
pipeline/e2e.js             36 局随机端到端走查
pipeline/collect.js         单 query 轻量检索管线（可选）
src/zhihu/client.js         知乎开放平台客户端（Bearer + X-Request-Timestamp 时间戳）
src/llm/provider.js         LLM 适配层（Mock / OpenAI 兼容，.env 切换）
src/repo/eventRepo.js       事件仓库（内存实现，可换 SQLite/PG，上层不动）
src/engine/matcher.js       匹配引擎：条件过滤→偏好排序→受控随机→结局收敛
src/engine/session.js       会话层：开局 / 推进 / 结算证据链
src/routes/api.js           REST API
web/index.html              前端：分段淡入沉浸阅读 + 幕次进度 + 真实来源条 + 可点原帖
```

## 玩法体量

| 项 | 数值 |
|---|---|
| 主题 | 裸辞 / 20 岁创业 / 考研 |
| 每主题 | 17 个剧情节点（1 开局 + 4 幕 × 3 条线 + 4 结局） |
| 单局 | 5 次抉择 + 1 个结局，共 6 段叙事 |
| 单段 | 平均 330~440 字，3~4 自然段沉浸式叙事 |
| 真实素材 | 107 篇知乎帖子 / 75 位答主，每段可点回原帖 |
| 分支 | 冒进 / 求稳 / 转向 三条线，结局按选择倾向因果收敛 |

## 启动

```bash
npm install
npm start          # http://localhost:8787
```

Windows 下也可直接双击 `start.cmd`（用托管 Node 启动，窗口别关）。
若预览打不开，多半是后台服务进程被会话回收了，双击 `start.cmd` 重新拉起即可。

## 配置（.env）

已填入团队凭据，以下为字段说明：

| 字段 | 说明 |
|---|---|
| `ZHIHU_ACCESS_SECRET` | 知乎数据开放平台 AccessSecret，**只允许服务端使用** |
| `ZHIHU_SEARCH_URL` | `https://developer.zhihu.com/api/v1/content/zhihu_search` |
| `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` | DeepSeek，OpenAI 兼容协议 |
| `PORT` | 默认 8787 |

> 知乎官方文档坑：除 Bearer 外必须带 `X-Request-Timestamp`（秒级 Unix 时间戳）头；
> 站内搜索为 **GET + Query/Count 查询参数**，单次最多 10 条；
> 并行请求易触发 `30001 rate limit exceeded`，采集脚本已做串行 + 指数退避。

## 重跑素材管线（改主题 / 换素材时）

```bash
node pipeline/fetch-sources.js     # 重新采集真实帖子
node pipeline/weave.js             # 重新编织 51 个事件（约 6 次 LLM 调用）
node pipeline/validate.js          # 校验结构与来源
node pipeline/e2e.js               # 36 局随机走查（需先启动服务）
```

旧的纯手写示例事件备份在 `src/data/events/_samples_backup/`。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | /api/themes | 主题列表 |
| POST | /api/sessions `{theme}` | 开局 |
| POST | /api/sessions/:id/choice `{choiceId}` | 做选择，推进到下一幕 |
| GET | /api/sessions/:id/settlement | 结算：完整路线 + 每段真实出处 |
| GET | /api/library/stats | 素材库统计（运行时调用次数恒为 0） |

## 事件 Schema

见 `src/data/schema.js`。核心字段：`enter`（进入条件）/ `exclude`（排除）/
`prefer`（结局收敛偏好）/ `attribution`（答主 + 原帖链接）/ `choices[].set`（写入状态的标签）。

## 待办

- [ ] 知乎 OAuth 登录（人气奖加分项）
- [ ] 刘看山官方立绘替换当前 emoji
- [ ] 素材库持久化到 SQLite（当前为内存 + JSON，换库只改 eventRepo 一层）
- [ ] 更多主题（感情 / 灵异副线）
