// 真实知乎素材采集（串行 + 限流保护 + 增量合并）
// 官方文档: GET https://developer.zhihu.com/api/v1/content/zhihu_search
// 鉴权: Authorization: Bearer <AccessSecret> + X-Request-Timestamp: <秒级时间戳>
import { writeFileSync, mkdirSync, readFileSync, existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const OUT = join(ROOT, 'src', 'data', 'sources');
mkdirSync(OUT, { recursive: true });

const envText = readFileSync(join(ROOT, '.env'), 'utf8');
const get = (k) => (envText.match(new RegExp(`^${k}=(.*)$`, 'm')) ?? [])[1]?.trim();
const SECRET = get('ZHIHU_ACCESS_SECRET');

const QUERIES = {
  quit_job: [
    '裸辞 后来怎么样了 真实经历',
    '裸辞 后悔了吗 亲历',
    '辞职 gap 半年 后来 找工作',
  ],
  startup: [
    '大学辍学创业 后来怎么样了 真实经历',
    '校园外卖 创业 失败 经历',
    '20岁 创业 第一次 赔光 后来',
  ],
  kaoyan: [
    '考研二战 上岸 真实经历',
    '考研差几分 调剂 后来怎么样了',
    '考研失败 工作 几年后 真实经历',
    '考研 二战 值得吗 经历',
    '考研 上岸 后来怎么样了',
  ],
};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function search(q, attempt = 0) {
  const url = `https://developer.zhihu.com/api/v1/content/zhihu_search?Query=${encodeURIComponent(q)}&Count=10`;
  try {
    const res = await fetch(url, {
      headers: {
        Authorization: `Bearer ${SECRET}`,
        'X-Request-Timestamp': String(Math.floor(Date.now() / 1000)),
        'Content-Type': 'application/json',
      },
    });
    const json = await res.json();
    if (json.Code !== 0) {
      if (json.Code === 30001 && attempt < 4) {
        await sleep(2500 * (attempt + 1));
        return search(q, attempt + 1);
      }
      throw new Error(`${json.Code} ${json.Message}`);
    }
    return json.Data?.Items ?? [];
  } catch (e) {
    if (attempt < 4) { await sleep(2500 * (attempt + 1)); return search(q, attempt + 1); }
    throw e;
  }
}

function normalize(it, theme, query) {
  return {
    id: it.ContentID,
    theme,
    query,
    title: (it.Title ?? '').replace(/ - 知乎$/, ''),
    type: it.ContentType ?? '',
    content: (it.ContentText ?? '').replace(/\r/g, '').slice(0, 1500),
    author: (it.AuthorName || '').trim() || '知乎答主',
    url: it.Url ?? '',
    vote: it.VoteUpCount ?? 0,
    comment: it.CommentCount ?? 0,
    time: it.EditTime ?? 0,
  };
}

const results = {};
let total = 0;
for (const [theme, queries] of Object.entries(QUERIES)) {
  // 增量：先载入已有
  const file = join(OUT, `${theme}.json`);
  const existing = existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')) : [];
  const byId = new Map(existing.map((x) => [x.id, x]));
  for (const q of queries) {
    try {
      const items = await search(q);
      for (const it of items) {
        if (!it.ContentID || byId.has(it.ContentID)) continue;
        byId.set(it.ContentID, normalize(it, theme, q));
      }
      console.log(`[fetch] ${theme} <- "${q}": +${items.length}`);
    } catch (e) {
      console.log(`[fetch] ${theme} <- "${q}": FAILED ${e.message}`);
    }
    await sleep(1500); // 串行间隔，规避 30001
  }
  const list = [...byId.values()];
  results[theme] = list;
  total += list.length;
  writeFileSync(file, JSON.stringify(list, null, 2), 'utf8');
  console.log(`[fetch] ${theme}: total ${list.length} items`);
}
writeFileSync(join(OUT, '_summary.json'), JSON.stringify({
  fetchedAt: new Date().toISOString(), total,
  byTheme: Object.fromEntries(Object.entries(results).map(([k, v]) => [k, v.length])),
}, null, 2), 'utf8');
console.log(`[fetch] DONE total=${total}`);
