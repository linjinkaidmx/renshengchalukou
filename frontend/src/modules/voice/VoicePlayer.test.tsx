import { afterEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, cleanup } from "@testing-library/react";
import { VoicePlayer } from "./VoicePlayer";
import { DEFAULT_NARRATOR_PREF_KEY, type VoiceProvider } from "./voice.types";

afterEach(cleanup);

function makeProvider() {
  let finish: (() => void) | undefined;
  const provider: VoiceProvider = {
    listVoices: vi.fn(async () => []),
    speak: vi.fn(() => new Promise<void>((resolve) => { finish = resolve; })),
    pause: vi.fn(),
    resume: vi.fn(),
    stop: vi.fn(),
  };
  return { provider, finish: () => finish?.() };
}

const segments = [{
  segment_id: "n1:p0:s1",
  page_index: 0,
  order: 1,
  speaker_type: "narrator" as const,
  character_id: null,
  text: "雨落了下来。",
}];

describe("VoicePlayer", () => {
  it("plays, pauses, resumes and stops the current page", async () => {
    const mock = makeProvider();
    render(
      <VoicePlayer
        segments={segments}
        pageIndex={0}
        fallbackText="雨落了下来。"
        playbackKey="n1:0"
        provider={mock.provider}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "播放" }));
    expect(mock.provider.speak).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole("button", { name: "暂停" }));
    expect(mock.provider.pause).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole("button", { name: "继续" }));
    expect(mock.provider.resume).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole("button", { name: "停止" }));
    expect(mock.provider.stop).toHaveBeenCalled();
    await act(async () => { mock.finish(); });
  });

  it("stops the previous utterance when the story page changes", () => {
    const mock = makeProvider();
    const view = render(
      <VoicePlayer
        segments={segments}
        pageIndex={0}
        fallbackText="雨落了下来。"
        playbackKey="n1:0"
        provider={mock.provider}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "播放" }));
    view.rerender(
      <VoicePlayer
        segments={segments}
        pageIndex={1}
        fallbackText="第二页。"
        playbackKey="n1:1"
        provider={mock.provider}
      />,
    );
    expect(mock.provider.stop).toHaveBeenCalled();
  });

  it("retries the same bound voice once when a character voice fails", async () => {
    const provider: VoiceProvider = {
      listVoices: vi.fn(async () => []),
      speak: vi.fn()
        .mockRejectedValueOnce(new Error("character voice unavailable"))
        .mockResolvedValueOnce(undefined),
      pause: vi.fn(),
      resume: vi.fn(),
      stop: vi.fn(),
    };
    const characterSegment = [{
      ...segments[0],
      speaker_type: "character" as const,
      character_id: "character-1",
    }];
    render(
      <VoicePlayer
        segments={characterSegment}
        pageIndex={0}
        fallbackText="雨落了下来。"
        playbackKey="n1:0"
        ledger={{
          characterProfiles: [{
            characterId: "character-1",
            voiceId: "browser:missing-voice",
          }],
        } as never}
        provider={provider}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "播放" }));
    await vi.waitFor(() => expect(provider.speak).toHaveBeenCalledTimes(2));
    expect(provider.speak).toHaveBeenNthCalledWith(1, expect.objectContaining({ character_id: "character-1" }), "browser:missing-voice", expect.anything());
    expect(provider.speak).toHaveBeenNthCalledWith(2, expect.objectContaining({ character_id: "character-1" }), "browser:missing-voice", expect.objectContaining({ buffered: true }));
  });

  it("does not retry with the same narrator voice, resets on page change, and handles repaginated fallback", async () => {
    const provider: VoiceProvider = {
      listVoices: vi.fn(async () => []),
      speak: vi.fn().mockRejectedValueOnce(new Error("tts down")).mockResolvedValue(undefined),
      pause: vi.fn(),
      resume: vi.fn(),
      stop: vi.fn(),
    };
    const oversizedZeroPageSegments = [{
      segment_id: "n1:p0:s1",
      page_index: 0,
      order: 1,
      speaker_type: "narrator" as const,
      character_id: null,
      text: "整章很长的一段文本。".repeat(20),
    }];
    const view = render(
      <VoicePlayer
        segments={oversizedZeroPageSegments}
        pageIndex={0}
        pageCount={3}
        fallbackText="只是第一页的较短正文。"
        playbackKey="n1:0"
        provider={provider}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "播放" }));
    await vi.waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("暂时无法播放语音"));
    expect(provider.speak).toHaveBeenCalledTimes(1);
    expect(provider.speak).toHaveBeenCalledWith(
      expect.objectContaining({ text: "只是第一页的较短正文。" }),
      "browser:default",
    );

    view.rerender(
      <VoicePlayer
        segments={oversizedZeroPageSegments}
        pageIndex={1}
        pageCount={3}
        fallbackText="第二页内容。"
        playbackKey="n1:1"
        provider={provider}
      />,
    );
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("shows active speaker label and stops on forceStopSignal", async () => {
    const mock = makeProvider();
    const characterSegment = [{
      ...segments[0],
      speaker_type: "character" as const,
      character_id: "character-1",
    }];
    const view = render(
      <VoicePlayer
        segments={characterSegment}
        pageIndex={0}
        fallbackText="雨落了下来。"
        playbackKey="n1:0"
        ledger={{
          characterProfiles: [{ characterId: "character-1", name: "小林", voiceId: "browser:v1" }],
        } as never}
        provider={mock.provider}
        forceStopSignal={0}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "播放" }));
    expect(screen.getByText("正在朗读 · 小林")).toBeInTheDocument();

    view.rerender(
      <VoicePlayer
        segments={characterSegment}
        pageIndex={0}
        fallbackText="雨落了下来。"
        playbackKey="n1:0"
        ledger={{
          characterProfiles: [{ characterId: "character-1", name: "小林", voiceId: "browser:v1" }],
        } as never}
        provider={mock.provider}
        forceStopSignal={1}
      />,
    );
    expect(mock.provider.stop).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "播放" })).toBeInTheDocument();
    await act(async () => { mock.finish(); });
  });

  it("skips an unbound character and keeps the narrator preference for real narration", async () => {
    window.localStorage.setItem(DEFAULT_NARRATOR_PREF_KEY, "browser:custom-narrator");
    try {
      const provider: VoiceProvider = {
        listVoices: vi.fn(async () => []),
        speak: vi
          .fn()
          .mockResolvedValueOnce(undefined)
          .mockRejectedValueOnce(new DOMException("interrupted", "AbortError")),
        pause: vi.fn(),
        resume: vi.fn(),
        stop: vi.fn(),
      };
      const charSeg = [{
        ...segments[0],
        speaker_type: "character" as const,
        character_id: "character-1",
      }];
      const view = render(
        <VoicePlayer
          segments={[...charSeg, { ...segments[0], segment_id: "narr", order: 2 }]}
          pageIndex={0}
          fallbackText="雨落了下来。"
          playbackKey="n1:0"
          ledger={{
            characterProfiles: [{ characterId: "character-1", name: "小林", voiceId: "browser:default" }],
          } as never}
          provider={provider}
        />,
      );

      fireEvent.click(screen.getByRole("button", { name: "播放" }));
      await vi.waitFor(() => expect(provider.speak).toHaveBeenCalledTimes(1));
      expect(provider.speak).toHaveBeenCalledWith(expect.objectContaining({ segment_id: "narr" }), "browser:custom-narrator");
      await vi.waitFor(() => expect(screen.getByRole("button", { name: "播放" })).toBeInTheDocument());

      // 再次播放时遇到外部系统中断（AbortError），状态应恢复为“播放”而不是卡在暂停/停止。
      fireEvent.click(screen.getByRole("button", { name: "播放" }));
      await vi.waitFor(() => expect(provider.speak).toHaveBeenCalledTimes(2));
      await vi.waitFor(() => expect(screen.getByRole("button", { name: "播放" })).toBeInTheDocument());
      view.unmount();
    } finally {
      window.localStorage.removeItem(DEFAULT_NARRATOR_PREF_KEY);
    }
  });
  it("旧章重排时，同文的两位说话人分别在各自页面用原声朗读", async () => {
    const speak = vi.fn().mockResolvedValue(undefined);
    const provider = { ...makeProvider().provider, speak };
    const cards = ["a", "b"].map((id, i) => ({
      ...segments[0], character_id: id, segment_id: id, order: i,
      speaker_type: "character" as const, text: "我到了。",
    }));
    const pages = ["许舟说：“我到了。”", "方静说：“我到了。”"];
    const ledger = { persons: [
      { person_id: "a", name: "许舟", voice_id: "young-m" },
      { person_id: "b", name: "方静", voice_id: "middle-f" },
    ] } as never;
    render(<VoicePlayer segments={cards} pages={pages} pageCount={2} pageIndex={1}
      playbackKey="page-2" fallbackText={pages[1]} ledger={ledger} provider={provider} />);
    fireEvent.click(screen.getByRole("button", { name: "播放" }));
    await vi.waitFor(() => expect(speak).toHaveBeenCalledTimes(1));
    expect(speak.mock.calls[0][1]).toBe("middle-f");
  });

});
