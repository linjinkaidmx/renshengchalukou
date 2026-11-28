import { cleanup, fireEvent, render, screen, within, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { StoryAccountPanel } from "./StoryAccountPanel";
import { StoryArchiveCard } from "./StoryArchiveCard";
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
    render(<MemoryRouter><StoryAccountPanel /></MemoryRouter>);
    await waitFor(() => expect(screen.getAllByRole("article")).toHaveLength(2));
    fireEvent.click(screen.getByRole("button", { name: "全部故事" }));
    await waitFor(() => expect(document.querySelectorAll(".story-archive-card")).toHaveLength(3));
    const cards = [...document.querySelectorAll<HTMLElement>(".story-archive-card")];
    expect(cards.map(c => c.querySelector("h3")?.textContent)).toEqual(["午夜图书馆的失踪者", "悬疑·推理 · 待生成", "消失的第十三号房间"]);
    expect(within(cards[0]).getByRole("link", { name: "查看结局" })).toHaveAttribute("href", "/v2/ending/b");
    expect(within(cards[0]).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
    expect(within(cards[1]).getByText(/尚未生成/)).toBeTruthy();
    expect(within(cards[2]).getByRole("progressbar", { hidden: true })).toHaveAttribute("aria-valuenow", "40");
    expect(within(cards[2]).getByRole("link", { name: "继续故事" })).toHaveAttribute("href", "/v2/story/a");
    expect(within(cards[2]).getByText("创建于")).toBeTruthy();
    expect(within(cards[2]).getByText("最后游玩")).toBeTruthy();
  });

  it("supports inline confirmation and deletes an archive card", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({ authenticated: false, user: null, auth_mode: "mock", mock_login_available: false });
    vi.spyOn(v2Api, "listRuns").mockResolvedValue({ runs: [
      run("a", "消失的第十三号房间", "2026-11-24T02:00:00Z", "running", 2),
      run("b", "午夜图书馆的失踪者", "2026-11-24T04:00:00Z", "completed", 5),
    ] });
    const deleteSpy = vi.spyOn(v2Api, "deleteRun").mockResolvedValue({ deleted: true, run_id: "b" });

    render(<MemoryRouter><StoryAccountPanel /></MemoryRouter>);
    await waitFor(() => expect(document.querySelectorAll(".story-archive-card")).toHaveLength(2));

    fireEvent.click(screen.getByRole("button", { name: "删除档案 午夜图书馆的失踪者" }));
    expect(deleteSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith("b"));
    await waitFor(() => expect(document.querySelectorAll(".story-archive-card")).toHaveLength(1));
    expect(screen.queryByText("午夜图书馆的失踪者")).toBeNull();
  });

  it("keeps an unavailable archive distinct from an empty one and retries the owner's list", async () => {
    vi.spyOn(v2Api, "authMe").mockResolvedValue({ authenticated: false, user: null, auth_mode: "mock", mock_login_available: false });
    vi.spyOn(v2Api, "listRuns").mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce({ runs: [] });
    render(<MemoryRouter><StoryAccountPanel /></MemoryRouter>);
    expect(await screen.findByRole("alert")).toHaveTextContent("暂时没能打开人生档案");
    expect(screen.queryByText("还没有故事档案")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "重新加载" }));
    expect(await screen.findByText("还没有故事档案")).toBeInTheDocument();
    expect(screen.queryByRole("article")).toBeNull();
  });

  it("uses the saved scene, falls back to the genre illustration and leaves unknown progress unset", () => {
    const legacy = run("old", "旧档案", "", "running", 1);
    delete legacy.total_stages;
    legacy.tree = {
      root_id: "root", current_node_id: "root",
      nodes: { root: { depth: 1, genre: "suspense", visual: { background: { url: "/assets/old-scene.png" } } } },
    } as StoryRun["tree"];
    render(<MemoryRouter><StoryArchiveCard run={legacy} href="/v2/story/old" expanded={false}>{null}</StoryArchiveCard></MemoryRouter>);
    const cover = document.querySelector<HTMLImageElement>(".story-archive-cover img")!;
    expect(cover.getAttribute("src")).toBe("/assets/old-scene.png");
    fireEvent.error(cover);
    expect(cover.getAttribute("src")).toBe("/journey/covers/suspense.webp");
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.getByText("最后更新")).toBeInTheDocument();
  });
});
