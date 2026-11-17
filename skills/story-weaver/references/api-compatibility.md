# V3 与现有 API v4.1 的差异及增量调整建议

处理原则：只记录契约差异，不直接修改现有 api-spec.md / business-flow.md。现有 API 保持可用；新增字段优先采用可选字段和版本化扩展。

## 1. 入口 Intent

| 现有 API v4.1 | V3 Skill 需求 | 差异 / 建议 |
|---|---|---|
| StoryIntent 为 situation/tone/takeaway/extra_keywords/persona_hint | 固定四题标签 Intent | 字段语义不匹配。新增 schema_version, topic_tags, duration_tier, target_minutes, target_decisions, genre_tags, protagonist_gender_preference, required/excluded_character_tags, required/excluded_event_tags；旧字段仅为兼容保留，Story Weaver 不生成也不询问。 |
| entry_mode=guided / prompt / random，prompt 要求 user_prompt | 不允许自由输入 | 新前端只发送 guided / random。保留 prompt 仅供旧客户端兼容；Story Weaver 入口禁止 prompt。 |
| AskCardSchema.type=single / multiple / text | 第四题含多个不同选择区 | V3 只使用 single / multiple，不新增 composite 类型。第四题作为一张 multiple 卡片，内部使用 sections[] 分区；前三题 required=true，第四题 required=false、allow_skip=true。四张卡都必须 allow_custom_input=false；不得使用 text 卡。 |
| CardAnswerPayload 有 custom_text | 只接受选项 ID | 保留字段以兼容旧接口，但 Story Weaver 请求必须为 null；增加 section_answers 支持第四题分区作答。第四题整题跳过时 section_answers 为空，后端按不限处理。 |
| 没有 Intent 修改接口 | V3 开局支持微调 / 重选标签 | 建议新增 PATCH /stories/{run_id}/intent，仅允许重新提交四题标签；不得开放自由文本。 |

## 2. 主角锚点、全局一致性与来源

| 现有 API v4.1 | V3 Skill 需求 | 差异 / 建议 |
|---|---|---|
| WorldState 只有 established_facts/relationships/inventory_or_clues/summary_so_far | Story Bible + Consistency Ledger | 在现有 world_state_json 增加可选 story_bible 与 consistency_ledger，保留原四字段。主角锚点不得预设姓名/性别/年龄。 |
| ZhihuPostRef 只有摘要、作者、URL、rank_score | 必须读原文、定位事实证据、故事性筛选 | 增加内部字段 full_text_status, story_signal, evidence_anchors, source_verified, author_permission_status, human_review_status, privacy_review_status, publish_status。公开 ZhihuPostCard 仍只给摘要和链接。 |
| StoryRetriever 负责检索、去重、重排，过滤策略自主 | 故事导向 query + 故事性过滤为必需能力 | 将 story_filter 加入 SearchPlan；在 StoryRetriever 与后端 E 之间新增 SourceReader / FullTextReader 能力，摘要不可直接进入编织。 |
| stage_sources 只存卡片摘要和基本来源字段 | 保存原帖事实、证据锚点、授权与审核状态 | 建议新增 source_records 与 event_fragments 表，或在受控素材库保存；不要把完整原文直接暴露给前端。 |

## 3. Branch Tree 与多周目

| 现有 API v4.1 | V3 Skill 需求 | 差异 / 建议 |
|---|---|---|
| story_stages 唯一键 (run_id, stage_index)，单局只有一条线性幕序 | 同一层可以有多个未选分支并保留 | 线性 stage 表无法表达多个同层分支。新增 node_id, parent_node_id, branch_id，唯一键改为 (run_id,node_id)；或新增 story_nodes / story_edges 表。 |
| /stages/{stage_index}/stream 与 /choose 不带节点 ID | 需要从当前节点选择并推进指定分支 | 增加 node_id 或 branch_id 请求字段；响应带 next_node_ids、active_path、branch_tree_version。 |
| GET /stories/{id} 只返回 stages[] | 刷新恢复和多周目需要完整树 | 新增 branch_tree 或 nodes[]/edges[] 与 active_playthrough_id。 |
| WorldState 仅存当前状态 | 每条分支要有独立状态快照 | 每个节点保存 state_before/state_after 或引用版本化状态快照，防止未选分支之间互相污染。 |
| stage_sources 唯一键 (run_id,content_id) | 溯源按节点/分支归属 | 建议保留同局去重，但增加 node_id 关联或 source_usage 表，以便按路径展示来源。 |

## 4. 选择与结局

- 现有 /choose 支持 custom 和 custom_text。Story Weaver 固定设置 allow_custom_input=false，拒绝 choice_id=custom 和任何非空 custom_text。
- 每个节点只公开 2—3 个预设选项；每个选项必须已有有效 next_node_ids。
- 现有 /ending/stream 可以继续使用；结局来源列表应按当前 playthrough 实际走过的节点汇总，未选分支的来源留在树中，不混入本次结局清单。

## 5. 可先落地的最小兼容方案

1. 旧 HTTP 路由和非相关字段不动。
2. 后端 C 在 JSONB world_state_json 中增加可选 story_bible、consistency_ledger、branch_tree。
3. Pydantic 新增 Intent v1 结构、AskCard multiple sections、CardAnswer section_answers；不新增 composite / text 卡类型给 Story Weaver。
4. 先新增 node_id 可选字段，旧线性调用继续走原逻辑；新 Story Weaver 前端使用 node_id 分支协议。
5. StoryRetriever 输出摘要候选；SourceReader 负责原文读取；授权与审核状态由素材入库流程管理。
6. 本轮 Skill 只在自身目录实现上述结构与校验，不改现有 API 文件和数据库。


## 6. B6 时长差异的版本边界

V3 第 304—308 行明确说明：原 B6 的 3—8 分钟、3—5 次决策需要项目负责人确认是否升级；V3 是当前 Skill 设计建议，不代表旧 B6 已自动变更。因此：
- Story Weaver Skill 按 V3 使用 3—4、10—15、20—30 分钟三档；
- 本轮不修改 B6 原文件，也不宣称 B6 全局产品规范已自动升级；
- 后续若同步 B6，应由项目负责人确认后再改正式产品规范。
