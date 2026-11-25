import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Ledger, SpeechSegment, VisualScene } from "../types";
import { GalStage } from "./GalStage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const segments: SpeechSegment[] = [
  { segment_id: "s1", page_index: 0, order: 1, speaker_type: "narrator", character_id: null, text: "深夜的出租屋安静得只剩键盘声。" },
  { segment_id: "s2", page_index: 0, order: 2, speaker_type: "character", character_id: "p1", text: "「这份方案，明天必须交。」" },
  { segment_id: "s3", page_index: 0, order: 3, speaker_type: "narrator", character_id: null, text: "灯灭了。" },
];

const ledger = {
  persons: [{ person_id: "p1", name: "周砚秋" }],
} as unknown as Ledger;

const renderStage = (overrides: Partial<Parameters<typeof GalStage>[0]> = {}) => {
  const onDone = vi.fn();
  const onProgress = vi.fn();
  render(
    <GalStage
      stageKey="node-1"
      segments={segments}
      scenes={[] as VisualScene[]}
      bgUrls={[]}
      portraits={[]}
      ledger={ledger}
      onProgress={onProgress}
      onDone={onDone}
      {...overrides}
    />,
  );
  return { onDone, onProgress };
};

describe("GalStage", () => {
  it("旁白句无名字牌，台词句显示说话人名字", async () => {
    renderStage();
    await waitFor(() => expect(screen.getByText(/深夜的出租屋/)).toBeTruthy());
    expect(screen.queryByText("周砚秋")).toBeNull();
  });

  it("点击补全本句、再点推进下一句并显示名字牌", async () => {
    renderStage();
    const stage = screen.getByLabelText("剧情舞台");
    await waitFor(() => expect(screen.getByText(/深夜的出租屋/)).toBeTruthy());
    fireEvent.click(stage); // 补全打字机
    await waitFor(() => expect(screen.getByText(/安静得只剩键盘声/)).toBeTruthy());
    fireEvent.click(stage); // 下一句
    await waitFor(() => expect(screen.getByText("周砚秋")).toBeTruthy());
    await waitFor(() => expect(screen.getByText(/这份方案/)).toBeTruthy());
  });

  it("读完最后一句后回调 onDone 并显示本回合完", async () => {
    const { onDone } = renderStage();
    const stage = screen.getByLabelText("剧情舞台");
    await waitFor(() => expect(screen.getByText(/深夜的出租屋/)).toBeTruthy());
    for (let i = 0; i < 8; i += 1) fireEvent.click(stage);
    await waitFor(() => expect(onDone).toHaveBeenCalled(), { timeout: 3000 });
    expect(screen.getAllByText("本回合完").length).toBeGreaterThan(0);
  });

  it("两位立绘按首次出场定左右，不说话的人压暗", async () => {
    const portraits = [
      { character_id: "p1", url: "/assets/p1.png" },
      { character_id: "p2", url: "/assets/p2.png" },
    ];
    const segs: SpeechSegment[] = [
      { segment_id: "a", page_index: 0, order: 1, speaker_type: "character", character_id: "p1", text: "「开始了。」" },
      { segment_id: "b", page_index: 0, order: 2, speaker_type: "character", character_id: "p2", text: "「嗯。」" },
    ];
    renderStage({ segments: segs, portraits });
    const imgs = await screen.findAllByAltText("") as HTMLImageElement[];
    expect(imgs.length).toBe(2);
    expect(imgs[0].className).toContain("left");
    // 当前说话人是 p1（第一句），p2 应压暗
    await waitFor(() => {
      const dimmed = imgs.find((img) => img.className.includes("is-dim"));
      expect(dimmed).toBeTruthy();
      expect(dimmed?.src).toContain("p2");
    });
  });

  it("进度回调随推进更新", async () => {
    const { onProgress } = renderStage();
    const stage = screen.getByLabelText("剧情舞台");
    await waitFor(() => expect(onProgress).toHaveBeenCalled());
    const lastCall = onProgress.mock.calls.at(-1) ?? [];
    expect(lastCall[1]).toBe(3);
    fireEvent.click(stage);
    fireEvent.click(stage);
    await waitFor(() => {
      expect(onProgress).toHaveBeenCalledWith(1, 3);
    });
  });
});
