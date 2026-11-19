// 结局页：分页因果结局 + 看山结语 + 本局真实原帖清单 + 开新周目。

import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { paginateNarrative } from "../../features/story/paginateNarrative";
import { v2Api } from "../api";
import type { StoryRun } from "../types";

export function V2EndingPage() {
  const { runId = "" } = useParams();
  const nav = useNavigate();
  const [run, setRun] = useState<StoryRun | null>(null);
  const [pageState, setPageState] = useState<{ key: string; index: number }>({ key: runId, index: 0 });
  const pageIndex = pageState.key === runId ? pageState.index : 0;
  const setPageIndex = (updater: number | ((prev: number) => number)) =>
    setPageState((prev) => {
      const cur = prev.key === runId ? prev.index : 0;
      const next = typeof updater === "function" ? updater(cur) : updater;
      return { key: runId, index: next };
    });

  useEffect(() => {
    v2Api.getRun(runId).then((r) => setRun(r.run)).catch(() => {});
  }, [runId]);

  const endingNode = run?.tree?.current_node_id ? run.tree.nodes?.[run.tree.current_node_id] : undefined;
  const pages = paginateNarrative(run?.ending_text, endingNode?.pages);
  const safePageIndex = Math.min(pageIndex, Math.max(0, pages.length - 1));
  const currentText = pages[safePageIndex] ?? "（结局生成中）";
  const atLastPage = safePageIndex >= Math.max(0, pages.length - 1);

  return (
    <main className="v2-page">
      <div className="v2-topbar">
        <button className="v2-link" onClick={() => nav("/v2")}>← 首页</button>
        <span className="v2-meta">
          结局 · 一个周目{pages.length > 1 ? ` · 第 ${safePageIndex + 1} / ${pages.length} 页` : ""}
        </span>
        <button className="v2-link" onClick={() => nav(`/v2/tree/${runId}`)}>分支地图</button>
      </div>
      {!run ? <p>加载结局…</p> : (
        <>
          <section className="v2-card v2-story">
            <h2 className="v2-h2">后来</h2>
            <div className="v2-narrative">
              {currentText.split(/\n\n+/).filter(Boolean).map((p, i) => <p key={i}>{p}</p>)}
            </div>

            {pages.length > 1 && (
              <div className="v2-pager" aria-label="结局分页导航">
                <button
                  type="button"
                  className="v2-pager-btn"
                  disabled={safePageIndex <= 0}
                  onClick={() => setPageIndex((i) => Math.max(0, i - 1))}
                >
                  ← 上一页
                </button>
                <div className="v2-page-dots">
                  {pages.map((_, idx) => (
                    <button
                      key={idx}
                      type="button"
                      aria-label={`第 ${idx + 1} 页`}
                      className={`v2-page-dot ${idx === safePageIndex ? "active" : ""}`}
                      onClick={() => setPageIndex(idx)}
                    />
                  ))}
                </div>
                {!atLastPage ? (
                  <button
                    type="button"
                    className="v2-pager-btn primary"
                    onClick={() => setPageIndex((i) => Math.min(pages.length - 1, i + 1))}
                  >
                    下一页 →
                  </button>
                ) : (
                  <span className="v2-page-status">全篇完</span>
                )}
              </div>
            )}

            {atLastPage && endingNode?.kan_shan && (
              <blockquote className="v2-kanshan">看山：{endingNode.kan_shan}</blockquote>
            )}
          </section>
          <section className="v2-card">
            <h2 className="v2-h2">本局走过的真实知乎经历（{run.sources.length} 条）</h2>
            <ul className="v2-list">
              {run.sources.map((s, i) => (
                <li key={i}>
                  {s.role && <span className="v2-badge">{s.role}</span>}{" "}
                  {s.url ? (
                    <a href={s.url} target="_blank" rel="noreferrer">{s.title || s.source_id}</a>
                  ) : (
                    <span>{s.title || s.source_id}</span>
                  )}
                  {s.author_name ? ` · ${s.author_name}` : ""}
                </li>
              ))}
            </ul>
          </section>
          <button className="v2-primary" onClick={() => nav("/v2")}>再走一条路（新周目）</button>
        </>
      )}
    </main>
  );
}
