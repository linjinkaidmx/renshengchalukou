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

## 6. 三处接入点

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

// 3) StoryPage.tsx —— 业务接入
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

## 7. 数据流（用户点选一次抉择）

1. 用户点击 `story-choice` → `selectChoice(choiceId)` 被触发，`busy = true`。
2. `ask(request)` 创建 Promise，`pendingRef` 存下 `resolve`，`current` 更新。
3. React 重渲染 → `App.tsx` 的 `AskUserHostRoot` 把 `current` 传给 `AskUserHost` → 弹出 `AskUserDialog`。
4. `QuestionCard` 渲染选项（单选/多选）与 Other 输入框；未答完时「确认」禁用。
5. 用户点「确认」→ `answer(answers)` → `resolve(response)` → `ask()` 的 await 返回 → 若非跳过则调用 `choose()` 推进故事；用户点「跳过」→ `dismiss()` → `dismissed: true` → 直接返回。
6. `finally` 中 `busy = false`，界面恢复。

## 8. 关键设计取舍

- **纯前端增量**：不改 FastAPI / Python Skill；Ask User 是交互层能力，任何需要向用户确认的场景都能复用。
- **全局单例弹层**：一次只 answering 一个问题，避免多个弹层叠加；`requestId` 用于日志与答案关联。
- **显式 dismissed**：用户取消与"确认"是不同语义，调用方必须处理。
- **设计变量复用**：`ask.css` 使用 `global.css` 的变量体系，与现有 `panel / btn / tag-chip` 视觉一致；样式由 `main.tsx` 中 `import "./styles/ask.css"` 引入。
- **项目规范**：遵循 README 的 Git 约定，在 `feature/ask-user-tool` 分支开发，通过 PR #20 合并，未直接提交 main。

## 9. 扩展指南

在任何 React 组件中（须位于 `AskUserProvider` 内）：

```tsx
import { useAskUser } from "../features/ask/useAskUser";

const { ask } = useAskUser();
const res = await ask({
  requestId: "tone-check",
  questions: [
    {
      question: "这次故事想要什么基调？",
      header: "故事基调",
      options: [
        { label: "现实向", description: "贴合原事件，克制抒情" },
        { label: "寓言向", description: "保留骨架，强化象征" },
      ],
    },
    {
      question: "需要保留哪些要素？",
      header: "保留要素",
      multiSelect: true,
      options: [
        { label: "人物", description: "保留真实人物与身份" },
        { label: "时间", description: "保留发生年代" },
      ],
    },
  ],
});
if (res.dismissed) return; // 用户跳过
// res.answers["这次故事想要什么基调？"] === "现实向"
```

新增问题只需构造 `AskUserRequest`，不需要改 Provider 或 UI。若需要不同外观，扩展 `ask.css` 的 `ask-*` 类名即可。

## 10. 验证记录

- `tsc + vite build`：通过
- `oxlint`：0 警告 0 错误
- `vitest`：10 个单元测试通过
- CNB PR #20 CI（`pr-test-gate`）：success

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
| 修改 | `frontend/src/pages/StoryPage.tsx` |
| 文档 | `docs/Ask_User_工具_实现架构.md` |
| 图片 | `docs/diagrams/ask-user-layered.svg` |
| 图片 | `docs/diagrams/ask-user-sequence.svg` |
