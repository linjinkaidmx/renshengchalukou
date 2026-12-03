// 分支地图：宣纸青绿交互式命运分岔图 + 节点详情卷宗面板（支持主线/旁支/未走岔路区分、回看与一键回退重选）。

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { v2Api } from "../../shared/api";
import { hideBrokenImg } from "../../shared/imgFallback";
import { StoryRecovery } from "./StoryRecovery";
import {
  buildBranchTreeLayout,
  getAncestorIds,
  type PositionedGhostChoice,
  type TreeNodeStatus,
} from "./treeLayout";
import { useV2Store } from "./store";
import { clearEndingRevealed, ENDING_DIRECT_STATE } from "./endingRevealState";
import type { BranchHistoryItem, Choice, StoryNode, StoryRun, TreeView } from "../../shared/types";
import "./TreePage.css";

const SCENE_MARK_RE = /---SCENE:[^-\n]{1,40}---/g;
const MIN_ZOOM = 0.65;
const MAX_ZOOM = 1.3;
const ZOOM_STEP = 0.15;

function cleanNarrativeExcerpt(raw?: string | null, maxLen = 170): string {
  const cleaned = (raw || "")
    .replace(SCENE_MARK_RE, "")
    .replace(/\s+/g, " ")
    .trim();
  if (!cleaned) return "";
  return cleaned.length > maxLen ? `${cleaned.slice(0, maxLen)}…` : cleaned;
}

function validVisualUrl(url?: string | null): string | null {
  if (!url || url.startsWith("placeholder://")) return null;
  return url;
}

function statusBadgeLabel(status: TreeNodeStatus, isEnding: boolean): string {
  if (status === "current") return isEnding ? "终章所在" : "此刻所在";
  if (status === "main") return "主线";
  if (status === "prefetched") return "⚡ 预生成";
  return "曾探旁支";
}

