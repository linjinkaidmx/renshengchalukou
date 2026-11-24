// 右侧悬浮分支历程导航轨道（仿 Harness 时间线圆点小框）：支持一键回看历史分支经过，与回退到任意分支重选。

import { useState } from "react";
import type { BranchHistoryItem } from "../types";

interface BranchHistoryRailProps {
  history: BranchHistoryItem[];
  currentNodeId?: string;
  reviewNodeId: string | null;
  busy?: boolean;
  onSelectReview: (nodeId: string | null) => void;
  onRewind: (targetNodeId?: string) => void | Promise<void>;
}

export function BranchHistoryRail({
  history,
  currentNodeId,
  reviewNodeId,
  busy = false,
  onSelectReview,
  onRewind,
}: BranchHistoryRailProps) {
  const [open, setOpen] = useState(false);

  if (!history || history.length === 0) {
    return null;
  }

  const canRewindPrev = history.length > 1;

  return (
    <aside
      className={`v2-rail-wrap ${open ? "is-open" : ""}`}
      aria-label="分支回看与回退导航"
      onMouseEnter={() => {
        if (window.matchMedia("(min-width: 961px) and (hover: hover) and (pointer: fine)").matches) setOpen(true);
      }}
      onMouseLeave={() => {
        if (window.matchMedia("(min-width: 961px) and (hover: hover) and (pointer: fine)").matches) setOpen(false);
      }}
    >
      <div className="v2-rail-pill-bar">
        <button
          type="button"
          className="v2-rail-toggle"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          title="展开或收起分支历程小框（回看 / 回退）"
        >
          历程 · {history.length}
        </button>

        <div className="v2-rail-dots" role="list" aria-label="分支圆点时间线">
          {history.map((item, idx) => {
            const isCurrent = item.is_current || item.node_id === currentNodeId;
            const isReviewing = reviewNodeId === item.node_id;
            const cls = [
              "v2-rail-dot",
              isCurrent ? "is-current" : "",
              isReviewing ? "is-reviewing" : "",
            ]
              .filter(Boolean)
              .join(" ");
            return (
              <button
                key={item.node_id}
                type="button"
                role="listitem"
                className={cls}
                title={`第 ${idx + 1} 幕 · ${item.chosen_from_label || "开局定基文"}`}
                aria-label={`第 ${idx + 1} 幕 ${item.chosen_from_label || "开局定基文"}`}
                onClick={() => {
                  setOpen(true);
                  onSelectReview(isCurrent ? null : item.node_id);
                }}
              />
            );
          })}
        </div>
      </div>

      {open && (
        <div className="v2-rail-popover" role="region" aria-label="分支历程小框">
          <div className="v2-rail-popover-head">
            <span>分支历程与回退（{history.length} 幕）</span>
            <button
              type="button"
              className="v2-rail-close"
              aria-label="收起小框"
              onClick={() => setOpen(false)}
            >
              ✕
            </button>
          </div>

          <div className="v2-rail-list">
            {history.map((item, idx) => {
              const isCurrent = item.is_current || item.node_id === currentNodeId;
              const isReviewing = reviewNodeId === item.node_id;
              return (
                <div
                  key={item.node_id}
                  className={`v2-rail-item ${isCurrent ? "is-current" : ""} ${isReviewing ? "is-reviewing" : ""}`}
                >
                  <button
                    type="button"
                    className="v2-rail-item-main"
                    onClick={() => onSelectReview(isCurrent ? null : item.node_id)}
                  >
                    <div className="v2-rail-item-top">
                      <span className="v2-rail-step">
                        第 {idx + 1} 幕 · {item.time_marker}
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
                    <p className="v2-rail-summary">{item.summary}</p>
                    {item.next_chosen_label && (
                      <div className="v2-rail-next">→ 当时选了：{item.next_chosen_label}</div>
                    )}
                  </button>
                  {!isCurrent && (
                    <div className="v2-rail-item-actions">
                      <button
                        type="button"
                        className="v2-rail-action-btn"
                        onClick={() => onSelectReview(item.node_id)}
                      >
                        📖 回看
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
                  )}
                </div>
              );
            })}
          </div>

          <div className="v2-rail-popover-foot">
            {reviewNodeId && (
              <button
                type="button"
                className="v2-rail-foot-btn"
                onClick={() => onSelectReview(null)}
              >
                返回当前幕
              </button>
            )}
            <button
              type="button"
              className="v2-rail-foot-btn primary"
              disabled={busy || !canRewindPrev}
              onClick={() => void onRewind()}
            >
              ↩ 回退上一分支
            </button>
          </div>
        </div>
      )}
    </aside>
  );
}
