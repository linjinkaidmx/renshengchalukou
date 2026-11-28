import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { minigameSfx } from "./minigameAudio";

export interface MemorySequenceChallenge {
  sequence?: string[];
  options?: string[];
  display_ms?: number;
  sequence_length?: number;
  reveal_expired?: boolean;
  mode?: "forward" | "reverse";
  prompt_hint?: string;
  [key: string]: unknown;
}

interface MemorySequenceGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

export function MemorySequenceGame({
  sessionId,
  challenge,
  busy = false,
  onSubmit,
}: MemorySequenceGameProps) {
  const sequence = useMemo(
    () => (Array.isArray(challenge.sequence) ? challenge.sequence.map(String) : []),
    [challenge.sequence],
  );
  const options = useMemo(
    () => (Array.isArray(challenge.options) ? challenge.options.map(String) : []),
    [challenge.options],
  );
  const displayMs = Math.max(500, Number(challenge.display_ms) || 2200);
  const targetLength = Math.max(sequence.length, Number(challenge.sequence_length) || 0);
  const revealExpired = Boolean(challenge.reveal_expired) || sequence.length === 0;
  const isReverse = challenge.mode === "reverse";
  const promptHint =
    typeof challenge.prompt_hint === "string" ? challenge.prompt_hint.trim() : "";

  const [phase, setPhase] = useState<"showing" | "input">(() =>
    revealExpired ? "input" : "showing",
  );
  const [selected, setSelected] = useState<string[]>([]);
  const [pressedIdx, setPressedIdx] = useState<number | null>(null);
  const flashTimerRef = useRef<number | null>(null);

  const flashPad = useCallback((idx: number) => {
    setPressedIdx(idx);
    if (flashTimerRef.current !== null) {
      window.clearTimeout(flashTimerRef.current);
    }
    flashTimerRef.current = window.setTimeout(() => {
      setPressedIdx(null);
      flashTimerRef.current = null;
    }, 150);
  }, []);

  useEffect(() => {
    return () => {
      if (flashTimerRef.current !== null) {
        window.clearTimeout(flashTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (phase !== "showing") return;
    const timer = window.setTimeout(() => {
      minigameSfx.playConfirm();
      setPhase("input");
    }, displayMs);
    return () => window.clearTimeout(timer);
  }, [sessionId, displayMs, phase]);

  const addSymbol = useCallback(
    (symbol: string, idx: number) => {
      if (phase !== "input" || busy || selected.length >= targetLength) return;
      minigameSfx.playKeyPress(idx);
      flashPad(idx);
      setSelected((current) => (current.length < targetLength ? [...current, symbol] : current));
    },
    [busy, flashPad, phase, selected.length, targetLength],
  );

  useEffect(() => {
    if (phase !== "input" || busy) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      const isButton = target?.tagName === "BUTTON";
      if (event.key === "Backspace") {
        event.preventDefault();
        minigameSfx.playBackspace();
        setSelected((current) => current.slice(0, -1));
        return;
      }
      if (event.key === "Enter" && !isButton) {
        if (targetLength > 0 && selected.length === targetLength) {
          event.preventDefault();
          minigameSfx.playConfirm();
          onSubmit({ sequence: selected });
        }
        return;
      }
      if (/^[1-9]$/.test(event.key)) {
        const index = Number(event.key) - 1;
        if (index >= 0 && index < options.length && selected.length < targetLength) {
          event.preventDefault();
          addSymbol(options[index], index);
        }
        return;
      }
      if (event.key.length === 1) {
        const upper = event.key.toUpperCase();
        const matchIdx = options.findIndex((opt) => opt.length === 1 && opt.toUpperCase() === upper);
        if (matchIdx >= 0 && selected.length < targetLength) {
          event.preventDefault();
          addSymbol(options[matchIdx], matchIdx);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [addSymbol, phase, busy, options, selected, targetLength, onSubmit]);

  return (
    <div className="minigame-memory">
      {isReverse || promptHint ? (
        <div className="minigame-mode-row">
          <span className={`minigame-mode-pill ${isReverse ? "is-reverse" : ""}`}>
            {isReverse ? "倒序回溯 · 从最后一个线索倒着选" : "剧情线索 · 正序复现"}
          </span>
        </div>
      ) : null}

      <p className="minigame-instruction">
        {phase === "showing"
          ? promptHint || "记住下面出现的顺序，符号很快就会消失。"
          : revealExpired
            ? isReverse
              ? "展示时间已过，请凭记忆从后往前倒序作答或跳过挑战。"
              : "展示时间已过，请凭记忆作答或跳过挑战。"
            : isReverse
              ? `请按刚才出现顺序的【倒序】（从后往前）点选 ${targetLength} 个线索。`
              : promptHint
                ? `${promptHint} 请按顺序点选 ${targetLength} 个线索。`
                : `按刚才的顺序点选 ${targetLength} 个线索。`}
      </p>

      {phase === "showing" ? (
        <>
          <div className="minigame-sequence minigame-sequence-visible" aria-label="记忆序列">
            {sequence.map((symbol, index) => (
              <span className="minigame-symbol" key={symbol + "-" + index}>
                {symbol}
              </span>
            ))}
          </div>
          <div className="minigame-timer-track" aria-hidden="true">
            <div
              className="minigame-timer-bar"
              style={{ animationDuration: `${displayMs}ms` }}
            />
          </div>
          <div className="minigame-actions">
            <button
              className="minigame-secondary"
              type="button"
              onClick={() => {
                minigameSfx.playConfirm();
                setPhase("input");
              }}
            >
              我已记住，开始作答
            </button>
          </div>
        </>
      ) : (
        <>
          <div className="minigame-sequence minigame-sequence-answer" aria-label="已选择序列">
            {Array.from({ length: targetLength }, (_, index) => (
              <span
                className={"minigame-symbol " + (selected[index] ? "is-selected" : "is-empty")}
                key={index}
              >
                {selected[index] ?? "·"}
              </span>
            ))}
          </div>
          <div className="minigame-options" aria-label="可选符号">
            {options.map((symbol, index) => (
              <button
                className={`minigame-option mg-keycap ${pressedIdx === index ? "is-pressed" : ""}`}
                type="button"
                key={symbol}
                aria-label={symbol}
                disabled={busy || selected.length >= targetLength}
                onClick={() => addSymbol(symbol, index)}
              >
                <span className="mg-keycap-text">{symbol}</span>
                {index < 9 ? (
                  <kbd className="mg-pad-kbd" aria-hidden="true">
                    {index + 1}
                  </kbd>
                ) : null}
              </button>
            ))}
          </div>
          <p className="minigame-shortcut-hint">
            支持键盘数字键 1~{Math.min(9, options.length)} 快速选词、Backspace 退格、Enter 提交
          </p>
          <div className="minigame-actions">
            <button
              className="minigame-secondary"
              type="button"
              disabled={busy || selected.length === 0}
              onClick={() => {
                minigameSfx.playBackspace();
                setSelected((current) => current.slice(0, -1));
              }}
            >
              退格
            </button>
            <button
              className="minigame-secondary"
              type="button"
              disabled={busy || selected.length === 0}
              onClick={() => {
                minigameSfx.playReset();
                setSelected([]);
              }}
            >
              清空重选
            </button>
            <button
              className="minigame-primary"
              type="button"
              disabled={busy || targetLength === 0 || selected.length !== targetLength}
              onClick={() => {
                minigameSfx.playConfirm();
                onSubmit({ sequence: selected });
              }}
            >
              {busy ? "正在判定…" : "提交答案"}
            </button>
          </div>
        </>
      )}

      <button
        className="minigame-skip"
        type="button"
        disabled={busy}
        onClick={() => {
          minigameSfx.playBackspace();
          onSubmit({ sequence: [] });
        }}
      >
        跳过挑战，接受备用分支
      </button>
    </div>
  );
}
