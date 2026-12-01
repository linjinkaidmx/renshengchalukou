const DIR_DELTAS: ReadonlyArray<readonly [number, number]> = [
  [-1, 0], // 0: North
  [0, 1],  // 1: East
  [1, 0],  // 2: South
  [0, -1], // 3: West
];

const BASE_PORTS: Record<string, readonly number[]> = {
  straight: [0, 2],
  corner: [0, 1],
  tee: [0, 1, 2],
  cross: [0, 1, 2, 3],
};

function getPorts(kind: string, rotation: number): Set<number> {
  const base = BASE_PORTS[kind] ?? [];
  const rot = ((rotation % 4) + 4) % 4;
  return new Set(base.map((d) => (d + rot) % 4));
}

export function computeConnectedRoute(
  size: number,
  kinds: string[],
  rotations: number[],
): { connected: boolean; energized: Set<number> } {
  const total = size * size;
  const energized = new Set<number>();
  if (total === 0 || kinds.length !== total || rotations.length !== total) {
    return { connected: false, energized };
  }
  const portsGrid = Array.from({ length: total }, (_, idx) =>
    getPorts(kinds[idx], rotations[idx]),
  );
  // 入口固定在 (0, 0) 的西侧端口 (3)
  if (!portsGrid[0].has(3)) {
    return { connected: false, energized };
  }

  energized.add(0);
  const queue: number[] = [0];
  let head = 0;

  while (head < queue.length) {
    const idx = queue[head++];
    const r = Math.floor(idx / size);
    const c = idx % size;
    for (const d of portsGrid[idx]) {
      const [dr, dc] = DIR_DELTAS[d];
      const nr = r + dr;
      const nc = c + dc;
      if (nr < 0 || nr >= size || nc < 0 || nc >= size) continue;
      const nIdx = nr * size + nc;
      if (energized.has(nIdx)) continue;
      if (portsGrid[nIdx].has((d + 2) % 4)) {
        energized.add(nIdx);
        queue.push(nIdx);
      }
    }
  }

  const targetIdx = total - 1;
  return {
    connected: energized.has(targetIdx) && portsGrid[targetIdx].has(1),
    energized,
  };
}
