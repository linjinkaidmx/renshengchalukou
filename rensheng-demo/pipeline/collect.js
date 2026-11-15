// ============================================================
// 素材采集管线（构建期，与运行时完全解耦）
// 流程：知乎搜索 → 故事性过滤（规则+LLM）→ LLM 拆事件片段 → upsert 事件库
// 运行方式：node pipeline/collect.js "20岁创业 后来怎么样了"
// 未配置 LLM_API_KEY / ZHIHU_ACCESS_SECRET 时以 Mock 数据走通全链路，
// 供验证管线各环节；拿到 key 后填 .env 即自动切换真实调用。
// ============================================================
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createLLM } from '../src/llm/provider.js';
import { config } from '../src/config.js';
import { EventRepo } from '../src/repo/eventRepo.js';
import { zhihuSearch as realSearch } from '../src/zhihu/client.js';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

// ---------- ① 知乎搜索层（真实数据开放平台，走统一客户端） ----------
async function zhihuSearch(query) {
  if (!config.zhihu.accessSecret) {
    console.log('[搜索] Mock 模式（未配置 ZHIHU_ACCESS_SECRET）→ 返回 3 条模拟结果');
    return [1, 2, 3].map((i) => ({
      title: `${query}（模拟结果 ${i}）`, author: `@模拟答主${i}`, url: '', excerpt: '……',
    }));
  }
  const items = await realSearch(query);
  return items.map((it) => ({ title: it.title, author: `@${it.author}`, url: it.url, excerpt: it.content }));
}

// ---------- ② 故事性过滤 ----------
const STORY_SIGNALS = /(后来|结果|没想到|当年|那年|毕业|辞职|创业|考|后悔|经历|亲历|真实)/;
function ruleFilter(items) {
  return items.filter((it) => STORY_SIGNALS.test(it.title + it.excerpt));
}
async function llmFilter(llm, items) {
  const out = await llm.chat(
    '你是内容筛选器。从知乎搜索结果中仅保留"第一人称亲历故事"，剔除观点文/数据文/说教。返回 JSON: {"keep":[索引数字数组]}',
    JSON.stringify(items, null, 0),
    { json: true },
  );
  try {
    const keep = JSON.parse(out.replace(/^__MOCK__/, '')).keep;
    return items.filter((_, i) => keep.includes(i));
  } catch {
    return items; // 解析失败则不误杀
  }
}

// ---------- ③ LLM 拆事件片段 ----------
const WEAVE_SYSTEM = `你是《人生岔路口》的编织师。把一段知乎真实故事改写成事件片段，输出 JSON：
{"id":"自动生成","theme":"startup","stage":1,"enter":[],"exclude":[],"prefer":[],
"narrative":"第二人称、120-200字、有张力的正文","choices":[{"id":"A","label":"...","set":["标签"]}]}
要求：第二人称统一主角；选项有真实张力；set 标签用下划线小写。`;

async function weave(llm, story, theme, stage) {
  let out = await llm.chat(WEAVE_SYSTEM, `主题:${theme} 阶段:${stage}\n故事:${story.title}\n${story.excerpt}`, { json: true });
  let ev;
  try {
    ev = JSON.parse(out.replace(/^__MOCK__/, ''));
  } catch {
    if (!out.startsWith('__MOCK__')) {
      console.warn('[编织] 输出解析失败，跳过该条');
      return null;
    }
    // Mock 模式本地兜底：生成结构合法的演示事件，验证管线各环节
    ev = {
      id: `mock_${theme}_${stage}_${Math.random().toString(36).slice(2, 8)}`,
      narrative: `（Mock 编织示例）${story.title} —— 你站在岔路口，前面的路来自一段真实经历。`,
      choices: [
        { id: 'A', label: '勇敢试一次', set: ['mock_bold'] },
        { id: 'B', label: '稳妥观望', set: ['mock_safe'] },
      ],
    };
  }
    ev.theme = theme;
    ev.stage = stage;
    ev.attribution = { author: story.author, url: story.url, note: `改编自知乎答主 ${story.author} 的真实经历` };
    ev.choices = ev.choices ?? [];
    ev.ending = false;
    return ev;
}

// ---------- 主流程 ----------
async function main() {
  const query = process.argv[2] ?? '20岁创业 后来怎么样了';
  const theme = process.argv[3] ?? 'startup';
  const stage = Number(process.argv[4] ?? 1);
  const llm = createLLM();

  console.log(`== 素材管线启动 == query: "${query}" | LLM: ${config.llmMock ? 'Mock' : config.llm.model}`);
  const raw = await zhihuSearch(query);
  console.log(`[搜索] 命中 ${raw.length} 条`);
  const storyish = config.llmMock ? ruleFilter(raw) : await llmFilter(llm, raw);
  console.log(`[过滤] 保留 ${storyish.length} 条亲历故事`);

  const repo = new EventRepo();
  let added = 0;
  for (const story of storyish) {
    const ev = await weave(llm, story, theme, stage);
    if (ev) {
      repo.upsert(ev);
      added++;
      console.log(`[入库] ${ev.id} ← ${story.author}`);
    }
  }
  console.log(`== 完成：新增 ${added} 个事件片段，事件库共 ${repo.count()} 条 ==`);
  console.log('（注意：当前 upsert 只写入内存，持久化入库将在接入 SQLite 后生效）');
}

main().catch((e) => {
  console.error('管线执行失败:', e.message);
  process.exit(1);
});
