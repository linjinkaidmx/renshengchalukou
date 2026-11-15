// 全量校验：事件结构、来源真实性、分支可走通性
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
const DIR = 'src/data/events';
const themes = readdirSync(DIR).filter(f => f.endsWith('.json'));
let errs = [];
for (const f of themes) {
  const list = JSON.parse(readFileSync(join(DIR, f), 'utf8'));
  const theme = f.replace('.json', '');
  const byStage = {};
  for (const e of list) (byStage[e.stage] ??= []).push(e);
  console.log(`\n== ${theme}: ${list.length} events ==`);
  for (const st of Object.keys(byStage).sort()) console.log(`  stage ${st}: ${byStage[st].length} events (lines: ${byStage[st].map(e=>e.enter.join('+')||'*').join(', ')})`);
  const open = list.find(e => e.stage === 0);
  if (!open) errs.push(`${theme}: 无开局`);
  if (open && open.choices.length !== 3) errs.push(`${theme}: 开局选项数 ${open.choices.length} != 3`);
  for (const e of list) {
    if (e.narrative.length < 180) errs.push(`${theme}/${e.id}: 正文过短 ${e.narrative.length}`);
    if (!e.attribution?.url) errs.push(`${theme}/${e.id}: 缺真实原帖链接`);
    if (!e.attribution?.author || e.attribution.author === '@') errs.push(`${theme}/${e.id}: 答主名为空`);
    if (!e.ending && e.choices.length < 2) errs.push(`${theme}/${e.id}: 选项少于 2`);
    if (e.ending && e.choices.length !== 0) errs.push(`${theme}/${e.id}: 结局不应有选项`);
  }
  for (let st = 1; st <= 4; st++) {
    const lines = new Set((byStage[st] || []).flatMap(e => e.enter));
    for (const l of ['bold','steady','escape']) if (!lines.has(l)) errs.push(`${theme}: stage${st} 缺 ${l} 线`);
  }
  const endings = list.filter(e => e.ending);
  console.log(`  endings: ${endings.length}, avg narrative ${Math.round(list.reduce((s,e)=>s+e.narrative.length,0)/list.length)} chars`);
  console.log(`  real authors: ${new Set(list.map(e=>e.attribution.author)).size}`);
}
console.log('\n== ERRORS ==');
console.log(errs.length ? errs.join('\n') : 'none');
if (errs.length) process.exitCode = 1;
