// 齿轮设置抽屉：把原先 StoryPage 顶栏的导航链接、右侧 BranchHistoryRail
// 的圆点轨全部收进来，以紧凑列表呈现，点外部/Escape 关闭。

import { useEffect } from "react";
import type { BranchHistoryItem } from "../types";
import "./story-controls.css";

interface StorySettingsProps {
  open: boolean;
  onClose: () => void;
  canRewindPrev: boolean;
  busy: boolean;
  history: BranchHistoryItem[];
  currentNodeId?: string;
  reviewNodeId: string | null;
  minigamesEnabled: boolean;
  onToggleMinigames: (value: boolean) => void;
  onHome: () => void;
  onTree: () => void;
  onLedger: () => void;
  onRewind: (targetNodeId?: string) => void;
  onSelectReview: (nodeId: string | null) => void;
}

function summarizeItem(item: BranchHistoryItem): string {
  const summary = (item.summary || "").trim();
  if (summary) return summary;
  const fallback = (item.narrative || item.pages?.[0] || "").replace(/\s+/g, " ").trim();
  if (!fallback) return "暂无本幕概括";
  return fallback.length > 88 ? `${fallback.slice(0, 88)}…` : fallback;
}

export function StorySettings({
  open,
  onClose,
  canRewindPrev,
  busy,
  history,
  currentNodeId,
  reviewNodeId,
  minigamesEnabled,
  onToggleMinigames,
  onHome,
  onTree,
  onLedger,
  onRewind,
  onSelectReview,
}: StorySettingsProps) {
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="v2-settings-layer" onClick={onClose}>
      <aside
        className="v2-settings-drawer"
        role="dialog"
        aria-label="设置与导航"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="v2-settings-head">
          <h3>设置与导航</h3>
          <button type="button" className="v2-settings-close" aria-label="关闭设置" onClick={onClose}>✕</button>
        </div>

        <section className="v2-settings-section">
          <h4>回到</h4>
          <div className="v2-settings-nav">
            <button type="button" onClick={onHome}>← 首页</button>
            <button type="button" onClick={onTree}>分支地图</button>
            <button type="button" onClick={onLedger}>故事账本</button>
            <button
              type="button"
              disabled={!canRewindPrev || busy}
              onClick={() => { onRewind(); onClose(); }}
            >
              ↩ 回退上一分支
            </button>
          </div>
        </section>

        <section className="v2-settings-section">
          <h4>偏好</h4>
          <button
            type="button"
            role="switch"
            aria-checked={minigamesEnabled}
            className="v2-settings-switch"
            onClick={() => onToggleMinigames(!minigamesEnabled)}
          >
            <span className={`v2-settings-switch-track ${minigamesEnabled ? "on" : ""}`} aria-hidden="true">
              <i />
            </span>
            <span>过场小游戏</span>
            <small>{minigamesEnabled ? "已开启" : "已关闭"}</small>
          </button>
          <p className="v2-settings-hint">影响下一局是否生成挑战关卡，当前故事不受影响。</p>
        </section>

        <section className="v2-settings-section">
          <h4>分支历程（{history.length} 幕）</h4>
          {history.length === 0 ? (
            <p className="v2-settings-hint">还没有可回看的幕。</p>
          ) : (
            <ol className="v2-settings-history">
              {history.map((item) => {
                const isCurrent = item.is_current || item.node_id === currentNodeId;
                const isReviewing = reviewNodeId === item.node_id;
                return (
                  <li
                    key={item.node_id}
                    className={`v2-settings-history-item ${isCurrent ? "is-current" : ""} ${isReviewing ? "is-reviewing" : ""}`}
                  >
                    <div className="v2-settings-history-head">
                      <span className="v2-settings-step">第 {item.depth + 1} 幕</span>
                      {isCurrent && <span className="v2-settings-tag cur">当前</span>}
                      {isReviewing && !isCurrent && <span className="v2-settings-tag rev">回看中</span>}
                      {item.is_custom_choice && <span className="v2-settings-tag">自选</span>}
                    </div>
                    {item.depth > 0 && item.chosen_from_label && (
                      <div className="v2-settings-choice">抉择：「{item.chosen_from_label}」</div>
                    )}
                    <p className="v2-settings-summary">{summarizeItem(item)}</p>
                    {item.next_chosen_label && (
                      <div className="v2-settings-next">→ 当时选了：{item.next_chosen_label}</div>
                    )}
                    {!isCurrent ? (
                      <div className="v2-settings-item-actions">
                        <button
                          type="button"
                          onClick={() => { onSelectReview(item.node_id); onClose(); }}
                        >
                          📖 回看这一幕
                        </button>
                        <button
                          type="button"
                          className="danger"
                          disabled={busy}
                          onClick={() => { onRewind(item.node_id); onClose(); }}
                        >
                          ↩ 回退到此
                        </button>
                      </div>
                    ) : reviewNodeId ? (
                      <div className="v2-settings-item-actions">
                        <button type="button" onClick={() => { onSelectReview(null); onClose(); }}>
                          回到当前进度 →
                        </button>
                      </div>
                    ) : null}
                  </li>
                );
              })}
            </ol>
          )}
        </section>
      </aside>
    </div>
  );
}
