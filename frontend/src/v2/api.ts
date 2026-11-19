// 新内核 v2 HTTP 客户端：对接 /api/v2，纯 transport，无业务逻辑伪装。

import type {
  ConfirmProgressEvent,
  GenreOption,
  GuideDraft,
  Intent,
  Ledger,
  OpeningCandidate,
  StoryBlueprint,
  StoryNode,
  StoryRun,
  TreeView,
  ValidationReport,
} from "./types";

const BASE = "/api/v2";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(BASE + path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const msg = data?.detail || data?.message || `HTTP ${resp.status}`;
    throw new Error(String(msg));
  }
  return data as T;
}

export const v2Api = {
  health: () => request<{ status: string; kernel: string; mode: string }>(`/health`),

  listGenres: () => request<{ genres: GenreOption[] }>(`/genres`),

  /** 前半段 AI 对话产出 intent 的接入点（组员代码接进来时调它或后端 /intent） */
  submitIntent: (draft: GuideDraft) =>
    request<{ intent: Intent }>(`/intent`, { method: "POST", body: JSON.stringify(draft) }),

  createRun: (draft: GuideDraft) =>
    request<{ run: StoryRun }>(`/stories`, {
      method: "POST",
      body: JSON.stringify({ entry_mode: "guided", intent: draft }),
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
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      },
    );
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      const msg = data?.detail || data?.message || `HTTP ${resp.status}`;
      throw new Error(String(msg));
    }
    if (!resp.body) {
      throw new Error("浏览器未提供 SSE response body");
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalResult: { run: StoryRun; root: StoryNode; blueprint: StoryBlueprint | null } | null = null;

    const dispatch = (frame: string) => {
      let eventName = "progress";
      const dataLines: string[] = [];
      for (const line of frame.split(/\r?\n/)) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
      }
      if (!dataLines.length) return;
      const parsed = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
      if (eventName === "progress") {
        onProgress?.(parsed as unknown as ConfirmProgressEvent);
      } else if (eventName === "done") {
        finalResult = {
          run: parsed.run as StoryRun,
          root: parsed.root as StoryNode,
          blueprint: (parsed.blueprint as StoryBlueprint | null) ?? null,
        };
      } else if (eventName === "error") {
        throw new Error(String(parsed.message || "确认开局流水线失败"));
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sep = buffer.indexOf("\n\n");
      while (sep >= 0) {
        const frame = buffer.slice(0, sep);
        buffer = buffer.slice(sep + 2);
        if (frame.trim()) dispatch(frame);
        sep = buffer.indexOf("\n\n");
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) dispatch(buffer);

    if (!finalResult) {
      throw new Error("确认开局 SSE 流提前结束，未收到 done 结果");
    }
    return finalResult;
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
    }>(`/stories/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeId)}/choose`, {
      method: "POST",
      body: JSON.stringify({ choice_id: choiceId }),
    }),

  getTree: (runId: string) =>
    request<{ tree: TreeView }>(`/stories/${encodeURIComponent(runId)}/tree`),

  getLedger: (runId: string) =>
    request<{ ledger: Ledger }>(`/stories/${encodeURIComponent(runId)}/ledger`),

  getRun: (runId: string) =>
    request<{ run: StoryRun }>(`/stories/${encodeURIComponent(runId)}`),

  listRuns: () => request<{ runs: StoryRun[] }>(`/stories`),
};
