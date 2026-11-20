import type { ReactNode } from "react";
import { BrowserRouter } from "react-router-dom";
import { AskUserProvider } from "../shared/ask/askUser.provider";

export function AppProviders({ children }: { children: ReactNode }) {
  return (
    <BrowserRouter>
      <AskUserProvider>{children}</AskUserProvider>
    </BrowserRouter>
  );
}
