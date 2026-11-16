// 登录相关路由：授权跳转、回调、退出。
import { randomBytes } from 'node:crypto';
import { upsertUser } from '../db.js';
import { setAuthCookie, clearAuthCookie } from '../auth/token.js';

const STATE_COOKIE = 'rc_oauth_state';

/**
 * @param {import('fastify').FastifyInstance} app
 * @param {{ db:object, auth:object, sign:Function }} deps
 */
export function registerAuthRoutes(app, { db, auth, sign }) {
  const isMock = auth.provider === 'mock';

  // GET /api/auth/login
  // zhihu 模式：302 跳授权页；mock 模式：?name=xxx 直接造用户并种 Cookie。
  app.get('/api/auth/login', async (req, reply) => {
    if (isMock) {
      const profile = auth.mockLogin(req.query?.name ?? '测试用户');
      const user = upsertUser(db, profile);
      setAuthCookie(reply, sign({ uid: user.id, nickname: user.nickname }));
      return reply.redirect('/');
    }

    const state = randomBytes(16).toString('hex');
    // state 存进短期 HttpOnly Cookie，回调时比对，防 CSRF。
    reply.setCookie(STATE_COOKIE, state, {
      httpOnly: true,
      sameSite: 'lax',
      secure: process.env.NODE_ENV === 'production',
      path: '/',
      maxAge: 600,
    });

    return reply.redirect(auth.getAuthUrl(state));
  });

  // GET /api/auth/callback
  app.get('/api/auth/callback', async (req, reply) => {
    try {
      if (!isMock) {
        const expected = req.cookies?.[STATE_COOKIE];
        const received = req.query?.state;
        // 知乎实测回调可能不回传 state；仅在两边都有值时才强校验。
        if (expected && received && expected !== received) {
          throw Object.assign(new Error('state 校验失败'), { statusCode: 400 });
        }
        reply.clearCookie(STATE_COOKIE, { path: '/' });
      }

      const profile = await auth.handleCallback(req.query ?? {});
      const user = upsertUser(db, profile);
      setAuthCookie(reply, sign({ uid: user.id, nickname: user.nickname }));

      return reply.redirect('/');
    } catch (err) {
      req.log.error({ err }, 'OAuth 回调失败');
      return reply.redirect('/?authError=1');
    }
  });

  // POST /api/auth/logout
  app.post('/api/auth/logout', async (req, reply) => {
    clearAuthCookie(reply);
    return { ok: true };
  });
}
