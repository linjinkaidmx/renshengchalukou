// ============================================================
// 领域模型：《人生岔路口》事件片段 Schema（v0.1）
// ============================================================
// 事件（StoryEvent）是故事库的最小单元，来自一篇真实知乎回答的改编。
//
// {
//   id: string                  — 全局唯一
//   theme: string               — 所属主题（quit_job / startup / kaoyan）
//   stage: 0|1|2|3              — 0 开局 / 1 早期 / 2 中期 / 3 结局
//   enter: string[]             — 进入条件：玩家状态 facts 必须包含全部项
//   exclude: string[]           — 排除条件：任一命中则不可选
//   prefer: string[]            — 偏好 tags：与状态重叠越多，匹配优先级越高（结局收敛用）
//   narrative: string           — 第二人称正文
//   attribution: {author,url,note} — 溯源信息：改编自知乎答主 + 原帖链接
//   choices: [{id,label,set}]   — 选项：set 为选择后写入状态的新 facts
//   ending: boolean             — 结局事件（不可再选，choices 为空）
// }
//
// 玩家状态（SessionState）：
// { theme, stage, facts: Set<string>, seen: Set<eventId>, trail: [{eventId, choiceId}] }
//
// 运行时零生成：每次推进只做「条件过滤 → 偏好排序 → 受控随机」，
// 没有合法后续时收敛到 prefer 重叠最高的结局事件。
// ============================================================
