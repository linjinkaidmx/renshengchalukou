import { useMemo, useState } from "react";
import { minigameSfx } from "./minigameAudio";
import { computeConnectedRoute } from "./routeUtils";

interface RouteTile {
  r: number;
  c: number;
  kind: "straight" | "corner" | "tee" | "cross";
  rotation: number;
}

interface CrossroadRouteGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

function renderTileSvg(kind: RouteTile["kind"]) {
  if (kind === "straight") {
    return <line x1="50" y1="0" x2="50" y2="100" />;
  }
  if (kind === "corner") {
    return <path d="M 50 0 Q 50 50 100 50" />;
  }
  if (kind === "tee") {
    return <path d="M 50 0 L 50 100 M 50 50 L 100 50" />;
  }
  return <path d="M 50 0 L 50 100 M 0 50 L 100 50" />;
}

export function CrossroadRouteGame({
  challenge,
  busy = false,
  onSubmit,
}: CrossroadRouteGameProps) {
  const size = Math.max(3, Number(challenge.size) || 3);
  const tiles = useMemo<RouteTile[]>(() => {
    if (!Array.isArray(challenge.tiles)) return [];
    return challenge.tiles.map((raw) => {
      const item = (raw ?? {}) as Record<string, unknown>;
      const rawKind = String(item.kind ?? "straight");
      const kind: RouteTile["kind"] =
        rawKind === "corner" || rawKind === "tee" || rawKind === "cross"
          ? rawKind
          : "straight";
      return {
        r: Number(item.r ?? 0),
        c: Number(item.c ?? 0),
        kind,
        rotation: ((Number(item.rotation ?? 0) % 4) + 4) % 4,
      };
    });
  }, [challenge.tiles]);

  const initialTurns = useMemo(() => tiles.map((t) => t.rotation), [tiles]);
  const [visualTurns, setVisualTurns] = useState<number[]>(initialTurns);

  const kinds = useMemo(() => tiles.map((t) => t.kind), [tiles]);
  const normalizedRotations = useMemo(
    () => visualTurns.map((t) => ((t % 4) + 4) % 4),
    [visualTurns],
  );
  const { connected, energized } = useMemo(
    () => computeConnectedRoute(size, kinds, normalizedRotations),
    [kinds, normalizedRotations, size],
  );

  const rotateTile = (index: number) => {
    if (busy) return;
    const nextVisual = visualTurns.map((val, idx) => (idx === index ? val + 1 : val));
    const nextNormalized = nextVisual.map((t) => ((t % 4) + 4) % 4);
    const nextRoute = computeConnectedRoute(size, kinds, nextNormalized);
    minigameSfx.playTileRotate(nextRoute.energized.has(index), nextRoute.connected);
    setVisualTurns(nextVisual);
  };

  return (
    <div className="minigame-route">
      <p className="minigame-instruction">
        点击任意路段顺时针旋转 90°，将左上角「现状」与右下角「破局」接通成一条通路。
      </p>

      <div className="minigame-route-status">
        <span className="minigame-route-anchor">现状 ➔</span>
        <span className={`minigame-route-badge ${connected ? "is-connected" : ""}`}>
          {connected ? "通路已接通" : "尚未连通，点击路段旋转"}
        </span>
        <span className="minigame-route-anchor">➔ 破局</span>
      </div>

      <div
        className="minigame-route-grid"
        style={{ gridTemplateColumns: `repeat(${size}, minmax(0, 1fr))` }}
        role="grid"
        aria-label={`${size}x${size} 岔路连通棋盘`}
      >
        {tiles.map((tile, idx) => {
          const isLit = energized.has(idx);
          const isStart = idx === 0;
          const isEnd = idx === tiles.length - 1;
          const turns = visualTurns[idx] ?? tile.rotation;
          return (
            <button
              key={`${tile.r}-${tile.c}`}
              type="button"
              className={`minigame-route-tile mg-keycap ${isLit ? "is-energized" : ""} ${isStart ? "is-start" : ""} ${isEnd ? "is-end" : ""}`}
              disabled={busy}
              aria-label={`第 ${tile.r + 1} 行第 ${tile.c + 1} 列路段，当前角度 ${(turns % 4) * 90} 度`}
              onClick={() => rotateTile(idx)}
            >
              <svg
                viewBox="0 0 100 100"
                className="minigame-route-svg"
                style={{ transform: `rotate(${turns * 90}deg)` }}
                aria-hidden="true"
              >
                {renderTileSvg(tile.kind)}
              </svg>
              {isStart ? <span className="minigame-tile-tag">起点</span> : null}
              {isEnd ? <span className="minigame-tile-tag is-goal">破局</span> : null}
            </button>
          );
        })}
      </div>

      <div className="minigame-actions">
        <button
          className="minigame-secondary"
          type="button"
          disabled={busy}
          onClick={() => {
            minigameSfx.playReset();
            setVisualTurns(initialTurns);
          }}
        >
          重置角度
        </button>
        <button
          className="minigame-primary"
          type="button"
          disabled={busy}
          onClick={() => {
            minigameSfx.playConfirm();
            onSubmit({ rotations: normalizedRotations });
          }}
        >
          {busy ? "正在通行…" : connected ? "确认通行" : "提交当前路线"}
        </button>
      </div>

      <button
        className="minigame-skip"
        type="button"
        disabled={busy}
        onClick={() => {
          minigameSfx.playBackspace();
          onSubmit({ rotations: [] });
        }}
      >
        跳过挑战，接受备用分支
      </button>
    </div>
  );
}
