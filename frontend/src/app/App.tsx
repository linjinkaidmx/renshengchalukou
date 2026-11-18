import { useLayoutEffect } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { AppShell } from "../components/AppShell";
import { AskUserHost } from "../components/AskUserQuestion";
import { useAskUser } from "../features/ask/useAskUser";
import { LandingPage } from "../pages/LandingPage";
import { IntentWizardPage } from "../pages/IntentWizardPage";
import { IntentReviewPage } from "../pages/IntentReviewPage";
import { OpeningPage } from "../pages/OpeningPage";
import { StoryPage } from "../pages/StoryPage";
import { BranchMapPage } from "../pages/BranchMapPage";
import { EndingPage } from "../pages/EndingPage";
import { HistoryPage } from "../pages/HistoryPage";

function ScrollToTop() {
  const { pathname } = useLocation();
  useLayoutEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: "instant" });
  }, [pathname]);
  return null;
}

/** 全局挂载 Ask User 弹层：任意组件调用 ask() 后，问题在这里渲染 */
function AskUserHostRoot() {
  const { current, answer, dismiss } = useAskUser();
  return <AskUserHost request={current} onAnswer={answer} onDismiss={dismiss} />;
}

export function App() {
  return (
    <>
      <ScrollToTop />
      <AskUserHostRoot />
      <Routes>
      <Route element={<AppShell />}>
        <Route path="/" element={<LandingPage />} />
        <Route path="/guide/:step" element={<IntentWizardPage />} />
        <Route path="/intent/:runId" element={<IntentReviewPage />} />
        <Route path="/opening/:runId" element={<OpeningPage />} />
        <Route path="/story/:runId" element={<StoryPage />} />
        <Route path="/tree/:runId" element={<BranchMapPage />} />
        <Route path="/ending/:runId" element={<EndingPage />} />
        <Route path="/history" element={<HistoryPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
      </Routes>
    </>
  );
}
