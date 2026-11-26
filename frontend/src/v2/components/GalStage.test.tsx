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

  it("支持在舞台内叠加悬浮选项，点击不推进台词且可随文字收起", async () => {
    const onPick = vi.fn();
    const { onProgress } = renderStage({
      choicesOverlay: (
        <button type="button" className="gal-choice-strip" onClick={onPick}>
          把新徽章别到衣领上
        </button>
      ),
    });
    const choiceBtn = screen.getByRole("button", { name: "把新徽章别到衣领上" });
    expect(choiceBtn.closest(".gal")).toBeTruthy();

    fireEvent.click(choiceBtn);
    expect(onPick).toHaveBeenCalledTimes(1);
    expect(onProgress).not.toHaveBeenCalledWith(1, 3);

    fireEvent.click(screen.getByRole("button", { name: /收起文字/ }));
    expect(choiceBtn.closest(".gal-choices-overlay")?.className).toContain("is-collapsed");
  });

  it("支持空格与回车键补全或跳到下一段对话，且不拦截输入框与按钮焦点", async () => {
    renderStage({
      choicesOverlay: <input aria-label="自定义选择输入框" />,
    });
    await waitFor(() => expect(screen.getByText(/深夜的出租屋/)).toBeTruthy());

    // 焦点在输入框与按钮内时不触发舞台推进
    const input = screen.getByLabelText("自定义选择输入框");
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.keyDown(input, { key: " ", code: "Space" });
    const speedBtn = screen.getByTitle("打字机速度");
    fireEvent.keyDown(speedBtn, { key: "Enter" });
    expect(screen.queryByText("周砚秋")).toBeNull();

    // 舞台区域按 Space 补全当前句，再按 Enter 推进到下一句
    fireEvent.keyDown(window, { key: " ", code: "Space" });
    await waitFor(() => expect(screen.getByText(/安静得只剩键盘声/)).toBeTruthy());
    fireEvent.keyDown(window, { key: "Enter" });
    await waitFor(() => expect(screen.getByText("周砚秋")).toBeTruthy());
  });

  it("加载下一幕时在舞台内显示提示并屏蔽推进", async () => {
    renderStage({ loadingMessage: "正在推演下一幕剧情…" });
    expect(screen.getByRole("status")).toHaveTextContent("正在推演下一幕剧情…");

    const stage = screen.getByLabelText("剧情舞台");
    fireEvent.click(stage);
    fireEvent.click(stage);
    fireEvent.keyDown(window, { key: "Enter" });
    expect(screen.queryByText("周砚秋")).toBeNull();
  });

  it("超长旁白或对话段会自动按句切割，不会一屏塞满整段文字", async () => {
    const longText = [
      "你把红手套放回箱子，坐在储物间地板上，背靠着墙。外面天已经黑了，你还没开灯。",
      "手机屏幕的光照在膝盖上，你翻到那条语音，又听了一遍。他描述路线的时候声音里带着风，好像已经骑在路上了。",
      "再后来你们见面就少了。没有吵架，没有谁提分开，就是消息回得越来越短，约时间越来越难凑。",
      "最后那通电话是他打来的。晚上十点多，你刚洗完澡，头发还滴着水。他问你睡了吗，你说没有。",
    ].join("");
    const onProgress = vi.fn();
    renderStage({
      segments: [{ segment_id: "long-1", page_index: 0, order: 1, speaker_type: "narrator", character_id: null, text: longText }],
      onProgress,
    });

    await waitFor(() => expect(onProgress).toHaveBeenCalled());
    const totalSegments = onProgress.mock.calls.at(-1)?.[1] ?? 0;
    expect(totalSegments).toBeGreaterThanOrEqual(3);
    // 首屏只展示切分后的前段，不直接把整段最后一句塞进首屏
    expect(screen.queryByText(/最后那通电话/)).toBeNull();

    fireEvent.keyDown(window, { key: "Enter" });
    fireEvent.keyDown(window, { key: "Enter" });
    await waitFor(() => expect(onProgress).toHaveBeenCalledWith(1, totalSegments));
  });

  it("传入 persistKey 时离开页面再返回能恢复到上次阅读句与完成态", async () => {
    window.sessionStorage.clear();
    const persistKey = "test-gal-resume";
    const first = render(
      <GalStage
        stageKey="node-1"
        persistKey={persistKey}
        segments={segments}
        scenes={[] as VisualScene[]}
        bgUrls={[]}
        portraits={[]}
        ledger={ledger}
      />,
    );
    const stage = screen.getByLabelText("剧情舞台");
    await waitFor(() => expect(screen.getByText(/深夜的出租屋/)).toBeTruthy());
    fireEvent.click(stage); // 补全第 1 句
    fireEvent.click(stage); // 进到第 2 句（周砚秋）
    await waitFor(() => expect(screen.getByText("周砚秋")).toBeTruthy());
    first.unmount();

    // 模拟切去故事账本后重新挂载 GalStage
    const onDone = vi.fn();
    render(
      <GalStage
        stageKey="node-1"
        persistKey={persistKey}
        segments={segments}
        scenes={[] as VisualScene[]}
        bgUrls={[]}
        portraits={[]}
        ledger={ledger}
        onDone={onDone}
      />,
    );
    expect(screen.getByText("周砚秋")).toBeTruthy();
    expect(screen.getByText(/这份方案/)).toBeTruthy();

    // 推进到末句完成并卸载后再次挂载，直接恢复完成态并回调 onDone
    const stage2 = screen.getByLabelText("剧情舞台");
    fireEvent.click(stage2);
    fireEvent.click(stage2);
    await waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    cleanup();

    const onDoneReenter = vi.fn();
    render(
      <GalStage
        stageKey="node-1"
        persistKey={persistKey}
        segments={segments}
        scenes={[] as VisualScene[]}
        bgUrls={[]}
        portraits={[]}
        ledger={ledger}
        onDone={onDoneReenter}
      />,
    );
    await waitFor(() => expect(onDoneReenter).toHaveBeenCalledTimes(1));
    window.sessionStorage.clear();
  });
});
