import type { ReactNode } from "react";
import { BrowserRouter } from "react-router-dom";
import { StoryProvider } from "../features/story/story.store";

export function AppProviders({ children }: { children: ReactNode }) {
  return <BrowserRouter><StoryProvider>{children}</StoryProvider></BrowserRouter>;
}
