// 新内核 v2 HTTP 客户端：对接 /api/v2，纯 transport，无业务逻辑伪装。

import type { GuideDraft, Intent, Ledger, StoryNode, StoryRun, TreeView } from "./types";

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

  /** 前半段 AI 对话产出 intent 的接入点（组员代码接进来时调它或后端 /intent） */
  submitIntent: (draft: GuideDraft) =>
    request<{ intent: Intent }>(`/intent`, { method: "POST", body: JSON.stringify(draft) }),

  createRun: (draft: GuideDraft) =>
    request<{ run: StoryRun }>(`/stories`, {
      method: "POST",
      body: JSON.stringify({ entry_mode: "guided", intent: draft }),
    }),

  openStory: (runId: string) =>
    request<{ run: StoryRun; root: StoryNode }>(`/stories/${encodeURIComponent(runId)}/opening`, {
      method: "POST",
    }),

  getNode: (runId: string, nodeId: string) =>
    request<{ node: StoryNode }>(`/stories/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeId)}`),

  choose: (runId: string, nodeId: string, choiceId: string) =>
    request<{
      node: StoryNode;
      status: string;
      completed: boolean;
      ending: string | null;
    }>(`/stories/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(nodeId)}/choose`, {
      method: "POST",
      body: JSON.stringify({ choice_id: choiceId }),
    }),

  getTree: (runId: string) =>
    request<{ tree: TreeView }>(`/stories/${encodeURIComponent(runId)}/tree`),

  getLedger: (runId: string, pathId?: string) =>
    request<{ ledger: Ledger; path_id: string }>(`/stories/${encodeURIComponent(runId)}/ledger${pathId ? `?path_id=${encodeURIComponent(pathId)}` : ""}`),

  getRun: (runId: string) =>
    request<{ run: StoryRun }>(`/stories/${encodeURIComponent(runId)}`),

  listRuns: () => request<{ runs: StoryRun[] }>(`/stories`),
};
