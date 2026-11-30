import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../api";
import { SharePosterModal } from "./SharePosterModal";
import type { ShareCardData, StoryRun } from "../types";

const mockCard: ShareCardData = {
  run_id: "run-poster-1",
  title: "雨停之前把钥匙还你",
  genre: "romance",
  genre_label: "言情·温情",
  tone: "甜蜜",
  theme: "暗恋成真",
  cover_url: "/life-crossroads/covers/romance.webp",
  completed_at: "2026-11-30T12:00:00Z",
  stage_count: 5,
  choice_trail: ["递出那把干伞", "在地铁口叫住她"],
  verdict: "你把迟到半拍的心意递了出去，雨声替你收下了答案。",
  candidate_quotes: [
    "你把迟到半拍的心意递了出去，雨声替你收下了答案。",
    "便利店的暖光落在肩上，你们终于不用再找顺路的借口。",
  ],
  ending_excerpt: "便利店的暖光落在肩上。",
};

const mockRun = {
  run_id: "run-poster-1",
  status: "completed",
  title: "雨停之前把钥匙还你",
  ending_text: "便利店的暖光落在肩上，你们终于不用再找顺路的借口。",
  sources: [],
  ledger: { persons: [] },
  created_at: "2026-11-30T11:00:00Z",
  updated_at: "2026-11-30T12:00:00Z",
} as unknown as StoryRun;

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("SharePosterModal", () => {
  it("拉取通关判词后渲染海报预览，支持切换版式、换一句与下载 PNG", async () => {
    const spyGet = vi.spyOn(v2Api, "getShareCard").mockResolvedValue({ share_card: mockCard });

    const origCreateElement = document.createElement.bind(document);
    const clickSpy = vi.fn();
    vi.spyOn(document, "createElement").mockImplementation((tagName: string) => {
      const el = origCreateElement(tagName);
      if (tagName.toLowerCase() === "a") {
        el.click = clickSpy;
      }
      return el;
    });
    const origToBlob = HTMLCanvasElement.prototype.toBlob;
    HTMLCanvasElement.prototype.toBlob = function (cb) {
      cb(new Blob(["png-bytes"], { type: "image/png" }));
    };
    const origCreateUrl = URL.createObjectURL;
    const origRevokeUrl = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:mock-poster");
    URL.revokeObjectURL = vi.fn();

    try {
      render(
        <SharePosterModal
          open
          runId="run-poster-1"
          initialRun={mockRun}
          authorName="旅人阿泽"
          onClose={() => {}}
        />,
      );

      await waitFor(() => {
        expect(spyGet).toHaveBeenCalledWith("run-poster-1");
      });

      const quoteBox = screen.getByLabelText("2. 通关判词 / 海报金句") as HTMLTextAreaElement;
      expect(quoteBox.value).toBe(mockCard.verdict);
      expect(screen.queryByText(/1080 × 1440/)).toBeNull();
      expect(screen.queryByText(/适合朋友圈与小红书分享/)).toBeNull();

      // 切换文案金句
      fireEvent.click(screen.getByRole("button", { name: "换一句" }));
      expect(quoteBox.value).toBe(mockCard.candidate_quotes[1]);

      // 依次切换到粗野画报与暗黑传说卡版式
      const brutalistBtn = screen.getByRole("button", { name: /粗野画报/ });
      fireEvent.click(brutalistBtn);
      expect(brutalistBtn.getAttribute("aria-pressed")).toBe("true");

      const hsBtn = screen.getByRole("button", { name: /暗黑传说/ });
      fireEvent.click(hsBtn);
      expect(hsBtn.getAttribute("aria-pressed")).toBe("true");

      // 保存高清海报
      fireEvent.click(screen.getByRole("button", { name: "保存高清海报" }));
      await waitFor(() => {
        expect(clickSpy).toHaveBeenCalledTimes(1);
      });
      expect(screen.getByText("海报已保存为高清 PNG 图片")).toBeTruthy();
    } finally {
      HTMLCanvasElement.prototype.toBlob = origToBlob;
      URL.createObjectURL = origCreateUrl;
      URL.revokeObjectURL = origRevokeUrl;
    }
  });
});
