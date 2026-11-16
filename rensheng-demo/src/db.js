// SQLite 持久化层：打开库、建表，并提供用户与存档的数据访问方法。
// 使用 Node 22+ 内置 node:sqlite，不引入原生依赖。
import { DatabaseSync } from 'node:sqlite';
import { mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';

const SCHEMA = `
CREATE TABLE IF NOT EXISTS users (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  provider    TEXT NOT NULL,
  external_id TEXT NOT NULL,
  nickname    TEXT NOT NULL,
  avatar      TEXT DEFAULT '',
  created_at  TEXT NOT NULL,
  UNIQUE(provider, external_id)
);

CREATE TABLE IF NOT EXISTS archives (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id     INTEGER NOT NULL REFERENCES users(id),
  session_id  TEXT NOT NULL UNIQUE,
  theme       TEXT NOT NULL,
  state_json  TEXT NOT NULL,
  current_id  TEXT NOT NULL,
  ending      TEXT,
  updated_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_archives_user ON archives(user_id);
`;

/**
 * 打开数据库并完成建表。
 * @param {string} file 数据库文件路径，默认 data/app.db
 */
export function openDb(file = 'data/app.db') {
  const path = resolve(file);
  mkdirSync(dirname(path), { recursive: true });

  const db = new DatabaseSync(path);
  db.exec('PRAGMA journal_mode = WAL;');
  db.exec('PRAGMA foreign_keys = ON;');
  db.exec(SCHEMA);
  return db;
}

const now = () => new Date().toISOString();

/* ------------------------- state 的 Set 序列化处理 -------------------------
 * SessionStore 的 state.facts / state.seen 是 Set，JSON.stringify 会把它们
 * 变成 {}，导致事实与去重记录全部丢失。这里落库前转数组、读库后还原为 Set。
 * 该转换只发生在持久化边界，引擎与会话层代码无需改动。
 * ------------------------------------------------------------------------ */

/** state → 可入库的 JSON 字符串 */
export function serializeState(state) {
  return JSON.stringify({
    theme: state.theme,
    stage: state.stage,
    facts: [...(state.facts ?? [])],
    seen: [...(state.seen ?? [])],
    trail: state.trail ?? [],
  });
}

/** 库中 JSON → 还原 Set 的 state 对象 */
export function deserializeState(text) {
  const raw = safeParse(text);
  return {
    theme: raw.theme,
    stage: Number(raw.stage ?? 0),
    facts: new Set(Array.isArray(raw.facts) ? raw.facts : []),
    seen: new Set(Array.isArray(raw.seen) ? raw.seen : []),
    trail: Array.isArray(raw.trail) ? raw.trail : [],
  };
}

/* ---------------------------------- 用户 ---------------------------------- */

/**
 * 按 (provider, externalId) 查找用户，不存在则创建；已存在则刷新昵称与头像。
 */
export function upsertUser(db, { provider, externalId, nickname, avatar = '' }) {
  if (!provider || !externalId) throw new Error('upsertUser 需要 provider 与 externalId');

  db.prepare(
    `INSERT INTO users (provider, external_id, nickname, avatar, created_at)
     VALUES (?, ?, ?, ?, ?)
     ON CONFLICT(provider, external_id) DO UPDATE SET
       nickname = excluded.nickname,
       avatar   = excluded.avatar`
  ).run(provider, externalId, nickname || '知乎用户', avatar || '', now());

  return db
    .prepare('SELECT * FROM users WHERE provider = ? AND external_id = ?')
    .get(provider, externalId);
}

export function findUserById(db, id) {
  return db.prepare('SELECT * FROM users WHERE id = ?').get(id) ?? null;
}

/* ---------------------------------- 存档 ---------------------------------- */

/** 创建会话时落一行存档。 */
export function createArchive(db, { userId, sessionId, theme, state, currentId }) {
  db.prepare(
    `INSERT INTO archives (user_id, session_id, theme, state_json, current_id, ending, updated_at)
     VALUES (?, ?, ?, ?, ?, NULL, ?)
     ON CONFLICT(session_id) DO UPDATE SET
       state_json = excluded.state_json,
       current_id = excluded.current_id,
       updated_at = excluded.updated_at`
  ).run(userId, sessionId, theme ?? '', serializeState(state), String(currentId ?? ''), now());
}

/** 每次推进后更新存档快照。 */
export function touchArchive(db, { sessionId, state, currentId }) {
  db.prepare(
    `UPDATE archives SET state_json = ?, current_id = ?, updated_at = ? WHERE session_id = ?`
  ).run(serializeState(state), String(currentId ?? ''), now(), sessionId);
}

/** 结算时写入结局类型。 */
export function setArchiveEnding(db, { sessionId, ending }) {
  db.prepare('UPDATE archives SET ending = ?, updated_at = ? WHERE session_id = ?').run(
    ending ?? null,
    now(),
    sessionId
  );
}

/** 列出某用户全部存档（最近更新在前）。 */
export function listArchives(db, userId) {
  const rows = db
    .prepare('SELECT * FROM archives WHERE user_id = ? ORDER BY updated_at DESC')
    .all(userId);

  return rows.map((row) => ({
    sessionId: row.session_id,
    theme: row.theme,
    ending: row.ending,
    stepCount: deserializeState(row.state_json).trail.length,
    updatedAt: row.updated_at,
  }));
}

/**
 * 取单条存档；传 userId 时校验归属，不属于本人返回 null。
 */
export function getArchive(db, sessionId, userId = null) {
  const row = db.prepare('SELECT * FROM archives WHERE session_id = ?').get(sessionId);
  if (!row) return null;
  if (userId !== null && row.user_id !== userId) return null;

  return {
    sessionId: row.session_id,
    userId: row.user_id,
    theme: row.theme,
    state: deserializeState(row.state_json),
    currentId: row.current_id,
    ending: row.ending,
    updatedAt: row.updated_at,
  };
}

function safeParse(text) {
  try {
    return JSON.parse(text) ?? {};
  } catch {
    return {};
  }
}
