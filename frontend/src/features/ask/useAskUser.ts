// Ask User 工具 —— 消费 hook（沿用 useStoryStore 的 useStoryStore 约定）
import { useContext } from "react";
import { AskUserContext } from "./askUser.context";

export function useAskUser() {
  const value = useContext(AskUserContext);
  if (!value) throw new Error("useAskUser 必须在 AskUserProvider 内使用。");
  return value;
}
