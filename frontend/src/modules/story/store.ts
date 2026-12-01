// 新内核 v2 全局状态：当前 run、开场候选、SSE 进度、蓝图、当前节点、账本、分支树。

import { useCallback, useRef, useState } from "react";
import { v2Api, type ChoiceRequest, type ChoiceResult, type GenerationEvent } from "../../shared/api";
import type {
  BranchHistoryItem,
  BlueprintTables,
  ConfirmProgressEvent,
  Ledger,
  OpeningCandidate,
  StoryBlueprint,
  StoryNode,
  StoryRun,
  TreeView,
} from "../../shared/types";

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

type PendingChoice = ChoiceRequest & { node_id: string };
type Preview = { key: string; pages: string[]; liveText?: string };
const pendingKey = (runId: string) => `lks-v2-choice:${runId}`;
function getPending(runId: string): PendingChoice | null {
  try { return JSON.parse(localStorage.getItem(pendingKey(runId)) || "null") as PendingChoice | null; }
  catch { return null; }
}
function savePending(runId: string, value: PendingChoice | null) {
  try {
    if (value) localStorage.setItem(pendingKey(runId), JSON.stringify(value));
    else localStorage.removeItem(pendingKey(runId));
  } catch { /* server also keeps the pending request */ }
}
const STAGE_MESSAGES: Record<string, string> = {
  planning: "正在规划下一段故事",
  waiting: "正在接管已启动的生成任务",
  searching: "正在检索知乎真实素材",
  digesting: "正在精读并拆分真实素材",
  materials_ready: "素材就位，正在规划情节",
  writing: "正在生成故事正文",
  validating_choices: "正在确认分支与剧情逻辑",
  ledger: "正在保存关键事实与因果账本",
  ready: "剧情已生成，正在载入",
  committing: "正在提交已生成节点",
};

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
  const [openingSelectionRequired, setOpeningSelectionRequired] = useState(false);
  const [openingGateRunId, setOpeningGateRunId] = useState<string | null>(null);
  // 开局序章：等图期间逐页大字流式呈现（后端 prologue 事件推送）
  const [openingPrologue, setOpeningPrologue] = useState<string[]>([]);

  const [preview, setPreview] = useState<Preview | null>(null);
  const actionRef = useRef(false);
  const sideVersion = useRef(0);
  const clearOpeningGate = useCallback(() => setOpeningGateRunId(null), []);

  const showEvent = useCallback((key: string, ev: GenerationEvent) => {
    if (ev.event === "progress") {
      const stage = String(ev.data.stage ?? "working");
      const rawProgress = Number(ev.data.progress ?? 0);
      setProgress((old) => {
        const previousProgress = old && Number.isFinite(old.progress) ? old.progress : 0;
        const nextProgress = Number.isFinite(rawProgress) && rawProgress > 0
          ? rawProgress
          : previousProgress;
        return {
          stage,
          progress: nextProgress,
          message: String(ev.data.message ?? STAGE_MESSAGES[stage] ?? "正在处理剧情"),
        } as ConfirmProgressEvent;
      });
    } else if (ev.event === "delta") {
      const text = typeof ev.data.text === "string" ? ev.data.text : "";
      if (!text) return;
      setProgress((old) => {
        const previousProgress = old && Number.isFinite(old.progress) ? old.progress : 0;
        return {
          stage: "writing",
          progress: Math.max(72, previousProgress),
          message: old?.stage === "writing"
            ? old.message
            : key.startsWith("opening:") ? "第一幕正文正在生成…" : "正在生成剧情正文…",
        };
      });
      setPreview((old) => {
        const current = old?.key === key ? old : { key, pages: [], liveText: "" };
        return { ...current, liveText: `${current.liveText ?? ""}${text}` };
      });
    } else if (ev.event === "pages" && Array.isArray(ev.data.pages)) {
      const pages = (ev.data.pages as unknown[]).filter((page): page is string => typeof page === "string" && Boolean(page.trim()));
      const stage = typeof ev.data.stage === "string" ? ev.data.stage : "";
      if (stage) {
        setProgress((old) => {
          const previousProgress = old && Number.isFinite(old.progress) ? old.progress : 0;
          const pageProgress = Math.min(92, 72 + pages.length * 4);
          const message = stage === "writing"
            ? key.startsWith("opening:")
              ? `第一幕正文正在生成 · 已完成 ${pages.length} 页`
              : `正文正在生成 · 已完成 ${pages.length} 页`
            : STAGE_MESSAGES[stage] ?? "正在处理剧情";
          return { stage, progress: Math.max(previousProgress, pageProgress), message };
        });
      }
      setPreview((old) => old?.key === key && old.pages.length > pages.length
        ? old
        : { key, pages, liveText: "" });
    } else if (ev.event === "prologue" && Array.isArray(ev.data.pages)) {
      const pages = (ev.data.pages as unknown[]).filter((page): page is string =>
        typeof page === "string" && page.trim().length > 0);
      // 只增不减：重连重放事件时保持已收到的较长版本
      setOpeningPrologue((old) => (old.length >= pages.length ? old : pages));
    }
  }, []);

  /** 建局即进阅读页；阅读页订阅可重连的开局生成。 */
  const quickStartFromTables = useCallback(async (
    tables: BlueprintTables,
    narrativeGap?: Record<string, unknown> | null,
    enableMinigames = true,
  ) => {
    if (actionRef.current) throw new Error("正在创建故事");
    actionRef.current = true;
    setBusy(true); setError(null); setProgress(null);
    try {
      const { run: created } = await v2Api.createRunFromTables(tables, narrativeGap, enableMinigames);
      saveRunId(created.run_id);
      setRun(created);
      return created.run_id;
    } catch (e) {
      setError(String((e as Error).message || e)); throw e;
    } finally {
      actionRef.current = false; setBusy(false);
    }
  }, []);

  const loadOpenings = useCallback(async (runId: string) => {
    if (actionRef.current) return [];
    actionRef.current = true;
    setBusy(true); setError(null);
    try {
      const { run: r } = await v2Api.getRun(runId);
      setRun(r);
      const existing = r.blueprint?.opening_candidates ?? [];
      if (r.status === "completed" || r.opening_id || r.blueprint?.selected_opening_id ||
        (r.tree?.current_node_id && r.tree.nodes[r.tree.current_node_id])) return existing;
      if (!r.intent) throw new Error("此存档没有已确认的引导信息，请返回故事存档。");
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
      actionRef.current = false; setBusy(false);
    }
  }, []);

  const confirmOpening = useCallback(async (runId: string, openingId: string) => {
    if (actionRef.current) return;
    actionRef.current = true;
    setBusy(true); setError(null);
    setProgress({ stage: "starting", progress: 5, message: "正在锁定定基文并启动故事收集…" });
    try {
      const result = await v2Api.confirmOpeningStream(runId, openingId, setProgress);
      setRun(result.run);
      setNode(result.root);
      setBlueprint(result.blueprint);
      void v2Api.getLedger(runId).then(({ ledger: l }) => setLedger(l)).catch(() => {});
      void v2Api.getTree(runId).then(({ tree: t }) => setTree(t)).catch(() => {});
      void v2Api.getHistory(runId).then(({ history: h }) => setHistory(h)).catch(() => {});
      return result;
    } catch (e) {
      setProgress(null);
      setError(String((e as Error).message || e));
      throw e;
    } finally {
      actionRef.current = false; setBusy(false);
    }
  }, []);

  const refreshSideState = useCallback((runId: string, expectedNode?: string) => {
    const version = ++sideVersion.current;
    const valid = () => sideVersion.current === version;
    // Each secondary request updates independently; none blocks reading.
    void v2Api.getRun(runId).then(({ run: fresh }) => {
      if (valid() && (!expectedNode || fresh.tree?.current_node_id === expectedNode)) {
        setRun(fresh);
        setBlueprint(fresh.blueprint ?? null);
      }
    }).catch(() => {});
    void v2Api.getTree(runId).then(({ tree: t }) => {
      if (valid() && (!expectedNode || t.current_node_id === expectedNode)) setTree(t);
    }).catch(() => {});
    void v2Api.getLedger(runId).then(({ ledger: l }) => { if (valid()) setLedger(l); }).catch(() => {});
    void v2Api.getHistory(runId).then(({ history: h }) => { if (valid()) setHistory(h); }).catch(() => {});
    if (expectedNode) {
      void v2Api.getNode(runId, expectedNode).then(({ node: n }) => {
        if (valid()) setNode((old) => old?.node_id === expectedNode ? n : old);
      }).catch(() => {});
    }
  }, []);

  const adoptRun = useCallback((fresh: StoryRun) => {
    setRun(fresh); setLedger(fresh.ledger); setBlueprint(fresh.blueprint ?? null);
    if (fresh.blueprint?.opening_candidates?.length) setOpeningCandidates(fresh.blueprint.opening_candidates);
    const id = fresh.tree?.current_node_id;
    setNode(id ? fresh.tree?.nodes[id] ?? null : null);
    return id;
  }, []);

  const performChoice = useCallback(async (runId: string, pending: PendingChoice): Promise<ChoiceResult> => {
    const key = pending.request_id;
    setPreview((old) => old?.key === key ? old : { key, pages: [] });
    savePending(runId, pending);
    const { node_id: nodeId, ...payload } = pending;
    let res: ChoiceResult;
    try {
      res = await v2Api.chooseStream(runId, nodeId, payload, (ev) => showEvent(key, ev));
    } catch (e) {
      if (String((e as Error).message || e).includes("STALE_NODE")) {
        const { run: fresh } = await v2Api.getRun(runId);
        const id = adoptRun(fresh);
        const current = id ? fresh.tree?.nodes[id] : null;
        if (current && (id !== pending.node_id || (fresh.navigation_epoch ?? 0) !== pending.navigation_epoch)
          && !fresh.pending_choice) {
          savePending(runId, null); setPreview(null);
          refreshSideState(runId, id);
          return { node: current, status: fresh.status, completed: fresh.status === "completed",
                   ending: fresh.ending_text, navigation_epoch: fresh.navigation_epoch };
        }
      }
      throw e;
    }
    setNode(res.node);
    setRun((old) => old ? { ...old, status: res.status, navigation_epoch: res.navigation_epoch ?? old.navigation_epoch,
                            pending_choice: null } : old);
    savePending(runId, null); setPreview(null);
    refreshSideState(runId, res.node.node_id);
    return res;
  }, [adoptRun, refreshSideState, showEvent]);

  const startChoice = useCallback(async (runId: string, nodeId: string, payload: { choice_id?: string; custom_choice?: string }) => {
    if (actionRef.current) return;
    actionRef.current = true; sideVersion.current += 1;
    setBusy(true); setError(null); setProgress(null);
    try {
      const previous = getPending(runId);
      const same = previous && previous.node_id === nodeId &&
        previous.choice_id === payload.choice_id && previous.custom_choice === payload.custom_choice;
      const pending: PendingChoice = same ? previous : {
        ...payload, node_id: nodeId, navigation_epoch: run?.navigation_epoch ?? 0,
        request_id: window.crypto?.randomUUID?.() ?? `choice-${Date.now()}-${Math.random().toString(16).slice(2)}`,
      };
      if (previous && !same) throw new Error("已有未完成的选择，请先继续生成或放弃后重选");
      return await performChoice(runId, pending);
    } catch (e) {
      setPreview(null);
      setError(String((e as Error).message || e));
    } finally {
      actionRef.current = false; setBusy(false);
    }
  }, [performChoice, run?.navigation_epoch]);

  const choose = useCallback((runId: string, nodeId: string, choiceId: string) =>
    startChoice(runId, nodeId, { choice_id: choiceId }), [startChoice]);
  const chooseCustom = useCallback((runId: string, nodeId: string, customChoice: string) =>
    startChoice(runId, nodeId, { custom_choice: customChoice }), [startChoice]);

  const rewind = useCallback(async (runId: string, targetNodeId?: string) => {
    if (actionRef.current) throw new Error("剧情正在生成");
    actionRef.current = true; sideVersion.current += 1;
    setBusy(true); setError(null);
    try {
      const res = await v2Api.rewind(runId, targetNodeId);
      setNode(res.node); setHistory(res.history || []); setPreview(null); savePending(runId, null);
      setRun((old) => old ? { ...old, status: res.status as StoryRun["status"], navigation_epoch: res.navigation_epoch ?? old.navigation_epoch,
                             pending_choice: null } : old);
      refreshSideState(runId, res.node.node_id);
      return res;
    } catch (e) {
      setError(String((e as Error).message || e)); throw e;
    } finally { actionRef.current = false; setBusy(false); }
  }, [refreshSideState]);

  const resume = useCallback(async (runId: string) => {
    if (actionRef.current) return;
    actionRef.current = true; sideVersion.current += 1;
    setBusy(true); setError(null); setProgress(null);
    try {
      const { run: fresh, fast_open } = await v2Api.getRun(runId);
      const id = adoptRun(fresh);
      const current = id ? fresh.tree?.nodes[id] : undefined;
      setOpeningSelectionRequired(false);
      const serverPending = fresh.pending_choice;
      let pending = getPending(runId);

      // The saved server request is authoritative, including after device changes.
      if (serverPending) {
        if (!serverPending.fingerprint?.[3]) {
          pending = { request_id: serverPending.request_id, node_id: serverPending.node_id,
            navigation_epoch: serverPending.navigation_epoch,
            choice_id: serverPending.fingerprint[1] || undefined,
            custom_choice: serverPending.fingerprint[2] || undefined };
        } else {
          // Mini-game authorization must use its own session API, never plain choose.
          pending = null;
          savePending(runId, null);
        }
      }
      if (serverPending && (!current || serverPending.node_id !== id ||
        serverPending.navigation_epoch !== (fresh.navigation_epoch ?? 0))) {
        throw new Error("存档的未完成选择与当前节点不一致，已保留原进度。");
      }
      if (serverPending && fresh.status !== "running") {
        throw new Error("存档状态与未完成选择不一致，已保留原进度。");
      }
      if (pending && current && id === pending.node_id &&
        (fresh.navigation_epoch ?? 0) === pending.navigation_epoch && fresh.status === "running") {
        await performChoice(runId, pending);
        return fresh;
      }
      if (pending && !serverPending) savePending(runId, null);

      if (fresh.status === "completed") {
        setPreview(null);
        return fresh;
      }
      if (current) {
        if (!current.narrative?.trim() && !current.pages?.some((page) => page.trim())) {
          throw new Error("当前剧情正文缺失，已保留原存档。");
        }
        setPreview(null);
        refreshSideState(runId, id);
        return fresh;
      }

      // Only resume an uncommitted root; never overwrite an existing tree.
      if (Object.keys(fresh.tree?.nodes ?? {}).length || serverPending || fresh.entered_node_ids?.length) {
        throw new Error("存档的当前剧情节点缺失，已保留原分支和选择。");
      }
      if (!fresh.intent) throw new Error("此存档没有已确认的引导信息，请返回故事存档。");
      const openingId = fresh.opening_id || fresh.blueprint?.selected_opening_id;
      if (openingId) {
        const result = await v2Api.confirmOpeningStream(runId, openingId, setProgress);
        adoptRun(result.run);
        setNode(result.root); setPreview(null);
        refreshSideState(runId, result.root.node_id);
        return result.run;
      }
      if (fresh.status === "selecting_opening" || fast_open === false ||
          Boolean(fresh.blueprint?.opening_candidates?.length)) {
        setOpeningSelectionRequired(true);
        return fresh;
      }
      if (["intent", "opening", "running"].includes(fresh.status)) {
        const key = "opening:" + runId;
        setOpeningGateRunId(runId);
        setOpeningPrologue([]);  // 新开局/重连重放前清掉上一局的序章
        setPreview({ key, pages: [] });
        const result = await v2Api.quickOpenStream(runId, (ev) => showEvent(key, ev));
        adoptRun(result.run);
        setNode(result.node);
        setPreview(null);
        if (!((result.node.speech_segments?.length ?? 0) > 0)) {
          setOpeningGateRunId(null);
        }
        refreshSideState(runId, result.node.node_id);
        return result.run;
      }
      throw new Error("当前存档状态无法继续生成，已保留原进度。");
    } catch (e) {
      setPreview(null);
      setOpeningGateRunId(null);
      setError(String((e as Error).message || e)); throw e;
    } finally { actionRef.current = false; setBusy(false); }
  }, [adoptRun, performChoice, refreshSideState, showEvent]);

  const applyCommittedNode = useCallback(async (runId: string, nextNode: StoryNode | null) => {
    if (!nextNode) { await resume(runId); return; }
    setError(null); setNode(nextNode); setPreview(null);
    setRun((old) => old ? { ...old, status: nextNode.is_ending ? "completed" : "running", pending_choice: null } : old);
    refreshSideState(runId, nextNode.node_id);
  }, [refreshSideState, resume]);

  return {
    run,
    node,
    ledger,
    tree,
    openingCandidates,
    openingSelectionRequired,
    blueprint,
    history,
    progress,
    preview,
    openingGateRunId,
    openingPrologue,
    clearOpeningGate,
    busy,
    error,
    quickStartFromTables,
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

export function forgetSavedRun(runId: string) {
  savePending(runId, null);
  const ids = loadRunIds();
  if (ids.includes(runId)) localStorage.setItem(LS_KEY, JSON.stringify(ids.filter((id) => id !== runId)));
}

export { loadRunIds as listSavedRunIds };
