import type { AskUserRequest, AskUserResponse } from "../features/ask/askUser.types";
import type { IntentAnswers, StoryIntent } from "../features/intent/intent.types";
import type {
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

  async searchOpenings(intent: StoryIntent, runId?: string): Promise<OpeningCandidate[]> {
    const targetRunId = runId ?? this.getActiveRunId();
    if (!targetRunId) {
      throw new Error("当前没有可检索开场的真实故事局，请先完成四题 Intent。");
    }
    const response = await this.post<CandidatesResponse>(SW + "/openings/search", { run_id: targetRunId, intent });
    return response.candidates;
  }

  async createRun(intent: StoryIntent, userPreamble?: string): Promise<StoryRun> {
    const response = await this.post<Wrapped<StoryRun>>(STORIES, {
      intent,
      ...(userPreamble ? { user_preamble: userPreamble } : {}),
    });
    this.setActiveRunId(response.run.run_id);
    return response.run;
  }

  async updateIntent(runId: string, intent: StoryIntent, userPreamble?: string): Promise<StoryRun> {
    const response = await this.patch<Wrapped<StoryRun>>(
      STORIES + "/" + encodeURIComponent(runId) + "/intent",
      { intent, ...(userPreamble !== undefined ? { user_preamble: userPreamble } : {}) },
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

  async choose(runId: string, nodeId: string, choiceId: string, askResponse?: AskUserResponse): Promise<StoryNode> {
    const response = await this.post<{ node: StoryNode }>(
      STORIES + "/" + encodeURIComponent(runId) + "/nodes/" + encodeURIComponent(nodeId) + "/choose",
      {
        choice_id: choiceId,
        candidate_index: 0,
        ...(askResponse ? { ask_response: askResponse } : {}),
      },
    );
    return response.node;
  }

  async getAskUserQuestions(
    runId: string,
    params: { phase: "pre_opening" | "pre_choice"; nodeId?: string; choiceId?: string },
  ): Promise<AskUserRequest> {
    const response = await this.post<{ request: AskUserRequest }>(
      STORIES + "/" + encodeURIComponent(runId) + "/ask-user/questions",
      {
        phase: params.phase,
        ...(params.nodeId ? { node_id: params.nodeId } : {}),
        ...(params.choiceId ? { choice_id: params.choiceId } : {}),
      },
    );
    return response.request;
  }

  async submitAskUserAnswer(
    runId: string,
    params: { phase: "pre_opening" | "pre_choice"; askResponse: AskUserResponse; nodeId?: string; choiceId?: string },
  ): Promise<StoryRun | void> {
    const response = await this.post<{ run?: StoryRun }>(
      STORIES + "/" + encodeURIComponent(runId) + "/ask-user/answer",
      {
        phase: params.phase,
        ask_response: params.askResponse,
        ...(params.nodeId ? { node_id: params.nodeId } : {}),
        ...(params.choiceId ? { choice_id: params.choiceId } : {}),
      },
    );
    return response.run;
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
