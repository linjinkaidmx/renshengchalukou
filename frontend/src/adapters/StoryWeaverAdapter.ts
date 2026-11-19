import type { IntentAnswers, StoryIntent } from "../features/intent/intent.types";
import type { GuidedConversationStreamEvent, GuidedConversationTurnPayload, GuidedConversationTurnResult } from "../features/intent/guidedConversation.types";
import type {
  AgentStoryStreamEvent,
  AgentStoryTestResult,
  BranchTree,
  IntentCardsResponse,
  MaterialSearchResult,
  OpeningCandidate,
  PlayableCatalog,
  Playthrough,
  PlaythroughReport,
  StoryNode,
  StoryRun,
} from "../features/story/story.types";
import { ApiAdapter } from "./ApiAdapter";
import type { StoryAdapter } from "./StoryAdapter";

type Wrapped<T> = { run: T };
type RunsResponse = { runs: StoryRun[] };
type CandidatesResponse = { candidates: OpeningCandidate[] };
const SW = "/api/v1/story-weaver";
const STORIES = "/api/v1/stories";

export class StoryWeaverAdapter extends ApiAdapter implements StoryAdapter {
  readonly mode = "api" as const;

  async getCatalog(): Promise<PlayableCatalog> {
    return this.get<PlayableCatalog>(SW + "/catalog");
  }

  async getIntentCards(): Promise<IntentCardsResponse> {
    return this.get<IntentCardsResponse>(SW + "/intent-cards");
  }

  async validateIntent(answers: IntentAnswers): Promise<StoryIntent> {
    const response = await this.post<{ intent: StoryIntent }>(SW + "/intent/validate", { answers });
    return response.intent;
  }

  async searchMaterials(intent: StoryIntent, count = 10): Promise<MaterialSearchResult> {
    return this.post<MaterialSearchResult>(SW + "/materials/search", { intent, count });
  }

  async runAgentStoryTest(intent: StoryIntent): Promise<AgentStoryTestResult> {
    return this.post<AgentStoryTestResult>("/api/v1/agent/story-test", { intent });
  }

  async runGuidedConversationTurnStream(
    payload: GuidedConversationTurnPayload,
    onEvent: (event: GuidedConversationStreamEvent) => void,
  ): Promise<GuidedConversationTurnResult> {
    const url = this.baseUrl.replace(/\/$/, "") + "/api/v1/agent/conversation/turn/stream";
    const response = await fetch(url, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", "Accept": "text/event-stream" },
      body: JSON.stringify(payload),
    });

    if (!response.ok) {
      const body = await response.json().catch(() => null) as
        | { message?: string; error_code?: string }
        | null;
      throw new Error(body?.error_code
        ? "[" + body.error_code + "] " + (body.message ?? "动态引导请求失败")
        : body?.message ?? "动态引导请求失败：HTTP " + response.status);
    }
    if (!response.body) throw new Error("浏览器未提供动态引导 SSE response body。");

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalResult: GuidedConversationTurnResult | null = null;

