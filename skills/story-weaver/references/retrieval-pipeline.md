# 知乎检索与故事素材筛选

## 1. 检索入口

优先使用工作区既有知乎官方 CLI，按以下顺序定位：
- 环境变量 `ZHIHU_CLI`（兼容旧名 `ZHIHU_CLI_PATH`）指向的完整路径
- `PATH` 中的 `zhihu-cli` / `zhihu-cli.exe`
- `D:\Tools\ZhihuCLI\current\zhihu-cli.exe`
- `%LOCALAPPDATA%\ZhihuCLI\current\zhihu-cli.exe`
- 看山工作台自带的 `~/.box-agent-kanshan/cli/zhihu/current/zhihu-cli.exe`（仅有 `versions/` 时取最新版本）

本机实测版本 0.6.3，命令：zhihu-cli search zhihu --query "<故事导向检索词>" --count 10 --pretty
- 单次查询 count 范围 1—10；脚本默认每条 query 取 10 条。

CLI 的 ContentText 字段是内容摘要，不是完整原文。Skill 已在 story_weaver.py search 中把新命中全部标为 full_text_status=summary_only、授权待确认、审核待确认、不可玩。

## 2. Query 生成

检索词必须从结构化 Intent 和当前分支的内部路由标签生成，不接收玩家自由文本。优先使用：
- {主题}真实经历 后来怎么样了
- {主题}亲身经历 当时的选择 最终结果
- {主题}经历 转折 后悔 结果

每次检索最多保留 3 条不同 query，避免只搜裸关键词。结合本幕目标和已选分支标签补充检索词。

## 3. 原文读取

对每条候选：
1. 使用已连接浏览器或可用的 web 页面读取工具打开 url 对应的知乎原帖页面；
2. 读取完整回答 / 文章正文，而非搜索摘要、标题或评论；
3. 保存原文版本、读取时间、段落索引、字符区间和证据锚点；
4. 页面不可访问、只拿到摘要或正文不完整时，设置 full_text_status=summary_only|unavailable，停止事实提取，不得猜测正文。

zhihu-cli 的搜索接口本身不提供全文读取能力。Story Weaver 运行环境如果没有浏览器读取能力，必须明确返回「待读取原文」，不能把摘要伪装成全文。

## 4. 故事性过滤

在完整原文上运行 score-story，识别：
- 第一人称亲历信号；
- 明确时间线；
- 具体行动；
- 转折点；
- 结果或结局；
- 内容长度（默认至少 200 字）。

启发式评分只是初筛。随后由 LLM 对全文做第二次分类：
- STORY：有具体人物经历、时间推进、行动和结果；
- MIXED：故事与观点混合，只提取有证据的亲历事件；
- OPINION：观点、建议、数据综述为主，没有可拆分的亲历事件；
- UNCLEAR：证据不足，交人工复核。

观点文、纯理论、数据堆砌和说教文不能直接进入叙事素材。MIXED 只允许使用能定位到原文证据的故事段落。

## 5. 事件拆分

按事件而非按帖子整体拆分。一个片段只描述一个时间段内的一个主要行动 / 决策 / 转折 / 结果。每个片段必须有：
- fragment_id、source_id；
- source_fact_ids；
- evidence_anchor；
- source_facts（原帖作者真实说过的事实）；
- protagonist_facts（经适配后能写入本局主角状态的事实，逐条引用原帖事实）；
- adaptation（保留了什么、改变了什么、是否中和身份细节）；
- topic_tags、genre_tags、character_tags、event_tags；
- choices 与 next_candidates 映射。

## 6. 分支匹配

每个选项都要建立独立的后续检索方向。每个方向至少找到一个：
- 原文已读取；
- 来源核验通过；
- 作者授权通过；
- 人工内容审核通过；
- 隐私审核通过；
- 已发布；
- 与 Intent 及整本 Story Bible 兼容；
- 有明确原文证据位置的事件片段。

不同选项不能只改写同一段文字。若没有对应素材，继续检索或减少选项；不能让 LLM 自行编出真实后续。

## 7. 运行命令

PowerShell 命令：
python scripts/story_weaver.py search --intent templates/demo-intent.json --dry-run
python scripts/story_weaver.py score-story --input path/to/full-text.json
python scripts/story_weaver.py source-gate --input path/to/source.json --mode production
