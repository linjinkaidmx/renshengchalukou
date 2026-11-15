// 多局随机走查：三主题各跑 12 局，确认能走满 5 次选择并到达结局
// BASE_URL 由 ci-test.mjs 注入；本地手动跑时默认 8787
const BASE = process.env.BASE_URL || 'http://localhost:8787';
const themes = ['quit_job', 'startup', 'kaoyan'];
let fail = 0;
for (const t of themes) {
  let steps = [], endings = new Set(), lens = [];
  for (let k = 0; k < 12; k++) {
    let s = await (await fetch(`${BASE}/api/sessions`, { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({theme:t}) })).json();
    if (!s.sessionId) { console.log('CREATE FAIL', t, s); fail++; continue; }
    const sid = s.sessionId;
    let n = 0;
    lens.push(s.event.narrative.length);
    while (!s.event.ending && n < 12) {
      const cs = s.event.choices;
      if (!cs.length) { console.log('DEAD END', t, s.event.id); fail++; break; }
      const pick = cs[Math.floor(Math.random()*cs.length)];
      s = await (await fetch(`${BASE}/api/sessions/${sid}/choice`, { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({choiceId:pick.id}) })).json();
      if (s.error) { console.log('ADVANCE FAIL', t, s.error); fail++; break; }
      lens.push(s.event.narrative.length);
      n++;
    }
    steps.push(n);
    if (s.event.ending) {
      endings.add(s.event.endingKind);
      const settle = await (await fetch(`${BASE}/api/sessions/${sid}/settlement`)).json();
      if (!settle.steps?.length || !settle.steps.every(x => x.attribution?.url)) { console.log('EVIDENCE FAIL', t); fail++; }
    } else {
      console.log('NO ENDING', t, s.event.id);
      fail++;
    }
  }
  console.log(`${t}: steps=[${steps.join(',')}] avgNarr=${Math.round(lens.reduce((a,b)=>a+b,0)/lens.length)} endings=${endings.size} [${[...endings].join(' | ')}]`);
}
const stats = await (await fetch(`${BASE}/api/library/stats`)).json();
const root = await (await fetch(`${BASE}/`)).text();
const rootOk = root.includes('人生岔路口');
console.log(`stats: sources=${stats.sourceCount} authors=${stats.authorCount} events=${stats.totalEvents}`);
if (!stats.sourceCount || !stats.totalEvents) { console.log('STATS FAIL: 素材库或事件库为空'); fail++; }
if (stats.runtimeLLMCalls !== 0 || stats.runtimeSearchCalls !== 0) { console.log('ZERO-GEN VIOLATION: 运行时产生了 LLM/搜索调用'); fail++; }
console.log(`root: ${rootOk ? '200 OK' : 'FAIL'}`);
if (!rootOk) fail++;
console.log(fail ? `FAILURES: ${fail}` : 'ALL PASS');
if (fail) process.exitCode = 1;
