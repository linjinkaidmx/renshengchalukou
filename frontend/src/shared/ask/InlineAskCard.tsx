// Ask User 卡片（对话内嵌版）：选项直接挂在 AI 消息气泡内，由引导 Skill 按需发出。
// 与全屏 askUser 组件的区别：这里卡片只负责「呈现问题 + 回收答案」，不弹窗、不写表。
import { useState } from "react";
import type { GuideAskUser } from "../../v2/types";

interface Props {
  card: GuideAskUser;
  disabled?: boolean;
  onAnswer: (value: string) => void;
}

export function InlineAskCard({ card, disabled = false, onAnswer }: Props) {
  const [custom, setCustom] = useState("");
  const [picked, setPicked] = useState("");

  const submit = (value: string) => {
    const text = value.trim();
    if (!text || disabled) return;
    onAnswer(text);
    setPicked("");
    setCustom("");
  };

  return (
    <div className="inline-ask" role="group" aria-label={card.header}>
      <div className="inline-ask-head">
        <span className="inline-ask-tag">{card.header}</span>
        <span className="inline-ask-hint">点一个，或直接打字回复</span>
      </div>
      <p className="inline-ask-question">{card.question}</p>
      <div className="inline-ask-options">
        {card.options.map((opt) => (
          <button
            key={opt.label}
            type="button"
            disabled={disabled}
            className={`inline-ask-option ${picked === opt.label ? "on" : ""}`}
            title={opt.description}
            onClick={() => {
              setPicked(opt.label);
              submit(opt.label);
            }}
          >
            {opt.label}
          </button>
        ))}
      </div>
      <div className="inline-ask-custom">
        <input
          type="text"
          value={custom}
          disabled={disabled}
          placeholder="或输入你自己的说法…"
          onChange={(e) => setCustom(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit(custom);
            }
          }}
        />
        <button type="button" disabled={disabled || !custom.trim()} onClick={() => submit(custom)}>
          发送
        </button>
      </div>
    </div>
  );
}
