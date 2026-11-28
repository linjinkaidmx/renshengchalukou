import { StrictMode, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { V2LandingPage } from "./LandingPage";

const quickStartFromTablesMock = vi.fn();

vi.mock("../components/StoryAccountPanel", () => ({
  StoryAccountPanel: ({ children }: { children?: ReactNode }) => <>{children}</>,
}));

vi.mock("../store", () => ({
  useV2Store: () => ({
    quickStartFromTables: quickStartFromTablesMock,
    busy: false,
    error: null,
    progress: null,
  }),
}));

describe("V2LandingPage minigame switch", () => {
  it("starts exactly one guide turn when entering directly from the illustrated cover", async () => {
    const fetchMock = vi.fn(() => new Promise<Response>(() => {}));
    vi.stubGlobal("fetch", fetchMock);
    render(<StrictMode><MemoryRouter><V2LandingPage openGuide /></MemoryRouter></StrictMode>);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(fetchMock).toHaveBeenCalledWith("/api/v2/guide/chat", expect.objectContaining({ method: "POST" }));
    expect(screen.getByRole("button", { name: "返回首页" })).toBeInTheDocument();
  });
  beforeEach(() => {
    window.localStorage.clear();
    quickStartFromTablesMock.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it("defaults minigames to enabled, toggles off cleanly, and persists preference", () => {
    const firstRender = render(
      <MemoryRouter>
        <V2LandingPage />
      </MemoryRouter>,
    );

    const toggle = screen.getByRole("switch", { name: "开启或关闭过场小游戏" });
    expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(toggle).toHaveTextContent("已开启 · 关键抉择触发挑战");

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(toggle).toHaveTextContent("已关闭 · 纯文字沉浸阅读");
    expect(window.localStorage.getItem("lks-v2-enable-minigames")).toBe("false");

    firstRender.unmount();

    render(
      <MemoryRouter>
        <V2LandingPage />
      </MemoryRouter>,
    );
    const reloadedToggle = screen.getByRole("switch", { name: "开启或关闭过场小游戏" });
    expect(reloadedToggle).toHaveAttribute("aria-checked", "false");
    expect(reloadedToggle).toHaveTextContent("已关闭 · 纯文字沉浸阅读");

    fireEvent.click(reloadedToggle);
    expect(reloadedToggle).toHaveAttribute("aria-checked", "true");
    expect(window.localStorage.getItem("lks-v2-enable-minigames")).toBe("true");
  });

  it("forwards enableMinigames=false to quickStartFromTables when starting story", async () => {
    quickStartFromTablesMock.mockResolvedValueOnce("run-disabled");
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        reply: "准备好了",
        ready: true,
        need_confirm: false,
        missing_fields: [],
        tables: {
          schema_version: "story-weaver.intent.v2",
          user_facts: { story_wish: "转行", tone: "真实", time_budget: { tier: "short", minutes: 5, decisions: 3 }, vibe: "", avoid: [], mentioned: {} },
          derived: { genre: "career", story_engine: "realistic", element_blacklist: [], retrieval_queries: [], tone_directives: "", branch_budget: 3 },
          locks: { immutable: {}, anchored: {}, evolvable: [] },
          causality_ledger: [],
        },
        ask_user: null,
        meta: { sources: {}, evidence: {} },
        narrative_gap: null,
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <V2LandingPage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("switch", { name: "开启或关闭过场小游戏" }));
    fireEvent.click(screen.getByRole("button", { name: /开启另一段人生/ }));

    await waitFor(() => {
      expect(quickStartFromTablesMock).toHaveBeenCalledOnce();
    });
    expect(quickStartFromTablesMock.mock.calls[0][2]).toBe(false);
  });

  it("renders themed guide Q&A flow, lets user answer and return to landing", async () => {
    quickStartFromTablesMock.mockResolvedValueOnce("run-qa");
    const baseTables = {
      schema_version: "story-weaver.intent.v2",
      user_facts: {
        story_wish: "",
        tone: "",
        time_budget: { tier: "", minutes: null, decisions: null },
        vibe: "",
        avoid: [],
        mentioned: {},
      },
      derived: {
        genre: "",
        story_engine: "",
        element_blacklist: [],
        retrieval_queries: [],
        tone_directives: "",
        branch_budget: null,
      },
      locks: { immutable: {}, anchored: {}, evolvable: [] },
      causality_ledger: [],
    };
    const askReply = {
      reply: "告诉我你偏好的故事方向，我们从这里出发。",
      ready: false,
      need_confirm: false,
      missing_fields: ["story_wish"],
      tables: baseTables,
      ask_user: {
        requestId: "req-q1",
        questions: [
          {
            header: "故事方向",
            question: "你想体验哪一段人生故事？",
            description: "选一个最吸引你的方向。",
            targetField: "story_wish",
            options: [
              { label: "职场逆袭", description: "从零开始的现实突围" },
              { label: "雨夜悬疑", description: "步步紧逼的真相追寻" },
            ],
          },
        ],
      },
      meta: { sources: {}, evidence: {} },
      narrative_gap: null,
    };
    const readyReply = {
      reply: "已经清楚了，马上为你启程。",
      ready: true,
      need_confirm: false,
      missing_fields: [],
      tables: {
        ...baseTables,
        user_facts: {
          ...baseTables.user_facts,
          story_wish: "职场逆袭",
          tone: "克制真实",
          time_budget: { tier: "short", minutes: 5, decisions: 3 },
        },
        derived: { ...baseTables.derived, genre: "career", story_engine: "realistic", branch_budget: 3 },
      },
      ask_user: null,
      meta: { sources: { story_wish: "user" }, evidence: {} },
      narrative_gap: null,
    };
    const makeResponse = (body: unknown) => ({
      ok: true,
      status: 200,
      json: async () => body,
    });
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(makeResponse(askReply))
      .mockResolvedValueOnce(makeResponse(askReply))
      .mockResolvedValueOnce(makeResponse(readyReply));
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <V2LandingPage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /开启另一段人生/ }));

    expect(await screen.findByText("岔路问答")).toBeInTheDocument();
    expect(screen.getByText("你想体验哪一段人生故事？")).toBeInTheDocument();
    expect(screen.getByLabelText("向导进度")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "返回首页" }));
    expect(screen.getByRole("button", { name: /开启另一段人生/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /开启另一段人生/ }));
    expect(await screen.findByText("你想体验哪一段人生故事？")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /职场逆袭/ }));
    fireEvent.click(screen.getByRole("button", { name: /确定/ }));

    await waitFor(() => {
      expect(quickStartFromTablesMock).toHaveBeenCalledOnce();
    });
    expect(screen.getByText(/你的回答：/)).toBeInTheDocument();
  });

  it("displays protagonist_gender in confirm table and offers 男主/女主/都行 when editing", async () => {
    const confirmReply = {
      reply: "三张表都齐了，跟你核对一下。",
      ready: false,
      need_confirm: true,
      missing_fields: [],
      tables: {
        schema_version: "story-weaver.intent.v2",
        user_facts: {
          story_wish: "职场浮沉",
          tone: "写实",
          time_budget: { tier: "standard", minutes: 20, decisions: 6 },
          protagonist_gender: "female",
          vibe: "",
          avoid: [],
          mentioned: {},
        },
        derived: {
          genre: "现实向",
          story_engine: "在高压职场上保住核心项目并决定去留",
          element_blacklist: ["超自然"],
          retrieval_queries: ["职场转型"],
          tone_directives: "写实",
          branch_budget: 6,
        },
        locks: {
          immutable: { narrative_person: "second_person", factual_source: "real_zhihu_only", material_gate: true, user_avoid: [] },
          anchored: { gender: "女", genre: "现实向", era_place: "当代", protagonist_snapshot: {}, opening_fact: "职场浮沉" },
          evolvable: ["age", "identity"],
        },
        causality_ledger: [],
      },
      ask_user: null,
      meta: {
        sources: { story_wish: "user", tone: "user", time_budget: "user", protagonist_gender: "user" },
        evidence: {},
      },
      narrative_gap: null,
    };
    const fetchMock = vi.fn().mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => confirmReply,
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <V2LandingPage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /开启另一段人生/ }));

    expect(await screen.findByText("故事设定确认表")).toBeInTheDocument();
    const genderHeading = screen.getByText("主角性别");
    const genderRow = genderHeading.closest("tr");
    expect(genderRow).not.toBeNull();
    expect(genderRow).toHaveTextContent("女主");

    const editBtn = genderRow!.querySelector("button.lg-edit") as HTMLButtonElement;
    fireEvent.click(editBtn);

    expect(await screen.findByText("这一段人生里，你想以什么身份代入？")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /男主/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /女主/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /都行/ })).toBeInTheDocument();
  });

  it("supports number key + Enter shortcut in AskCard and expands collapsed answered pill", async () => {
    const baseTables = {
      schema_version: "story-weaver.intent.v2",
      user_facts: {
        story_wish: "",
        tone: "",
        time_budget: { tier: "", minutes: null, decisions: null },
        protagonist_gender: "",
        vibe: "",
        avoid: [],
        mentioned: {},
      },
      derived: {
        genre: "",
        story_engine: "",
        element_blacklist: [],
        retrieval_queries: [],
        tone_directives: "",
        branch_budget: null,
      },
      locks: { immutable: {}, anchored: {}, evolvable: [] },
      causality_ledger: [],
    };
    const q1Reply = {
      reply: "先选个方向。",
      ready: false,
      need_confirm: false,
      missing_fields: ["story_wish"],
      tables: baseTables,
      ask_user: {
        requestId: "req-k1",
        questions: [
          {
            header: "故事方向",
            question: "你想体验哪一段人生故事？",
            description: "选一个最吸引你的方向。",
            targetField: "story_wish",
            options: [
              { label: "职场逆袭", description: "从零开始的现实突围" },
              { label: "雨夜悬疑", description: "步步紧逼的真相追寻" },
            ],
          },
        ],
      },
      meta: { sources: {}, evidence: {} },
      narrative_gap: null,
    };
    const q2Reply = {
      ...q1Reply,
      reply: "好，接下来选一下氛围。",
      missing_fields: ["tone"],
      ask_user: {
        requestId: "req-k2",
        questions: [
          {
            header: "故事氛围",
            question: "希望整体是什么调性？",
            description: "决定叙事风格。",
            targetField: "tone",
            options: [
              { label: "克制真实", description: "贴近日常细节" },
            ],
          },
        ],
      },
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => q1Reply })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => q2Reply });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <V2LandingPage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /开启另一段人生/ }));
    expect(await screen.findByText("你想体验哪一段人生故事？")).toBeInTheDocument();

    // 按数字键 1 选中「职场逆袭」，再按 Enter 直接提交
    fireEvent.keyDown(window, { key: "1" });
    expect(screen.getByRole("button", { name: /职场逆袭/ })).toHaveAttribute("aria-pressed", "true");
    fireEvent.keyDown(window, { key: "Enter" });

    // 第二问出现后，第一问折叠为胶囊（原题默认收起），点击「原题」可展开查看
    expect(await screen.findByText("希望整体是什么调性？")).toBeInTheDocument();
    expect(screen.getByText(/你的回答：/)).toBeInTheDocument();
    expect(screen.queryByText("你想体验哪一段人生故事？")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /原题/ }));
    expect(screen.getByText("你想体验哪一段人生故事？")).toBeInTheDocument();
  });

  it("renders writing_style question without custom input, puts 默认 last, and displays it in confirm table", async () => {
    const styleAskReply = {
      reply: "最后选个文风吧。",
      ready: false,
      need_confirm: false,
      missing_fields: ["writing_style"],
      tables: {
        schema_version: "story-weaver.intent.v2",
        user_facts: {
          story_wish: "校园恋爱",
          tone: "欢喜冤家",
          time_budget: { tier: "standard", minutes: 20, decisions: 6 },
          protagonist_gender: "female",
          writing_style: "",
          vibe: "",
          avoid: [],
          mentioned: {},
        },
        derived: {
          genre: "romance",
          story_engine: "欢喜冤家校园日常",
          element_blacklist: [],
          retrieval_queries: ["欢喜冤家"],
          tone_directives: "欢喜冤家",
          branch_budget: 6,
        },
        locks: { immutable: {}, anchored: { gender: "女", genre: "romance", era_place: "当代" }, evolvable: [] },
        causality_ledger: [],
      },
      ask_user: {
        requestId: "req-style",
        questions: [
          {
            header: "小说文风",
            question: "希望故事读起来是什么文风？",
            description: "选「默认」则按主题匹配。",
            targetField: "writing_style",
            allowCustom: false,
            options: [
              { label: "古风", description: "古典雅致语感" },
              { label: "网文", description: "强节奏与密集钩子" },
              { label: "现代", description: "都市白描口语" },
              { label: "日轻", description: "高密对白与吐槽" },
              { label: "默认", description: "按所选主题自动匹配原定文风" },
            ],
          },
        ],
      },
      meta: { sources: {}, evidence: {} },
      narrative_gap: null,
    };
    const confirmReply = {
      ...styleAskReply,
      reply: "三张表都齐了，跟你核对一下。",
      need_confirm: true,
      missing_fields: [],
      ask_user: null,
      tables: {
        ...styleAskReply.tables,
        user_facts: { ...styleAskReply.tables.user_facts, writing_style: "light_novel" },
      },
      meta: { sources: { writing_style: "user" }, evidence: {} },
    };

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => styleAskReply })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => confirmReply });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <MemoryRouter>
        <V2LandingPage />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: /开启另一段人生/ }));
    expect(await screen.findByText("希望故事读起来是什么文风？")).toBeInTheDocument();

    // 不渲染自定义选项，且按 0 不会打开自定义输入框
    expect(screen.queryByRole("button", { name: /自定义/ })).toBeNull();
    fireEvent.keyDown(window, { key: "0" });
    expect(screen.queryByPlaceholderText(/例如：修仙爽文/)).toBeNull();

    const optLabels = Array.from(document.querySelectorAll(".lg-opt .lbl span:last-child")).map(
      (el) => el.textContent,
    );
    expect(optLabels).toEqual(["古风", "网文", "现代", "日轻", "默认"]);

    fireEvent.click(screen.getByRole("button", { name: /日轻/ }));
    fireEvent.click(screen.getByRole("button", { name: /确定/ }));

    expect(await screen.findByText("故事设定确认表")).toBeInTheDocument();
    const styleRow = screen.getByText("小说文风").closest("tr");
    expect(styleRow).not.toBeNull();
    expect(styleRow).toHaveTextContent("日轻");

    fireEvent.click(styleRow!.querySelector("button.lg-edit") as HTMLButtonElement);
    expect(await screen.findByText("希望故事读起来是什么文风？")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /自定义/ })).toBeNull();
  });
});
