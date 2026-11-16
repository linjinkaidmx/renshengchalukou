# 知乎账号登录 · 接入速查卡

> 拿到赛事凭证后看这一页就够了。**不需要改任何代码**，只改 `.env` 四行。

## 一、要改的四行

打开项目根目录的 `.env`（没有就 `cp .env.example .env`），找到标着
`【①】【②】【③】【④】` 的四行：

```ini
【①】AUTH_MODE=zhihu                    # 原本是 mock，改成 zhihu
【②】ZHIHU_OAUTH_CLIENT_ID=<App ID>     # 赛事页面分配
【③】ZHIHU_OAUTH_CLIENT_SECRET=<App Key> # 赛事页面分配
【④】OAUTH_REDIRECT_URI=https://你的域名/api/auth/callback
```

另外 `JWT_SECRET` 如果还没填，现在填上（和知乎无关，随时可填）：

```bash
openssl rand -hex 32
```

## 二、改完先自检

```bash
npm run check:oauth
```

这个脚本**不联网、不消耗额度**，只检查配置对不对。它会抓这些典型错误：

- 误把 Access Secret 当成 App ID 填进去（两者完全不同）
- 回调地址用了 `http://` 或 `localhost`（知乎服务器访问不到）
- App Key 和 App ID 填成同一个值
- JWT_SECRET 太短或没填

全绿之后会打印出真实的授权跳转地址，可以肉眼核对一遍。

## 三、启动联调

```bash
npm start
```

用知乎账号访问 `https://你的域名`，点「知乎账号登录」。

- 成功：跳回首页，顶部显示你的知乎昵称
- 失败：跳回 `/?authError=1`，页面有提示，**具体原因看服务端日志**

## 四、两个最容易踩的坑

**坑一：凭证搞混**

| | Access Secret | App ID / App Key |
|---|---|---|
| 长相 | 40 位十六进制，如 `d3d0...ef12` | 赛事页面分配 |
| 来源 | developer.zhihu.com 个人中心 | 赛事页面 |
| 用途 | 搜索、热榜、读自己的数据 | **让别的用户登录你的网站** |

填错了自检脚本会警告。

**坑二：回调地址不一致**

`OAUTH_REDIRECT_URI` 必须与赛事页面登记值**逐字符一致**——协议、域名、端口、
路径、尾部斜杠，差一个字符授权就失败。常见差异：

- `http` vs `https`
- 带 `www` vs 不带
- 结尾多一个 `/`

## 五、万一联调报错

**「缺少用户唯一标识」或昵称头像取不到**

说明知乎实际返回的字段名与文档不一致。只改一个函数：
`src/auth/provider.js` 里的 `mapZhihuUser()`，文件里有醒目注释框标出。
排查方法是在 `#fetchUser` 里打印一次 `data`，看真实字段名。

**「换取 access_token 失败」**

多半是 App Key 不对，或回调地址与登记值不一致。

**授权页打不开 / 参数报错**

跑 `npm run check:oauth` 看打印出的跳转地址，核对 `app_id` 和 `redirect_uri`。

## 六、已经为你处理好的协议差异

这些是知乎与标准 OAuth2 不同的地方，代码里已适配，你不用管：

| 环节 | 标准 OAuth2 | 知乎实际 |
|---|---|---|
| 应用标识 | `client_id` | `app_id` |
| 应用密钥 | `client_secret` | `app_key` |
| 回调参数 | `code` | `authorization_code`（token 表单仍用 `code`） |
| 成功判定 | HTTP 200 | 业务码 `20000` 也是成功 |
| `state` | 回传 | 不回传（故只在两边都有值时才强校验） |
| `uid` | — | int64，超 JS 安全整数，按字符串处理 |

`.env` 里的变量名沿用任务书的 `CLIENT_ID` / `CLIENT_SECRET` 命名，
映射到 `app_id` / `app_key` 由 `provider.js` 负责。

## 七、随时可以切回 mock

把 `AUTH_MODE` 改回 `mock` 重启即可，用于演示或排查问题。
两种模式共用同一套存档逻辑，业务代码完全不感知登录方式。
