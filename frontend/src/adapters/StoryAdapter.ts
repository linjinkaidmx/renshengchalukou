import type { AskUserRequest, AskUserResponse } from "../features/ask/askUser.types";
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

export interface StoryAdapter {
  readonly mode: "demo" | "api";
  hydrate?(runs: StoryRun[]): void;
  getCatalog(): Promise<PlayableCatalog>;
  getIntentCards(): Promise<IntentCardsResponse>;
  validateIntent(answers: IntentAnswers): Promise<StoryIntent>;
  searchMaterials?(intent: StoryIntent, count?: number): Promise<MaterialSearchResult>;
  runAgentStoryTest?(intent: StoryIntent): Promise<AgentStoryTestResult>;
  runAgentStoryTestStream?(intent: StoryIntent, onEvent: (event: AgentStoryStreamEvent) => void): Promise<AgentStoryTestResult>;
  runGuidedConversationTurnStream?(payload: GuidedConversationTurnPayload, onEvent: (event: GuidedConversationStreamEvent) => void): Promise<GuidedConversationTurnResult>;
  searchOpenings(intent: StoryIntent, runId?: string): Promise<OpeningCandidate[]>;
  confirmOpening(runId: string, openingId: string): Promise<StoryRun>;
  getNode(runId: string, nodeId: string): Promise<StoryNode>;
  choose(runId: string, nodeId: string, choiceId: string, askResponse?: AskUserResponse): Promise<StoryNode>;
  getAskUserQuestions?(runId: string, params: { phase: "pre_opening" | "pre_choice"; nodeId?: string; choiceId?: string }): Promise<AskUserRequest>;
  submitAskUserAnswer?(runId: string, params: { phase: "pre_opening" | "pre_choice"; askResponse: AskUserResponse; nodeId?: string; choiceId?: string }): Promise<StoryRun | void>;
  getBranchTree(runId: string): Promise<BranchTree>;
  startReplay(runId: string): Promise<Playthrough>;
  resumeRun(runId: string): Promise<StoryRun>;
  getPlaythroughReport(runId: string, playthroughId: string): Promise<PlaythroughReport>;
  getRun(runId: string): Promise<StoryRun | null>;
  listRuns(): Promise<StoryRun[]>;
  createRun(intent: StoryIntent, userPreamble?: string): Promise<StoryRun>;
  updateIntent(runId: string, intent: StoryIntent, userPreamble?: string): Promise<StoryRun>;
  setOpeningCandidates(runId: string, candidates: OpeningCandidate[]): Promise<StoryRun>;
  setPreviewOpening(runId: string, openingId: string): Promise<StoryRun>;
}
