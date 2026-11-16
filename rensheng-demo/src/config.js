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
    if (m) {
      // 剥离行内注释（仅当 # 前有空白才算注释，避免误伤值本身含 # 的情况）
      // 这样 .env.example 里的 "AUTH_MODE=mock  # ← 改这里" 复制为 .env 后也能正确解析
      const stripped = m[2].replace(/\s+#.*$/, '').trim();
      out[m[1]] = stripped.replace(/^["']|["']$/g, '');
    }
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

  // —— 账号系统 ——
  // ╔══════════════════════════════════════════════════════════════╗
  // ║ 知乎账号登录的全部可变项都在这里，拿到赛事凭证后只改 .env，   ║
  // ║ 本文件与其余业务代码都不需要改动。                            ║
  // ║ 对应 .env 中的【①②③④】，填完可跑 node scripts/check-oauth.mjs ║
  // ╚══════════════════════════════════════════════════════════════╝
  auth: {
    // 【①】mock=假用户登录（当前可演示）；zhihu=真实知乎登录
    mode: env('AUTH_MODE', 'mock'),
    jwtSecret: env('JWT_SECRET', ''),
    dbFile: env('DB_FILE', 'data/app.db'),
    zhihu: {
      // 【②】赛事页面分配的 App ID
      //      注意：与 developer.zhihu.com 的 ZHIHU_ACCESS_SECRET 是两套凭证，
      //      Access Secret 用于搜索/热榜，不能用来做用户登录。
      clientId: env('ZHIHU_OAUTH_CLIENT_ID', ''),
      // 【③】赛事页面分配的 App Key（只在服务端使用，不落库、不进前端）
      clientSecret: env('ZHIHU_OAUTH_CLIENT_SECRET', ''),
      // 端点已按知乎开放平台文档填好默认值，赛事方另行指定时才改
      authUrl: env('ZHIHU_OAUTH_AUTH_URL', 'https://openapi.zhihu.com/authorize'),
      tokenUrl: env('ZHIHU_OAUTH_TOKEN_URL', 'https://openapi.zhihu.com/access_token'),
      userUrl: env('ZHIHU_OAUTH_USER_URL', 'https://openapi.zhihu.com/user'),
      // 【④】公网 HTTPS 回调地址，必须与赛事页面登记值逐字符一致
      redirectUri: env('OAUTH_REDIRECT_URI', ''),
    },
  },

  // 无 key 时为 true，素材管线 / 编织层走 Mock
  get llmMock() {
    return !this.llm.apiKey;
  },
};
