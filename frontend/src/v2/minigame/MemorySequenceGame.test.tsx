import { afterEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, cleanup } from "@testing-library/react";
import { MemorySequenceGame } from "./MemorySequenceGame";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("MemorySequenceGame", () => {
  it("shows the server challenge, accepts an ordered answer and submits it", () => {
    vi.useFakeTimers();
    const onSubmit = vi.fn();
    render(
      <MemorySequenceGame
        sessionId="mg-1"
        challenge={{
          sequence: ["A", "C", "B"],
          options: ["A", "B", "C", "D"],
          display_ms: 1000,
          sequence_length: 3,
        }}
        onSubmit={onSubmit}
      />,
    );

    expect(screen.getByLabelText("记忆序列")).toHaveTextContent("A");
    act(() => vi.advanceTimersByTime(1000));
    expect(screen.getByLabelText("可选符号")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "A" }));
    fireEvent.click(screen.getByRole("button", { name: "C" }));
    fireEvent.click(screen.getByRole("button", { name: "B" }));
    fireEvent.click(screen.getByRole("button", { name: "提交答案" }));
    expect(onSubmit).toHaveBeenCalledWith({ sequence: ["A", "C", "B"] });
  });

  it("skip sends an empty answer that the server routes to the failure branch", () => {
    const onSubmit = vi.fn();
    render(
      <MemorySequenceGame
        sessionId="mg-2"
        challenge={{ sequence: ["A", "B", "C"], options: ["A", "B", "C"], display_ms: 3000, sequence_length: 3 }}
        onSubmit={onSubmit}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "跳过挑战，接受备用分支" }));
    expect(onSubmit).toHaveBeenCalledWith({ sequence: [] });
  });

  it("supports early ready button, backspace, and keyboard shortcuts", () => {
    const onSubmit = vi.fn();
    render(
      <MemorySequenceGame
        sessionId="mg-3"
        challenge={{
          sequence: ["门禁", "密钥"],
          options: ["门禁", "车票", "密钥"],
          display_ms: 2500,
          sequence_length: 2,
        }}
        onSubmit={onSubmit}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "我已记住，开始作答" }));
    fireEvent.keyDown(window, { key: "1" });
    fireEvent.keyDown(window, { key: "2" });
    fireEvent.keyDown(window, { key: "Backspace" });
    fireEvent.keyDown(window, { key: "3" });
    fireEvent.keyDown(window, { key: "Enter" });

    expect(onSubmit).toHaveBeenCalledWith({ sequence: ["门禁", "密钥"] });
  });

  it("enters input phase immediately when reveal_expired is true", () => {
    const onSubmit = vi.fn();
    render(
      <MemorySequenceGame
        sessionId="mg-4"
        challenge={{
          options: ["A", "B", "C", "D"],
          display_ms: 2000,
          sequence_length: 3,
          reveal_expired: true,
        }}
        onSubmit={onSubmit}
      />,
    );

    expect(screen.queryByLabelText("记忆序列")).not.toBeInTheDocument();
    expect(screen.getByLabelText("可选符号")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "A" }));
    fireEvent.click(screen.getByRole("button", { name: "B" }));
    fireEvent.click(screen.getByRole("button", { name: "C" }));
    fireEvent.click(screen.getByRole("button", { name: "提交答案" }));
    expect(onSubmit).toHaveBeenCalledWith({ sequence: ["A", "B", "C"] });
  });
});
