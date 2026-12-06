import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { minigameSfx } from "./minigameAudio";

interface StroopRound {
  index: number;
  rule: "ink" | "word";
  word_label: string;
  ink_color: string;
}

interface StroopOption {
  key: string;
  label: string;
  color: string;
}

interface StroopCalmGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

export function StroopCalmGame({
  sessionId,
  challenge,
  busy = false,
  onSubmit,
}: StroopCalmGameProps) {
  const rounds = useMemo<StroopRound[]>(() => {
    if (!Array.isArray(challenge.rounds)) return [];
    return challenge.rounds.map((raw, idx) => {
      const item = (raw ?? {}) as Record<string, unknown>;
      return {
        index: Number(item.index ?? idx),
        rule: item.rule === "word" ? "word" : "ink",
        word_label: String(item.word_label ?? "蓝"),
        ink_color: String(item.ink_color ?? "#2563eb"),
      };
    });
  }, [challenge.rounds]);

  const options = useMemo<StroopOption[]>(() => {
    if (!Array.isArray(challenge.options)) return [];
    return challenge.options.map((raw) => {
      const item = (raw ?? {}) as Record<string, unknown>;
      return {
        key: String(item.key ?? ""),
        label: String(item.label ?? ""),
        color: String(item.color ?? "#315b9f"),
      };
    });
  }, [challenge.options]);

  const requiredCorrect = Math.max(1, Number(challenge.required_correct) || 4);
  const roundMs = Math.max(1000, Number(challenge.round_ms) || 2800);
  const totalRounds = rounds.length;

  const [roundIdx, setRoundIdx] = useState(0);
  const [answers, setAnswers] = useState<string[]>([]);
  const [pressedIdx, setPressedIdx] = useState<number | null>(null);
  const submittedRef = useRef(false);
  const answersRef = useRef<string[]>([]);
  const pressTimerRef = useRef<number | null>(null);
  const onSubmitRef = useRef(onSubmit);

  useEffect(() => {
    onSubmitRef.current = onSubmit;
  }, [onSubmit]);

  useEffect(() => {
    return () => {
      if (pressTimerRef.current !== null) {
        window.clearTimeout(pressTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    submittedRef.current = false;
    answersRef.current = [];
  }, [sessionId]);

  const advanceWithAnswer = useCallback(
    (choiceKey: string, idx = -1) => {
      if (busy || submittedRef.current || roundIdx >= totalRounds) return;
      if (choiceKey && idx >= 0) {
        minigameSfx.playKeyPress(idx);
        setPressedIdx(idx);
        if (pressTimerRef.current !== null) window.clearTimeout(pressTimerRef.current);
        pressTimerRef.current = window.setTimeout(() => {
          setPressedIdx(null);
          pressTimerRef.current = null;
        }, 120);
      } else if (!choiceKey) {
        minigameSfx.playStrikeMiss();
      }

      const nextAnswers = [...answersRef.current, choiceKey];
      answersRef.current = nextAnswers;
      setAnswers(nextAnswers);

      if (nextAnswers.length >= totalRounds) {
        submittedRef.current = true;
        onSubmitRef.current({ answers: nextAnswers });
        return;
      }
      setRoundIdx((prev) => prev + 1);
    },
    [busy, roundIdx, totalRounds],
  );

  useEffect(() => {
    if (busy || submittedRef.current || roundIdx >= totalRounds) return;
    const timer = window.setTimeout(() => {
      advanceWithAnswer("", -1);
    }, roundMs);
    return () => window.clearTimeout(timer);
  }, [advanceWithAnswer, busy, roundIdx, roundMs, totalRounds]);

  useEffect(() => {
    if (busy || submittedRef.current || roundIdx >= totalRounds) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      if (/^[1-9]$/.test(event.key)) {
        const index = Number(event.key) - 1;
        const opt = options[index];
        if (opt) {
          event.preventDefault();
          advanceWithAnswer(opt.key, index);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [advanceWithAnswer, busy, options, roundIdx, totalRounds]);

  const currentRound = rounds[roundIdx];

  return (
    <div className="minigame-stroop">
      <p className="minigame-instruction">
        排除干扰！每轮看清上方指令并快速点击对应色块（共 {totalRounds} 轮，答对 {requiredCorrect} 轮过关）。
      </p>

      <div className="minigame-stroop-progress">
        {rounds.map((r, idx) => (
          <span
            key={r.index}
            className={`minigame-stroop-dot ${
              idx < answers.length ? "is-done" : idx === roundIdx ? "is-active" : ""
            }`}
          />
        ))}
        <span className="minigame-round-stat">
          第 {Math.min(roundIdx + 1, totalRounds)} / {totalRounds} 轮
        </span>
      </div>

      {currentRound ? (
        <>
          <div className={`minigame-stroop-rule is-${currentRound.rule}`}>
            {currentRound.rule === "ink"
              ? "本轮规则：按【字体颜色】选择"
              : "本轮规则：按【文字含义】选择"}
          </div>

          <div className="minigame-stroop-card">
            <span
              className="minigame-stroop-word"
              style={{ color: currentRound.ink_color }}
            >
              {currentRound.word_label}
            </span>
          </div>

          <div className="minigame-timer-track" aria-hidden="true">
            <div
              key={`${sessionId}-${roundIdx}`}
              className="minigame-timer-bar"
              style={{ animationDuration: `${roundMs}ms` }}
            />
          </div>

          <div className="minigame-stroop-options" aria-label="可选颜色">
            {options.map((opt, idx) => (
              <button
                key={opt.key}
                type="button"
                className={`minigame-stroop-btn mg-keycap ${pressedIdx === idx ? "is-pressed" : ""}`}
                disabled={busy}
                onClick={() => advanceWithAnswer(opt.key, idx)}
              >
                <span className="minigame-color-swatch" style={{ background: opt.color }} />
                <span>{opt.label}</span>
                <kbd className="minigame-key-badge">{idx + 1}</kbd>
              </button>
            ))}
          </div>
          <p className="minigame-shortcut-hint">支持数字键 1~{options.length} 快速作答</p>
        </>
      ) : null}

      <button
        className="minigame-skip"
        type="button"
        disabled={busy}
        onClick={() => {
          minigameSfx.playBackspace();
          submittedRef.current = true;
          onSubmit({ answers: [] });
        }}
      >
        跳过挑战，接受备用分支
      </button>
    </div>
  );
}
