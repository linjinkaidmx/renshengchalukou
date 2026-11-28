import { useMemo, useState } from "react";
import { minigameSfx } from "./minigameAudio";

interface MineCell {
  r: number;
  c: number;
  revealed: boolean;
  clue: number | null;
}

interface MinefieldScanGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

export function MinefieldScanGame({
  challenge,
  busy = false,
  onSubmit,
}: MinefieldScanGameProps) {
  const rows = Math.max(4, Number(challenge.rows) || 4);
  const cols = Math.max(4, Number(challenge.cols) || 4);
  const mineCount = Math.max(1, Number(challenge.mine_count) || 3);

  const cells = useMemo<MineCell[]>(() => {
    if (!Array.isArray(challenge.cells)) return [];
    return challenge.cells.map((raw) => {
      const item = (raw ?? {}) as Record<string, unknown>;
      return {
        r: Number(item.r ?? 0),
        c: Number(item.c ?? 0),
        revealed: Boolean(item.revealed),
        clue: item.clue === null || item.clue === undefined ? null : Number(item.clue),
      };
    });
  }, [challenge.cells]);

  const [flagged, setFlagged] = useState<string[]>([]);
  const flaggedSet = useMemo(() => new Set(flagged), [flagged]);

  const toggleFlag = (key: string) => {
    if (busy) return;
    const willFlag = !flaggedSet.has(key);
    minigameSfx.playFlagToggle(willFlag);
    setFlagged((prev) =>
      prev.includes(key) ? prev.filter((item) => item !== key) : [...prev, key],
    );
  };

  return (
    <div className="minigame-minefield">
      <p className="minigame-instruction">
        数字表示周围 8 格中的暗雷数量。请推理并标出全部 {mineCount} 处雷区，避免误踩。
      </p>

      <div className="minigame-minefield-meta">
        <span>
          已标记：<strong>{flagged.length}</strong> / {mineCount} 处雷区
        </span>
        {flagged.length > mineCount ? (
          <span className="minigame-meta-warn">标记数量超出雷数，请取消多余格</span>
        ) : null}
      </div>

      <div
        className="minigame-mine-grid"
        style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}
        role="grid"
        aria-label={`${rows}x${cols} 残局扫雷棋盘`}
      >
        {cells.map((cell) => {
          const key = `${cell.r},${cell.c}`;
          if (cell.revealed) {
            const clue = cell.clue ?? 0;
            return (
              <div
                key={key}
                className={`minigame-mine-cell is-revealed is-clue-${clue}`}
                role="gridcell"
                aria-label={`第 ${cell.r + 1} 行第 ${cell.c + 1} 列，数字 ${clue}`}
              >
                {clue === 0 ? "·" : clue}
              </div>
            );
          }

          const isFlagged = flaggedSet.has(key);
          return (
            <button
              key={key}
              type="button"
              className={`minigame-mine-cell mg-keycap is-unknown ${isFlagged ? "is-flagged" : ""}`}
              disabled={busy}
              aria-pressed={isFlagged}
              aria-label={`第 ${cell.r + 1} 行第 ${cell.c + 1} 列，${isFlagged ? "已标记为雷区" : "未知格，点击标雷"}`}
              onClick={() => toggleFlag(key)}
            >
              {isFlagged ? "🚩" : "?"}
            </button>
          );
        })}
      </div>

      <div className="minigame-actions">
        <button
          className="minigame-secondary"
          type="button"
          disabled={busy || flagged.length === 0}
          onClick={() => {
            minigameSfx.playReset();
            setFlagged([]);
          }}
        >
          清空标记
        </button>
        <button
          className="minigame-primary"
          type="button"
          disabled={busy || flagged.length !== mineCount}
          onClick={() => {
            minigameSfx.playConfirm();
            onSubmit({ flagged });
          }}
        >
          {busy ? "正在排雷…" : "确认排雷"}
        </button>
      </div>

      <button
        className="minigame-skip"
        type="button"
        disabled={busy}
        onClick={() => {
          minigameSfx.playBackspace();
          onSubmit({ flagged: [] });
        }}
      >
        跳过挑战，接受备用分支
      </button>
    </div>
  );
}
