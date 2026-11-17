# Story Weaver 统一数据结构

## Intent

只包含四题选项，不含用户画像：
- entry_mode：guided / random；
- topic_tags：0—2 个；
- duration_tier：quick / standard / deep；
- target_minutes：3—4 / 10—15 / 20—30；
- target_decisions：2—3 / 4—5 / 6—8；
- genre_tags：1—2 个或不限（存储时不限转为空数组）；
- protagonist_gender_preference：male / female / no_preference；
- 人物和事件的 include / exclude 标签。

## Story Bible

protagonist_anchor 只放第一人称叙事锚点与有证据的主角事实。未知字段保持 null。每条事实至少有：
fact_id, subject_scope, domain, attribute, value, certainty, valid_time, origin_source_fact_id, transition_evidence。

subject_scope 只能明确标识事实属于主角还是原帖作者。作者事实不能自动写入主角账本。fact_origin_type 区分 user_selected、source_explicit、model_inference、unknown；model_inference 不能作为确定事实，unknown 不推断。

## Consistency Ledger

每次比较记录：
fragment_id, checked_against_fragment_ids, status, existing_fact_id, candidate_fact_id, reason, blocking。

五种状态固定为：
HARD_CONFLICT / VALID_TRANSITION / CONTEXTUAL_DIFFERENCE / NEEDS_REVIEW / UNKNOWN。

## SourceRecord

记录知乎内容 ID、标题、作者、URL、完整原文状态、原文证据锚点、来源核验、作者授权、人工审核、隐私审核、发布和撤回状态。

## EventFragment

一个片段只承载一个主要事件。必须关联 source_id、source_fact_ids、evidence_anchor、adaptation、requires、forbids。protagonist_facts 每条引用 origin_source_fact_id。V1 不把 AI 虚构桥接混入真实经历链。

## BranchTree

每个节点记录来源、证据、改编、选择、每个选择的 next_node_ids、状态前后快照和一致性结果。playthroughs 保存每周目的路径与选择；未选节点保留。
