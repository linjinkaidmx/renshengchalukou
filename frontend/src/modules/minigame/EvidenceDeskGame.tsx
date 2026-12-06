import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
 * 文件核对挑战：限时把待核对文件与右侧正确记录进行比较，
 * 找出姓名、编号、金额、时间或权限中的错误。
 */
export function EvidenceDeskGame({
  sessionId,
  challenge,
  busy = false,
  onSubmit,
}: EvidenceDeskGameProps) {
  const docs = useMemo(
    () => (Array.isArray(challenge.docs) ? challenge.docs : []) as EvidenceDoc[],
    [challenge.docs],
  );
  const timeLimitMs = Number(challenge.time_limit_ms ?? 50000);
  const contextNote = typeof challenge.context_note === "string" && challenge.context_note.trim()
    ? challenge.context_note
    : "对照右侧的正确记录，检查姓名、编号、金额、时间和权限。";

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
  const onSubmitRef = useRef(onSubmit);

  useEffect(() => {
    onSubmitRef.current = onSubmit;
  }, [onSubmit]);

  useEffect(() => {
    return () => {
      if (stampTimerRef.current !== null) window.clearTimeout(stampTimerRef.current);
    };
  }, []);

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
        onSubmitRef.current({ decisions: decisionsRef.current });
      }
    }, 100);
    return () => {
      window.clearInterval(ticker);
    };
  }, [sessionId, timeLimitMs]);

  const currentDoc = docs[docIndex];

  const handleVerdict = useCallback(
    (verdict: "approve" | "reject") => {
      if (!currentDoc || busy || stamped || submittedRef.current) return;
      if (verdict === "reject" && !selectedFieldKey) {
        setHintError("请先点选你认为有问题的内容，再点击“驳回文件”。");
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
          onSubmitRef.current({ decisions: nextDecisions });
        }
      }, 540);
    },
    [busy, currentDoc, decisions, docIndex, docs.length, selectedFieldKey, stamped],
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
    return <p className="minigame-hint">没有可核对的文件，可以跳过挑战继续故事。</p>;
  }

  const secLeft = Math.ceil(remainingMs / 1000);
  const urgent = secLeft <= 12;
  const rulesDefaultOpen = typeof window === "undefined" ? true : window.innerWidth > 760;

  return (
    <div className={`minigame-body mg-evidence-desk ${stamped ? `is-shaking-${stamped}` : ""}`}>
      <div className="mg-evidence-topbar">
        <div className="mg-evidence-step-pills" aria-label="文件核对进度">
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
                文件 {idx + 1}/{docs.length}
                {done ? (done.verdict === "approve" ? " · 通过" : " · 驳回") : ""}
              </span>
            );
          })}
          <span className={`mg-doc-pill ${urgent ? "is-rejected" : "is-active"}`}>
            剩余 {secLeft} 秒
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
              文件核对单
            </div>
          </div>

          <div className="mg-paper-fields" role="group" aria-label="点选你认为有问题的内容">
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
                  <span className="mg-field-label">{field.label}</span>
                  <strong className="mg-field-value">{field.value}</strong>
                  {isPicked ? <span className="mg-red-circle-tag">已标记</span> : null}
                </button>
              );
            })}
          </div>

          {stamped ? (
            <div className={`mg-stamp-imprint is-${stamped}`} role="status">
              {stamped === "approve" ? "文件已通过" : "文件已驳回"}
            </div>
          ) : null}
        </article>

        <aside className="mg-rule-clipboard" aria-label="正确记录与判断规则">
          {currentDoc.reference && currentDoc.reference.length > 0 ? (
            <div className="mg-ref-ledger">
              <h4>正确记录（对照）</h4>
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

          <details className="mg-rules-block" open={rulesDefaultOpen}>
            <summary className="mg-rules-summary">判断规则</summary>
            <ul className="mg-rule-list">
              {currentDoc.rules.map((rule, idx) => (
                <li key={idx}>{rule}</li>
              ))}
            </ul>
          </details>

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
          <span className="mg-stamp-cap">通过文件</span>
          <small>没有发现问题</small>
        </button>
        <button
          type="button"
          className="mg-stamp-btn is-reject"
          disabled={busy || Boolean(stamped)}
          onClick={() => handleVerdict("reject")}
        >
          <span className="mg-stamp-cap">驳回文件</span>
          <small>先点出错误项，再驳回</small>
        </button>
        <button
          type="button"
          className="minigame-secondary mg-stamp-skip"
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
