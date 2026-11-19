# Ask User 工具 · 实现架构

> 所属项目：「知一 · 人生岔路口」/ Story Weaver
> 合入位置：`frontend/src/`（PR #20，squash commit `598cec7`）
> 适用范围：前端 React 应用；后端 FastAPI 与 Python Skill 未改动

## 1. 背景与目标

Story Weaver 是一个交互式叙事应用：用户输入人生意图，Agent 编织成分支故事树，用户在每个节点做抉择。此前 `choose()` 在用户点选后直接推进，Agent 实际是"替用户走完了岔路口"。

Ask User 工具把这一步改成 **Agent 反向提问**：在关键决策点弹出结构化问题卡片，让用户确认或补充意图，拿到答复后再继续编织。协议对齐 Anthropic Claude Code 的 `AskUserQuestion`。

## 2. 总览

### 2.1 分层架构

![Ask User 分层架构](diagrams/ask-user-layered.svg)

### 2.2 一次提问的运行时序

![Ask User 运行时序](diagrams/ask-user-sequence.svg)

## 3. 分层职责

| 层 | 文件 | 职责 |
| --- | --- | --- |
| 接入层 | `app/AppProviders.tsx` | 挂载 `AskUserProvider`，使全局可用 |
| 接入层 | `app/App.tsx` | 挂载 `AskUserHostRoot`，把 `current` 渲染为全局弹层 |
| 接入层 | `pages/IntentWizardPage.tsx` | 首次进入第 1 题时 `await ask()`，AI 收集信息前先问收集方式与主题范围 |
| 接入层 | `pages/IntentReviewPage.tsx` | 在 `generate()` 里 `await ask()`，生成开场前确认基调与限定 |
| 接入层 | `pages/StoryPage.tsx` | 在 `selectChoice()` 里 `await ask()`，抉择前反问用户 |
| 能力接口层 | `features/ask/useAskUser.ts` | 薄封装 Context，暴露 `current / ask / answer / dismiss`，未包 Provider 时抛错 |
| 状态内核层 | `features/ask/askUser.provider.tsx` | 持有 `current` 与 `pendingRef`，`ask()` 创建并挂起 Promise |
| 视图层 | `components/AskUserQuestion.tsx` | `AskUserHost → AskUserDialog → QuestionCard` 三层组件 |
| 视图层 | `styles/ask.css` | 复用 `--blue / --surface / --line / --muted / --shadow` 等既有变量 |
| 协议层 | `features/ask/askUser.types.ts` | 全层共享的纯类型定义 |

设计原则：状态内核不依赖任何 UI，视图层不含业务判断，业务层只面向 `ask()` 编程。

## 4. 核心机制：用 Promise 把 Agent 流程挂起

整个工具最关键的设计是 `ask()` 返回一个**不立即兑现**的 Promise。调用方 `await ask(...)` 后，流程自然停在原地；用户提交或跳过时，`answer()` / `dismiss()` 才调用保存好的 `resolve`，流程带着 `AskUserResponse` 继续。

```ts
// features/ask/askUser.provider.tsx（核心片段）
const [current, setCurrent] = useState<AskUserRequest | null>(null);
const pendingRef = useRef<PendingAsk | null>(null);

const ask = (request: AskUserRequest) =>
  new Promise<AskUserResponse>((resolve) => {
    pendingRef.current = { request, resolve }; // 存下 resolver
    setCurrent(request);                       // 触发弹层渲染
  });

const answer = (answers, response?) => {
  const pending = pendingRef.current;
  if (!pending || !current) return;
  pending.resolve({ requestId: current.requestId, answers, response, dismissed: false });
  pendingRef.current = null;
  setCurrent(null);
};
```

好处：调用方无需回调或状态机，`await` 之后拿到的就是用户答案；`dismissed` 显式返回，不会被静默吞掉。

## 5. 协议类型

```ts
interface AskQuestion {
  question: string;          // 完整问句，直接展示
  header: string;             // 短标签 chip，建议 ≤ 12 字
  options: AskOption[];       // 2-4 个选项：{ label, description }
  multiSelect?: boolean;      // 是否多选
}
interface AskUserRequest {
  requestId: string;          // 本次请求唯一 id
  questions: AskQuestion[];   // 一次可问 1-4 个问题
}
interface AskUserResponse {
  requestId: string;
  answers: Record<string, string | string[]>;  // key 为 question 原文
  response?: string;          // 整体自由文本
  dismissed: boolean;         // 用户是否跳过
}
```

