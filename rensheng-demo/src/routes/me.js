// /api/me 与 /api/me/archives：当前用户与存档回看。
import { findUserById, listArchives, getArchive } from '../db.js';
import { requireLogin } from '../auth/token.js';
import { buildSettlement } from '../engine/session.js';

/**
 * @param {import('fastify').FastifyInstance} app
 * @param {{ db:object, repo:object }} deps
 */
export function registerMeRoutes(app, { db, repo }) {
  // 未登录返回 { user: null }
  app.get('/api/me', async (req) => {
    if (!req.user) return { user: null };

    const user = findUserById(db, req.user.uid);
    if (!user) return { user: null };

    return { user: { id: user.id, nickname: user.nickname, avatar: user.avatar } };
  });

  // 必须登录：该用户所有存档
  app.get('/api/me/archives', { preHandler: requireLogin }, async (req) => {
    return listArchives(db, req.user.uid);
  });

  // 必须登录且属于本人：按 state.trail + current_id 重建结算结构（含证据链溯源）
  app.get('/api/me/archives/:sessionId', { preHandler: requireLogin }, async (req, reply) => {
    const archive = getArchive(db, req.params.sessionId, req.user.uid);
    if (!archive) return reply.code(404).send({ error: '存档不存在' });

    const current = repo.get(archive.currentId);
    if (!current) return reply.code(409).send({ error: '存档引用的事件已不存在' });

    return buildSettlement(repo, {
      sessionId: archive.sessionId,
      theme: archive.theme,
      state: archive.state,
      current,
    });
  });
}
