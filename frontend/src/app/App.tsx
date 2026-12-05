import { useLayoutEffect, useRef, type ComponentType } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate, useParams } from "react-router-dom";
import { AskUserHost } from "../shared/ask/AskUserQuestion";
import { useAskUser } from "../shared/ask/useAskUser";
import { V2LandingPage } from "../modules/landing/LandingPage";
import { ZhihuLoginFeedback } from "../modules/landing/ZhihuLoginFeedback";
import { V2OpeningPage } from "../modules/story/OpeningPage";
import { V2StoryPage } from "../modules/story/StoryPage";
import { V2TreePage } from "../modules/story/TreePage";
import { V2LedgerPage } from "../modules/story/LedgerPage";
import { V2EndingPage } from "../modules/story/EndingPage";
import { ReplayJourneyPage } from "../modules/story/ReplayJourneyPage";
import { CommunityPage } from "../modules/community/CommunityPage";
import { SharedStoryPage } from "../modules/community/SharedStoryPage";
import { MiniGamePlayPage } from "../modules/minigame/MiniGamePlayPage";
import { MiniGamePlaygroundPage } from "../modules/minigame/MiniGamePlaygroundPage";
import { BgmHost } from "../modules/music/BgmHost";
import { bgmPlayer } from "../modules/music/bgmPlayer";
import { DesktopFullscreen } from "./DesktopFullscreen";

function ScrollToTop() {
  const { pathname, hash } = useLocation();
  useLayoutEffect(() => {
    const section = hash ? document.getElementById(hash.slice(1)) : null;
    if (section) section.scrollIntoView({ block: "nearest", behavior: "instant" });
    else window.scrollTo({ top: 0, left: 0, behavior: "instant" });
  }, [pathname, hash]);
  return null;
}

/** Keep the illustration's styles and canvas isolated while the game owns navigation. */
function JourneyCover() {
  const frame = useRef<HTMLIFrameElement>(null);
  const navigate = useNavigate();
  const { hash } = useLocation();
  useLayoutEffect(() => {
    bgmPlayer.leaveGame();
    function openGamePage(event: MessageEvent) {
      if (event.origin !== location.origin || event.source !== frame.current?.contentWindow) return;
      const message = event.data;
      if (message?.type !== "journey:navigate" || typeof message.path !== "string" || !message.path.startsWith("/v2/")) return;
      const target = new URL(message.path, location.origin);
      if (target.origin === location.origin && target.pathname.startsWith("/v2/")) {
        navigate(target.pathname + target.search + target.hash);
      }
    }
    window.addEventListener("message", openGamePage);
    return () => window.removeEventListener("message", openGamePage);
  }, [navigate]);
  return <>
    <iframe ref={frame} className="journey-cover-frame" title="人生岔路口 · 旅途首页"
      src={"/life-crossroads/cover.html?embedded=1" + hash} />
    <ZhihuLoginFeedback onCover />
  </>;
}

/** 全局挂载 Ask User 弹层：任意组件调用 ask() 后，问题在这里渲染 */
function AskUserHostRoot() {
  const { current, answer, dismiss } = useAskUser();
  return <AskUserHost request={current} onAnswer={answer} onDismiss={dismiss} />;
}

function StoryRoute({ Page }: { Page: ComponentType }) {
  const { runId } = useParams();
  return <Page key={runId} />;
}

export function App() {
  const { pathname } = useLocation();
  const cover = ["/", "/v2", "/v2/", "/life-crossroads/index.html"].includes(pathname);
  return (
    <>
      <ScrollToTop />
      <AskUserHostRoot />
      <DesktopFullscreen cover={cover} />
      {!cover && <BgmHost />}
      <Routes>
        {/* 新内核 v2 主线：中枢 + 账本三表 + 滑动窗口树 */}
        <Route path="/" element={<JourneyCover />} />
        <Route path="/v2" element={<JourneyCover />} />
        <Route path="/life-crossroads/index.html" element={<JourneyCover />} />
        <Route path="/v2/guide" element={<V2LandingPage key="guide" openGuide />} />
        <Route path="/v2/archives" element={<V2LandingPage key="archives" />} />
        <Route path="/v2/opening/:runId" element={<StoryRoute Page={V2OpeningPage} />} />
        <Route path="/v2/story/:runId" element={<StoryRoute Page={V2StoryPage} />} />
        <Route path="/v2/story/:runId/minigame/:gameType/:sessionId" element={<MiniGamePlayPage />} />
        <Route path="/v2/tree/:runId" element={<V2TreePage />} />
        <Route path="/v2/ledger/:runId" element={<V2LedgerPage />} />
        <Route path="/v2/ending/:runId" element={<StoryRoute Page={V2EndingPage} />} />
        <Route path="/v2/replay/:runId" element={<StoryRoute Page={ReplayJourneyPage} />} />
        <Route path="/v2/community" element={<CommunityPage />} />
        <Route path="/v2/share/:postId" element={<SharedStoryPage />} />
        <Route path="/v2/minigames" element={<MiniGamePlaygroundPage />} />
        <Route path="/v2/minigames/:gameType" element={<MiniGamePlayPage />} />
        <Route path="*" element={<Navigate to="/v2" replace />} />
      </Routes>
    </>
  );
}
