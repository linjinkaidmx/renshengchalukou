// 新内核 v2 全局状态：当前 run、当前节点、账本、分支树。轻量 useState 即可，不需 reducer。

import { useCallback, useState } from "react";
import { v2Api } from "./api";
import type { GuideDraft, Ledger, StoryNode, StoryRun, TreeView } from "./types";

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
      const [{ ledger: l }, { tree: t }] = await Promise.all([
        v2Api.getLedger(created.run_id), v2Api.getTree(created.run_id),
      ]);
      setLedger(l); setTree(t);
      return created.run_id;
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
      const [{ run: fresh }, { tree: t }, { ledger: l }] = await Promise.all([
        v2Api.getRun(runId), v2Api.getTree(runId), v2Api.getLedger(runId),
      ]);
      setRun(fresh); setTree(t); setLedger(l);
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

  return { run, node, ledger, tree, busy, error, create, choose, resume, setError };
}

export { loadRunIds as listSavedRunIds };
