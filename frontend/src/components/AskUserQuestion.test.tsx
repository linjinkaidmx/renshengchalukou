import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { AskUserHost } from "./AskUserQuestion";
import type { AskUserRequest } from "../features/ask/askUser.types";

describe("AskUserHost & AskUserDialog", () => {
  afterEach(() => cleanup());

  it("支持多选卡片与自由输入共存，并在 >=5 选项时启用双列网格", () => {
    const onAnswer = vi.fn();
    const onDismiss = vi.fn();
    const request: AskUserRequest = {
      requestId: "req-multi",
      questions: [
        {
          question: "想要什么体验？",
          header: "题材风格",
          multiSelect: true,
          options: [
            { label: "现实·克制", description: "真实白描" },
            { label: "言情·温情", description: "细腻推拉" },
            { label: "治愈·释然", description: "慢镜头温暖" },
            { label: "悬疑·推理", description: "步步反转" },
            { label: "恐怖·惊悚", description: "细思极恐" },
          ],
        },
      ],
    };

    const { container } = render(
      <AskUserHost request={request} onAnswer={onAnswer} onDismiss={onDismiss} />,
    );
    expect(container.querySelector(".ask-options-grid")).not.toBeNull();

    const submit = screen.getByRole("button", { name: "确认" });
    expect(submit).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: /恐怖·惊悚/ }));
    expect(submit).toBeEnabled();

    const input = screen.getByPlaceholderText("或输入你自己的答案…");
    fireEvent.change(input, { target: { value: "加上雨夜独行元素" } });
    fireEvent.click(submit);

    expect(onAnswer).toHaveBeenCalledWith({
      "想要什么体验？": ["恐怖·惊悚", "加上雨夜独行元素"],
    });
  });

  it("在 requestId 变化时自动重置已勾选状态", () => {
    const onAnswer = vi.fn();
    const onDismiss = vi.fn();
    const req1: AskUserRequest = {
      requestId: "req-1",
      questions: [
        {
          question: "第一个问题？",
          header: "阶段一",
          options: [
            { label: "选项A", description: "A说明" },
            { label: "选项B", description: "B说明" },
          ],
        },
      ],
    };
    const req2: AskUserRequest = {
      requestId: "req-2",
      questions: [
        {
          question: "第二个问题？",
          header: "阶段二",
          options: [
            { label: "选项C", description: "C说明" },
            { label: "选项D", description: "D说明" },
          ],
        },
      ],
    };

    const { rerender } = render(
      <AskUserHost request={req1} onAnswer={onAnswer} onDismiss={onDismiss} />,
    );
    fireEvent.click(screen.getByRole("button", { name: /选项A/ }));
    expect(screen.getByRole("button", { name: "确认" })).toBeEnabled();

    rerender(<AskUserHost request={req2} onAnswer={onAnswer} onDismiss={onDismiss} />);
    expect(screen.getByRole("button", { name: "确认" })).toBeDisabled();
  });
});
