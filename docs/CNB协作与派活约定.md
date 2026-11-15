# CNB 协作与派活约定

> 仓库：https://cnb.cool/buchiyali/szu-heikesong
> 适用：知乎黑客松 S3 深大团队 · 摸底期收尾 → 开发期日常协作

---

## 一、开工前每人必做

1. **CNB 账号**（本仓库在 CNB，不是 GitHub）：注册后把**用户名发给队长**，由队长加为仓库 **Developer**。否则只能看代码，不能 push、不能被指派 issue。
2. 知乎账号**实名认证 + 绑手机号**（官方硬规定，OAuth 接口需要）。
3. 本地装 **Node.js 18+** 和 Git；仓库 clone 到**纯英文路径**（避免中文路径编码问题）。

---

## 二、Issue = 任务卡（队长派活用）

**谁提**：队长把任务拆成 issue，一件事一张卡，不要一张卡塞多个不相关任务。
**谁接**：组员在 issue 下评论「我接」并 @队长，队长把处理人（assignee）设成对应组员；也可建卡时直接指派。

### 标题格式

`[类型] 一句话说清要做什么`

类型前缀：`[调研]` `[前端]` `[后端]` `[内容]` `[文档]` `[Bug]` `[杂项]`

### 正文模板（复制即可）

```markdown
## 要做什么
（一句话背景 + 具体要交付的东西）

## 交付物
- [ ] 文件 / 报告 / 功能 1 → 放哪个目录
- [ ] 文件 / 报告 / 功能 2

## 验收标准
- 怎样算做完（可检查、可复现，别写「做好一点」）
- 涉及 demo 的：本地 `npm test` 必须通过

## 截止
YYYY-MM-DD

## 备注 / 参考资料
（链接、截图、已有文档路径）
```

### 标签（提 issue 时选）

| 标签 | 用途 |
|---|---|
| `feature` | 新功能 / 新内容 |
| `bug` | 缺陷 |
| `docs` | 文档、报告、调研材料 |
| `question` | 需要讨论 / 待确认 |
| `good first issue` | 适合新人上手的小任务 |

优先级 `P0`（最急）~ `P3`，`P0` 只给阻塞全队的事。也可用 `--start-date` / `--end-date` 标起止时间。

---

## 三、代码怎么进 main

1. **开工先拉**：`git pull origin main`
2. **建分支**：`git switch -c feature/名字-功能名`（例 `feature/lin-沉浸式阅读优化`）；修 bug 用 `fix/名字-问题`
3. **小步提交**：commit 写清「干了什么」，别用 `update` / `123`
4. **推分支**：`git push -u origin feature/名字-功能名`
5. **发 PR**：CNB 网页 `feature/xxx → main`，正文写 `关联 #<issue号>` 自动关联任务卡
6. **等 CI**：PR 自动跑 `npm test`（数据体检 + 36 局端到端走查），**绿灯才能合并，红了先修**
7. **合并**：队长或有权限的人合并；合并后 main 会再跑一遍回归测试

> ⚠️ 目前 `main` **未开启保护分支规则**，「不直接 push main」靠自觉。建议队长开工前开启（见第七节）。

---

## 四、CI 门禁跑的是什么

`.cnb.yml` 里 PR 与 push 都执行：

```
cd rensheng-demo && npm install && npm test
```

`npm test` = `pipeline/ci-test.mjs`，依次：

1. `validate.js`：51 个事件结构、正文长度、真实原帖链接、答主名、分支线、结局合法性
2. `e2e.js`：3 主题各 12 局 = 36 局，走满 5 次抉择，验证结算证据链、素材库统计、首页、运行时零生成
3. 任一失败 → 非零退出码 → PR 变红

本地随时自查：`cd rensheng-demo && npm test`。

---

## 五、Demo 怎么跑（不需要密钥）

```bash
git clone https://cnb.cool/buchiyali/szu-heikesong.git
cd szu-heikesong/rensheng-demo
npm install
npm start          # http://localhost:8787
```

- **不需要 `.env`、不需要任何 API key**：故事内容已离线入库，运行时零生成
- 启动日志 `LLM: Mock 模式（未配置 key）` 是正常现象
- Windows 可双击 `start.cmd`
- 详见《人生岔路口_组员运行指南.md》

---

## 六、别踩的坑

| 坑 | 正确做法 |
|---|---|
| 去 `frontend/` / `backend/` 装依赖 | 这两个目录目前是空的，工程在 `rensheng-demo/` |
| 以为要「找队长要 `.env`」才能跑 | 不需要；`.env` 只在重新抓取知乎素材时才用 |
| 直接 push main | 走 PR，CI 绿灯再合并 |
| `.env` / 密钥 / 大文件进 git | 一律不进；素材走网盘 |
| 中文路径下装 npm 依赖 | clone 到纯英文路径 |

---

## 七、当前协作状态（2026-11-15）

| 项 | 状态 |
|---|---|
| 仓库可见性 | **Public**（谁都能看） |
| Issue 功能 | ✅ 可用，当前 0 个 |
| 有效成员 | ⚠️ **仅 Owner 1 人**，组员尚未加入 → 待队长加人 |
| PR 合并设置 | ✅ merge / squash / rebase 均可 |
| PR + CI 门禁 | ✅ 已就绪，`npm test` 真跑、失败挡合并 |
| main 保护分支 | ⚠️ **未开启** → 技术上可直接 push 绕过门禁 |
| 基础标签 | ✅ 已建 5 个 |
| fork 仓库 PR 自动触发 CI | ❌ 默认关闭 → 若走 fork 模式需另开 |
| 线上部署 | ⏳ 未上线（需 `EDGEONE_API_TOKEN` + CloudBase 云托管） |

**开工前队长要拍板的两件事**：

1. 把组员的 **CNB 用户名**加为仓库成员（Developer）—— 不加，组员只能看、接不了指派、也推不了分支。
2. 是否开启 **main 保护分支规则**（建议：必须通过 PR 合并 + 要求状态检查通过 + 禁止直接 push）。开了之后 CI 门禁才真正强制生效。
