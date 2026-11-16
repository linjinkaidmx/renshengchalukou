#!/usr/bin/env node
// 知乎 OAuth 接入自检：填完 .env 的【①②③④】后运行
//   node scripts/check-oauth.mjs
// 不消耗任何接口额度，不发起真实授权，只校验配置与本地协议组装是否正确。
import { config } from '../src/config.js';
import { createAuthProvider } from '../src/auth/provider.js';

const ok = (m) => console.log(`  \x1b[32m✓\x1b[0m ${m}`);
const bad = (m) => console.log(`  \x1b[31m✗\x1b[0m ${m}`);
const warn = (m) => console.log(`  \x1b[33m!\x1b[0m ${m}`);

let errors = 0;
const fail = (m) => { bad(m); errors += 1; };

console.log('\n知乎账号登录 · 接入自检\n' + '─'.repeat(52));

/* ── 【①】AUTH_MODE ── */
console.log('\n【①】AUTH_MODE');
const mode = config.auth.mode;
if (mode === 'mock') {
  warn(`当前是 mock 模式（假用户登录，功能可演示）`);
  warn(`要接知乎登录，把 .env 的 AUTH_MODE 改成 zhihu`);
  console.log('\n' + '─'.repeat(52));
  console.log('mock 模式下无需知乎凭证，自检结束。\n');
  process.exit(0);
} else if (mode === 'zhihu') {
  ok('AUTH_MODE=zhihu');
} else {
  fail(`AUTH_MODE=${mode} 非法，只能是 mock 或 zhihu`);
  process.exit(1);
}

/* ── JWT_SECRET ── */
console.log('\n【JWT_SECRET】登录态签名密钥');
const secret = config.auth.jwtSecret;
if (!secret) fail('未配置。zhihu 模式必须设置，否则服务拒绝启动');
else if (secret.length < 32) fail(`仅 ${secret.length} 字符，太短。用 openssl rand -hex 32 生成`);
else ok(`已配置（${secret.length} 字符）`);

/* ── 【②③】应用凭证 ── */
const z = config.auth.zhihu;
console.log('\n【②】App ID');
if (!z.clientId) fail('ZHIHU_OAUTH_CLIENT_ID 为空 —— 填赛事页面分配的 App ID');
else {
  ok(`已填：${z.clientId}`);
  if (/^[0-9a-f]{40}$/i.test(z.clientId)) {
    warn('看起来像 Access Secret（40 位十六进制）。');
    warn('Access Secret 用于搜索/热榜，不能做用户登录，请确认填的是 App ID');
  }
}

console.log('\n【③】App Key');
if (!z.clientSecret) fail('ZHIHU_OAUTH_CLIENT_SECRET 为空 —— 填赛事页面分配的 App Key');
else {
  ok(`已填（脱敏：${z.clientSecret.slice(0, 4)}…${z.clientSecret.slice(-4)}）`);
  if (z.clientSecret === z.clientId) fail('App Key 与 App ID 相同，应该是两个不同的值');
}

/* ── 【④】回调地址 ── */
console.log('\n【④】回调地址');
if (!z.redirectUri) {
  fail('OAUTH_REDIRECT_URI 为空 —— 填 https://你的域名/api/auth/callback');
} else {
  let u;
  try { u = new URL(z.redirectUri); } catch { u = null; }
  if (!u) {
    fail(`不是合法 URL：${z.redirectUri}`);
  } else {
    ok(`已填：${z.redirectUri}`);
    if (u.protocol !== 'https:') fail(`协议是 ${u.protocol}，知乎回调要求 https`);
    if (/^(localhost|127\.0\.0\.1|0\.0\.0\.0)$/.test(u.hostname)) {
      fail(`${u.hostname} 是本机地址，知乎服务器访问不到，必须用公网域名`);
    }
    if (!u.pathname.endsWith('/api/auth/callback')) {
      warn(`路径是 ${u.pathname}，本项目的回调路由是 /api/auth/callback`);
    }
    if (u.pathname.endsWith('/callback/')) {
      warn('结尾多了斜杠。必须与赛事页面登记值逐字符一致，建议去掉');
    }
    console.log(`     务必核对：此地址与赛事页面登记值完全一致（协议/域名/端口/路径/斜杠）`);
  }
}

/* ── 端点 ── */
console.log('\n【端点】通常不用改');
for (const [name, url, expect] of [
  ['授权页', z.authUrl, 'https://openapi.zhihu.com/authorize'],
  ['Token', z.tokenUrl, 'https://openapi.zhihu.com/access_token'],
  ['用户信息', z.userUrl, 'https://openapi.zhihu.com/user'],
]) {
  if (!url) fail(`${name} 端点为空`);
  else if (url === expect) ok(`${name}：${url}`);
  else warn(`${name}：${url}（与文档默认值 ${expect} 不同，确认是赛事方指定的）`);
}

/* ── 本地协议组装 ── */
console.log('\n【协议】本地组装校验（不联网）');
if (errors === 0) {
  try {
    const provider = createAuthProvider('zhihu', z);
    const authUrl = new URL(provider.getAuthUrl('selfcheck_state'));
    const p = authUrl.searchParams;

    if (p.get('app_id') === z.clientId) ok('授权 URL 正确发送 app_id');
    else fail(`授权 URL 的 app_id 异常：${p.get('app_id')}`);

    if (!p.has('client_id')) ok('未误发标准 OAuth2 的 client_id');
    else fail('错误地发送了 client_id，知乎要求 app_id');

    if (p.get('redirect_uri') === z.redirectUri) ok('redirect_uri 与配置一致');
    else fail('redirect_uri 组装异常');

    console.log(`\n  实际跳转地址：\n  ${authUrl.toString()}`);
  } catch (e) {
    fail(`provider 构造失败：${e.message}`);
  }
} else {
  warn('存在配置错误，跳过协议校验');
}

/* ── 结论 ── */
console.log('\n' + '─'.repeat(52));
if (errors === 0) {
  console.log('\x1b[32m配置齐全，可以启动服务做真实授权联调。\x1b[0m');
  console.log('\n  npm start');
  console.log('  然后用知乎账号访问 https://你的域名 点「知乎账号登录」');
  console.log('\n  联调注意：授权成功会 302 回首页并显示昵称；');
  console.log('  失败会回到 /?authError=1，此时看服务端日志里的 OAuth 回调失败原因。\n');
  process.exit(0);
} else {
  console.log(`\x1b[31m有 ${errors} 项需要修正，改完再跑一次本脚本。\x1b[0m\n`);
  process.exit(1);
}
