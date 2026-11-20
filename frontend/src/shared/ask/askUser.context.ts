// Ask User 工具 —— Context
import { createContext } from "react";
import type { AskAnswerValue, AskUserRequest, AskUserResponse } from "./askUser.types";

export interface AskUserContextValue {
  /** 当前展示的问题（null 表示空闲） */
  current: AskUserRequest | null;
  /** 抛出问题给用户，阻塞等待作答后 resolve */
  ask: (request: AskUserRequest) => Promise<AskUserResponse>;
  /** 提交答案 */
  answer: (answers: Record<string, AskAnswerValue>, response?: string) => void;
  /** 用户主动放弃 */
  dismiss: () => void;
}

export const AskUserContext = createContext<AskUserContextValue | null>(null);
