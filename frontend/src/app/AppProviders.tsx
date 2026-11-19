import type { ReactNode } from "react";
import { BrowserRouter } from "react-router-dom";
import { StoryProvider } from "../features/story/story.store";
import { AskUserProvider } from "../features/ask/askUser.provider";

export function AppProviders({ children }: { children: ReactNode }) {
  return (
    <BrowserRouter>
      <StoryProvider>
        <AskUserProvider>{children}</AskUserProvider>
      </StoryProvider>
    </BrowserRouter>
  );
}
