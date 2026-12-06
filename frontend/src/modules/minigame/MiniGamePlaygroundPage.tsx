import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { v2Api } from "../../shared/api";
import type { MiniGameCatalogItem, MiniGameRecord } from "../../shared/types";
import { ZhihuLoginFeedback } from "../landing/ZhihuLoginFeedback";
import { ZhihuQuickAuthChip } from "../landing/ZhihuQuickAuthChip";
import "../../styles/v2.css";
import "./minigame.css";

export function MiniGamePlaygroundPage() {
  const nav = useNavigate();
  const [games, setGames] = useState<MiniGameCatalogItem[]>([]);
  const [records, setRecords] = useState<MiniGameRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [pageError, setPageError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    void v2Api.authMe().then(() => v2Api.minigameRecords()).then(({ records: saved }) => {
      if (alive) setRecords(saved);
    }).catch(() => { /* The catalog remains playable while records are unavailable. */ });
    v2Api
      .listMinigameCatalog()
      .then((res) => {
        if (!alive) return;
        setGames(res.games ?? []);
        setPageError(null);
      })
      .catch((err: unknown) => {
        if (!alive) return;
        setPageError(String((err as Error)?.message || err));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  const featuredGames = games.filter((g) => g.featured);
  const classicGames = games.filter((g) => !g.featured);

  const renderCard = (game: MiniGameCatalogItem) => {
    const record = records.find((item) => item.game_type === game.type);
    return (
      <article className="mg-lab-card" key={game.type}>
        <div className="mg-lab-card-head">
          <span className="mg-lab-badge">{game.category}</span>
          <span className="mg-lab-time">约 {game.estimated_seconds} 秒</span>
        </div>
        <h2>{game.title}</h2>
        {game.inspiration ? <p className="mg-lab-inspiration">{game.inspiration}</p> : null}
        <p className="mg-lab-summary">{game.summary}</p>
        <div className="mg-lab-card-foot">
          <span className="mg-lab-record">{record ? `试玩 ${record.play_count} 次 · 通关 ${record.pass_count} 次` : "独立舞台"}</span>
          <button
            className="minigame-primary"
            type="button"
            onClick={() => nav(`/v2/minigames/${encodeURIComponent(game.type)}`)}
          >
            进入独立舞台试玩
          </button>
        </div>
      </article>
    );
  };

  return (
    <main className="v2-page is-xuan-theme v2-mg-lab-page mg-lab-page">
      <div className="v2-topbar mg-lab-topbar">
        <Link className="v2-link" to="/v2">
          ← 返回首页
        </Link>
        <span className="v2-meta">小游戏实验室 · 每款均为独立沉浸页面</span>
        <div className="mg-lab-topbar-actions">
          <ZhihuQuickAuthChip />
        </div>
      </div>
      <ZhihuLoginFeedback />

      <section className="v2-hero mg-lab-hero">
        <span className="mg-editorial-cross" aria-hidden="true" />
        <div className="mg-lab-hero-kicker">
          <span className="mg-editorial-mark" aria-hidden="true" />
          <span>NEO-BRUTALIST ARCADE LAB</span>
        </div>
        <h1>过场小游戏实验室</h1>
        <p className="v2-tagline">
          共 {games.length || 8} 款风格各异的独立过场挑战。剧情触发时将切入对应独立小游戏页，游玩结束后自动跳回原对话页继续剧情。
        </p>
      </section>

      {pageError ? (
        <div className="v2-card" role="alert">
          <p className="minigame-error">{pageError}</p>
        </div>
      ) : null}

      {loading ? (
        <div className="v2-card">正在加载小游戏目录…</div>
      ) : (
        <>
          {featuredGames.length > 0 ? (
            <section className="mg-lab-section" aria-label="旗舰新作小游戏列表">
              <div className="mg-lab-section-head">
                <h2>✨ Steam / 4399 灵感 · 6 款旗舰新作</h2>
                <span className="v2-meta">剧情关键节点默认优先触发</span>
              </div>
              <div className="mg-lab-grid">{featuredGames.map(renderCard)}</div>
            </section>
          ) : null}

          <section className="mg-lab-section" aria-label="经典益智小游戏列表">
            <div className="mg-lab-section-head">
              <h2>经典益智 · 精选保留 {classicGames.length || 2} 款挑战</h2>
            </div>
            <div className="mg-lab-grid">{classicGames.map(renderCard)}</div>
          </section>
        </>
      )}
    </main>
  );
}