export function V2TreePage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const { tree: storeTree } = useV2Store();

  const initialTree = storeTree && storeTree.run_id === runId ? storeTree : null;
  const [tree, setTree] = useState<TreeView | null>(initialTree);
  const [history, setHistory] = useState<BranchHistoryItem[]>([]);
  const [run, setRun] = useState<StoryRun | null>(null);
  const [loading, setLoading] = useState(!initialTree);
  const [error, setError] = useState<string | null>(null);
  const [loadKey, setLoadKey] = useState(0);

  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(
    initialTree?.current_node_id ?? initialTree?.root_id ?? null,
  );
  const [focusedGhost, setFocusedGhost] = useState<PositionedGhostChoice | null>(null);
  const [showUnexplored, setShowUnexplored] = useState(true);
  const [zoom, setZoom] = useState(1);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const viewportRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!runId) return;
    let alive = true;
    void (async () => {
      try {
        const [treeRes, histRes, runRes] = await Promise.all([
          v2Api.getTree(runId),
          v2Api.getHistory(runId).catch(() => null),
          v2Api.getRun(runId).catch(() => null),
        ]);
        if (!alive) return;
        setTree(treeRes.tree);
        if (histRes?.history) setHistory(histRes.history);
        if (runRes?.run) setRun(runRes.run);
        setSelectedNodeId((prev) =>
          prev && treeRes.tree.nodes[prev]
            ? prev
            : treeRes.tree.current_node_id || treeRes.tree.root_id || null,
        );
        setError(null);
      } catch (err) {
        if (!alive) return;
        setError(err instanceof Error ? err.message : "分支地图加载失败，请重试");
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [runId, loadKey]);

  const layout = useMemo(
    () => (tree ? buildBranchTreeLayout(tree, { showUnexplored, enteredNodeIds: run?.entered_node_ids }) : null),
    [tree, showUnexplored, run?.entered_node_ids],
  );

  const historyById = useMemo(
    () => new Map(history.map((item) => [item.node_id, item])),
    [history],
  );

  const runNodesById = useMemo<Record<string, StoryNode>>(
    () => run?.tree?.nodes ?? {},
    [run?.tree?.nodes],
  );

  const activeSelectedId =
    selectedNodeId && tree?.nodes[selectedNodeId]
      ? selectedNodeId
      : tree?.current_node_id || tree?.root_id || null;

  const highlightedAncestors = useMemo(
    () => (tree && activeSelectedId ? getAncestorIds(tree, activeSelectedId) : new Set<string>()),
    [tree, activeSelectedId],
  );

  const focusNodeInViewport = useCallback(
    (targetId: string | null) => {
      if (!targetId || !layout || !viewportRef.current) return;
      const pos = layout.nodes.find((n) => n.nodeId === targetId);
      if (!pos) return;
      const vp = viewportRef.current;
      const targetLeft = Math.max(0, (pos.x + pos.width / 2) * zoom - vp.clientWidth / 2);
      const targetTop = Math.max(0, (pos.y + pos.height / 2) * zoom - vp.clientHeight / 2);
      vp.scrollTo?.({ left: targetLeft, top: targetTop, behavior: "smooth" });
    },
    [layout, zoom],
  );

  const handleRetry = () => {
    setError(null);
    setLoading(true);
    setLoadKey((k) => k + 1);
  };

  const onRewindHere = async (nodeId: string) => {
    if (busyId) return;
    setBusyId(nodeId);
    setActionError(null);
    try {
      await v2Api.rewind(runId, nodeId);
      clearEndingRevealed(runId);
      nav(`/v2/story/${encodeURIComponent(runId)}`);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "回退失败，请稍后重试");
    } finally {
      setBusyId(null);
    }
  };

  const isCompleted = run?.status === "completed";
  const backTarget = isCompleted
    ? `/v2/ending/${encodeURIComponent(runId)}`
    : `/v2/story/${encodeURIComponent(runId)}`;
  const navigateBack = () =>
    nav(backTarget, isCompleted ? { state: ENDING_DIRECT_STATE } : undefined);

  if (error || loading || !tree || !layout) {
    return (
      <main className="v2-page is-xuan-theme is-loading-stage">
        <StoryRecovery
          busy={loading && !error}
          error={error}
          busyTitle="正在展开分支地图"
          errorTitle="暂时无法读取分支地图"
          errorMessage="未能加载当前故事的分支脉络，可以重试或回到故事继续。"
          busyActionLabel="正在加载脉络…"
          retryLabel="重新加载分支地图"
          onRetry={handleRetry}
          onBack={navigateBack}
        />
      </main>
    );
  }

  const getActLabel = (node: TreeView["nodes"][string]): string => {
    if (node.is_ending) return `第 ${node.depth + 1} 幕 · 终章`;
    if (node.depth === 0) return "第 1 幕 · 开局";
    const hist = historyById.get(node.node_id);
    return hist?.time_marker || `第 ${node.depth + 1} 幕`;
  };

  const getNodeTitle = (node: TreeView["nodes"][string]): string => {
    if (node.chosen_from_label?.trim()) return node.chosen_from_label.trim();
    if (node.depth === 0) return run?.title?.trim() || "开局定基文";
    const hist = historyById.get(node.node_id);
    if (hist?.summary?.trim()) return hist.summary.trim();
    return node.is_ending ? "抵达终章" : `第 ${node.depth + 1} 幕岔路`;
  };

  const getNodeSnippet = (nodeId: string): string => {
    const hist = historyById.get(nodeId);
    if (hist?.summary?.trim()) return hist.summary.trim();
    const fullNode = runNodesById[nodeId];
    return cleanNarrativeExcerpt(
      fullNode?.narrative || fullNode?.pages?.[0] || hist?.narrative,
      150,
    );
  };

  const getNodeCover = (nodeId: string): string | null => {
    const fullNode = runNodesById[nodeId];
    const hist = historyById.get(nodeId);
    return (
      validVisualUrl(fullNode?.visual?.background?.url) ??
      validVisualUrl(hist?.visual?.background?.url) ??
      null
    );
  };

  const selectedPos = activeSelectedId
    ? layout.nodes.find((n) => n.nodeId === activeSelectedId) ?? layout.nodes[0]
    : layout.nodes[0];
  const selectedNode = selectedPos?.node ?? null;
  const selectedIsCurrent = selectedPos?.status === "current";
  const selectedOnMain = Boolean(selectedPos && layout.mainPathIds.has(selectedPos.nodeId));
  const selectedUnvisited = selectedPos?.status === "prefetched";
  const selectedCover = selectedPos && !selectedUnvisited ? getNodeCover(selectedPos.nodeId) : null;
  const selectedExcerpt = selectedPos && !selectedUnvisited ? getNodeSnippet(selectedPos.nodeId) : "";

  const childrenOfSelected = selectedPos && !selectedUnvisited
    ? layout.nodes.filter((n) => n.parentId === selectedPos.nodeId)
    : [];

  const matchExploredChildForChoice = (choice: Choice) =>
    childrenOfSelected.find(
      (child) =>
        (child.node.choice_id_from && child.node.choice_id_from === choice.choice_id) ||
        (child.node.chosen_from_label &&
          choice.label &&
          child.node.chosen_from_label.trim() === choice.label.trim()),
    );

  const selectedChoices = (selectedUnvisited ? [] : (selectedNode?.choices ?? [])).filter((choice) => {
    const reserved = new Set(
      (selectedNode?.choices ?? [])
        .map((c) => c.minigame?.failure_choice_id)
        .filter((id): id is string => Boolean(id)),
    );
    return !reserved.has(choice.choice_id);
  });

  const extraCustomChildren = childrenOfSelected.filter(
    (child) =>
      child.node.is_custom_choice &&
      !selectedChoices.some(
        (c) =>
          c.choice_id === child.node.choice_id_from ||
          c.label.trim() === (child.node.chosen_from_label || "").trim(),
      ),
  );

  const cleanStoryTitle = (run?.share_title || run?.title || "").replace(/^[《「]|[》」]$/g, "");

  return (
    <main className="v2-page is-xuan-theme v2-tree-page">
      <header className="v2-topbar v2-tree-topbar">
        <div className="v2-tree-topbar-left">
          <button
            type="button"
            className="v2-tree-back-btn"
            onClick={navigateBack}
          >
            {isCompleted ? "← 回到结局" : "← 回到故事"}
          </button>
          <div className="v2-tree-heading-wrap">
            <h1 className="v2-tree-page-title">分支地图</h1>
            {cleanStoryTitle && (
              <span className="v2-tree-story-name">《{cleanStoryTitle}》</span>
            )}
          </div>
          <div className="v2-tree-stat-pills" aria-label="分支统计">
            <span className="v2-tree-stat-pill">主线 {layout.stats.mainLength} 幕</span>
            <span className="v2-tree-stat-pill">已探 {layout.stats.exploredCount} 节点</span>
            {layout.stats.abandonedCount > 0 && (
              <span className="v2-tree-stat-pill is-gold">
                旁支 {layout.stats.abandonedCount} 处
              </span>
            )}
            {layout.stats.unexploredCount > 0 && (
              <span className="v2-tree-stat-pill">
                未走岔路 {layout.stats.unexploredCount} 条
              </span>
            )}
          </div>
        </div>

        <div className="v2-tree-topbar-right">
          {layout.stats.unexploredCount > 0 && (
            <button
              type="button"
              className={`v2-tree-toggle-btn ${showUnexplored ? "is-on" : ""}`}
              aria-pressed={showUnexplored}
              onClick={() => {
                setShowUnexplored((v) => !v);
                setFocusedGhost(null);
              }}
            >
              <span aria-hidden="true">◇</span>
              <span>{showUnexplored ? "隐藏未走岔路" : "显示未走岔路"}</span>
            </button>
          )}
          <button
            type="button"
            className="v2-link"
            onClick={() => nav(`/v2/ledger/${encodeURIComponent(runId)}`)}
          >
            故事账本
          </button>
          <button type="button" className="v2-link" onClick={() => nav("/v2")}>
            首页
          </button>
        </div>
      </header>

      <div className="v2-tree-workspace">
        {/* 左侧：宣纸青绿交互式分支路径画布 */}
        <section className="v2-tree-stage-card" aria-label="故事分支路径图">
          <div className="v2-tree-stage-toolbar">
            <div className="v2-tree-legend" aria-label="节点图例">
              <span className="v2-tree-legend-item">
                <i className="v2-tree-legend-dot is-main" aria-hidden="true" />
                <span>当前主线</span>
              </span>
              <span className="v2-tree-legend-item">
                <i className="v2-tree-legend-dot is-current" aria-hidden="true" />
                <span>此刻所在</span>
              </span>
              <span className="v2-tree-legend-item">
                <i className="v2-tree-legend-dot is-abandoned" aria-hidden="true" />
                <span>曾探旁支</span>
              </span>
              {showUnexplored && layout.stats.unexploredCount > 0 && (
                <span className="v2-tree-legend-item">
                  <i className="v2-tree-legend-dot is-ghost" aria-hidden="true" />
                  <span>未走岔路</span>
                </span>
              )}
            </div>

            <div className="v2-tree-zoom-group" aria-label="画布视图控制">
              <button
                type="button"
                className="v2-tree-tool-btn"
                aria-label="缩小地图"
                disabled={zoom <= MIN_ZOOM}
                onClick={() => setZoom((z) => Math.max(MIN_ZOOM, Number((z - ZOOM_STEP).toFixed(2))))}
              >
                −
              </button>
              <span className="v2-tree-zoom-pct">{Math.round(zoom * 100)}%</span>
              <button
                type="button"
                className="v2-tree-tool-btn"
                aria-label="放大地图"
                disabled={zoom >= MAX_ZOOM}
                onClick={() => setZoom((z) => Math.min(MAX_ZOOM, Number((z + ZOOM_STEP).toFixed(2))))}
              >
                +
              </button>
              <button
                type="button"
                className="v2-tree-tool-btn"
                onClick={() => setZoom(1)}
              >
                重置
              </button>
              <button
                type="button"
                className="v2-tree-tool-btn is-accent"
                onClick={() => {
                  const curId = tree.current_node_id || tree.root_id;
                  setSelectedNodeId(curId);
                  setFocusedGhost(null);
                  focusNodeInViewport(curId);
                }}
              >
                定位当前
              </button>
            </div>
          </div>

          <div ref={viewportRef} className="v2-tree-viewport">
            <div
              className="v2-tree-scale-box"
              style={{
                width: Math.ceil(layout.width * zoom),
                height: Math.ceil(layout.height * zoom),
              }}
            >
              <div
                className="v2-tree-canvas"
                style={{
                  width: layout.width,
                  height: layout.height,
                  transform: `scale(${zoom})`,
                }}
              >
                <svg
                  className="v2-tree-edges-svg"
                  viewBox={`0 0 ${layout.width} ${layout.height}`}
                  aria-hidden="true"
                >
                  <defs>
                    <linearGradient
                      id="v2TreeMainGrad"
                      gradientUnits="userSpaceOnUse"
                      x1="0"
                      y1="0"
                      x2="0"
                      y2={layout.height}
                    >
                      <stop offset="0%" stopColor="#1f5651" />
                      <stop offset="100%" stopColor="#b88946" />
                    </linearGradient>
                  </defs>

                  {layout.edges.map((edge) => {
                    const isHighlighted =
                      edge.kind === "ghost"
                        ? focusedGhost?.key === edge.toId
                        : highlightedAncestors.has(edge.fromId) &&
                          highlightedAncestors.has(edge.toId);
                    return (
                      <path
                        key={edge.key}
                        d={edge.path}
                        className={`v2-tree-edge is-${edge.kind} ${isHighlighted ? "is-highlighted" : ""}`}
                      />
                    );
                  })}

                  {layout.nodes.map((n) => {
                    const highlighted = highlightedAncestors.has(n.nodeId);
                    const cls = `v2-tree-edge-dot ${n.status === "abandoned" ? "is-abandoned" : ""} ${highlighted ? "is-highlighted" : ""}`;
                    return (
                      <g key={`dots-${n.nodeId}`}>
                        {n.parentId && (
                          <circle cx={n.x + n.width / 2} cy={n.y} r={3.5} className={cls} />
                        )}
                        {(n.exploredChildCount > 0 || (showUnexplored && n.unexploredChoiceCount > 0)) && (
                          <circle
                            cx={n.x + n.width / 2}
                            cy={n.y + n.height}
                            r={3.5}
                            className={cls}
                          />
                        )}
                      </g>
                    );
                  })}
                </svg>

                {layout.nodes.map((pos) => {
                  const isSelected = pos.nodeId === activeSelectedId;
                  const actLabel = getActLabel(pos.node);
                  const title = getNodeTitle(pos.node);
                  const snippet = pos.status === "prefetched" ? "这条路还没走过" : getNodeSnippet(pos.nodeId);
                  return (
                    <button
                      key={pos.nodeId}
                      type="button"
                      className={`v2-tree-map-node is-${pos.status} ${isSelected ? "is-selected" : ""}`}
                      style={{
                        left: pos.x,
                        top: pos.y,
                        width: pos.width,
                        height: pos.height,
                      }}
                      aria-pressed={isSelected}
                      aria-label={`${actLabel}：${title}`}
                      onClick={() => {
                        setSelectedNodeId(pos.nodeId);
                        setFocusedGhost(null);
                        setActionError(null);
                      }}
                    >
                      <div className="v2-tree-node-head">
                        <span className="v2-tree-act-label">{actLabel}</span>
                        <span className="v2-tree-node-badges">
                          {pos.node.is_custom_choice && (
                            <span className="v2-tree-status-tag is-custom">自选</span>
                          )}
                          {pos.node.is_ending && pos.status !== "current" && (
                            <span className="v2-tree-status-tag is-ending">结局</span>
                          )}
                          <span className={`v2-tree-status-tag is-${pos.status}`}>
                            {statusBadgeLabel(pos.status, pos.node.is_ending)}
                          </span>
                        </span>
                      </div>

                      <p className="v2-tree-node-title" title={title}>
                        {title}
                      </p>

                      <div className="v2-tree-node-foot">
                        <span className="v2-tree-node-snippet">
                          {snippet || (pos.node.depth === 0 ? "故事起点" : "点击右侧查看详情与回退")}
                        </span>
                        {pos.unexploredChoiceCount > 0 && (
                          <span className="v2-tree-node-fork-count">
                            +{pos.unexploredChoiceCount} 岔路
                          </span>
                        )}
                      </div>
                    </button>
                  );
                })}

                {layout.ghosts.map((ghost) => {
                  const isHighlighted = focusedGhost?.key === ghost.key;
                  return (
                    <button
                      key={ghost.key}
                      type="button"
                      className={`v2-tree-ghost-chip ${isHighlighted ? "is-highlighted" : ""}`}
                      style={{
                        left: ghost.x,
                        top: ghost.y,
                        width: ghost.width,
                        height: ghost.height,
                      }}
                      title={`未走岔路：${ghost.choice.label}`}
                      aria-label={`未走岔路：${ghost.choice.label}`}
                      onClick={() => {
                        setSelectedNodeId(ghost.parentId);
                        setFocusedGhost(ghost);
                        setActionError(null);
                      }}
                    >
                      <span className="v2-tree-ghost-diamond" aria-hidden="true">◇</span>
                      <span className="v2-tree-ghost-label">{ghost.choice.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        </section>

        {/* 右侧：节点详情卷宗面板 */}
        {selectedPos && selectedNode && (
          <aside className="v2-tree-inspector" aria-label="节点详情与回退操作">
            <div className="v2-tree-inspector-scroll">
              {selectedCover && (
                <div className="v2-tree-inspector-cover">
                  <img src={selectedCover} alt="" onError={hideBrokenImg} />
                  <div className="v2-tree-inspector-cover-badges">
                    <span className="v2-tree-cover-pill">{getActLabel(selectedNode)}</span>
                    <span className={`v2-tree-status-tag is-${selectedPos.status}`}>
                      {statusBadgeLabel(selectedPos.status, selectedNode.is_ending)}
                    </span>
                  </div>
                </div>
              )}

              <div className="v2-tree-inspector-head">
                <div className="v2-tree-inspector-eyebrow">
                  {!selectedCover && (
                    <>
                      <span>{getActLabel(selectedNode)}</span>
                      <span className={`v2-tree-status-tag is-${selectedPos.status}`}>
                        {statusBadgeLabel(selectedPos.status, selectedNode.is_ending)}
                      </span>
                    </>
                  )}
                  {selectedNode.is_custom_choice && (
                    <span className="v2-tree-status-tag is-custom">自定义抉择</span>
                  )}
                  {selectedNode.prefetched && !selectedUnvisited && (
                    <span className="v2-tree-status-tag is-prefetched">⚡ 预生成命中</span>
                  )}
                </div>
                <h2 className="v2-tree-inspector-title">
                  {selectedNode.depth === 0
                    ? getNodeTitle(selectedNode)
                    : `抉择：「${getNodeTitle(selectedNode)}」`}
                </h2>
              </div>

              {focusedGhost && focusedGhost.parentId === selectedPos.nodeId && (
                <div className="v2-tree-ghost-callout" role="status">
                  想探访未走岔路 <strong>「{focusedGhost.choice.label}」</strong>？
                  {selectedIsCurrent
                    ? "当前正停留在此节点，可直接返回故事选择该路线。"
                    : "点击下方「回退至此节点重选」，即可重新踏上这条分支。"}
                </div>
              )}

              {selectedExcerpt && (
                <div className="v2-tree-inspector-section">
                  <h3 className="v2-tree-inspector-label">本幕剧情片段</h3>
                  <p className="v2-tree-inspector-excerpt">{selectedExcerpt}</p>
                </div>
              )}

              {(selectedChoices.length > 0 || extraCustomChildren.length > 0) && (
                <div className="v2-tree-inspector-section">
                  <h3 className="v2-tree-inspector-label">
                    此处的岔路选择（{selectedChoices.length + extraCustomChildren.length}）
                  </h3>
                  <ul className="v2-tree-choice-list">
                    {selectedChoices.map((choice) => {
                      const matchedChild = matchExploredChildForChoice(choice);
                      const isUnvisitedChild = matchedChild?.status === "prefetched";
                      const isMainChild = Boolean(
                        matchedChild && layout.mainPathIds.has(matchedChild.nodeId),
                      );
                      const isFocused =
                        focusedGhost?.parentId === selectedPos.nodeId &&
                        focusedGhost.choice.choice_id === choice.choice_id;
                      const rowCls = [
                        "v2-tree-choice-row",
                        isMainChild
                          ? "is-taken-main"
                          : matchedChild && !isUnvisitedChild
                            ? "is-taken-branch"
                            : "",
                        isFocused ? "is-focused-ghost" : "",
                      ]
                        .filter(Boolean)
                        .join(" ");
                      return (
                        <li key={choice.choice_id} className={rowCls}>
                          <div className="v2-tree-choice-row-top">
                            <span className="v2-tree-choice-row-text">{choice.label}</span>
                            <span
                              className={`v2-tree-status-tag ${
                                isMainChild
                                  ? "is-main"
                                  : isUnvisitedChild
                                    ? "is-prefetched"
                                    : matchedChild
                                      ? "is-abandoned"
                                      : "is-custom"
                              }`}
                            >
                              {isMainChild
                                ? "✓ 主线已选"
                                : isUnvisitedChild
                                  ? "◇ 未走 · 已就绪"
                                  : matchedChild
                                    ? "↺ 曾探此路"
                                    : "◇ 未走"}
                            </span>
                          </div>
                          {choice.hint && (
                            <span className="v2-tree-choice-row-hint">{choice.hint}</span>
                          )}
                          {matchedChild && (
                            <button
                              type="button"
                              className="v2-tree-choice-jump"
                              onClick={() => {
                                setSelectedNodeId(matchedChild.nodeId);
                                setFocusedGhost(null);
                                focusNodeInViewport(matchedChild.nodeId);
                              }}
                            >
                              定位到后续节点 →
                            </button>
                          )}
                        </li>
                      );
                    })}

                    {extraCustomChildren.map((child) => {
                      const isMainChild = layout.mainPathIds.has(child.nodeId);
                      return (
                        <li
                          key={child.nodeId}
                          className={`v2-tree-choice-row ${isMainChild ? "is-taken-main" : "is-taken-branch"}`}
                        >
                          <div className="v2-tree-choice-row-top">
                            <span className="v2-tree-choice-row-text">
                              {child.node.chosen_from_label || "自定义分支"}
                            </span>
                            <span className="v2-tree-status-tag is-custom">
                              {isMainChild ? "✓ 自选主线" : "↺ 自选旁支"}
                            </span>
                          </div>
                          <button
                            type="button"
                            className="v2-tree-choice-jump"
                            onClick={() => {
                              setSelectedNodeId(child.nodeId);
                              setFocusedGhost(null);
                              focusNodeInViewport(child.nodeId);
                            }}
                          >
                            定位到后续节点 →
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}
            </div>

            <div className="v2-tree-inspector-actions">
              {actionError && (
                <p className="v2-tree-action-error" role="alert">
                  {actionError}
                </p>
              )}

              {selectedUnvisited ? (
                selectedNode.parent_id && (
                  <button
                    type="button"
                    className="v2-tree-action-primary"
                    disabled={Boolean(busyId)}
                    onClick={() => {
                      const parentId = selectedNode.parent_id;
                      if (!parentId) return;
                      if (parentId === tree.current_node_id) navigateBack();
                      else void onRewindHere(parentId);
                    }}
                  >
                    回到分岔点选择
                  </button>
                )
              ) : !selectedIsCurrent ? (
                <>
                  <button
                    type="button"
                    className="v2-tree-action-primary"
                    disabled={Boolean(busyId)}
                    onClick={() => void onRewindHere(selectedPos.nodeId)}
                  >
                    {busyId === selectedPos.nodeId ? "正在回退…" : "↩ 回退至此节点重选"}
                  </button>
                  {selectedOnMain && (
                    <button
                      type="button"
                      className="v2-tree-action-secondary"
                      onClick={() =>
                        nav(
                          `${isCompleted ? "/v2/ending" : "/v2/story"}/${encodeURIComponent(runId)}?review=${encodeURIComponent(selectedPos.nodeId)}`,
                        )
                      }
                    >
                      📖 只读回看这一幕
                    </button>
                  )}
                </>
              ) : (
                <>
                  <button
                    type="button"
                    className="v2-tree-action-primary"
                    onClick={navigateBack}
                  >
                    {isCompleted ? "查看终局页 →" : "继续当前剧情 →"}
                  </button>
                  {selectedNode.parent_id && (
                    <button
                      type="button"
                      className="v2-tree-action-secondary"
                      disabled={Boolean(busyId)}
                      onClick={() => void onRewindHere(selectedNode.parent_id!)}
                    >
                      {busyId === selectedNode.parent_id ? "正在回退…" : "↩ 退回上一分支重选"}
                    </button>
                  )}
                </>
              )}
            </div>
          </aside>
        )}
      </div>
    </main>
  );
}
