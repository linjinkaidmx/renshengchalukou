// Ask User 工具 —— 共享 UI 组件（风格对齐「知一 / Story Weaver」的 panel / tag / btn 体系）
import { useState } from "react";
import type { AskAnswerValue, AskQuestion, AskUserRequest } from "./askUser.types";

interface QuestionCardProps {
  question: AskQuestion;
  value: AskAnswerValue | null;
  onChange: (value: AskAnswerValue) => void;
}

function QuestionCard({ question, value, onChange }: QuestionCardProps) {
  const presetLabels = new Set(question.options.map((o) => o.label));
  const selected = value ?? (question.multiSelect ? [] : null);
  const selectedList = Array.isArray(selected) ? selected : selected ? [selected] : [];
  const pickedPresets = selectedList.filter((item) => presetLabels.has(item));
  const customText = selectedList.find((item) => !presetLabels.has(item)) ?? "";

  const isPicked = (label: string) => selectedList.includes(label);

  const toggle = (label: string) => {
    if (question.multiSelect) {
      const nextPresets = isPicked(label)
        ? pickedPresets.filter((l) => l !== label)
        : [...pickedPresets, label];
      onChange(customText.trim() ? [...nextPresets, customText] : nextPresets);
    } else {
      onChange(label);
    }
  };

  const handleOtherChange = (nextText: string) => {
    if (question.multiSelect) {
      onChange(nextText.trim() ? [...pickedPresets, nextText] : pickedPresets);
    } else {
      onChange(nextText);
    }
  };

  return (
    <div className="ask-card">
      <div className="ask-card-head">
        <span className="ask-header">{question.header}</span>
        {question.multiSelect && <span className="ask-multi">多选</span>}
      </div>
      <p className="ask-question">{question.question}</p>
      <div className={`ask-options ${question.options.length >= 5 ? "ask-options-grid" : ""}`}>
        {question.options.map((opt) => (
          <button
            key={opt.label}
            type="button"
            className={`ask-option ${isPicked(opt.label) ? "picked" : ""}`}
            aria-pressed={isPicked(opt.label)}
            onClick={() => toggle(opt.label)}
          >
            <span className="ask-option-label">{opt.label}</span>
            <span className="ask-option-desc">{opt.description}</span>
          </button>
        ))}
        {question.allowCustom !== false && (
          <div className="ask-other">
            <input
              type="text"
              placeholder="或输入你自己的答案…"
              value={customText}
              onChange={(e) => handleOtherChange(e.target.value)}
            />
          </div>
        )}
      </div>
    </div>
  );
}

interface AskUserDialogProps {
  request: AskUserRequest;
  onAnswer: (answers: Record<string, AskAnswerValue>) => void;
  onDismiss: () => void;
}

export function AskUserDialog({ request, onAnswer, onDismiss }: AskUserDialogProps) {
  const [values, setValues] = useState<Record<string, AskAnswerValue>>({});

  const canSubmit = request.questions.every((q) => {
    const v = values[q.question];
    if (q.multiSelect) return Array.isArray(v) && v.length > 0;
    return typeof v === "string" && v.length > 0;
  });

  return (
    <div className="ask-overlay" role="dialog" aria-modal="true">
      <div className="ask-dialog">
        <div className="ask-dialog-title">
          <span className="eyebrow">Agent 需要你的决定</span>
          <button type="button" className="ask-close" onClick={onDismiss} aria-label="关闭">
            ×
          </button>
        </div>

        <div className="ask-list">
          {request.questions.map((q) => (
            <QuestionCard
              key={q.question}
              question={q}
              value={values[q.question] ?? null}
              onChange={(v) => setValues((prev) => ({ ...prev, [q.question]: v }))}
            />
          ))}
        </div>

        <div className="ask-actions">
          <button type="button" className="btn btn-ghost" onClick={onDismiss}>
            跳过
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!canSubmit}
            onClick={() => canSubmit && onAnswer(values)}
          >
            确认
          </button>
        </div>
      </div>
    </div>
  );
}

interface AskUserHostProps {
  request: AskUserRequest | null;
  onAnswer: (answers: Record<string, AskAnswerValue>) => void;
  onDismiss: () => void;
}

/** 宿主组件：把 current 渲染成全局弹层 */
export function AskUserHost({ request, onAnswer, onDismiss }: AskUserHostProps) {
  if (!request) return null;
  return <AskUserDialog key={request.requestId} request={request} onAnswer={onAnswer} onDismiss={onDismiss} />;
}
