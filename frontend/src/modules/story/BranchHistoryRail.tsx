// 剧情/对话右侧极简圆点历程轨（仿 Antigravity 对话历史导航）：
// 平时仅呈现一列干净的圆点；鼠标悬停在圆点上时，弹出该幕的故事内容概括与快捷回看/回退操作。

import { useState } from "react";
import type { BranchHistoryItem } from "../../shared/types";

interface BranchHistoryRailProps {
  history: BranchHistoryItem[];
  currentNodeId?: string;
  reviewNodeId: string | null;
  busy?: boolean;
  onSelectReview: (nodeId: string | null) => void;
  onRewind: (targetNodeId?: string) => void | Promise<void>;
}

function summarizeItem(item: BranchHistoryItem): string {
  const summary = (item.summary || "").trim();
  if (summary) return summary;
  const fallback = (item.narrative || item.pages?.[0] || "").replace(/\s+/g, " ").trim();
  if (!fallback) return "暂无本幕概括";
  return fallback.length > 90 ? `${fallback.slice(0, 90)}…` : fallback;
}

export function BranchHistoryRail({
  history,
  currentNodeId,
  reviewNodeId,
  busy = false,
  onSelectReview,
  onRewind,
}: BranchHistoryRailProps) {
  const [hoveredId, setHoveredId] = useState<string | null>(null);

  if (!history || history.length === 0) {
    return null;
  }

  return (
    <aside
      className="v2-rail-wrap"
      aria-label="分支回看与回退导航"
      onMouseLeave={() => setHoveredId(null)}
    >
      <div className="v2-rail-dots" role="list" aria-label="分支圆点时间线">
        {history.map((item, idx) => {
          const isCurrent = item.is_current || item.node_id === currentNodeId;
          const isReviewing = reviewNodeId === item.node_id;
          const isActive = hoveredId === item.node_id;
          const dotCls = [
            "v2-rail-dot",
            isCurrent ? "is-current" : "",
            isReviewing ? "is-reviewing" : "",
            isActive ? "is-hovered" : "",
          ]
            .filter(Boolean)
            .join(" ");

          return (
            <div
              key={item.node_id}
              className="v2-rail-node"
              role="listitem"
              onMouseEnter={() => setHoveredId(item.node_id)}
              onFocus={() => setHoveredId(item.node_id)}
              onBlur={(e) => {
                if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
                  setHoveredId((prev) => (prev === item.node_id ? null : prev));
                }
              }}
            >
              <button
                type="button"
                className={dotCls}
                aria-label={`第 ${idx + 1} 幕 ${item.chosen_from_label || "开局定基文"}`}
                aria-expanded={isActive}
                onClick={() => {
                  setHoveredId(item.node_id);
                  onSelectReview(isCurrent ? null : item.node_id);
                }}
              />

              {isActive && (
                <div
                  className="v2-rail-tooltip"
                  role="region"
                  aria-label={`第 ${idx + 1} 幕故事概括`}
                >
                  <div className="v2-rail-item-top">
                    <span className="v2-rail-step">
                      第 {idx + 1} 幕{item.time_marker ? ` · ${item.time_marker}` : ""}
                    </span>
                    {isCurrent && <span className="v2-rail-tag cur">当前</span>}
                    {isReviewing && !isCurrent && <span className="v2-rail-tag rev">回看中</span>}
                    {item.is_custom_choice && <span className="v2-rail-tag custom">自选</span>}
                  </div>

                  <div className="v2-rail-choice-label">
                    {item.depth === 0
                      ? "定基文开局"
                      : `抉择：「${item.chosen_from_label || "推进"}」`}
                  </div>

                  <p className="v2-rail-summary">{summarizeItem(item)}</p>

                  {item.next_chosen_label && (
                    <div className="v2-rail-next">→ 当时选了：{item.next_chosen_label}</div>
                  )}

                  {!isCurrent ? (
                    <div className="v2-rail-item-actions">
                      <button
                        type="button"
                        className="v2-rail-action-btn"
                        onClick={() => onSelectReview(item.node_id)}
                      >
                        📖 回看这一幕
                      </button>
                      <button
                        type="button"
                        className="v2-rail-action-btn danger"
                        disabled={busy}
                        onClick={() => void onRewind(item.node_id)}
                      >
                        ↩ 回退到此
                      </button>
                    </div>
                  ) : reviewNodeId ? (
                    <div className="v2-rail-item-actions">
                      <button
                        type="button"
                        className="v2-rail-action-btn"
                        onClick={() => onSelectReview(null)}
                      >
                        回到当前进度 →
                      </button>
                    </div>
                  ) : null}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </aside>
  );
}
