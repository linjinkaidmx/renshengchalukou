import { createContext } from "react";
import type { StoryAdapter } from "../../adapters/StoryAdapter";
import type { AskUserResponse } from "../ask/askUser.types";
import type { StoryIntent, IntentAnswers } from "../intent/intent.types";
import type { OpeningCandidate, PlaythroughReport, StoryNode, StoryRun } from "./story.types";

export interface StoreState {
  runs: StoryRun[];
  activeRunId: string | null;
  wizard: IntentAnswers;
  editingRunId: string | null;
  persistenceError: string | null;
  backendError: string | null;
}

export interface StoryContextValue {
  state: StoreState;
  adapter: StoryAdapter;
  setWizard: (wizard: IntentAnswers) => void;
  setEditingRunId: (runId: string | null) => void;
  setActiveRunId: (runId: string | null) => void;
  resetWizard: () => void;
  createRun: (intent: StoryIntent, userPreamble?: string) => Promise<StoryRun>;
  persistAgentRun: (run: StoryRun) => StoryRun;
  updateIntent: (runId: string, intent: StoryIntent, userPreamble?: string) => Promise<StoryRun>;
  setOpeningCandidates: (runId: string, candidates: OpeningCandidate[]) => Promise<StoryRun>;
  setPreviewOpening: (runId: string, openingId: string) => Promise<StoryRun>;
  confirmOpening: (runId: string, openingId: string) => Promise<StoryRun>;
  choose: (runId: string, nodeId: string, choiceId: string, askResponse?: AskUserResponse) => Promise<StoryRun>;
  startReplay: (runId: string) => Promise<StoryRun>;
  resumeRun: (runId: string) => Promise<StoryRun>;
  getRun: (runId: string) => Promise<StoryRun | null>;
  getNode: (runId: string, nodeId: string) => Promise<StoryNode>;
  getReport: (runId: string, playthroughId: string) => Promise<PlaythroughReport>;
}

export const StoryContext = createContext<StoryContextValue | null>(null);
