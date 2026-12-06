// 新内核 v2 前端契约测试：守住类型接入点与 API 路径。

import { describe, expect, it, vi } from "vitest";
import { v2Api } from "./api";

describe("v2 API 接入", () => {
  it("重新确认账号时先等旧身份请求结束，再获取当前账号", async () => {
    let resolveOld!: (value: { ok: boolean; json: () => Promise<unknown> }) => void;
    const oldResponse = new Promise<{ ok: boolean; json: () => Promise<unknown> }>((resolve) => { resolveOld = resolve; });
    const account = (nickname: string) => ({
      authenticated: true, auth_mode: "zhihu", mock_login_available: false,
      zhihu_oauth_available: true, user: { id: nickname, nickname, auth_source: "zhihu" },
    });
    const fetchMock = vi.fn()
      .mockReturnValueOnce(oldResponse)
      .mockResolvedValueOnce({ ok: true, json: async () => account("账号乙") });
    vi.stubGlobal("fetch", fetchMock);
    try {
      const old = v2Api.authMe();
      const fresh = v2Api.authMeFresh();
      expect(fetchMock).toHaveBeenCalledTimes(1);
      resolveOld({ ok: true, json: async () => account("账号甲") });
      expect((await old).user?.nickname).toBe("账号甲");
      expect((await fresh).user?.nickname).toBe("账号乙");
      expect(fetchMock).toHaveBeenCalledTimes(2);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("listGenres 从 /genres 读取可选题材规范", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ genres: [{ genre_id: "horror", label: "恐怖·惊悚", tone_hint: "恐怖" }] }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const res = await v2Api.listGenres();
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v2/genres");
    expect(res.genres[0].genre_id).toBe("horror");
    vi.unstubAllGlobals();
  });

  it("choose 带 choice_id 送到正确节点路径", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ node: { node_id: "n2" }, status: "running", completed: false, ending: null }),
    });
    vi.stubGlobal("fetch", fetchMock);
    await v2Api.choose("run-1", "n1", "c1");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/stories/run-1/nodes/n1/choose");
    expect(JSON.parse(String(init.body)).choice_id).toBe("c1");
    vi.unstubAllGlobals();
  });

  it("非 2xx 抛出后端 detail 作为错误", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 404,
      json: async () => ({ detail: "RUN_NOT_FOUND: x" }),
    });
    vi.stubGlobal("fetch", fetchMock);
    await expect(v2Api.getNode("x", "y")).rejects.toThrow("RUN_NOT_FOUND");
    vi.unstubAllGlobals();
  });

  it("prepareOpenings 与 confirmOpeningStream 正确解析 3 个开头与 SSE 进度", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          run: { run_id: "run-1", status: "selecting_opening" },
          candidates: [
            { opening_id: "o1", title: "开头1" },
            { opening_id: "o2", title: "开头2" },
            { opening_id: "o3", title: "开头3" },
          ],
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        body: new ReadableStream({
          start(controller) {
            const encoder = new TextEncoder();
            controller.enqueue(
              encoder.encode(
                'event: progress\ndata: {"stage":"base_post_locked","progress":20,"message":"已锁定定基文"}\n\n',
              ),
            );
            controller.enqueue(
              encoder.encode(
                'event: done\ndata: {"progress":100,"run":{"run_id":"run-1","status":"running"},"root":{"node_id":"n0"},"blueprint":null}\n\n',
              ),
            );
            controller.close();
          },
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const prep = await v2Api.prepareOpenings("run-1");
    expect(prep.candidates).toHaveLength(3);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v2/stories/run-1/openings");

    const seenStages: string[] = [];
    const done = await v2Api.confirmOpeningStream("run-1", "o2", (ev) => {
      seenStages.push(ev.stage);
    });
    expect(fetchMock.mock.calls[1][0]).toBe("/api/v2/stories/run-1/openings/o2/confirm/stream");
    expect(seenStages).toEqual(["base_post_locked"]);
    expect(done.root.node_id).toBe("n0");
    vi.unstubAllGlobals();
  });

  it("getBlueprint 与 checkContinuity 走正确端点", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ blueprint: { selected_opening_id: "o1" } }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ report: { passed: true }, choices: [] }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const bp = await v2Api.getBlueprint("run-1");
    expect(bp.blueprint?.selected_opening_id).toBe("o1");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v2/stories/run-1/blueprint");

    const chk = await v2Api.checkContinuity({ context: {}, choices: [], repair: true });
    expect(chk.report.passed).toBe(true);
    expect(fetchMock.mock.calls[1][0]).toBe("/api/v2/continuity/check");
    vi.unstubAllGlobals();
  });

  it("guideChat 与 chooseCustom 发送正确负载到对应 /api/v2 端点", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          reply: "想体验哪类方向？",
          ready: false,
          need_confirm: false,
          missing_fields: ["story_wish"],
          ask_user: null,
          schema_version: "story-weaver.intent.v2",
          tables: {},
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          node: { node_id: "n2", is_custom_choice: true },
          status: "running",
          completed: false,
          ending: null,
          prefetched_hit: false,
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const chatRes = await v2Api.guideChat([{ role: "user", content: "想写裸辞创业" }]);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v2/guide/chat");
    expect(chatRes.reply).toBe("想体验哪类方向？");

    const customRes = await v2Api.chooseCustom("run-1", "n1", "合开独立工作室");
    const [url, init] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(url).toBe("/api/v2/stories/run-1/nodes/n1/choose");
    expect(JSON.parse(String(init.body)).custom_choice).toBe("合开独立工作室");
    expect(customRes.node.is_custom_choice).toBe(true);
    vi.unstubAllGlobals();
  });

  it("getHistory 与 rewind 对接回看及回退接口", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          run_id: "run-1",
          current_node_id: "n2",
          history: [{ node_id: "n1", depth: 0 }, { node_id: "n2", depth: 1 }],
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          node: { node_id: "n1" },
          status: "running",
          rewound_from_node_id: "n2",
          history: [{ node_id: "n1", depth: 0 }],
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          node: { node_id: "n0" },
          status: "running",
          rewound_from_node_id: "n1",
          history: [{ node_id: "n0", depth: 0 }],
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const hist = await v2Api.getHistory("run-1");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v2/stories/run-1/history");
    expect(hist.history).toHaveLength(2);

    const rwPrev = await v2Api.rewind("run-1");
    expect(fetchMock.mock.calls[1][0]).toBe("/api/v2/stories/run-1/rewind");
    expect(JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body))).toEqual({});
    expect(rwPrev.node.node_id).toBe("n1");

    const rwTarget = await v2Api.rewind("run-1", "n0");
    expect(JSON.parse(String((fetchMock.mock.calls[2][1] as RequestInit).body))).toEqual({
      target_node_id: "n0",
    });
    expect(rwTarget.node.node_id).toBe("n0");
    vi.unstubAllGlobals();
  });

  it("minigame endpoints resume and complete sessions; voice binding uses PATCH", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ session: { session_id: "mg-1" } }) })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ session: { session_id: "mg-1" } }) })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ session: { session_id: "mg-1" }, result: "passed", resolved_choice_id: "c1", node: { node_id: "n2" }, status: "running", completed: false, ending: null }) })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ character: {}, character_profile: { characterId: "p1", voiceId: "browser:voice-1" } }) });
    vi.stubGlobal("fetch", fetchMock);

    await v2Api.startMinigame("run-1", "n1", "c1", "request-1");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v2/stories/run-1/nodes/n1/choices/c1/minigame/start");
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({ client_request_id: "request-1" });

    await v2Api.getMinigameSession("run-1", "mg-1");
    expect(fetchMock.mock.calls[1][0]).toBe("/api/v2/stories/run-1/minigame-sessions/mg-1");

    const completed = await v2Api.completeMinigame("run-1", "mg-1", { sequence: ["A", "B"] });
    expect(fetchMock.mock.calls[2][0]).toBe("/api/v2/stories/run-1/minigame-sessions/mg-1/complete");
    expect(JSON.parse(String((fetchMock.mock.calls[2][1] as RequestInit).body))).toEqual({ answer: { sequence: ["A", "B"] } });
    expect(completed.resolved_choice_id).toBe("c1");

    await v2Api.updateCharacterVoice("run-1", "p1", "browser:voice-1");
    expect(fetchMock.mock.calls[3][0]).toBe("/api/v2/stories/run-1/characters/p1/voice");
    expect((fetchMock.mock.calls[3][1] as RequestInit).method).toBe("PATCH");
    expect(JSON.parse(String((fetchMock.mock.calls[3][1] as RequestInit).body))).toEqual({ voice_id: "browser:voice-1" });
    vi.unstubAllGlobals();
  });

  it("completeMinigame sends commit:false when two-step judging is requested", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ session: { session_id: "mg-1", status: "passed" }, result: "passed", resolved_choice_id: "c1", node: null, status: "running", completed: false, ending: null }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const judged = await v2Api.completeMinigame("run-1", "mg-1", { sequence: ["A"] }, { commit: false });
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      answer: { sequence: ["A"] },
      commit: false,
    });
    expect(judged.node).toBeNull();
    vi.unstubAllGlobals();
  });

  it("createRunFromTables passes enable_minigames true by default and false when disabled", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ run: { run_id: "run-1" } }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const tables = {
      schema_version: "story-weaver.intent.v2",
      user_facts: {
        story_wish: "转行",
        tone: "真实",
        time_budget: { tier: "short", minutes: 5, decisions: 3 },
        vibe: "",
        avoid: [],
        mentioned: {},
      },
      derived: {
        genre: "career",
        story_engine: "realistic",
        element_blacklist: [],
        retrieval_queries: [],
        tone_directives: "",
        branch_budget: 3,
      },
      locks: {
        immutable: {},
        anchored: {},
        evolvable: [],
      },
      causality_ledger: [],
    };

    await v2Api.createRunFromTables(tables);
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body)).enable_minigames).toBe(true);

    await v2Api.createRunFromTables(tables, null, false);
    expect(JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body)).enable_minigames).toBe(false);
    vi.unstubAllGlobals();
  });

  it("quickOpenStream 在 SSE 中途断线时自动续接并去重已重放的 delta", async () => {
    const encoder = new TextEncoder();
    const makeStream = (frames: string[]) =>
      new ReadableStream({
        start(controller) {
          for (const frame of frames) {
            controller.enqueue(encoder.encode(frame));
          }
          controller.close();
        },
      });

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        body: makeStream([
          'event: progress\ndata: {"stage":"writing","progress":70,"message":"正在落笔"}\n\n',
          'event: delta\ndata: {"text":"第一句。"}\n\n',
        ]),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        body: makeStream([
          'event: progress\ndata: {"stage":"writing","progress":70,"message":"正在落笔"}\n\n',
          'event: delta\ndata: {"text":"第一句。"}\n\n',
          'event: delta\ndata: {"text":"第二句。"}\n\n',
          'event: done\ndata: {"run":{"run_id":"run-1","status":"running"},"node":{"node_id":"root"},"choices":[]}\n\n',
        ]),
      });
    vi.stubGlobal("fetch", fetchMock);

    const deltas: string[] = [];
    const result = await v2Api.quickOpenStream("run-1", (ev) => {
      if (ev.event === "delta" && typeof ev.data.text === "string") {
        deltas.push(ev.data.text);
      }
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(deltas).toEqual(["第一句。", "第二句。"]);
    expect(result.node.node_id).toBe("root");
    vi.unstubAllGlobals();
  });

  it("quickOpenStream 初次 fetch 网络失败后会自动重试并继续原生成任务", async () => {
    const encoder = new TextEncoder();
    const doneStream = new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(
          'event: done\ndata: {"run":{"run_id":"run-1","status":"running"},"node":{"node_id":"root"},"choices":[]}\n\n',
        ));
        controller.close();
      },
    });
    const fetchMock = vi.fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce({ ok: true, status: 200, body: doneStream });
    vi.stubGlobal("fetch", fetchMock);

    const progressMessages: string[] = [];
    const result = await v2Api.quickOpenStream("run-1", (ev) => {
      if (ev.event === "progress" && typeof ev.data.message === "string") {
        progressMessages.push(ev.data.message);
      }
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(progressMessages).toContain("连接短暂波动，正在自动续接原生成任务…");
    expect(result.node.node_id).toBe("root");
    vi.unstubAllGlobals();
  });

  it("quickOpenStream 重连请求自身失败后继续重试，且不重复追加已重放正文", async () => {
    const encoder = new TextEncoder();
    const makeStream = (frames: string[]) => new ReadableStream({
      start(controller) {
        for (const frame of frames) controller.enqueue(encoder.encode(frame));
        controller.close();
      },
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        body: makeStream([
          'event: progress\ndata: {"stage":"writing","progress":70,"message":"正在落笔"}\n\n',
          'event: delta\ndata: {"text":"第一句。"}\n\n',
        ]),
      })
      .mockRejectedValueOnce(new TypeError("NetworkError"))
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        body: makeStream([
          'event: progress\ndata: {"stage":"writing","progress":70,"message":"正在落笔"}\n\n',
          'event: delta\ndata: {"text":"第一句。"}\n\n',
          'event: delta\ndata: {"text":"第二句。"}\n\n',
          'event: done\ndata: {"run":{"run_id":"run-1","status":"running"},"node":{"node_id":"root"},"choices":[]}\n\n',
        ]),
      });
    vi.stubGlobal("fetch", fetchMock);

    const deltas: string[] = [];
    const result = await v2Api.quickOpenStream("run-1", (ev) => {
      if (ev.event === "delta" && typeof ev.data.text === "string") deltas.push(ev.data.text);
    });

    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(deltas).toEqual(["第一句。", "第二句。"]);
    expect(result.node.node_id).toBe("root");
    vi.unstubAllGlobals();
  });

  it("quickOpenStream 对临时网关 503 重试，但对 4xx 与主动中止不重试", async () => {
    const encoder = new TextEncoder();
    const doneStream = () => new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(
          'event: done\ndata: {"run":{"run_id":"run-1","status":"running"},"node":{"node_id":"root"},"choices":[]}\n\n',
        ));
        controller.close();
      },
    });

    const retryFetch = vi.fn()
      .mockResolvedValueOnce({ ok: false, status: 503, json: async () => ({ detail: "暂时不可用" }) })
      .mockResolvedValueOnce({ ok: true, status: 200, body: doneStream() });
    vi.stubGlobal("fetch", retryFetch);
    const result = await v2Api.quickOpenStream("run-1");
    expect(retryFetch).toHaveBeenCalledTimes(2);
    expect(result.node.node_id).toBe("root");

    const clientErrorFetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 400,
      json: async () => ({ detail: "INTENT_MISSING" }),
    });
    vi.stubGlobal("fetch", clientErrorFetch);
    await expect(v2Api.quickOpenStream("run-1")).rejects.toThrow("INTENT_MISSING");
    expect(clientErrorFetch).toHaveBeenCalledTimes(1);

    const abortError = Object.assign(new Error("aborted"), { name: "AbortError" });
    const abortedFetch = vi.fn().mockRejectedValue(abortError);
    vi.stubGlobal("fetch", abortedFetch);
    await expect(v2Api.quickOpenStream("run-1")).rejects.toMatchObject({ name: "AbortError" });
    expect(abortedFetch).toHaveBeenCalledTimes(1);

    const timeoutError = Object.assign(new Error("timed out"), { name: "TimeoutError" });
    const timeoutFetch = vi.fn().mockRejectedValue(timeoutError);
    vi.stubGlobal("fetch", timeoutFetch);
    await expect(v2Api.quickOpenStream("run-1")).rejects.toMatchObject({ name: "TimeoutError" });
    expect(timeoutFetch).toHaveBeenCalledTimes(1);
    vi.unstubAllGlobals();
  });
});
