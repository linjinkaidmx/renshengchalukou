// 全局配置：读取项目根目录 .env（无 .env 时使用默认值 / Mock 模式）
import { readFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

// src/config.js → 项目根目录是 src 的上一级
const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');

function loadEnv() {
  const envPath = join(ROOT, '.env');
  if (!existsSync(envPath)) return {};
  const out = {};
  for (const line of readFileSync(envPath, 'utf8').split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Z_]+)\s*=\s*(.*)\s*$/);
    if (m) out[m[1]] = m[2].replace(/^["']|["']$/g, '');
  }
  return out;
}

const fileEnv = loadEnv();
const env = (key, def = '') => process.env[key] ?? fileEnv[key] ?? def;

export const config = {
  root: ROOT,
  port: Number(env('PORT', '8787')),

  // —— 知乎开放能力（后面用户提供 key 后填入 .env 即生效）——
  // 官方端点: https://developer.zhihu.com/api/v1/content/zhihu_search
  zhihu: {
    accessSecret: env('ZHIHU_ACCESS_SECRET', ''),
    searchUrl: env('ZHIHU_SEARCH_URL', 'https://developer.zhihu.com/api/v1/content/zhihu_search'),
    quotaUrl: env('ZHIHU_QUOTA_URL', 'https://developer.zhihu.com/api/v1/quota'),
  },

  // —— LLM（OpenAI 兼容协议：DeepSeek / GLM / Gemini 兼容层均可）——
  llm: {
    apiKey: env('LLM_API_KEY', ''),
    baseUrl: env('LLM_BASE_URL', 'https://api.deepseek.com/v1'),
    model: env('LLM_MODEL', 'deepseek-chat'),
  },

  // 无 key 时为 true，素材管线 / 编织层走 Mock
  get llmMock() {
    return !this.llm.apiKey;
  },
};
