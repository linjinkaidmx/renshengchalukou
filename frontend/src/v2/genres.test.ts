import { beforeEach, describe, expect, it, vi } from "vitest";
import { FALLBACK_GENRES, getGenreLabel, loadGenres, resetGenresCacheForTest } from "./genres";

describe("v2 genres 单源模块", () => {
  beforeEach(() => {
    resetGenresCacheForTest();
    vi.unstubAllGlobals();
  });

  it("首次调用请求 /api/v2/genres 并缓存结果，labelOf 优先返回后端标签", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        genres: [
          { genre_id: "realistic", label: "现实·硬核", tone_hint: "克制" },
          { genre_id: "horror", label: "中式恐怖", tone_hint: "细思极恐" },
        ],
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const first = await loadGenres();
    const second = await loadGenres();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v2/genres");
    expect(first).toBe(second);
    expect(getGenreLabel(first, "horror")).toBe("中式恐怖");
  });

  it("请求失败时回退到 FALLBACK_GENRES 且不锁死缓存，后续可重试恢复", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new Error("network down"))
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({
          genres: [{ genre_id: "suspense", label: "高能悬疑", tone_hint: "烧脑" }],
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const fallback = await loadGenres();
    expect(fallback).toEqual(FALLBACK_GENRES);

    const recovered = await loadGenres();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(getGenreLabel(recovered, "suspense")).toBe("高能悬疑");
  });
});
