import { useLayoutEffect } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { AppShell } from "../components/AppShell";
import { LandingPage } from "../pages/LandingPage";
import { GuidedConversationPage } from "../pages/GuidedConversationPage";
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

export function App() {
  return (
    <>
      <ScrollToTop />
      <Routes>
      <Route element={<AppShell />}>
        <Route path="/" element={<LandingPage />} />
        <Route path="/guide" element={<GuidedConversationPage />} />
        <Route path="/guide/:step" element={<Navigate to="/guide" replace />} />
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
