import { useCallback, useEffect, useMemo, useReducer, useState, type ReactNode } from "react";
import { DemoAdapter } from "../../adapters/DemoAdapter";
import { StoryWeaverAdapter } from "../../adapters/StoryWeaverAdapter";
import type { StoryAdapter } from "../../adapters/StoryAdapter";
import type { AskUserResponse } from "../ask/askUser.types";
import { StoryContext, type StoryContextValue, type StoreState } from "./story.context";
import type { StoryIntent, IntentAnswers } from "../intent/intent.types";
import type { OpeningCandidate, StoryRun } from "./story.types";
import { DEFAULT_INTENT_ANSWERS } from "../intent/intent.types";
import { loadAppState, saveAppState } from "../../persistence/localStorage";

type Action =
  | { type: "UPSERT_RUN"; run: StoryRun }
  | { type: "SET_RUNS"; runs: StoryRun[] }
  | { type: "SET_ACTIVE"; runId: string | null }
  | { type: "SET_WIZARD"; wizard: IntentAnswers }
  | { type: "SET_EDITING"; runId: string | null }
  | { type: "PERSISTENCE_ERROR"; error: string | null }
  | { type: "BACKEND_ERROR"; error: string | null };

function reducer(state: StoreState, action: Action): StoreState {
  switch (action.type) {
    case "UPSERT_RUN": {
      const runs = state.runs.filter((item) => item.run_id !== action.run.run_id);
      runs.push(action.run);
      runs.sort((a, b) => b.updated_at.localeCompare(a.updated_at));
      return { ...state, runs };
    }
    case "SET_RUNS":
      return { ...state, runs: [...action.runs].sort((a, b) => b.updated_at.localeCompare(a.updated_at)), backendError: null };
    case "SET_ACTIVE": return { ...state, activeRunId: action.runId };
    case "SET_WIZARD": return { ...state, wizard: action.wizard };
    case "SET_EDITING": return { ...state, editingRunId: action.runId };
    case "PERSISTENCE_ERROR": return { ...state, persistenceError: action.error };
    case "BACKEND_ERROR": return { ...state, backendError: action.error };
    default: return state;
  }
}

