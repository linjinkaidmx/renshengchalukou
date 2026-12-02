import type { Choice, TreeView } from "../../shared/types";

export type TreeNodeStatus = "current" | "main" | "abandoned" | "prefetched";

export interface PositionedTreeNode {
  nodeId: string;
  parentId: string | null;
  depth: number;
  status: TreeNodeStatus;
  x: number;
  y: number;
  width: number;
  height: number;
  node: TreeView["nodes"][string];
  exploredChildCount: number;
  unexploredChoiceCount: number;
}

export interface PositionedGhostChoice {
  key: string;
  parentId: string;
  choice: Choice;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface TreeEdge {
  key: string;
  fromId: string;
  toId: string;
  kind: "main" | "abandoned" | "prefetched" | "ghost";
  path: string;
}

export interface TreeLayoutResult {
  width: number;
  height: number;
  nodes: PositionedTreeNode[];
  ghosts: PositionedGhostChoice[];
  edges: TreeEdge[];
  mainPathIds: Set<string>;
  mainPathOrdered: string[];
  stats: {
    totalNodes: number;
    exploredCount: number;
    mainLength: number;
    abandonedCount: number;
    endingCount: number;
    forkPointCount: number;
    unexploredCount: number;
  };
}

export const TREE_NODE_W = 256;
export const TREE_NODE_H = 116;
export const TREE_GHOST_W = 194;
export const TREE_GHOST_H = 36;
const GHOST_GAP_Y = 8;
const GHOST_OFFSET_X = 46;
const COL_GAP = 42;
const ROW_GAP = 54;
const PAD_X = 36;
const PAD_Y = 32;

function computeMainPath(tree: TreeView): string[] {
  const ordered: string[] = [];
  const seen = new Set<string>();
  let cur: string | null = tree.current_node_id || tree.root_id || null;
  while (cur && tree.nodes[cur] && !seen.has(cur)) {
    seen.add(cur);
    ordered.push(cur);
    cur = tree.nodes[cur].parent_id;
  }
  ordered.reverse();
  return ordered;
}

export function getAncestorIds(tree: TreeView, targetId: string | null): Set<string> {
  const out = new Set<string>();
  let cur = targetId;
  while (cur && tree.nodes[cur] && !out.has(cur)) {
    out.add(cur);
    cur = tree.nodes[cur].parent_id;
  }
  return out;
}

function findUnexploredChoices(
  parentNode: TreeView["nodes"][string],
  exploredChildren: TreeView["nodes"][string][],
): Choice[] {
  if (!parentNode.choices?.length || parentNode.is_ending) return [];
  const reservedFallbackIds = new Set(
    parentNode.choices
      .map((c) => c.minigame?.failure_choice_id)
      .filter((id): id is string => Boolean(id)),
  );
  const takenChoiceIds = new Set(
    exploredChildren.map((c) => c.choice_id_from).filter((id): id is string => Boolean(id)),
  );
  const takenLabels = new Set(
    exploredChildren
      .map((c) => (c.chosen_from_label || "").trim())
      .filter(Boolean),
  );
  return parentNode.choices.filter((choice) => {
    if (reservedFallbackIds.has(choice.choice_id)) return false;
    if (takenChoiceIds.has(choice.choice_id)) return false;
    if (choice.label && takenLabels.has(choice.label.trim())) return false;
    return true;
  });
}

export function buildBranchTreeLayout(
  tree: TreeView,
  options?: { showUnexplored?: boolean; enteredNodeIds?: readonly string[] },
): TreeLayoutResult {
  const showUnexplored = options?.showUnexplored ?? true;
  const allNodes = Object.values(tree.nodes || {});
  const mainPathOrdered = computeMainPath(tree);
  const mainPathIds = new Set(mainPathOrdered);
  const entered = new Set(options?.enteredNodeIds ?? []);
  const unvisitedPrefetch = new Set(
    allNodes.filter((node) => node.prefetched && !mainPathIds.has(node.node_id) && !entered.has(node.node_id))
      .map((node) => node.node_id),
  );
  const visible = (id: string) => showUnexplored || !unvisitedPrefetch.has(id);

  if (!allNodes.length) {
    return {
      width: 400,
      height: 240,
      nodes: [],
      ghosts: [],
      edges: [],
      mainPathIds,
      mainPathOrdered,
      stats: {
        totalNodes: 0,
        exploredCount: 0,
        mainLength: 0,
        abandonedCount: 0,
        endingCount: 0,
        forkPointCount: 0,
        unexploredCount: 0,
      },
    };
  }

  // 构建父子邻接表，主线子节点排在首位，保持视觉主干稳直
  const childrenMap = new Map<string, string[]>();
  const roots: string[] = [];

  for (const n of allNodes) {
    if (n.parent_id && tree.nodes[n.parent_id] && n.parent_id !== n.node_id) {
      const list = childrenMap.get(n.parent_id) ?? [];
      list.push(n.node_id);
      childrenMap.set(n.parent_id, list);
    } else {
      roots.push(n.node_id);
    }
  }

  // 兜底：若存在环导致无根，以 root_id 或最浅节点为根
  if (!roots.length) {
    const fallback =
      (tree.root_id && tree.nodes[tree.root_id] ? tree.root_id : null) ??
      [...allNodes].sort((a, b) => a.depth - b.depth)[0].node_id;
    roots.push(fallback);
  }

  roots.sort((a, b) => {
    if (a === tree.root_id) return -1;
    if (b === tree.root_id) return 1;
    return (tree.nodes[a]?.depth ?? 0) - (tree.nodes[b]?.depth ?? 0);
  });

  for (const [pid, list] of childrenMap.entries()) {
    list.sort((a, b) => {
      const aMain = mainPathIds.has(a) ? 0 : 1;
      const bMain = mainPathIds.has(b) ? 0 : 1;
      if (aMain !== bMain) return aMain - bMain;
      const aPref = Number(unvisitedPrefetch.has(a));
      const bPref = Number(unvisitedPrefetch.has(b));
      if (aPref !== bPref) return aPref - bPref;
      return a.localeCompare(b);
    });
    childrenMap.set(pid, list);
  }

  const unexploredByNode = new Map<string, Choice[]>();
  for (const n of allNodes) {
    const exploredKids = (childrenMap.get(n.node_id) ?? [])
      .map((cid) => tree.nodes[cid])
      .filter(Boolean);
    unexploredByNode.set(n.node_id, findUnexploredChoices(n, exploredKids));
  }

  const classify = (n: TreeView["nodes"][string]): TreeNodeStatus => {
    if (n.node_id === tree.current_node_id) return "current";
    if (mainPathIds.has(n.node_id)) return "main";
    if (unvisitedPrefetch.has(n.node_id)) return "prefetched";
    return "abandoned";
  };

  // 计算每棵子树所需水平宽度及每个层级的最大行高（确保未走岔路胶囊绝不与下一行重叠）
  const visitedForMeasure = new Set<string>();
  const subtreeWidthMap = new Map<string, number>();
  const rowHeightByLevel = new Map<number, number>();
  const levelByNode = new Map<string, number>();

  const measure = (nid: string, level: number): number => {
    if (visitedForMeasure.has(nid)) return TREE_NODE_W;
    visitedForMeasure.add(nid);
    levelByNode.set(nid, level);

    const ghosts = showUnexplored ? (unexploredByNode.get(nid) ?? []) : [];
    const ghostClusterH =
      ghosts.length > 0
        ? ghosts.length * TREE_GHOST_H + Math.max(0, ghosts.length - 1) * GHOST_GAP_Y
        : 0;
    const neededRowH = Math.max(TREE_NODE_H, ghostClusterH);
    rowHeightByLevel.set(level, Math.max(rowHeightByLevel.get(level) ?? TREE_NODE_H, neededRowH));

    const selfWidth =
      TREE_NODE_W + (ghosts.length > 0 ? GHOST_OFFSET_X + TREE_GHOST_W : 0);

    const kids = (childrenMap.get(nid) ?? []).filter((cid) => visible(cid) && !visitedForMeasure.has(cid));
    if (!kids.length) {
      subtreeWidthMap.set(nid, selfWidth);
      return selfWidth;
    }

    let kidsWidth = 0;
    kids.forEach((cid, idx) => {
      const cw = measure(cid, level + 1);
      kidsWidth += cw + (idx > 0 ? COL_GAP : 0);
    });

    const total = Math.max(selfWidth, kidsWidth);
    subtreeWidthMap.set(nid, total);
    return total;
  };

  roots.forEach((rid) => {
    measure(rid, 0);
  });

  // 计算每层 Y 坐标
  const maxLevel = Math.max(0, ...Array.from(rowHeightByLevel.keys()));
  const rowTopY = new Map<number, number>();
  let cursorY = PAD_Y;
  for (let lv = 0; lv <= maxLevel; lv += 1) {
    rowTopY.set(lv, cursorY);
    cursorY += (rowHeightByLevel.get(lv) ?? TREE_NODE_H) + ROW_GAP;
  }

  // 递归摆放所有节点与未走岔路胶囊
  const positionedNodes: PositionedTreeNode[] = [];
  const positionedGhosts: PositionedGhostChoice[] = [];
  const nodePosById = new Map<string, PositionedTreeNode>();
  const placed = new Set<string>();

  const place = (nid: string, left: number, level: number) => {
    if (placed.has(nid)) return;
    placed.add(nid);
    const raw = tree.nodes[nid];
    if (!raw) return;

    const myWidth = subtreeWidthMap.get(nid) ?? TREE_NODE_W;
    const ghosts = showUnexplored ? (unexploredByNode.get(nid) ?? []) : [];
    const kids = (childrenMap.get(nid) ?? []).filter((cid) => visible(cid) && !placed.has(cid));
    const selfFootprintW =
      TREE_NODE_W + (ghosts.length > 0 ? GHOST_OFFSET_X + TREE_GHOST_W : 0);

    // 单子路径沿左主干笔直向下，杜绝对角线阶梯漂移；多子真实分岔时居中于子群上方
    let nodeX = left;
    if (kids.length >= 2) {
      const centered = left + (myWidth - selfFootprintW) / 2;
      nodeX = Math.max(left, centered);
    }

    const rowH = rowHeightByLevel.get(level) ?? TREE_NODE_H;
    const baseRowY = rowTopY.get(level) ?? PAD_Y;
    const nodeY = baseRowY + Math.max(0, (rowH - TREE_NODE_H) / 2);

    const status = classify(raw);
    const positioned: PositionedTreeNode = {
      nodeId: nid,
      parentId: raw.parent_id,
      depth: raw.depth,
      status,
      x: nodeX,
      y: nodeY,
      width: TREE_NODE_W,
      height: TREE_NODE_H,
      node: raw,
      exploredChildCount: (childrenMap.get(nid) ?? []).length,
      unexploredChoiceCount: (unexploredByNode.get(nid) ?? []).length,
    };
    positionedNodes.push(positioned);
    nodePosById.set(nid, positioned);

    // 摆放右侧未走岔路胶囊
    if (ghosts.length > 0) {
      const clusterH =
        ghosts.length * TREE_GHOST_H + Math.max(0, ghosts.length - 1) * GHOST_GAP_Y;
      const ghostStartY = baseRowY + Math.max(0, (rowH - clusterH) / 2);
      const ghostX = nodeX + TREE_NODE_W + GHOST_OFFSET_X;
      ghosts.forEach((choice, idx) => {
        positionedGhosts.push({
          key: `ghost:${nid}:${choice.choice_id || idx}`,
          parentId: nid,
          choice,
          x: ghostX,
          y: ghostStartY + idx * (TREE_GHOST_H + GHOST_GAP_Y),
          width: TREE_GHOST_W,
          height: TREE_GHOST_H,
        });
      });
    }

    // 摆放已探索子节点
    if (kids.length === 1) {
      place(kids[0], left, level + 1);
    } else if (kids.length >= 2) {
      let childCursorX = left;
      const totalKidsW =
        kids.reduce((acc, cid) => acc + (subtreeWidthMap.get(cid) ?? TREE_NODE_W), 0) +
        COL_GAP * (kids.length - 1);
      if (totalKidsW < myWidth) {
        childCursorX = left + (myWidth - totalKidsW) / 2;
      }
      for (const cid of kids) {
        const cw = subtreeWidthMap.get(cid) ?? TREE_NODE_W;
        place(cid, childCursorX, level + 1);
        childCursorX += cw + COL_GAP;
      }
    }
  };

  let rootCursorX = PAD_X;
  for (const rid of roots) {
    const rw = subtreeWidthMap.get(rid) ?? TREE_NODE_W;
    place(rid, rootCursorX, 0);
    rootCursorX += rw + COL_GAP;
  }

  // 生成平滑三次贝塞尔连线
  const edges: TreeEdge[] = [];
  for (const child of positionedNodes) {
    if (!child.parentId) continue;
    const parent = nodePosById.get(child.parentId);
    if (!parent) continue;
    const sx = parent.x + parent.width / 2;
    const sy = parent.y + parent.height;
    const ex = child.x + child.width / 2;
    const ey = child.y;
    const midY = sy + (ey - sy) * 0.5;
    const path = `M ${sx} ${sy} C ${sx} ${midY}, ${ex} ${midY}, ${ex} ${ey}`;
    const isMainEdge = mainPathIds.has(parent.nodeId) && mainPathIds.has(child.nodeId);
    const kind: TreeEdge["kind"] = isMainEdge
      ? "main"
      : child.status === "prefetched"
        ? "prefetched"
        : "abandoned";
    edges.push({
      key: `edge:${parent.nodeId}->${child.nodeId}`,
      fromId: parent.nodeId,
      toId: child.nodeId,
      kind,
      path,
    });
  }

  for (const ghost of positionedGhosts) {
    const parent = nodePosById.get(ghost.parentId);
    if (!parent) continue;
    const sx = parent.x + parent.width;
    const sy = parent.y + parent.height / 2;
    const ex = ghost.x;
    const ey = ghost.y + ghost.height / 2;
    const midX = sx + (ex - sx) * 0.55;
    const path = `M ${sx} ${sy} C ${midX} ${sy}, ${midX} ${ey}, ${ex} ${ey}`;
    edges.push({
      key: `edge:${ghost.key}`,
      fromId: parent.nodeId,
      toId: ghost.key,
      kind: "ghost",
      path,
    });
  }

  const maxRight = Math.max(
    ...positionedNodes.map((n) => n.x + n.width),
    ...positionedGhosts.map((g) => g.x + g.width),
    360,
  );
  const maxBottom = Math.max(
    ...positionedNodes.map((n) => n.y + n.height),
    ...positionedGhosts.map((g) => g.y + g.height),
    240,
  );

  const abandonedCount = positionedNodes.filter((n) => n.status === "abandoned").length;
  const endingCount = positionedNodes.filter((n) => n.node.is_ending).length;
  const forkPointCount = positionedNodes.filter(
    (n) => n.exploredChildCount + n.unexploredChoiceCount >= 2,
  ).length;
  const unexploredCount = Array.from(unexploredByNode.values()).reduce(
    (sum, list) => sum + list.length,
    unvisitedPrefetch.size,
  );

  return {
    width: Math.ceil(maxRight + PAD_X),
    height: Math.ceil(maxBottom + PAD_Y),
    nodes: positionedNodes,
    ghosts: positionedGhosts,
    edges,
    mainPathIds,
    mainPathOrdered,
    stats: {
      totalNodes: positionedNodes.length,
      exploredCount: positionedNodes.filter((node) => node.status !== "prefetched").length,
      mainLength: mainPathOrdered.length,
      abandonedCount,
      endingCount,
      forkPointCount,
      unexploredCount,
    },
  };
}