约定：`label` 供快速扫读，`description` 承载真正的权衡说明；UI 永远保留一个 Other 自由文本输入框；`answers` 以问题原文为 key，与官方协议一致。

## 6. 基础设施与业务接入点

```tsx
// 1) AppProviders.tsx
<StoryProvider>
  <AskUserProvider>{children}</AskUserProvider>
</StoryProvider>

// 2) App.tsx
function AskUserHostRoot() {
  const { current, answer, dismiss } = useAskUser();
  return <AskUserHost request={current} onAnswer={answer} onDismiss={dismiss} />;
}
// 在 App 根节点渲染 <AskUserHostRoot />

// 3) IntentWizardPage.tsx —— 收集信息前主动确认（首次进入第 1 题）
// useEffect 中用 introAskedRef + sessionStorage 防 StrictMode 双触发与重复提问
const resp = await ask({
  requestId: "intent-intro",
  questions: [
    {
      question: "开始收集意图前，你想怎么进行？",
      header: "收集方式",
      options: [
        { label: "按引导题开始", description: "用下面四题快速收集，不需要额外补充" },
        { label: "我有背景想补充", description: "在下方输入你此刻的想法，AI 会记下来" },
      ],
    },
    {
      question: "主题范围要怎么定？",
      header: "主题范围",
      options: [
        { label: "自己挑主题", description: "由你在第一题选择 1—2 个主题" },
        { label: "完全随机", description: "把主题交给未知，直接进入随机开局" },
      ],
    },
  ],
});
// Other 自由文本会成为 answers 里的值，非预设 label 即用户补充的背景 → 显示在向导顶部
// "完全随机" / "自己挑主题" → 直接写入 wizard.random，预置第一步

// 4) IntentReviewPage.tsx —— 生成前主动确认
const resp = await ask({
  requestId: `pregen-${runId}`,
  questions: [
    {
      question: toneQuestion,                 // "生成前，想给这个故事定什么基调？"
      header: "故事基调",
      options: [
        { label: "贴合原事件", description: "按已选类型与素材原貌推进" },
        { label: "强化成长线", description: "优先呈现尝试、调整与蜕变" },
        { label: "突出逆风翻盘", description: "优先呈现挫折后的转机" },
      ],
    },
    {
      question: constraintQuestion,           // "人物与事件限定要如何处理？"
      header: "限定处理",
      options: [
        { label: "严格保留限定", description: "按当前人物与事件限定筛选路线" },
        { label: "返回调整意图", description: "先回去改主题、人物或事件限定" },
      ],
    },
  ],
});
if (resp.dismissed) return;
if (resp.answers[constraintQuestion] === "返回调整意图") { edit(); return; }
// 基调映射为软偏好 genre：growth / comeback，保留用户原有类型后并入
const toneGenre = tone === "强化成长线" ? "growth" : tone === "突出逆风翻盘" ? "comeback" : null;
if (toneGenre && !intent.genre_tags.includes(toneGenre)) {
  await updateIntent(runId, { ...intent, genre_tags: [...intent.genre_tags, toneGenre] });
}
const openings = await adapter.searchOpenings(effectiveIntent);

// 5) StoryPage.tsx —— 抉择前确认
const resp = await ask({
  requestId: `choice-${runId}-${node.node_id}`,
  questions: [{
    question: `你选择了「${picked.label}」，确认要沿着这条路继续吗？`,
    header: "确认抉择",
    options: [
      { label: "确认走这条路", description: picked.hint || "按所选方向推进故事" },
      { label: "再想想", description: "回到选项，重新考虑" },
    ],
  }],
});
if (resp.dismissed || resp.answers[question] === "再想想") return;
const updatedRun = await choose(runId, node.node_id, choiceId);
```

## 7. 数据流

两个业务接入点共用同一条运行时链路：

1. 业务代码 `await ask(request)` → Provider 创建 Promise，`pendingRef` 存下 `resolve`，`current` 更新。
2. React 重渲染 → `App.tsx` 的 `AskUserHostRoot` 把 `current` 传给 `AskUserHost` → 弹出 `AskUserDialog`。
3. `QuestionCard` 渲染选项（单选/多选）与 Other 输入框；未答完时「确认」禁用。
4. 用户点「确认」→ `answer(answers)` → `resolve(response)` → `await` 返回；点「跳过」→ `dismiss()` → `dismissed: true` → 调用方直接返回。

