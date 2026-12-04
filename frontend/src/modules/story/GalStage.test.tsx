import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Ledger, SpeechSegment, VisualScene } from "../../shared/types";
import { DIALOG_THEMES, resolveDialogThemeForRun } from "./dialogThemes";
import { GalStage } from "./GalStage";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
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
  const props = {
    stageKey: "node-1",
    segments,
    scenes: [],
    bgUrls: [],
    portraits: [],
    ledger,
    onProgress,
    onDone,
    ...overrides,
  };
  const { rerender } = render(<GalStage {...props} />);
  return { onDone, onProgress, props, rerender };
};

function advanceTime(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

describe("GalStage", () => {
  it("有场景图时先展示画面，再开始本幕字幕；无图的下一幕直接进入阅读", () => {
    vi.useFakeTimers();
    const { props, rerender } = renderStage({ bgUrls: ["/scene.webp"] });
    const text = screen.getByRole("paragraph");
    const dialog = text.closest(".gal-dialog");
    advanceTime(319);
    expect(dialog).not.toHaveClass("is-visible");
    expect(text.textContent).toBe("");
    advanceTime(1);
    expect(dialog).toHaveClass("is-visible");
    advanceTime(30);
    expect(text.textContent).toBe(segments[0].text[0]);
    rerender(<GalStage {...props} stageKey="next" bgUrls={[]} />);
    expect(dialog).toHaveClass("is-visible");
  });

  it("旁白句无名字牌，台词句显示说话人名字", async () => {
    renderStage();
    await waitFor(() => expect(screen.getByText(/深夜的出租屋/)).toBeTruthy());
    expect(screen.queryByText("周砚秋")).toBeNull();
  });

  it("点正文立即补全当前句，再点正文从下一句开头打字", () => {
    vi.useFakeTimers();
    renderStage();
    const body = screen.getByRole("paragraph");
    advanceTime(30);
    expect(body.textContent).toBe("深");
    fireEvent.click(body);
    expect(body.textContent).toBe("深夜的出租屋安静得只剩键盘声");
    expect(screen.queryByText(/第\s*\d+\/\d+\s*句/)).toBeNull();

    fireEvent.click(body);
    expect(screen.queryByText(/第\s*\d+\/\d+\s*句/)).toBeNull();
    expect(screen.getByText("周砚秋")).toBeInTheDocument();
    expect(body.textContent).toBe("");
    advanceTime(30);
    expect(body.textContent).toBe(segments[1].text[0]);
  });

  it("点对话框空白处可补全，单击继续按钮只推进一次", () => {
    vi.useFakeTimers();
    renderStage();
    const body = screen.getByRole("paragraph");
    fireEvent.click(body.closest(".gal-dialog")!);
    const next = screen.getByRole("button", { name: "继续下一句" });
    expect(next).toHaveAttribute("type", "button");

    fireEvent.click(next);
    expect(screen.getByText("周砚秋")).toBeInTheDocument();
    // 如果点击又冒泡到舞台，第二句也会在同一次点击中被补全。
    expect(body.textContent).toBe("");
    advanceTime(30);
    expect(body.textContent).toBe(segments[1].text[0]);
  });

  it.each(["{Enter}", "[Space]"])("聚焦的继续按钮可用 %s 键推进一次", async (key) => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const user = userEvent.setup();
    renderStage();
    const body = screen.getByRole("paragraph");
    fireEvent.click(body);
    screen.getByRole("button", { name: "继续下一句" }).focus();
    await user.keyboard(key);
    expect(screen.getByText("周砚秋")).toBeInTheDocument();
    expect(body.textContent).toBe("");
  });

  it("读完最后一句显示本回合完，继续点正文只回调一次 onDone", () => {
    vi.useFakeTimers();
    const { onDone } = renderStage();
    const body = screen.getByRole("paragraph");
    for (let i = 1; i < segments.length; i += 1) {
      fireEvent.click(body);
      fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    }
    expect(screen.queryByText(/第\s*\d+\/\d+\s*句/)).toBeNull();
    expect(onDone).not.toHaveBeenCalled();
    fireEvent.click(body);
    expect(body.textContent).toBe("灯灭了");
    expect(screen.getAllByText("本回合完").length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "继续下一句" })).not.toBeInTheDocument();
    fireEvent.click(body);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("只显示一位立绘且始终在左侧，跟随当前说话人切换", async () => {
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
    expect(imgs.length).toBe(1);
    expect(imgs[0].className).toContain("left");
    expect(imgs[0].className).not.toContain("right");
    expect(imgs[0].src).toContain("p1");

    const body = screen.getByRole("paragraph");
    fireEvent.click(body); // 补全第一句
    fireEvent.click(body); // 推进到第二句
    await waitFor(() => {
      const current = screen.getAllByAltText("")[0] as HTMLImageElement;
      expect(current.src).toContain("p2");
      expect(current.className).toContain("left");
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

  it("自动、速度、朗读和收起展开按钮各自生效，点击时台词停在原句", () => {
    vi.useFakeTimers();
    const voiceProvider = {
      listVoices: vi.fn(),
      speak: vi.fn().mockResolvedValue(undefined),
      pause: vi.fn(),
      resume: vi.fn(),
      stop: vi.fn(),
    };
    const { onProgress } = renderStage({ voiceProvider });
    advanceTime(30 * segments[0].text.length);
    fireEvent.click(screen.getByRole("button", { name: /自动/ }));
    expect(screen.getByRole("button", { name: /自动/ })).toHaveClass("on");
    fireEvent.click(screen.getByRole("button", { name: "中速" }));
    expect(screen.getByText("快速")).toBeInTheDocument();
    // 朗读默认开启；切到朗读关 -> 再切回朗读开
    const voiceBtn = screen.getByRole("button", { name: /朗读开/ });
    expect(voiceBtn).toBeInTheDocument();
    // 首句为旁白，不触发语言描写 TTS
    expect(voiceProvider.speak).not.toHaveBeenCalled();
    fireEvent.click(voiceBtn);
    expect(screen.getByRole("button", { name: /朗读关/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /朗读关/ }));
    expect(screen.getByRole("button", { name: /朗读开/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /收起文字/ }));
    fireEvent.click(screen.getByRole("button", { name: /展开文字/ }));
    expect(screen.getByRole("paragraph").textContent).toBe("深夜的出租屋安静得只剩键盘声");
    expect(onProgress.mock.calls).toEqual([[0, segments.length]]);
  });

  it("支持在舞台内叠加悬浮选项，点击不推进台词且可随文字收起", () => {
    vi.useFakeTimers();
    const onPick = vi.fn();
    const { onProgress } = renderStage({
      choicesOverlay: (
        <button type="button" className="gal-choice-strip" onClick={onPick}>
          <span>把新徽章别到衣领上</span>
        </button>
      ),
    });
    const choiceBtn = screen.getByRole("button", { name: "把新徽章别到衣领上" });
    expect(choiceBtn.closest(".gal")).toBeTruthy();

    advanceTime(30);
    fireEvent.click(screen.getByText("把新徽章别到衣领上"));
    expect(onPick).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("paragraph").textContent).toBe("深");
    expect(onProgress.mock.calls).toEqual([[0, segments.length]]);

    fireEvent.click(screen.getByRole("button", { name: /收起文字/ }));
    expect(choiceBtn.closest(".gal-choices-overlay")?.className).toContain("is-collapsed");
  });

  it("末句翻完后，原处的连点不会误选，移开手指或稍后再点都能选", () => {
    vi.useFakeTimers();
    const pick = vi.fn();
    const { props, rerender, onDone } = renderStage({ segments: [segments[2]] });
    const point = { detail: 1, clientX: 140, clientY: 420 };
    fireEvent.click(screen.getByRole("paragraph"), point);
    expect(onDone).toHaveBeenCalledOnce();
    rerender(<GalStage {...props} choicesOverlay={<button onClick={pick}>走左边</button>} />);
    const choice = screen.getByRole("button", { name: "走左边" });

    advanceTime(80);
    fireEvent.click(choice, point);
    advanceTime(120);
    fireEvent.click(choice, { ...point, clientX: 150 });
    expect(pick).not.toHaveBeenCalled();
    fireEvent.click(choice, { ...point, clientY: 340 });
    expect(pick).toHaveBeenCalledTimes(1);
    fireEvent.click(choice, { detail: 0 }); // 键盘或辅助技术激活。
    expect(pick).toHaveBeenCalledTimes(2);
    advanceTime(250);
    fireEvent.click(choice, point);
    expect(pick).toHaveBeenCalledTimes(3);
  });

  it("切到另一幕已经读完的存档，会立即上报完成并允许选择", () => {
    vi.useFakeTimers();
    const { props, rerender, onDone } = renderStage({ segments: [segments[2]] });
    const point = { detail: 1, clientX: 180, clientY: 420 };
    fireEvent.click(screen.getByRole("paragraph"), point);
    const pick = vi.fn();
    const key = "gal-stage-already-read";
    sessionStorage.setItem(key, JSON.stringify({ idx: 0, done: true }));
    try {
      rerender(<GalStage {...props} stageKey="other" persistKey={key}
        choicesOverlay={<button onClick={pick}>继续调查</button>} />);
      expect(onDone).toHaveBeenCalledTimes(2);
      fireEvent.click(screen.getByRole("button", { name: "继续调查" }), point);
      expect(pick).toHaveBeenCalledOnce();
    } finally {
      sessionStorage.removeItem(key);
    }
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

  it("加载时点击提示或正文、按快捷键、等待打字都不会提前完成末句", () => {
    vi.useFakeTimers();
    const { onDone, props, rerender } = renderStage({ segments: segments.slice(-1) });
    const body = screen.getByRole("paragraph");
    advanceTime(30);
    rerender(<GalStage {...props} loadingMessage="正在推演下一幕剧情…" />);
    expect(screen.getByRole("status")).toHaveTextContent("正在推演下一幕剧情…");
    fireEvent.click(screen.getByText("正在推演下一幕剧情…"));
    fireEvent.click(body);
    fireEvent.keyDown(window, { key: "Enter" });
    advanceTime(2000);
    expect(body.textContent).toBe("灯");
    expect(onDone).not.toHaveBeenCalled();
    rerender(<GalStage {...props} />);
    fireEvent.click(body);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("加载时继续按钮和已排定的自动播放都不能换句，加载结束后恢复播放", () => {
    vi.useFakeTimers();
    const { onProgress, props, rerender } = renderStage();
    const body = screen.getByRole("paragraph");
    fireEvent.click(screen.getByRole("button", { name: /自动/ }));
    advanceTime(30 * segments[0].text.length);
    rerender(<GalStage {...props} loadingMessage="正在推演下一幕剧情…" />);
    const next = screen.getByRole("button", { name: "继续下一句" });
    expect(next).toBeDisabled();
    fireEvent.click(next);
    fireEvent.click(body);
    advanceTime(2000);
    expect(body.textContent).toBe("深夜的出租屋安静得只剩键盘声");
    expect(onProgress.mock.calls).toEqual([[0, segments.length]]);
    rerender(<GalStage {...props} />);
    expect(next).toBeEnabled();
    advanceTime(1400);
    expect(screen.getByText("周砚秋")).toBeInTheDocument();
    expect(screen.queryByText(/第\s*\d+\/\d+\s*句/)).toBeNull();
  });

  it("舞台底栏不渲染第 X/Y 句进度提示", () => {
    vi.useFakeTimers();
    renderStage();
    expect(document.querySelector(".gal-progress")).toBeNull();
    expect(screen.queryByText(/第\s*\d+\/\d+\s*句/)).toBeNull();
    const body = screen.getByRole("paragraph");
    for (let i = 0; i < segments.length; i += 1) {
      fireEvent.click(body);
      expect(screen.queryByText(/第\s*\d+\/\d+\s*句/)).toBeNull();
      if (i + 1 < segments.length) {
        fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
      }
    }
    expect(document.querySelector(".gal-progress")).toBeNull();
    expect(screen.queryByText(/第\s*\d+\/\d+\s*句/)).toBeNull();
  });

  it("主角台词名字牌始终标注「你」，配角标注对应姓名，旁白无名字牌", () => {
    vi.useFakeTimers();
    const customSegments = [
      {
        segment_id: "s-pro",
        page_index: 0,
        order: 1,
        speaker_type: "character" as const,
        character_id: "p_pro",
        speaker_name: "你",
        beat_type: "dialogue" as const,
        text: "先把门窗关好。",
      },
      {
        segment_id: "s-npc",
        page_index: 0,
        order: 2,
        speaker_type: "character" as const,
        character_id: "npc_unlisted",
        speaker_name: "林晚",
        beat_type: "dialogue" as const,
        text: "钥匙不在抽屉里。",
      },
      {
        segment_id: "s-nar",
        page_index: 0,
        order: 3,
        speaker_type: "narrator" as const,
        character_id: null,
        beat_type: "narration" as const,
        text: "两人同时停下动作。",
      },
    ];
    const { container } = render(
      <GalStage
        stageKey="test-names"
        scenes={[]}
        bgUrls={[]}
        portraits={[]}
        segments={customSegments}
        ledger={{
          anchor: {
            protagonist_name: "林舟",
            gender: "男",
            age: "24",
            background: "",
            identity: "档案员",
            world: "realistic",
            person: "second",
            factual_source_only: false,
            user_avoid: [],
          },
          persons: [
            {
              person_id: "p_pro",
              name: "林舟",
              aliases: [],
              role: "protagonist",
              gender: "男",
              age: "24",
              background: "",
              identity: "档案员",
              identity_hint: "",
              traits: [],
              locked: true,
              path_scope: "shared",
              path_scopes: ["shared"],
              relationships: {},
            },
          ],
          timeline: [],
          events: [],
          causality: [],
        }}
        onDone={vi.fn()}
      />,
    );
    expect(container.querySelector(".gal-dialog-name")?.textContent).toBe("你");
    expect(screen.queryByText("林舟")).toBeNull();

    const body = screen.getByRole("paragraph");
    fireEvent.click(body);
    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    expect(container.querySelector(".gal-dialog-name")?.textContent).toBe("林晚");

    fireEvent.click(body);
    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    expect(container.querySelector(".gal-dialog-name")).toBeNull();
  });

  it("内联场景标记拆分为独立环境卡且不与人物对话混排", () => {
    vi.useFakeTimers();
    const { container } = render(
      <GalStage
        stageKey="test-scene-split"
        scenes={[]}
        bgUrls={[]}
        portraits={[]}
        segments={[
          {
            segment_id: "s-mix",
            page_index: 0,
            order: 1,
            speaker_type: "character",
            character_id: "npc_1",
            speaker_name: "林晚",
            beat_type: "dialogue",
            text: "---SCENE:图书馆·清晨·晴---\n「先看借阅卡。」",
          },
        ]}
        ledger={{
          anchor: {
            protagonist_name: "林舟",
            gender: "男",
            age: "24",
            background: "",
            identity: "档案员",
            world: "realistic",
            person: "second",
            factual_source_only: false,
            user_avoid: [],
          },
          persons: [],
          timeline: [],
          events: [],
          causality: [],
        }}
        onDone={vi.fn()}
      />,
    );
    const body = screen.getByRole("paragraph");
    fireEvent.click(body);
    expect(container.querySelector(".gal-dialog")?.getAttribute("data-beat-type")).toBe("environment");
    expect(body.textContent).toContain("图书馆 · 清晨 · 晴");
    expect(body.textContent).not.toContain("先看借阅卡");
    expect(container.querySelector(".gal-dialog-name")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    fireEvent.click(body);
    expect(container.querySelector(".gal-dialog-name")?.textContent).toBe("林晚");
    expect(body.textContent).toContain("先看借阅卡");
    expect(body.textContent).not.toContain("SCENE:");
  });

  it("第一类与第二类跨组并列卡展示【动作/神态】正文并在左上角标出归属人物", () => {
    vi.useFakeTimers();
    const { container } = render(
      <GalStage
        stageKey="test-paired-cards"
        scenes={[]}
        bgUrls={[]}
        portraits={[]}
        segments={[
          {
            segment_id: "pair-1",
            page_index: 0,
            order: 1,
            speaker_type: "character",
            character_id: "p_lw",
            speaker_name: "林晚",
            beat_type: "dialogue",
            text: "【抬头看了眼时间】，时候不早了，我送你先回去吧。",
          },
          {
            segment_id: "pair-2",
            page_index: 0,
            order: 2,
            speaker_type: "character",
            character_id: "p_pro",
            speaker_name: "你",
            beat_type: "inner",
            text: "【攥紧衣角】，这下被看穿了。",
          },
          {
            segment_id: "act-1",
            page_index: 0,
            order: 3,
            speaker_type: "narrator",
            character_id: null,
            speaker_name: "林晚",
            beat_type: "action",
            text: "把伞柄往你手里塞了塞。",
          },
          {
            segment_id: "expr-1",
            page_index: 0,
            order: 4,
            speaker_type: "character",
            character_id: "p_lw",
            speaker_name: "林晚",
            beat_type: "expression",
            text: "耳根微微泛红。",
          },
        ]}
        ledger={{
          anchor: {
            protagonist_name: "林舟",
            gender: "男",
            age: "24",
            background: "",
            identity: "档案员",
            world: "realistic",
            person: "second",
            factual_source_only: false,
            user_avoid: [],
          },
          persons: [],
          timeline: [],
          events: [],
          causality: [],
        }}
        onDone={vi.fn()}
      />,
    );
    const body = screen.getByRole("paragraph");
    fireEvent.click(body);
    expect(container.querySelector(".gal-dialog")?.getAttribute("data-beat-type")).toBe("dialogue");
    expect(container.querySelector(".gal-dialog-name")?.textContent).toBe("林晚");
    expect(body.textContent).toBe("【抬头看了眼时间】 时候不早了，我送你先回去吧");

    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    fireEvent.click(body);
    expect(container.querySelector(".gal-dialog")?.getAttribute("data-beat-type")).toBe("inner");
    expect(container.querySelector(".gal-dialog-name")).toBeNull();
    expect(body.textContent).toBe("【攥紧衣角】 这下被看穿了");

    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    fireEvent.click(body);
    expect(container.querySelector(".gal-dialog")?.getAttribute("data-beat-type")).toBe("action");
    expect(container.querySelector(".gal-dialog-name")?.textContent).toBe("林晚");
    expect(body.textContent).toBe("【把伞柄往你手里塞了塞】");

    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    fireEvent.click(body);
    expect(container.querySelector(".gal-dialog")?.getAttribute("data-beat-type")).toBe("expression");
    expect(container.querySelector(".gal-dialog-name")?.textContent).toBe("林晚");
    expect(body.textContent).toBe("【耳根微微泛红】");
  });

  it("同段简短连句保持舒适完整，不切出两字零碎卡", () => {
    vi.useFakeTimers();
    const { container } = render(
      <GalStage
        stageKey="test-cohesive-short"
        scenes={[]}
        bgUrls={[]}
        portraits={[]}
        segments={[
          {
            segment_id: "short-1",
            page_index: 0,
            order: 1,
            speaker_type: "character",
            character_id: "p_lw",
            speaker_name: "林晚",
            beat_type: "dialogue",
            text: "行。那明天走侧门，别迟到。",
          },
        ]}
        ledger={{
          anchor: {
            protagonist_name: "林舟",
            gender: "男",
            age: "24",
            background: "",
            identity: "档案员",
            world: "realistic",
            person: "second",
            factual_source_only: false,
            user_avoid: [],
          },
          persons: [],
          timeline: [],
          events: [],
          causality: [],
        }}
        onDone={vi.fn()}
      />,
    );
    const body = screen.getByRole("paragraph");
    fireEvent.click(body);
    expect(container.querySelector(".gal-dialog-name")?.textContent).toBe("林晚");
    expect(body.textContent).toBe("行。那明天走侧门，别迟到");
  });

  it("卡片末尾去掉句号/逗号/冒号等陈述符号，仅保留语气符号（？！……）", () => {
    vi.useFakeTimers();
    render(
      <GalStage
        stageKey="test-punct-clean"
        scenes={[]}
        bgUrls={[]}
        portraits={[]}
        segments={[
          { segment_id: "c1", page_index: 0, order: 1, speaker_type: "character", character_id: "p1", speaker_name: "林晚", beat_type: "dialogue", text: "什么要求？" },
          { segment_id: "c2", page_index: 0, order: 2, speaker_type: "character", character_id: "p1", speaker_name: "林晚", beat_type: "dialogue", text: "比赛完再说！" },
          { segment_id: "c3", page_index: 0, order: 3, speaker_type: "character", character_id: "p1", speaker_name: "林晚", beat_type: "dialogue", text: "上钩这词用得，" },
          { segment_id: "c4", page_index: 0, order: 4, speaker_type: "narrator", character_id: null, beat_type: "narration", text: "照片底下跟了一行字：" },
        ]}
        ledger={ledger}
        onDone={vi.fn()}
      />,
    );
    const body = screen.getByRole("paragraph");
    fireEvent.click(body);
    expect(body.textContent).toBe("什么要求？");

    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    fireEvent.click(body);
    expect(body.textContent).toBe("比赛完再说！");

    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    fireEvent.click(body);
    expect(body.textContent).toBe("上钩这词用得");

    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    fireEvent.click(body);
    expect(body.textContent).toBe("照片底下跟了一行字");
  });

  it("心理描写无论所属人为谁都不在左上角显示姓名或「你」", () => {
    vi.useFakeTimers();
    renderStage({
      segments: [
        {
          segment_id: "in-pro",
          page_index: 0,
          order: 1,
          speaker_type: "character",
          character_id: "p_pro",
          speaker_name: "你",
          beat_type: "inner",
          text: "心里忽然空了一拍。",
        },
        {
          segment_id: "in-npc",
          page_index: 0,
          order: 2,
          speaker_type: "character",
          character_id: "p1",
          speaker_name: "周砚秋",
          beat_type: "inner",
          text: "她暗自把钥匙攥紧。",
        },
      ],
    });
    const body = screen.getByRole("paragraph");
    fireEvent.click(body);
    expect(document.querySelector(".gal-dialog")?.getAttribute("data-beat-type")).toBe("inner");
    expect(document.querySelector(".gal-dialog-name")).toBeNull();
    expect(body.textContent).toBe("心里忽然空了一拍");

    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    fireEvent.click(body);
    expect(document.querySelector(".gal-dialog")?.getAttribute("data-beat-type")).toBe("inner");
    expect(document.querySelector(".gal-dialog-name")).toBeNull();
    expect(body.textContent).toBe("她暗自把钥匙攥紧");
  });

  it("同页连续多句旁白合并成同一张旁白卡，不跨类型或跨页混并", () => {
    vi.useFakeTimers();
    const onProgress = vi.fn();
    renderStage({
      segments: [
        { segment_id: "n1", page_index: 0, order: 1, speaker_type: "narrator", character_id: null, beat_type: "narration", text: "楼道灯亮了。" },
        { segment_id: "n2", page_index: 0, order: 2, speaker_type: "narrator", character_id: null, beat_type: "narration", text: "桌上放着一张旧车票。" },
        { segment_id: "d1", page_index: 0, order: 3, speaker_type: "character", character_id: "p1", beat_type: "dialogue", text: "走吧。" },
        { segment_id: "n3", page_index: 0, order: 4, speaker_type: "narrator", character_id: null, beat_type: "narration", text: "风吹过站台。" },
        { segment_id: "n4", page_index: 1, order: 1, speaker_type: "narrator", character_id: null, beat_type: "narration", text: "下一页换景了。" },
      ],
      onProgress,
    });
    const body = screen.getByRole("paragraph");
    fireEvent.click(body);
    expect(body.textContent).toBe("楼道灯亮了。桌上放着一张旧车票");
    expect(onProgress).toHaveBeenCalledWith(0, 4);

    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    fireEvent.click(body);
    expect(screen.getByText("周砚秋")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    fireEvent.click(body);
    expect(body.textContent).toBe("风吹过站台");

    fireEvent.click(screen.getByRole("button", { name: "继续下一句" }));
    fireEvent.click(body);
    expect(body.textContent).toBe("下一页换景了");
  });

  it("超过 4 行的超长旁白会自动按旁白逻辑拆分成多张均衡卡片", async () => {
    const longText = [
      "你把红手套放回箱子，坐在储物间地板上，背靠着墙。外面天已经黑了，你还没开灯。",
      "手机屏幕的光照在膝盖上，你翻到那条语音，又听了一遍。他描述路线的时候声音里带着风，好像已经骑在路上了。",
      "再后来你们见面就少了。没有吵架，没有谁提分开，就是消息回得越来越短，约时间越来越难凑。",
      "最后那通电话是他打来的。晚上十点多，你刚洗完澡，头发还滴着水。他问你睡了吗，你说没有。",
    ].join("");
    const onProgress = vi.fn();
    renderStage({
      segments: [{ segment_id: "long-1", page_index: 0, order: 1, speaker_type: "narrator", character_id: null, beat_type: "narration", text: longText }],
      onProgress,
    });

    await waitFor(() => expect(onProgress).toHaveBeenCalled());
    const totalSegments = onProgress.mock.calls.at(-1)?.[1] ?? 0;
    expect(totalSegments).toBe(2);
    // 首屏停在逻辑转折前的两句，不提前塞入后面的段落
    expect(screen.queryByText(/最后那通电话/)).toBeNull();

    fireEvent.keyDown(window, { key: "Enter" });
    fireEvent.keyDown(window, { key: "Enter" });
    await waitFor(() => expect(onProgress).toHaveBeenCalledWith(1, totalSegments));
    fireEvent.keyDown(window, { key: "Enter" });
    expect(screen.getByRole("paragraph").textContent?.startsWith("再后来你们见面就少了")).toBe(true);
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

  it("支持在画面中上方叠加回看提示条，且点击其中按钮不推进台词", () => {
    const onBack = vi.fn();
    const { onProgress } = renderStage({
      topBanner: (
        <button type="button" onClick={onBack}>
          回到当前进度 →
        </button>
      ),
    });

    const backBtn = screen.getByRole("button", { name: "回到当前进度 →" });
    expect(backBtn.closest(".gal")).toBeTruthy();
    expect(backBtn.closest(".gal-top-banner")).toBeTruthy();

    fireEvent.click(backBtn);
    expect(onBack).toHaveBeenCalledTimes(1);
    expect(onProgress).not.toHaveBeenCalledWith(1, 3);
  });

  it("在场景切换时通过 onSceneChange 通知父组件当前画面 URL", () => {
    const onSceneChange = vi.fn();
    const twoPageSegments: SpeechSegment[] = [
      { segment_id: "p0", page_index: 0, order: 1, speaker_type: "narrator", character_id: null, text: "第一页画面。" },
      { segment_id: "p1", page_index: 1, order: 2, speaker_type: "narrator", character_id: null, text: "第二页换场景了。" },
    ];
    const twoScenes: VisualScene[] = [
      { scene_id: "sc-0", anchor_id: "a0", page_range: [0, 0] },
      { scene_id: "sc-1", anchor_id: "a1", page_range: [1, 1] },
    ];

    renderStage({
      segments: twoPageSegments,
      scenes: twoScenes,
      bgUrls: ["/scene-a.png", "/scene-b.png"],
      onSceneChange,
    });

    expect(onSceneChange).toHaveBeenCalledWith("/scene-a.png");

    // 第一次点击补全当前句打字，第二次点击推进到第 2 页触发切场景
    const dialog = document.querySelector(".gal-dialog")!;
    fireEvent.click(dialog);
    fireEvent.click(dialog);
    expect(onSceneChange).toHaveBeenLastCalledWith("/scene-b.png");
  });

  it("多场景共享占位 URL 时不产生重复 DOM 节点且第三场景下标不漂移", () => {
    vi.useFakeTimers();
    const OriginalImage = window.Image;
    class LoadedMockImage {
      onload: (() => void) | null = null;
      set src(_val: string) {
        window.setTimeout(() => this.onload?.(), 10);
      }
    }
    vi.stubGlobal("Image", LoadedMockImage);
    try {
      const onSceneChange = vi.fn();
      const threePageSegments: SpeechSegment[] = [
        { segment_id: "p0", page_index: 0, order: 1, speaker_type: "narrator", character_id: null, text: "第一页。" },
        { segment_id: "p1", page_index: 1, order: 2, speaker_type: "narrator", character_id: null, text: "第二页。" },
        { segment_id: "p2", page_index: 2, order: 3, speaker_type: "narrator", character_id: null, text: "第三页。" },
      ];
      const threeScenes: VisualScene[] = [
        { scene_id: "sc-0", anchor_id: "a0", page_range: [0, 0] },
        { scene_id: "sc-1", anchor_id: "a1", page_range: [1, 1] },
        { scene_id: "sc-2", anchor_id: "a2", page_range: [2, 2] },
      ];

      renderStage({
        segments: threePageSegments,
        scenes: threeScenes,
        bgUrls: ["/scene-a.png", "/scene-a.png", "/scene-c.png"],
        onSceneChange,
      });

      advanceTime(350);
      expect(document.querySelectorAll(".gal-bg-stack .gal-bg")).toHaveLength(2);
      const dialog = document.querySelector(".gal-dialog")!;
      fireEvent.click(dialog);
      fireEvent.click(dialog);
      expect(onSceneChange).toHaveBeenLastCalledWith("/scene-a.png");
      fireEvent.click(dialog);
      fireEvent.click(dialog);
      expect(onSceneChange).toHaveBeenLastCalledWith("/scene-c.png");
    } finally {
      vi.stubGlobal("Image", OriginalImage);
    }
  });

  it("仅语言描写默认触发TTS，自动剥离【动作】括号内容并使用已绑定的角色音色", () => {
    vi.useFakeTimers();
    const voiceProvider = {
      listVoices: vi.fn(),
      speak: vi.fn().mockResolvedValue(undefined),
      pause: vi.fn(),
      resume: vi.fn(),
      stop: vi.fn(),
    };
    const genderLedger = {
      anchor: { protagonist_name: "沈知", gender: "男", identity: "测绘员" },
      persons: [
        { person_id: "p_pro", voice_id: "young-m", name: "沈知", role: "主角", gender: "男", identity: "测绘员" },
        {
          person_id: "p_girl", voice_id: "young-f",
          name: "林知夏",
          role: "配角",
          gender: "女",
          age: "25岁",
          identity: "植物园策展人",
          traits: ["温柔", "敏锐"],
        },
        {
          person_id: "p_grandpa", voice_id: "old-m",
          name: "陈大爷",
          role: "配角",
          identity: "退休钟表匠",
        },
      ],
      characterProfiles: [
        {
          characterId: "p_grandpa",
          name: "陈大爷",
          appearance: {
            distinctive_features: ["满头白发", "深色老花镜"],
          },
          relationships: { p_pro: "街坊晚辈" },
        },
      ],
    } as unknown as Ledger;

    render(
      <GalStage
        stageKey="test-tts-dialogue-only"
        scenes={[]}
        bgUrls={[]}
        portraits={[]}
        voiceProvider={voiceProvider}
        segments={[
          {
            segment_id: "seg-env",
            page_index: 0,
            order: 1,
            speaker_type: "narrator",
            character_id: null,
            beat_type: "environment",
            text: "路灯刚亮起，街道微湿。",
          },
          {
            segment_id: "seg-act",
            page_index: 0,
            order: 2,
            speaker_type: "character",
            character_id: "p_girl",
            speaker_name: "林知夏",
            beat_type: "action",
            text: "【把鞋带绕了第二圈】",
          },
          {
            segment_id: "seg-dlg-f",
            page_index: 0,
            order: 3,
            speaker_type: "character",
            character_id: "p_girl",
            speaker_name: "林知夏",
            beat_type: "dialogue",
            text: "【把鞋带绕了第二圈】，你怎么出来了。",
          },
          {
            segment_id: "seg-inner",
            page_index: 0,
            order: 4,
            speaker_type: "character",
            character_id: "p_pro",
            speaker_name: "你",
            beat_type: "inner",
            text: "这下被看穿了。",
          },
          {
            segment_id: "seg-dlg-m",
            page_index: 0,
            order: 5,
            speaker_type: "character",
            character_id: "p_pro",
            speaker_name: "你",
            beat_type: "dialogue",
            text: "顺路买瓶水",
          },
          {
            segment_id: "seg-dlg-old",
            page_index: 0,
            order: 6,
            speaker_type: "character",
            character_id: "p_grandpa",
            speaker_name: "陈大爷",
            beat_type: "dialogue",
            text: "坐下歇会儿再走",
          },
        ]}
        ledger={genderLedger}
        onDone={vi.fn()}
      />,
    );

    const body = screen.getByRole("paragraph");
    // environment 不朗读
    expect(voiceProvider.speak).not.toHaveBeenCalled();

    // action 不朗读
    fireEvent.click(body);
    fireEvent.click(body);
    expect(voiceProvider.speak).not.toHaveBeenCalled();

    // 女主 dialogue：页面按空格分隔展示，TTS 只传纯台词并直接按人物性别与年龄直选音色，不附加动作提示词
    fireEvent.click(body);
    fireEvent.click(body);
    fireEvent.click(body);
    expect(body.textContent).toBe("【把鞋带绕了第二圈】 你怎么出来了");
    expect(voiceProvider.speak).toHaveBeenCalledTimes(1);
    expect(voiceProvider.speak).toHaveBeenLastCalledWith(
      expect.objectContaining({ segment_id: "seg-dlg-f", text: "你怎么出来了" }),
      "young-f",
      expect.objectContaining({
        gender: "female",
        age: "25岁",
        persona: expect.objectContaining({
          name: "林知夏",
          gender: "女",
          identity: "植物园策展人",
          traits: ["温柔", "敏锐"],
        }),
      }),
    );
    expect(voiceProvider.speak.mock.calls[0]?.[2]?.stageCue).toBeUndefined();

    // inner 不朗读
    fireEvent.click(body);
    fireEvent.click(body);
    expect(voiceProvider.speak).toHaveBeenCalledTimes(1);

    // 主角 dialogue：未手工选音色时按男性性别分配并附带主角人设
    fireEvent.click(body);
    fireEvent.click(body);
    expect(voiceProvider.speak).toHaveBeenCalledTimes(2);
    expect(voiceProvider.speak).toHaveBeenLastCalledWith(
      expect.objectContaining({ segment_id: "seg-dlg-m", text: "顺路买瓶水" }),
      "young-m",
      expect.objectContaining({
        persona: expect.objectContaining({
          name: "沈知",
          gender: "男",
          identity: "测绘员",
        }),
      }),
    );

    // 老年配角即使未填 gender/age 字段，也从称谓与外貌特征推导性别并把 features 透传给后端锁定老年音色
    fireEvent.click(body);
    fireEvent.click(body);
    expect(voiceProvider.speak).toHaveBeenCalledTimes(3);
    expect(voiceProvider.speak).toHaveBeenLastCalledWith(
      expect.objectContaining({ segment_id: "seg-dlg-old", text: "坐下歇会儿再走" }),
      "old-m",
      expect.objectContaining({
        persona: expect.objectContaining({
          name: "陈大爷",
          identity: "退休钟表匠",
          features: ["满头白发", "深色老花镜"],
        }),
      }),
    );
  });

  it("旁白/动作阶段提前调用 prefetch 预合成下一句台词", () => {
    vi.useFakeTimers();
    const speak = vi.fn().mockResolvedValue(undefined);
    const prefetch = vi.fn();
    const provider = {
      listVoices: vi.fn().mockResolvedValue([]),
      speak,
      prefetch,
      pause: vi.fn(),
      resume: vi.fn(),
      stop: vi.fn(),
    };
    const ledger = {
      anchor: { protagonist_name: "沈知", gender: "男" },
      persons: [
        { person_id: "p_girl", voice_id: "young-f", name: "林知夏", role: "配角", gender: "女", age: "24岁", identity: "馆员" },
      ],
    } as unknown as Ledger;

    render(
      <GalStage
        stageKey="test-prefetch-next-dialogue"
        scenes={[]}
        bgUrls={[]}
        portraits={[]}
        voiceProvider={provider}
        segments={[
          {
            segment_id: "seg-env-1",
            page_index: 0,
            order: 1,
            speaker_type: "narrator",
            character_id: null,
            beat_type: "environment",
            text: "雨点打在玻璃窗上。",
          },
          {
            segment_id: "seg-dlg-next",
            page_index: 0,
            order: 2,
            speaker_type: "character",
            character_id: "p_girl",
            speaker_name: "林知夏",
            beat_type: "dialogue",
            text: "【轻笑】 先把伞收起来吧。",
          },
        ]}
        ledger={ledger}
        onDone={vi.fn()}
      />,
    );

    expect(speak).not.toHaveBeenCalled();
    expect(prefetch).not.toHaveBeenCalled();

    vi.advanceTimersByTime(150);
    expect(prefetch).toHaveBeenCalledTimes(1);
    expect(prefetch).toHaveBeenCalledWith(
      expect.objectContaining({ segment_id: "seg-dlg-next", text: "先把伞收起来吧" }),
      "young-f",
      expect.objectContaining({
        gender: "female",
        age: "24岁",
        persona: expect.objectContaining({ name: "林知夏", gender: "女", age: "24岁", identity: "馆员" }),
      }),
    );
    expect(prefetch.mock.calls[0]?.[2]?.stageCue).toBeUndefined();
  });

  it("账本人物 gender 为空且身份中性时，优先读取卡片 speaker_gender=female 并透传给语音接口", () => {
    vi.useFakeTimers();
    const speak = vi.fn().mockResolvedValue(undefined);
    const provider = {
      listVoices: vi.fn().mockResolvedValue([]),
      speak,
      pause: vi.fn(),
      resume: vi.fn(),
      stop: vi.fn(),
    };
    const neutralLedger = {
      anchor: { protagonist_name: "傅怀升", gender: "男" },
      persons: [
        { person_id: "p_pro", voice_id: "young-m", name: "傅怀升", role: "protagonist", gender: "男" },
        { person_id: "p_sz", voice_id: "young-f", name: "桑稚", role: "配角", gender: "", identity: "艺人" },
      ],
    } as unknown as Ledger;

    render(
      <GalStage
        stageKey="test-speaker-gender-priority"
        scenes={[]}
        bgUrls={[]}
        portraits={[]}
        voiceProvider={provider}
        segments={[
          {
            segment_id: "seg-sz-1",
            page_index: 0,
            order: 1,
            speaker_type: "character",
            character_id: "p_sz",
            speaker_name: "桑稚",
            beat_type: "dialogue",
            speaker_gender: "female",
            text: "我经纪人说，你们的物料下周就发。",
          },
        ]}
        ledger={neutralLedger}
        onDone={vi.fn()}
      />,
    );

    expect(speak).toHaveBeenCalledTimes(1);
    expect(speak).toHaveBeenLastCalledWith(
      expect.objectContaining({ segment_id: "seg-sz-1", text: "我经纪人说，你们的物料下周就发" }),
      "young-f",
      expect.objectContaining({
        gender: "female",
        persona: expect.objectContaining({ name: "桑稚", gender: "女", identity: "艺人" }),
      }),
    );
  });

  it("非打字态下若首句自动播放被 NotAllowedError 拦截，首次点击先原地解锁重播而不跳过该句", async () => {
    window.sessionStorage.clear();
    const persistKey = "test-gal-autoplay-unlock";
    window.sessionStorage.setItem(persistKey, JSON.stringify({ idx: 1, done: false }));

    const speak = vi
      .fn()
      .mockRejectedValueOnce(Object.assign(new Error("play() failed because user didn't interact"), { name: "NotAllowedError" }))
      .mockResolvedValue(undefined);
    const provider = {
      listVoices: vi.fn().mockResolvedValue([]),
      speak,
      pause: vi.fn(),
      resume: vi.fn(),
      stop: vi.fn(),
    };

    const navSegs: SpeechSegment[] = [
      { segment_id: "seg-0", page_index: 0, order: 1, speaker_type: "narrator", character_id: null, beat_type: "narration", text: "走廊灯灭了。" },
      { segment_id: "seg-1", page_index: 0, order: 2, speaker_type: "character", character_id: "p1", voice_id: "young-m", speaker_name: "周砚秋", beat_type: "dialogue", text: "先别走。" },
      { segment_id: "seg-2", page_index: 0, order: 3, speaker_type: "character", character_id: "p1", voice_id: "young-m", speaker_name: "周砚秋", beat_type: "dialogue", text: "把伞带上。" },
    ];

    renderStage({ persistKey, segments: navSegs, voiceProvider: provider,
      ledger: { persons: [{ person_id: "p1", name: "周砚秋", voice_id: "young-m" }] } as Ledger,
    });

    // 从持久化游标 idx=1 恢复时直接处于非打字完整展示态
    expect(screen.getByRole("paragraph").textContent).toBe("先别走");
    await waitFor(() => expect(speak).toHaveBeenCalledTimes(1));

    // 让 rejected promise 的 catch 微任务落地记录 pendingAutoplayRef
    await act(async () => {
      await Promise.resolve();
    });

    // 首次点击：先解锁并重播「先别走」，停留在同一句不跳过
    fireEvent.click(screen.getByRole("paragraph"));
    expect(screen.getByRole("paragraph").textContent).toBe("先别走");
    expect(speak).toHaveBeenCalledTimes(2);
    expect(speak).toHaveBeenLastCalledWith(
      expect.objectContaining({ segment_id: "seg-1", text: "先别走" }),
      expect.any(String),
      expect.anything(),
    );

    // 再次点击：正常推进到下一句「把伞带上」
    fireEvent.click(screen.getByRole("paragraph"));
    expect(screen.getByText("周砚秋")).toBeInTheDocument();
    await waitFor(() =>
      expect(speak).toHaveBeenLastCalledWith(
        expect.objectContaining({ segment_id: "seg-2", text: "把伞带上" }),
        expect.any(String),
        expect.anything(),
      ),
    );
    window.sessionStorage.clear();
  });

  it("立绘命中浏览器缓存时（img.complete && naturalWidth > 0）即使未再派发 onLoad 也自动淡入", () => {
    const completeSpy = vi.spyOn(HTMLImageElement.prototype, "complete", "get").mockReturnValue(true);
    const widthSpy = vi.spyOn(HTMLImageElement.prototype, "naturalWidth", "get").mockReturnValue(600);
    try {
      renderStage({
        portraits: [{ character_id: "p1", url: "/assets/cached_hero.webp" }],
        segments: [
          {
            segment_id: "seg-cached-1",
            page_index: 0,
            order: 1,
            speaker_type: "character",
            character_id: "p1",
            speaker_name: "林清霜",
            beat_type: "dialogue",
            text: "这一步，我们早就走到了。",
          },
        ],
      });
      const portraitImg = document.querySelector(".gal-portraits .gal-portrait") as HTMLImageElement | null;
      expect(portraitImg).not.toBeNull();
      expect(portraitImg?.classList.contains("is-loaded")).toBe(true);
    } finally {
      completeSpy.mockRestore();
      widthSpy.mockRestore();
    }
  });

  it("未具名陌生人（__unknown__ / ???）对话卡片左上角显示 ??? 且不会沿用前一句角色名", () => {
    renderStage({
      segments: [
        {
          segment_id: "seg-prev",
          page_index: 0,
          order: 1,
          speaker_type: "character",
          character_id: "p_cen",
          speaker_name: "岑千山",
          beat_type: "dialogue",
          text: "谁在那里？",
        },
        {
          segment_id: "seg-stranger-1",
          page_index: 0,
          order: 2,
          speaker_type: "character",
          character_id: "__unknown__",
          speaker_name: "???",
          beat_type: "dialogue",
          text: "别别别——我是收药的！",
        },
        {
          segment_id: "seg-stranger-2",
          page_index: 0,
          order: 3,
          speaker_type: "character",
          character_id: "__unknown__",
          speaker_name: "？？？",
          beat_type: "dialogue",
          text: "我只是路过。",
        },
      ],
    });

    expect(document.querySelector(".gal-dialog-name")?.textContent).toBe("岑千山");
    fireEvent.click(document.querySelector(".gal-dialog")!);
    fireEvent.click(document.querySelector(".gal-dialog")!);
    expect(document.querySelector(".gal-dialog-name")?.textContent).toBe("???");
    expect(screen.queryByText("岑千山")).not.toBeInTheDocument();

    fireEvent.click(document.querySelector(".gal-dialog")!);
    fireEvent.click(document.querySelector(".gal-dialog")!);
    expect(document.querySelector(".gal-dialog-name")?.textContent).toBe("???");
  });

  it("权威人物性别与唯一 voice_id 优先于错标句级性别，且陌生人 __unknown__ 不混用已有人物音色", async () => {
    const speak = vi.fn().mockResolvedValue(undefined);
    const provider = {
      listVoices: vi.fn().mockResolvedValue([]),
      speak,
      pause: vi.fn(),
      resume: vi.fn(),
      stop: vi.fn(),
    };
    renderStage({
      voiceProvider: provider,
      ledger: {
        anchor: {
          protagonist_name: "程野",
          gender: "女",
          age: "20",
          background: "",
          identity: "外门弟子",
          world: "surreal",
          person: "second",
          factual_source_only: false,
          user_avoid: [],
        },
        persons: [
          {
            person_id: "p_pro",
            voice_id: "young-f",
            name: "程野",
            aliases: [],
            role: "protagonist",
            gender: "女",
            age: "20",
            background: "",
            identity: "外门弟子",
            identity_hint: "",
            traits: [],
            locked: true,
            path_scope: "shared",
            path_scopes: ["shared"],
            relationships: {},
          },
          {
            person_id: "p_lin",
            name: "林晚",
            aliases: [],
            role: "配角",
            gender: "女",
            age: "22",
            background: "",
            identity: "师姐",
            identity_hint: "",
            voice_id: "zh-CN-XiaoyiNeural",
            traits: [],
            locked: false,
            path_scope: "root",
            path_scopes: ["root"],
            relationships: {},
          },
        ],
        timeline: [],
        events: [],
        causality: [],
      },
      segments: [
        {
          segment_id: "s-pro-mismatch",
          page_index: 0,
          order: 1,
          speaker_type: "character",
          character_id: "p_pro",
          speaker_name: "你",
          beat_type: "dialogue",
          speaker_gender: "male",
          text: "把灯笼挑高一点。",
        },
        {
          segment_id: "s-lin-exact",
          page_index: 0,
          order: 2,
          speaker_type: "character",
          character_id: "p_lin",
          speaker_name: "林晚",
          beat_type: "dialogue",
          speaker_gender: "male",
          text: "跟紧我的步子。",
        },
        {
          segment_id: "s-unk",
          page_index: 0,
          order: 3,
          speaker_type: "character",
          character_id: "__unknown__",
          speaker_name: "???",
          beat_type: "dialogue",
          speaker_gender: "male",
          voice_id: "zh-CN-YunxiNeural",
          text: "站住，别动！",
        },
      ],
    });

    await waitFor(() =>
      expect(speak).toHaveBeenNthCalledWith(
        1,
        expect.objectContaining({ segment_id: "s-pro-mismatch", text: "把灯笼挑高一点" }),
        "young-f",
        expect.objectContaining({ gender: "female" }),
      ),
    );

    fireEvent.click(document.querySelector(".gal-dialog")!);
    fireEvent.click(document.querySelector(".gal-dialog")!);
    await waitFor(() =>
      expect(speak).toHaveBeenLastCalledWith(
        expect.objectContaining({ segment_id: "s-lin-exact", text: "跟紧我的步子" }),
        "zh-CN-XiaoyiNeural",
        expect.objectContaining({ gender: "female" }),
      ),
    );

    fireEvent.click(document.querySelector(".gal-dialog")!);
    fireEvent.click(document.querySelector(".gal-dialog")!);
    expect(screen.getByText("???")).toBeInTheDocument();
    expect(speak).toHaveBeenCalledTimes(2);
  });

  it("每局新开故事随机抽取 4 种对话卡片风格之一，同局锁定不飘移且渲染对应主题属性", () => {
    window.localStorage.clear();
    const seen = new Set<string>();
    const t1 = resolveDialogThemeForRun("run-theme-1", () => 0.1);
    const t1Repeat = resolveDialogThemeForRun("run-theme-1", () => 0.9);
    expect(t1Repeat).toBe(t1);
    seen.add(t1);

    const t2 = resolveDialogThemeForRun("run-theme-2", () => 0.1);
    expect(t2).not.toBe(t1);
    seen.add(t2);

    const t3 = resolveDialogThemeForRun("run-theme-3", () => 0.5);
    const t4 = resolveDialogThemeForRun("run-theme-4", () => 0.9);
    seen.add(t3);
    seen.add(t4);
    for (const id of seen) {
      expect(DIALOG_THEMES).toContain(id);
    }

    renderStage({ dialogTheme: "jade-paper" });
    expect(document.querySelector(".gal")?.getAttribute("data-dialog-theme")).toBe("jade-paper");
    expect(document.querySelector(".gal-dialog")?.getAttribute("data-dialog-theme")).toBe("jade-paper");
    window.localStorage.clear();
  });
});
