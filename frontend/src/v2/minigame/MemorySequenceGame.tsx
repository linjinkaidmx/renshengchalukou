import { useEffect, useMemo, useState } from "react";

export interface MemorySequenceChallenge {
  sequence: string[];
  options: string[];
  display_ms: number;
  sequence_length: number;
}

interface MemorySequenceGameProps {
  sessionId: string;
  challenge: MemorySequenceChallenge;
  busy?: boolean;
  onSubmit: (answer: { sequence: string[] }) => void;
}

export function MemorySequenceGame({
  sessionId,
  challenge,
  busy = false,
  onSubmit,
}: MemorySequenceGameProps) {
  const sequence = useMemo(
    () => (Array.isArray(challenge.sequence) ? challenge.sequence : []),
    [challenge.sequence],
  );
  const options = useMemo(
    () => (Array.isArray(challenge.options) ? challenge.options : []),
    [challenge.options],
  );
  const [phase, setPhase] = useState<"showing" | "input">("showing");
  const [selected, setSelected] = useState<string[]>([]);

  useEffect(() => {
    const timer = window.setTimeout(
      () => setPhase("input"),
      Math.max(500, Number(challenge.display_ms) || 1200),
    );
    return () => window.clearTimeout(timer);
  }, [sessionId, challenge.display_ms]);

  const addSymbol = (symbol: string) => {
    if (phase !== "input" || busy || selected.length >= sequence.length) return;
    setSelected((current) => [...current, symbol]);
  };

  return (
    <div className="minigame-memory">
      <p className="minigame-instruction">
        {phase === "showing"
          ? "记住下面出现的顺序，符号很快就会消失。"
          : "按刚才的顺序点选 " + sequence.length + " 个符号。"}
      </p>

      {phase === "showing" ? (
        <div className="minigame-sequence minigame-sequence-visible" aria-label="记忆序列">
          {sequence.map((symbol, index) => (
            <span className="minigame-symbol" key={symbol + "-" + index}>{symbol}</span>
          ))}
        </div>
      ) : (
        <>
          <div className="minigame-sequence minigame-sequence-answer" aria-label="已选择序列">
            {Array.from({ length: sequence.length }, (_, index) => (
              <span className={"minigame-symbol " + (selected[index] ? "is-selected" : "is-empty")} key={index}>
                {selected[index] ?? "·"}
              </span>
            ))}
          </div>
          <div className="minigame-options" aria-label="可选符号">
            {options.map((symbol) => (
              <button
                className="minigame-option"
                type="button"
                key={symbol}
                disabled={busy || selected.length >= sequence.length}
                onClick={() => addSymbol(symbol)}
              >
                {symbol}
              </button>
            ))}
          </div>
          <div className="minigame-actions">
            <button
              className="minigame-secondary"
              type="button"
              disabled={busy || selected.length === 0}
              onClick={() => setSelected([])}
            >
              清空重选
            </button>
            <button
              className="minigame-primary"
              type="button"
              disabled={busy || selected.length !== sequence.length}
              onClick={() => onSubmit({ sequence: selected })}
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
        onClick={() => onSubmit({ sequence: [] })}
      >
        跳过挑战，接受备用分支
      </button>
    </div>
  );
}
