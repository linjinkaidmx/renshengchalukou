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
    const route = [...s.state.trail.map((t) => {
      const ev = this.repo.get(t.eventId);
      return { step: t.choiceLabel, narrative: ev.narrative.slice(0, 120) + '…', attribution: ev.attribution, url: ev.attribution?.url ?? '' };
    }), {
      step: '结局',
      narrative: s.current.narrative,
      attribution: s.current.attribution,
      endingKind: s.current.endingKind,
      url: s.current.attribution?.url ?? '',
    }];
    return {
      sessionId,
      theme: s.theme,
      ending: s.current.endingKind,
      steps: route,
      factCount: s.state.facts.size,
    };
  }
}
