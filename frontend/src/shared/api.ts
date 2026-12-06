// 新内核 v2 HTTP 客户端：对接 /api/v2，纯 transport，无业务逻辑伪装。

import { readSseStream } from "./sse";
import type {
  BranchHistoryItem,
  BranchRetrievalDecision,
  CharacterProfile,
  CommunityListResponse,
  CommunityPost,
  CommunityReplayResponse,
  ConfirmProgressEvent,
  GenreOption,
  GuideChatMessage,
  GuideChatReply,
  GuideMeta,
  BlueprintTables,
  Ledger,
  MiniGameCatalogItem,
  MiniGameRecord,
  MiniGameSession,
  OpeningCandidate,
  PersonRecord,
  PosterStyleId,
  ShareCardData,
  SharedStoryPayload,
  StoryBlueprint,
  StoryNode,
  StoryRun,
  TreeView,
  ValidationReport,
} from "./types";

const BASE = "/api/v2";

export class StreamPipelineError extends Error {
  readonly noFallback = true;
  constructor(message: string) {
    super(message);
    this.name = "StreamPipelineError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(BASE + path, {
    ...init,
    credentials: "include",
    signal: init?.signal ?? AbortSignal.timeout(path.includes("/complete") || path.endsWith("/choose") ? 270000 : 45000),
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const msg = data?.detail || data?.message || `HTTP ${resp.status}`;
    throw new Error(String(msg));
  }
  return data as T;
}

export type GenerationEvent = { event: string; data: Record<string, unknown> };
export type ChoiceResult = {
  node: StoryNode;
  status: StoryRun["status"];
  completed: boolean;
  ending: string | null;
  ending_pages?: string[] | null;
  branch_retrieval?: BranchRetrievalDecision | null;
  prefetched_hit?: boolean;
  navigation_epoch?: number;
};
export type ChoiceRequest = {
  request_id: string;
  navigation_epoch?: number;
  choice_id?: string;
  custom_choice?: string;
};

type AccountStatus = {
  authenticated: boolean;
  auth_mode: string;
  mock_login_available: boolean;
  zhihu_oauth_available?: boolean;
  user: {
    id: string;
    nickname: string;
    auth_source: string;
    avatar_url?: string;
    headline?: string;
  } | null;
};

// On a first visit, concurrent callers must share the guest cookie handshake.
let pendingIdentity: Promise<AccountStatus> | undefined;

