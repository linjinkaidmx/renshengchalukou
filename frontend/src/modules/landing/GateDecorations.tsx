/** 第一幕序章与存档恢复页共用的宣纸青绿装饰组件。 */

export function ClassicalPlaqueBadge({
  text,
  accent = false,
  className = "",
}: {
  text: string;
  accent?: boolean;
  className?: string;
}) {
  return (
    <div className={`v2-plaque-wrap ${accent ? "is-accent" : ""} ${className}`.trim()}>
      <span className="v2-plaque-line v2-plaque-line--left" aria-hidden="true" />
      <div className="v2-plaque-frame">
        <svg className="v2-plaque-svg" viewBox="0 0 180 34" preserveAspectRatio="none" aria-hidden="true">
          <path
            d="M15,1.5 L165,1.5 C168.5,1.5 170.5,4.2 172.2,6.8 C175.6,8.8 178.5,12.6 178.5,17 C178.5,21.4 175.6,25.2 172.2,27.2 C170.5,29.8 168.5,32.5 165,32.5 L15,32.5 C11.5,32.5 9.5,29.8 7.8,27.2 C4.4,25.2 1.5,21.4 1.5,17 C1.5,12.6 4.4,8.8 7.8,6.8 C9.5,4.2 11.5,1.5 15,1.5 Z"
            fill={accent ? "rgba(201, 166, 118, 0.16)" : "rgba(246, 239, 227, 0.48)"}
            stroke={accent ? "#b08850" : "#5c6e65"}
            strokeWidth="1.05"
            strokeOpacity={accent ? "0.86" : "0.76"}
          />
          <path
            d="M16.5,4 L163.5,4 C166.2,4 168,6.2 169.5,8.4 C172.6,10.1 175,13.2 175,17 C175,20.8 172.6,23.9 169.5,25.6 C168,27.8 166.2,30 163.5,30 L16.5,30 C13.8,30 12,27.8 10.5,25.6 C7.4,23.9 5,20.8 5,17 C5,13.2 7.4,10.1 10.5,8.4 C12,6.2 13.8,4 16.5,4 Z"
            fill="none"
            stroke={accent ? "#c9a676" : "#6b7d73"}
            strokeWidth="0.65"
            strokeOpacity={accent ? "0.6" : "0.42"}
          />
          <circle cx="8.2" cy="17" r="1" fill={accent ? "#b58d54" : "#5c6e65"} fillOpacity="0.68" />
          <circle cx="171.8" cy="17" r="1" fill={accent ? "#b58d54" : "#5c6e65"} fillOpacity="0.68" />
        </svg>
        <span className="v2-plaque-text">{text}</span>
      </div>
      <span className="v2-plaque-line v2-plaque-line--right" aria-hidden="true" />
    </div>
  );
}

/** 复用封面标题下方鎏金毛笔波纹 SVG。 */
export function GoldenBrushSwoosh({ gradientId = "v2GateSwooshGrad" }: { gradientId?: string }) {
  return (
    <div className="v2-gate-swoosh" aria-hidden="true">
      <svg viewBox="0 0 340 28" fill="none">
        <defs>
          <linearGradient id={gradientId} x1="4%" y1="60%" x2="98%" y2="25%">
            <stop offset="0%" stopColor="#e3cda9" stopOpacity="0.06" />
            <stop offset="16%" stopColor="#dac098" stopOpacity="0.68" />
            <stop offset="48%" stopColor="#c39d6b" stopOpacity="0.95" />
            <stop offset="74%" stopColor="#cba97a" stopOpacity="0.9" />
            <stop offset="92%" stopColor="#c6a579" stopOpacity="0.6" />
            <stop offset="100%" stopColor="#c1a074" stopOpacity="0.08" />
          </linearGradient>
        </defs>
        <path
          d="M8,22 C50,11 98,5 154,14 C206,22 252,20 332,3 C256,25 204,29 150,19 C98,10 52,14 8,22 Z"
          fill={`url(#${gradientId})`}
        />
      </svg>
    </div>
  );
}
