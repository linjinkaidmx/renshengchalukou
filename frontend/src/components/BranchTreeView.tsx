import { useMemo } from "react";
import type { BranchTree } from "../features/story/story.types";

export function BranchTreeView({ tree, compact = false }: { tree: BranchTree; compact?: boolean }) {
  const active = tree.playthroughs.find((item) => item.playthrough_id === tree.active_playthrough_id);
  const activePath = new Set(active?.path ?? []);
  const targetDecisions = Array.isArray(tree.target_decisions) ? tree.target_decisions[1] : tree.target_decisions;
  const grouped = useMemo(() => {
    const depth = new Map<string, number>([[tree.root_node_id, 0]]);
    for (let current = 0; current < targetDecisions + 1; current++) {
      for (const edge of tree.edges) {
        const parentDepth = depth.get(edge.from_node_id);
        if (parentDepth !== undefined && !depth.has(edge.to_node_id)) depth.set(edge.to_node_id, parentDepth + 1);
      }
    }
    const groups = new Map<number, string[]>();
    Object.keys(tree.nodes).forEach((nodeId) => {
      const value = depth.get(nodeId) ?? targetDecisions;
      groups.set(value, [...(groups.get(value) ?? []), nodeId]);
    });
    return [...groups.entries()].sort((a,b)=>a[0]-b[0]);
  }, [tree, targetDecisions]);

  return (
    <div className={`branch-tree-wrap ${compact ? "branch-tree-compact" : ""}`}>
      <div className="branch-tree-summary">
        <span><strong>{Object.keys(tree.nodes).length}</strong> 个节点</span>
        <span><strong>{tree.edges.length}</strong> 条分支</span>
        <span>未选路线仍保留</span>
      </div>
      <p id="branch-map-hint" className="branch-map-hint">左右滑动查看后续章节与保留路线</p>
      <div className="branch-map-scroll" role="region" aria-label="完整故事分支树" aria-describedby="branch-map-hint" tabIndex={0}>
        <div className="branch-map">
          {grouped.map(([depth, ids]) => (
            <section className="branch-column" key={depth}>
              <div className="branch-column-heading">{depth >= targetDecisions ? "结局" : depth === 0 ? "开场" : `第 ${depth} 幕`}</div>
              {ids.map((nodeId) => {
                const node = tree.nodes[nodeId];
                const isCurrent = nodeId === tree.current_node_id;
                const visited = activePath.has(nodeId);
                const isEnding = node.status === "ending";
                const incoming = tree.edges.find((edge) => edge.to_node_id === nodeId);
                const incomingChoice = incoming ? tree.nodes[incoming.from_node_id]?.choices.find((choice) => choice.id === incoming.choice_id) : null;
                return (
                  <article key={nodeId} className={`branch-node ${isCurrent ? "current" : ""} ${visited ? "visited" : ""} ${isEnding ? "ending" : ""}`}>
                    <span className="branch-node-kicker">{isCurrent ? "当前节点" : isEnding ? "结局节点" : visited ? "已走过" : "未选择"}</span>
                    <strong>{node.event_summary}</strong>
                    {incomingChoice ? <small className="branch-node-connection">← {incomingChoice.label}</small> : null}
                    <small>{node.fragment_id}</small>
                  </article>
                );
              })}
            </section>
          ))}
        </div>
      </div>
      <div className="branch-legend">
        <span><i className="legend-current" />当前路线</span>
        <span><i className="legend-visited" />已走过</span>
        <span><i className="legend-unselected" />保留分支</span>
      </div>
    </div>
  );
}
