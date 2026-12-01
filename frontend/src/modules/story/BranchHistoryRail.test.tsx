import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { BranchHistoryItem } from "../../shared/types";
import { BranchHistoryRail } from "./BranchHistoryRail";

afterEach(() => {
  cleanup();
});

const history: BranchHistoryItem[] = [
  {
    node_id: "n1",
    depth: 0,
    stage_kind: "intro",
    chosen_from_label: "",
    is_custom_choice: false,
    is_ending: false,
    is_current: false,
    time_marker: "第 1 天 · 夜",
    summary: "你在深夜的地铁站捡到了一枚旧徽章，决定顺着线索去旧街区看看。",
    narrative: "完整正文第一幕……",
    pages: ["完整正文第一幕……"],
    choices: [],
    next_chosen_label: "去旧街区调查",
    next_choice_id: "c1",
  },
  {
    node_id: "n2",
    depth: 1,
    stage_kind: "development",
    chosen_from_label: "去旧街区调查",
    is_custom_choice: false,
    is_ending: false,
    is_current: true,
    time_marker: "第 2 天 · 傍晚",
    summary: "旧街区茶馆老板认出了徽章，提醒你明天会有人来取。",
    narrative: "完整正文第二幕……",
    pages: ["完整正文第二幕……"],
    choices: [],
    next_chosen_label: "",
    next_choice_id: "",
  },
];

describe("BranchHistoryRail", () => {
  it("默认只展示竖排圆点，不直接摊开概括卡片", () => {
    render(
      <BranchHistoryRail
        history={history}
        currentNodeId="n2"
        reviewNodeId={null}
        onSelectReview={vi.fn()}
        onRewind={vi.fn()}
      />,
    );

    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.queryByText(/你在深夜的地铁站捡到了一枚旧徽章/)).toBeNull();
  });

  it("鼠标悬停在圆点上时展示该幕故事内容概括并支持回看和回退", () => {
    const onSelectReview = vi.fn();
    const onRewind = vi.fn();
    render(
      <BranchHistoryRail
        history={history}
        currentNodeId="n2"
        reviewNodeId={null}
        onSelectReview={onSelectReview}
        onRewind={onRewind}
      />,
    );

    const firstDot = screen.getByRole("button", { name: /第 1 幕/ });
    fireEvent.mouseEnter(firstDot.closest(".v2-rail-node")!);

    expect(screen.getByText(/你在深夜的地铁站捡到了一枚旧徽章/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /回看这一幕/ }));
    expect(onSelectReview).toHaveBeenCalledWith("n1");

    fireEvent.click(screen.getByRole("button", { name: /回退到此/ }));
    expect(onRewind).toHaveBeenCalledWith("n1");
  });
});
