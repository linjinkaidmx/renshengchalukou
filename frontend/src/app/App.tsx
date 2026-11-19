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
import { V2LandingPage } from "../v2/pages/LandingPage";
import { V2OpeningPage } from "../v2/pages/OpeningPage";
import { V2StoryPage } from "../v2/pages/StoryPage";
import { V2TreePage } from "../v2/pages/TreePage";
import { V2LedgerPage } from "../v2/pages/LedgerPage";
import { V2EndingPage } from "../v2/pages/EndingPage";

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
      {/* 新内核 v2：严格按产品架构蓝图（中枢 + 账本三表 + 滑动窗口树） */}
      <Route path="/v2" element={<V2LandingPage />} />
      <Route path="/v2/opening/:runId" element={<V2OpeningPage />} />
      <Route path="/v2/story/:runId" element={<V2StoryPage />} />
      <Route path="/v2/tree/:runId" element={<V2TreePage />} />
      <Route path="/v2/ledger/:runId" element={<V2LedgerPage />} />
      <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
      <Route element={<AppShell />}>
        <Route path="/" element={<LandingPage />} />
        <Route path="/guide" element={<Navigate to="/guide/1" replace />} />
        <Route path="/guide/:step" element={<IntentWizardPage />} />
        <Route path="/legacy-guide/:step" element={<Navigate to="/guide" replace />} />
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
