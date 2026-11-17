import { useContext } from "react";
import { StoryContext } from "./story.context";

export function useStoryStore() {
  const value = useContext(StoryContext);
  if (!value) throw new Error("useStoryStore 必须在 StoryProvider 内使用。");
  return value;
}
