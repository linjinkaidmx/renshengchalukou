import { readFileSync, writeFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
const SRC = 'src/data/sources', OUT = 'src/data/events';
const files = readdirSync(SRC).filter(f => f.endsWith('.json') && !f.startsWith('_'));
let fixed = 0;
const authorByUrl = new Map();
const authorById = new Map();
for (const f of files) {
  const p = join(SRC, f);
  const list = JSON.parse(readFileSync(p, 'utf8'));
  for (const s of list) {
    if (!s.author || !s.author.trim()) { s.author = '知乎答主'; fixed++; }
    if (s.url) authorByUrl.set(s.url, s.author);
    authorById.set(s.id, s.author);
  }
  writeFileSync(p, JSON.stringify(list, null, 2), 'utf8');
}
for (const f of readdirSync(OUT).filter(f => f.endsWith('.json'))) {
  const p = join(OUT, f);
  const list = JSON.parse(readFileSync(p, 'utf8'));
  for (const e of list) {
    const a = e.attribution;
    if (!a.author || a.author === '@' || a.author.trim() === '@') {
      const real = authorByUrl.get(a.url) || '知乎答主';
      a.author = `@${real}`;
      a.note = a.note.replace(/答主 @(?: |《)/, `答主 @${real} `).replace(/答主 @(?:《|$)/, `答主 @${real} `);
      fixed++;
    }
  }
  writeFileSync(p, JSON.stringify(list, null, 2), 'utf8');
}
console.log(`fixed ${fixed} empty-author records`);
