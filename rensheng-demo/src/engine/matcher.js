// 运行时匹配引擎：核心规则——
// 1. 条件过滤：enter 全含 / exclude 不含 / 未看过 / stage = 当前+1
// 2. 无合法后续时，收敛到 prefer 重叠最高的结局事件（保证任何路线都能走完）
// 3. 同分候选受控随机（重玩有新鲜感）
import { randomInt } from 'node:crypto';

function pickRandom(arr) {
  return arr[randomInt(arr.length)];
}

function preferOverlap(ev, facts) {
  if (!ev.prefer?.length) return 0;
  return ev.prefer.reduce((n, f) => n + (facts.has(f) ? 1 : 0), 0);
}

export class MatchEngine {
  /**
   * @param {import('../repo/eventRepo.js').EventRepo} repo
   */
  constructor(repo) {
    this.repo = repo;
  }

  /** 开局：取主题的 stage0 事件（多个则受控随机） */
  opening(theme) {
    const opens = this.repo.allOfTheme(theme).filter((e) => e.stage === 0);
    if (!opens.length) throw new Error(`主题 ${theme} 缺少开局事件`);
    return pickRandom(opens);
  }

  /**
   * 玩家做出选择后，返回下一个事件。
   * @param {object} state 会话状态 {theme,stage,facts:Set,seen:Set,trail:[]}
   * @param {object} choice 玩家选的选项
   */
  next(state, choice) {
    // 1. 写入选择带来的 facts，推进 stage
    for (const f of choice.set ?? []) state.facts.add(f);
    state.stage += 1;

    // 2. 条件过滤合法候选
    const candidates = this.repo
      .allOfTheme(state.theme)
      .filter((ev) => {
        if (ev.ending) return false;
        if (state.seen.has(ev.id)) return false;
        if (ev.stage !== state.stage) return false;
        if (ev.enter?.some((f) => !state.facts.has(f))) return false;
        if (ev.exclude?.some((f) => state.facts.has(f))) return false;
        return true;
      });

    if (candidates.length) return this._rank(candidates, state.facts);

    // 3. 收敛：无合法普通事件 → 找 prefer 重叠最高的结局
    const endings = this.repo.allOfTheme(state.theme).filter((e) => e.ending && !state.seen.has(e.id));
    if (!endings.length) throw new Error(`主题 ${state.theme} 缺少可用结局事件`);
    const best = Math.max(...endings.map((e) => preferOverlap(e, state.facts)));
    return this._rank(endings.filter((e) => preferOverlap(e, state.facts) === best), state.facts);
  }

  /** 排序：prefer 重叠高者优先，同分受控随机 */
  _rank(list, facts) {
    const best = Math.max(...list.map((e) => preferOverlap(e, facts)));
    const top = list.filter((e) => preferOverlap(e, facts) === best);
    return pickRandom(top);
  }
}