export const v2Api = {
  health: () => request<{ status: string; kernel: string; mode: string }>(`/health`),

  authMe: () => pendingIdentity ??= request<AccountStatus>("/auth/me", { cache: "no-store" }).finally(() => { pendingIdentity = undefined; }),
  authMeFresh: async () => {
    // Finish any guest-cookie handshake before starting a new identity check.
    if (pendingIdentity) {
      try { await pendingIdentity; } catch { /* Retry below with a fresh request. */ }
    }
    return v2Api.authMe();
  },
  mockLoginCode: () => request<AccountStatus & { mock_login_code?: string }>("/auth/me?show_mock_code=true"),

  zhihuLoginUrl: (nextPath = "/v2/archives") =>
    `${BASE}/auth/zhihu/login?next=${encodeURIComponent(nextPath)}`,

  mockLogin: (nickname: string, loginCode?: string) =>
    request<{ user: { id: string; nickname: string }; claimed_runs_count: number; mock_login_code?: string }>(
      `/auth/mock-login`, { method: "POST", body: JSON.stringify({ nickname, login_code: loginCode }) },
    ),

  logout: () => request<{ logged_out: boolean }>(`/auth/logout`, { method: "POST" }),

  minigameRecords: () => request<{ records: MiniGameRecord[] }>("/minigames/records"),

  listGenres: () => request<{ genres: GenreOption[] }>(`/genres`),

  guideChat: (
    messages: GuideChatMessage[],
    tables?: BlueprintTables | null,
    confirmed = false,
    answers?: Record<string, string | string[]> | null,
    meta?: GuideMeta | null,
  ) =>
    request<GuideChatReply>(`/guide/chat`, {
      method: "POST",
      body: JSON.stringify({
        messages,
        tables: tables ?? null,
        confirmed,
        answers: answers ?? null,
        meta: meta ?? null,
      }),
    }),

  /** 蓝图：用三表契约创建 run（下游只读三表，不读原始对话） */
  createRunFromTables: (
    tables: BlueprintTables,
    narrativeGap?: Record<string, unknown> | null,
    enableMinigames = true,
  ) =>
    request<{ run: StoryRun }>(`/stories`, {
      method: "POST",
      body: JSON.stringify({
        entry_mode: "guided",
        tables,
        enable_minigames: Boolean(enableMinigames),
        ...(narrativeGap ? { narrative_gap: narrativeGap } : {}),
      }),
    }),

  prepareOpenings: (runId: string) =>
    request<{ run: StoryRun; candidates: OpeningCandidate[] }>(
      `/stories/${encodeURIComponent(runId)}/openings`,
      { method: "POST" },
    ),

  confirmOpening: (runId: string, openingId: string) =>
    request<{ run: StoryRun; root: StoryNode; blueprint: StoryBlueprint | null }>(
      `/stories/${encodeURIComponent(runId)}/openings/${encodeURIComponent(openingId)}/confirm`,
      { method: "POST" },
    ),

  confirmOpeningStream: async (
    runId: string,
    openingId: string,
    onProgress?: (ev: ConfirmProgressEvent) => void,
  ): Promise<{ run: StoryRun; root: StoryNode; blueprint: StoryBlueprint | null }> => {
    const resp = await fetch(
      `${BASE}/stories/${encodeURIComponent(runId)}/openings/${encodeURIComponent(openingId)}/confirm/stream`,
      {
        method: "POST",
        credentials: "include",
        signal: AbortSignal.timeout(270000),
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      },
    );
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      const msg = data?.detail || data?.message || `HTTP ${resp.status}`;
      throw new StreamPipelineError(String(msg));
    }
    if (!resp.body) {
      throw new Error("浏览器未提供 SSE response body");
    }

    let finalResult: { run: StoryRun; root: StoryNode; blueprint: StoryBlueprint | null } | null = null;

    await readSseStream(
      resp.body,
      (eventName, parsed) => {
        if (eventName === "progress") {
          onProgress?.(parsed as unknown as ConfirmProgressEvent);
        } else if (eventName === "done") {
          finalResult = {
            run: parsed.run as StoryRun,
            root: parsed.root as StoryNode,
            blueprint: (parsed.blueprint as StoryBlueprint | null) ?? null,
          };
        } else if (eventName === "error") {
          throw new StreamPipelineError(String(parsed.message || "确认开局流水线失败"));
        }
      },
      "progress",
    );

    if (!finalResult) {
      throw new Error("确认开局 SSE 流提前结束，未收到 done 结果");
    }
    return finalResult;
  },

  quickOpenStream: async (
    runId: string,
    onEvent?: (ev: { event: string; data: Record<string, unknown> }) => void,
  ): Promise<{ run: StoryRun; node: StoryNode; choices: unknown[] }> => {
    const url = `${BASE}/stories/${encodeURIComponent(runId)}/quick-open/stream`;
    const maxReconnects = 2;
    let processedCount = 0;
    let finalResult: { run: StoryRun; node: StoryNode; choices: unknown[] } | null = null;
    const scheduleReconnect = async (attempt: number, message: string) => {
      onEvent?.({
        event: "progress",
        data: { stage: "waiting", progress: 0, message },
      });
      await new Promise<void>((resolve) => window.setTimeout(resolve, 700 * (attempt + 1)));
    };

    for (let attempt = 0; attempt <= maxReconnects; attempt += 1) {
      try {
        // fetch 本身也可能因断网、网关暂时不可用而失败，必须纳入同一套有限重连机制。
        const resp = await fetch(url, {
          method: "POST",
          credentials: "include",
          signal: AbortSignal.timeout(270000),
          headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        });
        if (!resp.ok) {
          const data = await resp.json().catch(() => ({}));
          const msg = data?.detail || data?.message || `HTTP ${resp.status}`;
          if ([502, 503, 504].includes(resp.status) && attempt < maxReconnects) {
            await scheduleReconnect(attempt, `服务器暂时不可用（HTTP ${resp.status}），正在自动续接原生成任务…`);
            continue;
          }
          throw new StreamPipelineError(String(msg));
        }
        if (!resp.body) {
          throw new Error("浏览器未提供 SSE response body");
        }

        let attemptIndex = 0;
        await readSseStream(
          resp.body,
          (eventName, parsed) => {
            const idx = attemptIndex;
            attemptIndex += 1;
            const isTerminal = eventName === "done" || eventName === "error";
            if (!isTerminal && idx < processedCount) {
              return;
            }
            if (attemptIndex > processedCount) {
              processedCount = attemptIndex;
            }
            onEvent?.({ event: eventName, data: parsed as Record<string, unknown> });
            if (eventName === "done") {
              finalResult = {
                run: parsed.run as StoryRun,
                node: parsed.node as StoryNode,
                choices: (parsed.choices as unknown[]) ?? [],
              };
            } else if (eventName === "error") {
              throw new StreamPipelineError(String(parsed.message || "快速开局失败"));
            }
          },
          "progress",
        );

        if (finalResult) {
          return finalResult;
        }
        if (attempt < maxReconnects) {
          await scheduleReconnect(attempt, "连接短暂断开，正在自动续接原生成进度…");
          continue;
        }
      } catch (err) {
        if (err instanceof StreamPipelineError) {
          throw err;
        }
        const errName = err instanceof Error ? err.name : "";
        if (errName === "AbortError" || errName === "TimeoutError" || attempt >= maxReconnects) {
          throw err;
        }
        await scheduleReconnect(attempt, "连接短暂波动，正在自动续接原生成任务…");
      }
    }

    throw new Error("快速开局 SSE 流提前结束，未收到 done 结果");
  },

  openStory: (runId: string) =>
    request<{ run: StoryRun; root: StoryNode }>(`/stories/${encodeURIComponent(runId)}/opening`, {
      method: "POST",
    }),

  getBlueprint: (runId: string) =>
    request<{ blueprint: StoryBlueprint | null }>(`/stories/${encodeURIComponent(runId)}/blueprint`),

  checkContinuity: (payload: {
    context: Record<string, unknown>;
    choices: Array<Record<string, unknown>>;
    repair?: boolean;
  }) =>
    request<{ report: ValidationReport; choices: Array<Record<string, unknown>> }>(
      `/continuity/check`,
      { method: "POST", body: JSON.stringify(payload) },
    ),

  getNode: (runId: string, nodeId: string) =>
    request<{ node: StoryNode }>(`/stories/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeId)}`),

  choose: (runId: string, nodeId: string, choiceId: string) =>
    request<{
      node: StoryNode;
      status: string;
      completed: boolean;
      ending: string | null;
      ending_pages?: string[] | null;
      branch_retrieval?: BranchRetrievalDecision | null;
      prefetched_hit?: boolean;
    }>(`/stories/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeId)}/choose`, {
      method: "POST",
      body: JSON.stringify({ choice_id: choiceId }),
    }),

  chooseCustom: (runId: string, nodeId: string, customChoice: string) =>
    request<{
      node: StoryNode;
      status: string;
      completed: boolean;
      ending: string | null;
      ending_pages?: string[] | null;
      branch_retrieval?: BranchRetrievalDecision | null;
      prefetched_hit?: boolean;
    }>(`/stories/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeId)}/choose`, {
      method: "POST",
      body: JSON.stringify({ custom_choice: customChoice }),
    }),

  chooseStream: async (
    runId: string, nodeId: string, payload: ChoiceRequest,
    onEvent?: (ev: GenerationEvent) => void,
  ): Promise<ChoiceResult> => {
    const resp = await fetch(
      `${BASE}/stories/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeId)}/choose/stream`,
      {
        method: "POST", credentials: "include",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        body: JSON.stringify(payload),
        signal: AbortSignal.timeout(270000),
      },
    );
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      throw new StreamPipelineError(String(data?.detail || data?.message || `HTTP ${resp.status}`));
    }
    if (!resp.body) throw new Error("浏览器未提供剧情流");
    let result: ChoiceResult | null = null;
    await readSseStream(resp.body, (event, parsed) => {
      onEvent?.({ event, data: parsed as Record<string, unknown> });
      if (event === "done") result = parsed as unknown as ChoiceResult;
      if (event === "error") throw new StreamPipelineError(String(parsed.message || "续写失败"));
    }, "progress");
    if (!result) throw new Error("剧情连接提前结束，可以继续原选择");
    return result;
  },

  startMinigame: (runId: string, nodeId: string, choiceId: string, clientRequestId: string, signal?: AbortSignal) =>
    request<{ session: MiniGameSession }>(
      `/stories/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeId)}/choices/${encodeURIComponent(choiceId)}/minigame/start`,
      { method: "POST", body: JSON.stringify({ client_request_id: clientRequestId }), signal },
    ),

  getMinigameSession: (runId: string, sessionId: string) =>
    request<{ session: MiniGameSession }>(
      `/stories/${encodeURIComponent(runId)}/minigame-sessions/${encodeURIComponent(sessionId)}`,
    ),

  completeMinigame: (
    runId: string,
    sessionId: string,
    answer?: Record<string, unknown>,
    options?: { commit?: boolean },
  ) => {
    const payload: Record<string, unknown> = {};
    if (answer) payload.answer = answer;
    if (options?.commit === false) payload.commit = false;
    return request<{
      session: MiniGameSession;
      result: "passed" | "failed" | null;
      resolved_choice_id: string | null;
      node: StoryNode | null;
      status: string;
      completed: boolean;
      ending: string | null;
    }>(`/stories/${encodeURIComponent(runId)}/minigame-sessions/${encodeURIComponent(sessionId)}/complete`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getTree: (runId: string) =>
    request<{ tree: TreeView }>(`/stories/${encodeURIComponent(runId)}/tree`),

  getHistory: (runId: string) =>
    request<{ run_id: string; current_node_id: string; history: BranchHistoryItem[] }>(
      `/stories/${encodeURIComponent(runId)}/history`,
    ),

  rewind: (runId: string, targetNodeId?: string) =>
    request<{
      node: StoryNode;
      status: string;
      rewound_from_node_id: string;
      history: BranchHistoryItem[];
      navigation_epoch?: number;
    }>(`/stories/${encodeURIComponent(runId)}/rewind`, {
      method: "POST",
      body: JSON.stringify(targetNodeId ? { target_node_id: targetNodeId } : {}),
    }),

  getLedger: (runId: string, pathId?: string) =>
    request<{ ledger: Ledger; path_id: string }>(
      `/stories/${encodeURIComponent(runId)}/ledger${pathId ? `?path_id=${encodeURIComponent(pathId)}` : ""}`,
    ),

  updateCharacterVoice: (runId: string, characterId: string, voiceId: string) =>
    request<{ character: PersonRecord; character_profile: CharacterProfile }>(
      `/stories/${encodeURIComponent(runId)}/characters/${encodeURIComponent(characterId)}/voice`,
      { method: "PATCH", body: JSON.stringify({ voice_id: voiceId }) },
    ),

  getRun: (runId: string) =>
    request<{ run: StoryRun; fast_open?: boolean }>(`/stories/${encodeURIComponent(runId)}`),

  listRuns: () => request<{ runs: StoryRun[] }>(`/stories`),

  deleteRun: (runId: string) =>
    request<{ deleted: boolean; run_id: string }>(`/stories/${encodeURIComponent(runId)}`, {
      method: "DELETE",
    }),

  markPlayed: (runId: string) => request<{ last_played_at: string }>(
    `/stories/${encodeURIComponent(runId)}/played`, { method: "POST", keepalive: true },
  ),

  getShareCard: (runId: string, refreshVerdict = false, endingNodeId?: string) => {
    const query = new URLSearchParams();
    if (refreshVerdict) query.set("refresh_verdict", "true");
    if (endingNodeId) query.set("ending_node_id", endingNodeId);
    const qs = query.toString();
    return request<{ share_card: ShareCardData }>(
      `/stories/${encodeURIComponent(runId)}/share-card${qs ? `?${qs}` : ""}`,
      { cache: "no-store" },
    );
  },

  createRunFromSeed: (seed: { theme: string; genre: string; tone?: string }) =>
    request<{ run: StoryRun }>(`/stories`, {
      method: "POST",
      body: JSON.stringify({
        entry_mode: "direct",
        theme: seed.theme,
        genre: seed.genre,
        tone: seed.tone || "克制真实",
        world: seed.genre === "fantasy" ? "fantasy" : "realistic",
        duration_estimate: "10分钟",
      }),
    }),

  listCommunityPosts: (params?: { genre?: string; sort?: "latest" | "popular"; limit?: number; offset?: number }) => {
    const query = new URLSearchParams();
    if (params?.genre && params.genre !== "all") query.set("genre", params.genre);
    if (params?.sort) query.set("sort", params.sort);
    if (typeof params?.limit === "number") query.set("limit", String(params.limit));
    if (typeof params?.offset === "number") query.set("offset", String(params.offset));
    const qs = query.toString();
    return request<CommunityListResponse>(`/community/posts${qs ? `?${qs}` : ""}`);
  },

  getCommunityPost: (postId: string) =>
    request<{ post: CommunityPost; story?: SharedStoryPayload | null }>(
      `/community/posts/${encodeURIComponent(postId)}`,
    ),

  publishCommunityPost: (payload: {
    run_id: string;
    ending_node_id?: string;
    title?: string;
    quote: string;
    user_note?: string;
    poster_style: PosterStyleId;
    author_nickname?: string;
  }) =>
    request<{ post: CommunityPost }>(`/community/posts`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  toggleCommunityLike: (postId: string) =>
    request<{ post_id: string; liked: boolean; likes_count: number }>(
      `/community/posts/${encodeURIComponent(postId)}/like`,
      { method: "POST" },
    ),

  replayCommunityPost: (postId: string) =>
    request<CommunityReplayResponse>(
      `/community/posts/${encodeURIComponent(postId)}/replay`,
      { method: "POST" },
    ),

  deleteCommunityPost: (postId: string) =>
    request<{ deleted: boolean; post_id: string }>(
      `/community/posts/${encodeURIComponent(postId)}`,
      { method: "DELETE" },
    ),

  listMinigameCatalog: () =>
    request<{ games: MiniGameCatalogItem[] }>(`/minigames/catalog`),

  startMinigamePreview: (gameType: string, options?: { excludeTypes?: string[] }) => {
    const payload: Record<string, unknown> = { game_type: gameType };
    if (options?.excludeTypes?.length) {
      payload.exclude_types = options.excludeTypes;
    }
    return request<{ session: MiniGameSession }>(`/minigames/preview/start`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  submitMinigamePreview: (sessionId: string, answer: Record<string, unknown>) =>
    request<{ session: MiniGameSession; score?: number | null }>(
      `/minigames/preview/${encodeURIComponent(sessionId)}/submit`,
      {
        method: "POST",
        body: JSON.stringify({ answer }),
      },
    ),
};
