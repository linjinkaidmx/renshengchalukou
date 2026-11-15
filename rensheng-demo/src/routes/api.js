// REST API 路由
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { config } from '../config.js';

export function registerRoutes(app, { repo, sessions }) {
  // 主题列表
  app.get('/api/themes', async () => {
    const names = { quit_job: '裸辞', startup: '20 岁创业', kaoyan: '考研' };
    return repo.listThemes().map((t) => ({ ...t, name: names[t.theme] ?? t.theme }));
  });

  // 创建会话（开局）
  app.post('/api/sessions', async (req, reply) => {
    const { theme } = req.body ?? {};
    if (!theme || !repo.allOfTheme(theme).length) {
      return reply.code(400).send({ error: '无效主题' });
    }
    const s = sessions.create(theme);
    return {
      sessionId: s.id,
      event: publicEvent(s.current),
    };
  });

  // 做出选择
  app.post('/api/sessions/:id/choice', async (req, reply) => {
    try {
      const s = sessions.advance(req.params.id, req.body?.choiceId);
      return { event: publicEvent(s.current), stepCount: s.state.trail.length };
    } catch (e) {
      if (e.statusCode) return reply.code(e.statusCode).send({ error: e.message });
      throw e;
    }
  });

  // 结算（证据链）
  app.get('/api/sessions/:id/settlement', async (req, reply) => {
    try {
      return sessions.settlement(req.params.id);
    } catch (e) {
      if (e.statusCode) return reply.code(e.statusCode).send({ error: e.message });
      throw e;
    }
  });

  // 素材库统计（演示用）：真实知乎帖子数 / 事件数 / 不同答主数
  app.get('/api/library/stats', async () => {
    const dir = join(config.root, 'src', 'data', 'sources');
    let sourceCount = 0;
    const authors = new Set();
    for (const f of readdirSync(dir).filter((x) => x.endsWith('.json') && !x.startsWith('_'))) {
      const list = JSON.parse(readFileSync(join(dir, f), 'utf8'));
      sourceCount += list.length;
      for (const s of list) if (s.author && s.author !== '知乎答主') authors.add(s.author);
    }
    return {
      sourceCount,
      authorCount: authors.size,
      totalEvents: repo.count(),
      themes: repo.listThemes(),
      runtimeLLMCalls: 0,
      runtimeSearchCalls: 0,
    };
  });
}

/** 对外输出事件时裁掉引擎内部字段 */
function publicEvent(ev) {
  return {
    id: ev.id,
    stage: ev.stage,
    narrative: ev.narrative,
    attribution: ev.attribution,
    choices: (ev.choices ?? []).map((c) => ({ id: c.id, label: c.label })),
    ending: ev.ending,
    endingKind: ev.endingKind ?? null,
  };
}
