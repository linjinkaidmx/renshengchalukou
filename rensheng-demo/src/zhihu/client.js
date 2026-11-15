// 知乎数据开放平台客户端（站内搜索 / 热榜 / 额度）
// 官方文档: GET https://developer.zhihu.com/api/v1/content/zhihu_search
// 鉴权: Authorization: Bearer <AccessSecret> + X-Request-Timestamp: <秒级 Unix 时间戳>
// 注意: AccessSecret 只允许出现在服务端，绝不下发到前端。
import { config } from '../config.js';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function headers() {
  return {
    Authorization: `Bearer ${config.zhihu.accessSecret}`,
    'X-Request-Timestamp': String(Math.floor(Date.now() / 1000)),
    'Content-Type': 'application/json',
  };
}

/** 带重试的知乎站内搜索（30001 = 频率限制，指数退避） */
export async function zhihuSearch(query, { count = 10, retries = 4 } = {}) {
  if (!config.zhihu.accessSecret) throw new Error('未配置 ZHIHU_ACCESS_SECRET');
  const url = `${config.zhihu.searchUrl}?Query=${encodeURIComponent(query)}&Count=${count}`;
  for (let attempt = 0; attempt <= retries; attempt++) {
    try {
      const res = await fetch(url, { headers: headers() });
      const json = await res.json();
      if (json.Code !== 0) {
        if (json.Code === 30001 && attempt < retries) { await sleep(2500 * (attempt + 1)); continue; }
        throw new Error(`知乎搜索失败: ${json.Code} ${json.Message}`);
      }
      return (json.Data?.Items ?? []).map((it) => ({
        id: it.ContentID,
        title: (it.Title ?? '').replace(/ - 知乎$/, ''),
        type: it.ContentType ?? '',
        content: (it.ContentText ?? '').replace(/\r/g, ''),
        author: (it.AuthorName || '').trim() || '知乎答主',
        url: it.Url ?? '',
        vote: it.VoteUpCount ?? 0,
        comment: it.CommentCount ?? 0,
        time: it.EditTime ?? 0,
      }));
    } catch (e) {
      if (attempt >= retries) throw e;
      await sleep(2500 * (attempt + 1));
    }
  }
  return [];
}

/** 额度查询（查询本身不消耗业务额度） */
export async function zhihuQuota() {
  const res = await fetch(config.zhihu.quotaUrl, { headers: headers() });
  return res.json();
}
