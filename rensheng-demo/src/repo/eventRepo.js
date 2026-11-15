// 事件仓库：加载 seed 事件库，提供查询接口。
// Demo 阶段用内存实现；后续接入 SQLite/PG 只需替换本层，引擎与路由不动。
import { readFileSync, readdirSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const EVENTS_DIR = join(dirname(fileURLToPath(import.meta.url)), '..', 'data', 'events');

export class EventRepo {
  constructor() {
    /** @type {Map<string, import('../data/schema.js')>} */
    this.events = new Map();
    /** @type {Map<string, string[]>} theme -> event ids */
    this.byTheme = new Map();
    this._loadSeed();
  }

  _loadSeed() {
    for (const f of readdirSync(EVENTS_DIR).filter((f) => f.endsWith('.json'))) {
      const list = JSON.parse(readFileSync(join(EVENTS_DIR, f), 'utf8'));
      for (const ev of list) {
        if (this.events.has(ev.id)) throw new Error(`事件 id 冲突: ${ev.id}`);
        this.events.set(ev.id, ev);
        if (!this.byTheme.has(ev.theme)) this.byTheme.set(ev.theme, []);
        this.byTheme.get(ev.theme).push(ev.id);
      }
    }
  }

  /** 动态入库（素材管线用）：重复 id 则覆盖并告警 */
  upsert(ev) {
    this._validate(ev);
    this.events.set(ev.id, ev);
    if (!this.byTheme.has(ev.theme)) this.byTheme.set(ev.theme, []);
    if (!this.byTheme.get(ev.theme).includes(ev.id)) this.byTheme.get(ev.theme).push(ev.id);
    return ev;
  }

  _validate(ev) {
    for (const k of ['id', 'theme', 'stage', 'narrative', 'attribution']) {
      if (ev[k] === undefined) throw new Error(`事件缺少字段 ${k}: ${JSON.stringify(ev).slice(0, 100)}`);
    }
    if (!ev.ending && (!Array.isArray(ev.choices) || ev.choices.length === 0)) {
      throw new Error(`非结局事件缺少 choices: ${ev.id}`);
    }
  }

  get(id) {
    return this.events.get(id) ?? null;
  }

  /** 主题元信息（前端选主题用） */
  listThemes() {
    const themes = [];
    for (const [theme, ids] of this.byTheme) {
      const open = ids.map((id) => this.events.get(id)).find((e) => e.stage === 0);
      themes.push({ theme, openings: ids.filter((id) => this.events.get(id).stage === 0).length, total: ids.length, title: open?.narrative.slice(0, 0) ?? '' });
    }
    return themes;
  }

  allOfTheme(theme) {
    return (this.byTheme.get(theme) ?? []).map((id) => this.events.get(id));
  }

  count() {
    return this.events.size;
  }
}
