import { NavLink, Outlet, Link } from "react-router-dom";
import { SaveIndicator } from "./SaveIndicator";
import { useStoryStore } from "../features/story/useStoryStore";

export function AppShell() {
  const { state, adapter } = useStoryStore();
  const isDemo = adapter.mode === "demo";
  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner page">
          <Link className="brand" to="/" aria-label="人生岔路口首页">
            <span className="brand-mark"><span /><span /><span /></span>
            <span className="brand-copy"><strong>人生岔路口</strong><small>STORY WEAVER</small></span>
          </Link>
          <nav className="top-nav" aria-label="主导航">
            <NavLink to="/" end>开始体验</NavLink>
            <NavLink to="/history">我的故事</NavLink>
          </nav>
          <div className="topbar-meta">
            <span className={isDemo ? "top-demo-pill" : "top-api-pill"}><i />{isDemo ? "合成素材演示" : "真实 Skill 接入"}</span>
            <SaveIndicator mode={adapter.mode} />
          </div>
        </div>
      </header>
      <div className={isDemo ? "global-demo-ribbon" : "global-api-ribbon"}>
        <span className="demo-ribbon-icon">!</span>
        <span>{isDemo
          ? "演示模式 · 当前故事由 synthetic_test 合成素材构成，非知乎真实帖子，不含真实作者或知乎来源链接。"
          : "真实模式 · 只使用正式 approved_catalog.json 中通过授权、人工审核、隐私审核与发布门禁的素材。"
        }</span>
      </div>
      {state.backendError ? <div className="persistence-alert page" role="alert">真实后端连接异常：{state.backendError}</div> : null}
      {state.persistenceError ? <div className="persistence-alert page" role="alert">{state.persistenceError}</div> : null}
      <main className="main-content"><Outlet /></main>
      <footer className="site-footer page">
        <span>人生岔路口 · 从一次选择，走进另一种可能</span>
        <span>{isDemo ? "STORY WEAVER / SYNTHETIC DEMO" : "STORY WEAVER / FASTAPI + PYTHON SKILL"}</span>
      </footer>
    </div>
  );
}
