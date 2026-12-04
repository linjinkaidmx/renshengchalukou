// 齿轮设置抽屉（旅途锦囊）：墨玉鎏金滑出式侧栏，
// 收纳导航入口、过场小游戏与字幕字号偏好、垂直时间线分支历程及快捷键指引，点外部/Escape 关闭。

import { useEffect, useRef, useState, type CSSProperties } from "react";
import type { BranchHistoryItem } from "../../shared/types";
import { VolumeControls } from "../music/VolumeControls";
import { playProloguePageTurn } from "../music/typingSound";
import {
  GAL_FONT_SCALES,
  readStoredFontScale,
  syncGalFontScale,
  type GalFontScaleId,
} from "./galFontScale";
import "./story-controls.css";

interface StorySettingsProps {
  open: boolean;
  onClose: () => void;
  immersive?: boolean;
  onChangeImmersive?: (value: boolean) => void;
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
  immersive,
  onChangeImmersive,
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
  const [fontScale, setFontScale] = useState<GalFontScaleId>(() => readStoredFontScale());
  const closeButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement;
    closeButton.current?.focus({ preventScroll: true });
    return () => {
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true });
    };
  }, [open]);

  useEffect(() => {
    syncGalFontScale(fontScale);
  }, [fontScale]);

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
        aria-modal="true"
        aria-label="设置与导航"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(event) => {
          if (event.key === "Escape") return;
          event.stopPropagation();
          if (event.key !== "Tab") return;
          const controls = event.currentTarget.querySelectorAll<HTMLElement>("button:enabled, input:enabled");
          const first = controls[0];
          const last = controls[controls.length - 1];
          const edge = event.shiftKey ? first : last;
          if (edge && document.activeElement === edge) {
            event.preventDefault();
            (event.shiftKey ? last : first).focus();
          }
        }}
      >
        <div className="v2-settings-inner">
          <div className="v2-settings-head">
            <div className="v2-settings-title-wrap">
              <span className="v2-settings-eyebrow">旅途锦囊</span>
              <h3>设置与导航</h3>
            </div>
            <button
              ref={closeButton}
              type="button"
              className="v2-settings-close"
              aria-label="关闭设置"
              onClick={onClose}
            >
              <svg viewBox="0 0 20 20" fill="none" aria-hidden="true">
                <path d="M5.2 5.2L14.8 14.8M14.8 5.2L5.2 14.8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
            </button>
          </div>

          <section className="v2-settings-section">
            <h4>回到</h4>
            <div className="v2-settings-nav">
              <button type="button" className="v2-settings-nav-btn" onClick={onHome}>
                <span className="v2-settings-sheen" aria-hidden="true" />
                <span>← 首页</span>
              </button>
              <button type="button" className="v2-settings-nav-btn" onClick={onTree}>
                <span className="v2-settings-sheen" aria-hidden="true" />
                <span>分支地图</span>
              </button>
              <button type="button" className="v2-settings-nav-btn" onClick={onLedger}>
                <span className="v2-settings-sheen" aria-hidden="true" />
                <span>故事账本</span>
              </button>
              <button
                type="button"
                className="v2-settings-nav-btn is-rewind"
                disabled={!canRewindPrev || busy}
                onClick={() => {
                  onRewind();
                  onClose();
                }}
              >
                <span className="v2-settings-sheen" aria-hidden="true" />
                <span>↩ 回退上一分支</span>
              </button>
            </div>
          </section>

          <section className="v2-settings-section" aria-label="音量">
            <h4>音量</h4>
            <div className="v2-settings-pref-card v2-settings-volume-card">
              <VolumeControls onEffectsPreview={playProloguePageTurn} />
            </div>
            <p className="v2-settings-hint">配音包含旁白。交互音效包含打字、翻页和小游戏提示音。</p>
          </section>

          <section className="v2-settings-section">
            <h4>偏好</h4>
            <div className="v2-settings-pref-card">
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
                <span className="v2-settings-switch-label">过场小游戏</span>
                <small>{minigamesEnabled ? "已开启" : "已关闭"}</small>
              </button>
              <p className="v2-settings-hint">影响下一局是否生成挑战关卡，当前故事不受影响。</p>

              {onChangeImmersive && (
                <div className="v2-settings-font-row">
                  <span className="v2-settings-font-label">阅读模式</span>
                  <div className="v2-settings-segmented" role="group" aria-label="阅读模式">
                    <button type="button" className={`v2-settings-seg-btn ${immersive ? "is-active" : ""}`} aria-pressed={immersive} onClick={() => onChangeImmersive(true)}>沉浸模式</button>
                    <button type="button" className={`v2-settings-seg-btn ${!immersive ? "is-active" : ""}`} aria-pressed={!immersive} onClick={() => onChangeImmersive(false)}>普通阅读</button>
                  </div>
                </div>
              )}
              <div className="v2-settings-font-row">
                <span className="v2-settings-font-label">字幕字号</span>
                <div className="v2-settings-segmented" role="group" aria-label="字幕字号">
                  {GAL_FONT_SCALES.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      className={`v2-settings-seg-btn ${fontScale === item.id ? "is-active" : ""}`}
                      aria-pressed={fontScale === item.id}
                      onClick={() => setFontScale(item.id)}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </section>

          <section className="v2-settings-section v2-settings-section--history">
            <h4>分支历程（{history.length} 幕）</h4>
            {history.length === 0 ? (
              <p className="v2-settings-hint">还没有可回看的幕。</p>
            ) : (
              <ol className="v2-settings-history">
                {history.map((item, index) => {
                  const isCurrent = item.is_current || item.node_id === currentNodeId;
                  const isReviewing = reviewNodeId === item.node_id;
                  return (
                    <li
                      key={item.node_id}
                      style={{ "--item-i": index } as CSSProperties}
                      className={`v2-settings-history-item ${isCurrent ? "is-current" : ""} ${isReviewing ? "is-reviewing" : ""}`}
                    >
                      <span className="v2-settings-node-dot" aria-hidden="true" />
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
                            onClick={() => {
                              onSelectReview(item.node_id);
                              onClose();
                            }}
                          >
                            📖 回看这一幕
                          </button>
                          <button
                            type="button"
                            className="danger"
                            disabled={busy}
                            onClick={() => {
                              onRewind(item.node_id);
                              onClose();
                            }}
                          >
                            ↩ 回退到此
                          </button>
                        </div>
                      ) : reviewNodeId ? (
                        <div className="v2-settings-item-actions">
                          <button
                            type="button"
                            className="is-return"
                            onClick={() => {
                              onSelectReview(null);
                              onClose();
                            }}
                          >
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

          <footer className="v2-settings-shortcuts" aria-label="快捷键提示">
            <span><kbd>Space</kbd> 推进</span>
            <span><kbd>A</kbd> 自动</span>
            <span><kbd>H</kbd> 收字</span>
            <span><kbd>V</kbd> 朗读</span>
            <span><kbd>M</kbd> 音乐</span>
          </footer>
        </div>
      </aside>
    </div>
  );
}
