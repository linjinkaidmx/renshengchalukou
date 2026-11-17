export function TagChip({ label, selected = false, onClick, disabled = false, tone = "default" }: { label: string; selected?: boolean; onClick?: () => void; disabled?: boolean; tone?: "default" | "positive" | "negative" }) {
  if (!onClick) return <span className={`tag ${selected ? "tag-blue" : ""}`}>{label}</span>;
  return <button type="button" className={`tag-chip ${selected ? "selected" : ""} ${tone}`} aria-pressed={selected} disabled={disabled} onClick={onClick}>{selected ? <span>✓</span> : <span className="tag-plus">＋</span>}{label}</button>;
}
