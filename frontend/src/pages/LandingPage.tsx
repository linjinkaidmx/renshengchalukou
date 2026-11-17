import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useStoryStore } from "../features/story/useStoryStore";
import type { PlayableCatalog } from "../features/story/story.types";

function nextRoute(run: { run_id: string; status: string }) {
  if (run.status === "intent") return `/intent/${run.run_id}`;
  if (run.status === "opening") return `/opening/${run.run_id}`;
  if (run.status === "completed") return `/ending/${run.run_id}`;
  return `/story/${run.run_id}`;
}

export function LandingPage() {
  const navigate = useNavigate();
  const { state, resetWizard, adapter } = useStoryStore();
  const [catalog, setCatalog] = useState<PlayableCatalog | null>(null);
  const [catalogError, setCatalogError] = useState("");
  const latest = state.runs[0];
  const unfinished = state.runs.find((run) => run.status !== "completed");
  const gateBlocked = adapter.mode === "api" && (!catalog || !catalog.playable_opening_available);

  useEffect(() => {
    let cancelled = false;
    adapter.getCatalog()
      .then((result) => { if (!cancelled) setCatalog(result); })
      .catch((reason) => { if (!cancelled) setCatalogError(reason instanceof Error ? reason.message : "无法连接 Story Weaver 后端。"); });
    return () => { cancelled = true; };
  }, [adapter]);

  const start = () => {
    if (gateBlocked || catalogError) return;
    resetWizard();
    navigate("/guide/1");
  };

  return (
    <div className="landing-page page">
      <section className="landing-hero">
        <div className="landing-copy">
          <div className="eyebrow">LIFE IS A STORY · CHOOSE YOUR WAY</div>
          <h1>人生没有标准答案。<br /><span>走进去，看看另一种可能。</span></h1>
          <p className="landing-description">先选定想经历的故事，再走到每一个真正需要决定的时刻。每次选择，都会把你带向不同的下一幕。</p>
          {catalogError ? <div className="form-error catalog-gate-notice" role="alert">真实后端连接失败：{catalogError}</div> : null}
          {adapter.mode === "api" && catalog && !catalog.playable_opening_available ? (
            <div className="form-error catalog-gate-notice" role="alert" data-testid="empty-catalog-gate">
              {catalog.notice ?? "当前暂无已授权审核的可玩素材。真实故事开局已暂停。"}
            </div>
          ) : null}
          {adapter.mode === "api" && catalog?.skill_execution ? (
            <p className="catalog-skill-evidence" data-testid="skill-execution-evidence">
              FastAPI 已执行 Story Weaver Python Skill · 命令：{String(catalog.skill_execution.command ?? "cards")} · 调用编号：{String(catalog.skill_execution.call_id ?? "已记录")}
            </p>
          ) : null}
          {adapter.mode === "demo" ? <div className="demo-mode-note">演示模式 · 仅使用 synthetic_test 合成素材，非知乎真实帖子。</div> : null}
          <div className="landing-actions">
            <button className="btn btn-primary btn-large" onClick={start} disabled={gateBlocked || Boolean(catalogError)} data-testid="start-story">
              {adapter.mode === "api" && gateBlocked ? "当前暂无可玩素材" : "开始一段故事"} <span>→</span>
            </button>
            {unfinished && !gateBlocked && !catalogError ? <button className="btn btn-secondary" onClick={() => navigate(nextRoute(unfinished))}>继续上次体验</button> : null}
          </div>
          <div className="landing-proof">
            <span><b>01</b> 四题确定意图</span>
            <span><b>02</b> 选择推动故事</span>
            <span><b>03</b> 分支永久保留</span>
          </div>
        </div>
        <div className="landing-art" aria-label="多条故事路线的示意图">
          <div className="art-orbit orbit-one" />
          <div className="art-orbit orbit-two" />
          <div className="art-center">
            <span className="art-spark">✳</span>
            <strong>下一步</strong>
            <small>由你决定</small>
          </div>
          <div className="art-node art-node-a"><span>01</span><strong>接受机会</strong><small>向前一步</small></div>
          <div className="art-node art-node-b"><span>02</span><strong>留在原地</strong><small>守住重要的事</small></div>
          <div className="art-node art-node-c"><span>03</span><strong>重新协商</strong><small>寻找新可能</small></div>
          <div className="art-path art-path-a" />
          <div className="art-path art-path-b" />
          <div className="art-path art-path-c" />
          <div className="art-caption">ONE LIFE · MANY DIRECTIONS</div>
        </div>
      </section>

      <section className="landing-lower">
        <div className="landing-intro">
          <div className="eyebrow">HOW IT WORKS</div>
          <h2>不是看完一个故事。<br />而是亲自走一遍。</h2>
        </div>
        <div className="feature-grid">
          <article className="feature-card"><span className="feature-number">01</span><h3>说清你想经历什么</h3><p>四道固定问题，确定题材、时长、类型和人物事件限定。</p></article>
          <article className="feature-card"><span className="feature-number">02</span><h3>从开场走进人生</h3><p>可以换一个开场，也可以微调意图。确认后进入第一人称故事。</p></article>
          <article className="feature-card"><span className="feature-number">03</span><h3>把没走的路留下</h3><p>每个行动都会形成分支。回到起点开启新周目，探索另一种结局。</p></article>
        </div>
      </section>

      <section className="landing-resume panel">
        <div>
          <div className="eyebrow">YOUR STORY ARCHIVE</div>
          <h3>{latest ? "继续整理你走过的路" : "你的故事，从这里开始"}</h3>
          <p>{latest ? `已保存 ${state.runs.length} 段故事体验，刷新页面也会保留进度。` : "每一次选择都会被保存。你可以随时回来，继续走完自己的故事。"}</p>
        </div>
        <Link className="text-link" to="/history">查看历史记录 <span>→</span></Link>
      </section>
    </div>
  );
}
