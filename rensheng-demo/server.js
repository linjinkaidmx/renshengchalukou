// 服务入口
import Fastify from 'fastify';
import fastifyStatic from '@fastify/static';
import cookie from '@fastify/cookie';
import { join } from 'node:path';
import { readFile } from 'node:fs/promises';
import { randomBytes } from 'node:crypto';
import { config } from './src/config.js';
import { EventRepo } from './src/repo/eventRepo.js';
import { MatchEngine } from './src/engine/matcher.js';
import { SessionStore } from './src/engine/session.js';
import { registerRoutes } from './src/routes/api.js';
import { openDb } from './src/db.js';
import { createAuthProvider } from './src/auth/provider.js';
import { createTokenCodec, attachUser } from './src/auth/token.js';
import { registerAuthRoutes } from './src/routes/auth.js';
import { registerMeRoutes } from './src/routes/me.js';

const app = Fastify({ logger: { level: 'warn' } });
await app.register(fastifyStatic, { root: join(config.root, 'web'), prefix: '/' });
await app.register(cookie);

// 兜底：显式根路由（避免 static 通配路由被其他插件覆盖导致 404）
app.get('/', async (_req, reply) => {
  reply.type('text/html; charset=utf-8');
  return readFile(join(config.root, 'web', 'index.html'));
});

// —— 组装依赖（手工组合根）——
const repo = new EventRepo();
const engine = new MatchEngine(repo);
const sessions = new SessionStore(repo, engine);

// 账号系统
const db = openDb(join(config.root, config.auth.dbFile));

// mock 模式允许无 JWT_SECRET 启动（开发期便利），生产/zhihu 模式必须显式配置
let jwtSecret = config.auth.jwtSecret;
if (!jwtSecret) {
  if (config.auth.mode === 'mock') {
    jwtSecret = randomBytes(32).toString('hex');
    console.warn('[警告] 未配置 JWT_SECRET，mock 模式已生成临时密钥；重启后登录态失效');
  } else {
    throw new Error('AUTH_MODE=zhihu 必须配置 JWT_SECRET（openssl rand -hex 32）');
  }
}

const { sign, verify } = createTokenCodec(jwtSecret);
const auth = createAuthProvider(config.auth.mode, config.auth.zhihu);

// 全局解析 Cookie 中的 JWT 到 req.user（不拦截请求）
app.addHook('preHandler', attachUser(verify));

registerAuthRoutes(app, { db, auth, sign });
registerMeRoutes(app, { db, repo });
registerRoutes(app, { repo, sessions, db });

await app.listen({ port: config.port, host: '0.0.0.0' });
console.log(`《人生岔路口》demo 已启动 → http://localhost:${config.port}`);
console.log(`事件库: ${repo.count()} 个事件 | LLM: ${config.llmMock ? 'Mock 模式（未配置 key）' : config.llm.model}`);
console.log(`账号: ${config.auth.mode === 'mock' ? 'Mock 模式（/api/auth/login?name=xxx）' : '知乎 OAuth'} | 存档库: ${config.auth.dbFile}`);
