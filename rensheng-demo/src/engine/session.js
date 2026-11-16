// 会话层：创建 / 推进 / 结算。运行时零 LLM、零搜索——纯数据库匹配。
import { randomUUID } from 'node:crypto';

export class SessionStore {
  /**
   * @param {import('../repo/eventRepo.js').EventRepo} repo
   * @param {import('../engine/matcher.js').MatchEngine} engine
   */
  constructor(repo, engine) {
    this.repo = repo;
    this.engine = engine;
    /** @type {Map<string, object>} */
    this.sessions = new Map();
  }

  create(theme) {
    const opening = this.engine.opening(theme);
    const session = {
      id: randomUUID(),
      theme,
      createdAt: new Date().toISOString(),
      state: { theme, stage: 0, facts: new Set(), seen: new Set([opening.id]), trail: [] },
      current: opening,
    };
    this.sessions.set(session.id, session);
    return session;
  }

  get(id) {
    return this.sessions.get(id) ?? null;
  }

  /**
   * 从持久化存档恢复会话到内存（进程重启后继续推进）。
   * state 已由 db.js 还原过 Set；current 按 currentId 从事件库取回。
   * @param {string} sessionId
   * @param {object} state  {theme,stage,facts:Set,seen:Set,trail:[]}
   * @param {string} currentId 当前节点事件 id
   */
  restore(sessionId, state, currentId) {
    const current = this.repo.get(currentId);
    if (!current) {
      throw Object.assign(new Error('存档引用的事件已不存在'), { statusCode: 409 });
    }
    const session = {
      id: sessionId,
      theme: state.theme,
      createdAt: new Date().toISOString(),
      state,
      current,
      restored: true,
    };
    this.sessions.set(sessionId, session);
    return session;
  }

  /** 推进到下一节点 */
  advance(sessionId, choiceId) {
    const s = this.get(sessionId);
    if (!s) throw Object.assign(new Error('会话不存在'), { statusCode: 404 });
    if (s.current.ending) throw Object.assign(new Error('本局已结束'), { statusCode: 409 });

    const choice = s.current.choices.find((c) => c.id === choiceId);
    if (!choice) throw Object.assign(new Error('无效选项'), { statusCode: 400 });

    s.state.trail.push({ eventId: s.current.id, choiceId, choiceLabel: choice.label });
    const next = this.engine.next(s.state, choice);
    s.state.seen.add(next.id);
    s.current = next;
    return s;
  }

  /** 结算：完整路线 + 每段溯源证据链 */
  settlement(sessionId) {
    const s = this.get(sessionId);
    if (!s) throw Object.assign(new Error('会话不存在'), { statusCode: 404 });
    return buildSettlement(this.repo, {
      sessionId,
      theme: s.theme,
      state: s.state,
      current: s.current,
    });
  }
}

/**
 * 按 trail + 当前事件重建结算结构（证据链溯源）。
 * 抽成独立纯函数，供运行时 settlement 与存档回看 /api/me/archives/:id 共用，
 * 保证两边返回结构完全一致。
 * @param {import('../repo/eventRepo.js').EventRepo} repo
 * @param {{sessionId:string, theme:string, state:object, current:object}} ctx
 */
export function buildSettlement(repo, { sessionId, theme, state, current }) {
  const route = [
    ...state.trail.map((t) => {
      const ev = repo.get(t.eventId);
      return {
        step: t.choiceLabel,
        narrative: ev ? ev.narrative.slice(0, 120) + '…' : '',
        attribution: ev?.attribution,
        url: ev?.attribution?.url ?? '',
      };
    }),
    {
      step: '结局',
      narrative: current.narrative,
      attribution: current.attribution,
      endingKind: current.endingKind,
      url: current.attribution?.url ?? '',
    },
  ];

  return {
    sessionId,
    theme,
    ending: current.endingKind,
    steps: route,
    factCount: state.facts.size,
  };
}
