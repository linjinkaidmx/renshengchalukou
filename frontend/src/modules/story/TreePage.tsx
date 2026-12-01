// 分支地图：按深度分列渲染，标注当前节点与冻结的兄弟子树（蓝图的"兄弟子树冻结"）。

import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { v2Api } from "../../shared/api";
import { useV2Store } from "./store";
import type { TreeView } from "../../shared/types";

export function V2TreePage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const { tree: storeTree } = useV2Store();
  const [tree, setTree] = useState<TreeView | null>(storeTree);
  const [error, setError] = useState<string | null>(null);
  const [loadKey, setLoadKey] = useState(0);
  const [busyId, setBusyId] = useState<string | null>(null);

  useEffect(() => {
    if (tree) return;
    setError(null);
    v2Api.getTree(runId).then((r) => setTree(r.tree)).catch(() => setError("分支地图加载失败，请重试"));
  }, [runId, tree, loadKey]);

  if (error) return (
    <main className="v2-page is-xuan-theme v2-tree-page">
      <div className="v2-card v2-recovery">
        <p className="v2-recovery-detail">{error}</p>
        <div className="v2-recovery-actions">
          <button className="v2-primary" onClick={() => setLoadKey((k) => k + 1)}>重试</button>
        </div>
      </div>
    </main>
  );

  if (!tree) return <main className="v2-page is-xuan-theme v2-tree-page"><div className="v2-card"><p className="v2-busy">正在展开分支地图…</p></div></main>;

  const onRewindHere = async (nodeId: string) => {
    if (busyId) return;
    setBusyId(nodeId);
    try {
      await v2Api.rewind(runId, nodeId);
      nav(`/v2/story/${runId}`);
    } finally {
      setBusyId(null);
    }
  };

  const byDepth: Record<number, string[]> = {};
  Object.values(tree.nodes).forEach((n) => {
    (byDepth[n.depth] ||= []).push(n.node_id);
  });
  const depths = Object.keys(byDepth).map(Number).sort((a, b) => a - b);

  return (
    <main className="v2-page is-xuan-theme v2-tree-page">
      <div className="v2-topbar">
        <button className="v2-link" onClick={() => nav(`/v2/story/${runId}`)}>← 回到故事</button>
        <span className="v2-meta">分支地图 · 共 {Object.keys(tree.nodes).length} 个节点</span>
      </div>
      <div className="v2-tree-cols">
        {depths.map((d) => (
          <div key={d} className="v2-tree-col">
            <h4 className="v2-h3">第 {d} 层</h4>
            {byDepth[d].map((id) => {
              const n = tree.nodes[id];
              const isCurrent = id === tree.current_node_id;
              return (
                <div key={id} className={`v2-tree-node ${n.frozen_state} ${isCurrent ? "cur" : ""}`}>
                  <div>
                    <span className="v2-tree-id">{id.slice(-6)}</span>
                    {n.chosen_from_label && (
                      <div className="v2-tree-choice" title={n.chosen_from_label}>
                        {n.chosen_from_label.slice(0, 12)}
                      </div>
                    )}
                    {!isCurrent && (
                      <button
                        type="button"
                        className="v2-tree-rewind"
                        disabled={Boolean(busyId)}
                        onClick={() => void onRewindHere(id)}
                      >
                        {busyId === id ? "回退中…" : "↩ 回退至此"}
                      </button>
                    )}
                  </div>
                  <div className="v2-tree-tags">
                    {n.prefetched && <span className="v2-badge">⚡预</span>}
                    {n.is_custom_choice && <span className="v2-badge">自</span>}
                    {n.is_ending && <span className="v2-badge">结局</span>}
                  </div>
                </div>
              );
            })}
          </div>
        ))}
      </div>
      <p className="v2-footnote">灰色节点是被冻结的旁支或已放弃路线；任意历史节点都可点「↩ 回退至此」重新选择。</p>
    </main>
  );
}
