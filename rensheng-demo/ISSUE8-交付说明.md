# Issue #8 账号系统 —— 交付说明

基于仓库现有 9 个文件完成改造，目录结构与路径保持不变。
全部代码已在本地真实启动、真实 HTTP 调用、真实浏览器操作下验证通过。

## 一、文件清单

### 新建（5 个）

| 文件 | 职责 |
|---|---|
| `src/db.js` | 打开 SQLite、建表、用户与存档数据访问、**state 的 Set 序列化** |
| `src/auth/provider.js` | AuthProvider 抽象 + MockAuthProvider + ZhihuOAuthProvider |
| `src/auth/token.js` | HMAC-SHA256 签发/校验 JWT、Cookie 读写、鉴权钩子 |
| `src/routes/auth.js` | `/api/auth/login`、`/callback`、`/logout` |
| `src/routes/me.js` | `/api/me`、`/api/me/archives`、`/api/me/archives/:sessionId` |

### 改造（6 个）

| 文件 | 改动 |
|---|---|
| `server.js` | 组合根接线：cookie 插件、JWT、AuthProvider、三组路由注册 |
| `src/config.js` | 追加 `auth` 配置节（mode / jwtSecret / dbFile / zhihu 端点） |
| `src/engine/session.js` | 新增 `restore()` 方法；抽出 `buildSettlement()` 纯函数 |
| `src/routes/api.js` | 三个端点加登录校验与落档；归属校验 |
| `web/index.html` | 用户栏、登录引导、我的存档列表与回看详情 |
| `package.json` | 新增 `@fastify/cookie@^9.4.0` |

### 未改动（2 个）

`src/engine/matcher.js`、`src/repo/eventRepo.js` —— 按任务书要求完全不动。

## 二、三个必须说明的技术决策

### 1. state 里的 Set 会被 JSON 吃掉（最关键）

`SessionStore` 的 `state.facts` 和 `state.seen` 是 `Set`。任务书要求
「`state_json` 存 SessionStore 的 state 整包 JSON」，但直接 `JSON.stringify`：

```js
JSON.stringify({ facts: new Set(['裸辞']), seen: new Set(['e1']) })
// → {"facts":{},"seen":{}}   两个 Set 全变成空对象
```

后果：进程重启恢复存档后，玩家积累的所有 facts 与去重记录清零，
`matcher.js` 的 `enter` / `exclude` / `prefer` 条件判断全部失效，剧情会走错分支。

处理：在 `db.js` 的持久化边界做转换 —— `serializeState()` 落库前把 Set 转数组，
`deserializeState()` 读库后还原为 Set。引擎与会话层代码无需任何改动。

实测验证：重启后续玩，结算 `factCount: 2`，库中 `state_json` 为
`"facts":["有过渡","平薪跳槽"]`，数组形式正确保留。

### 2. 归属校验必须无条件先做

任务书第七节「会话不存在于内存时尝试从库里恢复」，若照字面写成：

```js
if (!sessions.get(id)) {              // ❌ 越权漏洞
  const archive = getArchive(db, id, req.user.uid);
  ...
}
```

会话仍在内存时归属校验被整个跳过，任何登录用户只要知道 sessionId
就能推进别人的存档。正确做法是把 `getArchive(db, id, req.user.uid)`
提到 `if` 外面无条件执行，它同时承担归属校验和恢复数据源两个职责。

实测验证：另一账号访问他人 sessionId，choice / settlement / 存档详情
三个端点均返回 404。

### 3. 知乎 OAuth 并非标准参数命名

任务书写「标准 OAuth2 授权码模式」，但知乎开放平台实际协议不同：

| 环节 | 标准 OAuth2 | 知乎实际 |
|---|---|---|
| 授权页 / token 应用标识 | `client_id` | **`app_id`** |
| token 应用密钥 | `client_secret` | **`app_key`** |
| 回调返回参数 | `code` | **`authorization_code`**（token 表单字段仍是 `code`） |
| 成功判定 | HTTP 200 | 业务码 **`20000`** 也表示成功 |
| `state` | 回传 | **不回传**（故只在两边都有值时强校验） |

`provider.js` 已全部适配，字段名集中在 `#idKey` / `#secretKey` 两个 getter，
构造时传 `paramStyle: 'oauth2'` 可一键切回标准命名。

实测验证：zhihu 模式跳转地址为
`https://openapi.zhihu.com/authorize?response_type=code&app_id=...&redirect_uri=...&state=...`

另：`/user` 返回的 `uid` 是 int64（如 `969570047710216200`，超出 JS 安全整数），
`mapZhihuUser` 统一按字符串处理，`external_id` 列为 TEXT，不丢精度。

