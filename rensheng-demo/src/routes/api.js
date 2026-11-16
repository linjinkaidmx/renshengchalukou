// REST API 路由
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { config } from '../config.js';
import { requireLogin } from '../auth/token.js';
import { createArchive, touchArchive, setArchiveEnding, getArchive } from '../db.js';

export function registerRoutes(app, { repo, sessions, db }) {
  // 主题列表（公开，无需登录）
  app.get('/api/themes', async () => {
    const names = { quit_job: '裸辞', startup: '20 岁创业', kaoyan: '考研' };
    return repo.listThemes().map((t) => ({ ...t, name: names[t.theme] ?? t.theme }));
  });

  // 创建会话（开局）—— 要求登录，创建后立即落档
  app.post('/api/sessions', { preHandler: requireLogin }, async (req, reply) => {
    const { theme } = req.body ?? {};
    if (!theme || !repo.allOfTheme(theme).length) {
      return reply.code(400).send({ error: '无效主题' });
    }
    const s = sessions.create(theme);
    createArchive(db, {
      userId: req.user.uid,
      sessionId: s.id,
      theme: s.theme,
      state: s.state,
      currentId: s.current.id,
    });
    return {
      sessionId: s.id,
      event: publicEvent(s.current),
    };
  });

  // 做出选择 —— 要求登录；推进后更新存档；内存缺失时从库恢复
  app.post('/api/sessions/:id/choice', { preHandler: requireLogin }, async (req, reply) => {
    const { id } = req.params;
    try {
      // 归属校验必须无条件先做：若只在内存缺失时才查库，
      // 会话仍在内存时任何登录用户都能推进他人的会话。
      const archive = getArchive(db, id, req.user.uid);
      if (!archive) return reply.code(404).send({ error: '存档不存在' });

      // 进程重启后内存为空，用库里的快照恢复会话
      if (!sessions.get(id)) {
        sessions.restore(id, archive.state, archive.currentId);
      }

      const s = sessions.advance(id, req.body?.choiceId);
      touchArchive(db, { sessionId: id, state: s.state, currentId: s.current.id });
      return { event: publicEvent(s.current), stepCount: s.state.trail.length };
    } catch (e) {
      if (e.statusCode) return reply.code(e.statusCode).send({ error: e.message });
      throw e;
    }
  });

  // 结算（证据链）—— 要求登录；结算时写 ending
  app.get('/api/sessions/:id/settlement', { preHandler: requireLogin }, async (req, reply) => {
    const { id } = req.params;
    try {
      const archive = getArchive(db, id, req.user.uid);
      if (!archive) return reply.code(404).send({ error: '存档不存在' });

      if (!sessions.get(id)) {
        sessions.restore(id, archive.state, archive.currentId);
      }

      const result = sessions.settlement(id);
      setArchiveEnding(db, { sessionId: id, ending: result.ending });
      return result;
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
