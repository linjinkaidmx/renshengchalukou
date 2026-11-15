// CI 统一测试入口：起服务 → 静态数据体检 → 端到端走查 → 汇总退出码
// 本地: npm test    CI: .cnb.yml 的 PR 门禁与 push 构建都调这一个入口
import { spawn } from 'node:child_process';
import { setTimeout as sleep } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const PORT = process.env.TEST_PORT || '8790';
const BASE_URL = `http://127.0.0.1:${PORT}`;
const node = process.execPath;

function run(script, env = {}) {
  return new Promise((resolve) => {
    const p = spawn(node, [script], {
      cwd: ROOT,
      env: { ...process.env, ...env },
      stdio: 'inherit',
    });
    p.on('exit', (code) => resolve(code ?? 1));
  });
}

let failed = false;

console.log('=== [1/2] 静态数据体检 validate.js ===');
if (await run('pipeline/validate.js') !== 0) failed = true;

console.log('\n=== 启动测试服务 ===');
const server = spawn(node, ['server.js'], {
  cwd: ROOT,
  env: { ...process.env, PORT },
  stdio: 'inherit',
});
let ready = false;
for (let i = 0; i < 60; i++) {
  try {
    const r = await fetch(`${BASE_URL}/`);
    if (r.ok) { ready = true; break; }
  } catch {}
  await sleep(300);
}
if (!ready) {
  console.error('服务未能在 18 秒内就绪');
  failed = true;
}

if (ready) {
  console.log('\n=== [2/2] 端到端走查 e2e.js（36 局）===');
  if (await run('pipeline/e2e.js', { BASE_URL }) !== 0) failed = true;
}

server.kill();

if (failed) {
  console.error('\nCI TEST FAILED');
  process.exitCode = 1;
} else {
  console.log('\nCI TEST PASS');
}
