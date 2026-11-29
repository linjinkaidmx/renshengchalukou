import { useEffect, useState } from "react";

export function DesktopFullscreen({ cover }: { cover: boolean }) {
  const [active, setActive] = useState(() => Boolean(document.fullscreenElement));
  const [hint, setHint] = useState("");

  useEffect(() => {
    const sync = () => { setActive(Boolean(document.fullscreenElement)); setHint(""); };
    document.addEventListener("fullscreenchange", sync);
    return () => document.removeEventListener("fullscreenchange", sync);
  }, []);

  async function toggle() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch {
      setHint("请从浏览器菜单进入全屏。");
    }
  }

  return (
    <div className={`desktop-fullscreen${cover ? " on-cover" : ""}`}>
      <button type="button" aria-label={active ? "退出全屏" : "进入全屏"} aria-pressed={active}
        onClick={toggle} onBlur={() => setHint("")}>
        <span className="desktop-fullscreen__sheen" aria-hidden="true" />
        <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none"
          stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
          <path d={active ? "M3 8h5V3m13 5h-5V3M3 16h5v5m13-5h-5v5" : "M9 3H3v6m12-6h6v6M3 15v6h6m12-6v6h-6"} />
        </svg>
        <span className="desktop-fullscreen__label">{active ? "退出全屏" : "全屏"}</span>
      </button>
      {hint && <span role="status">{hint}</span>}
    </div>
  );
}
