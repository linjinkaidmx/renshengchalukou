// JWT 签发/校验（HMAC-SHA256 手写实现，不额外引入 @fastify/jwt）与 Cookie 读写。
// JWT 内只放 { uid, nickname }，有效期 7 天。
import { createHmac, timingSafeEqual } from 'node:crypto';

export const COOKIE_NAME = 'rc_token';
const TTL_SECONDS = 7 * 24 * 60 * 60;

const b64url = (buf) => Buffer.from(buf).toString('base64url');
const fromB64url = (text) => Buffer.from(text, 'base64url').toString('utf8');

/**
 * 创建一对签发/校验函数。secret 缺失时直接报错，避免无签名上线。
 * @param {string} secret JWT_SECRET
 */
export function createTokenCodec(secret) {
  if (!secret) {
    throw new Error('JWT_SECRET 未配置：请在 .env 中设置（openssl rand -hex 32）');
  }

  const signature = (data) => createHmac('sha256', secret).update(data).digest('base64url');

  /**
   * 签发 token。
   * @param {{ uid:number, nickname:string }} payload
   */
  function sign({ uid, nickname }) {
    const issuedAt = Math.floor(Date.now() / 1000);
    const header = b64url(JSON.stringify({ alg: 'HS256', typ: 'JWT' }));
    const body = b64url(
      JSON.stringify({ uid, nickname, iat: issuedAt, exp: issuedAt + TTL_SECONDS })
    );
    const data = `${header}.${body}`;
    return `${data}.${signature(data)}`;
  }

  /**
   * 校验 token，失败统一返回 null（不抛错，便于匿名访问场景）。
   * @returns {{ uid:number, nickname:string }|null}
   */
  function verify(token) {
    if (typeof token !== 'string') return null;

    const parts = token.split('.');
    if (parts.length !== 3) return null;

    const [header, body, mac] = parts;
    const expected = signature(`${header}.${body}`);

    // 长度不等时 timingSafeEqual 会抛错，先挡掉。
    if (mac.length !== expected.length) return null;
    if (!timingSafeEqual(Buffer.from(mac), Buffer.from(expected))) return null;

    let claims;
    try {
      claims = JSON.parse(fromB64url(body));
    } catch {
      return null;
    }

    if (!claims || typeof claims.uid !== 'number') return null;
    if (typeof claims.exp !== 'number' || claims.exp < Math.floor(Date.now() / 1000)) return null;

    return { uid: claims.uid, nickname: claims.nickname };
  }

  return { sign, verify };
}

/** 统一的 Cookie 选项：HttpOnly + SameSite=Lax，生产环境加 Secure。 */
export function cookieOptions(isProduction = process.env.NODE_ENV === 'production') {
  return {
    httpOnly: true,
    sameSite: 'lax',
    secure: isProduction,
    path: '/',
    maxAge: TTL_SECONDS,
  };
}

export function setAuthCookie(reply, token) {
  reply.setCookie(COOKIE_NAME, token, cookieOptions());
}

export function clearAuthCookie(reply) {
  reply.clearCookie(COOKIE_NAME, { path: '/' });
}

/**
 * preHandler 钩子：把 Cookie 中的 JWT 解析到 req.user，失败则为 null。
 * 全局注册，不拦截请求。
 */
export function attachUser(verify) {
  return async function attach(req) {
    const token = req.cookies?.[COOKIE_NAME];
    req.user = token ? verify(token) : null;
  };
}

/**
 * 需要登录的路由用它做 preHandler，未登录直接 401。
 */
export async function requireLogin(req, reply) {
  if (!req.user) {
    return reply.code(401).send({ error: '请先登录' });
  }
}
