// AuthProvider 抽象：业务代码只依赖 getAuthUrl / handleCallback / mockLogin 三个方法。
// 按 AUTH_MODE 在组合根选择实现，切换时不改业务代码。
import { createHash } from 'node:crypto';

/* ----------------------------- Mock（开发测试） ----------------------------- */

export class MockAuthProvider {
  provider = 'mock';

  getAuthUrl() {
    throw Object.assign(new Error('mock 模式没有授权页，请使用 /api/auth/login?name=xxx'), {
      statusCode: 400,
    });
  }

  async handleCallback(query) {
    const name = (query?.name ?? '').trim();
    if (!name) throw Object.assign(new Error('缺少 name 参数'), { statusCode: 400 });
    return this.mockLogin(name);
  }

  /** @returns {{provider:string, externalId:string, nickname:string, avatar:string}} */
  mockLogin(name) {
    const trimmed = String(name ?? '').trim();
    if (!trimmed) throw Object.assign(new Error('缺少 name 参数'), { statusCode: 400 });

    return {
      provider: 'mock',
      externalId: createHash('sha256').update(trimmed).digest('hex').slice(0, 16),
      nickname: trimmed,
      avatar: '',
    };
  }
}

/* ------------------------------- 知乎 OAuth ------------------------------- */

export class ZhihuOAuthProvider {
  provider = 'zhihu';

  /**
   * @param {{clientId:string, clientSecret:string, authUrl:string, tokenUrl:string,
   *          userUrl:string, redirectUri:string, paramStyle?:'zhihu'|'oauth2'}} cfg
   *
   * 注意：知乎并非标准 OAuth2 命名。授权页与 token 接口用的是
   * app_id / app_key，而不是 client_id / client_secret。
   * paramStyle 默认 'zhihu'；若平台后续改回标准命名，改成 'oauth2' 即可，
   * 其余代码不动。
   */
  constructor(cfg) {
    const missing = ['clientId', 'clientSecret', 'authUrl', 'tokenUrl', 'userUrl', 'redirectUri']
      .filter((key) => !cfg?.[key]);
    if (missing.length) {
      throw new Error(`AUTH_MODE=zhihu 缺少配置: ${missing.join(', ')}`);
    }
    this.cfg = cfg;
    this.style = cfg.paramStyle === 'oauth2' ? 'oauth2' : 'zhihu';
  }

  /** 应用标识 / 密钥在线缆上的字段名 —— 协议差异集中在这里。 */
  get #idKey() {
    return this.style === 'oauth2' ? 'client_id' : 'app_id';
  }

  get #secretKey() {
    return this.style === 'oauth2' ? 'client_secret' : 'app_key';
  }

  getAuthUrl(state) {
    const url = new URL(this.cfg.authUrl);
    url.searchParams.set('response_type', 'code');
    url.searchParams.set(this.#idKey, this.cfg.clientId);
    url.searchParams.set('redirect_uri', this.cfg.redirectUri);
    // 知乎实测回调不回传 state，但仍按协议发出，便于平台后续支持。
    if (state) url.searchParams.set('state', state);
    return url.toString();
  }

  async handleCallback(query) {
    // 知乎线上实测的回调参数名为 authorization_code；同时兼容标准 code。
    const code = query?.code ?? query?.authorization_code;
    if (!code) throw Object.assign(new Error('回调缺少授权码'), { statusCode: 400 });

    const accessToken = await this.#exchangeToken(code);
    const profile = await this.#fetchUser(accessToken);
    // access_token 用完即弃，不落库、不返回给前端。
    return profile;
  }

  async #exchangeToken(code) {
    // 知乎 token 接口：app_id / app_key / grant_type / redirect_uri / code
    // 回调参数叫 authorization_code，但这里的表单字段仍是 code。
    const form = new URLSearchParams({
      grant_type: 'authorization_code',
      [this.#idKey]: this.cfg.clientId,
      [this.#secretKey]: this.cfg.clientSecret,
      redirect_uri: this.cfg.redirectUri,
      code,
    });

    const res = await fetch(this.cfg.tokenUrl, {
      method: 'POST',
      headers: {
        'content-type': 'application/x-www-form-urlencoded',
        accept: 'application/json',
      },
      body: form,
    });

    const data = await readJson(res);
    const token = data?.access_token;
    if (!token) {
      throw Object.assign(new Error('换取 access_token 失败'), { statusCode: 502 });
    }
    return token;
  }

  async #fetchUser(accessToken) {
    const res = await fetch(this.cfg.userUrl, {
      headers: { authorization: `Bearer ${accessToken}`, accept: 'application/json' },
    });

    const data = await readJson(res);
    return mapZhihuUser(data);
  }
}

/**
 * ╔════════════════════════════════════════════════════════════════════╗
 * ║ 【唯一可能需要改代码的地方】知乎用户字段映射                        ║
 * ║                                                                    ║
 * ║ 联调时若报「缺少用户唯一标识」，或昵称/头像取不到，说明知乎实际     ║
 * ║ 返回的字段名与文档不一致 —— 只改这一个函数即可，其余代码不用动。    ║
 * ║ 排查方法：在 #fetchUser 里打印一次 data，看真实字段名。             ║
 * ╚════════════════════════════════════════════════════════════════════╝
 *
 * 已按开放平台文档适配 /user 接口的 uid / hash_id / fullname / avatar_path，
 * 并兼容 data 包裹层与 id / name / avatar_url 等常见变体。
 * uid 为 int64，可能超出 JS 安全整数范围，统一按字符串处理。
 */
export function mapZhihuUser(raw) {
  const u = raw?.data && typeof raw.data === 'object' ? raw.data : raw;

  const externalId = firstNonEmpty(u?.uid, u?.hash_id, u?.id, u?.user_id, u?.member_id);
  if (!externalId) {
    throw Object.assign(new Error('获取知乎用户信息失败：缺少用户唯一标识'), { statusCode: 502 });
  }

  return {
    provider: 'zhihu',
    externalId: String(externalId),
    nickname: String(firstNonEmpty(u?.fullname, u?.name, u?.nickname) ?? '知乎用户'),
    avatar: String(firstNonEmpty(u?.avatar_path, u?.avatar_url, u?.avatar) ?? ''),
  };
}

/* --------------------------------- 工厂 --------------------------------- */

/**
 * 按 AUTH_MODE 创建实现。
 * @param {'mock'|'zhihu'} mode
 * @param {object} zhihuConfig AUTH_MODE=zhihu 时必填
 */
export function createAuthProvider(mode, zhihuConfig) {
  if (mode === 'zhihu') return new ZhihuOAuthProvider(zhihuConfig);
  if (mode === 'mock' || !mode) return new MockAuthProvider();
  throw new Error(`未知的 AUTH_MODE: ${mode}（可选 mock | zhihu）`);
}

/* --------------------------------- 工具 --------------------------------- */

async function readJson(res) {
  const text = await res.text();

  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw Object.assign(new Error('上游返回非 JSON 响应'), { statusCode: 502 });
  }

  // 知乎实测：业务字段 code 为 20000 表示成功，不能把非 0 一律当失败。
  const code = data?.code;
  const businessOk = code === undefined || code === 0 || code === 20000 || code === '0';
  if (!res.ok || !businessOk) {
    const message = data?.error?.message ?? data?.message ?? data?.data ?? '上游请求失败';
    throw Object.assign(new Error(String(message)), { statusCode: 502 });
  }

  return data;
}

function firstNonEmpty(...values) {
  for (const value of values) {
    if (value !== undefined && value !== null && String(value).trim() !== '') return value;
  }
  return undefined;
}
