import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useStoryStore } from "../features/story/useStoryStore";
import { useAskUser } from "../features/ask/useAskUser";
import type { StoryNode } from "../features/story/story.types";
import { GENRE_LABELS, paginateNarrative } from "../features/story/paginateNarrative";
import { SourceCard } from "../components/SourceCard";
import { ParagraphText } from "../components/ParagraphText";

export function StoryPage() {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const { state, adapter, getNode, choose } = useStoryStore();
  const { ask } = useAskUser();
  const run = state.runs.find((item) => item.run_id === runId);
  const nodeId = run?.current_node_id ?? "";
  const [node, setNode] = useState<StoryNode | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pageState, setPageState] = useState<{ key: string; index: number }>({
    key: "",
    index: 0,
  });

  useEffect(() => {
    if (run?.status === "completed") navigate(`/ending/${runId}`, { replace: true });
  }, [run?.status, runId, navigate]);

  useEffect(() => {
    if (!run || !nodeId || run.status === "completed") return;
    let cancelled = false;
    getNode(runId, nodeId).then((result) => { if (!cancelled) setNode(result); }).catch((reason) => { if (!cancelled) setError(reason instanceof Error ? reason.message : "故事节点加载失败。"); });
    return () => { cancelled = true; };
  }, [runId, nodeId, getNode, run]);

  if (!run) return <div className="page-narrow empty-state panel"><h2>没有找到这段故事</h2><button className="btn btn-primary" onClick={()=>navigate("/")}>返回首页</button></div>;
  if (run.status === "completed") return null;
  const tree = run.branch_tree;
  const active = tree?.playthroughs.find((item) => item.playthrough_id === tree.active_playthrough_id);
  const decisionNumber = active?.path.length ?? 1;
  const targetValue = tree?.target_decisions;
  const target = Array.isArray(targetValue) ? targetValue[1] : targetValue ?? run.intent.target_decisions[1];

  const activeNodeKey = node?.node_id ?? nodeId;
  const pages = node ? paginateNarrative(node.narrative_text, node.pages) : [];
  const pageIndex = pageState.key === activeNodeKey ? pageState.index : 0;
  const safePageIndex = Math.min(pageIndex, Math.max(0, pages.length - 1));
  const currentPageText = pages[safePageIndex] ?? node?.narrative_text ?? "";
  const atLastPage = safePageIndex >= Math.max(0, pages.length - 1);

  const rawGenre = node?.genre || node?.genre_tags?.[0] || run.intent.genre_tags?.[0] || "";
  const genreLabel = rawGenre ? GENRE_LABELS[rawGenre] || rawGenre : "";

  const goToPage = (updater: number | ((prev: number) => number)) => {
    setPageState((prev) => {
      const cur = prev.key === activeNodeKey ? prev.index : 0;
      const next = typeof updater === "function" ? updater(cur) : updater;
      const clamped = Math.max(0, Math.min(Math.max(0, pages.length - 1), next));
      return { key: activeNodeKey, index: clamped };
    });
    window.scrollTo?.({ top: 0, behavior: "smooth" });
  };

  const selectChoice = async (choiceId: string) => {
    if (!node) return;
    const picked = node.choices.find((c) => c.id === choiceId);
    if (!picked) return;
    setBusy(true); setError("");
    try {
      // Ask User：向后端请求贴合当前切片张力与前情的反问卡片（Demo/异常平滑回退）
      const fallbackQuestion = `你选择了「${picked.label}」，确认要沿着这条路继续吗？`;
      const fallbackRequest = {
        requestId: `choice-${runId}-${node.node_id}`,
        questions: [
          {
            question: fallbackQuestion,
            header: "确认抉择",
            options: [
              { label: "确认走这条路", description: picked.hint || "按所选方向推进故事" },
              { label: "再想想", description: "回到选项，重新考虑" },
            ],
          },
        ],
      };

      const askRequest = adapter.getAskUserQuestions
        ? await adapter.getAskUserQuestions(runId, {
            phase: "pre_choice",
            nodeId: node.node_id,
            choiceId,
          }).catch(() => fallbackRequest)
        : fallbackRequest;

      const resp = await ask(askRequest);

      const qText = askRequest.questions[0]?.question ?? fallbackQuestion;
      const confirmed = resp.answers[qText];
      if (resp.dismissed || confirmed === "再想想") {
        setBusy(false);
        return;
      }

      const updatedRun = await choose(runId, node.node_id, choiceId, resp);
      if (updatedRun.status === "completed") {
        navigate("/ending/" + runId);
        return;
      }
      if (updatedRun.current_node_id) {
        const fresh = await getNode(runId, updatedRun.current_node_id);
        setNode(fresh);
        window.scrollTo?.({ top: 0, behavior: "smooth" });
      }
    } catch (reason) { setError(reason instanceof Error ? reason.message : "这次选择没有保存，请重试。"); }
    finally { setBusy(false); }
  };

  return (
    <div className="story-page page-narrow">
      <div className="story-toolbar">
        <div><div className="eyebrow">YOUR STORY IN PROGRESS</div><strong>{run.title}</strong></div>
        <button className="tree-link" onClick={()=>navigate(`/tree/${runId}`)}>分支地图 <span>↗</span></button>
      </div>
      <div className="story-progress">
        <div className="story-progress-label"><span>第 {decisionNumber} / {target} 次关键选择</span><span>{Math.min(100,Math.round((decisionNumber/target)*100))}%</span></div>
        <div className="story-progress-track"><span style={{width:`${Math.min(100,(decisionNumber/target)*100)}%`}} /></div>
      </div>
      {node ? (
        <article className="story-scene panel">
          <div className="scene-meta">
            <span>故事节点 {decisionNumber.toString().padStart(2,"0")}</span>
            <span className="scene-meta-line" />
            <span>{node.event_summary}</span>
            {genreLabel ? <span className="scene-genre-pill">{genreLabel}</span> : null}
            {pages.length > 1 ? (
              <span className="scene-page-badge">第 {safePageIndex + 1} / {pages.length} 页</span>
            ) : null}
          </div>
          <ParagraphText className="scene-narrative serif" text={currentPageText} />

          {pages.length > 1 ? (
            <>
              <div className="scene-pager" aria-label="章节分页导航">
                <button
                  type="button"
                  className="scene-pager-btn"
                  disabled={safePageIndex <= 0}
                  onClick={() => goToPage((i) => i - 1)}
                >
                  ← 上一页
                </button>
                <div className="scene-page-dots">
                  {pages.map((_, idx) => (
                    <button
                      key={idx}
                      type="button"
                      aria-label={`第 ${idx + 1} 页`}
                      className={`scene-page-dot ${idx === safePageIndex ? "active" : ""}`}
                      onClick={() => goToPage(idx)}
                    />
                  ))}
                </div>
                {!atLastPage ? (
                  <button
                    type="button"
                    className="scene-pager-btn primary"
                    onClick={() => goToPage((i) => i + 1)}
                  >
                    下一页 →
                  </button>
                ) : (
                  <span className="scene-page-status">本回合末页 · 请做选择</span>
                )}
              </div>
              {!atLastPage ? (
                <div className="scene-continue-hint">
                  读完本回合全部 {pages.length} 页后将出现新的岔路口选择
                </div>
              ) : null}
            </>
          ) : null}

          {atLastPage ? (
            <>
              {node.kan_shan_comment ? <div className="kan-shan-comment"><span className="kan-shan-mark">山</span><p>{node.kan_shan_comment}</p></div> : null}
              <div className="scene-source"><SourceCard source={node.source_ref} compact /></div>
              <div className="scene-divider" />
              <div className="choice-heading"><div><div className="eyebrow">THE CROSSROAD</div><h2>{node.decision_prompt ?? "这段人生，暂时走到了这里。"}</h2></div><span>选择一条路</span></div>
              <div className="choice-list">
                {node.choices.map((choice,index)=>(
                  <button key={choice.id} className="story-choice" onClick={()=>selectChoice(choice.id)} disabled={busy} data-testid={`choice-${index+1}`}>
                    <span className="choice-letter">{String.fromCharCode(65+index)}</span><span className="choice-copy"><strong>{choice.label}</strong><small>{choice.hint}</small></span><span className="choice-arrow">→</span>
                  </button>
                ))}
              </div>
              {error ? <div className="form-error" role="alert">{error}</div> : null}
              {busy ? <div className="choice-loading">正在沿着这条路继续…</div> : null}
            </>
          ) : null}
        </article>
      ) : <div className="panel loading-panel">正在展开下一幕…</div>}
      <div className="story-bottom-note"><span>◇</span> 你没有选择的路线会留在分支地图中，可以在新周目重新体验。</div>
    </div>
  );
}
