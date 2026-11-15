// 服务入口
import Fastify from 'fastify';
import fastifyStatic from '@fastify/static';
import { join } from 'node:path';
import { readFile } from 'node:fs/promises';
import { config } from './src/config.js';
import { EventRepo } from './src/repo/eventRepo.js';
import { MatchEngine } from './src/engine/matcher.js';
import { SessionStore } from './src/engine/session.js';
import { registerRoutes } from './src/routes/api.js';

const app = Fastify({ logger: { level: 'warn' } });
await app.register(fastifyStatic, { root: join(config.root, 'web'), prefix: '/' });

// 兜底：显式根路由（避免 static 通配路由被其他插件覆盖导致 404）
app.get('/', async (_req, reply) => {
  reply.type('text/html; charset=utf-8');
  return readFile(join(config.root, 'web', 'index.html'));
});

// —— 组装依赖（手工组合根；接 SQLite 时只改这里）——
const repo = new EventRepo();
const engine = new MatchEngine(repo);
const sessions = new SessionStore(repo, engine);
registerRoutes(app, { repo, sessions });

await app.listen({ port: config.port, host: '0.0.0.0' });
console.log(`《人生岔路口》demo 已启动 → http://localhost:${config.port}`);
console.log(`事件库: ${repo.count()} 个事件 | LLM: ${config.llmMock ? 'Mock 模式（未配置 key）' : config.llm.model}`);