## 三、验收结果

### 任务书三条验收标准

| # | 标准 | 验证方式 | 结果 |
|---|---|---|---|
| 1 | 换设备登录后能看到自己走过的故事与结局 | 重启服务 + 全新 Cookie 重新登录，存档列表仍返回该局与 ending | ✅ |
| 2 | 密钥 / token 0 入库 | `users` + `archives` 全表 dump 扫描 secret / token / JWT 片段 | ✅ 零命中 |
| 3 | mock 与真实 OAuth 切换不改业务代码 | `api.js` / `me.js` / `session.js` 中 `mock\|zhihu` 出现次数均为 0 | ✅ |

### 完成定义自检清单

| 项 | 结果 |
|---|---|
| mock 模式 `GET /api/auth/login?name=测试` 能种 Cookie 登录 | ✅ 302 + HttpOnly Cookie |
| 创建会话 → 选择几步 → `/api/me/archives` 能看到记录 | ✅ stepCount / ending 正确 |
| 重启进程后同一 Cookie 请求旧 sessionId 仍能推进 | ✅ 从库恢复，facts 完整 |
| `AUTH_MODE=zhihu` 回调登录 | ⏸ 见下方「唯一待办」 |
| `.gitignore` 覆盖 `.env` 与 `data/` | ✅ |

### 额外安全验证

| 项 | 结果 |
|---|---|
| 未登录访问受保护接口 | 401 `{"error":"请先登录"}` |
| 篡改签名 / 乱码 Cookie | `{"user":null}`，不被接受 |
| 越权读他人存档 / 推进他人会话 / 读他人结算 | 全部 404 |
| 登出清 Cookie | `rc_token=; Expires=Thu, 01 Jan 1970` |
| `AUTH_MODE=zhihu` 缺 JWT_SECRET | 启动即报错，拒绝无签名上线 |
| `AUTH_MODE=zhihu` 缺 App ID / App Key | 启动即报错，列出缺失项 |
| `AUTH_MODE` 填未知值 | 启动即报错 |
| OAuth 回调失败 / 缺授权码 | 302 回 `/?authError=1`，前端有提示 |

### 浏览器端验证

真实浏览器完整走查：未登录显示登录按钮 → 点主题触发登录引导 →
登录后显示「🦊 王雨茜 的人生档案」+ 我的存档 / 退出 →
存档列表显示 2 段人生 → 点进回看显示结局正文与 3 条证据链溯源链接 →
新开一局走到终幕，结算页证据链正常。

## 四、唯一待办

`AUTH_MODE=zhihu` 的真实回调联调，需要赛事页面分配的 **App ID / App Key**。
按黑客松文档，这组凭证要等作品提交入口开放后才在赛事页面分配。

代码侧已就绪：填入 `.env` 的 `ZHIHU_OAUTH_CLIENT_ID` / `ZHIHU_OAUTH_CLIENT_SECRET`
和 `OAUTH_REDIRECT_URI`，把 `AUTH_MODE` 改成 `zhihu` 即可，无需改任何代码。

## 五、运行方式

```bash
npm install                      # 已含 @fastify/cookie@^9.4.0
cp .env.example .env
# .env 里填 JWT_SECRET（openssl rand -hex 32）
npm start                        # → http://localhost:8787
```

mock 模式下访问 `/api/auth/login?name=你的名字` 即可登录测试。

**依赖版本注意**：`@fastify/cookie` 必须锁 `^9`。最新的 11.x 要求 Fastify 5，
本项目是 Fastify 4，直接 `npm i @fastify/cookie` 会在启动时抛
`FST_ERR_PLUGIN_VERSION_MISMATCH`。已验证 9.4.0 与 Fastify 4.29.1 配合正常。

## 六、关于种子数据

本地验证需要可运行的事件库，我造了 `src/data/events/quit_job.json`（5 个事件）
和 `src/data/sources/quit_job.json`（3 条来源）作为占位。

**合并到你的仓库时请勿覆盖这两个文件** —— 你仓库里有真实的知乎素材数据。
账号系统本身不依赖具体事件内容，只依赖 `eventRepo` 的查询接口。

## 七、部署提示

程序与 `data/app.db` 同机运行，Nginx 反代 443 → 8787，
`OAUTH_REDIRECT_URI` 填公网回调地址并与赛事页面登记值完全一致
（协议、域名、端口、路径、尾部斜杠都要一致）。
生产环境 `NODE_ENV=production` 会自动给 Cookie 加 `Secure` 标记。
给 `data/app.db` 配 cron 每日备份。
