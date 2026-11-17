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
