// 分支地图：按深度分列渲染，标注当前节点与冻结的兄弟子树（蓝图的"兄弟子树冻结"）。

import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { v2Api } from "../api";
import { useV2Store } from "../store";
import type { TreeView } from "../types";

export function V2TreePage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const { tree: storeTree } = useV2Store();
  const [tree, setTree] = useState<TreeView | null>(storeTree);

  useEffect(() => {
    if (!tree) v2Api.getTree(runId).then((r) => setTree(r.tree)).catch(() => {});
  }, [runId, tree]);

  if (!tree) return <main className="v2-page"><p>加载分支地图…</p></main>;

  const byDepth: Record<number, string[]> = {};
  Object.values(tree.nodes).forEach((n) => {
    (byDepth[n.depth] ||= []).push(n.node_id);
  });
  const depths = Object.keys(byDepth).map(Number).sort((a, b) => a - b);

  return (
    <main className="v2-page">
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
              return (
                <div key={id} className={`v2-tree-node ${n.frozen_state} ${id === tree.current_node_id ? "cur" : ""}`}>
                  <span className="v2-tree-id">{id.slice(-6)}</span>
                  {n.is_ending && <span className="v2-badge">结局</span>}
                </div>
              );
            })}
          </div>
        ))}
      </div>
      <p className="v2-footnote">灰色节点是用户没走的兄弟子树——按蓝图冻结保留，随时可回头探索。</p>
    </main>
  );
}
