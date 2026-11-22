// 新内核 v2 全局状态：当前 run、开场候选、SSE 进度、蓝图、当前节点、账本、分支树。

import { useCallback, useState } from "react";
import { StreamPipelineError, v2Api } from "./api";
import type {
  BranchHistoryItem,
  BlueprintTables,
  ConfirmProgressEvent,
  GuideDraft,
  GuideIntent,
  Ledger,
  OpeningCandidate,
  StoryBlueprint,
  StoryNode,
  StoryRun,
  TreeView,
} from "./types";

const LS_KEY = "lks-core-v2-runs";

function loadRunIds(): string[] {
  try {
    return JSON.parse(localStorage.getItem(LS_KEY) || "[]") as string[];
  } catch {
    return [];
  }
}

function saveRunId(runId: string) {
  const ids = loadRunIds();
  if (!ids.includes(runId)) {
    localStorage.setItem(LS_KEY, JSON.stringify([runId, ...ids].slice(0, 30)));
  }
}

export function useV2Store() {
  const [run, setRun] = useState<StoryRun | null>(null);
  const [node, setNode] = useState<StoryNode | null>(null);
  const [ledger, setLedger] = useState<Ledger | null>(null);
  const [tree, setTree] = useState<TreeView | null>(null);
  const [openingCandidates, setOpeningCandidates] = useState<OpeningCandidate[]>([]);
  const [blueprint, setBlueprint] = useState<StoryBlueprint | null>(null);
  const [history, setHistory] = useState<BranchHistoryItem[]>([]);
  const [progress, setProgress] = useState<ConfirmProgressEvent | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const create = useCallback(async (draft: GuideDraft) => {
    setBusy(true); setError(null);
    try {
      const { run: created } = await v2Api.createRun(draft);
      const { root } = await v2Api.openStory(created.run_id);
      setRun({ ...created, status: "running" });
      setNode(root);
      saveRunId(created.run_id);
      const [{ ledger: l }, { tree: t }, { blueprint: bp }, { history: h }] = await Promise.all([
        v2Api.getLedger(created.run_id),
        v2Api.getTree(created.run_id),
        v2Api.getBlueprint(created.run_id).catch(() => ({ blueprint: null })),
        v2Api.getHistory(created.run_id).catch(() => ({ history: [] as BranchHistoryItem[] })),
      ]);
      setLedger(l); setTree(t); setBlueprint(bp); setHistory(h);
      return created.run_id;
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, []);

  const createAndPrepareOpenings = useCallback(async (draft: GuideDraft) => {
    setBusy(true); setError(null); setProgress(null);
    try {
      const { run: created } = await v2Api.createRun(draft);
      saveRunId(created.run_id);
      const { run: updated, candidates } = await v2Api.prepareOpenings(created.run_id);
      setRun(updated);
      setOpeningCandidates(candidates);
      setBlueprint(updated.blueprint ?? null);
      return created.run_id;
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, []);

  /** 入口确认后直接进故事：建 run → 一次搜索 + 流式首幕，跳过三选一开头。 */
  const quickStartFromIntent = useCallback(async (intent: GuideIntent) => {
    setBusy(true); setError(null); setProgress(null);
    try {
      const { run: created } = await v2Api.createRun(intent as unknown as GuideDraft);
      saveRunId(created.run_id);
      const { run: updated, node: first } = await v2Api.quickOpenStream(
        created.run_id,
        (ev) => {
          if (ev.event === "progress") {
            const d = ev.data as { stage?: string; progress?: number; message?: string };
            setProgress({
              stage: String(d.stage ?? "working"),
              progress: Number(d.progress ?? 0),
              message: String(d.message ?? ""),
            } as ConfirmProgressEvent);
          }
        },
      );
      setRun(updated);
      setNode(first);
      const [{ ledger: l }, { tree: t }, { blueprint: bp }, { history: h }] = await Promise.all([
        v2Api.getLedger(created.run_id),
        v2Api.getTree(created.run_id),
        v2Api.getBlueprint(created.run_id).catch(() => ({ blueprint: null })),
        v2Api.getHistory(created.run_id).catch(() => ({ history: [] as BranchHistoryItem[] })),
      ]);
      setLedger(l); setTree(t); setBlueprint(bp); setHistory(h);
      return created.run_id;
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, []);

  const createFromTablesAndPrepareOpenings = useCallback(async (tables: BlueprintTables) => {
    setBusy(true); setError(null); setProgress(null);
    try {
      const { run: created } = await v2Api.createRunFromTables(tables);
      saveRunId(created.run_id);
      const { run: updated, candidates } = await v2Api.prepareOpenings(created.run_id);
      setRun(updated);
      setOpeningCandidates(candidates);
      setBlueprint(updated.blueprint ?? null);
      return created.run_id;
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, []);

  const loadOpenings = useCallback(async (runId: string) => {
    setBusy(true); setError(null);
    try {
      const { run: r } = await v2Api.getRun(runId);
      setRun(r);
      const existing = r.blueprint?.opening_candidates ?? [];
      if (existing.length > 0) {
        setOpeningCandidates(existing);
        setBlueprint(r.blueprint ?? null);
        return existing;
      }
      const { run: updated, candidates } = await v2Api.prepareOpenings(runId);
      setRun(updated);
      setOpeningCandidates(candidates);
      setBlueprint(updated.blueprint ?? null);
      return candidates;
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, []);

  const confirmOpening = useCallback(async (runId: string, openingId: string) => {
    setBusy(true); setError(null);
    setProgress({ stage: "starting", progress: 5, message: "正在锁定定基文并启动故事收集…" });
    try {
      let result: { run: StoryRun; root: StoryNode; blueprint: StoryBlueprint | null };
      try {
        result = await v2Api.confirmOpeningStream(runId, openingId, (ev) => {
          setProgress(ev);
        });
      } catch (streamErr) {
        if (streamErr instanceof StreamPipelineError) {
          throw streamErr;
        }
        result = await v2Api.confirmOpening(runId, openingId);
      }
      setRun(result.run);
      setNode(result.root);
      setBlueprint(result.blueprint);
      const [{ ledger: l }, { tree: t }, { history: h }] = await Promise.all([
        v2Api.getLedger(runId),
        v2Api.getTree(runId),
        v2Api.getHistory(runId).catch(() => ({ history: [] as BranchHistoryItem[] })),
      ]);
      setLedger(l);
      setTree(t);
      setHistory(h);
      return result;
    } catch (e) {
      setProgress(null);
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, []);

  const refreshSideState = useCallback(async (runId: string) => {
    const [{ run: fresh }, { tree: t }, { ledger: l }, { blueprint: bp }, { history: h }] = await Promise.all([
      v2Api.getRun(runId),
      v2Api.getTree(runId),
      v2Api.getLedger(runId),
      v2Api.getBlueprint(runId).catch(() => ({ blueprint: null })),
      v2Api.getHistory(runId).catch(() => ({ history: [] as BranchHistoryItem[] })),
    ]);
    setRun(fresh); setTree(t); setLedger(l); setBlueprint(bp); setHistory(h);
    return fresh;
  }, []);

  const choose = useCallback(async (runId: string, nodeId: string, choiceId: string) => {
    setBusy(true); setError(null);
    try {
      const res = await v2Api.choose(runId, nodeId, choiceId);
      setNode(res.node);
      await refreshSideState(runId);
      return res;
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, [refreshSideState]);

  const chooseCustom = useCallback(async (runId: string, nodeId: string, customChoice: string) => {
    setBusy(true); setError(null);
    try {
      const res = await v2Api.chooseCustom(runId, nodeId, customChoice);
      setNode(res.node);
      await refreshSideState(runId);
      return res;
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, [refreshSideState]);

  const rewind = useCallback(async (runId: string, targetNodeId?: string) => {
    setBusy(true); setError(null);
    try {
      const res = await v2Api.rewind(runId, targetNodeId);
      setNode(res.node);
      setHistory(res.history || []);
      await refreshSideState(runId);
      return res;
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, [refreshSideState]);

  const resume = useCallback(async (runId: string) => {
    setBusy(true); setError(null);
    try {
      const { run: r } = await v2Api.getRun(runId);
      setRun(r);
      setBlueprint(r.blueprint ?? null);
      if (r.blueprint?.opening_candidates?.length) {
        setOpeningCandidates(r.blueprint.opening_candidates);
      }
      const [{ tree: t }, { ledger: l }, { history: h }] = await Promise.all([
        v2Api.getTree(runId),
        v2Api.getLedger(runId),
        v2Api.getHistory(runId).catch(() => ({ history: [] as BranchHistoryItem[] })),
      ]);
      setTree(t); setLedger(l); setHistory(h);
      if (r.status === "completed") {
        setNode(null);
      } else if (t.current_node_id) {
        const { node: n } = await v2Api.getNode(runId, t.current_node_id);
        setNode(n);
      }
      return r;
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, []);

  const applyCommittedNode = useCallback(async (runId: string, nextNode: StoryNode | null) => {
    if (!nextNode) {
      await resume(runId);
      return;
    }
    setBusy(true); setError(null);
    try {
      setNode(nextNode);
      await refreshSideState(runId);
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, [refreshSideState, resume]);

  return {
    run,
    node,
    ledger,
    tree,
    openingCandidates,
    blueprint,
    history,
    progress,
    busy,
    error,
    create,
    createAndPrepareOpenings,
    quickStartFromIntent,
    createFromTablesAndPrepareOpenings,
    loadOpenings,
    confirmOpening,
    choose,
    chooseCustom,
    rewind,
    resume,
    applyCommittedNode,
    setError,
  };
}

export { loadRunIds as listSavedRunIds };