**信息收集前确认（IntentWizardPage）**：首次进入 `/guide/1` → 问收集方式与主题范围 → 跳过则按默认四题走；自由文本作为背景展示在向导顶部；「完全随机」预置 `random=true`，直接进入随机开局。

**生成前确认（IntentReviewPage）**：点「生成故事开场」→ 问基调与限定 → 跳过则取消；选「返回调整意图」跳回向导；否则把基调并入 `genre_tags`（软偏好）→ `searchOpenings()` → 候选 opening → `/opening/:runId`。

**抉择前确认（StoryPage）**：点岔路选项 → 问是否确认这条路 → 跳过/「再想想」则中止 → 否则 `choose()` 推进故事。

## 8. 关键设计取舍

- **纯前端增量**：不改 FastAPI / Python Skill；Ask User 是交互层能力，任何需要向用户确认的场景都能复用。
- **全局单例弹层**：一次只 answering 一个问题，避免多个弹层叠加；`requestId` 用于日志与答案关联。
- **显式 dismissed**：用户取消与"确认"是不同语义，调用方必须处理。
- **设计变量复用**：`ask.css` 使用 `global.css` 的变量体系，与现有 `panel / btn / tag-chip` 视觉一致；样式由 `main.tsx` 中 `import "./styles/ask.css"` 引入。
- **答案落到既有字段**：生成前的基调回答映射为 `genre_tags` 软偏好（`growth` / `comeback`），不新增协议字段、不改后端；限定处理的回答直接决定继续生成还是返回向导。
- **项目规范**：遵循 README 的 Git 约定，工具本体在 `feature/ask-user-tool`（PR #20）合并，架构文档在 `docs/ask-user-architecture`（PR #21）合并，未直接提交 main。

## 9. 扩展指南

在任何 React 组件中（须位于 `AskUserProvider` 内）：

```tsx
import { useAskUser } from "../features/ask/useAskUser";

const { ask } = useAskUser();
const res = await ask({
  requestId: "ending-check",
  questions: [
    {
      question: "结局想要什么收束方式？",
      header: "结局风格",
      options: [
        { label: "留白", description: "停在抉择后的余韵，不交代结果" },
        { label: "回望", description: "回看整段路，点明这次选择的意义" },
      ],
    },
    {
      question: "结尾想带哪些信息？",
      header: "结尾信息",
      multiSelect: true,
      options: [
        { label: "人物近况", description: "交代相关人物后来如何" },
        { label: "抉择代价", description: "点明这次选择放弃了什么" },
      ],
    },
  ],
});
if (res.dismissed) return; // 用户跳过
// res.answers["结局想要什么收束方式？"] === "留白"
```

新增问题只需构造 `AskUserRequest`，不需要改 Provider 或 UI。若需要不同外观，扩展 `ask.css` 的 `ask-*` 类名即可。

## 10. 验证记录

- `tsc + vite build`：通过
- `oxlint`：0 警告 0 错误
- `vitest`：10 个单元测试通过
- CNB PR #20（工具本体）与 PR #21（架构文档）CI（`pr-test-gate`）：success

## 11. 文件清单

| 类型 | 路径 |
| --- | --- |
| 新增 | `frontend/src/features/ask/askUser.types.ts` |
| 新增 | `frontend/src/features/ask/askUser.context.ts` |
| 新增 | `frontend/src/features/ask/askUser.provider.tsx` |
| 新增 | `frontend/src/features/ask/useAskUser.ts` |
| 新增 | `frontend/src/components/AskUserQuestion.tsx` |
| 新增 | `frontend/src/styles/ask.css` |
| 修改 | `frontend/src/app/AppProviders.tsx` |
| 修改 | `frontend/src/app/App.tsx` |
| 修改 | `frontend/src/main.tsx` |
| 修改 | `frontend/src/pages/IntentWizardPage.tsx` |
| 修改 | `frontend/src/pages/IntentReviewPage.tsx` |
| 修改 | `frontend/src/pages/StoryPage.tsx` |
| 文档 | `docs/Ask_User_工具_实现架构.md` |
| 图片 | `docs/diagrams/ask-user-layered.svg` |
| 图片 | `docs/diagrams/ask-user-sequence.svg` |
