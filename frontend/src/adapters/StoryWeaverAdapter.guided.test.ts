import { afterEach, describe, expect, it, vi } from "vitest";
import { StoryWeaverAdapter } from "./StoryWeaverAdapter";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("StoryWeaverAdapter one-pass Skill endpoint", () => {
  it("parses model/tool events and returns the material-library result", async () => {
    const frames = [
      'event: model_turn\ndata: {"turn":1}\n\n',
      'event: tool_start\ndata: {"tool":"validate_three_tables"}\n\n',
      'event: done\ndata: {"result":{"ok":true,"action":"material_library_ready","status":"completed","candidate_count":2,"material_library":{"counts":{"eligible_fragments":3}}}}\n\n',
    ];
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        const encoder = new TextEncoder();
        for (const frame of frames) controller.enqueue(encoder.encode(frame));
        controller.close();
      },
    });
    const fetchMock = vi.fn().mockResolvedValue(new Response(stream, {
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
    }));
    vi.stubGlobal("fetch", fetchMock);
    const events: Array<{ event: string; data: Record<string, unknown> }> = [];
    const adapter = new StoryWeaverAdapter();

    const result = await adapter.runGuidedConversationTurnStream({
      messages: [{ role: "user", content: "我想体验创业。" }],
    }, (event) => events.push(event));

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0][0])).toContain("/api/v1/agent/conversation/turn/stream");
    expect(events.map((event) => event.event)).toEqual(["model_turn", "tool_start", "done"]);
    expect(result.action).toBe("material_library_ready");
    expect(result.material_library?.counts).toEqual({ eligible_fragments: 3 });
  });

  it("surfaces a backend error event instead of returning an empty success", async () => {
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(
          'event: error\ndata: {"error_code":"GUIDED_USER_INPUT_REQUIRED","message":"请提供一次自然语言故事偏好"}\n\n',
        ));
        controller.close();
      },
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(stream, { status: 200 })));
    const adapter = new StoryWeaverAdapter();

    await expect(adapter.runGuidedConversationTurnStream({
      messages: [{ role: "user", content: "" }],
    }, () => undefined)).rejects.toThrow("请提供一次自然语言故事偏好");
  });
});
