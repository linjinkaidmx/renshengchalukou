// 新内核 v2 全局状态：当前 run、开场候选、SSE 进度、蓝图、当前节点、账本、分支树。

import { useCallback, useState } from "react";
import { v2Api } from "./api";
import type {
  ConfirmProgressEvent,
  GuideDraft,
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
      const [{ ledger: l }, { tree: t }, { blueprint: bp }] = await Promise.all([
        v2Api.getLedger(created.run_id),
        v2Api.getTree(created.run_id),
        v2Api.getBlueprint(created.run_id).catch(() => ({ blueprint: null })),
      ]);
      setLedger(l); setTree(t); setBlueprint(bp);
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
      } catch {
        result = await v2Api.confirmOpening(runId, openingId);
      }
      setRun(result.run);
      setNode(result.root);
      setBlueprint(result.blueprint);
      const [{ ledger: l }, { tree: t }] = await Promise.all([
        v2Api.getLedger(runId),
        v2Api.getTree(runId),
      ]);
      setLedger(l);
      setTree(t);
      return result;
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, []);

  const choose = useCallback(async (runId: string, nodeId: string, choiceId: string) => {
    setBusy(true); setError(null);
    try {
      const res = await v2Api.choose(runId, nodeId, choiceId);
      setNode(res.node);
      const [{ run: fresh }, { tree: t }, { ledger: l }, { blueprint: bp }] = await Promise.all([
        v2Api.getRun(runId),
        v2Api.getTree(runId),
        v2Api.getLedger(runId),
        v2Api.getBlueprint(runId).catch(() => ({ blueprint: null })),
      ]);
      setRun(fresh); setTree(t); setLedger(l); setBlueprint(bp);
      return res;
    } catch (e) {
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      setBusy(false);
    }
  }, []);

  const resume = useCallback(async (runId: string) => {
    setBusy(true); setError(null);
    try {
      const { run: r } = await v2Api.getRun(runId);
      setRun(r);
      setBlueprint(r.blueprint ?? null);
      if (r.blueprint?.opening_candidates?.length) {
        setOpeningCandidates(r.blueprint.opening_candidates);
      }
      const [{ tree: t }, { ledger: l }] = await Promise.all([
        v2Api.getTree(runId), v2Api.getLedger(runId),
      ]);
      setTree(t); setLedger(l);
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

  return {
    run,
    node,
    ledger,
    tree,
    openingCandidates,
    blueprint,
    progress,
    busy,
    error,
    create,
    createAndPrepareOpenings,
    loadOpenings,
    confirmOpening,
    choose,
    resume,
    setError,
  };
}

export { loadRunIds as listSavedRunIds };
