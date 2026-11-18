// 新内核 v2 前端契约测试：守住类型接入点与 API 路径。

import { describe, expect, it, vi } from "vitest";
import { v2Api } from "./api";
import type { GuideDraft } from "./types";

const DRAFT: GuideDraft = {
  situation: "想裸辞又怕空窗期",
  tone: "克制、真实",
  takeaway: "看清方向",
  duration_tier: "short",
  extra_keywords: ["裸辞"],
  world: "realistic",
};

describe("v2 API 接入", () => {
  it("createRun 把引导草稿以 intent 字段送到 /stories", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ run: { run_id: "run-1", status: "opening" } }),
    });
    vi.stubGlobal("fetch", fetchMock);
    await v2Api.createRun(DRAFT);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/stories");
    const body = JSON.parse(String(init.body));
    expect(body.entry_mode).toBe("guided");
    expect(body.intent.situation).toBe("想裸辞又怕空窗期");
    vi.unstubAllGlobals();
  });

  it("choose 带 choice_id 送到正确节点路径", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ node: { node_id: "n2" }, status: "running", completed: false, ending: null }),
    });
    vi.stubGlobal("fetch", fetchMock);
    await v2Api.choose("run-1", "n1", "c1");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v2/stories/run-1/nodes/n1/choose");
    expect(JSON.parse(String(init.body)).choice_id).toBe("c1");
    vi.unstubAllGlobals();
  });

  it("非 2xx 抛出后端 detail 作为错误", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: false,
      status: 404,
      json: async () => ({ detail: "RUN_NOT_FOUND: x" }),
    });
    vi.stubGlobal("fetch", fetchMock);
    await expect(v2Api.getNode("x", "y")).rejects.toThrow("RUN_NOT_FOUND");
    vi.unstubAllGlobals();
  });
});
