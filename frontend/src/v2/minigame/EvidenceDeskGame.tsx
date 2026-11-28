import { useCallback, useEffect, useRef, useState } from "react";
import { minigameSfx } from "./minigameAudio";

interface EvidenceField {
  key: string;
  label: string;
  value: string;
}

interface ReferenceRow {
  label: string;
  value: string;
}

interface EvidenceDoc {
  doc_id: string;
  doc_type: string;
  title: string;
  stamp_code: string;
  reference?: ReferenceRow[];
  fields: EvidenceField[];
  rules: string[];
}

interface EvidenceDecision {
  verdict: "approve" | "reject";
  flaw_key: string | null;
}

interface EvidenceDeskGameProps {
  sessionId: string;
  challenge: Record<string, unknown>;
  busy?: boolean;
  onSubmit: (answer: Record<string, unknown>) => void;
}

/**
 * 证物核查台（升级版 · 借鉴 Steam《Papers, Please》）：
 * 50 秒倒计时内，把左侧待审案卷与右侧「系统备案底档 + 红头细则」交叉比对，
 * 识别形近字、工号错位、算术错账、日期越界、权限越权 5 类隐蔽找茬点。
 */
export function EvidenceDeskGame({
  sessionId,
  challenge,
  busy = false,
  onSubmit,
}: EvidenceDeskGameProps) {
  const docs = (Array.isArray(challenge.docs) ? challenge.docs : []) as EvidenceDoc[];
  const timeLimitMs = Number(challenge.time_limit_ms ?? 50000);
  const contextNote = typeof challenge.context_note === "string" ? challenge.context_note : "";

  const [docIndex, setDocIndex] = useState(0);
  const [selectedFieldKey, setSelectedFieldKey] = useState<string | null>(null);
  const [stamped, setStamped] = useState<"approve" | "reject" | null>(null);
  const [decisions, setDecisions] = useState<EvidenceDecision[]>([]);
  const [lensPos, setLensPos] = useState<{ x: number; y: number } | null>(null);
  const [hintError, setHintError] = useState<string | null>(null);
  const [remainingMs, setRemainingMs] = useState(timeLimitMs);

  const stampTimerRef = useRef<number | null>(null);
  const decisionsRef = useRef<EvidenceDecision[]>([]);
  const submittedRef = useRef(false);

  useEffect(() => {
    decisionsRef.current = [];
    submittedRef.current = false;
    setRemainingMs(timeLimitMs);
    const deadline = performance.now() + timeLimitMs;
    const ticker = window.setInterval(() => {
      if (submittedRef.current) return;
      const left = Math.max(0, deadline - performance.now());
      setRemainingMs(left);
      if (left <= 0) {
        submittedRef.current = true;
        window.clearInterval(ticker);
        onSubmit({ decisions: decisionsRef.current });
      }
    }, 100);
    return () => {
      window.clearInterval(ticker);
      if (stampTimerRef.current !== null) window.clearTimeout(stampTimerRef.current);
    };
  }, [onSubmit, sessionId, timeLimitMs]);

  const currentDoc = docs[docIndex];

  const handleVerdict = useCallback(
    (verdict: "approve" | "reject") => {
      if (!currentDoc || busy || stamped || submittedRef.current) return;
      if (verdict === "reject" && !selectedFieldKey) {
        setHintError("请先在左侧案卷中点击圈出 1 处破绽字段，再盖「识破驳回」章。");
        minigameSfx.playBackspace();
        return;
      }
      setHintError(null);
      setStamped(verdict);
      minigameSfx.playStampSlam(verdict === "approve");

      const nextDecision: EvidenceDecision = {
        verdict,
        flaw_key: verdict === "reject" ? selectedFieldKey : null,
      };
      const nextDecisions = [...decisions, nextDecision];
      decisionsRef.current = nextDecisions;

      if (stampTimerRef.current !== null) window.clearTimeout(stampTimerRef.current);
      stampTimerRef.current = window.setTimeout(() => {
        if (submittedRef.current) return;
        setDecisions(nextDecisions);
        setStamped(null);
        setSelectedFieldKey(null);
        if (docIndex + 1 < docs.length) {
          minigameSfx.playPaperSlide();
          setDocIndex((prev) => prev + 1);
        } else {
          submittedRef.current = true;
          onSubmit({ decisions: nextDecisions });
        }
      }, 540);
    },
    [busy, currentDoc, decisions, docIndex, docs.length, onSubmit, selectedFieldKey, stamped],
  );

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (busy || stamped || submittedRef.current || !currentDoc) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const key = event.key.toLowerCase();
      if (key === "a") {
        event.preventDefault();
        handleVerdict("approve");
      } else if (key === "r") {
        event.preventDefault();
        handleVerdict("reject");
      } else if (key >= "1" && key <= "9") {
        const idx = Number(key) - 1;
        const field = currentDoc.fields[idx];
        if (field) {
          event.preventDefault();
          minigameSfx.playKeyPress(idx);
          setSelectedFieldKey(field.key);
          setHintError(null);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, currentDoc, handleVerdict, stamped]);

  if (!currentDoc) {
    return <p className="minigame-hint">暂无核查案卷，请跳过以继续剧情。</p>;
  }

  const secLeft = Math.ceil(remainingMs / 1000);
  const urgent = secLeft <= 12;

  return (
    <div className={`minigame-body mg-evidence-desk ${stamped ? `is-shaking-${stamped}` : ""}`}>
      <div className="mg-evidence-topbar">
        <div className="mg-evidence-step-pills" aria-label="案卷审查进度">
          {docs.map((doc, idx) => {
            const done = decisions[idx];
            const stateCls =
              done?.verdict === "approve"
                ? "is-approved"
                : done?.verdict === "reject"
                  ? "is-rejected"
                  : idx === docIndex
                    ? "is-active"
                    : "";
            return (
              <span key={doc.doc_id} className={`mg-doc-pill ${stateCls}`}>
                案卷 {idx + 1}/{docs.length}
                {done ? (done.verdict === "approve" ? " · 放行" : " · 驳回") : ""}
              </span>
            );
          })}
          <span className={`mg-doc-pill ${urgent ? "is-rejected" : "is-active"}`}>
            剩余 {secLeft}s
          </span>
        </div>
        {contextNote ? <p className="minigame-prompt-hint">{contextNote}</p> : null}
      </div>

      <div className="mg-desk-surface">
        <article
          className="mg-paper-sheet"
          onPointerMove={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            setLensPos({
              x: ((e.clientX - rect.left) / Math.max(1, rect.width)) * 100,
              y: ((e.clientY - rect.top) / Math.max(1, rect.height)) * 100,
            });
          }}
          onPointerLeave={() => setLensPos(null)}
        >
          {lensPos ? (
            <div
              className="mg-paper-lens"
              aria-hidden="true"
              style={{
                background: `radial-gradient(circle 140px at ${lensPos.x}% ${lensPos.y}%, rgba(255, 240, 200, 0.28), transparent 72%)`,
              }}
            />
          ) : null}

          <div className="mg-paper-head">
            <div>
              <span className="mg-paper-serial">{currentDoc.stamp_code}</span>
              <h3>{currentDoc.doc_type}</h3>
              <p className="mg-paper-subtitle">{currentDoc.title}</p>
            </div>
            <div className="mg-paper-clip" aria-hidden="true">
              案卷复核联
            </div>
          </div>

          <div className="mg-paper-fields" role="group" aria-label="点击可疑字段以圈出破绽">
            {currentDoc.fields.map((field, fIdx) => {
              const isPicked = selectedFieldKey === field.key;
              return (
                <button
                  key={field.key}
                  type="button"
                  disabled={busy || Boolean(stamped)}
                  className={`mg-paper-field ${isPicked ? "is-circled" : ""}`}
                  onClick={() => {
                    minigameSfx.playKeyPress(fIdx);
                    setSelectedFieldKey((prev) => (prev === field.key ? null : field.key));
                    setHintError(null);
                  }}
                >
                  <span className="mg-field-label">
                    <kbd className="mg-kbd" aria-hidden="true">
                      {fIdx + 1}
                    </kbd>
                    <span>{field.label}</span>
                  </span>
                  <strong className="mg-field-value">{field.value}</strong>
                  {isPicked ? <span className="mg-red-circle-tag">已圈疑点</span> : null}
                </button>
              );
            })}
          </div>

          {stamped ? (
            <div className={`mg-stamp-imprint is-${stamped}`} role="status">
              {stamped === "approve" ? "核验放行 · APPROVED" : "识破驳回 · REJECTED"}
            </div>
          ) : null}
        </article>

        <aside className="mg-rule-clipboard" aria-label="系统备案底档与核查细则">
          {currentDoc.reference && currentDoc.reference.length > 0 ? (
            <div className="mg-ref-ledger">
              <h4>系统备案底档（对照标准）</h4>
              <dl className="mg-ref-list">
                {currentDoc.reference.map((row, idx) => (
                  <div className="mg-ref-row" key={idx}>
                    <dt>{row.label}</dt>
                    <dd>{row.value}</dd>
                  </div>
                ))}
              </dl>
            </div>
          ) : null}

          <div className="mg-rules-block">
            <h4>红头核查细则</h4>
            <ul className="mg-rule-list">
              {currentDoc.rules.map((rule, idx) => (
                <li key={idx}>{rule}</li>
              ))}
            </ul>
          </div>

          {hintError ? (
            <p className="minigame-error" role="alert">
              {hintError}
            </p>
          ) : null}
        </aside>
      </div>

      <div className="mg-stamp-tray">
        <button
          type="button"
          className="mg-stamp-btn is-approve"
          disabled={busy || Boolean(stamped)}
          onClick={() => handleVerdict("approve")}
        >
          <span className="mg-stamp-cap">核验放行</span>
          <small>
            全部相符 · 按 <kbd aria-hidden="true">A</kbd>
          </small>
        </button>
        <button
          type="button"
          className="mg-stamp-btn is-reject"
          disabled={busy || Boolean(stamped)}
          onClick={() => handleVerdict("reject")}
        >
          <span className="mg-stamp-cap">识破驳回</span>
          <small>
            圈出破绽 · 按 <kbd aria-hidden="true">R</kbd>
          </small>
        </button>
        <button
          type="button"
          className="minigame-secondary"
          disabled={busy || Boolean(stamped)}
          onClick={() => {
            submittedRef.current = true;
            minigameSfx.playReset();
            onSubmit({ decisions: [] });
          }}
        >
          跳过挑战
        </button>
      </div>
    </div>
  );
}
