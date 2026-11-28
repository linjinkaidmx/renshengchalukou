import { cleanup, fireEvent, render, screen, within, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { StoryAccountPanel } from "./StoryAccountPanel";
import { v2Api } from "../api";
import type { StoryRun } from "../types";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });
const run = (id: string, title: string, last: string, status: StoryRun["status"], stage: number): StoryRun => ({
  run_id: id, title, status, story_type: "悬疑·推理",
  created_at: "2026-11-24T01:00:00Z", updated_at: "2026-11-24T05:00:00Z",
  last_played_at: last, current_stage: stage, total_stages: 5,
  opening_preview: status === "opening" ? null : "午夜的走廊里出现了一张无法解释的字条。",
} as StoryRun);

describe("story archive cards", () => {
  it("orders by play time and distinguishes same-genre titles, pending and completed stories", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({ authenticated: false, user: null, auth_mode: "mock", mock_login_available: false });
    vi.spyOn(v2Api, "listRuns").mockResolvedValue({ runs: [
      run("a", "消失的第十三号房间", "2026-11-24T02:00:00Z", "running", 2),
      run("b", "午夜图书馆的失踪者", "2026-11-24T04:00:00Z", "completed", 5),
      run("c", "悬疑·推理 · 待生成", "2026-11-24T03:00:00Z", "opening", 0),
    ] });
    const markPlayed = vi.spyOn(v2Api, "markPlayed").mockResolvedValue({ last_played_at: "2026-11-24T05:00:00Z" });
    render(<MemoryRouter><Routes>
      <Route path="/" element={<StoryAccountPanel />} />
      <Route path="/v2/story/a" element={<h1>读档成功</h1>} />
    </Routes></MemoryRouter>);
    await waitFor(() => expect(document.querySelectorAll(".story-archive-card")).toHaveLength(3));
    const cards = [...document.querySelectorAll<HTMLElement>(".story-archive-card")];
    expect(cards.map(c => c.querySelector("h3")?.textContent)).toEqual(["午夜图书馆的失踪者", "悬疑·推理 · 待生成", "消失的第十三号房间"]);
    expect(within(cards[0]).getByRole("link", { name: /回顾故事/, hidden: true })).toHaveAttribute("href", "/v2/ending/b");
    expect(within(cards[1]).getByText(/尚未生成/)).toBeTruthy();
    expect(within(cards[2]).getByRole("progressbar", { hidden: true })).toHaveAttribute("aria-valuenow", "40");
    expect(within(cards[2]).getByRole("link", { name: /继续游玩/, hidden: true })).toHaveAttribute("href", "/v2/story/a");
    expect(within(cards[2]).getByText("创建于")).toBeTruthy();
    expect(within(cards[2]).getByText("最后游玩")).toBeTruthy();
    fireEvent.click(within(cards[2]).getByRole("link", { name: /继续游玩/, hidden: true }));
    expect(await screen.findByRole("heading", { name: "读档成功" })).toBeTruthy();
    expect(markPlayed).toHaveBeenCalledWith("a");
  });

  it("supports inline confirmation and deletes an archive card", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({ authenticated: false, user: null, auth_mode: "mock", mock_login_available: false });
    vi.spyOn(v2Api, "listRuns").mockResolvedValue({ runs: [
      run("a", "消失的第十三号房间", "2026-11-24T02:00:00Z", "running", 2),
      run("b", "午夜图书馆的失踪者", "2026-11-24T04:00:00Z", "completed", 5),
    ] });
    const deleteSpy = vi.spyOn(v2Api, "deleteRun").mockResolvedValue({ deleted: true, run_id: "b" });

    render(<StoryAccountPanel />, { wrapper: MemoryRouter });
    await waitFor(() => expect(document.querySelectorAll(".story-archive-card")).toHaveLength(2));

    fireEvent.click(screen.getByRole("button", { name: "删除档案 午夜图书馆的失踪者" }));
    expect(deleteSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith("b"));
    await waitFor(() => expect(document.querySelectorAll(".story-archive-card")).toHaveLength(1));
    expect(screen.queryByText("午夜图书馆的失踪者")).toBeNull();
  });
});