    const dispatch = (frame: string) => {
      let eventName = "message";
      const dataLines: string[] = [];
      for (const line of frame.split(/\r?\n/)) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
      }
      if (!dataLines.length) return;
      const data = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
      onEvent({ event: eventName, data });
      if (eventName === "done" && data.result) {
        finalResult = data.result as GuidedConversationTurnResult;
      }
      if (eventName === "error") {
        throw new Error(String(data.message ?? data.error_code ?? "动态引导 Agent 运行失败"));
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        dispatch(frame);
        boundary = buffer.indexOf("\n\n");
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) dispatch(buffer);
    if (!finalResult) throw new Error("动态引导 SSE 已结束，但没有收到 done 结构化结果。");
    return finalResult;
  }


  async runAgentStoryTestStream(
    intent: StoryIntent,
    onEvent: (event: AgentStoryStreamEvent) => void,
  ): Promise<AgentStoryTestResult> {
    const url = this.baseUrl.replace(/\/$/, "") + "/api/v1/agent/story-test/stream";
    const response = await fetch(url, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", "Accept": "text/event-stream" },
      body: JSON.stringify({ intent }),
    });

    if (!response.ok) {
      const body = await response.json().catch(() => null) as
        | { message?: string; error_code?: string }
        | null;
      throw new Error(body?.error_code
        ? "[" + body.error_code + "] " + (body.message ?? "知乎直答请求失败")
        : body?.message ?? "知乎直答请求失败：HTTP " + response.status);
    }
    if (!response.body) throw new Error("浏览器未提供 SSE response body。");

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalResult: AgentStoryTestResult | null = null;

    const dispatch = (frame: string) => {
      let eventName = "message";
      const dataLines: string[] = [];
      for (const line of frame.split(/\r?\n/)) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
      }
      if (!dataLines.length) return;
      const data = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
      const event = { event: eventName as AgentStoryStreamEvent["event"], data };
      onEvent(event);
      if (eventName === "done" && data.result) {
        finalResult = data.result as AgentStoryTestResult;
      }
      if (eventName === "error") {
        throw new Error(String(data.message ?? data.error_code ?? "知乎直答 Agent 运行失败"));
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let boundary = buffer.indexOf("\n\n");
      while (boundary >= 0) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        dispatch(frame);
        boundary = buffer.indexOf("\n\n");
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) dispatch(buffer);
    if (!finalResult) throw new Error("SSE 已结束，但没有收到 done 结构化结果。");
    return finalResult;
  }

  async searchOpenings(intent: StoryIntent): Promise<OpeningCandidate[]> {
    const runId = this.getActiveRunId();
    if (!runId) {
      throw new Error("当前没有可检索开场的真实故事局，请先完成四题 Intent。");
    }
    const response = await this.post<CandidatesResponse>(SW + "/openings/search", { run_id: runId, intent });
    return response.candidates;
  }

  async createRun(intent: StoryIntent): Promise<StoryRun> {
    const response = await this.post<Wrapped<StoryRun>>(STORIES, { intent });
    this.setActiveRunId(response.run.run_id);
    return response.run;
  }

  async updateIntent(runId: string, intent: StoryIntent): Promise<StoryRun> {
    const response = await this.patch<Wrapped<StoryRun>>(
      STORIES + "/" + encodeURIComponent(runId) + "/intent",
      { intent },
    );
    this.setActiveRunId(runId);
    return response.run;
  }

  async setOpeningCandidates(runId: string, candidates: OpeningCandidate[]): Promise<StoryRun> {
    const response = await this.put<Wrapped<StoryRun>>(
      STORIES + "/" + encodeURIComponent(runId) + "/openings",
      { candidates },
    );
    this.setActiveRunId(runId);
    return response.run;
  }

  async setPreviewOpening(runId: string, openingId: string): Promise<StoryRun> {
    const response = await this.patch<Wrapped<StoryRun>>(
      STORIES + "/" + encodeURIComponent(runId) + "/openings/preview",
      { opening_id: openingId },
    );
    return response.run;
  }

  async confirmOpening(runId: string, openingId: string): Promise<StoryRun> {
    const response = await this.post<Wrapped<StoryRun>>(
      STORIES + "/" + encodeURIComponent(runId) + "/openings/" + encodeURIComponent(openingId) + "/confirm",
    );
    this.setActiveRunId(runId);
    return response.run;
  }

  async getNode(runId: string, nodeId: string): Promise<StoryNode> {
    const response = await this.get<{ node: StoryNode }>(
      STORIES + "/" + encodeURIComponent(runId) + "/nodes/" + encodeURIComponent(nodeId),
    );
    return response.node;
  }

  async choose(runId: string, nodeId: string, choiceId: string): Promise<StoryNode> {
    const response = await this.post<{ node: StoryNode }>(
      STORIES + "/" + encodeURIComponent(runId) + "/nodes/" + encodeURIComponent(nodeId) + "/choose",
      { choice_id: choiceId, candidate_index: 0 },
    );
    return response.node;
  }

  async getBranchTree(runId: string): Promise<BranchTree> {
    const response = await this.get<{ branch_tree: BranchTree }>(
      STORIES + "/" + encodeURIComponent(runId) + "/branch-tree",
    );
    return response.branch_tree;
  }

  async startReplay(runId: string): Promise<Playthrough> {
    const response = await this.post<{ playthrough: Playthrough }>(
      STORIES + "/" + encodeURIComponent(runId) + "/playthroughs",
    );
    this.setActiveRunId(runId);
    return response.playthrough;
  }

  async resumeRun(runId: string): Promise<StoryRun> {
    const response = await this.post<Wrapped<StoryRun>>(
      STORIES + "/" + encodeURIComponent(runId) + "/resume",
    );
    this.setActiveRunId(runId);
    return response.run;
  }

  async getPlaythroughReport(runId: string, playthroughId: string): Promise<PlaythroughReport> {
    return this.get<PlaythroughReport>(
      STORIES + "/" + encodeURIComponent(runId) + "/playthroughs/" + encodeURIComponent(playthroughId) + "/report",
    );
  }

  async getRun(runId: string): Promise<StoryRun | null> {
    try {
      const response = await this.get<Wrapped<StoryRun>>(STORIES + "/" + encodeURIComponent(runId));
      this.setActiveRunId(runId);
      if (response.run.status === "running") return this.resumeRun(runId);
      return response.run;
    } catch (error) {
      if (error instanceof Error && (error.message.includes("RUN_NOT_FOUND") || error.message.includes("STORY_NOT_FOUND"))) return null;
      throw error;
    }
  }

  async listRuns(): Promise<StoryRun[]> {
    const response = await this.get<RunsResponse>(STORIES);
    const active = response.runs.find((run) => run.status !== "completed");
    this.setActiveRunId(active?.run_id ?? null);
    return Promise.all(
      response.runs.map((run) => run.status === "running" ? this.resumeRun(run.run_id) : run),
    );
  }
}
