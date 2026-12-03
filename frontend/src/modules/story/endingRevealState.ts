// 记录本次会话已揭晓过终局的 runId：从衍生页或浏览器返回终局页时直接落到结算页，不再重复播放「后来」过场。

const STORAGE_PREFIX = "sw_ending_revealed:";

export const ENDING_DIRECT_STATE = { skipEpilogue: true } as const;

export function hasRevealedEnding(runId: string): boolean {
  if (!runId || typeof window === "undefined") return false;
  try {
    return window.sessionStorage.getItem(`${STORAGE_PREFIX}${runId}`) === "1";
  } catch {
    return false;
  }
}

export function markEndingRevealed(runId: string): void {
  if (!runId || typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(`${STORAGE_PREFIX}${runId}`, "1");
  } catch {
    // 忽略无痕模式或存储受限环境异常
  }
}

export function clearEndingRevealed(runId: string): void {
  if (!runId || typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(`${STORAGE_PREFIX}${runId}`);
  } catch {
    // 忽略无痕模式或存储受限环境异常
  }
}
