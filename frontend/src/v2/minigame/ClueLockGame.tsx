import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { minigameSfx } from "./minigameAudio";

interface LockClue {
  code: string;
  exact: number;
  misplaced: number;
}

interface ClueLockGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

function describeClue(exact: number, misplaced: number): string {
  if (exact === 0 && misplaced === 0) {
    return "全部数字均不出现";
  }
  const parts: string[] = [];
  if (exact > 0) parts.push(`${exact} 位数字与位置都对`);
  if (misplaced > 0) parts.push(`${misplaced} 位数字正确但位置错`);
  return parts.join(" · ");
}

export function ClueLockGame({
  challenge,
  busy = false,
  onSubmit,
}: ClueLockGameProps) {
  const digitCount = Math.max(3, Number(challenge.digits) || 3);
  const clues = useMemo<LockClue[]>(() => {
    if (!Array.isArray(challenge.clues)) return [];
    return challenge.clues.map((raw) => {
      const item = (raw ?? {}) as Record<string, unknown>;
      return {
        code: String(item.code ?? "000"),
        exact: Number(item.exact ?? 0),
        misplaced: Number(item.misplaced ?? 0),
      };
    });
  }, [challenge.clues]);

  const [digits, setDigits] = useState<string[]>(() => Array(digitCount).fill(""));
  const [activeSlot, setActiveSlot] = useState(0);
  const [pulsingSlot, setPulsingSlot] = useState<number | null>(null);
  const pulseTimerRef = useRef<number | null>(null);

  const pulseDial = useCallback((slot: number) => {
    setPulsingSlot(slot);
    if (pulseTimerRef.current !== null) window.clearTimeout(pulseTimerRef.current);
    pulseTimerRef.current = window.setTimeout(() => {
      setPulsingSlot(null);
      pulseTimerRef.current = null;
    }, 150);
  }, []);

  useEffect(() => {
    return () => {
      if (pulseTimerRef.current !== null) window.clearTimeout(pulseTimerRef.current);
    };
  }, []);

  const stepDigit = useCallback(
    (slot: number, delta: number) => {
      if (busy) return;
      minigameSfx.playDialClick(delta);
      pulseDial(slot);
      setActiveSlot(slot);
      setDigits((prev) => {
        const next = [...prev];
        const cur = next[slot];
        if (cur === "") {
          next[slot] = delta > 0 ? "0" : "9";
        } else {
          next[slot] = String((Number(cur) + delta + 10) % 10);
        }
        return next;
      });
    },
    [busy, pulseDial],
  );

  const isComplete = digits.every((d) => /^\d$/.test(d));
  const hasDuplicates = isComplete && new Set(digits).size !== digits.length;

  const submitCode = useCallback(() => {
    if (busy || !isComplete) return;
    minigameSfx.playConfirm();
    onSubmit({ code: digits.join("") });
  }, [busy, digits, isComplete, onSubmit]);

  useEffect(() => {
    if (busy) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      const isButton = target?.tagName === "BUTTON";

      if (/^[0-9]$/.test(event.key)) {
        event.preventDefault();
        minigameSfx.playDialClick(1);
        pulseDial(activeSlot);
        setDigits((prev) => {
          const next = [...prev];
          next[activeSlot] = event.key;
          return next;
        });
        setActiveSlot((prev) => Math.min(digitCount - 1, prev + 1));
        return;
      }
      if (event.key === "Backspace") {
        event.preventDefault();
        minigameSfx.playBackspace();
        setDigits((prev) => {
          const next = [...prev];
          if (next[activeSlot] !== "") {
            next[activeSlot] = "";
            return next;
          }
          const prevSlot = Math.max(0, activeSlot - 1);
          next[prevSlot] = "";
          setActiveSlot(prevSlot);
          return next;
        });
        return;
      }
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        minigameSfx.playDialClick(-1);
        setActiveSlot((prev) => Math.max(0, prev - 1));
        return;
      }
      if (event.key === "ArrowRight") {
        event.preventDefault();
        minigameSfx.playDialClick(1);
        setActiveSlot((prev) => Math.min(digitCount - 1, prev + 1));
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        stepDigit(activeSlot, 1);
        return;
      }
      if (event.key === "ArrowDown") {
        event.preventDefault();
        stepDigit(activeSlot, -1);
        return;
      }
      if (event.key === "Enter" && !isButton && isComplete) {
        event.preventDefault();
        submitCode();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [activeSlot, busy, digitCount, isComplete, pulseDial, stepDigit, submitCode]);

  return (
    <div className="minigame-lock">
      <p className="minigame-instruction">
        密码由 {digitCount} 位互不相同的数字组成。综合以下线索推算出唯一密码并解锁。
      </p>

      <div className="mg-lock-layout">
        <div className="minigame-lock-clues" aria-label="推理线索">
          {clues.map((clue, idx) => (
            <div className="minigame-lock-clue" key={`${clue.code}-${idx}`}>
              <div className="minigame-clue-digits">
                {clue.code.split("").map((ch, pos) => (
                  <span className="minigame-clue-digit" key={pos}>
                    {ch}
                  </span>
                ))}
              </div>
              <span
                className={`minigame-clue-desc ${
                  clue.exact === 0 && clue.misplaced === 0 ? "is-zero" : ""
                }`}
              >
                {describeClue(clue.exact, clue.misplaced)}
              </span>
            </div>
          ))}
        </div>

        <div className="mg-lock-console">
          <div className="minigame-lock-dials" aria-label="密码拨盘">
            {digits.map((digit, slot) => (
              <div
                className={`minigame-dial ${slot === activeSlot ? "is-active" : ""} ${
                  pulsingSlot === slot ? "is-pulsing" : ""
                }`}
                key={slot}
                onClick={() => {
                  minigameSfx.playDialClick(1);
                  setActiveSlot(slot);
                }}
              >
                <button
                  type="button"
                  className="minigame-dial-step mg-keycap"
                  disabled={busy}
                  aria-label={`第 ${slot + 1} 位加一`}
                  onClick={(e) => {
                    e.stopPropagation();
                    stepDigit(slot, 1);
                  }}
                >
                  ▲
                </button>
                <span className="minigame-dial-value" aria-label={`第 ${slot + 1} 位数字`}>
                  {digit || "·"}
                </span>
                <button
                  type="button"
                  className="minigame-dial-step mg-keycap"
                  disabled={busy}
                  aria-label={`第 ${slot + 1} 位减一`}
                  onClick={(e) => {
                    e.stopPropagation();
                    stepDigit(slot, -1);
                  }}
                >
                  ▼
                </button>
              </div>
            ))}
          </div>

          {hasDuplicates ? (
            <p className="minigame-meta-warn" role="status">
              提示：密码的 {digitCount} 位数字各不相同
            </p>
          ) : (
            <p className="minigame-shortcut-hint">
              可直接用键盘输入 0~9（支持方向键微调，Enter 提交）
            </p>
          )}

          <div className="minigame-actions">
            <button
              className="minigame-secondary"
              type="button"
              disabled={busy || digits.every((d) => d === "")}
              onClick={() => {
                minigameSfx.playReset();
                setDigits(Array(digitCount).fill(""));
                setActiveSlot(0);
              }}
            >
              清空
            </button>
            <button
              className="minigame-primary"
              type="button"
              disabled={busy || !isComplete}
              onClick={submitCode}
            >
              {busy ? "正在开锁…" : "解锁确认"}
            </button>
          </div>
        </div>
      </div>

      <button
        className="minigame-skip"
        type="button"
        disabled={busy}
        onClick={() => {
          minigameSfx.playBackspace();
          onSubmit({ code: "" });
        }}
      >
        跳过挑战，接受备用分支
      </button>
    </div>
  );
}
