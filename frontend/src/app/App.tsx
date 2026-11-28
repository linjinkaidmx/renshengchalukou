import { useLayoutEffect } from "react";
import { Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import { AskUserHost } from "../shared/ask/AskUserQuestion";
import { useAskUser } from "../shared/ask/useAskUser";
import { V2LandingPage } from "../v2/pages/LandingPage";
import { V2OpeningPage } from "../v2/pages/OpeningPage";
import { V2StoryPage } from "../v2/pages/StoryPage";
import { V2TreePage } from "../v2/pages/TreePage";
import { V2LedgerPage } from "../v2/pages/LedgerPage";
import { V2EndingPage } from "../v2/pages/EndingPage";
import { MiniGamePlayPage } from "../v2/pages/MiniGamePlayPage";
import { MiniGamePlaygroundPage } from "../v2/pages/MiniGamePlaygroundPage";
import { BgmHost } from "../v2/music/BgmHost";

function ScrollToTop() {
  const { pathname } = useLocation();
  useLayoutEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: "instant" });
  }, [pathname]);
  return null;
}

/** The illustrated cover has its own document so its full-screen styles and animation
 * loop never affect the guide, reader, account panel or minigames. */
function JourneyCover() {
  const { hash } = useLocation();
  useLayoutEffect(() => {
    const archive = hash === "#story-archives" ? hash : "";
    window.location.replace("/life-crossroads/index.html" + archive);
  }, [hash]);
  return null;
}

/** 全局挂载 Ask User 弹层：任意组件调用 ask() 后，问题在这里渲染 */
function AskUserHostRoot() {
  const { current, answer, dismiss } = useAskUser();
  return <AskUserHost request={current} onAnswer={answer} onDismiss={dismiss} />;
}

function StoryRoute({ Page }: { Page: typeof V2StoryPage }) {
  const { runId } = useParams();
  return <Page key={runId} />;
}

export function App() {
  return (
    <>
      <ScrollToTop />
      <AskUserHostRoot />
      <BgmHost />
      <Routes>
        {/* 新内核 v2 主线：中枢 + 账本三表 + 滑动窗口树 */}
        <Route path="/" element={<JourneyCover />} />
        <Route path="/v2" element={<JourneyCover />} />
        <Route path="/v2/guide" element={<V2LandingPage key="guide" openGuide />} />
        <Route path="/v2/archives" element={<V2LandingPage key="archives" />} />
        <Route path="/v2/opening/:runId" element={<StoryRoute Page={V2OpeningPage} />} />
        <Route path="/v2/story/:runId" element={<StoryRoute Page={V2StoryPage} />} />
        <Route path="/v2/story/:runId/minigame/:gameType/:sessionId" element={<MiniGamePlayPage />} />
        <Route path="/v2/tree/:runId" element={<V2TreePage />} />
        <Route path="/v2/ledger/:runId" element={<V2LedgerPage />} />
        <Route path="/v2/ending/:runId" element={<StoryRoute Page={V2EndingPage} />} />
        <Route path="/v2/minigames" element={<MiniGamePlaygroundPage />} />
        <Route path="/v2/minigames/:gameType" element={<MiniGamePlayPage />} />
        <Route path="*" element={<Navigate to="/v2" replace />} />
      </Routes>
    </>
  );
}
