import { StrictMode } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { v2Api } from "../api";
import type { StoryNode, StoryRun } from "../types";
import { V2StoryPage } from "./StoryPage";
import { V2EndingPage } from "./EndingPage";
import { V2OpeningPage } from "./OpeningPage";

vi.mock("../voice/VoicePlayer", () => ({ VoicePlayer: () => null }));
vi.mock("../voice/voiceProviderFactory", () => ({ createVoiceProvider: () => ({ dispose: () => {} }) }));
const root = {
  node_id: "root", run_id: "saved", parent_id: null, depth: 0, path_id: "root",
  narrative: "这是原来已保存的正文。", pages: ["这是原来已保存的正文。"],
  choices: [{ choice_id: "c1", label: "继续调查" }], source_ids: [],
} as unknown as StoryNode;
const child = { ...root, node_id: "next", parent_id: "root", depth: 1,
  narrative: "这是恢复后的下一幕。", pages: ["这是恢复后的下一幕。"] };
const run = (status: StoryRun["status"], node?: StoryNode): StoryRun => ({
  run_id: "saved", status, title: "测试存档", intent: { genre: "realistic" },
  ledger: null, budget: { target_nodes: 5 }, sources: [], ending_text: "",
  tree: { current_node_id: node?.node_id || "", root_id: node ? "root" : "",
    nodes: node ? { root, [node.node_id]: node } : {} },
  navigation_epoch: 0, pending_choice: null,
} as unknown as StoryRun);
const pending = { request_id: "saved-choice", node_id: "root", navigation_epoch: 0,
  fingerprint: ["root", "c1", "", ""] };
let current: StoryRun;
const openPage = (path = "/v2/story/saved") => render(
  <StrictMode><MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/v2/story/:runId" element={<V2StoryPage />} />
    <Route path="/v2/opening/:runId" element={<V2OpeningPage />} />
    <Route path="/v2/ending/:runId" element={<V2EndingPage />} />
    <Route path="/v2" element={<div>故事存档列表</div>} />
  </Routes></MemoryRouter></StrictMode>,
);
const failed = () => screen.findByRole("heading", { name: "故事生成中断" });
const retry = () => screen.getByRole("button", { name: "重新生成当前剧情" });

beforeEach(() => {
  localStorage.clear();
  window.scrollTo = vi.fn();
  vi.spyOn(v2Api, "getRun").mockImplementation(async () => ({ run: current }));
  vi.spyOn(v2Api, "getNode").mockRejectedValue(new Error("secondary"));
  vi.spyOn(v2Api, "getHistory").mockResolvedValue({ history: [], run_id: "saved", current_node_id: "" });
  vi.spyOn(v2Api, "getTree").mockRejectedValue(new Error("secondary"));
  vi.spyOn(v2Api, "getLedger").mockRejectedValue(new Error("secondary"));
  vi.spyOn(v2Api, "listGenres").mockResolvedValue({ genres: [] });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("P0 archived story recovery", () => {
  it("reopens a failed quick opening, shows repeated failures, disables double retry and retains the run ID", async () => {
    current = run("opening");
    let failAgain!: (reason: Error) => void;
    const quick = vi.spyOn(v2Api, "quickOpenStream")
      .mockRejectedValueOnce(new Error("upstream failed"))
      .mockImplementationOnce(() => new Promise((_, reject) => { failAgain = reject; }))
      .mockImplementationOnce(async () => {
        current = run("running", root);
        return { run: current, node: root, choices: root.choices };
      });
    const create = vi.spyOn(v2Api, "createRunFromTables");
    openPage();
    await failed();
    fireEvent.click(retry());
    await waitFor(() => expect(quick).toHaveBeenCalledTimes(2));
    // The reader replaces the retry control with an in-progress state.
    expect(screen.queryByRole("button", { name: "重新生成当前剧情" })).not.toBeInTheDocument();
    failAgain(new Error("still failed"));
    await failed();
    expect(quick).toHaveBeenCalledTimes(2);
    fireEvent.click(retry());
    expect(await screen.findByText(root.narrative)).toBeInTheDocument();
    expect(quick.mock.calls.map((c) => c[0])).toEqual(["saved", "saved", "saved"]);
    expect(create).not.toHaveBeenCalled();
  });

  it("resumes first scene using the saved confirmed opening", async () => {
    current = { ...run("selecting_opening"), opening_id: "chosen-opening" };
    const confirm = vi.spyOn(v2Api, "confirmOpeningStream")
      .mockRejectedValueOnce(new Error("first scene failed"))
      .mockImplementationOnce(async () => {
        current = run("running", root);
        return { run: current, root, blueprint: null };
      });
    const quick = vi.spyOn(v2Api, "quickOpenStream");
    openPage();
    await failed();
    fireEvent.click(retry());
    expect(await screen.findByText(root.narrative)).toBeInTheDocument();
    expect(confirm.mock.calls.map((c) => c.slice(0, 2))).toEqual([
      ["saved", "chosen-opening"], ["saved", "chosen-opening"],
    ]);
    expect(quick).not.toHaveBeenCalled();
  });

  it("resumes the original server-side branch request with empty local storage", async () => {
    current = { ...run("running", root), pending_choice: pending };
    const choose = vi.spyOn(v2Api, "chooseStream")
      .mockRejectedValueOnce(new Error("branch failed"))
      .mockImplementationOnce(async () => {
        current = run("running", child);
        return { node: child, status: "running", completed: false, ending: null };
      });
    openPage();
    await failed();
    fireEvent.click(retry());
    expect(await screen.findByText(child.narrative)).toBeInTheDocument();
    expect(choose.mock.calls.map((c) => c.slice(0, 3))).toEqual(
      Array(2).fill(["saved", "root", { request_id: "saved-choice", navigation_epoch: 0, choice_id: "c1", custom_choice: undefined }]),
    );
  });

  it("re-enters an in-progress opening after the original reader unmounts", async () => {
    current = run("opening");
    const quick = vi.spyOn(v2Api, "quickOpenStream")
      .mockImplementationOnce(() => new Promise(() => {}))
      .mockImplementationOnce(async () => {
        current = run("running", root);
        return { run: current, node: root, choices: root.choices };
      });
    const first = openPage();
    await waitFor(() => expect(quick).toHaveBeenCalledTimes(1));
    first.unmount();
    openPage();
    expect(await screen.findByText(root.narrative)).toBeInTheDocument();
    expect(quick.mock.calls.map((c) => c[0])).toEqual(["saved", "saved"]);
  });

  it("reuses generated narrative and completed ending without generation", async () => {
    current = run("running", root);
    const quick = vi.spyOn(v2Api, "quickOpenStream");
    const choose = vi.spyOn(v2Api, "chooseStream");
    const active = openPage();
    expect(await screen.findByText(root.narrative)).toBeInTheDocument();
    active.unmount();
    const ending = { ...child, is_ending: true, narrative: "这是已保存的结局。", pages: ["这是已保存的结局。"] };
    current = { ...run("completed", ending), ending_text: ending.narrative };
    openPage("/v2/ending/saved");
    expect(await screen.findByText(ending.narrative)).toBeInTheDocument();
    expect(quick).not.toHaveBeenCalled();
    expect(choose).not.toHaveBeenCalled();
  });

  it("shows recovery instead of an empty reader for a missing current pointer", async () => {
    current = run("running", root);
    current.tree!.current_node_id = "missing";
    const quick = vi.spyOn(v2Api, "quickOpenStream");
    openPage();
    await failed();
    expect(quick).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "返回故事存档" }));
    expect(await screen.findByText("故事存档列表")).toBeInTheDocument();
  });
});
