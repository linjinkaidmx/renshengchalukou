// Ask User 工具 —— Provider（把运行时提升为全局 Context，任意组件可用）
import { useCallback, useMemo, useRef, useState, type ReactNode } from "react";
import type { AskUserRequest, AskUserResponse, AskAnswerValue } from "./askUser.types";
import { AskUserContext, type AskUserContextValue } from "./askUser.context";

interface PendingAsk {
  request: AskUserRequest;
  resolve: (response: AskUserResponse) => void;
}

export function AskUserProvider({ children }: { children: ReactNode }) {
  const [current, setCurrent] = useState<AskUserRequest | null>(null);
  const pendingRef = useRef<PendingAsk | null>(null);

  const ask = useCallback((request: AskUserRequest): Promise<AskUserResponse> => {
    return new Promise<AskUserResponse>((resolve) => {
      pendingRef.current = { request, resolve };
      setCurrent(request);
    });
  }, []);

  const answer = useCallback(
    (answers: Record<string, AskAnswerValue>, response?: string) => {
      const pending = pendingRef.current;
      if (!pending || !current) return;
      pending.resolve({
        requestId: current.requestId,
        answers,
        response,
        dismissed: false,
      });
      pendingRef.current = null;
      setCurrent(null);
    },
    [current],
  );

  const dismiss = useCallback(() => {
    const pending = pendingRef.current;
    if (!pending || !current) return;
    pending.resolve({ requestId: current.requestId, answers: {}, dismissed: true });
    pendingRef.current = null;
    setCurrent(null);
  }, [current]);

  const value = useMemo<AskUserContextValue>(
    () => ({ current, ask, answer, dismiss }),
    [current, ask, answer, dismiss],
  );

  return <AskUserContext.Provider value={value}>{children}</AskUserContext.Provider>;
}