export function StoryProvider({ children }: { children: ReactNode }) {
  const initial = useMemo(() => loadAppState(), []);
  const adapter = useMemo<StoryAdapter>(
    // API is the default. Synthetic data is only used when demo mode is explicitly selected.
    () => import.meta.env.VITE_STORY_MODE === "demo" ? new DemoAdapter() : new StoryWeaverAdapter(),
    [],
  );
  const [state, dispatch] = useReducer(reducer, {
    runs: initial.state.runs.filter((run) => run.mode === adapter.mode),
    activeRunId: initial.state.active_run_id,
    wizard: initial.state.wizard ?? { ...DEFAULT_INTENT_ANSWERS },
    editingRunId: initial.state.editing_run_id,
    persistenceError: initial.error,
    backendError: null,
  });
  const [persistenceEnabled, setPersistenceEnabled] = useState(!initial.error);

  useEffect(() => {
    if (adapter.mode === "demo") adapter.hydrate?.(state.runs);
  }, [adapter, state.runs]);

  useEffect(() => {
    if (adapter.mode !== "api") return;
    let cancelled = false;
    adapter.listRuns()
      .then((runs) => { if (!cancelled) dispatch({ type: "SET_RUNS", runs }); })
      .catch((reason) => {
        if (!cancelled) dispatch({ type: "BACKEND_ERROR", error: reason instanceof Error ? reason.message : "无法从 FastAPI 恢复真实故事存档。" });
      });
    return () => { cancelled = true; };
  }, [adapter]);

  useEffect(() => {
    if (!persistenceEnabled) return;
    try {
      saveAppState({ schema_version: 1, runs: state.runs, active_run_id: state.activeRunId, wizard: state.wizard, editing_run_id: state.editingRunId });
      if (state.persistenceError) dispatch({ type: "PERSISTENCE_ERROR", error: null });
    } catch {
      dispatch({ type: "PERSISTENCE_ERROR", error: "浏览器未能写入本地存档，请检查存储空间或浏览器设置。" });
    }
  }, [state.runs, state.activeRunId, state.wizard, state.editingRunId, state.persistenceError, persistenceEnabled]);

  const upsert = useCallback((run: StoryRun) => dispatch({ type: "UPSERT_RUN", run }), []);
  const persistRun = useCallback((run: StoryRun, activeRunId: string | null = state.activeRunId, editingRunId: string | null = state.editingRunId) => {
    setPersistenceEnabled(true);
    const runs = state.runs.filter((item) => item.run_id !== run.run_id);
    runs.push(run);
    runs.sort((a, b) => b.updated_at.localeCompare(a.updated_at));
    try {
      saveAppState({ schema_version: 1, runs, active_run_id: activeRunId, wizard: state.wizard, editing_run_id: editingRunId });
      dispatch({ type: "PERSISTENCE_ERROR", error: null });
    } catch {
      dispatch({ type: "PERSISTENCE_ERROR", error: "浏览器未能写入本地存档，请检查存储空间或浏览器设置。" });
    }
    upsert(run);
    if (activeRunId !== state.activeRunId) dispatch({ type: "SET_ACTIVE", runId: activeRunId });
    if (editingRunId !== state.editingRunId) dispatch({ type: "SET_EDITING", runId: editingRunId });
  }, [state.runs, state.activeRunId, state.wizard, state.editingRunId, upsert]);

  const createRun = useCallback(async (intent: StoryIntent, userPreamble?: string) => {
    const run = await adapter.createRun(intent, userPreamble);
    persistRun(run, run.run_id, null);
    return run;
  }, [adapter, persistRun]);
  const persistAgentRun = useCallback((run: StoryRun) => {
    persistRun(run, run.run_id, null);
    return run;
  }, [persistRun]);
  const updateIntent = useCallback(async (runId: string, intent: StoryIntent, userPreamble?: string) => {
    const run = await adapter.updateIntent(runId, intent, userPreamble);
    persistRun(run, runId, null);
    return run;
  }, [adapter, persistRun]);
  const setOpeningCandidates = useCallback(async (runId: string, candidates: OpeningCandidate[]) => {
    const run = await adapter.setOpeningCandidates(runId, candidates);
    persistRun(run);
    return run;
  }, [adapter, persistRun]);
  const setPreviewOpening = useCallback(async (runId: string, openingId: string) => {
    const run = await adapter.setPreviewOpening(runId, openingId);
    persistRun(run);
    return run;
  }, [adapter, persistRun]);
  const confirmOpening = useCallback(async (runId: string, openingId: string) => {
    const run = await adapter.confirmOpening(runId, openingId);
    persistRun(run, runId);
    return run;
  }, [adapter, persistRun]);
  const choose = useCallback(async (runId: string, nodeId: string, choiceId: string, askResponse?: AskUserResponse) => {
    await adapter.choose(runId, nodeId, choiceId, askResponse);
    const run = await adapter.getRun(runId);
    if (!run) throw new Error("故事存档不存在。");
    persistRun(run, runId);
    return run;
  }, [adapter, persistRun]);
  const startReplay = useCallback(async (runId: string) => {
    await adapter.startReplay(runId);
    const run = await adapter.getRun(runId);
    if (!run) throw new Error("故事存档不存在。");
    persistRun(run, runId);
    return run;
  }, [adapter, persistRun]);
  const resumeRun = useCallback(async (runId: string) => {
    const run = await adapter.resumeRun(runId);
    persistRun(run, runId);
    return run;
  }, [adapter, persistRun]);
  const getRun = useCallback((runId: string) => adapter.getRun(runId), [adapter]);
  const getNode = useCallback((runId: string, nodeId: string) => adapter.getNode(runId, nodeId), [adapter]);
  const getReport = useCallback((runId: string, playthroughId: string) => adapter.getPlaythroughReport(runId, playthroughId), [adapter]);

  const value: StoryContextValue = {
    state, adapter,
    setWizard: (wizard) => { setPersistenceEnabled(true); dispatch({ type: "SET_WIZARD", wizard }); },
    setEditingRunId: (runId) => { setPersistenceEnabled(true); dispatch({ type: "SET_EDITING", runId }); },
    setActiveRunId: (runId) => { setPersistenceEnabled(true); dispatch({ type: "SET_ACTIVE", runId }); },
    resetWizard: () => { setPersistenceEnabled(true); dispatch({ type: "SET_WIZARD", wizard: { ...DEFAULT_INTENT_ANSWERS } }); dispatch({ type: "SET_EDITING", runId: null }); },
    createRun, persistAgentRun, updateIntent, setOpeningCandidates, setPreviewOpening, confirmOpening, choose, startReplay, resumeRun, getRun, getNode, getReport,
  };
  return <StoryContext.Provider value={value}>{children}</StoryContext.Provider>;
}
